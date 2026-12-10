"""Native Music DNA palette readback without live backend calls."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-fixture", release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    log_file=str(config_path.with_suffix(".log")), screen_timeout_seconds=0,
    active_profile_id="owner", explicit_profile_id="owner", active_profile_type="personal",
    active_profile_privacy_mode="private", music_backend="spotify_direct", music_backend_available=True,
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._backend_available = True
owner = backend.djSession
owner._loaded = True
owner.transport.playback_command = Mock(side_effect=AssertionError("No playback command may run"))
backend._music_dna_enabled = True
backend._music_dna_loaded = True
backend._shared_settings_state = {"available": True, "values": {"mood": "groove"}}
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "musicdna")
window.requestActivate()

def visible_item(parent, name):
    if not parent.isVisible():
        return None
    if parent.objectName() == name:
        return parent
    return next((found for child in parent.childItems() if (found := visible_item(child, name))), None)

def visible(name):
    for _ in range(50):
        if item := visible_item(window.contentItem(), name):
            return item
        QTest.qWait(40)
    raise AssertionError(name)

def rendered(item):
    QTest.qWait(120)
    image_grab = item.grabToImage()
    for _ in range(25):
        if not (image := image_grab.image()).isNull():
            return image
        QTest.qWait(30)
    raise AssertionError(item.objectName())

try:
    hero = visible("musicDnaActiveHero")
    graphic = visible("musicDnaHelix")
    backdrop = visible("musicDnaHelixBackdrop")
    assert QQmlExpression(QQmlEngine.contextForObject(hero), hero, "GlassStyle.reduceMotion = true").evaluate() == (True, False)
    assert hero.property("mood") == "groove"
    assert graphic.property("startColor") == "#2EC4B6"
    assert graphic.property("midColor") == "#7B61FF"
    assert graphic.property("endColor") == "#D184FF"
    first = rendered(backdrop)
    first_strands = rendered(graphic)
    assert first.pixelColor(first.width() // 3, 10).alpha() > 0
    assert first.pixelColor(0, 0).alpha() == 0
    owner._session = {"session_id": "fixture-live", "runtime_state": "active", "selected_mood": "energy",
                      "broadcast": {"session": {"session_id": "fixture-live"}}}
    owner.changed.emit()
    second = rendered(backdrop)
    second_strands = rendered(graphic)
    assert hero is visible("musicDnaActiveHero") and hero.property("mood") == "energy"
    assert graphic.property("startColor") == "#8AC926"
    assert graphic.property("midColor") == "#FFD166"
    assert graphic.property("endColor") == "#FF6A3D"
    assert first.pixelColor(first.width() // 3, 10) != second.pixelColor(second.width() // 3, 10)
    assert first_strands != second_strands
    assert not hero.property("animate")
    phase = graphic.property("phase")
    QTest.qWait(180)
    assert graphic.property("phase") == phase
    owner._session = {}
    owner.changed.emit()
    QTest.qWait(120)
    assert hero.property("mood") == "groove"
    owner.transport.playback_command.assert_not_called()
    print(f"{width}: real Music DNA pixels follow toolbar Groove -> session Energy -> toolbar Groove; reduced motion still stops helix")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
