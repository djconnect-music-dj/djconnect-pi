"""Exercise keyboard focus on the required update screen without running an updater."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QDeadlineTimer, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend, parse_playlist_items
from djconnect_pi.config import Config, save_config


def focus_is_inside(panel, item):
    while item is not None:
        if item == panel:
            return True
        item = item.parentItem()
    return False


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture-token", ha_url="https://fixture.invalid",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_level="INFO", log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for executor in (backend._executor, backend._session_executor, backend._question_executor):
    executor.submit = Mock()

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "playlists")
window.requestActivate()
backend._playlist_items = parse_playlist_items({"playlists": [{
    "name": "Fixture playlist", "uri": "spotify:playlist:" + "a" * 22,
}]})
backend.mediaListsChanged.emit()


def press(key, modifiers=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(window, key, modifiers)
    QTest.qWait(120)


try:
    splash = window.findChild(QQuickItem, "launchSplash")
    deadline = QDeadlineTimer(7000)
    while splash.isVisible() and not deadline.hasExpired():
        QTest.qWait(50)
    assert not splash.isVisible()
    QTest.qWait(150)
    playlists = window.findChild(QQuickItem, "playlistsPanel")
    assert playlists is not None and playlists.isVisible()
    search = playlists.findChild(QQuickItem, "mediaSearchInput")
    panel = window.findChild(QQuickItem, "versionMismatchPanel")
    assert search is not None and not search.isVisible()
    assert (panel is None) == (width == 720)
    assert panel is None or not panel.isVisible()

    press(Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert search.isVisible()
    press(Qt.Key.Key_C)
    assert search.property("text") == "c"
    with patch.object(backend, "_trigger_update_service"):
        backend._apply_version_mismatch("4.1.12", "8.0.0")
    panel = window.findChild(QQuickItem, "versionMismatchPanel")
    assert panel is not None and panel.isVisible()
    for modifier in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
        press(Qt.Key.Key_Tab, modifier)
        assert focus_is_inside(panel, window.activeFocusItem())
    press(Qt.Key.Key_X)
    assert search.property("text") == "c"

    press(Qt.Key.Key_Space)
    assert backend.logsVisible and not panel.isVisible()
    backend.hideLogs()
    assert panel.isVisible() and focus_is_inside(panel, window.activeFocusItem())
    backend._apply_compatible_status(backend._version_recovery_context())
    QTest.qWait(120)
    panel = window.findChild(QQuickItem, "versionMismatchPanel")
    assert (panel is None) == (width == 720)
    assert panel is None or not panel.isVisible()
    press(Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert search.isVisible() and search.hasActiveFocus()
    press(Qt.Key.Key_Escape)
    assert not search.isVisible()

    with patch.object(backend, "_trigger_update_service"):
        backend._apply_version_mismatch("4.1.12", "8.0.0")
    press(Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    panel = window.findChild(QQuickItem, "versionMismatchPanel")
    assert panel is not None and panel.isVisible() and not search.isVisible()
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
