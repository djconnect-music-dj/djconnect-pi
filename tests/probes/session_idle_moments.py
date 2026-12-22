"""Verify Moments from the idle avatar after Flow already has contributions."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.requested_moments import ACTION_OPERATIONS, READ_OPERATIONS
from djconnect_pi.session_transport import SessionBinding

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
playing = len(sys.argv) > 3
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession
if playing:
    cover = config_path.with_name("cover.svg")
    cover.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
                     '<rect width="100" height="100" fill="#3266ba"/></svg>')
    owner._playback_artwork.snapshot = lambda: {
        "source": cover.as_uri(), "inline_source": cover.as_uri(),
        "session_id": "fixture-idle", "item_id": "playing-track",
    }

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def find_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if match := find_item(child, name):
            return match
    return None


try:
    QTest.qWait(1200)
    sid = "fixture-idle"
    owner._session = {
        "session_id": sid, "runtime_state": "active", "selected_mood": "groove",
        "broadcast": {
            "session": {"session_id": sid, "runtime_state": "active"},
            "native_delivery": {"schema_version": 1, "session_id": sid, "revision": "fixture",
                "revocation_scope": "session", "current_moment_id": None, "current_silence_moment_id": None},
        },
    }
    owner._caps = {"ask_dj_moments": {"available": True, "contract_version": 1,
                                     "owner_only": True, "client_types": ["raspberry_pi"]}}
    if playing:
        owner._session["broadcast"]["playback"] = {
            "state": "playing", "item_id": "playing-track", "title": ("Current track with long metadata " * 6).strip(),
            "artist": "Fixture artist", "album": ("Fixture album with long metadata " * 3).strip(), "target_name": "Fixture room",
            "source_url": "https://open.spotify.com/track/0123456789012345678901",
            "updated_at": "2026-12-08T17:00:00Z", "position_ms": 31000, "duration_ms": 233000,
        }
    owner._caps.update(
        capabilities={"session_conversation_history": True, "session_flow_text_search": True,
                      "ask_dj_contextual_dialogue": playing},
        contract_versions={"session_history_entries": 2, "session_flow_text_search": 1,
                           "ask_dj_contextual_dialogue": 1},
    )
    if playing:
        for capability, version in (("session_start_actions", 2),
                                    ("session_first_play_surprise_mix", 3),
                                    ("session_for_you_manual_open", 1)):
            owner._caps["capabilities"][capability] = True
            owner._caps["contract_versions"][capability] = version
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._loaded = True
    owner._retained_flow = [{
        "kind": "dj_moment", "entry_id": "retained-fixture", "session_id": sid, "order": 1,
        "text": "Bewaarde bijdrage", "title": "Bewaarde bijdrage",
        "occurred_at": "2026-12-07T18:00:00Z", "retained_until": "9999-01-01T00:00:00Z",
    }]
    owner.changed.emit()
    QTest.qWait(200)
    assert owner.state["current_moment_idle"] and bool(owner.state["playback"].get("item_id")) == playing
    assert owner.state["retained_flow"] and owner.requestedMoments.available
    avatar = find_item(window.contentItem(), "sessionWaitingAvatar")
    assert avatar is not None and avatar.property("momentsAvailable"), "Idle avatar missing with retained Flow"
    if playing:
        def assert_transparent_persona(item, artifact):
            capture = config_path.with_name(f"{artifact}-{width}.png")
            grab = QQmlExpression(QQmlEngine.contextForObject(item), item,
                f"grabToImage(function(result) {{ result.saveToFile({json.dumps(str(capture))}); }})")
            assert grab.evaluate() == (True, False)
            for _ in range(30):
                if capture.is_file():
                    break
                QTest.qWait(30)
            image = QImage(str(capture))
            assert not image.isNull()
            def alpha(x, y):
                return image.pixelColor(round(x * image.width()), round(y * image.height())).alpha()
            assert alpha(0.29, 0.53) == 0, "Avatar should not dim the card between headset and waveform"
            assert alpha(0.49, 0.53) > 180, "The waveform must still paint"

        assert_transparent_persona(avatar, "avatar-flow")
        end = find_item(window.contentItem(), "sessionCompactEnd")
        assert end is not None
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         end.mapToScene(end.boundingRect().center()).toPoint())
        QTest.qWait(180)
        confirm_avatar = find_item(window.contentItem(), "sessionEndAvatar")
        assert confirm_avatar is not None
        assert_transparent_persona(confirm_avatar, "avatar-end")
        cancel = find_item(window.contentItem(), "sessionEndCancelAction")
        assert cancel is not None
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         cancel.mapToScene(cancel.boundingRect().center()).toPoint())
        QTest.qWait(180)
        assert find_item(window.contentItem(), "sessionEndAvatar") is None
        print(f"PASS width {width}: Flow and End avatar pixels transparent between vector strokes")
    if not playing:
        hint = find_item(window.contentItem(), "sessionWaitingStartHint")
        assert hint is not None and hint.height() > 0
        assert hint.property("text") == backend.t(
            "session_start_here_ask" if owner.state["composer_available"] else "session_start_here_music"
        )
        assert "gewenste luidspreker in je muziekapp" in hint.property("text").lower()
        assert find_item(window.contentItem(), "sessionCurrentOutput") is None
    owner.transport.moments_context = Mock(return_value={
        "success": True, "ask_dj_moments": owner._caps["ask_dj_moments"], "operation_epoch": "fixture-epoch",
        "read_operations": sorted(READ_OPERATIONS), "http_operations": sorted(ACTION_OPERATIONS),
    })
    owner.transport.moments_read = Mock(return_value={
        "success": True, "contract_version": 1, "session_id": sid,
        "types": [{"type_id": "session", "moment_type": "session", "order": 0, "available": True,
                   "label": {lang: "Over de sessie" for lang in ("nl", "de", "en", "es", "fr")},
                   "subject": {"subject_ref": "fixture-session", "title": "Over de sessie", "subtitle": "Huidige luistersessie"}}],
    })
    compact = width == 720
    owner.transport.moments_action = Mock(side_effect=AssertionError("A catalogue read must not submit a Moment"))
    owner.transport.open_for_you = Mock(side_effect=AssertionError("Opening the catalogue must not prepare Voor jou"))
    backend._session_executor.submit.reset_mock()
    touch = QTest.createTouchDevice() if playing else None

    def click_at(point):
        if touch:
            QTest.touchEvent(window, touch).press(0, point, window).commit()
            QTest.qWait(40)
            QTest.touchEvent(window, touch).release(0, point, window).commit()
        else:
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

    def center(item):
        return item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()

    overflow = find_item(window.contentItem(), "sessionToolbarMore")
    if compact:
        assert overflow is not None and owner.state["search_available"]
        click_at(center(overflow))
        QTest.qWait(170)
        search_action = find_item(window.contentItem(), "sessionMoreSearch")
        assert search_action is not None, "Current session search remains in Overflow"
        actions = {child.property("text") for child in search_action.parentItem().childItems()}
        assert backend.t("session_history") not in actions
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(150)
        assert find_item(window.contentItem(), "sessionMoreSearch") is None
    else:
        assert overflow is None
    assert window.property("activeScreen") == "session"

    if playing:
        connection = find_item(window.contentItem(), "sessionToolbarConnection")
        assert connection is not None
        connection_loader = window.findChild(QObject, "sessionConnectionInfoLoader")
        assert connection_loader is not None
        assert (connection_loader.property("item") is not None) == (not compact)
        click_at(center(connection))
        QTest.qWait(170)
        info = find_item(window.contentItem(), "sessionConnectionAbout")
        icon = find_item(window.contentItem(), "connectionAboutGlyph")
        status = find_item(window.contentItem(), "connectionAboutStatus")
        assert info is not None and info.height() >= 48 and status is not None and icon is not None
        assert icon.property("iconName") == "info" and center(icon).x() > center(status).x()
        assert find_item(window.contentItem(), "sessionConnectionAiCosts") is None
        click_at(center(icon))
        QTest.qWait(200)
        about = find_item(window.contentItem(), "aboutPanel")
        assert about is not None
        assert find_item(window.contentItem(), "aboutAiCosts") is not None
        click_at(center(find_item(window.contentItem(), "aboutClose")))
        QTest.qWait(170)
        assert not about.isVisible() and window.property("activeScreen") == "session"
        assert not connection_loader.property("panelVisible")
        assert (connection_loader.property("item") is not None) == (not compact)
        click_at(center(connection))
        QTest.qWait(170)
        assert connection_loader.property("panelVisible")
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(170)
        assert not connection_loader.property("panelVisible")
        backend._session_executor.submit.reset_mock()
        print(f"PASS width {width}: active Session connection opens Over from one trailing info action")

    assert find_item(window.contentItem(), "sessionCompactMomentsAvatar") is None
    if playing:
        dock = find_item(window.contentItem(), "sessionComposerDock")
        art = find_item(window.contentItem(), "sessionTrackArtwork")
        scroll = find_item(window.contentItem(), "sessionHistoryScroll")
        assert dock and art and scroll
        assert art.width() > 0 and art.property("source").toLocalFile() == str(cover)
        playback = owner._session["broadcast"]["playback"]
        playback["state"] = "paused"
        owner.changed.emit()
        QTest.qWait(120)
        paused_detail = find_item(window.contentItem(), "sessionWaitingPausedDetail")
        assert paused_detail and paused_detail.property("text") == backend.t("session_playback_paused_detail")
        paused_bottom = paused_detail.mapToScene(QPointF(0, paused_detail.height())).y()
        dock_top = dock.mapToScene(QPointF()).y()
        assert paused_bottom < dock_top, (paused_bottom, dock_top)
        assert find_item(window.contentItem(), "sessionPlaybackTitle").property("text") == playback["title"]
        playback["state"] = "playing"
        owner.changed.emit()
        QTest.qWait(120)
        if compact:
            assert center(avatar).y() >= dock.mapToScene(QPointF()).y()
            assert scroll.mapToScene(QPointF(0, scroll.height())).y() > dock.mapToScene(QPointF()).y()
            flick = scroll.property("contentItem")
            assert flick.property("bottomMargin") > scroll.height() - dock.mapToScene(QPointF()).y()
            flick.setProperty("contentY", flick.property("contentY") + 170)
            QTest.qWait(120)
            assert center(avatar).y() < dock.mapToScene(QPointF()).y()
        assert avatar.isEnabled()
    if playing and (snapshots := os.getenv("DJCONNECT_PI_MOMENTS_SNAPSHOTS")):
        assert window.grabWindow().save(str(Path(snapshots) / f"moments-flow-{width}.png"))

    # Pointer long press opens just the large avatar’s menu. No demand to
    # Core occurs until a deliberately selected Moments action.
    point = center(avatar)
    if touch:
        QTest.touchEvent(window, touch).press(0, point, window).commit()
        QTest.qWait(900)
        QTest.touchEvent(window, touch).release(0, point, window).commit()
    else:
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(900)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(150)
    action = find_item(window.contentItem(), "sessionAvatarMoments")
    assert action is not None and action.isEnabled() and action.height() >= 54, (width, playing, point)
    assert action.property("font").pixelSize() >= 20
    assert action.property("background").metaObject().className().startswith("GlassSurface")
    backend._session_executor.submit.assert_not_called()
    if not playing:
        # Keyboard's standard menu gesture reaches the same action and focus.
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(200)
        avatar.forceActiveFocus(Qt.TabFocusReason)
        QTest.keyClick(window, Qt.Key_F10, Qt.ShiftModifier)
        QTest.qWait(150)
        action = find_item(window.contentItem(), "sessionAvatarMoments")
        assert action is not None
    click_at(center(action))
    QTest.qWait(400)
    backend._session_executor.submit.assert_called_once()
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(170)
    offered = find_item(window.contentItem(), "sessionRequestedMoment-session")
    assert offered is not None and offered.isEnabled()
    details = QQmlExpression(QQmlEngine.contextForObject(offered), offered, "JSON.stringify(subjectDetails)")
    assert details.evaluate() == ('["Huidige luistersessie"]', False)
    if playing:
        for_you = find_item(window.contentItem(), "sessionRequestedMomentForYou")
        assert for_you is not None and for_you.isEnabled()
        for row in (for_you, offered):
            title = find_item(row, "requestedMomentChoiceTitle")
            icon = find_item(row, "requestedMomentChoiceIcon")
            assert title and icon and row.height() >= 68
            assert title.property("font").pixelSize() == 20
            alignment = QQmlExpression(QQmlEngine.contextForObject(title), title, "Number(horizontalAlignment)")
            assert alignment.evaluate() == (Qt.AlignLeft.value, False)
            assert center(icon).x() < center(title).x()
        for name in ("requestedMomentChoiceTitle", "requestedMomentChoiceIcon"):
            first = find_item(for_you, name)
            regular = find_item(offered, name)
            if name.endswith("Title"):
                assert first.property("color") == regular.property("color")
            else:
                def palette_snapshot(icon):
                    expression = QQmlExpression(QQmlEngine.contextForObject(icon), icon, "JSON.stringify(gradientColors)")
                    return expression.evaluate()[0]
                assert palette_snapshot(first) == palette_snapshot(regular)
            assert abs(for_you.mapFromItem(first, 0, 0).x() - offered.mapFromItem(regular, 0, 0).x()) < 2
        backend._question_executor.submit.reset_mock()
        click_at(center(for_you))
        QTest.qWait(170)
        assert owner.forYouDetailOpen
        assert find_item(window.contentItem(), "sessionForYouBack").hasActiveFocus()
        backend._question_executor.submit.assert_called_once()
        card = find_item(window.contentItem(), "sessionForYou")
        card.setProperty("loading", False)
        card.setProperty("offer", {"visible": True, "can_choose": True, "options": [
            {"option_id": "long", "action_id": "fixture-long", "direction": "misty_valley", "mood": "groove",
             "label": ("Een rustige muzikale selectie met verschillende opnames en uitvoeringen. " * 4).strip()},
            {"option_id": "short", "action_id": "fixture-short", "direction": "layered_dunes", "mood": "chill",
             "label": "Korte optie"},
        ]})
        QTest.qWait(170)
        option = find_item(card, "sessionForYouOption-long")
        label = find_item(option, "sessionForYouOptionLabel")
        label_top = label.mapToItem(option, QPointF()).y()
        assert 0 <= label_top and label_top + label.property("contentHeight") <= option.height() + 1
        speaker_name = ("Woonkamer met de grote versterker en de luidsprekers naast de boekenkast. " * 3).strip()
        card.setProperty("offer", {"visible": True, "outputs": [{"action_id": "speaker", "label": speaker_name}]})
        QTest.qWait(170)
        output = find_item(card, "sessionForYouOutput-speaker")
        name = next(item for item in output.property("contentItem").childItems() if item.property("text") == speaker_name)
        name_top = name.mapToItem(output, QPointF()).y()
        assert not name.property("truncated")
        assert 0 <= name_top and name_top + name.property("contentHeight") <= output.height() + 1
        click_at(center(find_item(window.contentItem(), "sessionForYouBack")))
        QTest.qWait(170)
        assert not owner.forYouDetailOpen and for_you.hasActiveFocus()
    if playing and snapshots:
        assert window.grabWindow().save(str(Path(snapshots) / f"moments-open-{width}.png"))
    owner.transport.moments_action.assert_not_called()
    owner.transport.open_for_you.assert_not_called()
    if playing and compact:
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(220)
        flick = scroll.property("contentItem")
        assert avatar.isEnabled() and find_item(window.contentItem(), "sessionCompactMomentsAvatar") is None
        flick.setProperty("contentY", flick.property("originY") + flick.property("contentHeight")
                         + flick.property("bottomMargin") - flick.height())
        QTest.qWait(120)
        assert flick.property("atYEnd"), "The last contribution must remain scrollable above the composer"
    owner._caps = {}
    owner.changed.emit()
    QTest.qWait(170)
    if playing:
        assert not avatar.property("momentsAvailable")
        assert find_item(window.contentItem(), "sessionCompactMomentsAvatar") is None
    else:
        assert find_item(window.contentItem(), "sessionWaitingAvatar") is None
    assert find_item(window.contentItem(), "sessionRequestedMoment-session") is None
    print(f"PASS width {width}: idle avatar opens the offered Moments and withdraws with admission")
    if playing:
        assert backend.enterDemoMode()
        assert backend.title == "Midnight City" and backend.queueItems and backend.playlistItems
        QTest.qWait(170)
        demo_connection = find_item(window.contentItem(), "sessionToolbarConnection")
        assert demo_connection is not None and QMetaObject.invokeMethod(demo_connection, "click")
        QTest.qWait(170)
        stop_demo = find_item(window.contentItem(), "sessionConnectionStopDemo")
        assert stop_demo is not None
        click_at(center(stop_demo))
        QTest.qWait(250)
        assert not backend.demoMode and backend.paired and window.property("activeScreen") == "session"
        assert not connection_loader.property("panelVisible")
        assert (connection_loader.property("item") is not None) == (not compact)
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
