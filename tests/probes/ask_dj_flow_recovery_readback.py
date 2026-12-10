"""Real SessionScreen embeds uncertain Ask DJ recovery next to its original question."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
height = 1920 if width == 1200 else 720
folder = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession
owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
owner._bootstrap_owner = "owner"
owner._bootstrap_private = True
owner._loaded = True
owner._session = {"session_id": "test-flow", "runtime_state": "active"}
owner._caps = {"capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
               "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1}}
engine = QQmlEngine()
window = QQuickWindow()
window.resize(width,height)
component = QQmlComponent(engine, QUrl.fromLocalFile(str(folder / "SessionScreen.qml")))
assert not component.isError(), [error.toString() for error in component.errors()]
screen = component.createWithInitialProperties({"backend":backend,"width":width,"height":height})
assert screen is not None, [error.toString() for error in component.errors()]
screen.setParentItem(window.contentItem())
window.show()


def item(name):
    return screen.findChild(QObject,name)


def show_uncertainty(action, text):
    scope = owner._active_conversation_scope()
    assert scope is not None, owner.screenState
    owner._question_status = "uncertain"
    owner._unconfirmed_question = {"scope":scope, "epoch":owner._question_epoch, "request_id":"exact-request",
                                   "error":"uncertain", "action":action, "text":text}
    owner.changed.emit()
    QTest.qWait(80)


try:
    QTest.qWait(200)
    if not owner._view_active:
        owner.setViewActive(True)
    show_uncertainty("review","Is mijn oorspronkelijke vraag aangekomen?")
    question=item("sessionPendingQuestion")
    message=item("sessionQuestionInlineStatus")
    primary=item("sessionQuestionInlineRecovery")
    dock=item("sessionQuestionRecovery")
    assert question.isVisible() and message and message.isVisible(), "missing contextual recovery message"
    assert "niet bevestigd" in message.property("text")
    assert primary.isVisible() and primary.isEnabled() and not dock.isVisible()
    assert not item("sessionComposerStatus").isVisible()
    assert message.width() > 0 and message.height() > 0 and primary.width() > 0
    pos=primary.mapToScene(QPointF(primary.width()/2,primary.height()/2))
    composer=item("sessionComposerDock")
    if pos.y() >= composer.mapToScene(QPointF()).y():
        flick=item("sessionHistoryScroll").property("contentItem")
        flick.setProperty("contentY",pos.y()-composer.mapToScene(QPointF()).y()+40)
        QTest.qWait(100)
        pos=primary.mapToScene(QPointF(primary.width()/2,primary.height()/2))
    assert 0 < pos.x() < width and 0 < pos.y() < composer.mapToScene(QPointF()).y()
    QTest.mouseClick(window,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,pos.toPoint())
    QTest.qWait(160)
    assert screen.property("draft") == "Is mijn oorspronkelijke vraag aangekomen?"
    assert not owner.screenState["question_recovery"]
    backend._question_executor.submit.assert_not_called()
    show_uncertainty("refresh","")
    assert dock.isVisible() and not primary.isVisible() and not message.isVisible()
    owner._session = {"session_id":"replacement","runtime_state":"active"}
    owner.changed.emit()
    QTest.qWait(80)
    assert not dock.isVisible() and not primary.isVisible()
    backend._question_executor.submit.assert_not_called()
    print(f"{width}x{height}: nearby recovery, single action, real Review click with zero posts, fallback and owner/session withdrawal")
finally:
    window.hide()
    delete(component)
    delete(screen)
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
