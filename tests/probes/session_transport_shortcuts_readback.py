"""Probe the live Flow shortcuts with native pointer and held mock jobs."""

import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.ha import Playback
from djconnect_pi.session_transport import SessionBinding, SessionError

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
caps = {"supports_outputs": True, "supports_transfer_or_output_selection": True,
        "supports_volume": True, "supports_seek": True}
sid = "fixture-runtime"
uri = "spotify:track:0000000000000000000001"
item_id = sha256(uri.encode()).hexdigest()[:24]
save_config(config_path, Config(
    # Exercise polling explicitly; unrelated real-time ticks must not race the held jobs.
    session_refresh_seconds=60, paired=True, device_token="fixture", ha_url="https://fixture.invalid",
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


def position(obj, fraction=0.5):
    assert obj is not None
    point = obj.mapToScene(QPointF(obj.width() * fraction, obj.height() / 2)).toPoint()
    assert 0 < point.x() < window.width() and 0 < point.y() < window.height()
    return point


def click(obj, fraction=0.5):
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position(obj, fraction))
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
    volume_loader = popup("sessionVolumeLoader")
    assert (volume_loader.property("item") is not None) == (width == 1200)
    output_loader = popup("sessionOutputLoader")
    assert (output_loader.property("item") is not None) == (width == 1200)
    device = {"name": "Fixture speaker", "id": "test-out", "active": True, "cached": False,
              "is_restricted": False, "supports_volume": True, "volume_percent": 31}
    status = {"success": True, "backend_available": True, "music_backend_available": True,
              "music_backend": "spotify_direct", "music_backend_revision": 4,
              "music_backend_capabilities": caps,
              "playback": {"uri": uri, "has_playback": True, "is_playing": True,
                           "device": device, "volume_percent": 31, "progress_ms": 50_000, "duration_ms": 240_000}}
    owner.transport.active = Mock(side_effect=lambda *_args, **_kw: {
        "success": True, "session": deepcopy(owner._session)})
    owner.transport.playback_status = Mock(return_value=status)
    owner.transport.capabilities = Mock(return_value={})
    owner.transport.playback_seek_offset = Mock(return_value={"success": True})
    owner.transport.playback_command = Mock(return_value={"success": True})
    owner.transport.playback_outputs = Mock(return_value={**status, "devices": [device, {
        "name": "Alternate", "id": "test-other", "active": False, "cached": False, "is_restricted": False,
    }]})
    owner.transport.playback_output = Mock(side_effect=AssertionError("No output writes in this probe"))
    owner.transport.playback_adjustment = Mock(side_effect=AssertionError("No volume writes in this probe"))
    jobs = []
    owner._playback_control.executor = SimpleNamespace(submit=jobs.append, shutdown=lambda **_kw: None)

    def begin_poll():
        submit = backend._session_executor.submit
        submissions = submit.call_count
        owner.poll()
        assert owner.refreshing and owner._passive_runtime_poll
        assert submit.call_count == submissions + 1
        serial, worker = owner._running, submit.call_args.args[0]
        QTest.qWait(120)
        return serial, worker

    def complete_job():
        assert len(jobs) == 1
        jobs.pop()()
        QTest.qWait(120)

    transport = popup("sessionTransportPanel")
    poll_serial, _ = begin_poll()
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
    assert (output_loader.property("item") is not None) == (width == 1200)

    begin_poll()
    click(item("sessionCurrentVolume"))
    assert popup("sessionVolumePanel").property("opened")
    complete_job()
    assert owner.screenState["playback_control"]["volume"]["percent"] == 31
    output_name = item("sessionVolumeOutputName")
    assert output_name.property("text") == "Fixture speaker"
    speaker, slider, percent = [item(name) for name in
                                ("sessionVolumeObservedIcon", "sessionVolumeSlider", "sessionVolumeObserved")]
    assert percent.property("text") == "31%" and slider.height() >= 44
    assert position(item("sessionVolumeHeading")).y() < position(output_name).y() < position(slider).y()
    points = [position(control) for control in (speaker, slider, percent)]
    assert max(p.y() for p in points) - min(p.y() for p in points) <= 1, points
    assert points[0].x() < points[1].x() < points[2].x(), points
    close_popup()
    assert (volume_loader.property("item") is not None) == (width == 1200)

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

    # A transport timeout ends the observation, shows an error and leaves retry available.
    with patch.object(owner.transport, "playback_outputs", side_effect=SessionError("offline")):
        click(item("sessionCurrentOutput"))
        assert item("sessionOutputReadSpinner")
        complete_job()
        assert not item("sessionOutputReadSpinner")
        assert item("sessionOutputStatus").property("text") == backend.tr_key("session_output_unavailable")
        assert item("sessionOutputRead").isEnabled()
        assert not owner.screenState["playback_control"]["outputs"]
    close_popup()

    # A source-confirmed playing/paused change invalidates a held output read's
    # context even when its track, target name and native popup have not changed.
    click(item("sessionCurrentOutput"))
    assert item("sessionOutputReadSpinner")
    owner._session["broadcast"]["playback"]["state"] = "paused"
    owner.changed.emit()
    QTest.qWait(120)
    complete_job()
    assert popup("sessionOutputPanel").property("opened")
    assert not item("sessionOutputReadSpinner") and not owner.screenState["playback_control"]["outputs"]
    notice = item("sessionOutputStatus")
    assert notice is not None and notice.property("text") == backend.tr_key("session_output_unavailable")
    assert item("sessionOutputRead").isEnabled()
    status["playback"]["is_playing"] = False
    click(item("sessionOutputRead"))
    assert item("sessionOutputReadSpinner")
    complete_job()
    assert not item("sessionOutputReadSpinner")
    assert item("sessionOutputChoices").property("count") == 2
    assert owner.screenState["playback_control"]["outputs"]["origin"] == "test-out"
    owner.transport.playback_output.assert_not_called()
    close_popup()
    status["playback"]["is_playing"] = True
    owner._session["broadcast"]["playback"]["state"] = "playing"
    owner.changed.emit()
    QTest.qWait(120)

    # No read or command for a different observed track, even with valid display fields.
    status["playback"]["uri"] = "spotify:track:0000000000000000000002"
    begin_poll()
    click(item("sessionPlaybackProgress"))
    click(item("sessionPlaybackToggle"))
    complete_job()
    owner.transport.playback_command.assert_called_once()
    close_popup()

    status["playback"]["uri"] = uri
    # The refused native command now offers explicit confirmation. Hold its
    # actual owner read while tapping the still-disabled native controls.
    click(item("sessionPlaybackProgress"))
    assert owner.screenState["playback_control"]["status"] == "uncertain"
    click(item("trackArtworkPlaybackRefresh"))
    assert owner.refreshing and not owner._passive_runtime_poll
    held_confirmation = backend._session_executor.submit.call_args.args[0]
    assert not item("sessionPlaybackNext").isEnabled()
    click(item("sessionPlaybackNext"))
    assert not jobs and owner.transport.playback_command.call_count == 1
    confirmation_results = []
    owner._ready.connect(confirmation_results.append)
    held_confirmation()
    QTest.qWait(120)
    assert not owner.refreshing and owner.screenState["playback_control"]["status"] != "uncertain", (
        owner.refreshing, owner._running, owner._view_epoch, owner.screenState["playback_control"]["status"],
        [{key: result.get(key) for key in ("action", "serial", "error", "playback_confirmation", "view_epoch")}
         for result in confirmation_results],
    )
    close_popup()

    # Apple retains the dimmed scrubber when duration is known but seek is unavailable.
    assert not backend.playbackSeekOutputKnown
    click(item("sessionPlaybackProgress"))
    disabled_seek = item("sessionPlaybackPositionSlider")
    assert disabled_seek is not None, "Known-duration playback lost its slider when output was unknown"
    assert not disabled_seek.isEnabled() and disabled_seek.opacity() == 0.55
    assert disabled_seek.property("value") == 50_000
    disabled_height = disabled_seek.height()
    thumb = disabled_seek.property("handle")
    assert thumb.width() > thumb.height() and thumb.property("radius") == thumb.height() / 2
    assert thumb.property("color") == QColor("white")
    click(disabled_seek, 0.75)
    owner.transport.playback_seek_offset.assert_not_called()
    close_popup()

    # Seek actually starts its own readback after the native slider pointer.
    backend.playback = Playback(uri=uri, output_device="Fixture speaker", output_device_id="test-out",
                                output_device_active=True, is_playing=True)
    backend.outputDeviceChanged.emit()
    owner.changed.emit()
    QTest.qWait(120)
    click(item("sessionPlaybackProgress"))
    seek = item("sessionPlaybackPositionSlider")
    assert seek is not None and seek.isEnabled() and seek.opacity() == 1
    assert seek.height() == disabled_height
    thumb = seek.property("handle")
    def grab_pixels(target):
        grab = target.grabToImage()
        for _ in range(25):
            if not (image := grab.image()).isNull():
                return image
            QTest.qWait(20)
        raise AssertionError("Playback scrubber failed to paint")

    image = grab_pixels(thumb)
    assert image.pixelColor(image.width() // 2, image.height() // 2) == QColor("white")
    assert image.pixelColor(0, 0).alpha() == 0
    rail = seek.property("background")
    for mood in ("groove", "party"):
        owner._session["selected_mood"] = mood
        owner.changed.emit()
        QTest.qWait(50)
        image = grab_pixels(rail)
        row = image.height() // 2
        filled = image.pixelColor(image.width() // 10, row)
        remaining = image.pixelColor(image.width() * 9 // 10, row)
        assert filled == QColor("#642c80"), (width, mood, filled.getRgb())
        assert remaining.getRgb() == (255, 255, 255, 46), (width, mood, remaining.getRgb())
    seek_activity = QSignalSpy(item("djSessionScreen").popupInputActivity)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, position(seek, 0.70))
    assert seek_activity.count() == 1
    target = position(seek, 0.75)
    QTest.mouseMove(window, target)
    assert seek_activity.count() == 2 and not jobs
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, target)
    QTest.qWait(120)
    complete_job()
    owner.transport.playback_seek_offset.assert_called_once()
    assert owner.refreshing and not owner._passive_runtime_poll
    assert owner._playback_control._seek_refresh_serial == owner._running
    assert owner.screenState["playback_control"]["pending_seek_position_ms"] > 50_000
    assert not item("sessionPlaybackNext").isEnabled()
    click(item("sessionPlaybackNext"))
    assert not jobs and owner.transport.playback_command.call_count == 1
    assert not item("sessionCurrentOutput").isEnabled() and not item("sessionCurrentVolume").isEnabled()
    owner._session["broadcast"]["playback"]["position_ms"] = 176_000
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(120)
    assert owner.screenState["playback_control"]["pending_seek_position_ms"] == -1
    assert owner.screenState["playback"]["position_ms"] == 176_000
    close_popup()

    # An already-pressed control must not dispatch against a new Session or item.
    original_runtime = deepcopy(owner._session)
    for replaced in ("session", "item"):
        click(item("sessionPlaybackProgress"))
        button = item("sessionPlaybackNext")
        assert button is not None and button.isEnabled()
        point = position(button)
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        if replaced == "session":
            owner._session["session_id"] = "replacement-session"
            owner._session["broadcast"]["session"]["session_id"] = "replacement-session"
        else:
            owner._session["broadcast"]["playback"]["item_id"] = "replacement-item"
        owner.changed.emit()
        QTest.qWait(120)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(120)
        assert not jobs and owner.transport.playback_command.call_count == 1, replaced
        close_popup()
        owner._session = deepcopy(original_runtime)
        owner.changed.emit()
        QTest.qWait(120)

    # Dragging volume starts with a valid lease, then the active output changes.
    click(item("sessionCurrentVolume"))
    complete_job()
    slider = item("sessionVolumeSlider")
    assert slider is not None and slider.isEnabled()
    track = slider.property("background")
    fill, = track.childItems()
    assert fill.width() > 0 and fill.property("color") == QColor("#AA8CFF"), fill.property("color")
    # Keep the mock-read lease and show its disabled visual while an explicit refresh is held.
    owner.refresh(manual=True)
    QTest.qWait(120)
    assert not slider.isEnabled() and fill.property("color") == QColor("#53658F"), fill.property("color")
    owner._set_running()
    owner.changed.emit()
    QTest.qWait(120)
    assert slider.isEnabled()
    point = position(slider, 0.75)
    popup_activity = QSignalSpy(item("djSessionScreen").popupInputActivity)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    assert item("sessionVolumePointer").property("intentLease") >= 0
    assert popup_activity.count() == 1
    QTest.mouseMove(window, position(slider, 0.80))
    assert popup_activity.count() == 2 and not jobs
    backend.playback.output_device_id = "replacement-output"
    owner._session["broadcast"]["playback"]["target_name"] = "New speaker"
    backend.outputDeviceChanged.emit()
    owner.changed.emit()
    QTest.qWait(120)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(120)
    assert not jobs and owner.screenState["playback_control"]["volume"] == {}
    owner.transport.playback_adjustment.assert_not_called()
    backend.playback.output_device_id = "test-out"
    owner._session = deepcopy(original_runtime)
    backend.outputDeviceChanged.emit()
    owner.changed.emit()
    QTest.qWait(120)

    # A slow explicit inventory read must not undo the speaker scroll that
    # finished while its provider job was held. No output mutations are allowed.
    inventory = {**status, "devices": [device] + [
        {"name": f"Speaker {n:02}", "id": f"fixture-speaker-{n:02}", "active": False,
         "cached": False, "is_restricted": False}
        for n in range(24)
    ]}
    with patch.object(owner.transport, "playback_outputs", return_value=inventory):
        click(item("sessionCurrentOutput"))
        complete_job()
        view = item("sessionOutputChoices")
        assert view.property("count") == 25
        panel = popup("sessionOutputPanel")
        source = panel.property("sourceRect")
        edge = panel.property("sourceEdge")
        assert edge in {"top", "bottom"}
        y, h = panel.property("y"), panel.property("height")
        assert y >= panel.property("edgeMargin") and y + h <= window.height() - panel.property("edgeMargin")
        assert y >= source.bottom() if edge == "top" else y + h <= source.top()
        if width == 720:
            navigation = item("bottomNavigationOverlay")
            navigation_top = navigation.mapToScene(QPointF()).y()
            scrolled_source = QRectF(source)
            scrolled_source.moveTop(335)
            panel.setProperty("sourceRect", scrolled_source)
            QTest.qWait(120)
            assert panel.property("y") + panel.property("height") <= navigation_top
            assert view.height() < view.property("contentHeight")
            panel.setProperty("sourceRect", source)
            QTest.qWait(120)
        click(item("sessionOutputRead"))
        assert len(jobs) == 1 and item("sessionOutputReadSpinner")
        assert QMetaObject.invokeMethod(view, "flick", Qt.DirectConnection, Q_ARG(float, 0), Q_ARG(float, -1150))
        for _ in range(80):
            if view.property("contentY") > 160 and not view.property("moving"):
                break
            QTest.qWait(20)
        held_position = view.property("contentY")
        assert held_position > 160 and not view.property("moving")
        complete_job()
        assert popup("sessionOutputPanel").property("opened")
        assert view.property("contentY") == held_position, (width, held_position, view.property("contentY"))
        assert view.property("count") == 25 and not item("sessionOutputReadSpinner")
        for _ in range(3):
            owner._session["broadcast"]["playback"]["position_ms"] += 1_000
            _, apply_poll = begin_poll()
            apply_poll()
            QTest.qWait(120)
            assert not owner.refreshing and view.property("contentY") == held_position
            assert view is item("sessionOutputChoices") and view.property("count") == 25

        # A long touch scroll through the speaker list must keep the display awake.
        blanked = QSignalSpy(window.screenBlankedChanged)
        previous_timeout = backend.cfg.screen_timeout_seconds
        backend.cfg.screen_timeout_seconds = 1
        backend.screenTimeoutChanged.emit()
        assert QMetaObject.invokeMethod(window, "restartIdleTimer")
        QTest.qWait(430)
        touch = QTest.touchEvent(window, QTest.createTouchDevice(), False)
        start = view.mapToScene(QPointF(view.width() / 2, view.height() - 12)).toPoint()
        step = min(40, int((view.height() - 24) / 4))
        touch.press(0, start, window).commit()
        for offset in range(1, 5):
            QTest.qWait(230)
            point = start - type(start)(0, offset * step)
            touch.move(0, point, window).commit()
        touch.release(0, point, window).commit()
        assert blanked.count() == 0 and view.property("contentY") > held_position + 24
        backend.cfg.screen_timeout_seconds = previous_timeout
        backend.screenTimeoutChanged.emit()
        owner.transport.playback_output.assert_not_called()
        close_popup()

    click(item("sessionCurrentVolume"))
    complete_job()
    volume_view = item("sessionVolumeSlider")
    assert volume_view.isEnabled() and volume_view.property("value") == 31
    if width == 720:
        panel = popup("sessionVolumePanel")
        source = panel.property("sourceRect")
        scrolled_source = QRectF(source)
        scrolled_source.moveTop(335)
        panel.setProperty("sourceRect", scrolled_source)
        QTest.qWait(120)
        assert panel.property("y") + panel.property("height") <= navigation_top
        assert volume_view.isEnabled() and volume_view.property("value") == 31
        panel.setProperty("sourceRect", source)
        QTest.qWait(120)
    for _ in range(3):
        owner._session["broadcast"]["playback"]["position_ms"] += 1_000
        _, apply_poll = begin_poll()
        apply_poll()
        QTest.qWait(120)
        assert not owner.refreshing and volume_view is item("sessionVolumeSlider")
        assert volume_view.isEnabled() and volume_view.property("value") == 31
        assert popup("sessionVolumePanel").property("opened")
    close_popup()

    # Artwork without an active speaker opens the same picker with a scoped Ask DJ offer.
    backend.playback.output_device_active = False
    owner._session["broadcast"]["playback"]["state"] = "paused"
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._caps = {
        "capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
        "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1},
    }

    def speaker_offer(binding, request):
        return {
            "success": True,
            "owner_profile_id": binding.resolved_profile_id,
            "client_message_id": request["client_message_id"],
            "conversation": {"schema_version": 1, "input_type": "text", "turn_id": "speaker-turn",
                             "context": {"session_id": sid}, "entry_ids": []},
            "intent": {"intent": "list_outputs"},
            "playback_actions": [{"kind": "output", "command": "set_output", "value": "kitchen",
                                  "device_id": "kitchen", "device_name": "Kitchen",
                                  "backend": "spotify_direct", "active": False}],
        }

    owner.transport.question = Mock(side_effect=speaker_offer)
    owner.transport.timeline = Mock(side_effect=SessionError("unavailable"))
    backend._question_executor.submit.reset_mock()
    owner.changed.emit()
    QTest.qWait(120)
    artwork = item("sessionArtworkPlayback")
    assert artwork is not None and artwork.property("needsSpeaker")
    artwork.forceActiveFocus(Qt.TabFocusReason)
    QTest.keyClick(window, Qt.Key_Space)
    QTest.qWait(120)
    assert popup("sessionOutputPanel").property("speakerChoice")
    backend._question_executor.submit.assert_called_once()
    backend._question_executor.submit.call_args.args[0]()
    QTest.qWait(120)
    choices = item("sessionOutputChoices")
    assert choices is not None and choices.property("count") == 1
    choice = next(row for row in choices.property("contentItem").childItems()
                  if row.objectName() == "sessionOutputChoice-kitchen")
    assert choice.isVisible() and choice.isEnabled() and choice.property("text") == "Kitchen"
    close_popup()
    assert not owner.screenState["playback_control"]["outputs"]
    assert (output_loader.property("item") is not None) == (width == 1200)
    backend.playback.output_device_active = True
    owner._session = deepcopy(original_runtime)
    owner.changed.emit()

    # Explicit/manual refresh and non-owner display remain disabled.
    click(item("sessionRefresh"))
    assert owner.refreshing and not owner._passive_runtime_poll
    assert not item("sessionCurrentOutput").isEnabled()
    assert not item("sessionCurrentVolume").isEnabled()
    owner._set_running()
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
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
