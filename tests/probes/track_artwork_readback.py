"""Exercise the real Session artwork overlay with synthetic playback observations."""

import sys
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_horizon_preview import HorizonPreviewArtwork
from djconnect_pi.session_playback_artwork import rounded_inline_cover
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
rounded_only = "--rounded-cover-only" in sys.argv
horizon_only = "--horizon-cover-only" in sys.argv
if rounded_only or horizon_only:
    fixture_cover = config_path.with_name(f"inline-cover-{width}.png")
    image = QImage(128, 128, QImage.Format_RGB32)
    image.fill(QColor("#27bc47"))
    assert image.save(str(fixture_cover))
    fixture_cover_item = owner._session["broadcast"]["playback"]["item_id"]
    rounded_source = rounded_inline_cover(image, compact=width == 720)
    owner._playback_artwork.snapshot = lambda: {
        "source": fixture_cover.as_uri(), "inline_source": rounded_source,
        "session_id": "fixture-session", "item_id": fixture_cover_item,
    }
if horizon_only:
    owner._caps = {"capabilities": {"session_forecast": True}, "contract_versions": {"session_forecast": 1}}
    owner._session["broadcast"]["session"]["runtime_state"] = "active"
    current_url = "https://open.spotify.com/track/" + "0" * 21 + "1"
    next_url = "https://open.spotify.com/track/" + "0" * 21 + "2"
    preview_id = "a" * 64
    path = "/api/djconnect/v1/image_proxy/" + "X" * 24
    preview = {"preview_id": preview_id, "source_url": next_url, "title": "Synthetic next track",
               "text": "Next fixture", "artist": "Next artist"}
    projection = {
        "state": "ready", "sections": [{"id": "current", "claim_type": "current", "title": "Nu"}],
        "source_url": current_url, "up_next": preview,
        "now_playing": {"title": "Manual artwork", "artist": "Synthetic artist"},
    }
    # Keep production QML scope matching; inject a single captured owner forecast.
    owner._forecast_view = lambda *args: projection
    image = QImage(450, 450, QImage.Format.Format_RGB32)
    image.fill(QColor("#166c9c"))
    encoded = QBuffer()
    assert encoded.open(QIODevice.OpenModeFlag.WriteOnly) and image.save(encoded, "PNG")
    body = bytes(encoded.data())
    headers = {"Content-Type": "image/png", "Content-Length": str(len(body))}
    client = Mock()
    client.get.return_value = nullcontext(SimpleNamespace(
        status_code=200, headers=headers, iter_content=lambda size: (body,),
    ))
    lease = {"path": path, "session_id": "fixture-session", "preview_id": preview_id, "source_url": next_url}
    with patch("djconnect_pi.session_forecast_image.requests.Session", return_value=nullcontext(client)):
        pixels = owner._horizon_artwork.fetch(owner.transport.binding(), lease, lambda: True)
    client.get.assert_called_once()
    public = HorizonPreviewArtwork.public_pixels(SimpleNamespace(desired=lease), pixels)
    owner._horizon_artwork.snapshot = lambda: public.copy()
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


def rounded_cover_case():
    def image_ready(image):
        return image is not None and QQmlExpression(
            QQmlEngine.contextForObject(image), image, "status === Image.Ready",
        ).evaluate() == (True, False)

    frame = wait_until(lambda: item("sessionTrackArtworkFrame"))
    inline_cover = wait_until(lambda: (cover if image_ready(cover := item("sessionTrackArtwork")) else None))
    QTest.qWait(250)
    grab = inline_cover.grabToImage()
    assert grab is not None
    rounded = wait_until(lambda: (img if not (img := grab.image()).isNull() else None))
    assert rounded.width() > 80 and rounded.height() > 80
    assert abs(rounded.width() - rounded.height()) <= 1
    assert rounded.pixelColor(rounded.width() // 2, rounded.height() // 2).name() == "#27bc47", rounded.pixelColor(rounded.width() // 2, rounded.height() // 2).getRgb()
    for x in (0, rounded.width() - 1):
        for y in (0, rounded.height() - 1):
            assert rounded.pixelColor(x, y).alpha() == 0, (width, x, y)
    assert frame.width() > inline_cover.width() and frame.height() > inline_cover.height()

    def rest():
        assert not frame.property("breathes") and frame.property("scale") == 1
        QTest.qWait(150)
        assert frame.property("scale") == 1

    def fresh_status(playing):
        at = monotonic()
        owner.record_artwork_status(owner.artwork_status_ticket(), at, at, {
            "success": True, "backend_available": True, "music_backend_available": True,
            "music_backend": "spotify_direct", "music_backend_revision": 0,
            "playback": {"uri": backend.playback.uri, "has_playback": True, "is_playing": playing,
                         "device": {"id": "fixture-device", "name": "Fixture speaker", "active": True}},
        })

    backend.playback.is_playing = True
    backend.playingChanged.emit()
    rest()  # A paired broadcast/local indicator is not the qualified status.
    subject = ("binding", 1, ("fixture-session", backend.trackInsightPlaybackItemId, "",
                             "spotify_direct", 0, "Fixture speaker"), "fixture-device")
    control = owner._playback_control
    with patch.object(control, "_artwork_status_scope", return_value=subject):
        control.sync_artwork_presentation()
        fresh_status(True)
        wait_until(lambda: frame.property("scale") < 0.999, 1200)
        assert frame.property("scale") >= 0.97
        if width == 720:
            scales = []

            def sample_scale():
                scales.append(frame.scale())

            frame.scaleChanged.connect(sample_scale)
            QTest.qWait(640)
            frame.scaleChanged.disconnect(sample_scale)
            assert 0 < len(scales) <= 12, len(scales)
        playback = owner._session["broadcast"]["playback"]
        playback["state"] = "paused"
        owner.changed.emit()
        rest()  # Pause wins immediately even while last fresh status is still playing.
        assert image_ready(item("sessionTrackArtwork"))
        playback["state"] = "playing"
        owner.changed.emit()
        fresh_status(False)
        rest()
        fresh_status(True)
        wait_until(lambda: frame.property("scale") < 0.999, 1200)
        motion = QQmlExpression(QQmlEngine.contextForObject(frame), frame, "GlassStyle.reduceMotion = true")
        assert motion.evaluate() == (True, False)
        rest()
        motion.setExpression("GlassStyle.reduceMotion = false")
        assert motion.evaluate() == (False, False)
        fresh_status(True)
        wait_until(lambda: frame.property("scale") < 0.999, 1200)
        scroller = item("sessionHistoryScroll").property("contentItem")
        original_offset = scroller.property("contentY")
        tile_bottom = frame.mapToItem(scroller, QPointF(0, frame.height())).y()
        scroller.setProperty("contentY", original_offset + tile_bottom + 40)
        rest()
        assert not frame.property("active") and inline_cover.property("source").isEmpty()
        assert item("sessionPlaybackVinyl") is None
        scroller.setProperty("contentY", original_offset)
        wait_until(lambda: image_ready(inline_cover))
        fresh_status(True)
        wait_until(lambda: frame.property("scale") < 0.999, 1200)
        window.setProperty("screenBlanked", True)
        rest()
        assert frame.property("active") is False
        assert inline_cover.property("source").isEmpty()
        window.setProperty("screenBlanked", False)
        wait_until(lambda: image_ready(inline_cover))
        window.setProperty("activeScreen", "more")
        QTest.qWait(150)
        assert frame.property("active") is False
        assert inline_cover.property("source").isEmpty()

    print(f"{width}: rounded alpha corners and playing-only artwork breathing verified")


try:
    wait_until(lambda: window.isActive() and not item("launchSplash"))
    if rounded_only:
        rounded_cover_case()
        sys.exit(0)
    if horizon_only:
        click(window, wait_until(lambda: item("sessionForecastMode")))
        current = wait_until(lambda: item("sessionForecastCurrentArtwork"))
        upcoming = wait_until(lambda: item("sessionHorizonUpNextArtwork"))
        for art, color in ((current, "#27bc47"), (upcoming, "#166c9c")):
            grab = art.grabToImage()
            pixels = wait_until(lambda grab=grab: (result if not (result := grab.image()).isNull() else None))
            assert pixels.pixelColor(pixels.width() // 2, pixels.height() // 2).name() == color
            for x in (0, pixels.width() - 1):
                for y in (0, pixels.height() - 1):
                    assert pixels.pixelColor(x, y).alpha() == 0
        next_title = item("sessionHorizonUpNextTitle")
        next_intro = item("sessionHorizonUpNextIntro")
        assert next_intro and next_intro.property("text") == preview["text"]
        assert abs(next_intro.mapToScene(QPointF()).x() - next_title.mapToScene(QPointF()).x()) < 1, (next_intro.mapToScene(QPointF()), next_title.mapToScene(QPointF()))
        assert next_intro.mapToScene(QPointF()).x() > upcoming.mapToScene(QPointF()).x() + upcoming.width()
        notice = item("sessionForecastNotice")
        assert notice and notice.isVisible()
        # A stale preview rendition cannot borrow the new track or attribution link.
        preview["source_url"] = "https://open.spotify.com/track/" + "0" * 21 + "9"
        owner.changed.emit()
        wait_until(lambda: not item("sessionHorizonUpNextArtwork"))
        assert item("sessionForecastCurrentArtwork") and item("sessionHorizonUpNextTitle")
        owner.transport.playback_command.assert_not_called()
        sys.exit(0)
    cover = wait_until(lambda: item("sessionArtworkPlayback"))
    expand = wait_until(lambda: item("sessionExpandTrackArtwork"))
    metadata = wait_until(lambda: item("sessionPlaybackMetadata"))
    assert 0 < cover.width() <= metadata.property("availableWidth") / 2

    vinyl = wait_until(lambda: item("sessionPlaybackVinyl"))
    record = visible_item(vinyl, "vinylRecord")
    assert record is not None and record.property("rotation") == 0
    cached_rotation = QQmlExpression(QQmlEngine.contextForObject(record), record, "layer.enabled")
    assert cached_rotation.evaluate() == (False, False)
    backend.playback.is_playing = True
    backend.playingChanged.emit()
    wait_until(lambda: record.property("rotation") > 0, 1000)
    assert cached_rotation.evaluate() == (width == 720, False)
    rotation_updates = []

    def sample_rotation():
        rotation_updates.append(record.rotation())

    record.rotationChanged.connect(sample_rotation)
    QTest.qWait(640)
    record.rotationChanged.disconnect(sample_rotation)
    assert 0 < len(rotation_updates) <= 23, len(rotation_updates)
    backend.playback.is_playing = False
    backend.playingChanged.emit()
    paused_rotation = record.property("rotation")
    QTest.qWait(150)
    assert record.property("rotation") == paused_rotation
    assert cached_rotation.evaluate() == (False, False)
    backend.playback.is_playing = True
    backend.playingChanged.emit()
    wait_until(lambda: record.property("rotation") > paused_rotation, 1000)
    motion = QQmlExpression(QQmlEngine.contextForObject(record), record, "GlassStyle.reduceMotion = true")
    assert motion.evaluate() == (True, False)
    reduced_rotation = record.property("rotation")
    QTest.qWait(150)
    assert record.property("rotation") == reduced_rotation
    assert cached_rotation.evaluate() == (False, False)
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
    QTest.qWait(3100)
    with patch.object(owner, "playbackCommand", return_value=True) as command:
        click(window, item("sessionPlaybackNext"))
        command.assert_called_once()
        assert command.call_args.args[2] == "next"
        QTest.qWait(2350)
        assert controls()
        wait_until(lambda: not controls(), 4000)
        assert overlay()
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
