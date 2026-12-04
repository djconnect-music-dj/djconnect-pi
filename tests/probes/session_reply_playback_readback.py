"""Use the real Flow button to submit an offered track exactly once."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding, SessionError
from test_session_composer import offer_reply_playback, setup_composer


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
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

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def find_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if match := find_item(child, name):
            return match
    return None


try:
    QTest.qWait(260)
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._running = False
    owner._running_action = ""
    owner._background_refresh = False
    owner.transport.active = Mock()
    setup_composer(owner)
    owner._loaded = True
    owner.changed.emit()
    QTest.qWait(120)
    backend.jobs = []
    backend._question_executor.submit = backend.jobs.append
    translate = backend.tr_key
    entry = offer_reply_playback(owner, backend, catalogue=True)
    backend.tr_key = translate
    assert owner.screenState["reply_playback"]["entry_id"] == entry["entry_id"]
    owner.transport.play_reply_choice.side_effect = SessionError("uncertain")
    backend._session_executor.submit.reset_mock()
    QTest.qWait(170)
    choice = find_item(window.contentItem(), "sessionReplyPlayChoice")
    assert choice is not None
    owner._set_running(98, "refresh")
    owner.changed.emit()
    assert not choice.isEnabled()
    owner._set_running(99, "refresh", background=True)
    owner.changed.emit()
    QTest.qWait(230)

    assert choice is not None and choice.isEnabled(), (
        width, choice is None, owner.screenState["reply_playback"], owner.screenState["question_status"],
        owner.screenState["error"], len(owner.flowRows), owner.busy, owner.questionBusy, owner.refreshing,
        bool(owner._reply_playback), bool(owner._retained_conversation_scope()), bool(owner._flow_window),
        owner._question_receipt.get("confirmed"), [row.get("origin_message_id") for row in owner._retained_flow],
    )
    assert "Offered track" in choice.property("text")
    assert owner.refreshing and not owner.busy
    view = find_item(window.contentItem(), "sessionHistoryScroll")
    scroll = view.property("contentItem")
    position = choice.mapToScene(QPointF(choice.width() / 2, choice.height() / 2))
    if position.y() > min(window.height() - 150, 600):
        scroll.setProperty("contentY", scroll.property("contentY") + position.y() - 450)
        QTest.qWait(120)
        position = choice.mapToScene(QPointF(choice.width() / 2, choice.height() / 2))
    assert 0 < position.y() < min(window.height(), 800)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position.toPoint())
    assert owner.screenState["reply_playback"]["entry_id"] == entry["entry_id"]
    assert owner.screenState["reply_playback"]["sending"] == "track-1"
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position.toPoint())
    worker_calls = backend._session_executor.submit.call_args_list
    assert len(worker_calls) == 1
    worker_calls[0].args[0]()
    owner.transport.play_reply_choice.assert_called_once()
    _, session_id, message_id, result_id, action_id = owner.transport.play_reply_choice.call_args.args
    assert (session_id, result_id, action_id) == ("s1", "set-1", "track-1")
    assert message_id.startswith("pi-play-")
    assert not owner.screenState["reply_playback"]
finally:
    window.close()
    delete(engine)
    backend.shutdown()
    delete(backend)
