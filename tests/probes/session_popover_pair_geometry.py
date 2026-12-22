"""Verify both playback control surfaces with pointer input and no real playback."""
import os
import sys
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, Qt, QTimer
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

def center(item):
    return item.mapToScene(item.boundingRect().center())


def click(button):
    assert button.isEnabled(), button.objectName()
    QTest.mouseClick(window, Qt.LeftButton, pos=center(button).toPoint())
    QTest.qWait(40)


def verify_seek_glyphs(back, forward):
    def glyph(button):
        content = button.property("contentItem")
        return next(child for child in content.childItems() if child.property("iconName") == button.property("iconName"))

    grabs = [glyph(button).grabToImage() for button in (back, forward)]
    QTest.qWait(120)
    images = [grab.image() for grab in grabs]
    centers = []
    for image in images:
        size = image.width()
        assert size > 20 and size == image.height()
        assert all(image.pixelColor(x, y).alpha() == 0 for x in (0, size - 1) for y in (0, size - 1))
        head = [x for x in range(size) for y in range(size // 6) if image.pixelColor(x, y).alpha() >= 128]
        assert head
        centers.append(sum(head) / len(head) / size)
    assert centers[0] < 0.48 and centers[1] > 0.52, centers


def verify_option_state():
    shuffle = visible("sessionPlaybackShuffle")
    repeat = visible("sessionPlaybackRepeat")

    def confirm_state(shuffle_enabled, repeat_mode):
        observed.update(shuffle=shuffle_enabled, repeat=repeat_mode)
        owner.changed.emit()
        assert shuffle.property("checked") == shuffle_enabled
        assert repeat.property("checked") == (repeat_mode != "off")
        assert repeat.property("iconName") == ("repeat_one" if repeat_mode == "track" else "repeat")

    def configured_icon(button):
        icon_name = button.property("iconName")
        return next(icon for icon in button.property("contentItem").childItems()
                    if icon.property("iconName") == icon_name)

    confirm_state(False, "off")
    for button in (shuffle, repeat):
        tone = configured_icon(button).property("iconColor")
        assert tone.name() == "#ffffff" and abs(tone.alphaF() - 0.68) < 0.01
    confirm_state(True, "track")
    QTest.qWait(50)
    for button in (shuffle, repeat):
        icon = configured_icon(button)
        assert icon.property("iconColor").name() == "#d638f5"
        grab = icon.grabToImage()
        for _ in range(45):
            if not (image := grab.image()).isNull():
                break
            QTest.qWait(20)
        assert not image.isNull()
        assert any(pixel.alpha() > 225 and all(abs(value - expected) <= 5 for value, expected in
                   zip((pixel.red(), pixel.green(), pixel.blue()), (214, 56, 245), strict=True))
                   for x in range(image.width()) for y in range(image.height())
                   if (pixel := image.pixelColor(x, y))), "Selected glyph did not paint in the brand accent"
    confirm_state(False, "context")
    assert configured_icon(shuffle).property("iconColor").name() == "#ffffff"
    assert configured_icon(repeat).property("iconColor").name() == "#d638f5"
    confirm_state(False, "off")


def verify_grid(surface):
    rows = [tuple(visible("sessionPlayback" + name) for name in names) for names in (
        ("SeekBack", "SeekForward"),
        ("Previous", "Toggle", "Next"),
        ("Shuffle", "Repeat"),
    )]
    midpoint = center(rows[1][1]).x()
    for row in rows:
        a, b = center(row[0]), center(row[-1])
        assert a.x() < b.x()
        assert abs((a.x() + b.x()) / 2 - midpoint) <= 1, (surface, a, b, midpoint)
        assert abs(a.y() - b.y()) <= 1
        assert all(button.width() >= 44 for button in row)
    assert center(rows[0][0]).y() < center(rows[1][1]).y() < center(rows[2][0]).y()
    assert not visible_item(window.contentItem(), "sessionArtworkFavorite")
    verify_seek_glyphs(*rows[0])
    for row, commands in zip(rows, (
        ("seek_back_15", "seek_forward_15"), ("previous", "pause", "next"), ("shuffle", "repeat"),
    ), strict=True):
        for button, command in zip(row, commands, strict=True):
            control.start.reset_mock()
            click(button)
            assert control.start.call_args.args == ("fixture-session", item_id, command), control.start.call_args
            assert control.start.call_args.kwargs == {"transport_epoch": 7}
    print(f"{width} {surface}: centered 2–3–2 and seven pointer commands verified", flush=True)


try:
    for _ in range(90):
        if window.isActive() and not visible_item(window.contentItem(), "launchSplash"):
            break
        QTest.qWait(20)
    else:
        raise AssertionError("Session playback surface not ready")
    progress = visible("sessionPlaybackProgress")
    if width == 1200:
        grid = visible("sessionPlaybackGrid")
        metadata = visible("sessionPlaybackMetadata")
        assert grid.property("wideDisplaySplit")
        usable = metadata.property("availableWidth") - grid.property("columnSpacing")
        assert visible("sessionArtworkPlayback").width() == int(usable * 0.4)
    insight = visible("sessionPlaybackInsight")
    favorite = visible("sessionPlaybackFavorite")
    assert abs(center(insight).x() - center(favorite).x()) <= 1
    assert center(insight).y() < center(favorite).y()
    if directory := os.getenv("DJCONNECT_PI_FAVORITE_SNAPSHOT_DIR"):
        assert window.grabWindow().save(str(Path(directory) / f"session-favorite-{width}.png"))
    material = favorite.property("background")
    assert favorite.width() >= 44 and favorite.height() >= 44
    assert material.property("interactive") and material.property("radius") == favorite.height() / 2
    assert favorite.property("iconName") == "heart"
    color = favorite.property("foregroundColor")
    assert color.name().lower() == "#ffffff"
    control.start.reset_mock()
    click(favorite)
    assert control.start.call_args.args == ("fixture-session", item_id, "toggle_favorite")
    assert control.start.call_args.kwargs == {"transport_epoch": 7}
    observed["toggle_favorite"] = True
    owner.changed.emit()
    QTest.qWait(80)
    assert favorite.property("checked") and favorite.property("iconName") == "heart_filled"
    assert favorite.property("foregroundColor") == color

    progress.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Space)
    popup = window.findChild(QObject, "sessionTransportPanel")
    assert popup
    visible("sessionPlaybackToggle")
    QTest.qWait(260)
    assert popup.property("opened")
    edge = popup.property("sourceEdge")
    source = popup.property("sourceRect")
    height = popup.property("height")
    margin = popup.property("edgeMargin")
    gap = popup.property("pointingGap")
    navigation = visible("bottomNavigationOverlay")
    navigation_top = navigation.mapToScene(navigation.boundingRect().topLeft()).y()
    if source.bottom() + gap + height <= navigation_top - 8:
        assert edge == "top"
    elif source.top() - gap - height >= margin:
        assert edge == "bottom"
    else:
        assert edge == ""
    if edge:
        pointer = visible("sessionPlaybackPopoverPointer")
        assert abs(center(pointer).x() - center(progress).x()) <= 2
        assert (center(pointer).y() > center(progress).y()) == (edge == "top")
        if edge == "top":
            assert popup.property("y") >= source.bottom() + gap
        else:
            assert popup.property("y") + height <= source.top() - gap
    else:
        assert not visible_item(window.contentItem(), "sessionPlaybackPopoverPointer")
    assert popup.property("y") >= margin
    assert popup.property("y") + height <= navigation_top
    print(f"{width}: {edge} pointer, opener y={source.top()}–{source.bottom()}, "
          f"popup y={popup.property('y')}, height={popup.property('height')}", flush=True)
    for name in ("sessionPlaybackSeekBack", "sessionPlaybackSeekForward", "sessionPlaybackPrevious",
                 "sessionPlaybackNext", "sessionPlaybackToggle", "sessionPlaybackShuffle", "sessionPlaybackRepeat"):
        button = visible(name)
        assert button.width() >= 44 and button.height() >= 44
    position = visible("sessionTransportPosition")
    assert position.property("text")
    slider = visible("sessionPlaybackPositionSlider")
    first_transport = visible("sessionPlaybackSeekBack")
    assert center(slider).y() < center(position).y() < center(first_transport).y()
    assert slider.isEnabled()
    repeat = visible("sessionPlaybackRepeat")
    repeat.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Tab)
    assert window.activeFocusItem() == slider
    QTest.keyClick(window, Qt.Key_Tab)
    assert window.activeFocusItem() == visible("sessionPlaybackSeekBack")
    QTest.keyClick(window, Qt.Key_Backtab)
    assert window.activeFocusItem() == slider
    verify_option_state()
    tooltip = QQmlExpression(QQmlEngine.contextForObject(favorite), favorite, "ToolTip.visible")
    QTest.qWait(550)
    assert tooltip.evaluate()[0] is False and not tooltip.hasError(), "Favorite hint obscures open playback controls"
    verify_grid("anchored")
    assert QMetaObject.invokeMethod(popup, "close")
    QTest.qWait(260)
    choice_loader = window.findChild(QObject, "sessionToolbarChoiceLoader")
    assert (choice_loader.property("item") is not None) == (width == 1200)
    mood = visible("sessionToolbarMood")
    assert QMetaObject.invokeMethod(mood, "clicked")
    toolbar_pointer = visible("sessionToolbarPopoverPointer")
    QTest.qWait(260)
    assert choice_loader.property("item").property("opened")
    assert toolbar_pointer.property("edge") == "top"
    assert abs(center(toolbar_pointer).x() - center(mood).x()) <= 2
    assert center(toolbar_pointer).y() > center(mood).y()
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(260)
    assert not choice_loader.property("panelVisible")
    assert (choice_loader.property("item") is not None) == (width == 1200)
    presence = visible("sessionToolbarPresence")
    assert QMetaObject.invokeMethod(presence, "clicked")
    assert visible("sessionToolbarPopoverPointer").isVisible()
    assert choice_loader.property("item").property("field") == "presence"
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(260)
    assert not choice_loader.property("panelVisible")
    window.setProperty("activeScreen", "trackinsight")
    insight_mood = visible("trackInsightSessionMoodToggle")
    QTest.qWait(160)
    assert QMetaObject.invokeMethod(insight_mood, "clicked")
    assert visible("sessionToolbarPopoverPointer").isVisible()
    assert choice_loader.property("item").property("fromTrackInsight")
    window.setProperty("activeScreen", "session")
    QTest.qWait(260)
    assert not choice_loader.property("panelVisible")
    assert (choice_loader.property("item") is not None) == (width == 1200)
    click(visible("sessionExpandTrackArtwork"))
    click(visible("trackArtworkControlsToggle"))
    verify_option_state()
    verify_grid("artwork")
    assert not visible_item(visible("trackArtworkTransportControls"), "sessionPlaybackFavorite")
    owner.transport.playback_command.assert_not_called()
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
