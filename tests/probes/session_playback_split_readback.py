"""Measure both columns in the actual Pi Session view with no real playback."""
import sys
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QTimer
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
backend.playback.uri = f"spotify:track:{1:022}"
backend.playback.title = "Synthetic long title with enough words to wrap neatly"
item_id = sha256(backend.playback.uri.encode()).hexdigest()[:24]
owner._session = {
    "session_id": "fixture-session", "runtime_state": "active", "selected_mood": "groove",
    "broadcast": {"session": {"session_id": "fixture-session"}, "playback": {
        "item_id": item_id, "state": "playing", "title": backend.playback.title,
        "artist": "Synthetic artist", "album": "Synthetic album", "source_url": "",
        "position_ms": 18000, "duration_ms": 240000, "updated_at": "2026-11-30T10:00:00Z",
    }},
}
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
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

try:
    QTest.qWait(160)
    grid = visible("sessionPlaybackGrid")
    artwork = visible("sessionArtworkPlayback")
    controls = visible("sessionPlaybackProgressRow")
    metadata = visible("sessionExpandTrackMetadata")
    gap = grid.property("columnSpacing")
    assert artwork.width() == artwork.height()
    if width == 1200:
        assert grid.property("wideDisplaySplit")
        net = grid.width() - gap
        assert abs(artwork.width() - 0.4*net) <= 1
        assert abs(controls.width() - 0.6*net) <= 1
        assert abs(controls.mapToItem(grid, QPointF()).x() - artwork.width() - gap) <= 1
        assert abs(metadata.width() - controls.width()) <= 1
    else:
        assert not grid.property("wideDisplaySplit")
        assert artwork.width() == 120
        assert controls.mapToItem(grid, QPointF()).x() == 0
        assert controls.width() == grid.width()
    print(f"{width}: card {grid.width():.1f}, gap {gap:.1f}, square {artwork.width():.1f}, metadata {metadata.width():.1f}, controls {controls.width():.1f}", flush=True)
    expand = visible("sessionExpandTrackArtwork")
    assert artwork.contains(expand.mapToItem(artwork, expand.boundingRect().center()))
    owner.transport.playback_command.assert_not_called()
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
