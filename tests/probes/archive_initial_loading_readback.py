"""Verify the first archive read shows only its dedicated loading row."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "more")
window.requestActivate()


def wait_for(predicate):
    for _ in range(120):
        if result := predicate():
            return result
        QTest.qWait(30)
    raise AssertionError(("Archive did not reach expected state", backend.djSession.state.get("error")))


def visible(name):
    item = window.findChild(QObject, name)
    return item if item and item.property("visible") else None


try:
    wait_for(lambda: window.findChild(QObject, "launchSplash") and not visible("launchSplash"))
    button = wait_for(lambda: visible("openSessionArchive"))
    point = button.mapToScene(button.boundingRect().center()).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(40)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    wait_for(lambda: window.property("activeScreen") == "history")
    wait_for(lambda: backend.djSession.busy)
    wait_for(lambda: visible("sessionArchiveInitialLoading"))
    assert not visible("sessionHistoryBusy"), "Initial history read also shows the generic busy indicator"
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
