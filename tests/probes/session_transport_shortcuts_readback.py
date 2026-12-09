"""Probe the live Flow shortcuts with native pointer and held mock jobs."""

import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
caps = {"supports_outputs": True, "supports_transfer_or_output_selection": True,
        "supports_volume": True}
sid = "fixture-runtime"
uri = "spotify:track:0000000000000000000001"
item_id = sha256(uri.encode()).hexdigest()[:24]
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    music_backend="spotify_direct", music_backend_available=True, music_backend_revision=4,
    music_backend_capabilities=caps,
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
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def item(name):
    for obj in window.findChildren(QObject, name):
        if hasattr(obj, "isVisible") and obj.isVisible():
            return obj
    return None


def click(obj):
    assert obj is not None
    point = obj.mapToScene(QPointF(obj.width() / 2, obj.height() / 2)).toPoint()
    assert 0 < point.x() < window.width() and 0 < point.y() < window.height()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(120)


def popup(name):
    dialog = window.findChild(QObject, name)
    assert dialog is not None
    return dialog


def close_popup():
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.qWait(180)


try:
    QTest.qWait(260)
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._session = {
        "session_id": sid, "runtime_state": "active",
        "broadcast": {"session": {"session_id": sid}, "playback": {
            "state": "playing", "item_id": item_id, "title": "Mock track", "artist": "Mock artist",
            "source_url": "https://open.spotify.com/track/0000000000000000000001", "target_name": "Fixture speaker",
            "updated_at": "2026-12-09T08:30:00Z", "duration_ms": 240000, "position_ms": 50000,
        }},
    }
    owner._loaded = True
    owner._set_running()
    owner.changed.emit()
    QTest.qWait(200)
    metadata = item("sessionPlaybackMetadata")
    source = item("sessionPlaybackAttribution")
    assert metadata and source
    ancestor = source.parentItem()
    while ancestor is not None and ancestor != metadata:
        ancestor = ancestor.parentItem()
    assert ancestor == metadata, "Attribution must be within the Now Playing card"
    assert abs(source.mapToScene(QPointF()).y() - item("sessionCurrentVolume").mapToScene(QPointF()).y()) <= 2
    assert item("sessionCurrentVolume").property("text") == "–"  # Broadcast has no volume.
    device = {"name": "Fixture speaker", "id": "test-out", "active": True, "cached": False,
              "is_restricted": False, "supports_volume": True, "volume_percent": 31}
    status = {"success": True, "backend_available": True, "music_backend_available": True,
              "music_backend": "spotify_direct", "music_backend_revision": 4,
              "music_backend_capabilities": caps,
              "playback": {"uri": uri, "has_playback": True, "is_playing": True,
                           "device": device, "volume_percent": 31}}
    owner.transport.active = Mock(side_effect=lambda *_args, **_kw: {
        "success": True, "session": deepcopy(owner._session)})
    owner.transport.playback_status = Mock(return_value=status)
    owner.transport.playback_command = Mock(return_value={"success": True})
    owner.transport.playback_outputs = Mock(return_value={**status, "devices": [device, {
        "name": "Alternate", "id": "test-other", "active": False, "cached": False, "is_restricted": False,
    }]})
    owner.transport.playback_output = Mock(side_effect=AssertionError("No output writes in this probe"))
    owner.transport.playback_adjustment = Mock(side_effect=AssertionError("No volume writes in this probe"))
    jobs = []
    owner._playback_control.executor = SimpleNamespace(submit=jobs.append, shutdown=lambda **_kw: None)

    def begin_poll():
        owner.poll()
        assert owner.refreshing and owner._passive_runtime_poll
        QTest.qWait(120)
        return owner._running

    def complete_job():
        assert len(jobs) == 1
        jobs.pop()()
        QTest.qWait(120)

    transport = popup("sessionTransportPanel")
    poll_serial = begin_poll()
    click(item("sessionPlaybackProgress"))
    assert transport.property("opened") and item("sessionPlaybackToggle").isEnabled()
    click(item("sessionPlaybackToggle"))
    assert not owner._passive_runtime_poll
    owner._apply({"action": "refresh", "serial": poll_serial, "session": {"session_id": "obsolete"}})
    assert owner.screenState["session_id"] == sid
    complete_job()
    owner.transport.playback_command.assert_called_once()
    assert owner.transport.playback_command.call_args.args[1] == "pause"
    close_popup()
    owner._set_running()
    owner.changed.emit()

    begin_poll()
    click(item("sessionCurrentOutput"))
    assert popup("sessionOutputPanel").property("opened")
    complete_job()
    assert owner.screenState["playback_control"]["outputs"]["origin"] == "test-out"
    close_popup()

    begin_poll()
    click(item("sessionCurrentVolume"))
    assert popup("sessionVolumePanel").property("opened")
    complete_job()
    assert owner.screenState["playback_control"]["volume"]["percent"] == 31
    close_popup()

    # Ambiguous ordinary owner readback must not grant a volume lease.
    status["playback"]["volume_percent"] = 32
    begin_poll()
    click(item("sessionCurrentVolume"))
    complete_job()
    assert owner.screenState["playback_control"]["volume"] == {}
    close_popup()
    status["playback"]["volume_percent"] = 31

    # Same track on a different physical output is not this Runtime speaker's lease.
    status["playback"]["device"] = {**device, "id": "test-not-this-output", "name": "Different speaker"}
    begin_poll()
    click(item("sessionCurrentVolume"))
    complete_job()
    assert owner.screenState["playback_control"]["volume"] == {}
    close_popup()
    begin_poll()
    click(item("sessionCurrentOutput"))
    complete_job()
    assert owner.screenState["playback_control"]["outputs"] == {}
    assert owner.transport.playback_outputs.call_count == 1
    close_popup()
    status["playback"]["device"] = device

    # No read or command for a different observed track, even with valid display fields.
    status["playback"]["uri"] = "spotify:track:0000000000000000000002"
    begin_poll()
    click(item("sessionPlaybackProgress"))
    click(item("sessionPlaybackToggle"))
    complete_job()
    owner.transport.playback_command.assert_called_once()
    close_popup()

    # Explicit/manual refresh and non-owner display remain disabled.
    owner.refresh(True)
    assert owner.refreshing and not owner._passive_runtime_poll
    assert not item("sessionCurrentOutput").isEnabled()
    assert not item("sessionCurrentVolume").isEnabled()
    owner._set_running()
    owner._bootstrap_private = False
    owner.changed.emit()
    QTest.qWait(180)
    assert item("sessionPlaybackMetadata")
    assert not item("sessionPlaybackProgress").isEnabled()
    assert not item("sessionCurrentOutput").isEnabled()
    assert item("sessionCurrentVolume") is None

    # Without a provider link the shortcut row stays, just without attribution.
    owner._session["broadcast"]["playback"]["source_url"] = ""
    owner.changed.emit()
    QTest.qWait(180)
    assert item("sessionPlaybackAttribution") is None
    assert item("sessionPlaybackMetadata")
    owner.transport.playback_output.assert_not_called()
    owner.transport.playback_adjustment.assert_not_called()
    print(f"PASS {width}: passive polling, known/unknown output and volume fences, inline Spotify")

finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
