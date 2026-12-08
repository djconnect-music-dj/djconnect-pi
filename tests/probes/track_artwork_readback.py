"""Exercise the real Session artwork overlay with synthetic playback observations."""

import sys
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_playback_control import reference


def visible_item(parent, name):
    if parent.objectName() == name and parent.isVisible():
        return parent
    for child in parent.childItems():
        match = visible_item(child, name)
        if match is not None:
            return match
    return None


def wait_until(predicate, timeout_ms=10_000):
    for _ in range(max(1, timeout_ms // 50)):
        result = predicate()
        if result:
            return result
        QTest.qWait(50)
    raise AssertionError(f"Artwork did not reach expected state in {timeout_ms} ms")


def click(window, target):
    assert target and target.isVisible() and target.isEnabled()
    point = target.mapToScene(target.boundingRect().center()).toPoint()
    assert 0 <= point.x() < window.width() and 0 <= point.y() < window.height()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    QTest.qWait(80)


width, config_path = int(sys.argv[1]), Path(sys.argv[2])
height = 720 if width == 720 else 1920
root = Path(__file__).resolve().parents[2]
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
save_config(config_path, Config(
    language="nl", paired=True, device_token="synthetic",
    device_id="djconnect-raspberry-pi-fixture", ha_url="https://fixture.invalid",
    release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    log_file=str(config_path.with_suffix(".log")), screen_timeout_seconds=0,
    active_profile_id="owner", explicit_profile_id="owner",
    active_profile_type="personal", active_profile_privacy_mode="private",
    music_backend="spotify_direct", music_backend_available=True,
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
owner._session = {
    "session_id": "fixture-session",
    "runtime_state": "active",
    "selected_mood": "groove",
    "broadcast": {"session": {"session_id": "fixture-session"}},
}


def observe_track(number, title, *, session=True):
    uri = f"spotify:track:{number:022}"
    if session:
        owner._session["broadcast"]["playback"] = {
            "item_id": sha256(uri.encode()).hexdigest()[:24],
            "state": "playing", "title": title, "artist": "Synthetic artist",
            "source_url": "", "updated_at": "2026-11-30T10:00:00Z",
        }
        owner.changed.emit()
    backend.playback.uri = uri
    backend.playback.title = title
    backend.titleChanged.emit()
    backend.trackInsightPlaybackItemChanged.emit()


observe_track(1, "Manual artwork")
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(root / "src/djconnect_pi/qml/Main.qml"))
assert engine.rootObjects()
window = engine.rootObjects()[0]
window.setWidth(width)
window.setHeight(height)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def item(name):
    return visible_item(window.contentItem(), name)


def controls():
    return item("trackArtworkTransportControls")


def overlay():
    return item("trackArtworkOverlay")


def reveal_controls():
    def rendered_toggle():
        toggle = item("trackArtworkControlsToggle")
        return toggle if toggle and toggle.width() > 0 and toggle.height() > 0 else None

    toggle = wait_until(rendered_toggle)
    QTest.qWait(150)
    click(window, toggle)
    assert window.property("trackArtworkControlsOpen")
    wait_until(controls)


def observe_control_timeout():
    QTest.qWait(4_000)
    assert controls()
    wait_until(lambda: not controls(), 3_000)
    assert overlay()


def assert_transport_help(name, label):
    button = wait_until(lambda: item(name))
    QTest.mouseMove(window, button.mapToScene(button.boundingRect().center()).toPoint())
    tooltip = QQmlExpression(QQmlEngine.contextForObject(button), button, "ToolTip.visible ? ToolTip.text : ''")
    wait_until(lambda: tooltip.evaluate() == (label, False), 1_000)


try:
    wait_until(lambda: window.isActive() and not item("launchSplash"))
    cover = wait_until(lambda: item("sessionArtworkPlayback"))
    expand = wait_until(lambda: item("sessionExpandTrackArtwork"))
    metadata = wait_until(lambda: item("sessionPlaybackMetadata"))
    assert 0 < cover.width() <= metadata.property("availableWidth") / 2

    vinyl = wait_until(lambda: item("sessionPlaybackVinyl"))
    record = visible_item(vinyl, "vinylRecord")
    assert record is not None and record.property("rotation") == 0
    backend.playback.is_playing = True
    backend.playingChanged.emit()
    wait_until(lambda: record.property("rotation") > 0, 1000)
    backend.playback.is_playing = False
    backend.playingChanged.emit()
    paused_rotation = record.property("rotation")
    QTest.qWait(150)
    assert record.property("rotation") == paused_rotation
    backend.playback.is_playing = True
    backend.playingChanged.emit()
    wait_until(lambda: record.property("rotation") > paused_rotation, 1000)
    motion = QQmlExpression(QQmlEngine.contextForObject(record), record, "GlassStyle.reduceMotion = true")
    assert motion.evaluate() == (True, False)
    reduced_rotation = record.property("rotation")
    QTest.qWait(150)
    assert record.property("rotation") == reduced_rotation
    backend.playback.is_playing = False
    backend.playingChanged.emit()
    motion.setExpression("GlassStyle.reduceMotion = false")
    assert motion.evaluate() == (False, False)

    click(window, expand)
    assert window.property("trackArtworkOpen"), (
        expand.mapToScene(expand.boundingRect().center()), window.property("trackArtworkViewOpen"),
    )
    wait_until(overlay)
    assert not controls()
    backend.cfg.music_backend_capabilities.update(supports_repeat=True, supports_shuffle=True, supports_seek=True)
    backend.playback.output_device_id = "fixture-speaker"
    owner._session["broadcast"]["playback"]["target_name"] = "Fixture speaker"
    owner._playback_control.overlay_state = {
        "context": (reference(owner), owner.transport.binding()),
        "output_id": backend.outputDeviceId,
        "repeat": "off",
        "shuffle": False,
    }
    owner.changed.emit()
    reveal_controls()
    assert_transport_help("sessionPlaybackRepeat", "Herhaal uit. Tik voor Herhaal 1.")
    assert_transport_help("sessionPlaybackShuffle", "Shuffle uit")
    assert_transport_help("sessionPlaybackNext", "Volgend nummer")
    assert_transport_help("sessionPlaybackSeekBack", "15 seconden terug")
    toggle = item("trackArtworkControlsToggle")
    edge = toggle.mapToScene(QPointF(4, toggle.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, edge)
    assert not window.property("trackArtworkControlsOpen")
    assert overlay()
    reveal_controls()
    observe_control_timeout()
    reveal_controls()
    observe_control_timeout()
    reveal_controls()
    observe_track(2, "Replacement artwork")
    wait_until(lambda: not controls())
    assert item("expandedTrackTitle").property("text") == "Replacement artwork"
    click(window, item("closeTrackArtwork"))
    wait_until(lambda: not overlay())

    backend.playbackTrackChanged.emit()
    wait_until(overlay)
    assert not controls()
    QTest.qWait(3_500)
    assert overlay() and not controls()
    reveal_controls()
    observe_control_timeout()
    click(window, item("closeTrackArtwork"))
    wait_until(lambda: not overlay())

    observe_track(3, "Different playback context", session=False)
    backend.playbackTrackChanged.emit()
    wait_until(overlay)
    assert not controls() and not item("trackArtworkControlsToggle").isEnabled()
    placeholder = item("expandedTrackArtworkPlaceholder")
    assert placeholder is not None
    ready_when_placeholder_hides = []

    def observe_placeholder():
        if not placeholder.isVisible():
            canvas = item("expandedTrackArtworkCanvas")
            ready_when_placeholder_hides.append(bool(canvas and canvas.property("contentPainted")))

    placeholder.visibleChanged.connect(observe_placeholder)
    for index, color in enumerate(("#247af9", "#bb1979")):
        image = QImage(32, 32, QImage.Format_RGB32)
        image.fill(QColor(color))
        path = config_path.with_name(f"overlay-cover-{index}.png")
        assert image.save(str(path))
        backend.playback.image_url = QUrl.fromLocalFile(str(path)).toString()
        backend.imageUrlChanged.emit()
        assert placeholder.isVisible()
        wait_until(lambda: not placeholder.isVisible())
    assert ready_when_placeholder_hides == [True, True]
    point = item("trackArtworkControlsToggle").mapToScene(
        item("trackArtworkControlsToggle").boundingRect().center(),
    ).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    assert not controls()
    backend.cfg.active_profile_id = "different-profile"
    backend.cfg.explicit_profile_id = "different-profile"
    backend.profileChanged.emit()
    wait_until(lambda: not overlay())
    owner.transport.playback_command.assert_not_called()
finally:
    backend.shutdown()
    delete(window)
    delete(engine)
    delete(backend)
