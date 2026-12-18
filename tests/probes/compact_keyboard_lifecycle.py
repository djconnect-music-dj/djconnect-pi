"""Native compact keyboard mounting, editing and mode retention, without network."""

import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete
from test_session_composer import setup_composer

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
baseline = "--baseline" in sys.argv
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
window.setX(0)
window.setY(0)
window.requestActivate()


def find_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if match := find_item(child, name):
            return match
    return None


def click(item):
    assert item is not None
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint())


def key(keyboard, label):
    def locate(item):
        if item.isVisible() and item.property("text") == label and item.property("down") is not None:
            return item
        return next((found for child in item.childItems() if (found := locate(child))), None)
    button = locate(keyboard)
    assert button is not None, label
    click(button)


try:
    QTest.qWait(290)
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._running = False
    owner._running_action = ""
    owner._background_refresh = False
    owner.transport.active = Mock()
    page = setup_composer(owner)
    owner._loaded = True
    owner.changed.emit()
    QTest.qWait(170)
    keyboard = window.findChild(QObject, "sessionComposerKeyboard")
    search_keyboard = window.findChild(QObject, "searchTouchKeyboard")
    eager = baseline or width >= 900
    assert search_keyboard is not None and (keyboard is not None) == eager
    def count(kbd):
        return 1 + len(kbd.findChildren(QObject))
    idle = [count(keyboard) if keyboard is not None else 0, count(search_keyboard)]
    assert all(n > 350 for n in idle) if eager else all(n < 10 for n in idle)
    assert (window.findChild(QObject, "sessionReplyFeedbackPopup") is not None) == eager

    launcher = find_item(window.contentItem(), "openSessionComposer")
    assert launcher is not None
    start = perf_counter()
    if width == 720:
        click(launcher)
    else:
        assert QMetaObject.invokeMethod(launcher, "click")
    open_ms = 1000 * (perf_counter() - start)
    keyboard = window.findChild(QObject, "sessionComposerKeyboard")
    assert keyboard.isVisible() and count(keyboard) > 350
    QTest.qWait(100)
    compose = find_item(window.contentItem(), "sessionComposerInput")
    assert compose is not None and compose.property("activeFocus")
    shape = (round(keyboard.width()), round(keyboard.height()))
    timeout = backend.cfg.screen_timeout_seconds
    backend.cfg.screen_timeout_seconds = 1
    backend.screenTimeoutChanged.emit()
    assert QMetaObject.invokeMethod(window, "restartIdleTimer")
    QTest.qWait(450)
    key(keyboard, "q")
    QTest.qWait(330)
    key(keyboard, "w")
    QTest.qWait(330)
    assert not window.property("screenBlanked")
    assert compose.property("text") == "qw"
    key(keyboard, "⌫")
    backend.cfg.screen_timeout_seconds = timeout
    backend.screenTimeoutChanged.emit()
    assert compose.property("text") == "q" and compose.property("activeFocus")
    key(keyboard, "⇧")
    key(keyboard, "123")
    key(keyboard, "é")
    assert all(keyboard.property(name) for name in ("shifted", "numbers", "accents"))
    key(keyboard, "⌄")
    QTest.qWait(60)
    assert not keyboard.isVisible() and (count(keyboard) > 350) == eager
    assert compose.property("text") == "q"
    click(compose)
    QTest.qWait(120)
    assert keyboard.isVisible() and all(keyboard.property(name) for name in ("shifted", "numbers", "accents"))
    assert compose.property("activeFocus")
    assert (round(keyboard.width()), round(keyboard.height())) == shape
    key(keyboard, "Á")
    assert compose.property("text") == "qÁ", compose.property("text")
    QTest.keyClick(window, Qt.Key_Home)
    assert compose.property("cursorPosition") == 0
    panel = window.findChild(QObject, "sessionComposerPanel")
    assert QMetaObject.invokeMethod(panel, "close")
    QTest.qWait(100)
    if eager:
        assert not keyboard.isVisible() and count(keyboard) > 350
    else:
        assert window.findChild(QObject, "sessionComposerKeyboard") is None
    assert QMetaObject.invokeMethod(launcher, "click")
    QTest.qWait(120)
    keyboard = window.findChild(QObject, "sessionComposerKeyboard")
    compose = find_item(window.contentItem(), "sessionComposerInput")
    assert compose.property("text") == "qÁ" and compose.property("activeFocus")
    assert compose.property("cursorPosition") == 0
    assert all(keyboard.property(name) for name in ("shifted", "numbers", "accents"))
    panel = window.findChild(QObject, "sessionComposerPanel")
    assert QMetaObject.invokeMethod(panel, "close")
    QTest.qWait(120)

    # Actual search popup from the toolbar (read mocks never execute).
    if width == 720:
        if not baseline:
            assert window.findChild(QObject, "sessionMoreChoices") is None
        click(find_item(window.contentItem(), "sessionToolbarMore"))
        QTest.qWait(70)
        if not baseline:
            assert window.findChild(QObject, "sessionMoreChoices") is not None
        click(find_item(window.contentItem(), "sessionMoreSearch"))
    else:
        search_entry = find_item(window.contentItem(), "sessionToolbarSearch")
        assert search_entry is not None and QMetaObject.invokeMethod(search_entry, "click")
    QTest.qWait(140)
    if width == 720 and not baseline:
        assert window.findChild(QObject, "sessionMoreChoices") is None
    search = find_item(window.contentItem(), "sessionSearchInput")
    assert search is not None
    if not search_keyboard.isVisible():
        click(search)
        QTest.qWait(80)
    assert search_keyboard.isVisible() and search.property("activeFocus")
    key(search_keyboard, "q")
    assert search.property("text") == "q" and search.property("activeFocus")
    key(search_keyboard, "⌄")
    QTest.qWait(70)
    assert not search_keyboard.isVisible() and (count(search_keyboard) > 350) == eager
    assert search.property("text") == "q"
    search_popup = window.findChild(QObject, "sessionSearchPanel")
    assert QMetaObject.invokeMethod(search_popup, "close")
    QTest.qWait(90)

    # Open Music Canvas through the Session toolbar on each layout.
    if width == 720:
        click(find_item(window.contentItem(), "sessionToolbarMore"))
        QTest.qWait(70)
        canvas_entry = find_item(window.contentItem(), "sessionMoreMusicCanvas")
    else:
        canvas_entry = find_item(window.contentItem(), "sessionToolbarMusicCanvas")
    click(canvas_entry)
    QTest.qWait(140)
    assert find_item(window.contentItem(), "musicCanvasTitle") is not None
    assert owner.musicCanvas.scope is not None
    if width == 720 and not baseline:
        assert window.findChild(QObject, "sessionMoreChoices") is None
    click(find_item(window.contentItem(), "musicCanvasDone"))
    QTest.qWait(140)
    assert find_item(window.contentItem(), "musicCanvasTitle") is None
    assert owner.musicCanvas.scope is None

    # The stock wide offscreen window does not route this secondary popup hit.
    if width == 720:
        entry = page["entries"][1]
        owner._retained_flow = page["entries"]
        owner._flow_window = (*owner._active_conversation_scope(), 20)
        feedback_loader = window.findChild(QObject, "sessionReplyFeedbackLoader")
        assert QMetaObject.invokeMethod(feedback_loader, "open")
        assert window.findChild(QObject, "sessionReplyFeedbackPopup") is None
        assert owner.beginReplyFeedback(entry["session_id"], entry["entry_id"])
        assert QMetaObject.invokeMethod(feedback_loader, "open")
        feedback = window.findChild(QObject, "sessionReplyFeedbackPopup")
        feedback_keyboard = window.findChild(QObject, "askDjFeedbackNoteKeyboard")
        assert feedback is not None and feedback_keyboard is not None
        QTest.qWait(90)
        note = find_item(window.contentItem(), "askDjFeedbackNote")
        click(note)
        QTest.qWait(80)
        assert feedback_keyboard.isVisible()
        feedback_activity = QSignalSpy(feedback.activity)
        key(feedback_keyboard, "⇧")
        key(feedback_keyboard, "⇧")
        key(feedback_keyboard, "q")
        assert feedback_activity.count() == 3
        assert note.property("text") == "q" and note.property("activeFocus")
        key(feedback_keyboard, "⌄")
        QTest.qWait(80)
        assert not feedback_keyboard.isVisible() and (count(feedback_keyboard) > 350) == eager
        assert note.property("text") == "q"
        assert QMetaObject.invokeMethod(feedback, "close")
        QTest.qWait(90)
        assert window.findChild(QObject, "sessionReplyFeedbackPopup") is None
        assert owner.beginReplyFeedback(entry["session_id"], entry["entry_id"])
        assert QMetaObject.invokeMethod(feedback_loader, "open")
        QTest.qWait(100)
        assert window.findChild(QObject, "sessionReplyFeedbackPopup").property("opened")
        owner._retained_flow = []
        owner.changed.emit()
        QTest.qWait(150)
        assert window.findChild(QObject, "sessionReplyFeedbackPopup") is None
    print(f"{width}: idle {idle}; composer {shape}, first input {open_ms:.1f} ms; mode/focus/draft stable")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
