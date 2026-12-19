"""Verify the settings PIN flow and the display lock without a live HA route."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, load_config, save_config


def wait_for(predicate):
    for _ in range(100):
        if result := predicate():
            return result
        QTest.qWait(20)
    raise AssertionError("PIN screen did not reach the expected state")


def visible_item(parent, name):
    if not parent.isVisible():
        return None
    if parent.objectName() == name:
        return parent
    return next((found for child in parent.childItems() if (found := visible_item(child, name))), None)


width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    screen_timeout_seconds=30, log_file=str(config_path.with_suffix(".log")),
))
legacy_config = json.loads(config_path.read_text())
del legacy_config["kiosk_pin"], legacy_config["pin_protection"]
config_path.write_text(json.dumps(legacy_config))
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend.enterDemoMode()
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.requestActivate()


def item(name):
    return wait_for(lambda: visible_item(window.contentItem(), name))


def activate(name):
    assert QMetaObject.invokeMethod(item(name), "click")


def enter_pin(code):
    wait_for(lambda: item("gamePinInput").hasActiveFocus())
    for digit in code:
        QTest.keyClick(window, Qt.Key(Qt.Key.Key_0 + int(digit)))
    QTest.keyClick(window, Qt.Key.Key_Return)


def sleep_and_wake():
    backend.setScreenTimeoutSeconds(1)
    assert QMetaObject.invokeMethod(window, "restartIdleTimer")
    wait_for(lambda: window.property("screenBlanked"))
    with patch("djconnect_pi.app.subprocess.run"):
        QTest.mouseClick(window, Qt.MouseButton.LeftButton)
    wait_for(lambda: not window.property("screenBlanked"))
    backend.setScreenTimeoutSeconds(30)


try:
    default_mode = "wake" if width == 1200 else "games"
    assert backend.pinProtection == default_mode
    assert backend.checkKioskPin("4321")
    assert not backend.changeKioskPin("1234", "0000")
    assert not backend.changeKioskPin("4321", "12a4")
    assert not backend.setPinProtection("off", "")
    window.setProperty("activeScreen", "settings")
    assert item(f"settingsPinMode-{default_mode}").property("checked")
    activate("settingsChangePin")
    enter_pin("4321")
    assert item("gamePinPrompt").property("text") == backend.t("pin_new")
    enter_pin("0423")
    enter_pin("0424")
    assert item("gamePinError").property("text") == backend.t("pin_mismatch")
    enter_pin("0423")
    assert load_config(config_path).kiosk_pin == "0423"
    assert not backend.checkKioskPin("4321")

    activate("settingsPinMode-off")
    enter_pin("1234")
    assert backend.pinProtection == default_mode
    enter_pin("0423")
    assert item("settingsPinMode-off").property("checked")
    window.setProperty("activeScreen", "games")
    wait_for(lambda: item("gamesPanel").property("gameplayActive"))
    sleep_and_wake()
    assert not window.property("wakePinRequired")

    window.setProperty("activeScreen", "settings")
    activate("settingsPinMode-wake")
    assert load_config(config_path).pin_protection == "wake"
    sleep_and_wake()
    unlock = wait_for(lambda: window.findChild(QObject, "wakePinPopup"))
    assert unlock.property("visible") and not unlock.property("canCancel")
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=QPoint(36, window.height() - 34))
    assert window.property("wakePinRequired") and window.property("activeScreen") == "session"
    enter_pin("4321")
    assert item("gamePinError").isVisible()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    assert window.property("wakePinRequired")
    enter_pin("0423")
    wait_for(lambda: not window.property("wakePinRequired"))

    window.setProperty("activeScreen", "settings")
    activate("settingsPinMode-games")
    enter_pin("0423")
    assert load_config(config_path).pin_protection == "games"
    sleep_and_wake()
    assert not window.property("wakePinRequired")
    window.setProperty("activeScreen", "games")
    enter_pin("0423")
    wait_for(lambda: item("gamesPanel").property("gameplayActive"))
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
