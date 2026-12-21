"""Exercise the window's screenshot and screen navigation diagnostics."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QDeadlineTimer, QObject, QPoint, QPointF, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication, QImage, QWheelEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


class ScreenshotBackend(DJConnectBackend):
    def __init__(self, path):
        super().__init__(path)
        self.capture_attempts = 0
        self.failures_remaining = 1

    @Slot(QObject, result=bool)
    def saveWindowScreenshot(self, window):
        self.capture_attempts += 1
        if self.failures_remaining:
            self.failures_remaining -= 1
            return False
        return super().saveWindowScreenshot(window)

def wait_for(predicate, milliseconds):
    deadline = QDeadlineTimer(milliseconds)
    while not predicate() and not deadline.hasExpired():
        QTest.qWait(25)
    assert predicate()


def screen_lightness(image):
    return sum(image.pixelColor(x, y).value() for x, y in (
        (40, 40), (width // 3, 135), (width // 2, window.height() - 70),
    ))


def scroll_wheel(window):
    point = QPointF(window.width() / 2, window.height() / 2)
    event = QWheelEvent(point, point, QPoint(0, -50), QPoint(0, -120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    QGuiApplication.sendEvent(window, event)


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
config_path = Path(sys.argv[1])
width = int(sys.argv[2]) if len(sys.argv) > 2 else 1200
event = config_path.with_name("screenshot-request.json")
target = config_path.with_name("screenshot.png")
command_event = config_path.with_name("command.json")
save_config(config_path, Config(
    language="nl", release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    pin_protection="off",
    log_file=str(config_path.with_suffix(".log")), screenshot_event_file=str(event), screenshot_file=str(target),
    command_event_file=str(command_event),
))
with patch.object(QTimer, "singleShot"):
    backend = ScreenshotBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for executor in (backend._executor, backend._session_executor, backend._question_executor):
    executor.submit = Mock()
backend.enterDemoMode()

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()

try:
    splash = window.findChild(QObject, "launchSplash")
    wait_for(lambda: not splash.property("visible"), 7000)
    backend.setScreenTimeoutSeconds(1)
    for _ in range(7):
        scroll_wheel(window)
        QTest.qWait(200)
        assert not window.property("screenBlanked")
    wait_for(lambda: window.property("screenBlanked"), 3500)
    scroll_wheel(window)
    assert window.property("screenBlanked")
    QTest.qWait(550)
    dark = window.grabWindow()
    assert not dark.isNull() and screen_lightness(dark) == 0

    event.write_text(json.dumps({"target": str(target)}), encoding="utf-8")
    with patch("djconnect_pi.app.subprocess.run"):
        backend._poll_screenshot_event()
        wait_for(target.is_file, 3500)
    assert backend.capture_attempts == 2
    captured = QImage(str(target))
    assert not captured.isNull()
    QTest.qWait(550)
    assert not window.property("screenBlanked")
    awake = screen_lightness(window.grabWindow())
    assert awake > 10
    assert screen_lightness(captured) > awake / 2

    target.unlink()
    backend.failures_remaining = 10
    event.write_text(json.dumps({"target": str(target)}), encoding="utf-8")
    with patch("djconnect_pi.app.subprocess.run"):
        backend._poll_screenshot_event()
        wait_for(lambda: backend.capture_attempts == 6, 3500)
        QTest.qWait(550)
    assert backend.capture_attempts == 6 and not target.exists()

    window.setProperty("activeScreen", "settings")
    window.setProperty("forceScreenAwake", False)
    wait_for(lambda: window.property("screenBlanked"), 3500)
    for screen in ("settings", "session"):
        command_event.write_text(json.dumps({
            "command": "debug_show_screen", "payload": {"screen": screen},
        }), encoding="utf-8")
        with patch("djconnect_pi.app.subprocess.run"):
            backend._poll_local_events()
        assert not command_event.exists() and window.property("activeScreen") == screen
        assert not window.property("screenBlanked")

    backend.setScreenTimeoutSeconds(30)
    window.setProperty("activeScreen", "askdj")
    loader = window.findChild(QObject, "askDjLoader")
    loading = loader.findChild(QObject, "compactPageLoading")
    assert loading.property("visible") == (width == 720)
    assert loading.property("text") == backend.t("loading")
    wait_for(lambda: loader.property("item") is not None, 10000)
    assert not loading.property("visible")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
