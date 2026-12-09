"""Verify Moments from the idle avatar after Flow already has contributions."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt, QTimer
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
        "source": cover.as_uri(), "session_id": "fixture-idle", "item_id": "playing-track",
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
            capabilities={"session_conversation_history": True, "ask_dj_contextual_dialogue": True,
                          "session_flow_text_search": True},
            contract_versions={"session_history_entries": 2, "ask_dj_contextual_dialogue": 1,
                               "session_flow_text_search": 1},
        )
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
                   "subject": {"subject_ref": "fixture-session", "title": "Sessie"}}],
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
        backend._session_executor.submit.reset_mock()
        print(f"PASS width {width}: active Session connection opens Over from one trailing info action")

    target = avatar
    if playing:
        dock = find_item(window.contentItem(), "sessionComposerDock")
        art = find_item(window.contentItem(), "sessionTrackArtwork")
        scroll = find_item(window.contentItem(), "sessionHistoryScroll")
        assert dock and art and scroll
        assert art.width() > 0 and art.property("source").toLocalFile() == str(cover)
        shortcut = find_item(window.contentItem(), "sessionCompactMomentsAvatar")
        if compact:
            assert center(avatar).y() >= dock.mapToScene(QPointF()).y()
            assert scroll.mapToScene(QPointF(0, scroll.height())).y() < dock.mapToScene(QPointF()).y()
            assert shortcut is not None and shortcut.isEnabled() and not avatar.isEnabled()
            assert shortcut.width() >= 44 and shortcut.height() >= 44
            click_at(center(avatar))
            QTest.qWait(400)
            backend._session_executor.submit.assert_not_called()
            QTest.keyClick(window, Qt.Key_Escape)
            QTest.qWait(220)
            target = shortcut
        else:
            assert shortcut is None and avatar.isEnabled()
    if playing and (snapshots := os.getenv("DJCONNECT_PI_MOMENTS_SNAPSHOTS")):
        assert window.grabWindow().save(str(Path(snapshots) / f"moments-flow-{width}.png"))
    click_at(center(target))
    QTest.qWait(400)
    backend._session_executor.submit.assert_called_once()
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(170)
    offered = find_item(window.contentItem(), "sessionRequestedMoment-session")
    assert offered is not None and offered.isEnabled()
    if playing and snapshots:
        assert window.grabWindow().save(str(Path(snapshots) / f"moments-open-{width}.png"))
    owner.transport.moments_action.assert_not_called()
    owner.transport.open_for_you.assert_not_called()
    if playing and compact:
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(220)
        flick = scroll.property("contentItem")
        flick.setProperty("contentY", flick.property("contentY") + 170)
        QTest.qWait(120)
        assert avatar.isEnabled() and find_item(window.contentItem(), "sessionCompactMomentsAvatar") is None
        flick.setProperty("contentY", flick.property("contentHeight") - flick.height())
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
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
