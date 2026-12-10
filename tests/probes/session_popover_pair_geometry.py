"""Measure both columns in the actual Pi Session view with no real playback."""
import sys
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPointF, Qt, QTimer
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
backend.cfg.music_backend_capabilities.update(supports_favorites=True)
backend.playback.output_device_id = "fixture-speaker"
owner._session["broadcast"]["playback"]["target_name"] = "Fixture speaker"
control = owner._playback_control
real_snapshot = control.snapshot
observed = {"toggle_favorite": False}
control.snapshot = lambda: {
    **real_snapshot(), "available": True, "enabled": True, "transport_epoch": 7,
    "overlay_commands": ["toggle_favorite", "seek_to", "seek_back_15", "seek_forward_15", "shuffle", "repeat"], "overlay_state": observed,
    "overlay_output": backend.outputDeviceId,
}
control.start = Mock(return_value=True)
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
    progress = visible("sessionPlaybackProgress")
    progress.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Space)
    midpoint = visible("sessionPlaybackToggle").mapToScene(visible("sessionPlaybackToggle").boundingRect().center()).x()
    pairs = [tuple(visible(name) for name in names) for names in (
        ("sessionPlaybackSeekBack", "sessionPlaybackSeekForward"),
        ("sessionPlaybackShuffle", "sessionPlaybackRepeat"),
    )]
    def center(item):
        return item.mapToScene(item.boundingRect().center())
    for left, right in pairs:
        a, b = center(left), center(right)
        print(f"{width}: center={midpoint:g}, centers={a.x():g},{b.x():g}, width={left.width():g}, gap={b.x()-a.x()-left.width():g}", flush=True)
    if "--assert-pairs" in sys.argv:
        QTest.qWait(260)
        popup = window.findChild(QObject, "sessionTransportPanel")
        assert popup and popup.property("opened")
        edge = popup.property("sourceEdge")
        if edge:
            pointer = visible("sessionPlaybackPopoverPointer")
            assert edge in {"top", "bottom"}
            assert abs(center(pointer).x() - center(progress).x()) <= 2
            assert (center(pointer).y() > center(progress).y()) == (edge == "top")
        else:
            assert width == 720
            assert popup.property("belowSource") > popup.property("lastTop")
            assert popup.property("aboveSource") < popup.property("edgeMargin")
            assert not visible_item(window.contentItem(), "sessionPlaybackPopoverPointer")
        for left, right in pairs:
            a, b = center(left), center(right)
            assert abs((a.x()+b.x())/2 - midpoint) <= 1
            assert left.parentItem() == right.parentItem()
            assert abs(right.x()-left.x()-left.width()-14) <= 1
            assert abs(a.y()-b.y()) <= 1
            assert left.width() >= 44 and right.width() >= 44
        for button, command in zip(pairs[0], ("seek_back_15", "seek_forward_15"), strict=True):
            assert button.isEnabled(), command
            control.start.reset_mock()
            actual_press = button.mapToScene(QPointF(8, button.height()/2)).toPoint()
            QTest.mouseClick(window, Qt.LeftButton, pos=actual_press)
            assert control.start.call_args.args[:3] == ("fixture-session", item_id, command), control.start.call_args
        popup = window.findChild(QObject, "sessionTransportPanel")
        assert popup and QMetaObject.invokeMethod(popup, "close")
        mood = visible("sessionToolbarMood")
        assert QMetaObject.invokeMethod(mood, "clicked")
        toolbar_pointer = visible("sessionToolbarPopoverPointer")
        QTest.qWait(260)
        assert toolbar_pointer.property("edge") == "top"
        assert abs(center(toolbar_pointer).x() - center(mood).x()) <= 2, (center(toolbar_pointer), center(mood), toolbar_pointer.property("anchorX"), toolbar_pointer.x())
        assert center(toolbar_pointer).y() > center(mood).y()
    owner.transport.playback_command.assert_not_called()
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
