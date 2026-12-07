"""Verify the three distinct avatar gestures through the real Session screen."""

import sys
from datetime import datetime, timezone
from pathlib import Path
from time import sleep, time
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPointF, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.paired_websocket import (
    EXECUTE, MOMENT_SPEAKER_PLAY, PERSONA_REACTION, PERSONA_REACTION_CANCEL, PERSONA_REACTION_OBSERVE, PairedReply,
)
from djconnect_pi.requested_moments import ACTION_OPERATIONS, READ_OPERATIONS
from djconnect_pi.session_transport import SessionBinding


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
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


calls = []


def watch(ticket, identifier, payload, current, admit, withdraw):
    calls.append(payload["kind"])
    output = backend._shared_settings_state["text_reaction_context"]["announcement_output"]
    if output == "client_device":
        local = "renderer_pending"
        speech = {"schema_version": 1, "source_kind": "core_owned_persona_reaction", "state": "available",
                  "processor": "local_on_device", "audio_state": local, "effective_voice": None,
                  "reference": {"reaction_id": identifier, "session_id": payload["session"]["session_id"]},
                  "cache_policy": "private,no-store"}
    else:
        local = "not_requested"
        reason = "persona_reaction_speaker_not_qualified" if output == "ha_speaker" else "announcement_text_only"
        speech = {"state": "unavailable", "reason": reason, "segments": [], "processors": []}
    expiry = datetime.fromtimestamp(time() + 8, timezone.utc).isoformat()
    result = {
        "persona_reaction": {
            "schema_version": 1, "reaction_id": identifier, "kind": payload["kind"],
            "session": payload["session"], "text": "Laat die plaat maar draaien.",
            "locale": payload["language"], "persona": "club_dj", "persona_revision": 2,
            "mood": "groove", "mood_revision": 3, "expires_at": expiry,
            "content_basis": "core_owned_curated_reaction_v1", "history_publication": False,
            "cache_policy": "private,no-store",
            "speech": speech,
        },
        "delivery": {"local": local, "ha_speaker": "not_qualified" if output == "ha_speaker" else "not_requested",
                     "audible": "not_proven"},
    }
    assert admit(result, {"expires_at": expiry}) is not None
    while current():
        sleep(0.01)
    withdraw()


def moments_catalogue():
    subject = {"subject_ref": "current-track", "title": "Synthetic track", "subtitle": "Synthetic artist"}
    return {
        "success": True, "contract_version": 1, "session_id": "original-session",
        "subject_context": {"subject_ref": "current-track", "track_title": "Synthetic track", "artist": "Synthetic artist"},
        "types": [
            {"type_id": kind, "moment_type": kind, "order": index, "available": available,
             "label": {lang: label for lang in ("en", "nl", "de", "fr", "es")},
             "subject": {**subject, "title": "Synthetic guest", "subtitle": "Synthetic guest"} if kind == "artist" else subject,
             "reason": "temporarily_unavailable" if not available else ""}
            for index, (kind, label, available) in enumerate((
                ("album", "Over het album", True),
                ("artist", "Over de artiest", True),
                ("track", "Over het nummer", False),
            ))
        ],
    }


def requested_moment(binding, session, epoch, operation, *, selection):
    expiry = datetime.fromtimestamp(time() + 40, timezone.utc).isoformat()
    moment_id = "requested-album"
    body = "Dit is alleen het gekozen albumverhaal."
    return {
        "success": True, "contract_version": 1, "state": "accepted",
        "session_id": session, "operation_id": operation, "type_id": selection["type_id"],
        "moment_id": moment_id, "result": {
            "moment": {
                "moment_id": moment_id, "session_id": session, "type": selection["moment_type"],
                "title": "Een albumverhaal", "content": body,
                "created_at": "2026-12-03T11:00:00+00:00",
                "sources": [
                    {"provider": "Fixture archive", "title": "Original album credits",
                     "url": "https://fixture.invalid/album-notes"},
                    {"provider": "Fixture archive", "url": "https://fixture.invalid/recording-notes"},
                ],
                "user_requested": {"contract_version": 1, "operation_id": operation,
                                   "type_id": selection["type_id"], "subject_ref": selection["subject_ref"]},
            },
            "presentation_admission": {
                "contract_version": 1, "owner_only": True, "display_allowed": True,
                "expires_at": expiry, "moment_id": moment_id, "requires_spotify_attribution": False,
            },
            "session_speech": {"schema_version": 1, "moments": [{
                "schema_version": 1, "reference": {"session_id": session, "moment_id": moment_id},
                "source_kind": "published_dj_moment", "source_id": moment_id, "session_id": session,
                "state": "available", "manual_allowed": True, "cache_policy": "private,no-store", "user_requested": True,
                "processor_qualification_required": True, "processors": ["ha_configured"], "locale": "nl",
                "text_revision": "text-revision", "presentation_revision": "speaker-revision", "expires_at": expiry,
                "segments": [{"ordinal": 1, "speaker_role": "dj", "text": body}],
            }]},
        },
    }


try:
    QTest.qWait(260)
    owner._paired_ws.watch_persona_reaction = watch
    owner._session = {
        "session_id": "original-session", "runtime_state": "active",
        "selected_mood": "groove", "mood_revision": 3, "dj_persona": "club_dj", "persona_revision": 2,
    }
    owner._caps = {
        "hybrid_transport": {"available": True, "client_policy": {"raspberry_pi": {
            "commands": [EXECUTE, PERSONA_REACTION_OBSERVE],
            "action_operations": [PERSONA_REACTION, PERSONA_REACTION_CANCEL],
        }}},
        "active_session_persona": {"touch_reaction": {
            "available": True, "version": 1, "operation": PERSONA_REACTION,
            "withdrawal_contract": {"transport": "paired_owner_actions", "command": PERSONA_REACTION_OBSERVE,
                                    "required_for_display_and_playback": True},
            "kinds": ["check_in", "playful", "easter_egg"],
        }},
        "ask_dj_moments": {"available": True, "contract_version": 1,
                           "owner_only": True, "client_types": ["raspberry_pi"]},
    }
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._loaded = True
    owner._foreground = True
    backend._shared_settings_state = {
        "available": True, "values": {"persona": "club_dj", "mood": "groove"},
        "text_reaction_context": {"session_id": "original-session", "generation": "one", "revision": 7,
                                  "announcement_output": "text_only"},
    }
    owner.changed.emit()
    backend.sharedSettingsChanged.emit()
    QTest.qWait(120)
    avatar = find_item(window.contentItem(), "sessionWaitingAvatar")
    assert avatar is not None and avatar.property("reactionAvailable")
    history = find_item(window.contentItem(), "sessionHistoryScroll")
    scroll = history.property("contentItem")
    if avatar.mapToScene(QPointF()).y() > 600:
        scroll.setProperty("contentY", scroll.property("contentY") + 360)
        QTest.qWait(120)

    def tap(item, count=1):
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        for _ in range(count):
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
            QTest.qWait(65)
        QTest.qWait(375)

    touch_device = QTest.createTouchDevice()

    def touch_tap(item):
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.touchEvent(window, touch_device).press(0, point, window).commit()
        QTest.qWait(35)
        QTest.touchEvent(window, touch_device).release(0, point, window).commit()
        QTest.qWait(375)

    badge = avatar.findChild(QObject, "sessionAvatarActionBadge")
    badge_icon = avatar.findChild(QObject, "sessionAvatarActionBadgeIcon")
    assert badge is not None and badge.property("visible") and badge_icon.property("iconName") == "more"
    avatar_point = avatar.mapToScene(QPointF(avatar.width() / 2, avatar.height() / 2)).toPoint()
    moments = window.findChild(QObject, "sessionRequestedMomentsPanel")
    assert moments is not None
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, avatar_point)
    assert avatar.property("tapCount") == 1
    backend._shared_settings_state["text_reaction_context"]["revision"] = 8
    backend.sharedSettingsChanged.emit()
    QTest.qWait(375)
    assert avatar.property("reactionAvailable") and avatar.property("tapCount") == 0
    assert not calls and not moments.property("visible")

    avatar_point = avatar.mapToScene(QPointF(avatar.width() / 2, avatar.height() / 2)).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, avatar_point)
    QTest.qWait(1100)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, avatar_point)
    menu = avatar.findChild(QObject, "sessionAvatarReactionMenu")
    assert menu is not None and menu.property("visible") and not calls, (
        width, avatar_point, avatar.property("pressedReactionGeneration"),
        avatar.property("reactionScopeGeneration"), calls,
    )
    QMetaObject.invokeMethod(menu, "close")
    QTest.qWait(200)
    avatar.forceActiveFocus(Qt.TabFocusReason)
    QTest.keyClick(window, Qt.Key_F10, Qt.ShiftModifier)
    assert menu.property("visible") and not calls
    QTest.qWait(150)
    tap(find_item(window.contentItem(), "sessionAvatarPlayfulReaction"))
    assert calls == ["playful"] and not menu.property("visible")
    tap(find_item(window.contentItem(), "sessionPersonaReactionDismiss"))
    calls.clear()

    owner.transport.moments_context = Mock(return_value={
        "success": True, "ask_dj_moments": owner._caps["ask_dj_moments"], "operation_epoch": "moments-epoch",
        "read_operations": sorted(READ_OPERATIONS), "http_operations": sorted(ACTION_OPERATIONS),
    })
    owner.transport.moments_read = Mock(return_value=moments_catalogue())
    owner.transport.moments_action = Mock(side_effect=requested_moment)
    backend._session_executor.submit.reset_mock()
    assert find_item(window.contentItem(), "launchSplash") is None
    touch_tap(avatar)
    assert moments.property("visible") and not calls, (
        avatar.mapToScene(QPointF()), avatar.property("momentsAvailable"), avatar.property("tapCount"),
        owner.requestedMoments.presentation, window.isActive(), calls,
    )
    backend._session_executor.submit.assert_called_once()
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(120)
    album = find_item(window.contentItem(), "sessionRequestedMoment-album")
    artist = find_item(window.contentItem(), "sessionRequestedMoment-artist")
    unavailable = find_item(window.contentItem(), "sessionRequestedMoment-track")
    assert album is not None and album.isEnabled() and album.property("text") == "Over het album"
    assert artist is not None and artist.isEnabled()
    assert unavailable is not None and not unavailable.isEnabled()
    assert find_item(window.contentItem(), "requestedMomentSubject-track_title").property("text") == "Synthetic track"
    for choice, expected in ((album, ""), (artist, "Synthetic guest")):
        details = QQmlExpression(QQmlEngine.contextForObject(choice), choice, "subjectDetails.join('|')")
        assert details.evaluate() == (expected, False)
    backend._question_executor.submit.reset_mock()
    touch_tap(album)
    backend._question_executor.submit.assert_called_once()
    backend._question_executor.submit.call_args.args[0]()
    QTest.qWait(120)
    owner.transport.moments_action.assert_called_once()
    assert owner.transport.moments_action.call_args.kwargs["selection"]["subject_ref"] == "current-track"
    assert owner.transport.moments_action.call_args.kwargs["selection"]["type_id"] == "album"
    result = find_item(window.contentItem(), "sessionLiveMomentBody")
    assert result is not None and result.property("text") == "Dit is alleen het gekozen albumverhaal."
    source_link = find_item(window.contentItem(), "sessionAttributionSourceLink")
    assert source_link is not None, "A Moment's sources should be directly visible"
    source_links = [
        item.property("targetUrl") for item in source_link.parentItem().childItems()
        if item.objectName() == "sessionAttributionSourceLink" and item.isVisible()
    ]
    assert source_links == ["https://fixture.invalid/album-notes", "https://fixture.invalid/recording-notes"]
    assert source_link.property("text") == "Original album credits · Fixture archive"
    kind = find_item(window.contentItem(), "sessionLiveMomentType")
    assert kind is not None and kind.property("text") == backend.t("session_moment_album_story")
    moment_date = find_item(window.contentItem(), "sessionLiveMomentDate")
    assert (moment_date is not None) == (width == 1200)
    if moment_date is not None:
        assert "2026" in moment_date.property("text")
    assert not result.property("copyAllowed")
    with (patch.object(owner, "_composer_supported", return_value=True),
          patch("djconnect_pi.session_controller.contribution_question", return_value="Vertel meer"),
          patch.object(owner._requested_moments, "dialogue_reference", return_value={"original_moment": "requested-album"})):
        owner.changed.emit()
        owner._requested_moments.changed.emit()
        QTest.qWait(120)
        assert result.property("copyAllowed")
        point = result.mapToScene(QPointF(result.width() / 2, result.height() / 2)).toPoint()
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(950)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(100)
        copy_item = find_item(window.contentItem(), "sessionCopyText")
        assert copy_item is not None
        tap(copy_item)
        assert app.clipboard().text() == result.property("text")
    owner.changed.emit()
    owner._requested_moments.changed.emit()
    assert not result.property("copyAllowed")
    policy = owner._caps["hybrid_transport"]["client_policy"]["raspberry_pi"]
    policy["requires_authenticated_tls"] = True
    policy["action_operations"].append(MOMENT_SPEAKER_PLAY)
    settings = backend._shared_settings_state
    settings.update(speaker_available=True, voice_available=True)
    output_before_replay = settings["text_reaction_context"]["announcement_output"]
    settings["text_reaction_context"]["announcement_output"] = "ha_speaker"
    backend.sharedSettingsChanged.emit()
    owner._paired_ws.request = Mock(return_value=PairedReply(200, {"success": True,
        "session_speech": {"reference": {"session_id": "original-session", "moment_id": "requested-album"}},
        "delivery": {"ha_speaker": "queued", "local": "not_requested", "audible": "not_proven"}}))
    backend._question_executor.submit.reset_mock()
    QTest.qWait(120)
    speaker = find_item(window.contentItem(), "sessionMomentPlayOnSpeaker")
    assert speaker is not None and speaker.isEnabled()
    tap(speaker)
    backend._question_executor.submit.assert_called_once()
    backend._question_executor.submit.call_args.args[0]()
    owner._paired_ws.request.assert_called_once()
    operation, payload = owner._paired_ws.request.call_args.args
    assert operation == MOMENT_SPEAKER_PLAY and payload["target"] == "ha_speaker"
    assert payload["reference"] == {"session_id": "original-session", "moment_id": "requested-album"}
    current_source = owner._paired_ws.request.call_args.kwargs["current"]
    assert current_source()
    requested_card = owner._requested_moments._card
    original_replay = requested_card["speaker_replay"]
    requested_card["speaker_replay"] = {**original_replay, "fingerprint": "replacement-text"}
    assert not current_source()
    requested_card["speaker_replay"] = original_replay
    QMetaObject.invokeMethod(moments, "close")
    QTest.qWait(250)
    backend._question_executor.submit.reset_mock()
    owner.playMomentOnSpeaker("requested-album")
    backend._question_executor.submit.assert_not_called()
    settings["text_reaction_context"]["announcement_output"] = output_before_replay
    backend.sharedSettingsChanged.emit()

    tap(avatar, 2)
    assert calls == ["playful"] and not moments.property("visible")
    text = find_item(window.contentItem(), "sessionPersonaReactionText")
    assert text is not None and text.property("text") == "Laat die plaat maar draaien."
    assert text.mapToScene(QPointF()).y() < window.height()
    tap(find_item(window.contentItem(), "sessionPersonaReactionDismiss"))
    assert find_item(window.contentItem(), "sessionPersonaReactionCard") is None

    output = "ha_speaker" if width == 720 else "client_device"
    backend._shared_settings_state["text_reaction_context"].update(announcement_output=output, revision=9)
    backend.sharedSettingsChanged.emit()
    tap(avatar, 3)
    assert calls == ["playful", "easter_egg"] and not moments.property("visible")
    assert find_item(window.contentItem(), "sessionPersonaReactionCard") is not None
    backend._shared_settings_state["available"] = False
    backend.sharedSettingsChanged.emit()
    QTest.qWait(80)
    assert not avatar.property("reactionAvailable")
    assert badge.property("visible") and badge_icon.property("iconName") == "chat"
    assert find_item(window.contentItem(), "sessionPersonaReactionCard") is None

    backend._shared_settings_state["available"] = True
    owner._caps["hybrid_transport"]["client_policy"]["raspberry_pi"]["commands"].remove(PERSONA_REACTION_OBSERVE)
    owner.changed.emit()
    QTest.qWait(80)
    assert not avatar.property("reactionAvailable") and avatar.property("momentsAvailable")
    avatar.forceActiveFocus(Qt.TabFocusReason)
    QTest.keyClick(window, Qt.Key_F10, Qt.ShiftModifier)
    assert menu.property("visible"), "DJ Moments remains available through the avatar context menu"
    playful = find_item(window.contentItem(), "sessionAvatarPlayfulReaction")
    assert playful is not None and not playful.isEnabled()
    QMetaObject.invokeMethod(menu, "close")
    QTest.qWait(200)
    avatar_point = avatar.mapToScene(QPointF(avatar.width() / 2, avatar.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, avatar_point)
    assert menu.property("visible") and not moments.property("visible")
    QMetaObject.invokeMethod(menu, "close")
    QTest.qWait(200)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, avatar_point)
    QTest.qWait(1100)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, avatar_point)
    assert menu.property("visible") and not moments.property("visible")
    QTest.qWait(150)
    tap(find_item(window.contentItem(), "sessionAvatarMoments"))
    assert moments.property("visible") and not menu.property("visible")
    assert calls == ["playful", "easter_egg"]
finally:
    owner.dismissPersonaReaction()
    window.close()
    delete(engine)
    delete(backend)
