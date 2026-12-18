"""Native idle startup splash lifetime, with no network or device effects."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi import __version__
from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    session_refresh_seconds=60, release_profile="pi-zero-2w-arm64" if width < 900 else "pi5-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("activeScreen", "session")
window.requestActivate()

def find(parent, name):
    if parent.objectName() == name:
        return parent
    return next((found for child in parent.childItems() if (found := find(child, name))), None)


def click(item):
    center = QPointF(item.width() / 2, item.height() / 2)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     item.mapToScene(center).toPoint())


try:
    QTest.qWait(120)
    scene = window.contentItem()
    splash = window.findChild(QObject, "launchSplash")
    card = window.findChild(QObject, "launchCard")
    canvas = window.findChild(QObject, "launchVinylArtwork")
    assert splash.isVisible() and card.isVisible()
    assert canvas.isVisible() and canvas.width() == canvas.height()
    assert window.findChild(QObject, "launchVersion").property("text") == f"v{__version__}"
    assert window.findChild(QObject, "launchSpinner").isVisible()
    original_shape = (card.width(), card.height(), canvas.width())
    before = len(splash.findChildren(QObject))
    assert before > 100

    window.setProperty("splashVisible", False)
    assert splash.isVisible(), "fade must not disappear immediately"
    nav = find(scene, "appTab-more")
    assert nav is not None
    click(nav)
    assert window.property("activeScreen") == "session", "fading splash must still block input"
    QTest.qWait(int(window.property("motionStandard")) + 100)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not splash.isVisible()
    assert isValid(card) == (width >= 900)
    assert isValid(canvas) == (width >= 900)
    after = len(splash.findChildren(QObject))
    if width < 900:
        assert after < 10
    click(nav)
    assert window.property("activeScreen") == "more", "normal navigation resumes after fade"

    window.setProperty("splashVisible", True)
    QTest.qWait(int(window.property("motionStandard")) + 100)
    restored = window.findChild(QObject, "launchCard")
    restored_canvas = window.findChild(QObject, "launchVinylArtwork")
    assert splash.isVisible() and restored.isVisible() and restored_canvas.isVisible()
    if width >= 900:
        assert restored is card and restored_canvas is canvas
    assert (restored.width(), restored.height(), restored_canvas.width()) == original_shape
    print(f"{width}: splash descendant QObjects {before}→{after}; blocker and normal navigation verified.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
