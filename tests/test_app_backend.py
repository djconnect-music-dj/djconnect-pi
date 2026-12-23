from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import ModuleType, SimpleNamespace
from unittest.mock import ANY, Mock, call, patch

import pytest
import requests
from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QTimer, QUrl
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid
from test_session_forecast import CAPS as FORECAST_CAPS
from test_session_forecast import FRAMES as FORECAST_FRAMES
from test_session_forecast import session as forecast_session

from djconnect_pi import __version__
from djconnect_pi.app import (
    DJConnectBackend,
    SaveCurrentTrackError,
    _ask_dj_actions,
    _ask_dj_catalogue_offer,
    _ask_dj_display_time,
    _current_track_insight_proof,
    _DiscoveryReadResult,
    _format_duration,
    _format_logs_for_display,
    _game_sound_pcm,
    _read_tail_text,
    _track_insight_analysis,
    cached_image_url,
    media_item_payload,
    parse_ask_dj_messages,
    parse_music_discovery_feed,
    parse_music_dna_profile,
    parse_playlist_items,
    parse_queue_items,
    prepare_media_artwork,
)
from djconnect_pi.ask_dj_help import (
    CATALOGUE_ID,
    CATALOGUE_REVISION,
    CATALOGUE_SHA256,
    HelpObservation,
    demo_help,
    project_help,
    select_suggestions,
)
from djconnect_pi.client_api import ClientAPIHandler
from djconnect_pi.client_api_daemon import ClientAPIDaemon
from djconnect_pi.config import Config, load_config, save_config
from djconnect_pi.expiry_clock import elapsed_time
from djconnect_pi.ha import (
    DJCONNECT_API_PREFIX,
    AuthenticationError,
    BackendUnavailable,
    DJConnectError,
    HAClient,
    Playback,
    ProfileContextError,
    ProtocolVersionMismatch,
    StaleBackendAction,
    StatusObservation,
    UnsupportedBackendCapability,
)
from djconnect_pi.local_command_lock import command_event_lock
from djconnect_pi.paired_websocket import PairedDenied, PairedReply
from djconnect_pi.session_transport import SessionError


@pytest.fixture(autouse=True)
def close_backend_fixtures(monkeypatch):
    """Each test owns and closes its native timers and actual worker pools."""
    created = []
    original = DJConnectBackend.__init__
    def tracked(backend, *args, **kwargs):
        original(backend, *args, **kwargs)
        created.append((backend, backend._executor, backend._session_executor,
                        backend._question_executor, backend._track_insight_executor))
    monkeypatch.setattr(DJConnectBackend, "__init__", tracked)
    yield
    for backend, general, session, question, insight in reversed(created):
        if isValid(backend):
            # Tests may replace submit-only executors; close their actual pools.
            backend._executor, backend._session_executor, backend._question_executor = general, session, question
            backend._track_insight_executor = insight
            backend.shutdown()
            for pool in (general, session, question, insight):
                pool.shutdown(wait=True, cancel_futures=True)
            delete(backend)


def ensure_app() -> QCoreApplication:
    return QCoreApplication.instance() or QCoreApplication([])


def test_arcade_games_have_distinct_cues_with_the_same_length_and_channel_layout():
    games = ("pong", "asteroids", "fly", "pacman")
    mono = [_game_sound_pcm(game, 430, 55, 16_000) for game in games]
    assert len(set(mono)) == len(games)
    for game, cue in zip(games, mono, strict=True):
        assert len(cue) == 880 * 2 and cue[:2] == cue[-2:] == b"\x00\x00"
        stereo = _game_sound_pcm(game, 430, 55, 16_000, channels=2)
        assert stereo == b"".join(cue[index:index + 2] * 2 for index in range(0, len(cue), 2))


def test_arcade_audio_releases_finished_sounds_and_bounds_collision_bursts(tmp_path):
    app = ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._audio_devices = Mock()
    backend._audio_devices.audioOutputs.return_value = [object()]
    device = Mock()
    device.isNull.return_value = False
    audio_format = Mock()
    audio_format.sampleRate.return_value = 16_000
    audio_format.channelCount.return_value = 1
    multimedia = ModuleType("PySide6.QtMultimedia")
    multimedia.QMediaDevices = Mock()
    multimedia.QMediaDevices.defaultAudioOutput.return_value = device
    multimedia.QAudioFormat = Mock(return_value=audio_format)
    sinks = [Mock() for _ in range(7)]
    multimedia.QAudioSink = Mock(side_effect=sinks)

    with patch.dict(sys.modules, {multimedia.__name__: multimedia}), patch.object(QTimer, "singleShot") as schedule:
        for _ in sinks:
            backend.playGameSound("hit", "pong")
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        assert len(backend.findChildren(QBuffer)) == len(backend._game_sound_objects) == 4
        for sink in sinks[:3]:
            sink.stop.assert_called_once()
            sink.deleteLater.assert_called_once()

        schedule.call_args.args[-1]()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        assert len(backend.findChildren(QBuffer)) == 3

        backend.shutdown()
        for callback in schedule.call_args_list:
            callback.args[-1]()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        assert not backend.findChildren(QBuffer) and not backend._game_sound_objects
        for sink in sinks:
            sink.stop.assert_called_once()
            sink.deleteLater.assert_called_once()


def test_backend_exposes_initial_config(tmp_path: Path) -> None:
    ensure_app()
    with patch("djconnect_pi.config.locale.getlocale", return_value=("nl_NL", "UTF-8")):
        backend = DJConnectBackend(tmp_path / "config.json")

    assert backend.deviceId.startswith("djconnect-raspberry-pi-")
    assert backend.paired is False
    assert backend.busy is False
    assert backend.title == "Niets speelt af"
    assert backend.connectionType == "Niet verbonden"


def test_audio_device_observer_reports_input_and_output_independently(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    changed = Mock()
    backend.localAudioDevicesChanged.connect(changed)
    assert not backend.localMicrophoneAvailable and not backend.localAudioOutputAvailable
    devices = Mock()
    devices.audioInputs.return_value = []
    devices.audioOutputs.return_value = [object()]
    # Supply the optional import without loading native multimedia libraries.
    multimedia = ModuleType("PySide6.QtMultimedia")
    multimedia.QMediaDevices = Mock(return_value=devices)
    with patch.dict(sys.modules, {multimedia.__name__: multimedia}):
        backend.observeLocalAudioDevices()
        backend.observeLocalAudioDevices()
    multimedia.QMediaDevices.assert_called_once_with(backend)
    assert not backend.localMicrophoneAvailable and backend.localAudioOutputAvailable
    devices.audioInputs.return_value = [object()]
    devices.audioOutputs.return_value = []
    devices.audioOutputsChanged.connect.call_args.args[0]()
    assert backend.localMicrophoneAvailable and not backend.localAudioOutputAvailable
    assert changed.call_count == 2


def test_audio_device_observer_handles_missing_multimedia(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    changed = Mock()
    backend.localAudioDevicesChanged.connect(changed)

    with patch.dict(sys.modules, {"PySide6.QtMultimedia": None}):
        backend.observeLocalAudioDevices()
        backend.playGameSound("start")

    assert not backend.localMicrophoneAvailable
    assert not backend.localAudioOutputAvailable
    changed.assert_called_once_with()


@pytest.mark.parametrize("patch_state,available", [
    ({}, True),
    ({"speaker_available": False}, False),
    ({"voice_available": False}, False),
    ({"speaker_available": "true"}, False),
    ({"selection_required": True}, False),
    ({"available": False}, False),
    ({"values": {"announcement_output": "text_only"}}, False),
    ({"values": {"announcement_output": "client_device"}}, False),
    ({"values": {"announcement_output": "both"}}, True),
])
def test_session_voice_needs_confirmed_ha_speaker_route(tmp_path, patch_state, available):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    assert not backend.sessionVoiceAvailable
    backend._shared_settings_state = {
        "available": True,
        "voice_available": True,
        "speaker_available": True,
        "values": {"announcement_output": "ha_speaker"},
        **patch_state,
    }
    assert backend.sessionVoiceAvailable is available


def test_backend_persists_touch_mood_selector(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)

    backend.setMoodValue(65)

    assert backend.moodValue == 65
    assert backend.cfg.mood == 65
    assert backend.client.cfg.mood == 65
    assert load_config(config_path).mood == 65


def test_backend_clamps_touch_mood_selector(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.setMoodValue(400)

    assert backend.moodValue == 100


def test_backend_connection_type_reports_websocket_fast_path(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.client.diagnostics = Mock(return_value={"fastPathTransport": "websocket", "websocketConnected": True})  # type: ignore[method-assign]

    assert backend.connectionType == backend.t("ha_connection_unconfirmed")
    backend._apply_about_connection_origin(backend._private_read_context(), "", elapsed_time(), True)
    assert backend.connectionType == backend.t("websocket_fast_path")


@pytest.mark.parametrize("source", ["touch", "portal"])
def test_websocket_preference_change_withdraws_stale_about_transport(tmp_path, source):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend.client.diagnostics = Mock(return_value={"websocketConnected": True, "fastPathTransport": "websocket"})
    started = elapsed_time()
    owner = backend._private_read_context()
    backend._apply_about_connection_origin(owner, "https://fixture.invalid", started, True)
    assert backend.aboutConnectionTransport == "websocket_fast_path"

    def set_preference(enabled):
        if source == "touch":
            backend.setWebSocketFastPathEnabled(enabled)
        else:
            config = load_config(config_path)
            config.websocket_fast_path_enabled = enabled
            save_config(config_path, config)
            backend._sync_config_from_disk()

    set_preference(False)
    assert not backend.websocketFastPathEnabled and not backend.client.fast_path.cfg.websocket_fast_path_enabled
    assert backend._private_read_context() == owner and not backend.aboutConnectionTransport
    assert not backend.aboutConnectionOrigin and backend.connectionType == backend.t("ha_connection_unconfirmed")

    backend._apply_about_connection_origin(owner, "", elapsed_time(), True)
    assert not backend.aboutConnectionTransport
    backend._apply_about_connection_origin(owner, "https://fixture.invalid", elapsed_time())
    assert backend.aboutConnectionTransport == "ha_transport_https"
    assert backend.connectionType == backend.t("ha_transport_https")
    set_preference(True)
    backend._apply_about_connection_origin(owner, "https://fixture.invalid", started, True)
    assert backend.websocketFastPathEnabled and not backend.aboutConnectionTransport
    assert backend.connectionType == backend.t("ha_connection_unconfirmed")
    backend._apply_about_connection_origin(owner, "", elapsed_time(), True)
    assert backend.aboutConnectionTransport == "websocket_fast_path"
    assert backend.connectionType == backend.t("websocket_fast_path")


@pytest.mark.parametrize("disabled", [
    {"success": True, "enabled": False, "reason": "music_dna_disabled"},
    {"success": False, "error": "music_dna_disabled"},
])
def test_music_discovery_disabled_backend_reason_shows_empty_state(tmp_path: Path, disabled) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.client.music_discovery_feed = Mock(return_value=disabled)
    ticket = backend._private_read_context()
    epoch = backend._music_discovery_consent_epoch

    backend._music_discovery_feed_worker()

    backend.client.music_discovery_feed.assert_called_once()
    assert backend.musicDiscoveryItems == []
    assert backend.musicDiscoveryDnaDisabled
    assert backend.musicDiscoveryLoaded
    assert backend.musicDiscoveryEmptyText == backend.t("music_discovery_requires_music_dna")
    assert not backend._discovery_action_current(ticket, epoch)
    backend._clear_profile_scoped_caches(preserve_session=True)
    assert not backend.musicDiscoveryDnaDisabled
    assert not backend.musicDiscoveryLoaded


def test_discover_withdraws_cached_and_queued_recommendations_on_confirmed_music_dna_opt_out(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._apply_music_dna_data({"success": True, "enabled": True, "profile": {}})
    feed = {"success": True, "enabled": True, "feedback_supported": True, "sections": [
        {"id": "shelf", "title": "Shelf", "items": [
            {"id": "track", "kind": "track", "title": "Old recommendation", "uri": "spotify:track:old"},
        ]},
    ]}
    backend._apply_music_discovery_data(feed)
    assert backend.musicDiscoveryItems and backend.musicDiscoveryFeedbackSupported
    stale = _DiscoveryReadResult(feed, backend._private_read_context(), backend._music_discovery_consent_epoch)
    payload = backend.musicDiscoveryItems[0]["payload"]
    with patch.object(backend, "_run") as task, patch.object(backend.client, "music_discovery_play") as play:
        backend.playMusicDiscoveryItem(payload)
        task.assert_called_once()
        backend._apply_music_dna_data({"success": True, "enabled": False, "profile": {}})
        assert not backend.musicDiscoveryItems and not backend.musicDiscoveryFeedbackSupported
        backend.sendMusicDiscoveryFeedback(payload, "hide_artist")
        task.assert_called_once()
        with patch.object(backend, "loadMusicDna") as read_consent:
            backend.refreshMusicDiscovery()
            read_consent.assert_called_once()
        task.assert_called_once()
        backend._apply_music_dna_data({"success": True, "enabled": True, "profile": {}})
        task.call_args.args[1]()
        task.call_args.kwargs["done"]()
        play.assert_not_called()
    backend._apply_music_discovery_data(stale)
    assert backend.musicDiscoveryItems == []
    backend._apply_music_discovery_data(feed)
    assert backend.musicDiscoveryItems


@pytest.mark.parametrize("action,method", [
    ("loadMusicDiscovery", "music_discovery_feed"),
    ("refreshMusicDiscovery", "music_discovery_refresh"),
])
def test_discovery_request_shows_scoped_transport_error_and_recovers(tmp_path, action, method):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend._apply_music_discovery_data({"success": True, "sections": [
        {"id": "shelf", "items": [{"id": "t1", "title": "Cached recommendation"}]},
    ]})
    assert backend.backendAvailable
    with patch.object(backend.client, method, side_effect=requests.ConnectionError("private fixture URL")) as read:
        getattr(backend, action)()
        worker = backend._run.call_args.args[1]
        worker()
    read.assert_called_once()
    assert backend.musicDiscoveryError == backend.t("music_discovery_load_failed")
    assert backend.musicDiscoveryItems[0]["title"] == "Cached recommendation"
    assert backend.backendAvailable
    backend._apply_music_discovery_data({"success": True, "sections": []})
    assert backend.musicDiscoveryError == "" and backend.musicDiscoveryItems == []


@pytest.mark.parametrize(("reply", "context_change", "reads_feed"), [
    ({"success": True, "enabled": True, "profile": {"summary": "Ready"}}, None, True),
    ({"success": True, "enabled": True, "generation": 4}, None, True),
    ({"success": True, "enabled": False}, None, False),
    ({"success": True}, None, False),
    ({"success": True, "enabled": "true"}, None, False),
    ({"success": False, "enabled": True}, None, False),
    ({"enabled": True}, None, False),
    ({"success": True, "enabled": True}, "profile", False),
    ({"success": True, "enabled": True}, "consent", False),
])
def test_music_discovery_consent_loads_feed_only_after_exact_confirmation(tmp_path, reply, context_change, reads_feed):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.cfg.active_profile_id = "original-profile"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._supports_music_discovery_feedback = Mock(return_value=True)
    backend._run = Mock()
    backend._apply_music_dna_data({"success": True, "enabled": False})
    backend._apply_music_discovery_data({"success": True, "enabled": False, "reason": "music_dna_disabled"})

    def settings(**_kwargs):
        if context_change == "profile":
            backend.cfg.active_profile_id = "current-profile"
        elif context_change == "consent":
            backend._music_discovery_consent_epoch += 1
        return reply

    backend.client.music_dna_settings = Mock(side_effect=settings)
    backend.client.music_dna_profile = Mock(return_value={
        "success": True, "enabled": reply.get("enabled"), "profile": {},
    })
    backend.client.music_discovery_feed = Mock(return_value={"success": True, "enabled": True, "sections": [
        {"id": "new_for_you", "items": [{"id": "t1", "kind": "track", "title": "Track"}]},
    ]})
    backend.acceptMusicDiscoveryConsent(backend.musicDnaContextRevision)
    assert backend.musicDiscoveryBusy
    backend._run.call_args.args[1]()

    backend.client.music_dna_settings.assert_called_once_with(enabled=True, scope_current=ANY)
    backend.client.music_discovery_feed.assert_not_called()
    compact = context_change is None and reply.get("success") is True and type(reply.get("enabled")) is bool and "profile" not in reply
    reads = backend._run.call_args_list[1:]
    if compact:
        assert not backend.musicDnaLoaded and backend.musicDnaConsentKnown and backend.musicDnaBusy
        readback, *reads = reads
        assert readback.args[0] == backend.t("music_dna")
        readback.args[1]()
        readback.kwargs["done"]()
        backend.client.music_dna_profile.assert_called_once_with(scope_current=ANY)
        assert backend.musicDnaLoaded
    if reads_feed:
        assert backend.musicDnaEnabled and backend.musicDiscoveryBusy
        follow_up, = reads
        follow_up.args[1]()
        follow_up.kwargs["done"]()
        backend.client.music_discovery_feed.assert_called_once()
        assert backend.musicDiscoveryItems[0]["title"] == "Track"
    else:
        assert not reads
        assert not backend.musicDnaEnabled and not backend.musicDiscoveryItems
    assert not backend.musicDiscoveryBusy
    backend.client.music_dna_settings.assert_called_once()


@pytest.mark.parametrize(("action", "interruption"), [
    ("enable", None), ("disable", None), ("clear", None),
    ("enable", "offline"), ("enable", "malformed"), ("enable", "owner"), ("enable", "background"),
    ("enable", "consent"), ("disable", "older"), ("enable", "contradiction"), ("clear", "older"),
])
def test_music_dna_writes_read_back_one_current_profile(tmp_path, action, interruption):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = "original-profile"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()
    backend._apply_music_dna_data({"success": True, "enabled": action != "enable",
                                   "profile": {"summary": "Previous summary"}})
    enabled = action != "disable"
    acknowledgement = {"success": True, "enabled": enabled, "generation": 4}
    if action == "clear":
        acknowledgement["profile"] = {}
    backend.client.music_dna_settings = Mock(return_value=acknowledgement)
    backend.client.music_dna_clear = Mock(return_value=acknowledgement)

    def profile(*, scope_current):
        assert scope_current()
        if interruption == "offline":
            raise BackendUnavailable("fixture offline")
        if interruption == "malformed":
            return acknowledgement
        if interruption in {"older", "contradiction"}:
            return {"success": True, "enabled": not enabled if action != "clear" else enabled,
                    "generation": 3 if interruption == "older" else 4, "profile": {"summary": "Stale profile"}}
        if interruption == "owner":
            backend.cfg.active_profile_id = "successor"
        elif interruption == "background":
            backend.setApplicationForeground(False)
            backend.setApplicationForeground(True)
        elif interruption == "consent":
            backend._apply_music_dna_data({"success": True, "enabled": False, "profile": {}})
        return {"success": True, "enabled": enabled, "profile": {"summary": "Read-back summary"}}

    backend.client.music_dna_profile = Mock(side_effect=profile)
    if action == "clear":
        backend.clearMusicDna()
    else:
        backend.setMusicDnaEnabled(enabled)
    backend._run.call_args.args[1]()
    assert backend.musicDnaBusy and backend.musicDnaConsentKnown and backend.musicDnaEnabled is enabled
    assert backend.musicDnaLoaded == (action == "clear")
    assert not backend.musicDnaSummary
    backend.client.music_dna_profile.assert_not_called()

    readback = backend._run.call_args
    readback.args[1]()
    readback.kwargs["done"]()

    backend.client.music_dna_profile.assert_called_once_with(scope_current=ANY)
    assert not backend.musicDnaBusy and backend._run.call_count == 2
    if action == "clear":
        backend.client.music_dna_clear.assert_called_once_with(scope_current=ANY)
        backend.client.music_dna_settings.assert_not_called()
    else:
        backend.client.music_dna_settings.assert_called_once_with(enabled=enabled, scope_current=ANY)
        backend.client.music_dna_clear.assert_not_called()
    if interruption is None:
        assert backend.musicDnaLoaded and backend.musicDnaEnabled is enabled
        assert backend.musicDnaSummary == ("Read-back summary" if enabled else "")
    elif interruption in {"offline", "malformed"}:
        assert not backend.musicDnaLoaded and backend.musicDnaEnabled and backend.musicDnaError
        assert backend.musicDnaNeedsRecovery == (interruption == "offline")
    elif interruption in {"older", "contradiction"}:
        assert backend.musicDnaEnabled is enabled and backend.musicDnaConsentKnown
        assert backend.musicDnaNeedsRecovery and not backend.musicDnaSummary
        backend.client.music_dna_profile.side_effect = None
        backend.client.music_dna_profile.return_value = {
            "success": True, "enabled": enabled, "generation": 4, "profile": {"summary": "Fresh read"},
        }
        backend._music_dna_profile_worker()
        assert backend.musicDnaLoaded and not backend.musicDnaNeedsRecovery
    else:
        assert not backend.musicDnaSummary


def test_music_discovery_reject_shows_gating_state(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.rejectMusicDiscoveryConsent()

    assert backend.musicDiscoveryConsentRejected is True
    assert backend.musicDiscoveryEmptyText


def test_profile_switch_clears_profile_scoped_caches(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_ask_dj_data({
        "profile_id": "profile-household",
        "resolved_profile": {"id": "profile-household", "name": "Household", "type": "household", "privacy_mode": "shared"},
        "history_revision": 5, "history_trimmed_count": 5, "history_trimmed_before": "2026-07-05T08:00:01Z",
        "messages": [
            {"id": "h1", "role": "assistant", "text": "Shared", "created_at": "2026-07-05T08:00:01Z"},
        ],
    })
    assert [message["id"] for message in backend.askDjMessages] == ["h1"]
    late_household_read = backend._profile_read_result(
        {"history_revision": 6, "history_trimmed_count": 6, "messages": []},
        backend._private_read_context(),
    )
    backend._apply_music_dna_data({"profile_id": "profile-household", "resolved_profile": {"id": "profile-household", "type": "household", "privacy_mode": "shared"}, "enabled": True, "profile": {"summary": "Shared DNA"}})
    backend._apply_music_discovery_data({"profile_id": "profile-household", "resolved_profile": {"id": "profile-household", "type": "household", "privacy_mode": "shared"}, "sections": [{"id": "shared", "items": [{"id": "s1", "kind": "track", "title": "Shared track", "uri": "spotify:track:s1"}]}]})

    backend._apply_ask_dj_data({"profile_id": "profile-guest", "resolved_profile": {"id": "profile-guest", "name": "Guest", "type": "guest", "privacy_mode": "guest-safe"}, "history_revision": 1, "messages": [{"id": "g1", "role": "assistant", "text": "Guest safe"}]})

    assert backend.activeProfileId == "profile-guest"
    assert backend.activeProfileType == "guest"
    assert backend.askDjMessages[0]["text"] == "Guest safe"
    assert all(message["text"] != "Shared" for message in backend.askDjMessages)
    assert backend.musicDnaSummary == ""
    assert backend.musicDiscoveryItems == []
    assert backend._ask_dj_history_revision == 1
    assert not backend._apply_ask_dj_data(late_household_read)
    assert backend._apply_ask_dj_data({"history_revision": 2, "history_trimmed_count": 1, "messages": []})
    assert backend.askDjMessages == []


def test_personal_profile_is_explicit_state_not_default(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)

    assert backend.personalProfileActive is False
    backend._apply_music_dna_data({"profile_id": "profile-peter", "resolved_profile": {"id": "profile-peter", "name": "Peter", "type": "personal", "privacy_mode": "normal"}, "enabled": True, "profile": {"summary": "Personal DNA"}})

    assert backend.personalProfileActive is True
    assert backend.activeProfileName == "Peter"
    assert backend.musicDnaSummary == "Personal DNA"
    assert load_config(config_path).active_profile_id == "profile-peter"


def test_music_discovery_play_ignores_items_without_backend_id(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.client.music_discovery_play = Mock()  # type: ignore[method-assign]

    backend.playMusicDiscoveryItem(json.dumps({"section_id": "daily"}))

    backend.client.music_discovery_play.assert_not_called()


@pytest.mark.parametrize(("response", "error_key"), [
    ({"success": True}, ""),
    ({"success": True, "playback": {"title": "Confirmed track"}}, ""),
    ({"success": True, "played": True, "item": {"id": "recommendation"}}, ""),
    ({"success": True, "played": True, "item": {"id": "recommendation"},
      "action_outcome": {"state": "dispatched", "readback_confirmed": False}}, ""),
    ({"success": True, "played": True, "item": {"id": "recommendation"},
      "action_outcome": {"state": "not_dispatched"}}, "music_discovery_play_failed"),
    ({"success": True, "action_outcome": {"state": "unknown"}}, "music_discovery_play_unconfirmed"),
    ({"success": True, "played": True, "item": {"id": "recommendation"},
      "playback": {"device": {"id": "output-only"}}}, ""),
    ({"success": True, "played": False}, "music_discovery_play_unconfirmed"),
    ({"success": True, "played": True, "item": {"id": "another-item"}}, "music_discovery_play_unconfirmed"),
    ({"success": False, "action_outcome": {"state": "unknown"}}, "music_discovery_play_unconfirmed"),
    ({"success": False}, "music_discovery_play_failed"),
    ({}, "music_discovery_play_failed"),
    ({"success": "true"}, "music_discovery_play_failed"),
])
def test_discovery_play_closes_only_on_acknowledged_playback(tmp_path: Path, response: dict, error_key: str) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend.client.music_discovery_play = Mock(return_value=response)
    backend.client.music_discovery_feed = Mock(side_effect=BackendUnavailable("fixture read error"))
    backend._load_queue_worker = Mock()
    backend._refresh_worker = Mock()
    backend._executor.submit = Mock()
    backend._apply_playback(Playback(title="Previously observed", output_device_id="current-output"))
    completions = []
    backend.musicDiscoveryPlayed.connect(lambda section, item: completions.append((section, item)))
    payload = json.dumps({"section_id": "rediscover", "discovery_item_id": "recommendation"})

    backend.playMusicDiscoveryItem(payload)
    backend.playMusicDiscoveryItem(payload)
    backend._executor.submit.assert_called_once()
    backend._executor.submit.call_args.args[0]()

    accepted = not error_key
    assert completions == ([("rediscover", "recommendation")] if accepted else [])
    if not accepted:
        assert not backend.musicDiscoveryError
        assert backend.musicDiscoveryActionError == {"sectionId": "rediscover", "itemId": "recommendation", "key": error_key}
    assert backend.musicDiscoveryPlayingId == ""
    assert backend.client.music_discovery_feed.call_count == int(accepted)
    assert backend._load_queue_worker.call_count == int(accepted)
    assert backend._refresh_worker.call_count == int(accepted)
    assert backend.playback.title == response.get("playback", {}).get("title", "Previously observed")
    if response.get("playback", {}).get("device"):
        assert backend.outputDeviceId == "current-output"


def test_old_discovery_play_completion_leaves_current_spinner_active(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    payload = json.dumps({"section_id": "daily", "discovery_item_id": "suggestion"})

    backend.playMusicDiscoveryItem(payload)
    old_done = backend._run.call_args.kwargs["done"]
    backend.cfg.active_profile_id = "profile-b"
    backend._clear_profile_scoped_caches(preserve_session=True)
    backend.playMusicDiscoveryItem(payload)
    new_done = backend._run.call_args.kwargs["done"]

    old_done()
    assert backend.musicDiscoveryPlayingSectionId == "daily"
    assert backend.musicDiscoveryPlayingId == "suggestion"
    new_done()
    assert backend.musicDiscoveryPlayingSectionId == backend.musicDiscoveryPlayingId == ""


@pytest.mark.parametrize("stage", ["config", "request", "confirmation"])
def test_discovery_play_ignores_results_when_profile_changes(tmp_path, stage):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend.cfg.active_profile_id = "profile-a"
    backend._sync_config_from_disk = Mock()
    backend.client.music_discovery_play = Mock(return_value={"success": True})
    backend._executor.submit = Mock()
    confirmed = Mock()
    backend.musicDiscoveryPlayed.connect(confirmed)
    payload = json.dumps({"section_id": "daily", "discovery_item_id": "suggestion"})

    if stage == "config":
        backend._sync_config_from_disk.side_effect = lambda: setattr(backend.cfg, "active_profile_id", "profile-b")
        backend.playMusicDiscoveryItem(payload)
        backend._executor.submit.assert_not_called()
    elif stage == "request":
        def respond(_item, *, scope_current):
            assert scope_current()
            backend.cfg.active_profile_id = "profile-b"
            return {"success": True, "playback": {"title": "Previous profile"}}

        backend.client.music_discovery_play.side_effect = respond
        backend.playMusicDiscoveryItem(payload)
        backend._executor.submit.call_args.args[0]()
        backend.client.music_discovery_play.assert_called_once()
    else:
        ticket = backend._private_read_context()
        backend.cfg.active_profile_id = "profile-b"
        backend._musicDiscoveryPlayConfirmed.emit(
            (ticket, backend._music_discovery_consent_epoch), "daily", "suggestion", "",
            Playback(title="Previous profile"), time.monotonic(),
        )

    confirmed.assert_not_called()
    assert backend.playback.title == ""


@pytest.mark.parametrize("operation", ["play", "feedback", "feed", "refresh"])
def test_discovery_ignores_actual_https_reply_from_old_profile(tmp_path: Path, monkeypatch, operation):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
    ))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend._music_discovery_feedback_supported = True
    backend._load_queue_worker = Mock()
    backend._refresh_worker = Mock()

    def reply(*_args, **_kwargs):
        backend.cfg.active_profile_id = "replacement"
        response = Mock(status_code=200, content=b"reply")
        response.json.return_value = {"success": True, "profile_id": "original", "enabled": True, "sections": [
            {"id": "stale", "items": [{"id": "old-item", "title": "Original profile recommendation"}]},
        ]}
        return response

    post = Mock(side_effect=reply)
    get = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    monkeypatch.setattr("djconnect_pi.ha.requests.get", get)
    payload = json.dumps({"discovery_item_id": "suggestion", "section_id": "daily"})
    if operation in {"feed", "refresh"}:
        backend._music_discovery_feed_worker(manual=operation == "refresh")
    else:
        if operation == "play":
            backend.playMusicDiscoveryItem(payload)
        else:
            backend.sendMusicDiscoveryFeedback(payload, "not_for_me")
        backend._executor.submit.call_args.args[0]()

    assert backend.cfg.active_profile_id == "replacement"
    assert post.call_count == int(operation != "feed")
    assert get.call_count == int(operation == "feed")
    assert not backend.musicDiscoveryItems
    assert not backend.musicDiscoveryActionError
    backend._load_queue_worker.assert_not_called()
    backend._refresh_worker.assert_not_called()


def test_discovery_play_ack_does_not_replace_newer_independent_playback(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._sync_config_from_disk = Mock()
    backend._executor.submit = Mock()
    backend._persist_backend_summary = Mock()
    backend._load_queue_worker = Mock()
    backend._refresh_worker = Mock()
    backend._music_discovery_feed_worker = Mock()

    def respond(_item, *, scope_current):
        assert scope_current()
        backend._apply_playback_status(Playback(title="Newer playback"), backend._about_music_scope(),
                                       time.monotonic(), {"success": True})
        return {"success": True, "playback": {"title": "Previous playback"}}

    backend.client.music_discovery_play = Mock(side_effect=respond)
    confirmed = Mock()
    backend.musicDiscoveryPlayed.connect(confirmed)
    backend.playMusicDiscoveryItem(json.dumps({"section_id": "daily", "discovery_item_id": "suggestion"}))
    backend._executor.submit.call_args.args[0]()
    assert backend.title == "Newer playback"
    confirmed.assert_called_once_with("daily", "suggestion", "")
    backend._refresh_worker.assert_called_once()
    backend.shutdown()


@pytest.mark.parametrize("stage", ["queued", "different_receipt", "matching_receipt"])
@pytest.mark.parametrize("action", ["play", "feedback"])
def test_discovery_actions_stay_bound_to_the_selected_recording(tmp_path, stage, action):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._sync_config_from_disk = Mock()
    backend._executor.submit = Mock()
    backend._persist_backend_summary = Mock()
    backend._load_queue_worker = Mock()
    backend._refresh_worker = Mock()
    backend._music_discovery_feed_worker = Mock()
    original = "spotify:track:" + "a" * 22
    replacement = "spotify:track:" + "b" * 22
    backend._apply_music_discovery_data({"success": True, "feedback_supported": True, "sections": [
        {"id": "daily", "items": [{"id": "same-id", "title": "Original", "uri": original}]},
    ]})
    item, = backend.musicDiscoveryItems
    def replace_recommendation():
        backend._apply_music_discovery_data({"success": True, "feedback_supported": True, "sections": [
            {"id": "daily", "items": [{"id": "same-id", "title": "Replacement", "uri": replacement}]},
        ]})

    def respond(*_args, scope_current):
        assert scope_current()
        if stage == "matching_receipt":
            replace_recommendation()
        return {"success": True, "played": True, "feedback": "not_for_me",
                "item": {"id": "same-id", "uri": original if stage == "matching_receipt" else replacement}}

    confirmed = Mock()
    if action == "play":
        backend.musicDiscoveryPlayed.connect(confirmed)
        operation = backend.client.music_discovery_play = Mock(side_effect=respond)
        backend.playMusicDiscoveryItem(item["payload"], item["_media_key"])
        assert backend.musicDiscoveryPlayingMediaKey == item["_media_key"]
    else:
        backend.musicDiscoveryFeedbackConfirmed.connect(confirmed)
        operation = backend.client.music_discovery_feedback = Mock(side_effect=respond)
        backend.sendMusicDiscoveryFeedback(item["payload"], "not_for_me", item["_media_key"])
    job = backend._executor.submit.call_args.args[0]
    if stage == "queued":
        replace_recommendation()
    job()
    assert operation.call_count == (0 if stage == "queued" else 1)
    if stage == "matching_receipt":
        confirmed.assert_called_once_with("daily", "same-id", item["_media_key"])
    else:
        confirmed.assert_not_called()
    assert [row["title"] for row in backend.musicDiscoveryItems] == [
        "Original" if stage == "different_receipt" else "Replacement"]
    if stage == "different_receipt":
        assert backend.musicDiscoveryActionError["mediaKey"] == item["_media_key"]
    backend.shutdown()


@pytest.mark.parametrize(("receipt", "accepted"), [
    ({"success": True}, True),
    ({"success": True, "feedback": "not_for_me", "item": {"id": "fixture-id"}}, True),
    ({"success": True, "feedback": "not_for_me", "item": {"id": "fixture-id"},
      "music_dna_feedback_recorded": False}, True),
    ({"success": True, "action_outcome": {"state": "not_dispatched"}}, False),
    ({"success": True, "music_dna_feedback_recorded": False}, False),
    ({"success": True, "feedback": "not_for_me", "item": {
        "id": "fixture-id", "uri": "spotify:track:" + "a" * 22}}, True),
    ({"success": True, "feedback": "hide_artist", "item": {"id": "fixture-id"}}, False),
    ({"success": True, "feedback": "not_for_me", "item": {"id": "other-id"}}, False),
    ({"success": True, "feedback": "not_for_me"}, False),
    ({"success": True, "result_available": False, "operation_receipt": {"phase": "confirmed"}}, False),
    ({"success": False}, False),
    ({}, False),
])
def test_discovery_feedback_removes_only_acknowledged_recommendation(tmp_path, receipt, accepted):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    uri = "spotify:track:" + "a" * 22
    backend._apply_music_discovery_data({"success": True, "feedback_supported": True, "sections": [
        {"id": "daily", "items": [{"id": "fixture-id", "title": "Selected", "uri": uri}]},
        {"id": "similar", "items": [{"id": "fixture-id", "title": "Different section", "uri": uri}]},
        {"id": "mixed", "items": [{"id": "alias", "title": "Same recording", "uri": uri},
                                   {"id": "independent", "title": "Unrelated"}]},
    ]})
    backend.client.music_discovery_feedback = Mock(return_value=receipt)
    backend.client.music_discovery_feed = Mock(side_effect=BackendUnavailable("fixture read error"))
    backend._executor.submit = Mock()
    confirmed = Mock()
    backend.musicDiscoveryFeedbackConfirmed.connect(confirmed)

    selected = backend.musicDiscoveryItems[0]
    backend.sendMusicDiscoveryFeedback(selected["payload"], "not_for_me")
    original_titles = ["Selected", "Different section", "Same recording", "Unrelated"]
    assert [item["title"] for item in backend.musicDiscoveryItems] == original_titles
    backend._executor.submit.call_args.args[0]()

    if accepted:
        media_key = selected["_media_key"] if receipt.get("item", {}).get("uri") else ""
        confirmed.assert_called_once_with("daily", "fixture-id", media_key)
        if receipt.get("item", {}).get("uri"):
            expected = ["Unrelated"]
        elif "item" in receipt:
            expected = ["Same recording", "Unrelated"]
        else:
            expected = original_titles[1:]
        assert [item["title"] for item in backend.musicDiscoveryItems] == expected
        backend.client.music_discovery_feed.assert_called_once()
    else:
        confirmed.assert_not_called()
        assert [item["title"] for item in backend.musicDiscoveryItems] == original_titles
        if receipt.get("result_available") is False:
            assert not backend.musicDiscoveryActionError
            backend.client.music_discovery_feed.assert_called_once()
        else:
            assert not backend.musicDiscoveryError
            assert backend.musicDiscoveryActionError == {
                "sectionId": "daily", "itemId": "fixture-id", "key": "music_discovery_feedback_failed",
            }
            backend.client.music_discovery_feed.assert_not_called()


@pytest.mark.parametrize("action", ["play", "feedback"])
@pytest.mark.parametrize("issue", ["music_dna_disabled", "music_dna_context_changed"])
@pytest.mark.parametrize("stale", [False, True])
def test_discovery_action_disabled_response_withdraws_only_the_original_context(tmp_path, action, issue, stale):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "original-profile"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._load_queue_worker = Mock()
    backend._refresh_worker = Mock()
    backend._music_discovery_feed_worker = Mock()
    backend._run = Mock()
    confirmed = Mock()
    backend.musicDiscoveryPlayed.connect(confirmed)
    backend.musicDiscoveryFeedbackConfirmed.connect(confirmed)
    backend._apply_playback(Playback(title="Earlier track"))
    old_feed = {"success": True, "enabled": True, "feedback_supported": True, "sections": [
        {"id": "daily", "items": [{"id": "one", "title": "Recommendation", "uri": "spotify:track:one"}]},
    ]}
    backend._apply_music_dna_data({"success": True, "enabled": True, "profile": {"summary": "Old summary"}})
    backend._apply_music_discovery_data(old_feed)
    revision = backend.musicDnaContextRevision
    payload = backend.musicDiscoveryItems[0]["payload"]

    def acknowledge(*args, scope_current):
        assert scope_current()
        if stale:
            backend.cfg.active_profile_id = "current-profile"
            backend.cfg.explicit_profile_id = "current-profile"
            backend._clear_profile_scoped_caches(preserve_session=True)
            backend._apply_music_dna_data({"success": True, "enabled": True, "profile": {"summary": "New summary"}})
            backend._apply_music_discovery_data(old_feed)
        return {"success": True, "enabled": False, "reason": issue, "sections": []}

    send = Mock(side_effect=acknowledge)
    setattr(backend.client, f"music_discovery_{action}", send)
    if action == "play":
        backend.playMusicDiscoveryItem(payload)
    else:
        backend.sendMusicDiscoveryFeedback(payload, "not_for_me")
    command = backend._run.call_args
    command.args[1]()
    command.kwargs["done"]()

    send.assert_called_once()
    confirmed.assert_not_called()
    backend._load_queue_worker.assert_not_called()
    backend._refresh_worker.assert_not_called()
    backend._music_discovery_feed_worker.assert_not_called()
    assert backend.playback.title == "Earlier track" and not backend.toastVisible
    assert backend.musicDnaContextRevision == revision + 1
    if stale:
        assert backend.musicDnaEnabled and backend.musicDnaSummary == "New summary"
        assert backend.musicDiscoveryItems and backend.musicDiscoveryFeedbackSupported
        assert not backend.musicDiscoveryDnaDisabled and not backend.musicDiscoveryNeedsRecovery
    else:
        assert not backend.musicDnaLoaded and not backend.musicDnaSummary
        assert not backend.musicDiscoveryItems and not backend.musicDiscoveryFeedbackSupported
        assert backend.musicDiscoveryDnaDisabled == (issue == "music_dna_disabled")
        assert backend.musicDiscoveryNeedsRecovery == (issue == "music_dna_context_changed")


@pytest.mark.parametrize("version_mismatch", [False, True])
def test_ask_dj_send_is_not_queued_offline_or_with_an_incompatible_backend(tmp_path, version_mismatch):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    backend._set_backend_available(version_mismatch)
    backend._version_mismatch_visible = version_mismatch

    assert backend.sendAskDjQuestion("Keep this draft") is False
    backend._question_executor.submit.assert_not_called()
    assert not backend.askDjBusy and backend.askDjMessages == []


@pytest.mark.parametrize("change", [None, "other-caption", "other-request", "expired", "expired-at-tap", "closed", "updated"])
def test_ask_dj_catalogue_choices_require_matching_profile_history_and_a_live_offer(tmp_path, change):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="owner", explicit_profile_id="owner"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    backend._run = Mock()
    backend._send_ask_dj_action_worker = Mock(return_value={"success": True})
    backend.djSession._clock = Mock(wraps=backend.djSession._clock)
    backend.djSession._clock.now.return_value = 1000
    transport = backend.djSession.transport
    transport.private_scope_owner = Mock(return_value="owner")
    reply = {}
    track = {"kind": "track", "title": "Alive", "artist": "Pearl Jam", "uri": "spotify:track:fixture",
             "command": "ask_dj_play_recommendation", "result_set_id": "catalogue", "action_id": "choice"}

    def answer(_binding, _question, request_id, _owner, **_context):
        reply.update(id="assistant", client_message_id=request_id, role="assistant",
                     text="1 nummer gevonden.\n1. Alive — Pearl Jam", text_source="qualified_catalog_result",
                     items=[track], playback_actions=[track])
        return {"success": True, "assistant_message": reply, "result_set": {"schema_version": 1,
                "result_set_id": "catalogue", "expires_in": 0 if change == "expired" else 60, "items": [track]}}

    def history(_binding, _owner):
        if change == "closed":
            backend.cancelAskDjHistoryOpen()
        return {"success": True, "history_scope": "profile", "owner_profile_id": "owner", "history_revision": 1,
                "messages": [{"id": reply["id"], "role": "assistant",
                    "client_message_id": "other" if change == "other-request" else reply["client_message_id"],
                    "text": "Andere zoekopdracht" if change == "other-caption" else "1 nummer gevonden."}]}

    transport.standalone_question = Mock(side_effect=answer)
    transport.standalone_history = Mock(side_effect=history)
    assert backend.sendAskDjQuestion("Wat heb je van Pearl Jam?")
    backend._question_executor.submit.call_args.args[0]()
    [visible] = backend.askDjMessages
    assert not backend._ask_dj_messages[0]["actions"]
    if change in {None, "expired-at-tap", "updated"}:
        assert visible["text"] == "1 nummer gevonden."
        [item] = visible["items"]
        assert item["title"] == "Alive" and item["playbackActionIndex"] == 0
        [action] = visible["actions"]
        latest = history(None, None)
        latest["history_revision"] = 2
        assert backend._apply_ask_dj_data(latest)
        assert backend.askDjMessages[0]["actions"] == [action]
        assert not backend.playAskDjCatalogueChoice("id:other", 0, action["payload"])
        assert backend.playAskDjCatalogueChoice("id:assistant", 0, action["payload"])
        assert not backend.playAskDjCatalogueChoice("id:assistant", 0, action["payload"])
        if change == "expired-at-tap":
            backend.djSession._clock.now.return_value = 1060
        if change == "updated":
            latest["history_revision"] = 3
            latest["messages"][0]["text"] = "Inmiddels gewijzigd."
            assert backend._apply_ask_dj_data(latest)
        backend._run.call_args.args[1]()
        assert backend._send_ask_dj_action_worker.call_count == (0 if change else 1)
        if not change:
            assert backend._send_ask_dj_action_worker.call_args.args == (track,)
        else:
            assert not backend.askDjMessages[0]["actions"]
    else:
        assert not visible["items"] and not visible["actions"]
        assert not backend.playAskDjCatalogueChoice("id:assistant", 0, json.dumps(track))
    backend.shutdown()


@pytest.mark.parametrize("session_id", ["", "active-session"])
@pytest.mark.parametrize("session_changes", [False, True])
def test_standalone_private_catalogue_does_not_depend_on_history(tmp_path, session_id, session_changes):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="owner", explicit_profile_id="owner"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    backend._run = Mock()
    backend.djSession.ask_dj_session_destination = Mock(return_value=session_id)
    backend.djSession._clock = Mock(wraps=backend.djSession._clock)
    backend.djSession._clock.now.return_value = 1000
    transport = backend.djSession.transport
    transport.private_scope_owner = Mock(return_value="owner")
    transport.standalone_history = Mock()
    track = {"kind": "track", "title": "Alive", "result_set_id": "catalogue", "action_id": "choice"}

    def answer(_binding, _question, request_id, _owner, **_context):
        return {
            "success": True, "owner_profile_id": "owner", "client_message_id": request_id,
            "text": "Filtered recordings", "text_source": "qualified_catalog_result", "is_generated_text": False,
            "action": "none", "intent": {"intent": "shown_result_list"}, "history_persisted": False,
            "playback_actions": [track], "result_set": {
                "schema_version": 1, "result_set_id": "catalogue", "expires_in": 60, "items": [track]},
            "conversation": {"history_scope": "private_ephemeral", "schema_version": 1, "input_type": "text",
                             "turn_id": "catalogue-turn", "entry_ids": [],
                             "context": {"session_id": session_id} if session_id else {}},
        }

    transport.standalone_question = Mock(side_effect=answer)
    assert backend.sendAskDjQuestion("Which tracks?")
    backend._question_executor.submit.call_args.args[0]()
    assert backend._ask_dj_catalogue_reply[1] == 1060
    backend.djSession._clock.now.return_value = 1010
    assert backend.sendAskDjQuestion("Which ones again?")
    backend._question_executor.submit.call_args.args[0]()
    assert backend._ask_dj_catalogue_reply[1] == 1060
    transport.standalone_history.assert_not_called()
    [visible] = backend.askDjMessages
    assert visible["text"] == "Filtered recordings" and visible["privateCatalogue"]
    assert not visible["contextEligible"] and not backend._ask_dj_messages
    speaker = {"kind": "output", "command": "ask_dj_play_recommendation_on_output",
               "device_id": "speaker-a", "title": "Living room",
               "result_set_id": "speakers", "action_id": "first-output"}

    def play(_binding, _session, request_id, result_id, action_id):
        assert _session == (session_id or None)
        receipt = answer(None, None, request_id, "owner")
        if (result_id, action_id) == ("catalogue", "choice"):
            return {**receipt, "action": "select_output", "playback_actions": [speaker], "result_set": {
                "schema_version": 1, "result_set_id": "speakers", "expires_in": 45, "items": [speaker]}}
        assert (result_id, action_id) == ("speakers", "first-output")
        return {**receipt, "action": "play", "selected_action_id": action_id}

    transport.play_reply_choice = Mock(side_effect=play)
    key = "id:" + visible["id"]
    [choice] = visible["actions"]
    assert not backend.playAskDjCatalogueChoice("id:other", 0, choice["payload"])
    assert backend.playAskDjCatalogueChoice(key, 0, choice["payload"])
    args = backend._run.call_args
    if session_changes:
        backend.djSession.ask_dj_session_destination.return_value = "successor-session"
        args.args[1]()
        args.kwargs["done"]()
        transport.play_reply_choice.assert_not_called()
        assert not backend.askDjMessages
        backend.shutdown()
        return
    args.args[1]()
    args.kwargs["done"]()
    [output] = backend.askDjMessages[0]["actions"]
    assert output["isOutput"] and output["outputName"] == "Living room"
    assert backend.playAskDjCatalogueChoice(key, 0, output["payload"])
    args = backend._run.call_args
    args.args[1]()
    args.kwargs["done"]()
    assert transport.play_reply_choice.call_count == 2
    assert not backend.askDjMessages[0]["actions"]
    backend.cancelAskDjHistoryOpen()
    assert not backend.askDjMessages
    backend.shutdown()


@pytest.mark.parametrize("withdrawal", ["expiry", "revision", "session", "screen"])
def test_standalone_ask_dj_forecast_withdraws_without_entering_history(tmp_path, withdrawal):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="owner", explicit_profile_id="owner"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    controller = backend.djSession
    frame = FORECAST_FRAMES[0]
    controller._session = forecast_session(frame)
    controller._caps = deepcopy(FORECAST_CAPS)
    controller._clock = Mock(wraps=controller._clock)
    controller._clock.now.return_value = frame["now"]
    session_id = controller._session["session_id"]
    controller.ask_dj_session_destination = Mock(return_value=session_id)
    transport = controller.transport
    transport.private_scope_owner = Mock(return_value="owner")
    transport.standalone_history = Mock()

    def answer(_binding, _question, request_id, _owner, *, active_session_id):
        assert active_session_id == session_id
        return {
            "success": True, "owner_profile_id": "owner", "client_message_id": request_id,
            "history_persisted": False, "text_source": "qualified_private_projection",
            "action": "none", "is_generated_text": False, "intent": {"intent": "session_forecast_information"},
            "text": "Forecast with an unqualified queue",
            "session_forecast": deepcopy(frame["projection"]),
            "conversation": {"history_scope": "private_ephemeral", "schema_version": 1, "input_type": "text",
                             "turn_id": "forecast-turn", "entry_ids": [], "context": {"session_id": session_id}},
        }

    transport.standalone_question = Mock(side_effect=answer)
    try:
        assert backend.sendAskDjQuestion("Show the forecast")
        backend._question_executor.submit.call_args.args[0]()
        [visible] = backend.askDjMessages
        assert visible["text"] == frame["projection"]["summary"]
        assert visible["privateCatalogue"] and not visible["actions"] and not visible["contextEligible"]
        assert not backend._ask_dj_messages
        transport.standalone_history.assert_not_called()
        if withdrawal == "expiry":
            controller._clock.now.return_value = backend._ask_dj_catalogue_reply[1]
            backend._ask_dj_catalogue_timer.timeout.emit()
        elif withdrawal == "revision":
            controller._session["broadcast"]["session_forecast"]["revision"] += 1
            controller.changed.emit()
        elif withdrawal == "session":
            controller.ask_dj_session_destination.return_value = "next-session"
            controller.changed.emit()
        else:
            backend.cancelAskDjHistoryOpen()
        QCoreApplication.processEvents()
        assert not backend.askDjMessages and backend._ask_dj_catalogue_reply is None
    finally:
        backend.shutdown()


def test_standalone_horizon_queue_expires_before_the_answer(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    controller = backend.djSession
    controller._clock = Mock(wraps=controller._clock)
    controller._clock.now.return_value = 1000
    controller.ask_dj_session_destination = Mock(return_value="session")
    controller.ask_dj_observed_reply_valid = Mock(return_value=True)
    live = {"id": "horizon", "text": "Horizon", "privateCatalogue": True, "privateObservation": {},
            "catalogueSession": "session", "catalogueResultId": "queue", "choiceDeadline": 1010,
            "queueSourceUrl": "https://open.spotify.com/track/0000000000000000000001",
            "actions": [{"payload": "original-choice"}]}
    try:
        ticket = backend._private_read_context()
        assert backend._install_ask_dj_catalogue_reply(ticket, 1060, live)
        assert backend.askDjMessages[0]["actions"] == live["actions"]
        assert backend._install_ask_dj_catalogue_reply(ticket, 1060, {**live, "choiceDeadline": 1040})
        controller._clock.now.return_value = 1010
        assert not backend.playAskDjCatalogueChoice("id:horizon", 0, "original-choice")
        backend._ask_dj_catalogue_timer.timeout.emit()
        [answer] = backend.askDjMessages
        assert answer["text"] == "Horizon" and not answer["actions"] and not answer["queueSourceUrl"]
        controller._clock.now.return_value = 1060
        backend._ask_dj_catalogue_timer.timeout.emit()
        assert not backend.askDjMessages
    finally:
        backend.shutdown()


@pytest.mark.parametrize("history_mode", ["unconfirmed", "confirmed_receipt", "unavailable", "stale", "empty"])
def test_ask_dj_distinguishes_missing_answer_from_unconfirmed_delivery(tmp_path, history_mode):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    transport = backend.djSession.transport
    transport.binding = Mock(return_value=transport.binding())
    transport.private_scope_owner = Mock(return_value="owner")
    accepted = history_mode != "unconfirmed"
    transport.standalone_question = Mock(side_effect=None if accepted else SessionError("uncertain"))
    if history_mode == "confirmed_receipt":
        transport.standalone_question.side_effect = SessionError("uncertain", "operation_confirmed")
    transport.standalone_history = Mock(side_effect=SessionError("unavailable"))
    if history_mode == "stale":
        backend._ask_dj_history_revision = 3
        transport.standalone_history = Mock(return_value={
            "success": True, "history_revision": 2,
            "messages": [{"id": "stale-answer", "role": "assistant", "text": "Stale answer"}],
        })
    if history_mode == "empty":
        transport.standalone_history = Mock(return_value={"success": True, "messages": []})
    unsent = Mock()
    backend.askDjUnsentDraft.connect(unsent)

    assert backend.sendAskDjQuestion("Is there an answer?")
    backend._question_executor.submit.call_args.args[0]()

    transport.standalone_question.assert_called_once()
    assert transport.standalone_history.call_count == int(accepted)
    key = "session_question_accepted_unavailable" if accepted else "session_question_uncertain"
    assert backend.toastText == backend.t(key)
    assert backend.askDjDeliveryKey == key
    backend._apply_ask_dj_refresh_result({"success": False})
    assert backend.askDjDeliveryKey == key
    backend._apply_ask_dj_refresh_result({"success": True, "messages": []})
    assert backend.askDjDeliveryKey == key
    assert backend.askDjUnconfirmedQuestion == ("" if accepted else "Is there an answer?")
    assert not backend.askDjBusy and backend.askDjMessages == []
    message_id = transport.standalone_question.call_args.args[2]
    backend._apply_ask_dj_refresh_result({
        "success": True,
        "messages": [
            {"id": "other-question", "role": "user", "client_message_id": "unrelated", "text": "Is there an answer?"},
        ],
    })
    assert backend.askDjUnconfirmedQuestion == ("" if accepted else "Is there an answer?")
    backend._apply_ask_dj_refresh_result({
        "success": True,
        "messages": [
            {"id": "question", "role": "user", "client_message_id": message_id, "text": "Question"},
            {"id": "other", "role": "assistant", "client_message_id": "unrelated", "text": "Other answer"},
        ],
    })
    assert backend.askDjDeliveryKey == key
    assert not backend.askDjUnconfirmedQuestion
    answer = {
        "success": True,
        "history_revision": 4,
        "messages": [{"id": "answer", "role": "assistant", "client_message_id": message_id, "text": "Answer"}],
    }
    if history_mode == "stale":
        backend.client.ask_dj_history = Mock(return_value=answer)
        backend._persist_backend_summary = Mock()
        backend._poll_ask_dj_history_worker()
        backend.client.ask_dj_history.assert_called_once_with(3, clear_revision=0, scope_current=ANY)
    else:
        backend._apply_ask_dj_refresh_result(answer)
    assert not backend.askDjDeliveryKey
    assert not backend.askDjUnconfirmedQuestion
    assert any(message["id"] == "answer" for message in backend.askDjMessages)
    transport.standalone_question.assert_called_once()
    unsent.assert_not_called()


def test_ask_dj_history_poll_reconciles_uncertain_delivery(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    backend._persist_backend_summary = Mock()
    transport = backend.djSession.transport
    transport.private_scope_owner = Mock(return_value="owner")
    transport.standalone_question = Mock(side_effect=SessionError("uncertain"))
    transport.standalone_history = Mock()
    assert backend.sendAskDjQuestion("Is there an answer?")
    backend._question_executor.submit.call_args.args[0]()
    message_id = transport.standalone_question.call_args.args[2]
    key = "session_question_uncertain"
    assert backend.askDjDeliveryKey == key

    backend.client.ask_dj_history = Mock(side_effect=[
        {"success": True, "messages": [
            {"id": "other", "role": "assistant", "client_message_id": "unrelated", "text": "Other answer"},
        ]},
        {"success": True, "messages": [
            {"id": "answer", "role": "assistant", "client_message_id": message_id, "text": "Answer"},
        ]},
    ])
    backend._poll_ask_dj_history_worker()
    assert backend.askDjDeliveryKey == key
    backend._poll_ask_dj_history_worker()
    assert not backend.askDjDeliveryKey
    assert any(message["id"] == "answer" for message in backend.askDjMessages)
    transport.standalone_history.assert_not_called()
    transport.standalone_question.assert_called_once()


@pytest.mark.parametrize("changed", [None, "destination", "server-destination", "owner", "background",
                                     "selected", "withdrawn", "withdrawn-after-tap"])
def test_ask_dj_busy_question_retries_only_in_its_original_scope(tmp_path, changed):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    transport = backend.djSession.transport
    transport.binding = Mock(return_value=transport.binding())
    transport.private_scope_owner = Mock(return_value="owner")
    transport.standalone_question = Mock(side_effect=SessionError("conversation_busy"))
    transport.standalone_history = Mock()
    backend.djSession.ask_dj_session_destination = Mock(return_value="first-session")
    current = "next-session" if changed == "server-destination" else "first-session"
    transport.active = Mock(return_value={"success": True, "session": {
        "session_id": current, "runtime_state": "active", "broadcast": {"session": {"session_id": current}},
    }})

    selected = changed in {"selected", "withdrawn", "withdrawn-after-tap"}
    if selected:
        backend.askDjContextEntry = Mock(return_value={"session_id": "first-session", "entry_id": "original"})
        assert backend.sendAskDjQuestion("Original question", "reply", "first-session", "original")
    else:
        assert backend.sendAskDjQuestion("Original question")
    worker = backend._question_executor.submit
    worker.call_args.args[0]()
    assert backend.askDjDeliveryKey == "session_question_busy"
    worker.assert_called_once()
    transport.standalone_question.assert_called_once()
    if changed == "destination":
        backend.djSession.ask_dj_session_destination.return_value = "next-session"
    elif changed == "owner":
        transport.private_scope_owner.return_value = "next-owner"
    elif changed == "background":
        backend.setApplicationForeground(False)
    elif changed == "withdrawn":
        backend.askDjContextEntry.return_value = {}

    if changed in {"destination", "background", "withdrawn"}:
        assert not backend.retryBusyAskDjQuestion()
        worker.assert_called_once()
    else:
        assert backend.retryBusyAskDjQuestion() == "Original question"
        assert not backend.retryBusyAskDjQuestion()
        if changed == "withdrawn-after-tap":
            backend.askDjContextEntry.return_value = {}
        worker.call_args.args[0]()
    if changed not in {None, "selected"}:
        transport.standalone_question.assert_called_once()
    else:
        assert transport.standalone_question.call_count == 2
        assert transport.standalone_question.call_args_list[0] == transport.standalone_question.call_args_list[1]
    transport.standalone_history.assert_not_called()


@pytest.mark.parametrize("profile_error", [None, "offline", "denied"])
def test_ask_dj_returns_draft_if_profile_cannot_send(tmp_path, monkeypatch, profile_error):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    submit = Mock()
    monkeypatch.setattr(backend._question_executor, "submit", submit)
    transport = backend.djSession.transport
    monkeypatch.setattr(transport, "private_scope_owner", Mock(
        return_value=None, side_effect=SessionError(profile_error) if profile_error else None,
    ))
    send = Mock()
    monkeypatch.setattr(transport, "standalone_question", send)
    unsent = Mock()
    backend.askDjUnsentDraft.connect(unsent)
    assert backend.sendAskDjQuestion("Keep this draft")
    submit.call_args.args[0]()
    send.assert_not_called()
    unsent.assert_called_once_with("Keep this draft")
    key = "ask_dj_profile_check_failed" if profile_error == "offline" else "session_profile_missing"
    assert backend.toastText == backend.t(key)


@pytest.mark.parametrize("failure", ["denied", "profile_unavailable", "uncertain"])
def test_ask_dj_restores_a_draft_only_when_submission_rejects_profile_access(tmp_path, failure):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="profile-a"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    transport = backend.djSession.transport
    transport.private_scope_owner = Mock(return_value="profile-a")
    transport.standalone_question = Mock(side_effect=SessionError(failure))
    transport.standalone_history = Mock()
    unsent = Mock()
    backend.askDjUnsentDraft.connect(unsent)

    assert backend.sendAskDjQuestion("Keep this draft")
    backend._question_executor.submit.call_args.args[0]()
    transport.standalone_question.assert_called_once()
    transport.standalone_history.assert_not_called()
    if failure == "uncertain":
        unsent.assert_not_called()
        assert backend.askDjDeliveryKey == "session_question_uncertain"
    else:
        unsent.assert_called_once_with("Keep this draft")
        assert backend.askDjDeliveryKey == "session_profile_missing"
    backend.shutdown()


@pytest.mark.parametrize("session_id", ["", "original-session"])
def test_ask_dj_message_erasure_uses_the_original_scope_and_waits_for_confirmation(tmp_path, monkeypatch, session_id):
    from test_session_content_delete import CAPS, preview
    from test_session_history_delete import NOW, OP

    from djconnect_pi import session_content_delete

    ensure_app()
    config = tmp_path / "config.json"
    save_config(config, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                               active_profile_id="owner", explicit_profile_id="owner",
                               active_profile_type="personal", active_profile_privacy_mode="private"))
    backend = DJConnectBackend(config)
    owner = backend.djSession
    backend._session_executor.submit = Mock()
    backend._set_backend_available(True)
    monkeypatch.setattr(owner._clock, "now", lambda: NOW)
    monkeypatch.setattr(session_content_delete, "operation_id", lambda: OP)
    owner._session = {"session_id": "unrelated-active-session"}
    request = backend._ask_dj_context_request = object()
    backend._apply_ask_dj_delete_capabilities(backend._private_read_context(), request, CAPS)
    question = {"id": "user-message", "role": "user", "text": "Question"}
    answer = {"id": "dj-message", "role": "assistant", "text": "Answer"}
    question["session_turn"] = answer["session_turn"] = {"context": {"session_id": session_id} if session_id else {}}
    data = {"success": True, "history_scope": "profile", "owner_profile_id": "owner",
            "messages": [question, answer, {"id": "other", "role": "assistant", "text": "Keep me"}]}
    assert backend._apply_ask_dj_data(data)
    transport = owner.transport
    target = {"kind": "message", "session_id": session_id, "target_id": "dj-message"}
    transport.capabilities = Mock(return_value=CAPS)
    transport.prepare_content_delete = Mock(return_value=preview(
        transport.binding(), target=target, unit={"kind": "exchange", "session_id": session_id, "target_id": "original"},
        affected_entries=[], unavailable_message_ids=[],
    ))
    transport.delete_content = Mock(side_effect=SessionError("uncertain"))
    transport.content_delete_status = Mock(return_value="completed")
    owner.setAskDjContentDeleteVisible(True)

    assert not owner.beginContentDelete("message", "unrelated-active-session", "dj-message")
    ticket = backend._private_read_context()
    backend._apply_ask_dj_delivery(ticket, "session_question_uncertain", "other-request", ("Another question", ""))
    assert backend.askDjUnrelatedDeletionBlocked
    assert not owner.beginContentDelete("message", session_id, "dj-message")
    transport.prepare_content_delete.assert_not_called()
    backend._apply_ask_dj_delivery(ticket, "")
    assert owner.beginContentDelete("message", session_id, "dj-message")
    backend._session_executor.submit.call_args.args[0]()
    transport.prepare_content_delete.assert_called_once_with(transport.binding(), target)
    transport.delete_content.assert_not_called()
    lease = owner.screenState["content_delete"]["lease"]
    assert lease > 0
    backend._apply_ask_dj_delivery(ticket, "session_question_uncertain", "later-request", ("A new question", ""))
    assert not owner.confirmContentDelete(lease)
    transport.delete_content.assert_not_called()
    backend._apply_ask_dj_delivery(ticket, "")
    assert owner.beginContentDelete("message", session_id, "dj-message")
    backend._session_executor.submit.call_args.args[0]()
    assert owner.confirmContentDelete(owner.screenState["content_delete"]["lease"])
    backend._session_executor.submit.call_args.args[0]()
    assert {row["id"] for row in backend.askDjMessages} == {"user-message", "dj-message", "other"}
    assert owner.checkContentDeleteStatus()
    backend._apply_ask_dj_delivery(ticket, "session_question_uncertain", "status-blocker", ("Keep this question", ""))
    assert owner.screenState["content_delete"]["status_blocked"]
    backend._session_executor.submit.call_args.args[0]()
    transport.content_delete_status.assert_not_called()
    assert not owner.checkContentDeleteStatus()
    backend._apply_ask_dj_delivery(ticket, "")

    def completed_during_question(*_args):
        backend._apply_ask_dj_delivery(ticket, "session_question_uncertain", "receipt-blocker", ("Keep this too", ""))
        return "completed"

    transport.content_delete_status.side_effect = completed_during_question
    assert owner.checkContentDeleteStatus()
    backend._session_executor.submit.call_args.args[0]()
    assert backend.askDjUnconfirmedQuestion == "Keep this too"
    assert {row["id"] for row in backend.askDjMessages} == {"user-message", "dj-message", "other"}
    backend._apply_ask_dj_delivery(ticket, "")
    assert owner.checkContentDeleteStatus()
    transport.content_delete_status.assert_called_once()
    assert transport.content_delete_status.call_args.args[1] is transport.delete_content.call_args.args[1]
    assert [row["id"] for row in backend.askDjMessages] == ["other"]
    assert backend._apply_ask_dj_data({**data, "history_revision": 9})
    assert [row["id"] for row in backend.askDjMessages] == ["other"]
    backend.shutdown()


def test_ask_dj_can_fence_the_original_unconfirmed_request(tmp_path, monkeypatch):
    from test_session_content_delete import CAPS, preview
    from test_session_history_delete import NOW, OP

    from djconnect_pi import session_content_delete

    ensure_app()
    config = tmp_path / "config.json"
    save_config(config, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                               active_profile_id="owner", explicit_profile_id="owner",
                               active_profile_type="personal", active_profile_privacy_mode="private"))
    backend = DJConnectBackend(config)
    owner = backend.djSession
    backend._question_executor.submit = Mock()
    backend._session_executor.submit = Mock()
    backend._set_backend_available(True)
    monkeypatch.setattr(owner._clock, "now", lambda: NOW)
    monkeypatch.setattr(session_content_delete, "operation_id", lambda: OP)
    request = backend._ask_dj_context_request = object()
    ticket = backend._private_read_context()
    backend._apply_ask_dj_context_rows(ticket, request, ("original-session", [], ""))
    backend._apply_ask_dj_delete_capabilities(ticket, request, CAPS)
    owner.setAskDjContentDeleteVisible(True)
    transport = owner.transport
    transport.private_scope_owner = Mock(return_value="owner")
    transport.standalone_question = Mock(side_effect=SessionError("uncertain"))
    assert backend.sendAskDjQuestion("Original question")
    backend._question_executor.submit.call_args.args[0]()
    request_id = transport.standalone_question.call_args.args[2]
    assert backend.askDjUnconfirmedDeleteTarget == {"session_id": "original-session", "request_id": request_id}
    target = {"kind": "request", "session_id": "original-session", "target_id": request_id}
    transport.capabilities = Mock(return_value=CAPS)
    transport.prepare_content_delete = Mock(return_value=preview(
        transport.binding(), target=target,
        unit={"kind": "attempt", "session_id": "original-session", "target_id": "fenced"},
        affected_entries=[], removed_message_ids=[], unavailable_message_ids=[],
    ))
    transport.delete_content = Mock()

    assert not owner.beginContentDelete("request", "", request_id)
    assert owner.beginContentDelete("request", "original-session", request_id)
    backend._session_executor.submit.call_args.args[0]()
    transport.prepare_content_delete.assert_called_once_with(transport.binding(), target)
    transport.delete_content.assert_not_called()
    assert owner.confirmContentDelete(owner.screenState["content_delete"]["lease"])
    backend._session_executor.submit.call_args.args[0]()
    assert not backend.askDjUnconfirmedDeleteTarget and not backend.askDjDeliveryKey
    assert backend._apply_ask_dj_data({"success": True, "messages": [
        {"id": "late", "role": "assistant", "client_message_id": request_id, "text": "Late answer"},
        {"id": "other", "role": "assistant", "client_message_id": "unrelated", "text": "Other answer"},
    ]})
    assert [row["id"] for row in backend.askDjMessages] == ["other"]
    transport.standalone_question.assert_called_once()
    transport.delete_content.assert_called_once()
    backend.shutdown()


def test_ask_dj_does_not_send_without_a_confirmed_session_destination(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    request = backend._ask_dj_context_request = object()
    ticket = backend._private_read_context()
    backend._apply_ask_dj_context_rows(ticket, request, (None, [], ""))
    assert backend.askDjDestinationUnavailable
    assert not backend.sendAskDjQuestion("Keep this draft")
    backend._question_executor.submit.assert_not_called()

    backend._apply_ask_dj_context_rows(ticket, request, ("", [], ""))
    assert not backend.askDjDestinationUnavailable
    assert backend.sendAskDjQuestion("Keep this draft")
    backend._question_executor.submit.assert_called_once()


@pytest.mark.parametrize("withdrawn", [False, True])
def test_ask_dj_followup_uses_question_transport_only_for_original_reply(tmp_path, withdrawn):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    backend._run = Mock()
    backend.djSession.ask_dj_session_destination = Mock(return_value="active-session")
    transport = backend.djSession.transport
    binding = transport.binding()
    transport.binding = Mock(return_value=binding)
    transport.private_scope_owner = Mock(return_value="owner")
    transport.standalone_question = Mock()
    transport.standalone_history = Mock(return_value={"success": True, "messages": [
        {"id": "answer", "role": "assistant", "text": "Result"},
    ]})
    question = "Meer van Fixture"
    action = {"kind": "control", "command": "ask_dj_message", "text": question,
              "value": {"text": question}, "title": "Meer van deze artiest"}
    backend._ask_dj_messages = parse_ask_dj_messages({"messages": [
        {"id": "reply", "role": "assistant", "text": "Original", "playback_actions": [action]},
    ]})
    payload = backend._ask_dj_messages[0]["actions"][0]["payload"]
    assert not backend.sendAskDjAction(payload)
    assert not backend.sendAskDjFollowupAction("id:other", 0, payload)
    assert not backend.sendAskDjFollowupAction("id:reply", 1, payload)
    assert not backend.sendAskDjFollowupAction("id:reply", 0, "{}")
    assert backend.sendAskDjFollowupAction("id:reply", 0, payload)
    assert not backend.sendAskDjFollowupAction("id:reply", 0, payload)
    if withdrawn:
        backend._ask_dj_messages = []
    backend._question_executor.submit.call_args.args[0]()

    backend._run.assert_not_called()
    if withdrawn:
        transport.standalone_question.assert_not_called()
        transport.standalone_history.assert_not_called()
        assert backend.toastText == backend.t("session_question_reference_unavailable")
    else:
        transport.standalone_question.assert_called_once()
        sent_binding, sent_question, client_message_id, owner = transport.standalone_question.call_args.args
        assert (sent_binding, sent_question, owner) == (binding, question, "owner")
        assert len(client_message_id) == 32
        assert transport.standalone_question.call_args.kwargs == {"active_session_id": "active-session"}
        transport.standalone_history.assert_called_once_with(binding, "owner")
        assert {message["id"] for message in backend.askDjMessages} == {"reply", "answer"}
    assert not backend.askDjBusy


@pytest.mark.parametrize("still_available", [True, False])
def test_saved_music_origin_asks_in_profile_chat_without_a_session(tmp_path, still_available):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid", language="nl"))
    backend = DJConnectBackend(config_path)
    backend._question_executor.submit = Mock()
    session = backend.djSession
    session._standalone_saved_composer = Mock(return_value=True)
    session._standalone_exploration_question = Mock(return_value="Vertel me meer")
    selected = {"session_id": "saved-session", "entry_id": "saved-moment"}
    origin = {"can_discover_original": True}
    session._timeline = {"session": {"session_id": selected["session_id"]}, "entries": [
        {**selected, "kind": "dj_moment", "text": "A saved music origin story",
         "retained_until": "2099-01-01T00:00:00Z", "music_origin_display": origin},
    ]}
    transport = session.transport
    transport.private_scope_owner = Mock(return_value="owner")
    transport.active = Mock(return_value={"success": True, "session": None})
    transport.standalone_question = Mock(return_value={"success": True})
    transport.standalone_history = Mock(return_value={"messages": []})

    assert backend.exploreSavedAskDjEntry("saved-session", "saved-moment", True)
    origin["can_discover_original"] = still_available
    backend._question_executor.submit.call_args.args[0]()
    if still_available:
        transport.standalone_question.assert_called_once()
        assert transport.standalone_question.call_args.args[1] == "Vertel me over de originele opname"
        assert transport.standalone_question.call_args.kwargs == {"selected_entry": selected}
    else:
        transport.standalone_question.assert_not_called()
    backend.shutdown()


@pytest.mark.parametrize("available_on_selection", [True, False])
def test_ask_dj_help_selects_only_a_freshly_confirmed_example(tmp_path, monkeypatch, available_on_selection):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid",
                                   active_profile_id="fixture-owner", language="en",
                                   music_backend="spotify_direct", music_backend_capabilities={"supports_search": True}))
    backend = DJConnectBackend(config_path)
    backend._executor.submit = Mock()
    transport = backend.djSession.transport
    transport.capabilities = Mock(return_value={
        "success": True, "capabilities": {"ask_dj_examples": True},
        "contract_versions": {"ask_dj_examples": 1},
        "ask_dj_examples": {"schema_version": 1, "catalogue_id": CATALOGUE_ID,
                           "revision": CATALOGUE_REVISION, "sha256": CATALOGUE_SHA256, "qualified": True},
    })
    transport.ask_dj_help = Mock(side_effect=[
        HelpObservation(True, None, ("play.artist",)),
        HelpObservation(True, None, ("play.artist",) if available_on_selection else ()),
    ])
    selected = Mock()
    backend.askDjHelpSelected.connect(selected)

    backend.openAskDjHelp()
    backend._executor.submit.call_args.args[0]()
    published = {entry["id"]: entry for section in backend.askDjHelpSections for entry in section["examples"]}
    assert published["play.artist"]["available"]
    assert not published["discover.artist_tracks"]["available"]
    reads = backend._executor.submit.call_count
    backend.selectAskDjHelp("discover.artist_tracks", 6)
    assert backend._executor.submit.call_count == reads
    backend.selectAskDjHelp("play.artist", 7)
    backend.selectAskDjHelp("play.artist", 8)
    backend._executor.submit.call_args.args[0]()

    assert transport.ask_dj_help.call_count == 2
    if available_on_selection:
        selected.assert_called_once_with("Play [artist]", "[artist]", 7)
    else:
        selected.assert_not_called()

    deadline = backend._ask_dj_help_request[1]
    monkeypatch.setattr("djconnect_pi.app.elapsed_time", lambda: deadline + 0.1)
    backend._ask_dj_help_timer.timeout.emit()
    assert not backend.askDjHelpBusy and not backend.askDjSuggestions
    expired = {entry["id"]: entry for section in backend.askDjHelpSections for entry in section["examples"]}
    assert expired.keys() == published.keys()
    assert not any(entry["available"] for entry in expired.values())
    reads = backend._executor.submit.call_count
    backend.selectAskDjHelp("play.artist", 9)
    assert backend._executor.submit.call_count == reads
    backend.cfg.language = "nl"
    backend._invalidate_ask_dj_help_if_changed()
    assert backend.askDjHelpSections == []


@pytest.mark.parametrize("artist", ["An artist", "[artist]", ""])
def test_ask_dj_suggestions_require_three_distinct_qualified_prompts_with_filled_slots(artist):
    sections, candidates = project_help(
        "en", "active_session", ("play.artist", "discover.artist_tracks", "listen.current"),
        "spotify_direct", {"supports_search"}, {"active_session", "current_track"}, {}, artist,
    )
    assert sections[0]["examples"][0]["text"] == "Play [artist]"
    suggestions = select_suggestions(candidates, "fixture-visit")
    if artist == "An artist":
        assert len({item["intent"] for item in suggestions}) == 3
        assert suggestions[0]["id"] == "listen.current"
        assert all("[" not in item["text"] for item in suggestions)
    else:
        assert suggestions == []


@pytest.mark.parametrize("language", ["en", "nl", "de", "fr", "es"])
@pytest.mark.parametrize(("surface", "listening_id"), [
    ("ask_dj", "listen.queue"), ("active_session", "listen.artist"),
])
def test_demo_ask_dj_examples_are_complete_in_each_supported_language(language, surface, listening_id):
    sections, suggestions = demo_help(language, surface)
    assert [item["id"] for item in suggestions] == ["play.artist", "discover.artist_tracks", listening_id]
    assert len(sections) == 3 and sum(len(section["examples"]) for section in sections) == 6
    assert all("M83" in item["text"] for item in suggestions[:2])
    assert all(not example["placeholder"] for section in sections for example in section["examples"])


def test_log_display_uses_compact_touch_prefix() -> None:
    text = _format_logs_for_display(
        "2026-06-13 17:53:49,528 INFO djconnect_pi.app: Started\n"
        "2026-06-13 17:53:50,100 WARNING djconnect_pi.ha: Slow\n"
        "2026-06-13 17:53:51,200 DEBUG djconnect_pi.ha: Payload\n"
        "2026-06-13 17:53:52,300 ERROR djconnect_pi.ha: Failed\n"
    )

    assert "17:53:49 INF djconnect_pi.app: Started" in text
    assert "17:53:50 WRN djconnect_pi.ha: Slow" in text
    assert "17:53:51 DBG djconnect_pi.ha: Payload" in text
    assert "17:53:52 ERR djconnect_pi.ha: Failed" in text
    assert text.splitlines()[0] == "17:53:52 ERR djconnect_pi.ha: Failed"
    assert text.splitlines()[-1] == "17:53:49 INF djconnect_pi.app: Started"
    assert "2026-06-13" not in text


@pytest.mark.parametrize(("capacity", "expected"), [
    (30, "latest\nsecond\nlegacy"),
    (13, "latest\nsecond"),
    (12, "latest"),
    (3, "lat"),
    (0, ""),
])
def test_log_display_keeps_newest_records_at_whole_line_boundaries(capacity, expected):
    assert _format_logs_for_display("legacy\nsecond\nlatest", max_chars=capacity) == expected


def test_log_display_keeps_prefix_when_the_newest_record_alone_exceeds_the_budget():
    newest = "2026-06-13 17:53:52,300 ERROR djconnect_pi.ha: Failed " + "A" * 20_000
    result = _format_logs_for_display(f"older\n{newest}")
    assert len(result) == 12_000
    assert result.startswith("17:53:52 ERR djconnect_pi.ha: Failed ")
    assert "older" not in result


def test_log_display_redacts_old_records_before_applying_the_display_budget() -> None:
    data = (
        "2026-06-13 17:53:49,528 INFO fixture: Ready\n"
        "2026-06-13 17:53:50,100 WARNING fixture: Authorization: Bearer synthetic-placeholder\n"
        "synthetic continuation\n"
        "2026-06-13 17:53:51,200 ERROR fixture: Request failed\n"
        "/api/djconnect/v1/session/media/image/synthetic-route\n"
        "2026-06-13 17:53:52,300 INFO fixture: Done\n"
    )

    assert _format_logs_for_display(data) == (
        "17:53:52 INF fixture: Done\n"
        "17:53:51 ERR [redacted sensitive log message]\n"
        "17:53:50 WRN [redacted sensitive log message]\n"
        "17:53:49 INF fixture: Ready"
    )
    long_record = data.splitlines()[1] + "\n" + "\n".join(["synthetic continuation"] * 230)
    assert _format_logs_for_display(long_record, max_chars=48) == (
        "17:53:50 WRN [redacted sensitive log message]"
    )


def test_log_tail_reader_skips_incomplete_records(tmp_path: Path) -> None:
    log_file = tmp_path / "client.log"
    old_record = (
        "2026-06-13 17:53:50,100 WARNING fixture: Authorization: Bearer synthetic-placeholder\n"
        + "synthetic continuation " * 20
        + "\nsynthetic last line\n"
    )
    latest = "2026-06-13 17:53:52,300 INFO fixture: Done\n"
    log_file.write_text(old_record + latest, encoding="utf-8")

    assert _read_tail_text(log_file, len(latest) + 35) == latest
    assert _read_tail_text(log_file, len(latest) + len("synthetic last line\n")) == latest
    assert _read_tail_text(log_file, 8) == ""
    assert _read_tail_text(log_file, len(old_record + latest)) == old_record + latest


def test_duration_format_for_now_playing_progress() -> None:
    assert _format_duration(0) == "0:00"
    assert _format_duration(138) == "2:18"
    assert _format_duration(210) == "3:30"


def test_music_dna_parser_accepts_disabled_profile() -> None:
    parsed = parse_music_dna_profile({"success": True, "enabled": False, "profile": {}})

    assert parsed == {"enabled": False, "summary": "", "sections": []}


def test_music_dna_first_offer_requires_current_confirmation_and_keeps_demo_separate(tmp_path: Path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    try:
        backend.cfg.paired = True
        revision = backend.musicDnaContextRevision
        assert not backend.offerMusicDnaOptIn(revision)

        backend._apply_music_dna_data({"success": True, "enabled": False, "profile": {}})
        assert backend.offerMusicDnaOptIn(revision)
        backend.rememberMusicDnaOptIn(revision + 1)
        assert backend.offerMusicDnaOptIn(revision)
        backend.rememberMusicDnaOptIn(revision)
        assert not backend.offerMusicDnaOptIn(revision)

        backend._demo_mode = True
        assert backend.offerMusicDnaOptIn(revision)
        backend.setMusicDnaEnabled(True, revision)
        assert not backend.offerMusicDnaOptIn(revision)
        persisted = load_config(backend.config_path)
        assert persisted.music_dna_opt_in_seen and persisted.demo_music_dna_opt_in_seen
    finally:
        backend.shutdown()


def test_music_dna_updated_at_prefers_profile_date_and_clears_on_failed_read(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    payload = {"success": True, "enabled": True, "updated_at": "2026-10-20T14:20:00Z",
               "profile": {"updated_at": "2026-10-19T14:10:00Z"}}
    backend._apply_music_dna_data(payload)
    assert backend.musicDnaUpdatedAt == "2026-10-19T14:10:00Z"
    payload["profile"]["updated_at"] = "2026-10-19T14:10:00"
    backend._apply_music_dna_data(payload)
    assert backend.musicDnaUpdatedAt == "2026-10-20T14:20:00Z"
    backend._apply_music_dna_data({"success": False, "error": "transient"})
    assert backend.musicDnaUpdatedAt == ""


def test_music_dna_parser_accepts_enabled_summary_only_profile() -> None:
    parsed = parse_music_dna_profile({"success": True, "enabled": True, "profile": {"summary": "You lean toward warm synths."}})

    assert parsed["enabled"] is True
    assert parsed["summary"] == "You lean toward warm synths."
    assert parsed["sections"] == []


def test_music_dna_parser_renders_optional_blocks_and_hides_empty_cards() -> None:
    parsed = parse_music_dna_profile(
        {
            "success": True,
            "enabled": True,
            "profile": {
                "summary": "Eclectic.",
                "favorite_genres": ["house", "indie"],
                "recent_favorite_tracks": [{"title": "Strobe", "artist": "deadmau5"}],
                "playtime": {"total_seconds": 3661, "formatted_total": "1h 1m", "top_artists": [{"name": "Robyn"}], "top_albums": ["Body Talk"]},
                "listening_rhythm": {"sample_count": 3, "top_daypart": " Avond ", "top_weekday": "vrijdag",
                                     "dayparts": [{"daypart": "avond", "percent": 100}]},
                "mood_mix": {"sample_count": 4, "average": 45, "top_zone": " Groove ",
                             "zones": [{"zone": " Groove ", "percent": 25}]},
                "repeat_magnets": {"eligible": True, "items": [{"title": "Ever Again"}]},
                "explicit_positives": {"eligible": True, "items": ["Saved favorites"]},
                "taste_anchors": {"eligible": True, "items": ["Nordic pop"]},
                "top_tracks_by_range": {"short_term": [{"title": "A", "artist": "B"}]},
                "top_artists_by_range": {"medium_term": [{"name": "Robyn"}]},
                "snapshot_history": [{"title": "July", "favorite_genres": ["house"]}],
                "discovery_feedback": {"accepted": [{"title": "Accepted"}], "negative": [{"title": "Skipped"}]},
                "privacy_dashboard": {"stores_raw_audio": False, "stores_oauth_tokens": False, "raw_counts": {"tracks": 12}, "bearer_token": "secret"},
                "recommendation_signals": [],
            },
        }
    )

    cards = {card["key"].removeprefix("music_dna_card_"): card for card in parsed["sections"]}
    assert set(cards) == {
        "summary", "favorite_genres", "recent_favorites", "playtime", "repeat",
        "positives", "anchors", "top_tracks", "top_artists", "feedback", "rhythm", "mood_mix",
    }
    assert cards["playtime"]["value"] == "1h 1m"
    headline, meter = cards["rhythm"]["rows"]
    assert headline["valueKey"] == "music_dna_card_evening"
    assert headline["subtitleKey"] == "music_dna_card_friday"
    assert meter["labelKey"] == "music_dna_card_evening"
    assert cards["mood_mix"]["valueKey"] == cards["mood_mix"]["icon"] == "mood_groove"
    assert cards["mood_mix"]["rows"][0] == {"labelKey": "mood_groove", "title": "Groove", "percent": 25}
    assert cards["top_tracks"]["groups"][0]["key"] == "music_dna_card_short_term"
    assert cards["top_tracks"]["groups"][0]["rows"][0]["subtitle"] == "B"
    assert [(group["key"], [row["title"] for row in group["rows"]]) for group in cards["top_artists"]["groups"]] == [
        ("music_dna_card_long_term", []), ("music_dna_card_medium_term", ["Robyn"]), ("music_dna_card_short_term", []),
    ]
    assert "secret" not in repr(cards)


def test_music_dna_taste_anchors_group_typed_artists_and_genres_without_losing_legacy_labels():
    anchors = {"items": [{"kind": "genre", "name": "Indie"}, {"kind": "artist", "name": "Robyn", "play_count": 8},
                         "Legacy anchor", {"kind": "genre", "name": "House"}]}
    (card,) = parse_music_dna_profile({"enabled": True, "profile": {"taste_anchors": anchors}})["sections"]
    artists, genres = card["groups"]
    assert artists["key"] == "music_dna_card_artists" and artists["rows"][0]["count"] == 8
    assert [row["title"] for row in genres["rows"]] == ["Indie", "House"]
    assert card["rows"] == [{"title": "Legacy anchor"}]


def test_music_dna_summary_prefers_profile_totals_over_preview_list_lengths() -> None:
    profile = {"track_count": 42, "artist_count": 0, "recent_tracks": [{"title": "New"}],
               "favorite_artists": [{"name": "Artist"}]}
    for track_count, artist_count, expected in (
        (42, 0, {"music_dna_card_tracks": "42", "music_dna_card_artists": "0"}),
        (True, -1, {"music_dna_card_recent_tracks": "1", "music_dna_card_artists": "1"}),
    ):
        profile.update(track_count=track_count, artist_count=artist_count)
        cards = parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]
        assert cards[0]["key"] == "music_dna_card_summary"
        assert {row["labelKey"]: row["title"] for row in cards[0]["rows"]} == expected


def test_music_dna_parser_hides_ineligible_blocks() -> None:
    parsed = parse_music_dna_profile(
        {
            "success": True,
            "enabled": True,
            "profile": {
                "summary": "Minimal.",
                "repeat_magnets": {"eligible": False, "reason": "not_enough_data", "items": ["Hidden"]},
                "explicit_positives": {"eligible": False, "items": ["Hidden"]},
                "taste_anchors": {"eligible": False, "items": ["Hidden"]},
            },
        }
    )

    assert parsed["sections"] == []


@pytest.mark.parametrize(("based_on", "energy_signals", "title"), [
    ([{"name": "Taste anchor", "genres": ["synthpop"]}], [{"title": "Energy track"}], "Taste anchor"),
    ([], [{"title": "Energy track", "artist": "Artist", "album": "Album"}], "Energy track"),
    ([], [], "Accepted suggestion"),
])
def test_music_dna_shows_signals_from_the_first_available_source(based_on, energy_signals, title):
    profile = {
        "based_on": based_on, "energy_profile": {"recent_signals": energy_signals},
        "recommendation_signals": [{"title": "Accepted suggestion", "prompt_hint": "Private hint"}],
    }
    sections = parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]
    signals = next(card for card in sections if card["key"] == "music_dna_card_basis")
    assert [row["title"] for row in signals["rows"]] == [title]
    assert "Private hint" not in repr(signals)
    assert parse_music_dna_profile({"enabled": False, "profile": profile})["sections"] == []


@pytest.mark.parametrize("conflict", [
    "none", "identity", "artwork", "wrong_subject", "missing_album", "mixed_signals", "legacy_fields",
])
def test_music_dna_signal_artwork_requires_one_matching_recording_and_image(conflict):
    uri = "spotify:track:" + "a" * 22
    track = {"title": "Signal", "artist": "Artist", "album": "Album", "uri": uri,
             "image_subject_uri": uri, "image_url": "https://fixture.invalid/art.jpg"}
    signal = {"title": " Signal ", "artist": "ARTIST", "album": "album"}
    duplicate = track.copy()
    if conflict == "identity":
        duplicate["uri"] = "spotify:track:" + "b" * 22
    elif conflict == "artwork":
        duplicate["image_url"] = "https://fixture.invalid/other.jpg"
    elif conflict == "wrong_subject":
        track["image_subject_uri"] = duplicate["image_subject_uri"] = "spotify:track:" + "b" * 22
    elif conflict == "missing_album":
        signal.pop("album")
    elif conflict == "legacy_fields":
        for field, alias in (("title", "track_name"), ("artist", "artist_name"),
                             ("album", "album_name"), ("image_url", "album_image_url")):
            track[alias] = track.pop(field)
        duplicate = track.copy()
    profile = {"recent_tracks": [track], "top_tracks_by_range": {"short_term": [duplicate]}, "based_on": [signal]}
    if conflict == "mixed_signals":
        profile["based_on"].append({"name": "Style signal"})
    cards = parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]
    row, *_ = next(card["rows"] for card in cards if card["key"] == "music_dna_card_basis")
    assert row["title"] == "Signal"
    assert row.get("trackArtwork", False) is (conflict != "mixed_signals")
    assert row.get("imageUrl", "") == ("https://fixture.invalid/art.jpg" if conflict in {"none", "legacy_fields"} else "")


def test_music_dna_shows_profile_mood_separately_from_energy():
    profile = {"mood": {"value": 28, "zone": "chill", "average": 57, "average_zone": "groove", "sample_count": 6},
               "energy_profile": {"energy_percent": 82, "sample_count": 3}}
    cards = {card["key"]: card for card in parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]}
    mood = cards["music_dna_card_profile_mood"]
    assert mood["metric"] == 57 and mood["count"] == 6
    assert mood["rows"] == [{"valueKey": "mood_groove"}]
    assert cards["music_dna_card_summary"]["rows"] == [
        {"labelKey": "music_dna_card_profile_mood", "valueKey": "mood_groove"}]
    assert cards["music_dna_card_energy"]["metric"] == 82

    for invalid_count in (None, 0, -1, True, "3"):
        profile["energy_profile"]["sample_count"] = invalid_count
        cards = {card["key"]: card for card in parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]}
        assert "music_dna_card_energy" not in cards
        assert cards["music_dna_card_profile_mood"]["metric"] == 57

    profile["mood"] = {"value": 0, "zone": "chill", "average": True, "sample_count": -1}
    cards = {card["key"]: card for card in parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]}
    assert cards["music_dna_card_profile_mood"]["metric"] == 0
    assert cards["music_dna_card_profile_mood"]["count"] is None
    profile["mood"] = {"value": -1}
    assert all(card["key"] != "music_dna_card_profile_mood"
               for card in parse_music_dna_profile({"enabled": True, "profile": profile})["sections"])


@pytest.mark.parametrize(("danceability", "intensity", "expected"), [
    (0, 74, [("danceability", 0), ("intensity", 74)]),
    (True, 101, []),
    ("25", 50, [("intensity", 50)]),
])
def test_music_dna_energy_uses_available_secondary_metrics(danceability, intensity, expected):
    profile = {"energy_profile": {"energy_percent": 68, "sample_count": 4, "zone": "energy",
                                  "danceability_percent": danceability, "intensity_percent": intensity}}
    energy, = parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]
    assert energy["key"] == "music_dna_card_energy" and energy["metric"] == 68 and energy["count"] == 4
    assert energy["rows"] == [{"valueKey": "mood_energy"}] + [
        {"labelKey": "music_dna_card_" + metric, "percent": percent} for metric, percent in expected]


@pytest.mark.parametrize(("formatted", "seconds", "expected"), [
    (None, 41, "41s"),
    ("   ", 59, "59s"),
    (" 1h 1m ", 3661, "1h 1m"),
])
def test_music_dna_playtime_shows_the_supplied_label_or_exact_seconds(formatted, seconds, expected):
    playtime = {"formatted_total": formatted, "total_seconds": seconds}
    parsed = parse_music_dna_profile({"enabled": True, "profile": {"playtime": playtime}})
    summary, card = parsed["sections"]
    assert summary["rows"][0]["title"] == expected
    assert card["value"] == expected


def test_music_dna_keeps_each_playtime_ranking_in_producer_order():
    profile = {"playtime": {
        "top_artists": [{"name": "Snapshot leader", "formatted": "4h 2m"},
                        {"name": "Second", "formatted": "3h 1m"},
                        {"name": "Third", "formatted": ["invalid"]}, {"name": "Out of the top three"}],
        "top_albums": [{"name": "Album", "formatted": "1h 54m"}],
    }}
    playtime, = parse_music_dna_profile({"enabled": True, "profile": profile})["sections"]
    artists, albums = playtime["groups"]
    assert [(row["rank"], row["title"], row["value"]) for row in artists["rows"]] == [
        (1, "Snapshot leader", "4h 2m"), (2, "Second", "3h 1m"), (3, "Third", "–")]
    assert [(row["rank"], row["title"], row["value"]) for row in albums["rows"]] == [(1, "Album", "1h 54m")]


def test_music_dna_positive_recommendations_keep_the_confirmed_label_and_artwork(monkeypatch):
    monkeypatch.setattr("djconnect_pi.app.time.time", lambda: 100)
    uri = "spotify:artist:" + "a" * 22
    other_uri = "spotify:artist:" + "b" * 22
    grant = {
        "image_url": "/api/djconnect/v1/image_proxy/disc-" + "c" * 32,
        "image_expires_at": 160,
        "image_attribution": {"provider": "spotify", "media_uri": uri,
                              "source_url": "https://open.spotify.com/artist/" + "a" * 22},
    }
    accepted = [
        {"subtitle": " Subtitle-only recommendation ", "uri": uri, "image_subject_uri": uri, **grant},
        {"title": "Track title", "subtitle": "Confirmed subtitle", "uri": other_uri, "image_subject_uri": uri, **grant},
    ]
    cards = parse_music_dna_profile(
        {"enabled": True, "profile": {"explicit_positives": {"accepted_recommendations": accepted}}},
        ha_url="http://fixture.invalid",
    )["sections"]
    card, = cards
    first, second = card["groups"][0]["rows"]
    assert first["title"] == "Subtitle-only recommendation" and not first["subtitle"]
    assert first["imageUrl"] == "http://fixture.invalid" + grant["image_url"]
    assert first["imageExpiresAt"] == 160_000
    assert second["title"] == "Track title" and second["subtitle"] == "Confirmed subtitle"
    assert not second.get("imageUrl")


def test_music_dna_shows_confirmed_discover_feedback_totals_and_details():
    feedback = {
        "accepted_recommendations": [{"subtitle": "Accepted album"}],
        "negative_signals": [{"title": "Different direction", "count": 2}],
        "hidden_artists": [{"name": "Hidden artist"}], "blocked_items": [{"name": "Hidden track"}],
        "accepted_count": 0, "negative_count": 4,
        "counts": {"not_for_me": 2, "less_like_this": True, "hide_artist": -1, "unsupported": 99},
    }
    payload = {"enabled": True, "profile": {"discovery_feedback": feedback}}
    card, = parse_music_dna_profile(payload)["sections"]
    assert card["key"] == "music_dna_card_feedback"
    assert [(row["labelKey"], row["title"]) for row in card["rows"]] == [
        ("music_dna_card_feedback_accepted_count", "0"),
        ("music_dna_card_feedback_negative_count", "4"),
        ("music_discovery_not_for_me", "2"),
    ]
    assert {group["key"]: [row["title"] for row in group["rows"]] for group in card["groups"]} == {
        "music_dna_card_accepted": ["Accepted album"],
        "music_discovery_less_like_this": ["Different direction"],
        "music_dna_card_feedback_hidden": ["Hidden artist", "Hidden track"],
    }
    feedback["eligible"] = False
    assert parse_music_dna_profile(payload)["sections"] == []


def test_music_discovery_feed_renders_backend_sections_in_order_without_assumed_ids() -> None:
    parsed = parse_music_discovery_feed(
        {
            "revision": 42,
            "cache": {"hit": True},
            "recent_tracks": [
                {"id": "raw-recent", "kind": "track", "title": "Raw recent", "uri": "spotify:track:raw"}
            ],
            "sections": [
                {
                    "id": "new_for_you",
                    "title": "Nieuw voor jou",
                    "items": [
                        {
                            "id": "t1",
                            "kind": "track",
                            "title": "Track",
                            "artist": "Artist",
                            "uri": "spotify:track:1",
                            "image_url": "https://example.test/t.jpg",
                            "reason": "Because HA said so",
                            "reason_sources": ["seed:artist", "music_dna"],
                            "quality_score": 0.91,
                            "quality_band": "high",
                            "quality_factors": {"seed_fit": 0.9},
                        },
                        {"id": "a1", "kind": "album", "title": "Album", "subtitle": "Artist", "uri": "spotify:album:1", "image_url": "https://example.test/a.jpg"},
                        {"id": "dup", "kind": "track", "title": "Duplicate", "uri": "spotify:track:1"},
                    ],
                },
                {
                    "id": "opaque-backend-section",
                    "title": "Backend order",
                    "items": [
                        {"id": "ar1", "kind": "artist", "title": "Artist", "image_url": "https://example.test/ar.jpg", "based_on_count": 3},
                        {"id": "p1", "kind": "playlist", "title": "Playlist", "context": "For tonight", "uri": "spotify:playlist:1", "image_url": "https://example.test/p.jpg"},
                        {"id": "x1", "kind": "podcast", "title": "Hidden"},
                    ],
                },
            ]
        }
    )

    assert [item["title"] for item in parsed["items"]] == ["Track", "Album", "Duplicate", "Artist", "Playlist", "Hidden"]
    assert [item["kind"] for item in parsed["items"]] == ["track", "album", "track", "artist", "playlist", "podcast"]
    assert parsed["items"][0]["imageUrl"] == "https://example.test/t.jpg"
    assert parsed["items"][0]["reason"] == "Because HA said so"
    assert parsed["items"][0]["reasonSources"] == ["seed:artist", "music_dna"]
    assert parsed["items"][0]["qualityScore"] == 0.91
    assert parsed["items"][0]["qualityBand"] == "high"
    assert parsed["items"][0]["qualityFactors"] == {"seed_fit": 0.9}
    assert parsed["items"][0]["hasReason"] is True
    assert parsed["items"][0]["sectionId"] == "new_for_you"
    assert parsed["items"][0]["sectionTitle"] == "Nieuw voor jou"
    assert parsed["items"][0]["playable"] is True
    payload = json.loads(str(parsed["items"][0]["payload"]))
    assert payload["section_id"] == "new_for_you"
    assert payload["discovery_item_id"] == "t1"
    assert set(payload) == {"section_id", "discovery_item_id"}
    assert parsed["items"][1]["hasReason"] is False
    assert parsed["items"][3]["sectionId"] == "opaque-backend-section"
    assert parsed["items"][3]["playable"] is False


def test_music_discovery_feed_ignores_top_level_items_and_recent_history() -> None:
    parsed = parse_music_discovery_feed(
        {
            "items": [{"id": "legacy", "kind": "track", "title": "Legacy", "uri": "spotify:track:legacy"}],
            "recommendations": [{"id": "rec", "kind": "track", "title": "Rec", "uri": "spotify:track:rec"}],
            "recent_tracks": [{"id": "recent", "kind": "track", "title": "Recent", "uri": "spotify:track:recent"}],
        }
    )

    assert parsed["items"] == []


def test_music_discovery_disabled_reason_does_not_fabricate_recommendations(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend._apply_music_discovery_data({"enabled": False, "reason": "music_dna_disabled", "sections": [{"items": [{"id": "fake", "kind": "track", "title": "Fake", "uri": "spotify:track:fake"}]}]})

    assert backend.musicDiscoveryItems == []
    assert backend.musicDiscoveryEmptyText == backend.t("music_discovery_requires_music_dna")


def test_cached_image_url_reuses_24_hour_cache(tmp_path: Path, monkeypatch) -> None:
    cache_root = tmp_path / "state" / "client.log"
    monkeypatch.setattr("djconnect_pi.app.DEFAULT_LOG_PATH", cache_root)
    response = Mock()
    response.iter_content.return_value = iter((b"im", b"age"))

    with patch("djconnect_pi.app.requests.get", return_value=nullcontext(response)) as get:
        first = cached_image_url("https://example.test/art.jpg")
        second = cached_image_url("https://example.test/art.jpg")

    assert first == second
    assert first.startswith("file://")
    assert Path(QUrl(first).toLocalFile()).read_bytes() == b"image"
    get.assert_called_once_with("https://example.test/art.jpg", timeout=8, stream=True)


def test_cached_image_url_keeps_complete_art_if_refresh_is_interrupted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("djconnect_pi.app.DEFAULT_LOG_PATH", tmp_path / "state" / "client.log")
    url = "https://example.test/art.jpg"
    response = Mock()
    response.iter_content.return_value = iter((b"original image",))

    def interrupted_transfer():
        yield b"incomplete"
        raise requests.ConnectionError("transfer closed")

    with patch("djconnect_pi.app.requests.get", return_value=nullcontext(response)):
        target = Path(QUrl(cached_image_url(url)).toLocalFile())
        response.iter_content.return_value = interrupted_transfer()
        assert cached_image_url(url, ttl_seconds=0) == url

    assert target.read_bytes() == b"original image"
    assert list(target.parent.iterdir()) == [target]


def test_media_list_parsers_accept_ha_artwork_aliases() -> None:
    queue = parse_queue_items(
        {
            "queue": {
                "items": [
                    {
                        "track_name": "Track One",
                        "artist_name": "Artist One",
                        "track_uri": "spotify:track:1",
                        "entity_picture": "https://example.test/track.jpg",
                    }
                ]
            }
        }
    )
    playlists = parse_playlist_items(
        {
            "playlists": [
                {
                    "name": "Friday Night",
                    "uri": "spotify:playlist:1",
                    "entity_picture": "https://example.test/playlist.jpg",
                }
            ]
        }
    )

    assert queue[0]["title"] == "Track One"
    assert queue[0]["subtitle"] == "Artist One"
    assert queue[0]["imageUrl"] == "https://example.test/track.jpg"
    assert playlists[0]["title"] == "Friday Night"
    assert playlists[0]["imageUrl"] == "https://example.test/playlist.jpg"


def test_media_list_parsers_accept_nested_spotify_images() -> None:
    queue = parse_queue_items(
        {
            "queue": {
                "items": [
                    {
                        "track_name": "Track One",
                        "artist_name": "Artist One",
                        "track_uri": "spotify:track:1",
                        "album": {
                            "images": [
                                {"url": "https://example.test/small.jpg", "width": 64},
                                {"url": "https://example.test/large.jpg", "width": 640},
                            ]
                        },
                    }
                ]
            }
        }
    )
    playlists = parse_playlist_items(
        {
            "playlists": [
                {
                    "name": "Friday Night",
                    "uri": "spotify:playlist:1",
                    "images": [{"url": "https://example.test/playlist-large.jpg", "width": 300}],
                }
            ]
        }
    )

    assert queue[0]["imageUrl"] == "https://example.test/large.jpg"
    assert playlists[0]["imageUrl"] == "https://example.test/playlist-large.jpg"


def test_ask_dj_format_answer_preserves_highlighting_and_escapes_text(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    try:
        body = "# Recommendations\n## Albums\n- Café <img src='unsafe'>\n\nOrdinary text"
        assert backend.formatAskDjAnswer(body, "cafe") == (
            "<b>Recommendations</b><br><b>Albums</b><br>"
            "•&nbsp;<b><u>Café</u></b> &lt;img src=&#x27;unsafe&#x27;&gt;<br><br>Ordinary text"
        )
        assert backend.formatAskDjAnswer("Plain <b>text</b>", "") == ""
        assert backend.localSearchKey("Straße") == backend.localSearchKey("STRASSE")
        assert backend.formatAskDjAnswer("- Straße & café", "STRASSE") == (
            "•&nbsp;<b><u>Straße</u></b> &amp; café"
        )
        assert backend.highlightAskDjMessage("🎧 ß und ﬃ", "S") == ""
        assert backend.highlightAskDjMessage("🎧 ß und ﬃ", "FF") == ""
        assert backend.highlightAskDjMessage("Sß", "SS") == "S<b><u>ß</u></b>"
    finally:
        backend.shutdown()


def test_ask_dj_parser_accepts_history_rich_messages(monkeypatch) -> None:
    monkeypatch.setattr("djconnect_pi.app.cached_image_url", lambda url: f"file:///cache/{url.rsplit('/', 1)[-1]}")
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {"id": "u1", "role": "user", "text": "Welke albums?"},
                {
                    "id": "a1",
                    "role": "assistant",
                    "dj_text": "Radiohead heeft meerdere albums.",
                    "images": [
                        {"url": "http://ha/api/image/1", "thumbnail_url": "http://ha/api/thumb/1"},
                        {"image_url": "http://ha/api/album/ten.jpg", "title": "In Rainbows", "subtitle": " Radiohead "},
                    ],
                    "links": [{"title": "Wikipedia", "url": "http://ha/link", "kind": "wikipedia"}],
                    "sources": [{"name": "MusicBrainz", "url": "http://ha/source", "source": "musicbrainz"}],
                    "playback_actions": [
                        {
                            "kind": "track",
                            "title": "Play Now",
                            "uri": "spotify:track:1",
                            "subtitle": "Radiohead",
                            "item": {"album": {"images": [{"url": "http://ha/api/track/art.jpg", "width": 640}]}},
                        }
                    ],
                    "confirmation_actions": [{"kind": "confirmation", "action_style": "confirmation", "response_value": "yes"}],
                    "audio_url": "https://ha.local/tts.mp3",
                },
                {"id": "s1", "kind": "status", "text": "Ask DJ denkt na"},
            ]
        }
    )

    assert messages[0]["role"] == "user"
    assert messages[0]["text"] == "Welke albums?"
    assert messages[1]["text"] == "Radiohead heeft meerdere albums."
    assert messages[1]["images"] == [
        {"url": "file:///cache/1", "title": ""},
        {"url": "file:///cache/ten.jpg", "title": "In Rainbows", "subtitle": "Radiohead"},
    ]
    assert len(messages[1]["links"]) == 2
    assert [action["kind"] for action in messages[1]["actions"]] == ["track", "confirmation"]
    assert messages[1]["actions"][0]["isMedia"] is True
    assert messages[1]["actions"][0]["imageUrl"] == "file:///cache/art.jpg"
    assert messages[1]["actions"][1]["isMedia"] is False
    assert "spotify:track:1" in messages[1]["actions"][0]["payload"]
    assert messages[1]["audioUrl"] == ""
    assert messages[2]["role"] == "status"
    assert messages[2]["text"] == "Ask DJ denkt na"


def test_ask_dj_parser_keeps_public_proxy_artwork_in_rich_messages(tmp_path: Path) -> None:
    attachment = "/api/djconnect/v1/image_proxy/attachment"
    track = "/api/djconnect/v1/image_proxy/track"
    old_prefix = DJCONNECT_API_PREFIX.removesuffix("/v1")
    action = f"{old_prefix}/image_proxy/action"
    [message] = parse_ask_dj_messages({"messages": [{
        "role": "assistant", "text": "Results",
        "images": [{"url": attachment}, {"url": "/api/djconnect/v1/image_proxy/disc-private"}],
        "items": [{"title": "Track", "album": {"images": [{"url": track, "width": 300}]}}],
        "playback_actions": [{"kind": "album", "uri": "spotify:album:fixture", "image_url": action}],
    }]})

    assert [image["url"] for image in message["images"]] == [attachment]
    assert message["items"][0]["imageUrl"] == track
    assert message["actions"][0]["imageUrl"] == action

    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    origin = "https://home-assistant.example"
    assert backend.askDjArtworkUrl(attachment, origin) == f"{origin}{attachment}"
    assert backend.askDjArtworkUrl(track, origin) == f"{origin}{track}"
    assert backend.askDjArtworkUrl(action, origin) == f"{origin}{DJCONNECT_API_PREFIX}/image_proxy/action"


def test_ask_dj_output_actions_render_as_rows_without_duplicate_bullets() -> None:
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {
                    "id": "speaker-list",
                    "role": "assistant",
                    "text": "Dit zijn de momenteel beschikbare speakers:\n- Tuin\n- Speelhoek + Keuken\n- iPhone",
                    "playback_actions": [
                        {"command": "set_output", "kind": "output", "title": "Tuin", "value": "Tuin"},
                        {"command": "set_output", "kind": "output", "title": "Speelhoek + Keuken", "value": "Speelhoek + Keuken"},
                        {"command": "set_output", "kind": "output", "title": "iPhone", "value": "iPhone"},
                    ],
                }
            ]
        }
    )

    assert messages[0]["text"] == "Dit zijn de momenteel beschikbare speakers:"
    assert [action["title"] for action in messages[0]["actions"]] == ["Tuin", "Speelhoek + Keuken", "iPhone"]
    assert all(action["isOutput"] is True for action in messages[0]["actions"])
    assert all(action["isMedia"] is False for action in messages[0]["actions"])


@pytest.mark.parametrize(("fields", "name"), [
    ({"device_name": " Keuken ", "title": "Fallback", "subtitle": "Tuin"}, "Keuken"),
    ({"device_name": "Unknown", "title": "Tuin"}, "Tuin"),
    ({"device_name": "d" * 43, "title": "media_player.internal", "subtitle": "Boven"}, "Boven"),
    ({"device_name": "plain-output-id", "device_id": "plain-output-id", "title": "set_output:private",
      "subtitle": "computer"}, ""),
    ({"title": "nested-target", "value": {"output_id": "nested-target"}, "subtitle": "Spotify Connect"}, ""),
    ({"device_name": "f" * 24, "title": "speaker", "subtitle": "backend-code", "device_type": "backend-code"}, ""),
])
def test_ask_dj_output_takes_only_a_human_display_name_and_preserves_payload(fields, name):
    action = {"kind": "output", "command": "set_output", "active": True, **fields}
    row = _ask_dj_actions([action], None)[0]
    assert row["outputName"] == name and row["outputActive"] is True
    assert json.loads(row["payload"]) == action


def test_ask_dj_output_removes_the_duplicate_speaker_bullet_when_a_button_label_is_supplied():
    [reply] = parse_ask_dj_messages({"messages": [{
        "id": "speakers", "role": "assistant", "text": "Je kunt hier afspelen:\n- Keuken",
        "playback_actions": [{"kind": "output", "button_label": "Speel hier", "device_name": "Keuken"}],
    }]})
    assert reply["text"] == "Je kunt hier afspelen:"


def test_ask_dj_control_status_has_no_art_or_audio_button() -> None:
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {
                    "id": "shuffle",
                    "role": "assistant",
                    "text": "Shuffle staat aan.",
                    "images": [],
                    "playback_actions": [
                        {"kind": "control", "command": "set_shuffle", "title": "Shuffle uitzetten", "value": False, "image_url": "https://example.test/old.jpg"}
                    ],
                    "audio_url": None,
                }
            ]
        }
    )

    assert messages[0]["text"] == "Shuffle staat aan."
    assert messages[0]["images"] == []
    assert messages[0]["audioUrl"] == ""
    assert messages[0]["actions"][0]["title"] == "Shuffle uitzetten"
    assert messages[0]["actions"][0]["isMedia"] is False
    assert messages[0]["actions"][0]["imageUrl"] == ""


def test_ask_dj_save_current_track_control_uses_button_label_without_art() -> None:
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {
                    "id": "favorite",
                    "role": "assistant",
                    "text": "Ik kan het huidige nummer opslaan.",
                    "playback_actions": [
                        {
                            "kind": "control",
                            "command": "save_current_track",
                            "button_label": "Zet in favorieten",
                            "image_url": "https://example.test/track.jpg",
                        }
                    ],
                }
            ]
        }
    )

    assert messages[0]["actions"][0]["title"] == "Zet in favorieten"
    assert messages[0]["actions"][0]["isMedia"] is False
    assert messages[0]["actions"][0]["imageUrl"] == ""
    assert "save_current_track" in messages[0]["actions"][0]["payload"]


def test_ask_dj_action_defaults_preserve_confirmation_favorite_and_play_labels() -> None:
    actions = _ask_dj_actions(
        [
            {"kind": "control", "command": "save_current_track"},
            {"kind": "track", "action_style": "play_now"},
        ],
        [{"kind": "confirmation", "response_value": "yes"}],
    )

    assert [action["title"] for action in actions] == ["Add to favorites", "Play now", "Yes"]
    assert [action["isMedia"] for action in actions] == [False, True, False]


@pytest.mark.parametrize(("fields", "expected"), [
    ({"text": " More from the artist ", "value": {"prompt": "More from the artist"}}, "More from the artist"),
    ({"value": {"text": "More from the artist"}}, "More from the artist"),
    ({"title": "Do not send this label"}, ""),
    ({"text": "First", "value": {"prompt": "Second"}}, ""),
    ({"text": "Explicit", "prompt": False}, ""),
    ({"text": "a" * 4001}, ""),
    ({"text": "Explicit", "action_style": "confirmation"}, ""),
    ({"text": "Explicit", "kind": "track"}, ""),
])
def test_ask_dj_followup_needs_consistent_explicit_question_text(fields, expected):
    action = {"kind": "control", "command": "ask_dj_message", **fields}
    confirmation = {"command": "ask_dj_followup_response", "kind": "confirmation", "response_value": "yes"}
    followup, answer = _ask_dj_actions([action], [confirmation])
    assert followup["isFollowup"] and followup["followupText"] == expected and not followup["isMedia"]
    assert "isFollowup" not in answer
    assert json.loads(followup["payload"]) == action
    assert json.loads(answer["payload"]) == confirmation


@pytest.mark.parametrize(("metadata", "presentation"), [
    ({"kind": "track", "uri": "spotify:track:example", "context_uri": "spotify:album:context"}, "track"),
    ({"kind": "album", "uri": "spotify:artist:example"}, "album"),
    ({"kind": "track_mix", "uris": ["spotify:track:example"]}, "track"),
    ({"kind": "artist", "command": "ask_dj_play_recommendation",
      "value": {"item_id": "library-artist", "provider": "library", "player_id": "media_player.fixture"}}, "artist"),
    ({"kind": "legacy", "media_type": "album", "uri": "spotify:track:example"}, "album"),
    ({"kind": "legacy", "command": "play_artist_top_tracks"}, "artist"),
    ({"kind": "legacy", "context_uri": "spotify:playlist:example"}, "playlist"),
    ({"kind": "episode", "uri": "spotify:episode:example"}, "podcast"),
    ({"kind": "legacy", "uris": ["spotify:show:example"]}, "podcast"),
    ({"kind": "legacy", "title": "Playlist stories", "command": "not_a_playlist_command",
      "uri": "provider:album:example", "uris": [None]}, "track"),
])
def test_ask_dj_media_badge_uses_typed_presentation_and_keeps_original_payload(metadata, presentation):
    action = {"action_style": "play_now", **metadata}
    [row] = _ask_dj_actions([action], None)
    assert row["isMedia"] and row["mediaType"] == presentation
    assert json.loads(row["payload"]) == action


def test_ask_dj_media_badges_do_not_add_action_types_or_change_other_rows():
    episode = {"kind": "episode", "uri": "spotify:episode:example"}
    output = {"kind": "output", "action_style": "play_now", "active": True}
    confirmation = {"kind": "track", "action_style": "confirmation"}
    rows = _ask_dj_actions([episode, output], [confirmation])
    assert all(not row["isMedia"] and "mediaType" not in row for row in rows)
    assert rows[1]["outputActive"] is True
    assert [json.loads(row["payload"]) for row in rows] == [episode, output, confirmation]


@pytest.mark.parametrize(("metadata", "subtitle"), [
    ({"subtitle": "  Official subtitle ", "reason": "Explanation", "artist": "Artist"}, "Official subtitle"),
    ({"subtitle": "  ", "reason": " Explanation ", "artist": "Artist"}, "Explanation"),
    ({"reason": None, "artist": " Artist ", "description": "Description"}, "Artist"),
    ({"artist": " ", "description": " Description "}, "Description"),
    ({"reason": {"text": "Unexpected object"}}, ""),
])
def test_ask_dj_media_subtitle_falls_back_without_rewriting_playback_action(metadata, subtitle):
    action = {"kind": "track", "uri": "spotify:track:fixture", **metadata}
    [row] = _ask_dj_actions([action], None)
    assert row["subtitle"] == subtitle
    assert json.loads(row["payload"]) == action


@pytest.mark.parametrize(("item_fields", "action_fields", "duplicate", "expected"), [
    ({}, {}, False, 0),
    ({}, {"value": {"result_set_id": "set", "action_id": "choice"}}, False, 0),
    ({"uri": None}, {}, False, 0),
    ({"uri": "spotify:track:other"}, {}, False, None),
    ({"action_id": ""}, {}, False, None),
    ({}, {"action_id": ""}, False, None),
    ({}, {"value": {"result_set_id": "different"}}, False, None),
    ({}, {}, True, None),
    ({"played_at": "2026-07-01T00:00:00Z"}, {}, False, None),
    ({"result_set_id": "other"}, {}, False, None),
])
def test_ask_dj_links_only_unambiguous_catalogue_rows(item_fields, action_fields, duplicate, expected):
    identity = {"kind": "track", "result_set_id": "set", "action_id": "choice", "uri": "spotify:track:fixture"}
    item = {**identity, "title": "Result", **item_fields}
    action = {**identity, "command": "ask_dj_play_recommendation", **action_fields}
    actions = [action, action] if duplicate else [action]
    [message] = parse_ask_dj_messages({"messages": [{
        "id": "reply", "role": "assistant", "text": "Result", "items": [item, item], "playback_actions": actions,
    }]})
    assert [item.get("playbackActionIndex") for item in message["items"]] == [expected, expected]
    assert [json.loads(row["payload"]) for row in message["actions"]] == actions


def test_ask_dj_inline_legacy_playback_needs_an_explicit_matching_action_in_the_same_reply():
    item = {"title": "Result", "kind": "album", "uri": "spotify:album:fixture"}
    action = {"kind": "album", "uri": "spotify:album:fixture"}
    messages = parse_ask_dj_messages({"messages": [
        {"id": "first", "role": "assistant", "text": "Result", "items": [item], "playback_actions": [action]},
        {"id": "second", "role": "assistant", "text": "Result", "items": [item]},
        {"id": "recent", "role": "assistant", "text": "Result", "intent": "recently_played_history",
         "items": [item], "playback_actions": [action]},
    ]})
    assert messages[0]["items"][0]["playbackActionIndex"] == 0
    assert "playbackActionIndex" not in messages[1]["items"][0]
    assert "playbackActionIndex" not in messages[2]["items"][0]


@pytest.mark.parametrize("ambiguous", [False, True])
def test_ask_dj_recent_occurrences_link_only_to_a_current_qualified_offer(ambiguous):
    action = {
        "kind": "track", "title": "Result", "uri": "spotify:track:fixture",
        "command": "ask_dj_play_recommendation", "result_set_id": "set", "action_id": "choice",
    }
    actions = [action, {**action, "action_id": "other-choice"}] if ambiguous else [action]
    recent = {
        "id": "reply", "client_message_id": "ask", "role": "assistant", "text": "Recent listening.",
        "text_source": "qualified_catalog_result",
        "intent": {"intent": "recently_played_history", "action": "recently_played", "item_type": "tracks"},
        "items": [
            {"kind": "track", "title": "Result", "uri": action["uri"], "played_at": "2026-07-01T00:00:00Z"},
            {"kind": "track", "title": "Result", "uri": action["uri"], "played_at": "2026-07-01T00:04:00Z"},
            {"kind": "track", "title": "Result", "uri": "spotify:track:another", "played_at": "2026-07-01T00:07:00Z"},
        ],
        "playback_actions": actions,
    }
    response = {
        "success": True, "assistant_message": recent,
        "result_set": {"schema_version": 1, "result_set_id": "set", "expires_in": 60, "items": actions},
    }
    deadline, live = _ask_dj_catalogue_offer(response, "ask", now=1000)
    assert deadline == 1060
    assert [row.get("playbackActionIndex") for row in live["items"]] == (
        [None, None, None] if ambiguous else [0, 0, None]
    )
    assert json.loads(live["actions"][0]["payload"]) == action
    [stored] = parse_ask_dj_messages({"messages": [recent]})
    assert all("playbackActionIndex" not in item for item in stored["items"])


def test_ask_dj_inline_uniqueness_checks_actions_beyond_the_display_limit():
    identity = {"kind": "track", "result_set_id": "set", "action_id": "choice", "uri": "spotify:track:fixture"}
    filler = {"kind": "track", "uri": "spotify:track:other"}
    [message] = parse_ask_dj_messages({"messages": [{
        "role": "assistant", "text": "Results", "items": [{**identity, "title": "Result"}],
        "playback_actions": [identity, *([filler] * 7), identity],
    }]})
    assert len(message["actions"]) == 8
    assert "playbackActionIndex" not in message["items"][0]


def test_track_insight_analysis_keeps_metadata_sections_and_limit() -> None:
    analysis = _track_insight_analysis(
        {
            "track": {"genres": ["Electronic"]},
            "analysis": {
                "summary": "A summary",
                "genre": "Synthwave",
                "subgenre": "Electronic",
                "production_notes": ["Warm pads"],
                "sections": [{"id": "source", "title": "Source", "body": "Catalog metadata"}],
            },
            "mood_context": {"label": "Late night"},
            "music_dna": {"summary": "Matches your profile"},
        }
    )

    assert [section["id"] for section in analysis["sections"]] == ["summary", "genre", "production_notes", "source", "mood_context", "music_dna"]
    assert analysis["sections"][1]["details"] == ["Electronic", "Electronic"]
    assert analysis["sections"][-2]["metadataContext"] is True


def test_ask_dj_music_dna_summary_is_text_only_with_music_dna_source() -> None:
    messages = parse_ask_dj_messages(
        {
            "text": "Je houdt van Kebu en rustige ochtendmuziek.",
            "intent": "personal_music_dna_summary",
            "action": "music_dna_summary",
            "sources": [{"source": "djconnect_music_dna"}],
            "images": [],
            "playback_actions": [],
            "audio_url": None,
        }
    )

    assert messages[0]["text"] == "Je houdt van Kebu en rustige ochtendmuziek."
    assert messages[0]["images"] == []
    assert messages[0]["actions"] == []
    assert messages[0]["audioUrl"] == ""
    assert messages[0]["links"] == [{"title": "djconnect_music_dna", "url": "", "kind": "djconnect_music_dna",
                                     "source": "djconnect_music_dna", "isSource": True}]


def test_ask_dj_collapses_repeat_citations_without_hiding_distinct_destinations():
    first = "https://open.spotify.com/track/first"
    second = "https://open.spotify.com/track/second"
    message = parse_ask_dj_messages({"messages": [{
        "role": "assistant", "text": "Current track",
        "links": [{"title": "Spotify", "url": first, "kind": "citation"}] * 8
        + [{"title": "Open first track", "url": first, "kind": "link"}],
        "sources": [
            {"title": "Spotify playback context", "url": first, "source": "spotify_playback_context"},
            {"title": "Spotify", "url": second, "source": "spotify_playback_context"},
            {"title": "Local catalogue", "source": "catalogue"},
        ],
    }]})[0]

    assert [(link["title"], link["url"]) for link in message["links"]] == [
        ("Spotify", first), ("Open first track", first), ("Spotify", second), ("Local catalogue", ""),
    ]
    assert [link["isSource"] for link in message["links"]] == [True, False, True, True]
    assert [link.get("host") for link in message["links"]] == ["open.spotify.com"] * 3 + [None]


def test_ask_dj_recently_played_items_render_as_compact_rows_without_actions(monkeypatch) -> None:
    cache_mock = Mock(side_effect=lambda url: f"file:///cache/{url.rsplit('/', 1)[-1]}")
    monkeypatch.setattr("djconnect_pi.app.cached_image_url", cache_mock)
    messages = parse_ask_dj_messages(
        {
            "text": "Deze nummers heb je afgelopen uur afgespeeld.",
            "intent": "recently_played_history",
            "items": [
                {
                    "title": "Nightdrive",
                    "artist": "Kebu",
                    "played_at": "08:42",
                    "image_url": "https://example.test/nightdrive.jpg",
                }
            ],
            "playback_actions": [],
        }
    )

    assert messages[0]["actions"] == []
    assert messages[0]["images"] == []
    assert messages[0]["items"] == [
        {
            "title": "Nightdrive",
            "subtitle": "Kebu",
            "value": "",
            "time": "08:42",
            "kind": "",
            "source": "",
            "confidence": "",
            "imageUrl": "https://example.test/nightdrive.jpg",
            "trackInsightMetric": False,
            "musicDna": False,
        }
    ]
    cache_mock.assert_not_called()


@pytest.mark.parametrize(("source", "second_kind", "role", "suppressed"), [
    ("qualified_catalog_result", "album", "assistant", True),
    ("qualified_catalog_result", "speaker", "assistant", False),
    ("qualified_catalog_result", "album", "user", False),
    ("generated", "album", "assistant", False),
])
def test_ask_dj_catalogue_removes_only_covered_rows_for_display(source, second_kind, role, suppressed):
    text = "Intro.\n1. First   track — Artist\n2. Album\n3. Still informative\n1. First track — artist\nCoda."
    result = parse_ask_dj_messages({"messages": [{
        "role": role, "text_source": source, "text": text,
        "items": [
            {"kind": "track", "title": "First track", "subtitle": "Artist"},
            {"kind": second_kind, "title": "Album", "subtitle": "Album"},
        ],
    }]})[0]
    expected = "Intro.\n3. Still informative\n1. First track — artist\nCoda." if suppressed else text
    assert result["displayText"] == expected
    assert result["text"] == text
    assert len(result["items"]) == 2


@pytest.mark.parametrize("action", ["recently_played", "other", None])
def test_ask_dj_recent_history_suppression_needs_the_producer_intent_and_exact_lines(action):
    text = "Recent.\n- Artist - Song\n• Album - Performer\n- Song - Artist\n- 2 more"
    result = parse_ask_dj_messages({"messages": [{
        "role": "assistant", "text": text,
        "intent": {"intent": "recently_played_history", "action": action, "item_type": "tracks"},
        "items": [
            {"kind": "track", "title": "Song", "subtitle": "Artist"},
            {"kind": "album", "title": "Album", "subtitle": "Performer"},
        ],
    }]})[0]
    expected = "Recent.\n- Song - Artist\n- 2 more" if action == "recently_played" else text
    assert result["displayText"] == expected
    assert result["text"] == text
    assert not result["actions"]


@pytest.mark.parametrize(("item_type", "has_rows", "show_strip"), [
    ("tracks", True, False),
    ("playlists", True, False),
    ("unknown", True, True),
    ("tracks", False, True),
])
def test_ask_dj_recent_history_keeps_artwork_in_the_item_rows(monkeypatch, item_type, has_rows, show_strip):
    cover = "https://example.test/cover.jpg"
    cache = Mock(return_value=cover)
    monkeypatch.setattr("djconnect_pi.app.cached_image_url", cache)
    message = parse_ask_dj_messages({"messages": [{
        "role": "assistant", "text": "Recent listening",
        "intent": {"intent": "recently_played_history", "action": "recently_played", "item_type": item_type},
        "items": [{"title": "Nightdrive", "image_url": cover}] if has_rows else [],
        "images": [{"url": cover}],
    }]})[0]

    assert bool(message["images"]) == show_strip
    assert cache.called == show_strip
    assert [row["imageUrl"] for row in message["items"]] == ([cover] if has_rows else [])


def test_ask_dj_track_insight_renders_music_dna_without_playback_actions() -> None:
    messages = parse_ask_dj_messages(
        {
            "success": True,
            "text": "This expands your Music DNA.",
            "intent": {"intent": "track_insight", "action": "track_insight"},
            "action": "track_insight",
            "type": "track_insight",
            "open_screen": "track_insight",
            "track_insight": {
                "track": {"title": "Strobe", "artist": "deadmau5", "album": "For Lack of a Better Name"},
                "analysis": {
                    "summary": "A progressive electronic slow burn.",
                    "genre": "Progressive house",
                    "subgenre": "Melodic progressive",
                    "vibe": "Long progressive build with a patient emotional payoff.",
                    "why_it_fits": ["Melodic tension", "Late-night electronic focus"],
                    "energy": 81,
                    "danceability": 68,
                    "bpm": 128,
                    "key": "C minor",
                },
                "music_dna": {
                    "match_percent": 92,
                    "summary": "Matches your progressive electronic Music DNA.",
                    "traits": ["progressive", "melodic", "patient build"],
                },
                "visual_profile": {"palette": ["blue", "violet"]},
                "cache": {"hit": False},
            },
            "images": [],
            "playback_actions": [],
        }
    )

    assert messages[0]["trackInsight"] is True
    assert messages[0]["text"] == "This expands your Music DNA."
    assert messages[0]["images"] == []
    assert messages[0]["actions"] == []
    assert messages[0]["musicDnaMatch"] == "92%"
    assert messages[0]["trackInsightData"]["track"]["title"] == "Strobe"
    assert messages[0]["trackInsightData"]["visual_profile"] == {"palette": ["blue", "violet"]}
    assert messages[0]["items"][0]["title"] == "Music DNA Match"
    assert messages[0]["items"][0]["value"] == "92%"
    item_titles = [item["title"] for item in messages[0]["items"]]
    assert "BPM" not in item_titles
    assert "Key" not in item_titles
    assert "Energy" in item_titles
    assert "Danceability" in item_titles
    assert messages[0]["items"][1]["value"] == "81%"
    assert messages[0]["items"][2]["value"] == "68%"
    section_titles = [section["title"] for section in messages[0]["analysis"]["sections"]]
    assert section_titles[:4] == ["Summary", "Genre", "Vibe", "Why it fits you"]
    assert "This expands your Music DNA." in section_titles
    serialized = json.dumps(messages[0], sort_keys=True)
    assert "128" not in serialized
    assert "C minor" not in serialized


def test_track_insight_direct_and_wrapped_response_decode_same_contract() -> None:
    direct = parse_ask_dj_messages(
        {
            "success": True,
            "track": {"title": "Strobe", "artist": "deadmau5", "genres": ["progressive house"]},
            "analysis": {"summary": "A long build.", "genre": "Progressive house", "subgenre": "Melodic", "confidence": 0.77},
            "visual_profile": {"motion_style": "slow_pulse", "seed": "ignored"},
            "mood_context": {"zone": "energy"},
        }
    )[0]
    wrapped = parse_ask_dj_messages(
        {
            "success": True,
            "track_insight": {
                "track": {"title": "Strobe", "artist": "deadmau5", "genres": ["progressive house"]},
                "analysis": {"summary": "A long build.", "genre": "Progressive house", "subgenre": "Melodic", "confidence": 0.77},
                "visual_profile": {"motion_style": "slow_pulse", "seed": "ignored"},
                "mood_context": {"zone": "energy"},
            },
        }
    )[0]

    for message in (direct, wrapped):
        assert message["trackInsight"] is True
        assert message["text"] == "A long build."
        assert message["trackInsightData"]["track"]["title"] == "Strobe"
        assert message["trackInsightData"]["visual_profile"]["motion_style"] == "slow_pulse"
        assert message["items"] == []
        titles = [section["title"] for section in message["analysis"]["sections"]]
        assert "Summary" in titles
        assert "Genre" in titles
        assert "Visual profile" not in titles
        assert "Mood context" in titles
        assert [section["title"] for section in message["trackInsightDetailSections"]] == ["Genre", "Mood context"]


def test_track_insight_omits_empty_sections_and_formats_structured_similar_tracks(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_track_insight_data({
        "track": {"title": "Fixture"},
        "analysis": {
            "similar_tracks": [
                {"title": "First track", "artist": "Artist A", "reason": "Similar arrangement"},
                {"title": "Second track", "artist": "Artist B"},
                {"title": "Uncredited track"}, {"text": "Legacy track credit"}, None,
            ],
            "sections": [
                {"id": "missing", "title": "Empty section"},
                {"id": "present", "title": "Listening notes", "details": ["Listen for the bass"]},
            ],
        },
    })
    sections = {section["id"]: section for section in backend.trackInsightSections}
    assert set(sections) == {"similar_tracks", "present"}
    assert sections["similar_tracks"]["details"] == [
        "First track - Artist A: Similar arrangement", "Second track - Artist B", "Legacy track credit",
    ]
    assert sections["present"]["details"] == ["Listen for the bass"]


def test_track_insight_uses_explicit_unmeasured_basis_without_inventing_metrics(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    payload = {"track": {"title": "Fixture"}, "visualisation": {"bars": [0.2, 0.7]}, "analysis": {
        "basis": "qualified_credit_and_interpretation_v1", "measured_audio": False,
        "summary": "Interpretation", "full_text": "Interpretation", "energy": 0.4, "danceability": 0.2,
        "genre": "Synthpop", "vibe": "Dreamy",
        "verified_context": "Synthetic credit",
        "source_attribution": {"provider": "MusicBrainz", "license": "CC0-1.0",
                               "url": "https://musicbrainz.org/recording/fixture"},
    }}
    backend._apply_track_insight_data(payload)
    assert backend.trackInsightAudioNotice and backend.trackInsightText == "Interpretation"
    assert not backend.trackInsightItems
    assert not backend.trackInsightShareMeters
    assert not backend.trackInsightVisualizer
    assert backend.trackInsightShareDescriptors == {"genre": "Synthpop", "vibe": "Dreamy"}
    assert backend.trackInsightVerifiedCredit["context"] == "Synthetic credit"
    payload["analysis"]["source_attribution"]["url"] = "https://user@musicbrainz.org/recording/fixture"
    backend._apply_track_insight_data(payload)
    assert not backend.trackInsightVerifiedCredit
    payload["analysis"]["basis"] = "unmeasured_metadata_only_v1"
    backend._apply_track_insight_data(payload)
    assert not backend.trackInsightAudioNotice and not backend.trackInsightSections
    assert not backend.trackInsightShareDescriptors
    assert not backend.trackInsightVisualizer
    payload["analysis"].update(basis="other_basis_v1", measured_audio=True)
    backend._apply_track_insight_data(payload)
    assert not backend.trackInsightItems and not backend.trackInsightShareMeters
    backend._clear_track_insight()
    assert not backend.trackInsightAudioNotice


@pytest.mark.parametrize("language,expected", [
    ("en", "Audio measurements are not available for this track."),
    ("nl", "Voor dit nummer zijn geen audiometingen beschikbaar."),
    ("de", "Für diesen Titel sind keine Audiomessungen verfügbar."),
    ("fr", "Aucune mesure audio n’est disponible pour ce morceau."),
    ("es", "No hay mediciones de audio disponibles para esta canción."),
])
@pytest.mark.parametrize("basis", ["unmeasured_metadata_only_v1", None])
def test_track_insight_localizes_unavailable_analysis_in_view_and_share(tmp_path: Path, language, expected, basis) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.language = language
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.paired, backend.cfg.device_token = True, "fixture-token"
    technical = ("Er is geen gekwalificeerde muzikale analyse voor deze opname beschikbaar. "
                 "Playbackmetadata staat apart; de audio is niet gemeten.")
    analysis = {"summary": technical, "full_text": technical}
    if basis is not None:
        analysis.update(basis=basis, measured_audio=False)
    backend._apply_track_insight_data({"track": {"title": "Fixture"}, "analysis": analysis})

    assert backend.trackInsightText.startswith(expected)
    assert backend.trackInsightText in backend.trackInsightShareText
    assert technical not in backend.trackInsightShareText
    assert analysis["summary"] == analysis["full_text"] == technical

    analysis.update(summary="Original interpretation", full_text="Original interpretation")
    backend._apply_track_insight_data({"track": {"title": "Fixture"}, "analysis": analysis})
    assert backend.trackInsightText == "Original interpretation"
    assert "Original interpretation" in backend.trackInsightShareText


def test_track_insight_visualizer_decodes_backend_visualisation_payload(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    monkeypatch.setattr("djconnect_pi.app.cached_image_url", lambda url: f"file:///cache/{url.rsplit('/', 1)[-1]}")
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.track_insight = Mock()

    backend._apply_track_insight_data(
        {
            "track": {"title": "Midnight City", "artist": "M83", "album": "Hurry Up", "artwork_url": "https://example.test/m83.jpg"},
            "analysis": {"summary": "Bright synthwave.", "energy": 0.82, "danceability": 1.2,
                         "intensity": 0, "confidence": 0.5, "mood": "dreamy", "genre": "Synthpop"},
            "visualisation": {
                "bars": [0.1, 0.4, 0.9, {"value": 0.6}],
                "palette": ["#4DA3FF", "#7B61FF", "#D184FF"],
            },
        }
    )

    visualizer = backend.trackInsightVisualizer
    assert [(item["title"], item["value"]) for item in backend.trackInsightItems] == [
        ("Energy", "82%"), ("Intensity", "0%"),
    ]
    assert [(item["title"], item["shareFraction"]) for item in backend.trackInsightShareMeters] == [
        ("Energy", 0.82), ("Intensity", 0.0),
    ]
    assert backend.client.track_insight.call_count == 0
    assert backend.trackInsightTitle == "Midnight City"
    assert backend.trackInsightArtist == "M83"
    assert backend.trackInsightImageUrl
    assert visualizer["available"] is True
    assert visualizer["source"] == "backend"
    assert visualizer["colors"] == ["#4DA3FF", "#7B61FF", "#D184FF"]
    assert len(visualizer["bars"]) == 4
    assert visualizer["mood"] == "dreamy"
    assert visualizer["genre"] == "Synthpop"


def test_track_insight_visualizer_fallback_uses_existing_fields_without_extra_call(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.track_insight = Mock()

    backend._apply_track_insight_data(
        {
            "track": {"title": "Strobe", "artist": "deadmau5"},
            "analysis": {"summary": "A long build.", "energy": 0.75, "danceability": 0.64, "texture": "glossy"},
        }
    )

    visualizer = backend.trackInsightVisualizer
    assert backend.client.track_insight.call_count == 0
    assert visualizer["available"] is True
    assert visualizer["source"] == "fallback"
    assert len(visualizer["bars"]) == 36
    assert all(0.0 <= value <= 1.0 for value in visualizer["bars"])
    assert visualizer["texture"] == "glossy"


def test_track_insight_visualizer_replaces_old_state_for_new_response(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_track_insight_data(
        {
            "track": {"title": "Old", "artist": "Artist"},
            "analysis": {"summary": "Old"},
            "visualization": {"bars": [0.2, 0.4], "colors": ["#111111"]},
        }
    )
    old_bars = list(backend.trackInsightVisualizer["bars"])

    backend._apply_track_insight_data(
        {
            "track": {"title": "New", "artist": "Artist"},
            "analysis": {"summary": "New"},
            "visualizer": {"levels": [0.9, 0.3, 0.1], "gradient": {"start": "#222222", "end": "#333333"}},
        }
    )

    assert backend.trackInsightTitle == "New"
    assert backend.trackInsightVisualizer["bars"] != old_bars
    assert backend.trackInsightVisualizer["colors"] == ["#222222", "#333333"]


@pytest.mark.parametrize(("error", "key", "text"), [
    ("no_track_playing", "track_insight_no_track", "Er speelt nu geen track."),
    ("current_track_unavailable", "track_insight_no_track", "Er speelt nu geen track."),
    ("rate_limited", "track_insight_rate_limited", "Track Insight is even beperkt. Probeer het zo opnieuw."),
])
def test_ask_dj_track_insight_error_keeps_a_localized_notice(error, key, text) -> None:
    messages = parse_ask_dj_messages({"intent": "track_insight", "track_insight": {"error": error}})

    assert messages[0]["trackInsight"] is True
    assert messages[0]["noticeKey"] == key
    assert messages[0]["text"] == text
    assert messages[0]["actions"] == []
    assert messages[0]["items"] == []


def test_ask_dj_archived_track_insight_marks_unavailable_copy_without_replacing_raw_text() -> None:
    technical = ("Er is geen gekwalificeerde muzikale analyse voor deze opname beschikbaar. "
                 "Playbackmetadata staat apart; de audio is niet gemeten.")
    nested = {"track": {"title": "Fixture"}, "analysis": {"summary": technical}}
    messages = parse_ask_dj_messages({"messages": [
        {"role": "assistant", "id": "insight", "track_insight": nested, "is_generated_text": True},
        {"role": "assistant", "id": "ordinary", "text": technical},
        {"role": "assistant", "id": "interpretation", "track_insight": {
            **nested, "analysis": {"summary": "Original interpretation", "basis": "unmeasured_metadata_only_v1"},
        }},
    ]})

    insight, ordinary, interpretation = messages
    assert insight["text"] == technical
    assert insight["trackInsightSummaryKey"] == "track_insight_analysis_unavailable"
    assert insight["role"] == "assistant" and "noticeKey" not in insight
    assert not insight["showGeneratedText"]
    assert "trackInsightSummaryKey" not in ordinary
    assert "trackInsightSummaryKey" not in interpretation
    assert interpretation["displayText"] == "Original interpretation"


def test_track_insight_no_track_and_rate_limit_clear_previous_view(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_track_insight_data({"track": {"title": "Strobe", "artist": "deadmau5"}, "analysis": {"summary": "A long build."}})

    assert backend.trackInsightTitle == "Strobe"
    assert backend.trackInsightText == "A long build."
    assert backend.trackInsightSections == []

    backend._apply_track_insight_data({"success": False, "error": "no_track_playing"})
    assert backend.trackInsightTitle == ""
    assert backend.trackInsightItems == []
    assert backend.trackInsightError == backend.tr_key("track_insight_no_track")

    backend._apply_track_insight_data({"track": {"title": "Track"}, "analysis": {"summary": "Fresh"}})
    backend._apply_track_insight_data({"success": False, "error": "rate_limited"})
    assert backend.trackInsightText == ""
    assert backend.trackInsightError == backend.tr_key("track_insight_rate_limited")


def test_track_insight_clears_when_current_track_changes(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_playback(Playback(title="Old Track", artist="Artist", image_url="https://example.test/old.jpg"))
    backend._apply_track_insight_data({"track": {"title": "Old Track", "artist": "Artist"}, "analysis": {"summary": "Old analysis"}})

    assert backend.trackInsightText

    backend._apply_playback(Playback(title="New Track", artist="Artist", image_url="https://example.test/new.jpg"))

    assert backend.trackInsightText == ""
    assert backend.trackInsightSections == []
    assert backend.trackInsightVisualizer == {}


def test_ask_dj_track_insight_explicit_playback_actions_are_preserved() -> None:
    messages = parse_ask_dj_messages(
        {
            "text": "Track Insight.",
            "intent": "track_insight",
            "track_insight": {"track": {"title": "Strobe"}},
            "playback_actions": [{"kind": "track", "title": "Play Now", "uri": "spotify:track:1"}],
            "confirmation_actions": [{"kind": "confirmation", "response_value": "yes"}],
        }
    )

    assert [action["title"] for action in messages[0]["actions"]] == ["Play Now"]


def test_ask_dj_track_insight_metadata_mode_does_not_reuse_old_artwork(monkeypatch) -> None:
    monkeypatch.setattr("djconnect_pi.app.cached_image_url", lambda url: f"file:///cache/{url.rsplit('/', 1)[-1]}")
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {
                    "id": "old-media",
                    "role": "assistant",
                    "text": "Speel deze track.",
                    "images": [{"url": "https://example.test/old.jpg"}],
                    "playback_actions": [{"kind": "track", "title": "Play Now", "uri": "spotify:track:old", "image_url": "https://example.test/old.jpg"}],
                },
                {
                    "id": "insight",
                    "role": "assistant",
                    "text": "Metadata-only Track Insight.",
                    "intent": "track_insight",
                    "track_insight": {
                        "track": {"title": "Strobe"},
                        "analysis": {"vibe": "Rustige opbouw."},
                        "music_dna": {"match_percent": 81},
                    },
                    "images": [],
                    "items": [],
                    "playback_actions": [],
                },
            ]
        }
    )

    assert messages[0]["images"] == [{"url": "file:///cache/old.jpg", "title": ""}]
    assert messages[0]["actions"][0]["isMedia"] is True
    assert messages[1]["trackInsight"] is True
    assert messages[1]["images"] == []
    assert messages[1]["actions"] == []

def test_ask_dj_history_does_not_restore_queue_choices_from_a_saved_answer():
    body = "The reported queue is a snapshot."
    choice = {"kind": "track", "title": "Old queued track", "uri": "spotify:track:0000000000000000000001"}
    [message] = parse_ask_dj_messages({"messages": [
        {"role": "assistant", "id": "saved-queue", "text": body,
         "intent": {"intent": "next_track_info", "action": "queue"},
         "playback_actions": [choice], "items": [choice]},
    ]})
    assert message["text"] == body and not message["actions"] and not message["items"]


def test_ask_dj_parser_prefers_canonical_response_messages() -> None:
    messages = parse_ask_dj_messages(
        {
            "user_message": "heb je playlists van snowpatrol",
            "assistant_message": "Legacy antwoord dat niet los moet renderen",
            "messages": [
                {
                    "id": "u-server",
                    "client_message_id": "client-1",
                    "exchange_id": "exchange-1",
                    "exchange_order": 0,
                    "role": "user",
                    "text": "heb je playlists van snowpatrol",
                },
                {
                    "id": "a-server",
                    "client_message_id": "client-1",
                    "exchange_id": "exchange-1",
                    "exchange_order": 1,
                    "role": "assistant",
                    "text": "Ik heb een paar Snow Patrol playlists gevonden.",
                },
            ],
        }
    )

    assert [message["id"] for message in messages] == ["u-server", "a-server"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert [message["exchange_order"] for message in messages] == [0, 1]


def test_ask_dj_parser_accepts_assistant_message_object_items() -> None:
    messages = parse_ask_dj_messages(
        {
            "assistant_message": {
                "text": "Dit zijn je recent afgespeelde tracks.",
                "items": [
                    {
                        "title": "Song A",
                        "artist": "Artist A",
                        "type": "tracks",
                        "played_at": "2026-07-05T08:00:00Z",
                        "source": "spotify_recently_played",
                    }
                ],
            },
            "intent": {"intent": "recently_played_history", "item_type": "tracks"},
            "images": [],
            "playback_actions": [],
        }
    )

    assert len(messages) == 1
    assert messages[0]["text"] == "Dit zijn je recent afgespeelde tracks."
    assert messages[0]["items"] == [
        {
            "title": "Song A",
            "subtitle": "Artist A",
            "value": "",
            "time": "2026-07-05T08:00:00Z",
            "kind": "tracks",
            "source": "spotify_recently_played",
            "confidence": "",
            "imageUrl": "",
            "trackInsightMetric": False,
            "musicDna": False,
        }
    ]
    assert messages[0]["actions"] == []


def test_ask_dj_parser_keeps_legacy_user_before_assistant() -> None:
    messages = parse_ask_dj_messages(
        {
            "client_message_id": "client-legacy",
            "user_message": "heb je playlists van snowpatrol",
            "assistant_message": "Ik heb een paar Snow Patrol playlists gevonden.",
            "created_at": "2026-06-24T12:00:00Z",
        }
    )

    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert [message["text"] for message in messages] == [
        "heb je playlists van snowpatrol",
        "Ik heb een paar Snow Patrol playlists gevonden.",
    ]


def test_ask_dj_display_time_uses_device_local_timezone(monkeypatch) -> None:
    original_tz = os.environ.get("TZ")
    monkeypatch.setenv("TZ", "Europe/Amsterdam")
    if hasattr(time, "tzset"):
        time.tzset()
    try:
        assert _ask_dj_display_time("2026-06-24T12:00:00Z") == "14:00"
        assert _ask_dj_display_time("2026-01-24T12:00:00Z") == "13:00"
    finally:
        if original_tz is None:
            monkeypatch.delenv("TZ", raising=False)
        else:
            monkeypatch.setenv("TZ", original_tz)
        if hasattr(time, "tzset"):
            time.tzset()


def test_ask_dj_merge_orders_exchange_and_deduplicates_refreshes(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._merge_ask_dj_messages(
        [
            {
                "id": "",
                "client_message_id": "client-1",
                "role": "user",
                "text": "heb je playlists van snowpatrol",
                "created_at": "2026-06-24T12:00:00Z",
                "pending": True,
            }
        ]
    )
    backend._apply_ask_dj_data(
        {
            "history_revision": 5,
            "messages": [
                {
                    "id": "a-server",
                    "client_message_id": "client-1",
                    "exchange_id": "exchange-1",
                    "exchange_order": 1,
                    "role": "assistant",
                    "text": "Ik heb een paar Snow Patrol playlists gevonden.",
                    "created_at": "2026-06-24T12:00:01Z",
                },
                {
                    "id": "u-server",
                    "client_message_id": "client-1",
                    "exchange_id": "exchange-1",
                    "exchange_order": 0,
                    "role": "user",
                    "text": "heb je playlists van snowpatrol",
                    "created_at": "2026-06-24T12:00:02Z",
                },
            ],
        }
    )
    backend._apply_ask_dj_data(
        {
            "history_revision": 6,
            "messages": [
                {
                    "id": "u-server",
                    "client_message_id": "client-1",
                    "exchange_id": "exchange-1",
                    "exchange_order": 0,
                    "role": "user",
                    "text": "heb je playlists van snowpatrol",
                },
                {
                    "id": "a-server",
                    "client_message_id": "client-1",
                    "exchange_id": "exchange-1",
                    "exchange_order": 1,
                    "role": "assistant",
                    "text": "Ik heb een paar Snow Patrol playlists gevonden.",
                },
            ],
        }
    )

    rendered = [(message["role"], message["text"], message["displayTime"]) for message in backend.askDjMessages]
    assert rendered == [
        ("assistant", "Ik heb een paar Snow Patrol playlists gevonden.", _ask_dj_display_time("2026-06-24T12:00:01Z")),
        ("user", "heb je playlists van snowpatrol", _ask_dj_display_time("2026-06-24T12:00:02Z")),
    ]


def test_ask_dj_context_requires_one_retained_answer_and_current_owner(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic-token"
    backend.cfg.ha_url = "http://fixture.invalid"
    backend.cfg.active_profile_id = "fixture-profile"
    backend.cfg.active_profile_type = "personal"
    backend.cfg.active_profile_privacy_mode = "private"
    session = backend.djSession
    session._bootstrap_current = Mock(return_value=True)
    session._bootstrap_private = True
    session._caps = {
        "capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
        "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1},
    }
    session._clock = Mock()
    session._clock.now.return_value = 100
    ref = {"session_id": "saved-session", "entry_id": "saved-answer"}
    row = {**ref, "retained_until": "1970-01-01T00:03:00Z", "kind": "conversation_dj",
           "role": "assistant", "origin_message_id": "server-reply"}
    session._timeline = {"entries": [row]}
    session._retained_flow = [dict(row)]
    reply = {"id": "server-reply", "role": "assistant", "text": "Fixture reply"}
    assert backend._apply_ask_dj_data({"messages": [reply]})
    assert backend.askDjContextEntry("server-reply") == {}
    assert backend._apply_ask_dj_data(
        {"history_scope": "profile", "owner_profile_id": "fixture-profile", "messages": [reply]})
    assert backend.askDjContextEntry("server-reply") == ref
    session._retained_flow = [{**row, "entry_id": "other-answer"}]
    assert backend.askDjContextEntry("server-reply") == {}
    session._retained_flow = [{**row, "state": "source_withdrawn"}]
    assert backend.askDjContextEntry("server-reply") == {}
    session._retained_flow = []
    session._bootstrap_current.return_value = False
    assert backend.askDjContextEntry("server-reply") == {}
    session._bootstrap_current.return_value = True
    session._clock.now.return_value = 180
    assert backend.askDjContextEntry("server-reply") == {}

    session._clock.now.return_value = 100
    backend._sync_config_from_disk = Mock()
    backend._question_executor.submit = Mock()
    session.transport.private_scope_owner = Mock(return_value="fixture-profile")
    session.transport.standalone_question = Mock()
    restored = Mock()
    backend.askDjUnsentDraft.connect(restored)
    assert backend.sendAskDjQuestion("Keep this draft", "server-reply", ref["session_id"], ref["entry_id"])
    session._clock.now.return_value = 180
    backend._question_executor.submit.call_args.args[0]()
    session.transport.standalone_question.assert_not_called()
    restored.assert_called_once_with("Keep this draft")


@pytest.mark.parametrize("owner", ["fixture-profile", "other-profile", None])
def test_ask_dj_history_keeps_only_qualified_matches_for_the_read_owner(tmp_path: Path, owner: str | None) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.active_profile_id = "fixture-profile"
    backend.cfg.active_profile_type = "personal"
    backend.cfg.active_profile_privacy_mode = "private"
    backend._session_controller._clock = Mock()
    backend._session_controller._clock.now.return_value = 100
    reference = {"session_id": "fixture-session", "entry_id": "fixture-entry"}
    row = {
        **reference, "kind": "playback_observed", "order": 1, "historical_view_only": True,
        "current_display_allowed": False, "occurred_at": "1970-01-01T00:01:00Z",
        "retained_until": "1970-01-01T00:03:00Z",
        "playback": {"title": "Fixture track", "coverage": "observed_playing_not_full_listen"},
        "open_action": {"kind": "open_session", **reference, "navigation_only": True},
    }
    reply = {
        "success": True, "history_scope": "profile", "owner_profile_id": owner,
        "messages": [{"id": "fixture-reply", "role": "assistant", "text": "Fixture reply",
                      "historical_matches": [row, {**row, "retained_until": "1970-01-01T00:01:30Z"},
                                             {**row, "open_action": {**row["open_action"], "entry_id": "wrong"}}]}],
    }
    assert backend._apply_ask_dj_data(reply)
    matches = backend.askDjMessages[0].get("historicalMatches", [])
    if owner == "fixture-profile":
        match, = matches
        assert match["title"] == "Fixture track" and match["can_open"]
        assert match["entry_id"] == "fixture-entry" and match["expires_at"] == 180
        withdrawn = {**reply["messages"][0], "status": "source_withdrawn"}
        assert backend._apply_ask_dj_data({**reply, "messages": [withdrawn]})
        assert backend._apply_ask_dj_data(reply)
        assert backend.askDjMessages == []
    else:
        assert not matches


def test_ask_dj_history_limit_is_applied_from_server(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend._apply_ask_dj_data(
        {
            "history_revision": 1,
            "history_limit": 2,
            "messages": [
                {"id": "m1", "role": "assistant", "text": "Een", "created_at": "2026-06-24T12:00:01Z"},
                {"id": "m2", "role": "assistant", "text": "Twee", "created_at": "2026-06-24T12:00:02Z"},
                {"id": "m3", "role": "assistant", "text": "Drie", "created_at": "2026-06-24T12:00:03Z"},
            ],
        }
    )

    assert [message["id"] for message in backend.askDjMessages] == ["m3", "m2"]
    assert [message["displayTime"] for message in backend.askDjMessages] == [
        _ask_dj_display_time("2026-06-24T12:00:03Z"),
        _ask_dj_display_time("2026-06-24T12:00:02Z"),
    ]


def test_ask_dj_clear_and_trim_revisions_are_server_authoritative(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_ask_dj_data(
        {
            "history_revision": 10,
            "messages": [
                {"id": "m1", "role": "assistant", "text": "Een", "created_at": "2026-07-05T08:00:01Z"},
                {"id": "m2", "role": "assistant", "text": "Twee", "created_at": "2026-07-05T08:00:02Z"},
                {"id": "m3", "role": "assistant", "text": "Drie", "created_at": "2026-07-05T08:00:03Z"},
            ],
        }
    )

    for history_revision in (11, 11, 12):
        backend._apply_ask_dj_data({
            "history_revision": history_revision, "history_trimmed_count": 1, "messages": [],
        })
        assert [message["id"] for message in backend.askDjMessages] == ["m3", "m2"]
    assert backend._ask_dj_history_revision == 12

    backend._apply_ask_dj_data({"history_revision": 13, "history_trimmed_count": 2, "messages": []})
    assert [message["id"] for message in backend.askDjMessages] == ["m3"]

    backend._apply_ask_dj_data({"clear_revision": 2, "history_revision": 14, "messages": []})
    assert backend.askDjMessages == []
    assert backend._ask_dj_clear_revision == 2
    assert backend._ask_dj_history_revision == 14
    backend._apply_ask_dj_data({
        "clear_revision": 2,
        "history_revision": 15,
        "messages": [
            {"id": "m4", "role": "assistant", "text": "Vier", "created_at": "2026-07-05T08:00:04Z"},
            {"id": "m5", "role": "assistant", "text": "Vijf", "created_at": "2026-07-05T08:00:05Z"},
        ],
    })
    backend._apply_ask_dj_data({
        "clear_revision": 2, "history_revision": 16, "history_trimmed_count": 1, "messages": [],
    })
    assert [message["id"] for message in backend.askDjMessages] == ["m5"]


def test_ask_dj_history_cutoff_does_not_remove_additional_retained_messages(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_ask_dj_data({
        "history_revision": 10,
        "messages": [
            {"id": "m1", "role": "assistant", "text": "Een", "created_at": "2026-07-05T08:00:01Z"},
            {"id": "m2", "role": "assistant", "text": "Twee", "created_at": "2026-07-05T08:00:02Z"},
            {"id": "m3", "role": "assistant", "text": "Drie", "created_at": "2026-07-05T08:00:03Z"},
        ],
    })
    trimmed = {
        "history_revision": 11, "history_trimmed_before": "2026-07-05T08:00:02Z",
        "history_trimmed_count": 100, "messages": [],
    }
    assert backend._apply_ask_dj_data(trimmed)
    assert backend._apply_ask_dj_data(trimmed)
    assert backend._apply_ask_dj_data({**trimmed, "history_revision": 12, "history_trimmed_before": None})
    assert [message["id"] for message in backend.askDjMessages] == ["m3", "m2"]
    assert backend._ask_dj_history_revision == 12


def test_ask_dj_ignores_history_from_before_a_confirmed_clear(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_ask_dj_clear_result({
        "success": True, "cleared": True, "clear_revision": 2, "history_revision": 12, "messages": [],
    })
    stale = {"id": "stale", "role": "assistant", "text": "Old answer"}
    for clear_revision, history_revision in ((1, 12), (2, 11)):
        backend._apply_ask_dj_data({
            "success": True, "clear_revision": clear_revision, "history_revision": history_revision, "messages": [stale],
        })
    assert backend.askDjMessages == []

    fresh = {"id": "fresh", "role": "assistant", "text": "New answer"}
    revision = {"success": True, "clear_revision": 2, "history_revision": 13}
    backend._apply_ask_dj_data({**revision, "messages": [fresh]})
    backend._apply_ask_dj_data({**revision, "messages": []})
    assert [message["id"] for message in backend.askDjMessages] == ["fresh"]


@pytest.mark.parametrize("transition", ["revision", "config", "queued"])
def test_ask_dj_clear_does_not_cross_conversation_scope(tmp_path, transition):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend.cfg.active_profile_id = "profile-a"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.client.ask_dj_history_clear = Mock()
    revision = backend.musicDnaContextRevision
    if transition == "revision":
        backend._clear_profile_scoped_caches(preserve_session=True)
    elif transition == "config":
        backend._sync_config_from_disk.side_effect = lambda: setattr(backend.cfg, "active_profile_id", "profile-b")

    backend.clearAskDjHistory(revision)
    if transition == "queued":
        worker = backend._run.call_args.args[1]
        backend.cfg.active_profile_id = "profile-b"
        worker()
    else:
        backend._run.assert_not_called()
    backend.client.ask_dj_history_clear.assert_not_called()


@pytest.mark.parametrize("response,confirmed", [
    ({"success": True, "cleared": True}, True),
    ({"success": True, "clear_revision": 2, "messages": []}, True),
    ({"success": True, "clear_revision": 1, "messages": []}, False),
    ({"success": True}, False),
    ({"success": False, "cleared": True}, False),
])
def test_ask_dj_clear_requires_an_authoritative_receipt(tmp_path, response, confirmed):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._ask_dj_messages = [{"id": "saved", "text": "Saved answer"}]
    backend._ask_dj_clear_revision = 1
    backend.client.ask_dj_history_clear = Mock(return_value=response)

    backend._clear_ask_dj_history_worker()

    assert bool(backend.askDjMessages) is not confirmed
    assert backend.toastText == backend.t("ask_dj_cleared" if confirmed else "ask_dj_clear_unconfirmed")
    assert backend.askDjDeliveryKey == ("" if confirmed else "ask_dj_clear_unconfirmed")
    if not confirmed:
        backend._apply_ask_dj_delivery(backend._private_read_context(), "session_question_uncertain")
        backend._apply_ask_dj_refresh_result({"success": False})
        assert backend.askDjDeliveryKey == "ask_dj_clear_unconfirmed"
        backend._apply_ask_dj_refresh_result({"success": True, "messages": []})
        assert backend.askDjDeliveryKey == ""


def test_ask_dj_clear_history_success_clears_local_messages_and_revisions(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._ask_dj_messages = [
        {
            "id": "m1",
            "role": "assistant",
            "text": "Private answer",
            "created_at": "2026-07-05T08:00:01Z",
            "images": [{"url": "https://example.test/old.jpg"}],
            "actions": [{"title": "Old action", "payload": "{}"}],
        }
    ]
    backend._ask_dj_history_revision = 4
    backend._ask_dj_clear_revision = 1
    backend.client.ask_dj_history_clear = Mock(return_value={"success": True, "cleared": True, "history_revision": 9, "clear_revision": 3, "messages": []})

    backend._clear_ask_dj_history_worker()

    backend.client.ask_dj_history_clear.assert_called_once_with()
    assert backend.askDjMessages == []
    assert backend._ask_dj_history_revision == 9
    assert backend._ask_dj_clear_revision == 3


def test_ask_dj_clear_history_error_preserves_local_messages(tmp_path: Path, caplog) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    original_messages = [
        {
            "id": "m1",
            "role": "assistant",
            "text": "Private answer should stay local",
            "created_at": "2026-07-05T08:00:01Z",
            "images": [{"url": "https://example.test/old.jpg"}],
            "actions": [{"title": "Old action", "payload": "{}"}],
        }
    ]
    backend._ask_dj_messages = list(original_messages)
    backend.client.ask_dj_history_clear = Mock(side_effect=DJConnectError("backend refused"))

    with caplog.at_level("WARNING"), pytest.raises(BackendUnavailable):
        backend._clear_ask_dj_history_worker()

    assert backend.askDjMessages == original_messages
    assert "Private answer should stay local" not in caplog.text
    assert "Old action" not in caplog.text


def test_ask_dj_poll_requires_pairing_and_token(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.ask_dj_history = Mock()

    backend.pollAskDjHistory()

    backend.client.ask_dj_history.assert_not_called()


def test_ask_dj_poll_worker_uses_revision_and_applies_backoff(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.client.cfg = backend.cfg
    backend._ask_dj_history_revision = 7
    backend.client.ask_dj_history = Mock(return_value={"history_revision": 8, "messages": [{"id": "a1", "role": "assistant", "text": "Hoi"}]})

    backend._poll_ask_dj_history_worker()

    backend.client.ask_dj_history.assert_called_once_with(7, clear_revision=0, scope_current=ANY)
    assert backend.askDjMessages[0]["text"] == "Hoi"
    assert backend._ask_dj_history_revision == 8
    assert backend._ask_dj_poll_error_count == 0

    backend.client.ask_dj_history = Mock(side_effect=AuthenticationError("stale token"))
    backend._poll_ask_dj_history_worker()

    assert backend._ask_dj_poll_error_count == 1
    assert backend._ask_dj_unavailable_until > 0


@pytest.mark.parametrize("poll", [False, True])
def test_ask_dj_history_ignores_actual_https_reply_from_old_profile(tmp_path: Path, monkeypatch, poll):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture",
        active_profile_type="personal", active_profile_id="original",
    ))
    backend = DJConnectBackend(path)

    def reply(*_args, **_kwargs):
        backend.cfg.active_profile_id = "replacement"
        backend._clear_ask_dj_cache()
        response = Mock(status_code=200, content=b"reply")
        response.json.return_value = {"success": True, "profile_id": "original", "history_revision": 9,
                                      "messages": [{"id": "stale", "role": "assistant", "text": "Test answer"}]}
        return response

    get = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.get", get)
    if poll:
        backend._poll_ask_dj_history_worker()
    else:
        backend._load_ask_dj_history_worker(
            ticket=backend._private_read_context(), show_toast=True, context_request=None,
        )

    get.assert_called_once()
    assert backend.cfg.active_profile_id == "replacement"
    assert not backend.askDjMessages and not backend._ask_dj_history_revision
    assert not backend._ask_dj_poll_error_count and not backend._ask_dj_unavailable_until


def test_queued_ask_dj_poll_cannot_read_the_replacement_profile(tmp_path: Path):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(paired=True, device_token="fixture", active_profile_id="original"))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend.client.ask_dj_history = Mock(return_value={"success": True, "messages": []})

    backend.pollAskDjHistory()
    assert backend._ask_dj_poll_in_flight
    old = backend._executor.submit.call_args
    backend.cfg.active_profile_id = "replacement"
    backend._clear_ask_dj_cache()
    backend._sync_config_from_disk = Mock()
    backend.pollAskDjHistory()
    old.args[0](*old.args[1:])

    backend.client.ask_dj_history.assert_not_called()
    assert backend._ask_dj_poll_in_flight


def test_ask_dj_action_tap_sends_structured_payload_only(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.client.cfg = backend.cfg
    backend.client.ask_dj_action = Mock(return_value={"success": True, "messages": []})

    backend._send_ask_dj_action_worker({"kind": "confirmation", "response_value": "yes"})

    backend.client.ask_dj_action.assert_called_once_with({"kind": "confirmation", "response_value": "yes"})


def test_ask_dj_action_ignores_completion_from_an_earlier_request(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    payload = '{"kind":"track","uri":"spotify:track:fixture"}'

    assert not backend.sendAskDjAction("[]")
    assert backend.sendAskDjAction(payload)
    first_completion = backend._run.call_args.kwargs["done"]
    assert not backend.sendAskDjAction(payload)
    first_completion()
    assert not backend.askDjBusy

    assert backend.sendAskDjAction(payload)
    first_completion()
    assert backend.askDjBusy
    backend._run.call_args.kwargs["done"]()
    assert not backend.askDjBusy


def test_ask_dj_reports_a_rejected_action_and_allows_an_explicit_retry(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()
    backend.client.ask_dj_action = Mock(side_effect=[
        {"success": False, "error": "fixture_provider_detail"},
        {"success": True, "messages": []},
    ])
    payload = '{"kind":"track","uri":"spotify:track:fixture"}'

    assert backend.sendAskDjAction(payload)
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    assert backend.toastText == backend.t("ask_dj_action_rejected")
    assert backend.toastIcon == "chat" and not backend.askDjBusy
    backend.client.ask_dj_action.assert_called_once_with(json.loads(payload), scope_current=ANY)

    backend.hideToast()
    assert backend.sendAskDjAction(payload)
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    assert not backend.toastText and not backend.askDjBusy
    assert backend.client.ask_dj_action.call_count == 2


@pytest.mark.parametrize("change", ["connection", "profile"])
def test_ask_dj_action_requires_current_connection_and_profile(tmp_path: Path, change: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()
    backend.client.ask_dj_action = Mock(return_value={"success": True, "messages": []})
    payload = '{"kind":"track","uri":"spotify:track:fixture"}'

    backend._set_backend_available(False)
    assert not backend.sendAskDjAction(payload)
    backend._run.assert_not_called()
    backend._set_backend_available(True)
    assert backend.sendAskDjAction(payload)
    if change == "connection":
        backend._set_backend_available(False)
    else:
        backend.cfg.active_profile_id = "another-profile"
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    backend.client.ask_dj_action.assert_not_called()
    assert not backend.askDjBusy

    backend._set_backend_available(True)
    assert backend.sendAskDjAction(payload)
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    backend.client.ask_dj_action.assert_called_once_with(json.loads(payload), scope_current=ANY)


@pytest.mark.parametrize(("observed", "output", "key"), [
    (False, "selected", "session_output_switch_unconfirmed"),
    (True, "selected", ""),
    (False, "other", ""),
    ("false", "selected", ""),
])
def test_ask_dj_speaker_notice_requires_matching_typed_readback(tmp_path: Path, observed, output: str, key: str):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()
    backend.client.ask_dj_action = Mock(return_value={
        "success": True, "action_outcome": {
            "state": "dispatched", "selected_output_id": output, "readback_confirmed": observed,
            "retry_automatically": False,
        },
    })
    action = {"kind": "output", "command": "set_output", "value": "selected"}

    assert backend.sendAskDjAction(json.dumps(action))
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    assert backend.toastText == (backend.t(key) if key else "")
    backend.client.ask_dj_action.assert_called_once_with(action, scope_current=ANY)


def test_ask_dj_active_output_is_informative_and_inactive_output_keeps_original_payload(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.client.ask_dj_action = Mock(return_value={"success": True, "messages": []})
    action = {"kind": "output", "command": "set_output", "device_id": "selected-output",
              "value": "selected-output", "active": True}
    backend.sendAskDjAction(json.dumps(action))
    backend._run.assert_not_called()
    assert not backend.askDjBusy
    assert _ask_dj_actions([{**action, "active": "true"}], None)[0]["outputActive"] is False
    action["active"] = False
    backend.sendAskDjAction(json.dumps(action))
    assert backend.askDjBusy
    backend._run.call_args.args[1]()
    backend.client.ask_dj_action.assert_called_once_with(action, scope_current=ANY)
    backend.sendAskDjAction(json.dumps(action))
    backend._run.assert_called_once()
    backend._run.call_args.kwargs["done"]()


@pytest.mark.parametrize(("fields", "favorite", "active", "removes"), [
    ({"kind": "control", "command": "save_current_track", "active": True}, True, True, False),
    ({"command": " SAVE_CURRENT_TRACK ", "active": "true"}, True, False, False),
    ({"kind": "control", "command": "set_current_track_favorite", "favorite_status": True,
      "toggle": True, "toggle_state": "on", "value": False}, True, False, True),
    ({"kind": "control", "command": "set_current_track_favorite", "active": True}, True, True, False),
    ({"kind": "track", "command": "save_current_track", "active": True}, False, False, False),
    ({"kind": "control", "command": "save_current_track", "action_style": "confirmation", "active": True}, False, False, False),
])
def test_ask_dj_favorite_action_uses_only_producer_active_state(fields, favorite, active, removes):
    [row] = _ask_dj_actions([fields], None)
    assert row.get("isFavorite", False) is favorite
    assert row.get("favoriteActive", False) is active
    assert row.get("favoriteRemoves", False) is removes
    assert json.loads(row["payload"]) == fields


def test_ask_dj_active_favorite_is_read_only_but_toggle_removal_sends_original_payload(tmp_path: Path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.client.ask_dj_action = Mock(return_value={"success": True, "messages": []})

    saved = {"kind": "control", "command": "save_current_track", "active": True}
    assert not backend.sendAskDjAction(json.dumps(saved))
    backend._run.assert_not_called()
    assert not backend.askDjBusy

    remove = {"kind": "control", "command": "set_current_track_favorite", "favorite_status": True,
              "toggle": True, "toggle_state": "on", "value": False}
    assert backend.sendAskDjAction(json.dumps(remove))
    backend._run.call_args.args[1]()
    backend.client.ask_dj_action.assert_called_once_with(remove, scope_current=ANY)
    backend._run.call_args.kwargs["done"]()
    assert not backend.askDjBusy


@pytest.mark.parametrize(("target", "response", "key"), [
    (True, {"success": True, "playback": {"uri": "track", "favorite_status": True}}, "favorite_saved"),
    (False, {"success": True, "playback": {"uri": "track", "favorite_status": False, "is_liked": False}},
     "favorite_removed"),
    (False, {"success": False, "playback": {"uri": "track", "favorite_status": False}}, ""),
    (False, {"success": True}, ""),
    (False, {"success": True, "playback": {"uri": "track", "favorite_status": False, "is_liked": True}}, ""),
    (False, {"success": True, "playback": {"uri": "track", "favorite_status": "false"}}, ""),
    (False, {"success": True, "playback": {"uri": "different", "favorite_status": False}}, ""),
    (None, {"success": True, "playback": {"uri": "track", "favorite_status": True}}, ""),
])
def test_ask_dj_favorite_completion_requires_matching_core_observation(tmp_path: Path, target, response, key):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend.playback.uri = "track"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.client.ask_dj_action = Mock(return_value=response)
    confirmation = Mock()
    backend.askDjFavoriteConfirmed.connect(confirmation)
    action = {"kind": "control", "command": "set_current_track_favorite", "value": target}
    payload = json.dumps(action)

    assert backend.sendAskDjAction(payload)
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    backend.client.ask_dj_action.assert_called_once_with(action, scope_current=ANY)
    if key:
        confirmation.assert_called_once_with(payload, key)
    else:
        confirmation.assert_not_called()
    assert not backend.askDjBusy


def test_ask_dj_favorite_confirmation_is_discarded_after_track_change(tmp_path: Path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "synthetic"
    backend.playback.uri = "original"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    confirmation = Mock()
    backend.askDjFavoriteConfirmed.connect(confirmation)

    def acknowledge(_action, *, scope_current):
        assert scope_current()
        backend.playback.uri = "successor"
        return {"success": True, "playback": {"uri": "original", "favorite_status": True}}

    backend.client.ask_dj_action = Mock(side_effect=acknowledge)
    payload = json.dumps({"kind": "control", "command": "save_current_track"})
    assert backend.sendAskDjAction(payload)
    backend._run.call_args.args[1]()
    backend._run.call_args.kwargs["done"]()
    confirmation.assert_not_called()
    assert not backend.askDjBusy


@pytest.mark.parametrize("change_during_send", [False, True])
def test_ask_dj_playback_ignores_late_https_reply_from_old_profile(tmp_path: Path, monkeypatch, change_during_send):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
    ))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend.playback = Playback(title="Current track")

    def change_profile():
        backend.cfg.active_profile_id = "replacement"

    def return_to_https(*_args, **_kwargs):
        if not change_during_send:
            change_profile()

    def reply(*_args, **_kwargs):
        change_profile()
        response = Mock(status_code=200, content=b"reply")
        response.json.return_value = {
            "success": True, "profile_id": "original", "playback": {"title": "Original profile track"},
        }
        return response

    monkeypatch.setattr(backend.client, "_try_websocket", return_to_https)
    post = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    action = {"kind": "track", "command": "ask_dj_play_recommendation", "value": "spotify:track:fixture"}
    assert backend.sendAskDjAction(json.dumps(action))
    backend._executor.submit.call_args.args[0]()

    assert post.call_count == int(change_during_send)
    assert backend.cfg.active_profile_id == "replacement"
    assert backend.title == "Current track"
    assert not backend.askDjBusy


def test_ask_dj_action_accepts_music_assistant_payload_without_spotify_uri(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.client.cfg = backend.cfg
    action = {
        "kind": "track",
        "command": "ask_dj_play_recommendation",
        "music_backend": "music_assistant",
        "backend_revision": 4,
        "value": {"item_id": "mass-track-1", "provider": "library", "player_id": "media_player.mass_woonkamer"},
    }
    backend.client.ask_dj_action = Mock(return_value={"success": True, "messages": []})

    backend._send_ask_dj_action_worker(action)

    expected = dict(action)
    backend.client.ask_dj_action.assert_called_once_with(expected)


def test_ask_dj_action_does_not_forward_retired_local_ha_speaker_output(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.cfg.music_backend_capabilities = {
        "dj_announcement": {
            "speaker_configured": True,
            "supported_outputs": ["text_only", "ha_speaker"],
            "target": {"kind": "ha_media_player", "entity_id": "media_player.voice_preview", "name": "Voice Preview"},
        }
    }
    backend.cfg.dj_announcement_output = "ha_speaker"
    backend.client.cfg = backend.cfg
    backend.client.ask_dj_action = Mock(return_value={"success": True, "messages": []})

    backend._send_ask_dj_action_worker({"kind": "confirmation", "response_value": "yes"})

    backend.client.ask_dj_action.assert_called_once_with(
        {"kind": "confirmation", "response_value": "yes"}
    )


def test_ask_dj_response_audio_url_is_not_exposed_for_local_playback() -> None:
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {
                    "role": "assistant",
                    "text": "Ik zet de volgende plaat klaar.",
                    "audio_url": "https://example.test/dj.mp3",
                    "audio_type": "audio/mpeg",
                }
            ]
        }
    )

    assert messages[0]["text"] == "Ik zet de volgende plaat klaar."
    assert messages[0]["audioUrl"] == ""


def test_ask_dj_response_ha_speaker_delivery_renders_text_and_metadata() -> None:
    messages = parse_ask_dj_messages(
        {
            "messages": [
                {
                    "role": "assistant",
                    "text": "Even opletten: de drop komt eraan.",
                    "announcement": {
                        "output": "ha_speaker",
                        "delivery": "ha_speaker",
                        "audio_response_effective": "server_only",
                        "audio_url": None,
                        "target": {"kind": "ha_media_player", "entity_id": "media_player.voice_preview", "name": "Voice Preview"},
                        "warnings": ["Speaker viel terug naar tekst."],
                    },
                }
            ]
        }
    )

    assert messages[0]["text"] == "Even opletten: de drop komt eraan."
    assert messages[0]["announcementDelivery"] == "ha_speaker"
    assert messages[0]["announcementTargetName"] == "Voice Preview"
    assert messages[0]["announcementWarnings"] == ["Speaker viel terug naar tekst."]


def test_ask_dj_action_surfaces_unsupported_capability(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.ask_dj_action = Mock(side_effect=UnsupportedBackendCapability("Top items unavailable"))

    with pytest.raises(UnsupportedBackendCapability, match="Top items unavailable"):
        backend._send_ask_dj_action_worker({"kind": "track", "command": "top_items"})


def test_ask_dj_action_surfaces_stale_backend_action(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.ask_dj_action = Mock(side_effect=StaleBackendAction("Ask DJ opnieuw"))

    with pytest.raises(StaleBackendAction, match="Ask DJ opnieuw"):
        backend._send_ask_dj_action_worker({"kind": "track", "backend_revision": 3})


def test_version_mismatch_does_not_clear_pairing_or_token(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    cfg = Config(
        device_id="djconnect-raspberry-pi-ABCDEF123456",
        device_token="token-1",
        paired=True,
        ha_url="http://ha.local:8123",
    )
    save_config(config_path, cfg)
    backend = DJConnectBackend(config_path)
    backend.client.command = Mock(side_effect=ProtocolVersionMismatch("3.2.0", "3.1.112"))

    with pytest.raises(ProtocolVersionMismatch), patch.object(backend, "_trigger_update_service"):
        backend._refresh_worker()

    saved = load_config(config_path)
    assert saved.device_token == "token-1"
    assert saved.paired is True


def test_authentication_error_clears_pairing_and_ask_dj_cache(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    cfg = Config(
        device_id="djconnect-raspberry-pi-ABCDEF123456",
        device_token="token-1",
        paired=True,
        ha_url="http://ha.local:8123",
    )
    save_config(config_path, cfg)
    backend = DJConnectBackend(config_path)
    backend._ask_dj_messages = [{"id": "m1", "role": "assistant", "text": "Cached"}]
    backend._ask_dj_history_revision = 9
    backend._ask_dj_clear_revision = 4

    backend.client.command = Mock(side_effect=AuthenticationError("stale pairing"))
    backend._run("status", lambda: backend.client.command("status"))
    backend._executor.shutdown(wait=True)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)

    saved = load_config(config_path)
    assert saved.device_token == ""
    assert saved.paired is False
    assert backend.askDjMessages == []
    assert backend._ask_dj_history_revision == 0
    assert backend._ask_dj_clear_revision == 0


@pytest.mark.parametrize("reload_before_rejection", (False, True))
@pytest.mark.parametrize("error", [
    pytest.param(AuthenticationError("rejected original fixture token"), id="authentication"),
    pytest.param(ProtocolVersionMismatch("4.1.26", "4.0.0"), id="version"),
    pytest.param(BackendUnavailable("old fixture backend unavailable"), id="backend-unavailable"),
    pytest.param(requests.ConnectionError("old fixture connection lost"), id="connection"),
])
def test_error_from_the_old_ha_preserves_a_replacement_pairing(tmp_path, reload_before_rejection, error):
    ensure_app()
    path = tmp_path / "config.json"
    old = Config(paired=True, device_token="old-fixture-token", ha_url="http://ha.fixture.invalid")
    save_config(path, old)
    backend = DJConnectBackend(path)
    try:
        backend._trigger_update_service = Mock()
        old_request = Event()
        return_error = Event()

        def unauthenticated():
            old_request.set()
            assert return_error.wait(3)
            raise error

        future = backend._run("status", unauthenticated, interactive=False)
        try:
            assert old_request.wait(3)
            replacement = replace(old, ha_url="https://external.fixture.invalid", device_token="new-fixture-token")
            save_config(path, replacement)
            if reload_before_rejection:
                backend._sync_config_from_disk()
                backend._set_backend_available(True)
        finally:
            return_error.set()
        future.result(timeout=3)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)

        assert backend.paired and backend.cfg.device_token == "new-fixture-token"
        assert load_config(path).device_token == "new-fixture-token"
        assert backend.cfg.ha_url == "https://external.fixture.invalid"
        assert not backend.toastVisible and not backend.versionMismatchVisible
        assert backend.backendAvailable is reload_before_rejection
        backend._trigger_update_service.assert_not_called()
    finally:
        backend.shutdown()


def test_save_current_track_worker_raises_specific_error_on_success_false(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.command = Mock(return_value={"success": False, "error": "spotify_save_failed"})

    with pytest.raises(SaveCurrentTrackError):
        backend._save_current_track_worker()

    backend.client.command.assert_called_once_with("save_current_track")


def test_demo_mode_uses_example_output_devices(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.enterDemoMode()

    assert backend.outputDevice == ""
    assert backend.outputDevices == ["Keuken", "Woonkamer"]
    assert "True" not in backend.outputDevices


def test_game_high_scores_survive_backend_restart_without_changing_client_config(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    original_config = config_path.read_bytes()
    backend.recordGameHighScore("pong", 30)
    backend.recordGameHighScore("pong", 10)
    backend.recordGameHighScore("asteroids", 15)
    backend.recordGameHighScore("unknown", 1000)
    backend.shutdown()

    restarted = DJConnectBackend(config_path)
    assert restarted.gameHighScores == {"pong": 30, "asteroids": 15, "fly": 0, "pacman": 0}
    assert config_path.read_bytes() == original_config
    restarted.shutdown()


def test_queue_parser_preserves_optional_context_and_episode_uri() -> None:
    queue = parse_queue_items(
        {
            "queue": {
                "items": [
                    {
                        "title": "Podcast Episode",
                        "artist": "Podcast",
                        "uri": "spotify:episode:episode-1",
                    },
                    {
                        "title": "Playlist Track",
                        "uri": "spotify:track:track-1",
                        "queue_context": "spotify:playlist:playlist-1",
                        "index": 4,
                    },
                ]
            }
        }
    )

    assert queue[0]["uri"] == "spotify:episode:episode-1"
    assert queue[0]["contextUri"] == ""
    assert queue[1]["contextUri"] == "spotify:playlist:playlist-1"
    assert queue[1]["index"] == 4


@pytest.mark.parametrize(
    ("queue_context", "response_context", "row_context", "expected_context", "has_offset"),
    [
        ({"context": " spotify:playlist:original "}, {}, {}, "spotify:playlist:original", True),
        ({}, {"queue_context": "spotify:album:original"}, {}, "spotify:album:original", True),
        ({"context": "spotify:playlist:original"}, {"context_uri": "spotify:album:other"},
         {"queueContext": "spotify:show:row"}, "spotify:show:row", True),
        ({"context": "library://playlist/original"}, {}, {}, "library://playlist/original", False),
        ({"context": {"uri": "spotify:playlist:bad"}, "context_uri": "   "},
         {"queueContext": "spotify:playlist:valid"}, {"context_uri": 42}, "spotify:playlist:valid", True),
        ({"context": "spotify:playlist:bad path"}, {}, {"queue_context": ["spotify:album:unrelated"]}, "", False),
    ],
)
def test_queue_keeps_only_explicit_context_across_touch_and_portal(
    queue_context, response_context, row_context, expected_context, has_offset,
) -> None:
    from djconnect_pi.client_api_daemon import _parse_queue_items

    track = {"title": "Original Track", "uri": "spotify:track:original", **row_context}
    response = {
        **response_context,
        "result": {"queue": {"items": [None, track], **queue_context}},
        "playback": {"context_uri": "spotify:playlist:unrelated"},
    }

    for parser in (parse_queue_items, _parse_queue_items):
        row, = parser(response)
        assert row["contextUri"] == expected_context
        assert row["sourceIndex"] == 1
        value = media_item_payload("play_context_at", row)["value"]
        assert value["index"] == 1
        assert value.get("context_uri", "") == expected_context
        assert value.get("offset_uri") == (track["uri"] if has_offset else None)


def test_queue_parser_renders_artist_album_identity_and_artwork_aliases() -> None:
    queue = parse_queue_items(
        {
            "queue": [
                {
                    "title": "Nothing Else Matters",
                    "artist": "Scala & Kolacny Brothers",
                    "artist_name": "Fallback Artist",
                    "subtitle": "Fallback Subtitle",
                    "album": "Scala On The Rocks",
                    "album_name": "Fallback Album",
                    "id": "spotify:track:nothing-else",
                    "duration_ms": 388000,
                    "album_image_url": "https://example.test/album.jpg",
                    "image_url": "https://example.test/image.jpg",
                    "thumbnail_url": "https://example.test/thumb.jpg",
                }
            ]
        }
    )

    assert queue == [
        {
            "title": "Nothing Else Matters",
            "subtitle": "Scala & Kolacny Brothers",
            "artist": "Scala & Kolacny Brothers",
            "album": "Scala On The Rocks",
            "uri": "spotify:track:nothing-else",
            "imageUrl": "https://example.test/album.jpg",
            "tint": "#38bdf8",
            "contextUri": "",
            "index": None,
            "sourceIndex": 0,
            "duration_ms": 388000,
        }
    ]


def test_queue_parser_keeps_provider_artist_lists_and_album_aliases() -> None:
    queue = parse_queue_items({"queue": [
        {"title": "Duet", "artists": [" Lúcia ", "Sam"], "mediaAlbum": "The Sessions"},
        {"title": "Solo", "artistName": "Mila", "albumName": "First Session"},
    ]})
    assert [(item["artist"], item["album"]) for item in queue] == [
        ("Lúcia, Sam", "The Sessions"), ("Mila", "First Session"),
    ]


def test_queue_artwork_prefers_album_cover_and_skips_unusable_aliases() -> None:
    rows = parse_queue_items({"queue": [
        {"title": "First", "albumArtUrl": "https://example.test/cover.jpg",
         "image_url": "https://example.test/generic.jpg"},
        {"title": "Second", "album_image_url": {"name": "unavailable"},
         "image_url": " ", "mediaImageUrl": "https://example.test/alternate.jpg"},
        {"title": "Third", "album_image_url": {"url": "https://example.test/nested.jpg"}},
    ]})

    assert [row["imageUrl"] for row in rows] == [
        "https://example.test/cover.jpg",
        "https://example.test/alternate.jpg",
        "https://example.test/nested.jpg",
    ]


def test_queue_parser_keeps_title_only_rows_without_inventing_playback_targets() -> None:
    queue = parse_queue_items({"queue": [
        "Spoken introduction", "spotify:track:title-only", None, " ",
        {"display_title": "Track", "uri": "spotify:track:fixture"},
        {"track_name": "Encore"},
    ]})
    assert [(item["title"], item["sourceIndex"]) for item in queue] == [
        ("Spoken introduction", 0), ("spotify:track:title-only", 1), ("Track", 4), ("Encore", 5),
    ]
    assert media_item_payload("play_context_at", queue[0]) == {}
    assert media_item_payload("play_context_at", queue[1]) == {}
    assert media_item_payload("play_context_at", queue[2])["value"]["index"] == 4
    assert parse_queue_items({"queue": ["Placeholder"] * 4}) == []


def test_queue_rows_use_provider_identity_when_the_title_is_missing() -> None:
    queue = parse_queue_items({"queue": [
        {"title": " ", "name": "Encore", "uri": "spotify:track:encore"},
        {"uri": "spotify:track:untitled", "id": "provider-id"},
        {"id": "provider-only"},
        {"artist": "Artist"},
    ]})

    assert [item["title"] for item in queue] == [
        "Encore", "spotify:track:untitled", "provider-only", "",
    ]
    assert media_item_payload("play_context_at", queue[1])["value"]["index"] == 1
    assert media_item_payload("play_context_at", queue[2]) == {}


def test_queue_parser_accepts_nested_items_and_preserves_container_context() -> None:
    queue = parse_queue_items(
        {
            "queue": {
                "context": "ignored display context",
                "contextUri": "spotify:playlist:context-1",
                "items": [
                    {
                        "title": "Track One",
                        "artist_name": "Artist One",
                        "album_name": "Album One",
                        "uri": "spotify:track:1",
                        "image_url": "https://example.test/image.jpg",
                    },
                    {
                        "title": "Track Two",
                        "subtitle": "Artist Two",
                        "uri": "spotify:track:2",
                        "thumbnail_url": "https://example.test/thumb.jpg",
                        "context_uri": "spotify:album:item-context",
                    },
                ],
            }
        }
    )

    assert [item["title"] for item in queue] == ["Track One", "Track Two"]
    assert queue[0]["subtitle"] == "Artist One"
    assert queue[0]["album"] == "Album One"
    assert queue[0]["imageUrl"] == "https://example.test/image.jpg"
    assert queue[0]["contextUri"] == "spotify:playlist:context-1"
    assert queue[1]["subtitle"] == "Artist Two"
    assert queue[1]["imageUrl"] == "https://example.test/thumb.jpg"
    assert queue[1]["contextUri"] == "spotify:album:item-context"


def test_queue_parser_ignores_top_level_items_without_queue_container() -> None:
    assert parse_queue_items({"items": [{"title": "Recommendation", "artist": "Artist", "uri": "spotify:track:1"}]}) == []


def test_media_item_payload_allows_queue_item_without_context() -> None:
    payload = media_item_payload(
        "play_context_at",
        {"title": "Episode", "subtitle": "Podcast", "uri": "spotify:episode:episode-1"},
    )

    assert payload == {
        "value": {
            "uri": "spotify:episode:episode-1",
            "title": "Episode",
            "artist": "Podcast",
        },
        "play": True,
    }


def test_media_item_payload_accepts_qml_json_payload() -> None:
    payload = media_item_payload(
        "play_context_at",
        json.dumps({"title": "Episode", "subtitle": "Podcast", "uri": "spotify:episode:episode-1"}),
    )

    assert payload["value"]["uri"] == "spotify:episode:episode-1"
    assert "context_uri" not in payload["value"]


def test_media_item_payload_preserves_context_offset_when_supported() -> None:
    payload = media_item_payload(
        "play_context_at",
        {
            "title": "Track",
            "uri": "spotify:track:track-1",
            "contextUri": "spotify:show:show-1",
            "index": 2,
        },
    )

    assert payload["value"]["uri"] == "spotify:track:track-1"
    assert payload["value"]["context_uri"] == "spotify:show:show-1"
    assert payload["value"]["offset_uri"] == "spotify:track:track-1"
    assert payload["value"]["index"] == 2


def test_media_item_payload_skips_queue_item_without_uri() -> None:
    assert media_item_payload("play_context_at", {"title": "Missing URI"}) == {}


@pytest.mark.parametrize(
    ("payload", "expected_title"),
    [
        ({"playlists": [{"name": "Top Level", "uri": "spotify:playlist:1"}]}, "Top Level"),
        ({"items": [{"title": "Items", "id": "spotify:playlist:2"}]}, "Items"),
        ({"data": {"playlists": [{"display_title": "Data Playlists", "value": "spotify:playlist:3"}]}}, "Data Playlists"),
        ({"data": {"items": [{"name": "Data Items", "playlist_uri": "spotify:playlist:4"}]}}, "Data Items"),
        ({"result": {"playlists": [{"title": "Result Playlists", "uri": "spotify:playlist:5"}]}}, "Result Playlists"),
        ({"result": {"items": [{"name": "Result Items", "id": "spotify:playlist:6"}]}}, "Result Items"),
    ],
)
def test_playlist_parser_accepts_contract_container_shapes(payload: dict[str, object], expected_title: str) -> None:
    playlists = parse_playlist_items(payload)

    assert len(playlists) == 1
    assert playlists[0]["title"] == expected_title


def test_playlist_parser_accepts_aliases_and_ignores_unplayable_items() -> None:
    playlists = parse_playlist_items(
        {
            "playlists": [
                {
                    "display_title": "Alias Playlist",
                    "playlist_uri": "spotify:playlist:alias",
                    "id": "catalog-row-alias",
                    "owner_name": "Peter",
                    "imageUrl": "https://example.test/image-url.jpg",
                },
                {"name": "Missing URI"},
                {"uri": "spotify:playlist:missing-title"},
            ]
        }
    )

    assert [{key: value for key, value in item.items() if key != "rowKey"} for item in playlists] == [
        {
            "id": "catalog-row-alias",
            "title": "Alias Playlist",
            "subtitle": "Peter",
            "uri": "spotify:playlist:alias",
            "imageUrl": "https://example.test/image-url.jpg",
            "tint": "#8b5cf6",
        }
    ]


def test_playlist_parser_joins_names_and_skips_malformed_display_metadata() -> None:
    items = parse_playlist_items({"playlists": [
        {"name": [" Night ", "", "Mix"], "artists": ["Lucía", " Nora "],
         "uri": "spotify:playlist:night", "id": "catalog-night"},
        {"name": {"internal": "raw"}, "title": "Late Mix", "owner": {"internal": "raw"},
         "owner_name": ["Marc", "Nora"], "value": "spotify:playlist:late"},
        {"name": "Acoustic", "artists": ["Marc", 2], "subtitle": "Nora",
         "uri": "spotify:playlist:acoustic"},
        {"name": {"internal": "raw"}, "uri": "spotify:playlist:invalid"},
    ]})

    assert [(item["title"], item["subtitle"], item["uri"]) for item in items] == [
        ("Night, Mix", "Lucía, Nora", "spotify:playlist:night"),
        ("Late Mix", "Marc, Nora", "spotify:playlist:late"),
        ("Acoustic", "Nora", "spotify:playlist:acoustic"),
    ]
    assert items[0]["id"] == "catalog-night"


def test_empty_playlists_response_decodes_empty_state() -> None:
    assert parse_playlist_items({"playlists": []}) == []


def test_playlist_names_from_legacy_lists_are_playable() -> None:
    items = parse_playlist_items({"playlists": [
        " Friday Night ", " ", None, {"name": "Missing target"}, "Friday Night",
    ]})

    assert [item["title"] for item in items] == ["Friday Night", "Friday Night"]
    assert [media_item_payload("start_playlist", item)["value"] for item in items] == [
        "Friday Night", "Friday Night",
    ]
    assert items[0]["rowKey"] != items[1]["rowKey"]


def test_playlist_explicit_playable_aliases_take_precedence_over_catalog_id() -> None:
    items = parse_playlist_items({"playlists": [
        {"name": "Preferred URI", "uri": "spotify:playlist:uri", "value": "alternate", "id": "row-1"},
        {"name": "Preferred value", "uri": " ", "value": "spotify:playlist:value",
         "playlist_uri": "alternate", "id": "row-2"},
        {"name": "Fallback", "id": "provider-id"},
    ]})
    assert [item["uri"] for item in items] == ["spotify:playlist:uri", "spotify:playlist:value", "provider-id"]


def test_playlist_rows_keep_distinct_identity_when_sharing_one_playback_target():
    uri = "spotify:playlist:fixture"
    raw = [
        {"id": "unique-a", "name": "First", "uri": uri},
        {"id": "unique-b", "name": "Second", "uri": uri},
        {"id": "duplicated", "name": "Third", "uri": uri},
        {"id": "duplicated", "name": "Fourth", "uri": uri},
        {"name": "Repeated", "uri": uri},
        {"name": "Repeated", "uri": uri},
    ]
    items = parse_playlist_items({"playlists": raw})
    assert len({item["rowKey"] for item in items}) == len(raw)
    assert [item.get("id") for item in items] == [row.get("id") for row in raw]
    assert [item["rowKey"] for item in items] == [
        item["rowKey"] for item in parse_playlist_items({"playlists": raw})
    ]
    reordered = parse_playlist_items({"playlists": list(reversed(raw))})
    by_title = {item["title"]: item["rowKey"] for item in reordered if item.get("id")}
    assert all(by_title[item["title"]] == item["rowKey"] for item in items if item.get("id"))
    assert all(media_item_payload("start_playlist", item) == {
        "value": uri, "uri": uri, "context_uri": uri,
    } for item in items)


def test_playlist_parser_limits_to_100_items() -> None:
    playlists = parse_playlist_items(
        {
            "data": {
                "items": [
                    {
                        "name": f"Playlist {index}",
                        "id": f"spotify:playlist:{index}",
                        "owner": "Peter",
                        "entity_picture": f"https://example.test/{index}.jpg",
                    }
                    for index in range(120)
                ]
            }
        }
    )

    assert len(playlists) == 100
    assert {key: value for key, value in playlists[0].items() if key != "rowKey"} == {
        "id": "spotify:playlist:0",
        "title": "Playlist 0",
        "subtitle": "Peter",
        "uri": "spotify:playlist:0",
        "imageUrl": "https://example.test/0.jpg",
        "tint": "#8b5cf6",
    }
    assert playlists[-1]["title"] == "Playlist 99"


def test_queue_parser_limits_to_100_items_and_accepts_nullable_fields() -> None:
    queue = parse_queue_items({"queue": [{"title": f"Track {index}"} for index in range(120)]})

    assert len(queue) == 100
    assert queue[0]["title"] == "Track 0"
    assert queue[-1]["title"] == "Track 99"


def test_queue_parser_keeps_first_playable_provider_repeat_without_an_explicit_position() -> None:
    queue = parse_queue_items(
        {
            "queue": [
                {
                    "title": "Mind Games",
                    "artist": "HAEVN",
                    "uri": "spotify:track:mind-games",
                    "image_url": "https://example.test/mind-games.jpg",
                }
                for _ in range(5)
            ]
        }
    )

    assert len(queue) == 1
    assert queue[0]["sourceIndex"] == 0 and queue[0]["index"] is None
    assert media_item_payload("play_context_at", queue[0])["value"]["index"] == 0


def test_queue_parser_compacts_adjacent_duplicates_and_keeps_later_repeats() -> None:
    queue = parse_queue_items(
        {
            "queue": [
                {"title": "Track One", "artist": "Artist", "uri": "spotify:track:1", "index": 4},
                {"title": "Track One", "artist": "Artist", "uri": "spotify:track:1", "index": 4},
                {"title": "Track Two", "artist": "Artist", "uri": "spotify:track:2", "index": 5},
                {"title": "Track One", "artist": "Artist", "uri": "spotify:track:1", "index": 6},
            ]
        }
    )

    assert [item["title"] for item in queue] == ["Track One", "Track Two", "Track One"]
    assert [item["index"] for item in queue] == [4, 5, 6]


def test_queue_compacts_alternate_artwork_without_losing_playback_positions():
    track = {"title": "Repeat", "uri": "spotify:track:fixture", "index": 4}
    artwork = "https://example.test/first.jpg"
    later_artwork = "https://example.test/second.jpg"
    rows = parse_queue_items({"queue": [
        track, {**track, "image_url": artwork}, {**track, "image_url": later_artwork},
        {**track, "index": 5, "image_url": later_artwork},
        {"title": "Another", "uri": "spotify:track:another", "index": 6},
        {**track, "index": 7},
    ]})

    assert [row["imageUrl"] for row in rows] == [artwork, later_artwork, "", ""]
    assert [row["sourceIndex"] for row in rows] == [0, 3, 4, 5]
    assert [media_item_payload("play_context_at", row)["value"]["index"] for row in rows] == [4, 5, 6, 7]


def test_queue_parser_keeps_consecutive_repeats_with_distinct_positions():
    track = {"title": "Repeat", "uri": "spotify:track:fixture"}
    queue = parse_queue_items({"queue": [{**track, "index": index} for index in (4, 5, 6)]})
    assert [item["index"] for item in queue] == [4, 5, 6]
    same_position = parse_queue_items({"queue": [{**track, "index": 4}] * 5})
    assert [item["index"] for item in same_position] == [4]


def test_queue_play_uses_the_original_source_index_after_compaction():
    first = {"title": "First", "uri": "spotify:track:first"}
    middle = {"title": "Middle", "uri": "spotify:track:middle"}
    rows = parse_queue_items({"queue": [first, first, middle, first]})
    assert [row["sourceIndex"] for row in rows] == [0, 2, 3]
    assert media_item_payload("play_context_at", rows[-1])["value"]["index"] == 3
    assert media_item_payload("play_context_at", {**rows[-1], "index": 20})["value"]["index"] == 20


def test_queue_parser_recognizes_repeated_placeholders_with_different_artwork():
    queue = parse_queue_items({"queue": [
        {"title": "Repeat", "artist": "Artist", "uri": "", "id": f"provider-row-{index}",
         "image_url": f"https://example.test/{index}.jpg"}
        for index in range(4)
    ]})
    assert queue == []
    short = parse_queue_items({"queue": [{"title": "Repeat", "artist": "Artist"}] * 2})
    assert [item["title"] for item in short] == ["Repeat", "Repeat"]


@pytest.mark.parametrize("variant", [
    {"duration_ms": 120001},
    {"uri": "spotify:track:abc"},
    {"context_uri": "spotify:playlist:another"},
])
def test_queue_parser_keeps_adjacent_rows_with_distinct_provider_identity(variant):
    original = {"title": "Same title", "uri": "spotify:track:AbC", "duration_ms": 120000}
    rows = parse_queue_items({"queue": [original, {**original, **variant}]})
    assert [row["sourceIndex"] for row in rows] == [0, 1]
    assert media_item_payload("play_context_at", rows[1])["value"]["index"] == 1


@pytest.mark.parametrize("kind", ["queue", "playlists"])
def test_compact_media_list_publishes_artwork_sources_without_prefetch(tmp_path, kind):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(release_profile="pi-zero-2w-arm64"))
    backend = DJConnectBackend(path)
    submit = backend._executor.submit = Mock()
    backend.client.command = Mock(return_value={kind: [{"title": "Track", "uri": "fixture:track",
                                                        "imageUrl": "https://fixture.invalid/art.jpg"}]})
    ready = Mock()
    backend._mediaListReady.connect(ready)

    getattr(backend, f"_load_{kind}_worker")()

    ready.assert_called_once()
    published_kind, items, ticket = ready.call_args.args
    assert published_kind == kind and items[0]["imageUrl"] == "https://fixture.invalid/art.jpg"
    assert ticket == backend._private_read_context()
    submit.assert_not_called()
    assert not backend._media_artwork_cache_in_flight


def test_prepare_media_artwork_caches_urls_before_qml_render(monkeypatch) -> None:
    items = [{"title": "Track", "imageUrl": "https://example.test/art.jpg"}]

    monkeypatch.setattr("djconnect_pi.app.cached_image_url", lambda url: f"file:///cache/{url.rsplit('/', 1)[-1]}")

    assert prepare_media_artwork(items) is items
    assert items[0]["imageUrl"] == "file:///cache/art.jpg"


def test_backend_set_ha_url_persists_value(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)

    backend.setHaUrl(" http://homeassistant.local:8123 ")
    reloaded = DJConnectBackend(config_path)

    assert backend.haUrl == "http://homeassistant.local:8123"
    assert reloaded.haUrl == "http://homeassistant.local:8123"


def test_backend_persists_screen_timeout_and_update_channel(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)

    backend.setScreenTimeoutSeconds(120)
    backend.setReturnToNowSeconds(0)
    backend.setUpdateChannel("beta")
    reloaded = DJConnectBackend(config_path)

    assert backend.screenTimeoutSeconds == 120
    assert backend.returnToNowSeconds == 0
    assert backend.updateChannel == "beta"
    assert reloaded.screenTimeoutSeconds == 120
    assert reloaded.returnToNowSeconds == 0
    assert reloaded.updateChannel == "beta"


def test_backend_clamps_return_to_now_timeout(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.setReturnToNowSeconds(999)

    assert backend.returnToNowSeconds == 60


def test_backend_persists_screen_brightness(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)

    backend.setScreenBrightnessPercent(42)
    reloaded = DJConnectBackend(config_path)

    assert backend.screenBrightnessPercent == 42
    assert reloaded.screenBrightnessPercent == 42


def test_backend_clamps_screen_brightness(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.setScreenBrightnessPercent(0)
    assert backend.screenBrightnessPercent == 10

    backend.setScreenBrightnessPercent(150)
    assert backend.screenBrightnessPercent == 100


def test_backend_persists_reduce_motion_and_applies_reload(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    backend = DJConnectBackend(config_path)
    try:
        assert not backend.reduceMotion
        backend.setReduceMotion(True)
        settings = load_config(config_path)
        assert backend.reduceMotion and settings.reduce_motion

        settings.reduce_motion = False
        save_config(config_path, settings)
        backend._sync_config_from_disk()
        assert not backend.reduceMotion
    finally:
        backend.shutdown()


def test_backend_persists_language_and_translates(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    with patch("djconnect_pi.config.locale.getlocale", return_value=("nl_NL", "UTF-8")):
        backend = DJConnectBackend(config_path)

    assert backend.t("setup") == "Instellingen"
    assert backend.translationVersion == 0
    backend.setLanguage("en")
    reloaded = DJConnectBackend(config_path)

    assert backend.language == "en"
    assert backend.translationVersion == 1
    assert backend.t("setup") == "Setup"
    assert reloaded.language == "en"


def test_backend_accepts_supported_language_and_rejects_unknown_language(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.setLanguage("de")
    assert backend.language == "de"

    backend.setLanguage("it")
    assert backend.language == "en"


def test_backend_language_choice_follows_system_until_explicitly_overridden(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    with patch("djconnect_pi.config.locale.getlocale", return_value=("nl_NL", "UTF-8")) as system_locale:
        backend = DJConnectBackend(config_path)
        assert backend.languageFollowsSystem and backend.language == "nl"
        backend.setLanguage("nl")
        assert not backend.languageFollowsSystem and backend.translationVersion == 0

        system_locale.return_value = ("de_DE", "UTF-8")
        backend._sync_config_from_disk()
        assert backend.language == "nl"
        backend.setLanguage("system")
        assert backend.languageFollowsSystem and backend.language == "de"
        assert backend.translationVersion == 1

        displayed_titles = []
        backend.titleChanged.connect(lambda: displayed_titles.append(backend.title))
        system_locale.return_value = ("fr_FR", "UTF-8")
        backend._sync_config_from_disk()
        assert backend.languageFollowsSystem and backend.language == "fr"
        assert backend.translationVersion == 2
        assert displayed_titles == [backend.t("nothing_playing")]
        cfg = load_config(config_path)
        cfg.language_follows_system = False
        save_config(config_path, cfg)
        backend._sync_config_from_disk()
        assert not backend.languageFollowsSystem and backend.language == "fr"
        assert backend.translationVersion == 2


@pytest.mark.parametrize("legacy_flag", [None, False, "true", 1])
def test_older_language_selection_is_preserved_without_explicit_system_mode(tmp_path: Path, legacy_flag) -> None:
    path = tmp_path / "config.json"
    old = {"device_id": "djconnect-raspberry-pi-test", "language": "es"}
    if legacy_flag is not None:
        old["language_follows_system"] = legacy_flag
    path.write_text(json.dumps(old))
    with patch("djconnect_pi.config.locale.getlocale", return_value=("fr_FR", "UTF-8")):
        cfg = load_config(path)
    assert cfg.language == "es" and not cfg.language_follows_system
    assert json.loads(path.read_text()) == old


def test_backend_quit_app_requests_qcoreapplication_quit(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    app = Mock()

    with patch("djconnect_pi.app.QCoreApplication.instance", return_value=app):
        backend.quitApp()

    app.quit.assert_called_once_with()


def test_backend_rejects_unknown_update_channel(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.setUpdateChannel("nightly")

    assert backend.updateChannel == "stable"


def test_backend_demo_mode_is_local_only(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[tuple[str, dict[str, object]]] = []
    backend.command = lambda command, **payload: calls.append((command, payload))  # type: ignore[method-assign]

    assert backend.queueItems == []
    assert backend.playlistItems == []

    backend.enterDemoMode()
    backend.togglePlay()
    backend.next()
    backend.setVolume(33)
    backend.toggleShuffle()
    backend.cycleRepeat()

    assert backend.demoMode is True
    assert backend.title == "Sweet Disposition"
    backend.openTrackInsight()
    assert backend.trackInsightTitle == "Sweet Disposition" and backend.trackInsightText
    backend.playMediaItem("play_context_at", backend.queueItems[2]["uri"])
    assert backend.toastText == backend.t("media_track_starting") and backend.toastIcon == "play"
    assert backend.title == backend.trackInsightTitle == "Electric Feel"
    assert backend.trackInsightText
    assert backend.askDjMessages and backend.musicDiscoveryItems
    assert backend.musicDnaEnabled and backend.musicDnaSections
    demo_profile = (backend.musicDnaSummary, backend.musicDnaSections, backend.musicDiscoveryItems)
    backend.client.music_dna_clear = Mock()
    backend.clearMusicDna(backend.musicDnaContextRevision)
    backend.client.music_dna_clear.assert_not_called()
    assert backend.musicDnaEnabled
    assert (backend.musicDnaSummary, backend.musicDnaSections, backend.musicDiscoveryItems) == demo_profile
    assert backend.volume == 33
    assert [item["title"] for item in backend.queueItems] == ["Midnight City", "Sweet Disposition", "Electric Feel"]
    assert [item["title"] for item in backend.playlistItems] == ["Friday Night", "Dinner Vibes", "DJConnect"]
    backend.playMediaItem("start_playlist", backend.playlistItems[1]["uri"])
    assert backend.toastText == backend.t("media_playlist_starting") and backend.toastIcon == "play"
    assert backend.title == "Sweet Disposition"
    backend.playMusicDiscoveryItem(backend.musicDiscoveryItems[2]["payload"])
    assert backend.title == "Electric Feel"
    backend._tick_demo_playback()
    assert backend.playback.position_seconds == 1
    assert calls == []

    backend.exitDemoMode()
    assert backend.demoMode is False
    assert not backend.askDjMessages and not backend.musicDiscoveryItems
    assert not backend.musicDnaEnabled and not backend.trackInsightText


@pytest.mark.parametrize("manual", [True, False])
def test_for_you_avatar_requests_once_per_visit_and_back_cancels_the_queued_request(tmp_path: Path, manual):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
        explicit_profile_id="original", active_profile_type="personal", active_profile_privacy_mode="private",
    ))
    backend = DJConnectBackend(path)
    backend._question_executor.submit = Mock()
    owner = backend.djSession
    owner._loaded = True
    owner._view_active = True
    owner._caps = {
        "capabilities": {"session_start_actions": True, "session_first_play_surprise_mix": True,
                         "session_for_you_manual_open": manual},
        "contract_versions": {"session_start_actions": 2, "session_first_play_surprise_mix": 3,
                              "session_for_you_manual_open": 1},
    }
    owner._session = {"session_id": "session", "runtime_state": "active", "mood_revision": 5,
                      "broadcast": {"session": {"session_id": "session"}}}
    wire = {
        "schema_version": 1, "session_id": "session", "offer_id": "old-offer",
        "mood_revision": 5, "title": "For you", "visible": True, "state": "unavailable", "options": [],
        "conversation_context": {"session_id": "session", "thread_id": "owned"},
        "refresh_request": {"prompt": "Refresh original offer", "automatic": False},
    }
    transport = owner.transport
    transport.active = Mock(return_value={"success": True, "session": owner._session, "for_you": wire})
    spy = Mock(return_value={"success": True, "for_you": wire})
    if manual:
        transport.open_for_you = spy
    else:
        transport.for_you_action = spy

    assert owner.forYouAvailable and not owner.forYouDetailOpen and not owner.forYouOffer
    assert owner.openForYou() and not owner.openForYou()
    owner.closeForYou()
    backend._question_executor.submit.call_args.args[0]()
    spy.assert_not_called()
    transport.active.assert_not_called()

    assert owner.openForYou() and owner.forYouLoading
    backend._question_executor.submit.call_args.args[0]()
    assert owner.forYouOffer["offer_id"] == "old-offer" and not owner.forYouLoading
    assert owner.forYouOffer["can_refresh"]
    spy.assert_called_once()
    if not manual:
        assert spy.call_args.kwargs["text"] == wire["refresh_request"]["prompt"]
        assert spy.call_args.kwargs["context"] == wire["conversation_context"]
    owner._session = {**owner._session, "mood_revision": 6}
    owner.changed.emit()
    assert not owner.forYouOffer["can_refresh"]
    owner.closeForYou()
    assert not owner.forYouOffer
    spy.assert_called_once()


def test_backend_wakes_screen_for_previous_next(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    wakes: list[bool] = []
    calls: list[tuple[str, dict[str, object]]] = []
    backend.wakeScreenRequested.connect(lambda: wakes.append(True))
    backend.command = lambda command, **payload: calls.append((command, payload))  # type: ignore[method-assign]

    backend.previous()
    backend.next()

    assert len(wakes) == 2
    assert calls == [("previous", {}), ("next", {})]


@pytest.mark.parametrize("stage", ["queued", "reply", "delivery", "current_background"])
def test_playback_command_keeps_its_original_scope(tmp_path: Path, monkeypatch, stage):
    app = ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture",
        active_profile_id="original", music_backend="spotify_direct",
    ))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend.playback = Playback(title="Before command", uri="fixture:before")

    def replace_profile():
        backend.cfg.active_profile_id = "replacement"
        backend.playback = Playback(title="Replacement track", uri="fixture:replacement")

    def reply(*_args, **_kwargs):
        if stage == "reply":
            replace_profile()
        response = Mock(status_code=200, content=b"reply", history=[])
        response.json.return_value = {"success": True, "profile_id": "original", "playback": {
            "title": "After command", "uri": "fixture:after",
        }}
        return response

    post = Mock(side_effect=reply)
    monkeypatch.setattr(backend.client, "_try_websocket", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    if stage == "current_background":
        backend._application_foreground = False
    backend.next()
    if stage == "queued":
        replace_profile()
    worker = Thread(target=backend._executor.submit.call_args.args[0])
    worker.start()
    worker.join(timeout=3)
    assert not worker.is_alive()
    if stage == "delivery":
        replace_profile()
    app.processEvents()

    assert post.call_count == int(stage != "queued")
    if stage == "current_background":
        assert post.call_args.kwargs["json"]["command"] == "next"
        assert backend.title == "After command"
    else:
        assert backend.cfg.active_profile_id == "replacement"
        assert backend.title == "Replacement track"


@pytest.mark.parametrize("reset_times_out", [False, True])
def test_backend_wake_display_resets_x11_dpms(tmp_path: Path, monkeypatch, reset_times_out: bool) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    commands: list[list[str]] = []
    wake_time = 100.0

    def fake_run(command, *, timeout, **kwargs):
        assert 0 < timeout <= 1
        commands.append(command)
        if reset_times_out and len(commands) == 1:
            raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(time, "monotonic", lambda: wake_time)
    monkeypatch.setattr(subprocess, "run", fake_run)

    backend.wakeDisplay()
    backend.wakeDisplay()

    assert commands == [
        ["xset", "s", "reset"],
        ["xset", "dpms", "force", "on"],
    ]


def test_demo_favorites_follow_the_track_and_never_call_home_assistant(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    command = Mock()
    monkeypatch.setattr(backend.client, "command", command)
    backend.enterDemoMode()
    backend.saveCurrentTrack()
    assert backend.favoriteAvailable and backend.currentTrackFavorite
    backend.next()
    assert not backend.currentTrackFavorite
    backend.previous()
    assert backend.currentTrackFavorite
    backend.removeCurrentTrackFavorite()
    assert not backend.currentTrackFavorite
    backend.saveCurrentTrack()
    backend.exitDemoMode()
    backend.enterDemoMode()
    assert not backend.currentTrackFavorite
    command.assert_not_called()
    backend.shutdown()


def test_backend_favorite_state_requires_capability_and_track_uri(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.cfg.music_backend_capabilities = {"supports_favorites": True}

    assert backend.favoriteAvailable is False

    backend._apply_playback(Playback(title="Track", artist="Artist", uri="backend:track:1", is_favorite=True))

    assert backend.favoriteAvailable is True
    assert backend.currentTrackFavorite is True

    backend._apply_playback(Playback(title="Other", artist="Artist", uri="backend:track:2"))

    assert backend.favoriteAvailable is True
    assert backend.currentTrackFavorite is False


def test_backend_save_current_track_uses_existing_command_route_and_busy_state(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.cfg.music_backend_capabilities = {"supports_favorites": True}
    backend.playback = Playback(title="Track", artist="Artist", uri="backend:track:1")
    calls: list[tuple[str, dict[str, object]]] = []
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]
    backend._run = lambda label, worker, done=None: (worker(), done and done())  # type: ignore[method-assign]

    def fake_command(command: str, **payload: object) -> dict[str, object]:
        calls.append((command, payload))
        assert backend.favoriteBusy is True
        return {
            "success": True,
            "playback": {"title": "Track", "artist": "Artist", "uri": "backend:track:1", "is_liked": True},
        }

    backend.client.command = fake_command  # type: ignore[method-assign]

    backend.saveCurrentTrack()

    assert calls == [("save_current_track", {"scope_current": ANY})]
    assert backend.favoriteBusy is False
    assert backend.currentTrackFavorite is True


@pytest.mark.parametrize("stage", ["queued", "reply", "different_receipt"])
def test_save_favorite_does_not_replace_or_dispatch_for_a_changed_track(tmp_path: Path, monkeypatch, stage):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
        music_backend="spotify_direct", music_backend_capabilities={"supports_favorites": True},
    ))
    backend = DJConnectBackend(path)
    backend._sync_config_from_disk = Mock()
    backend._executor.submit = Mock()
    backend.playback = Playback(title="Original track", uri="spotify:track:original")
    replacement = Playback(title="Replacement track", uri="spotify:track:replacement")

    def reply(*_args, **_kwargs):
        if stage == "reply":
            backend.cfg.active_profile_id = "replacement"
            backend.playback = replacement
        playback = replacement if stage == "different_receipt" else backend_result
        response = Mock(status_code=200, content=b"reply", history=[])
        response.json.return_value = {"success": True, "profile_id": "original", "playback": {
            "title": playback.title, "uri": playback.uri, "favorite_status": True,
        }}
        return response

    backend_result = backend.playback
    post = Mock(side_effect=reply)
    monkeypatch.setattr(backend.client, "_try_websocket", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    backend.saveCurrentTrack()
    if stage == "queued":
        backend.playback = replacement
    backend._executor.submit.call_args.args[0]()

    assert post.call_count == int(stage != "queued")
    assert backend.title == ("Original track" if stage == "different_receipt" else "Replacement track")
    if stage == "reply":
        assert backend.cfg.active_profile_id == "replacement"
    assert not backend.favoriteBusy and not backend.currentTrackFavorite
    assert backend.toastText != backend.t("favorite_saved")


@pytest.mark.parametrize("observed_uri", ["spotify:track:current", "spotify:track:other"])
def test_backend_removes_only_the_current_observed_favorite(tmp_path: Path, monkeypatch, observed_uri) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token-1"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_capabilities = {"supports_favorites": True}
    backend.playback = Playback(title="Fixture", uri="spotify:track:current", is_favorite=True)
    monkeypatch.setattr(backend, "_sync_config_from_disk", lambda: None)
    monkeypatch.setattr(backend, "_run", lambda _, worker, done: (worker(), done()))
    status = {"success": True, "music_backend": "spotify_direct",
              "music_backend_capabilities": {"supports_favorites": True},
              "playback": {"uri": observed_uri, "favorite_status": True, "is_liked": True}}
    accepted = {"success": True, "playback": {"uri": observed_uri, "favorite_status": False, "is_liked": False}}
    command = Mock(side_effect=[status, accepted])
    monkeypatch.setattr(backend.client, "command", command)

    backend.removeCurrentTrackFavorite()

    assert not backend.favoriteBusy and backend.title == "Fixture"
    if observed_uri == backend.playback.uri:
        assert [entry.args for entry in command.call_args_list] == [("status",), ("set_current_track_favorite",)]
        assert command.call_args.kwargs == {"value": False, "scope_current": ANY}
        assert not backend.currentTrackFavorite and backend.toastText == backend.t("favorite_removed")
    else:
        command.assert_called_once_with("status", scope_current=ANY)
        assert backend.currentTrackFavorite


def test_backend_requests_temporary_wake_for_backend_track_change(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    wakes: list[tuple[int, bool]] = []
    backend.temporaryWakeRequested.connect(lambda seconds, navigate: wakes.append((seconds, navigate)))

    backend._apply_playback(Playback(title="New Track", artist="Artist", image_url="https://example.test/art.jpg"))

    assert wakes == [(10, True)]


def test_backend_track_change_signal_ignores_artwork_metadata_and_resume(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    changes = []
    backend.playbackTrackChanged.connect(lambda: changes.append(backend.title))

    backend._apply_playback(Playback(title="First", artist="Artist", is_playing=True))
    backend._apply_playback(Playback(title="First", artist="Artist", uri="backend:track:1"))
    backend._apply_playback(Playback(title="First remastered", artist="Artist", uri="backend:track:1",
                                     image_url="https://example.test/art.jpg", is_playing=True))
    backend._apply_playback(Playback(title="Second", artist="Artist", uri="backend:track:2", is_playing=True))

    assert changes == ["First", "Second"]


def test_backend_requests_temporary_wake_when_playback_resumes(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback = Playback(title="Same Track", artist="Artist", is_playing=False)
    wakes: list[tuple[int, bool]] = []
    backend.temporaryWakeRequested.connect(lambda seconds, navigate: wakes.append((seconds, navigate)))

    backend._apply_playback(Playback(title="Same Track", artist="Artist", is_playing=True))
    backend._apply_playback(Playback(title="Same Track", artist="Artist", is_playing=False))

    assert wakes == [(10, True)]


def test_backend_demo_mode_preserves_pairing_and_reloads_after_exit(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="owner"))
    backend = DJConnectBackend(config_path)
    backend._run = Mock()
    backend.client.command = Mock()
    backend._apply_ask_dj_data({"success": True, "messages": [{"id": "live", "role": "assistant", "text": "Live history"}]})
    previous_scope = backend._private_read_context()

    assert backend.enterDemoMode()
    assert backend.demoMode and backend.paired and backend.title == "Midnight City"
    assert all(row.get("id") != "live" for row in backend.askDjMessages)
    response_path = tmp_path / "response.json"
    backend.cfg.dj_response_file = str(response_path)
    response_path.write_text('{"text": "Live DJ response"}', encoding="utf-8")
    backend._poll_dj_response_event()
    assert not backend.djResponseVisible and not response_path.exists()
    backend.togglePlay()
    backend.next()
    backend.djSession.start("chill")
    backend.pollSharedSettings()
    backend.refresh()
    backend._refresh_worker()
    backend.client.command.assert_not_called()
    backend._run.assert_not_called()
    assert backend.djSession.state["session_id"] == "demo-session"

    backend.exitDemoMode()
    assert not backend.demoMode and backend.paired and backend.title == backend.t("nothing_playing")
    assert backend.cfg.device_token == load_config(config_path).device_token == "fixture"
    assert not backend.askDjMessages and not backend.djSession.state["session_id"]
    assert backend.statusRefreshing and backend._run.call_count == 1
    assert not backend._apply_ask_dj_data(backend._profile_read_result({"success": True}, previous_scope))
    backend.shutdown()


def test_backend_pairing_exits_demo_mode(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[tuple[str, object]] = []
    backend._run = lambda label, worker: calls.append((label, worker))  # type: ignore[method-assign]

    backend.enterDemoMode()
    backend.pair("ABCDEF")

    assert backend.demoMode is False
    assert calls and calls[0][0] == backend.t("pairing")


def test_backend_reset_pairing_exits_demo_and_clears_token(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.playback = Playback(title="Old track", output_device="Old output")

    backend.resetPairing()
    assert not backend.playback.title and not backend.playback.output_device
    backend.enterDemoMode()
    backend.resetPairing()

    assert backend.demoMode is False
    assert backend.paired is False
    assert backend.cfg.device_token == ""
    assert backend.statusText == backend.t("ready_to_pair")


def test_backend_displays_local_dj_response_event_file(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    event_file = tmp_path / "dj-response.json"
    backend.cfg.dj_response_file = str(event_file)
    event_file.write_text(json.dumps({"text": "Hallo vanaf HA"}), encoding="utf-8")
    wakes: list[tuple[int, bool]] = []
    backend.temporaryWakeRequested.connect(lambda seconds, navigate: wakes.append((seconds, navigate)))

    backend._poll_local_events()

    assert backend.djResponseVisible is True
    assert backend.djResponseText == "Hallo vanaf HA"
    assert backend.toastVisible is False
    assert wakes == [(20, False)]
    assert not event_file.exists()


@pytest.mark.parametrize("event_format", ("envelope", "list", "single", "invalid"))
def test_backend_executes_local_command_event_file(tmp_path: Path, event_format: str) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    event_file = tmp_path / "command-event.json"
    backend.cfg.command_event_file = str(event_file)
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    calls: list[tuple[str, dict[str, object]]] = []
    backend.command = lambda command, **payload: calls.append((command, payload))  # type: ignore[method-assign]
    event = {"command": "next", "payload": {"command": "next", "client_type": "raspberry_pi"}}
    data = {"envelope": {"events": [event]}, "list": [event], "single": event, "invalid": None}[event_format]
    event_file.write_text(json.dumps(data), encoding="utf-8")

    with command_event_lock(event_file, blocking=True):
        backend._poll_local_events()
        assert calls == []
        assert event_file.is_file()
    backend._poll_local_events()

    assert calls == ([] if event_format == "invalid" else [("next", {})])
    assert not event_file.exists()


@pytest.mark.parametrize("nested", (False, True))
def test_backend_plays_portal_queue_event_with_original_context(tmp_path: Path, nested: bool) -> None:
    ensure_app()
    event_file = tmp_path / "command-event.json"
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture-token", command_event_file=str(event_file)))
    backend = DJConnectBackend(config_path)
    backend._executor.submit = Mock()
    backend.client.command = Mock(return_value={"success": True})
    track = {
        "uri": "spotify:track:fixture",
        "title": "Fixture track",
        "artist": "Fixture artist",
        "index": 14,
        "context_uri": "spotify:playlist:fixture",
        "offset_uri": "spotify:track:fixture",
    }
    payload = {"value": track, "play": True} if nested else track
    event_file.write_text(json.dumps({
        "events": [{"command": "play_context_at", "payload": payload}],
    }), encoding="utf-8")

    try:
        backend._poll_command_event()
        backend._executor.submit.assert_called_once()
        backend._executor.submit.call_args.args[0]()
        backend.client.command.assert_called_once()

        assert backend.client.command.call_args.args == ("play_context_at",)
        assert backend.client.command.call_args.kwargs["value"] == track
        assert backend.client.command.call_args.kwargs["play"] is True
        assert not event_file.exists()
    finally:
        backend.shutdown()


@pytest.mark.parametrize(("provider", "value", "portal", "wire"), [
    ("music_assistant", 1, True, 0.01),
    ("music_assistant", 60, True, 0.60),
    ("spotify_direct", 1, True, 1),
    ("spotify_direct", 0, True, 0),
    ("music_assistant", True, True, None),
    ("music_assistant", 61, True, None),
    ("music_assistant", 0.5, True, None),
    ("", 1, True, None),
    ("music_assistant", 0.37, False, 0.37),
])
def test_backend_encodes_portal_volume_percent_for_the_provider(tmp_path: Path, provider, value, portal, wire) -> None:
    ensure_app()
    event_file = tmp_path / "command-event.json"
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture-token", music_backend=provider,
                                    command_event_file=str(event_file)))
    daemon = ClientAPIDaemon(config_path)
    state = SimpleNamespace(cfg=daemon.cfg, command_handler=daemon._command)
    handler = SimpleNamespace(server=SimpleNamespace(state=state))
    backend = DJConnectBackend(config_path)
    backend._executor.submit = Mock()
    backend.client.command = Mock(return_value={"success": False})

    try:
        if portal:
            result = ClientAPIHandler._portal_command(handler, "set_volume", {"value": value})
        else:
            result = daemon._command("set_volume", {"value": value})
        if portal and (type(value) is not int or not 0 <= value <= 60):
            assert result["error"] == "invalid_volume"
            assert not event_file.exists()
            return

        assert result["queued"] is True
        backend._poll_command_event()
        backend._executor.submit.assert_called_once()
        backend._executor.submit.call_args.args[0]()
        if wire is None:
            backend.client.command.assert_not_called()
        else:
            backend.client.command.assert_called_once()
            sent = backend.client.command.call_args.kwargs
            assert backend.client.command.call_args.args == ("set_volume",)
            assert "volume_percent" not in sent
            assert type(sent["value"]) is type(wire) and sent["value"] == wire
    finally:
        backend.shutdown()


@pytest.mark.parametrize(("output_key", "device", "sent"), [
    ("id:speaker-1", {"id": "speaker-1", "active": True}, True),
    ("id:speaker-1", {"id": "speaker-2", "active": True}, False),
    ("id:speaker-1", {"id": "speaker-1", "active": False}, False),
    ("id:speaker-1", {"id": "speaker-1", "active": True, "cached": True}, False),
    ("name:Living room", {}, True),
    ("name:Living room", {"id": "speaker-1", "active": True}, False),
    ("id:", {}, False),
    (None, {}, False),
])
def test_portal_volume_checks_the_current_output_before_dispatch(tmp_path: Path, output_key, device, sent) -> None:
    ensure_app()
    event_file = tmp_path / "command-event.json"
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture-token", music_backend="music_assistant",
                                    command_event_file=str(event_file)))
    daemon = ClientAPIDaemon(config_path)
    state = SimpleNamespace(cfg=daemon.cfg, command_handler=daemon._command)
    handler = SimpleNamespace(server=SimpleNamespace(state=state))
    backend = DJConnectBackend(config_path)
    backend._executor.submit = Mock()
    backend.client.command = Mock(side_effect=[
        {"success": True, "playback": {"device": device, "output_device": "Living room"}},
        {"success": True},
    ])

    try:
        result = ClientAPIHandler._portal_command(handler, "set_volume", {"value": 1, "output_key": output_key})
        if output_key in (None, "id:"):
            assert result["error"] == "invalid_volume"
            assert not event_file.exists()
            return

        assert result["queued"] is True
        backend._poll_command_event()
        backend._executor.submit.assert_called_once()
        backend._executor.submit.call_args.args[0]()
        commands = backend.client.command.call_args_list
        assert [call.args[0] for call in commands] == (["status", "set_volume"] if sent else ["status"])
        if sent:
            assert commands[-1].kwargs["value"] == 0.01
            assert "volume_output_key" not in commands[-1].kwargs
    finally:
        backend.shutdown()


def test_backend_debug_screen_event_emits_qml_signal(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    event_file = tmp_path / "command-event.json"
    backend.cfg.command_event_file = str(event_file)
    screens: list[str] = []
    calls: list[tuple[str, dict[str, object]]] = []
    backend.debugScreenRequested.connect(lambda screen: screens.append(screen))
    backend.command = lambda command, **payload: calls.append((command, payload))  # type: ignore[method-assign]
    event_file.write_text(
        json.dumps({"events": [{"command": "debug_show_screen", "payload": {"screen": "settings"}}]}),
        encoding="utf-8",
    )

    backend._poll_local_events()

    assert screens == ["settings"]
    assert calls == []
    assert not event_file.exists()


def test_backend_wakes_screen_for_previous_next_command_events(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    event_file = tmp_path / "command-event.json"
    backend.cfg.command_event_file = str(event_file)
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    wakes: list[bool] = []
    backend.wakeScreenRequested.connect(lambda: wakes.append(True))
    backend.command = lambda command, **payload: None  # type: ignore[method-assign]
    event_file.write_text(
        json.dumps({"events": [{"command": "previous", "payload": {}}, {"command": "next", "payload": {}}]}),
        encoding="utf-8",
    )

    backend._poll_local_events()

    assert len(wakes) == 2


def test_backend_toast_can_be_shown_and_hidden(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend.showToast("Opgeslagen")

    assert backend.toastVisible is True
    assert backend.toastText == "Opgeslagen"
    assert backend.toastIcon == "music"

    backend.showToastForContext("Wachtrij", "queue")

    assert backend.toastVisible is True
    assert backend.toastText == "Wachtrij"
    assert backend.toastIcon == "queue"

    backend.hideToast()

    assert backend.toastVisible is False
    assert backend.toastText == ""
    assert backend.toastIcon == "music"


def test_backend_toast_context_icons_match_screen_icons(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    for context, icon in (
        ("playback", "music"),
        ("queue", "queue"),
        ("askdj", "chat"),
        ("trackinsight", "trackInsight"),
        ("discover", "discover"),
        ("musicdna", "heart"),
        ("settings", "settings"),
        ("logs", "logs"),
    ):
        backend.showToastForContext(context, context)
        assert backend.toastIcon == icon


def test_backend_auth_error_clears_pairing_and_shows_ready_to_pair(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    cfg = Config(
        device_id="djconnect-raspberry-pi-ABCDEF123456",
        device_token="token-1",
        paired=True,
        ha_url="http://ha.local:8123",
    )
    save_config(config_path, cfg)
    backend = DJConnectBackend(config_path)

    class FakeExecutor:
        def submit(self, worker):
            worker()

    backend._executor = FakeExecutor()  # type: ignore[assignment]
    backend._run("refresh", lambda: (_ for _ in ()).throw(AuthenticationError("unauthorized")))

    saved = load_config(config_path)
    assert backend.backendAvailable is False
    assert backend.paired is False
    assert saved.paired is False
    assert saved.device_token == ""
    assert backend.statusText == backend.t("ready_to_pair")
    assert backend.toastVisible is True
    assert backend.toastText == backend.t("ready_to_pair")


def test_backend_real_profile_denial_preserves_pairing_and_local_selection(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    cfg = Config(device_id="djconnect-raspberry-pi-ABCDEF123456", device_token="paired-device",
                 paired=True, ha_url="http://ha", websocket_fast_path_enabled=False,
                 active_profile_id="profile-old", explicit_profile_id="profile-old")
    save_config(config_path, cfg)
    backend = DJConnectBackend(config_path)

    class FakeExecutor:
        def submit(self, worker):
            worker()

    response = Mock(status_code=403, content=b"{}", text="")
    response.json.return_value = {"success": False, "error": "profile_device_mismatch"}
    backend._executor = FakeExecutor()  # type: ignore[assignment]
    with patch("djconnect_pi.ha.requests.post", return_value=response) as post:
        backend._run("refresh", lambda: backend.client.command("status"))
    saved = load_config(config_path)
    assert post.call_count == 1
    assert backend.backendAvailable is False
    assert backend.paired is True and saved.paired is True
    assert saved.device_token == "paired-device"
    assert saved.active_profile_id == saved.explicit_profile_id == "profile-old"
    assert backend.statusText != backend.t("ready_to_pair")


def test_backend_auth_error_does_not_toast_while_waiting_for_pairing(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    class FakeExecutor:
        def submit(self, worker):
            worker()

    backend._executor = FakeExecutor()  # type: ignore[assignment]
    backend._run("refresh", lambda: (_ for _ in ()).throw(AuthenticationError("unauthorized")))

    assert backend.paired is False
    assert backend.backendAvailable is False
    assert backend.statusText == backend.t("ready_to_pair")
    assert backend.toastVisible is False
    assert backend.toastText == ""


def test_backend_reboot_uses_passwordless_absolute_systemctl(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs: object) -> None:
        calls.append(command)
        if command == ["sudo", "-n", "/usr/bin/systemctl", "reboot"]:
            raise subprocess.CalledProcessError(1, command)

    with patch("djconnect_pi.app.subprocess.run", side_effect=fake_run):
        backend.rebootDevice()

    assert calls == [
        ["sudo", "-n", "/usr/bin/systemctl", "reboot"],
        ["sudo", "-n", "/bin/systemctl", "reboot"],
    ]


def test_local_terminal_starts_only_the_opted_in_system_unit(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    unit = tmp_path / "djconnect-local-terminal.service"
    with patch("djconnect_pi.app.LOCAL_TERMINAL_UNIT", unit), patch(
        "djconnect_pi.app.subprocess.run"
    ) as run, patch.object(backend, "_run", side_effect=lambda _, worker: worker()):
        assert not backend.localTerminalAvailable
        backend.openLocalTerminal()
        run.assert_not_called()

        unit.touch()
        assert backend.localTerminalAvailable
        backend.openLocalTerminal()
        run.assert_called_once_with(
            ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "start", unit.name],
            check=True, timeout=10, capture_output=True, text=True,
        )


def test_backend_shutdown_uses_passwordless_absolute_systemctl(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs: object) -> None:
        calls.append(command)
        if command == ["sudo", "-n", "/usr/bin/systemctl", "poweroff"]:
            raise subprocess.CalledProcessError(1, command, stderr="denied")

    with patch("djconnect_pi.app.subprocess.run", side_effect=fake_run):
        backend.shutdownDevice()

    assert calls == [
        ["sudo", "-n", "/usr/bin/systemctl", "poweroff"],
        ["sudo", "-n", "/bin/systemctl", "poweroff"],
    ]


def test_backend_check_for_updates_triggers_updater_service(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    with (patch("djconnect_pi.app.subprocess.run") as run,
          patch.object(backend._executor, "submit") as submit):
        backend.checkForUpdates()
        backend.checkForUpdates()
        assert backend.updateCheckRunning and backend.statusText == backend.t("checking_updates")
        run.assert_not_called()
        submit.assert_called_once()
        submit.call_args.args[0]()

    run.assert_called_once_with(
        ["sudo", "-n", "/usr/bin/systemctl", "start", "djconnect-updater.service"],
        check=True,
        timeout=8,
        capture_output=True,
        text=True,
    )
    assert not backend.updateCheckRunning and backend.statusText == backend.t("update_check_started")


def test_about_music_availability_requires_current_paired_status(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid",
                                   music_backend="spotify_direct", music_backend_available=True))
    backend = DJConnectBackend(config_path)
    backend.client.status = Mock(return_value={"success": True})
    backend.client.playback_from_status = Mock(return_value=Playback(
        output_device="Speaker", output_devices=("Speaker",)))
    backend.client.command = Mock(side_effect=[
        {"success": True, "music_backend_available": False},
        {"success": True, "music_backend_available": True},
        {"success": True, "music_backend_available": "false"},
    ])

    assert backend.aboutMusicAvailability == "unconfirmed"
    backend._refresh_worker()
    assert backend.aboutMusicAvailability == "unavailable"
    backend._refresh_worker()
    assert backend.aboutMusicAvailability == "available"
    scope = backend._about_music_scope()
    started = backend._about_music_request_time
    backend._set_backend_available(False)
    backend._set_backend_available(True)
    backend._apply_about_music_availability(scope, True, started)
    assert backend.aboutMusicAvailability == "unconfirmed"
    backend._refresh_worker()
    assert backend.aboutMusicAvailability == "unconfirmed"


def test_about_ai_costs_withdraws_old_profile_and_closed_results(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="profile-a"))
    backend = DJConnectBackend(config_path)
    backend._executor = Mock()
    backend._set_backend_available(True)
    backend.setAboutAiCostsVisible(True)
    old = backend._about_ai_costs_ticket
    old_read = backend._executor.submit.call_args.args[0]
    assert old is not None and backend.aboutAiCosts == {"state": "loading", "rows": []}

    backend.cfg.active_profile_id = "profile-b"
    backend.profileChanged.emit()
    new = backend._about_ai_costs_ticket
    assert new is not None and new is not old
    backend.djSession.transport.ai_costs = Mock()
    old_read()
    backend.djSession.transport.ai_costs.assert_not_called()
    rows = [{"channel": "ask_dj", "amount": 1.01, "partial": False}]
    backend._apply_about_ai_costs(old, rows)
    assert backend.aboutAiCosts == {"state": "loading", "rows": []}
    backend._apply_about_ai_costs(new, rows)
    assert backend.aboutAiCosts == {"state": "ready", "rows": rows}

    backend.setAboutAiCostsVisible(False)
    backend._apply_about_ai_costs(new, rows)
    assert backend.aboutAiCosts == {"state": "unavailable", "rows": []}

    backend.setAboutAiCostsVisible(True)
    closed_read = backend._executor.submit.call_args.args[0]
    backend.setAboutAiCostsVisible(False)
    closed_read()
    backend.djSession.transport.ai_costs.assert_not_called()


@pytest.mark.parametrize("outcome", ["recovers", "still_offline", "denied", "closed"])
def test_about_ai_costs_retries_only_an_open_profile_read_after_transport_loss(tmp_path, outcome):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                                   active_profile_id="profile-a"))
    backend = DJConnectBackend(config_path)
    backend._executor = Mock()
    transport = backend.djSession.transport
    rows = [{"channel": "ask_dj", "amount": 1.01, "partial": False}]
    transport.ai_costs = Mock(side_effect=[
        SessionError("denied" if outcome == "denied" else "offline"),
        SessionError("offline") if outcome == "still_offline" else rows,
    ])
    backend._set_backend_available(True)

    with patch.object(QTimer, "singleShot") as schedule:
        backend.setAboutAiCostsVisible(True)
        backend._executor.submit.call_args.args[0]()
        if outcome != "denied":
            assert backend.aboutAiCosts == {"state": "loading", "rows": []}
            if outcome == "closed":
                backend.setAboutAiCostsVisible(False)
            schedule.call_args.args[-1]()
            if outcome != "closed":
                backend._executor.submit.call_args.args[0]()
            assert schedule.call_count == 1
        else:
            schedule.assert_not_called()

    assert transport.ai_costs.call_args_list == [call(transport.binding())] * (
        2 if outcome in {"recovers", "still_offline"} else 1
    )
    assert backend.aboutAiCosts == ({"state": "ready", "rows": rows} if outcome == "recovers"
                                    else {"state": "unavailable", "rows": []})
    backend.shutdown()


def test_about_websocket_transport_does_not_require_address_proof(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="https://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend.client.command = Mock(return_value=StatusObservation({"success": True}, via_websocket=True))
    backend.client.playback_from_status = Mock(return_value=Playback(output_device="Receiver", output_devices=("Receiver",)))
    backend.client.status = Mock(return_value=StatusObservation({"success": True}))

    backend._refresh_worker()

    assert backend.aboutConnectionOrigin == ""
    assert backend.aboutConnectionTransport == "websocket_fast_path"
    assert backend.aboutConnectionMode == "ha_connection_unconfirmed"
    backend.settingsChanged.emit()
    assert backend.aboutConnectionTransport == "websocket_fast_path"
    clipboard = Mock()
    with patch("djconnect_pi.app.QGuiApplication.clipboard", return_value=clipboard):
        backend.copyActiveHaAddress()
    clipboard.setText.assert_not_called()

    binding = backend._private_read_context()
    started = backend._about_connection_request_time
    backend._set_backend_available(False)
    backend._set_backend_available(True)
    backend._apply_about_connection_origin(binding, "", started, True)
    assert backend.aboutConnectionTransport == ""

    backend.client.command.return_value = {"success": True}
    backend.client.status.return_value = StatusObservation({"success": True}, "https://fixture.invalid")
    backend._refresh_worker()
    assert backend.aboutConnectionOrigin == "https://fixture.invalid"
    assert backend.aboutConnectionTransport == "ha_transport_https"
    assert backend.aboutConnectionMode == "ha_remote_address"
    assert backend.connectionType == backend.t("ha_transport_https")

    for origin in ("http://homeassistant.local:8123", "http://192.168.1.15:8123", "https://[fd00::f1]"):
        backend.client.status.return_value = StatusObservation({"success": True}, origin)
        backend._refresh_worker()
        assert backend.aboutConnectionMode == "ha_local_address"
        assert backend.connectionType == backend.t("ha_transport_http" if origin.startswith("http:") else "ha_transport_https")

    backend.client.command.return_value = StatusObservation({"success": True}, "https://fixture.invalid", via_websocket=True)
    backend._refresh_worker()
    assert backend.aboutConnectionOrigin == "https://fixture.invalid"
    assert backend.aboutConnectionTransport == "websocket_fast_path"
    assert backend.aboutConnectionMode == "ha_remote_address"


def test_paired_websocket_status_survives_a_supplementary_https_timeout(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    origin = "https://fixture.invalid"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url=origin))
    backend = DJConnectBackend(config_path)
    backend.client.command = Mock(return_value=StatusObservation({"success": True}, origin, via_websocket=True))
    backend.client.playback_from_status = Mock(return_value=Playback(title="Current track", output_device="Receiver",
                                                                      output_devices=("Receiver",)))
    backend.client.status = Mock(side_effect=requests.Timeout())

    backend._refresh_worker()

    assert backend.title == "Current track"
    assert backend.aboutConnectionOrigin == origin
    assert backend.aboutConnectionTransport == "websocket_fast_path"
    backend.client.command.return_value = {"success": True}
    with pytest.raises(requests.Timeout):
        backend._refresh_worker()


def test_ai_backend_status_uses_current_authenticated_device_status(tmp_path):
    ensure_app()
    config_path = tmp_path / "config.json"
    origin = "https://fixture.invalid"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url=origin, active_profile_id="profile-a"))
    backend = DJConnectBackend(config_path)
    backend.client.command = Mock(return_value={"success": True, "llm_backend_status": "active"})
    backend.client.playback_from_status = Mock(return_value=Playback(output_device="Speaker", output_devices=("Speaker",)))
    backend.client.status = Mock(return_value=StatusObservation({"success": True, "llm_backend_status": "active"}))

    backend._refresh_worker()
    assert backend.aiBackendStatus == "unknown"
    backend.client.status.return_value = StatusObservation({"success": True, "llm_backend_status": "billing"}, origin)
    backend._refresh_worker()
    assert backend.aiBackendStatus == "billing"
    scope, read_time = backend._private_read_context(), backend._ai_backend_observed_at

    backend._set_backend_available(False)
    backend._set_backend_available(True)
    backend._apply_ai_backend_status(scope, "active", read_time)
    assert backend.aiBackendStatus == "unknown"
    backend._refresh_worker()
    assert backend.aiBackendStatus == "billing"

    backend.client.status.return_value = StatusObservation({"success": True, "llm_backend_status": "raw provider message"}, origin)
    backend._refresh_worker()
    assert backend.aiBackendStatus == "unknown"
    backend.client.status.return_value = StatusObservation({"success": True, "llm_backend_status": "configured"}, origin)
    backend._refresh_worker()
    assert backend.aiBackendStatus == "configured"
    backend.cfg.active_profile_id = "profile-b"
    backend.profileChanged.emit()
    assert backend.aiBackendStatus == "unknown"
    backend.shutdown()


def test_backend_version_mismatch_blocks_ui_and_triggers_update(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    with patch("djconnect_pi.app.subprocess.Popen") as popen:
        backend._apply_version_mismatch("3.1.2", "3.2.0")
        backend._apply_version_mismatch("3.1.2", "3.2.0")

    assert backend.versionMismatchVisible is True
    assert "3.1.2" in backend.versionMismatchText
    assert "3.2.0" in backend.versionMismatchText
    popen.assert_called_once_with(["systemctl", "start", "djconnect-updater.service"])


def test_version_mismatch_requires_a_confirmed_compatible_status(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="token-1", ha_url="http://ha.local:8123"))
    backend = DJConnectBackend(config_path)
    legacy_playback = {"playback": {"title": "Legacy", "output_device": "Studio", "output_devices": ["Studio"]}}
    backend.client.command = Mock(return_value=legacy_playback)
    backend.client.status = Mock(return_value={"success": True})
    backend._refresh_worker()
    assert backend.playback.title == "Legacy"

    old_status_context = backend._version_recovery_context()
    with patch.object(backend, "_trigger_update_service"):
        backend._apply_version_mismatch(backend.cfg.version, "99.99.0")
    backend._apply_compatible_status(old_status_context)
    backend._apply_playback(Playback(title="Delayed playback"))
    assert backend.versionMismatchVisible and not backend.backendAvailable

    version = backend.cfg.version
    for status in ({}, {"success": True}, {"success": False, "ha_version": version},
                   {"success": True, "ha_version": version, "backend_available": False}):
        backend.client.status.return_value = status
        backend._refresh_worker()
        assert backend.versionMismatchVisible and not backend.backendAvailable
        assert backend.playback.title == "Legacy"

    backend.client.status.return_value = {"success": True, "ha_major_minor": version.rsplit(".", 1)[0]}
    backend._refresh_worker()
    assert not backend.versionMismatchVisible and backend.backendAvailable
    assert backend.paired and load_config(config_path).device_token == "token-1"


def test_backend_volume_clamps_and_dispatches_command(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[tuple[str, dict[str, object]]] = []
    backend.command = lambda command, **payload: calls.append((command, payload))  # type: ignore[method-assign]

    backend.setVolume(125)

    assert backend.volume == 60
    assert calls == [("set_volume", {"value": 60})]


def test_backend_output_device_dispatches_command(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[str] = []
    backend._run = lambda label, worker: calls.append(label)  # type: ignore[method-assign]

    backend.setOutputDevice(" Slaapkamer ")

    assert backend.outputDevice == "Slaapkamer"
    assert calls == ["set_output"]


def test_backend_cached_output_device_remains_selectable(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[str] = []
    backend._run = lambda label, worker: calls.append(label)  # type: ignore[method-assign]
    backend.playback = Playback(
        output_devices=("Woonkamer", "Slaapkamer"),
        output_device_details=(
            {"name": "Woonkamer", "value": "speaker-live"},
            {"name": "Slaapkamer", "value": "speaker-cached", "cached": True},
        ),
    )

    backend.setOutputDevice("Slaapkamer")

    assert [item["name"] for item in backend.outputDeviceChoices] == ["Woonkamer", "Slaapkamer"]
    assert backend.outputDeviceChoices[1]["cached"] is True
    assert backend.outputDevice == "Slaapkamer"
    assert calls == ["set_output"]


def test_output_name_metadata_keeps_confirmation_and_commands_bound_to_the_original_ids(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend._set_backend_available(True)
    assert not backend.outputDeviceReported
    backend.playback = Playback(output_device_id="unnamed-active", output_device_active=True)
    assert backend.outputDeviceReported and not backend.outputDevice
    backend.playback = backend.client.playback_from_status({"playback": {
        "device": {"id": "speaker-current", "name": "Keuken", "active": True},
        "devices": [{"id": "speaker-current", "name": "Keuken", "active": True}, {"id": "speaker-without-name"}],
    }})
    assert backend.outputDeviceReported and not backend.outputDeviceNameFromId
    backend._run = Mock()
    backend.client.command = Mock(return_value={"success": True})
    backend.djSession.transport.playback_status = Mock(return_value={"success": True, "playback": {
        "device": {"id": "speaker-without-name", "active": True},
    }})
    backend.setOutputChoice("speaker-without-name")
    backend.playback.output_device_details = ()
    assert backend.pendingOutputChoiceNameFromId
    backend._run.call_args.args[1]()
    backend.client.command.assert_called_once_with("set_output", value="speaker-without-name", scope_current=ANY)
    assert backend.outputDevice == "Keuken" and backend.outputDeviceId == "speaker-current"
    backend._run.call_args.kwargs["done"]()
    assert backend.outputDeviceId == "speaker-without-name"


@pytest.mark.parametrize(("direct", "rows", "expected"), [
    ("", [{"id": "speaker", "name": "Kitchen"}, {"id": "other", "name": "Kitchen"}], "Kitchen"),
    ("Unknown", [{"id": "speaker", "name": "Kitchen"}], "Kitchen"),
    ("Living room", [{"id": "speaker", "name": "Kitchen"}], "Living room"),
    ("", [{"id": "speaker", "name": "Kitchen", "cached": True}], None),
    ("", [{"id": "Speaker", "name": "Kitchen"}], None),
    ("", [{"id": "other", "name": "Kitchen"}], None),
    ("", [{"id": "speaker"}, {"id": "other", "name": "Kitchen"}], None),
    ("", [{"id": "speaker", "name": "Kitchen"}, {"id": "speaker", "name": "Office"}], None),
    ("", [{"id": "speaker", "name": "Old", "cached": True}, {"id": "speaker", "name": "Kitchen"}], "Kitchen"),
])
def test_current_output_uses_only_a_unique_live_inventory_name(tmp_path, direct, rows, expected):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    playback = backend.client.playback_from_status({"playback": {
        "device": {"id": "speaker", "name": direct, "active": True}, "devices": rows,
    }})
    backend._apply_playback(playback)
    assert backend.currentOutputDisplayName == (expected or backend.t("playback_output_name_unavailable"))
    assert backend.outputDeviceId == "speaker"
    assert backend.playback is playback


def test_session_output_name_reuses_only_current_playback_or_a_session_output_observation(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.active_profile_type = "personal"
    backend.cfg.active_profile_privacy_mode = "private"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_available = True
    backend._apply_playback(backend.client.playback_from_status({"playback": {
        "uri": "fixture:track", "device": {"id": "speaker", "active": True},
        "devices": [{"id": "speaker", "name": "Kitchen"}],
    }}))
    owner = backend.djSession
    item = backend.trackInsightPlaybackItemId
    owner._session = {"session_id": "fixture-session", "runtime_state": "active", "broadcast": {
        "session": {"session_id": "fixture-session"}, "playback": {"item_id": item, "state": "playing",
            "title": "Fixture", "updated_at": "2026-11-30T12:00:00Z"},
    }}
    unknown = backend.t("playback_output_name_unavailable")
    assert backend.sessionOutputDisplayName("Unknown", item, "", []) == "Kitchen"
    assert backend.sessionOutputDisplayName("Unknown", "different-item", "", []) == unknown
    assert backend.sessionOutputDisplayName("Unknown", item, "different-speaker", []) == unknown
    assert backend.sessionOutputDisplayName("", item, "different-speaker", [
        {"id": "different-speaker", "name": "Office"},
    ]) == "Office"
    assert backend.sessionOutputDisplayName("Direct", item, "different-speaker", [
        {"id": "different-speaker", "name": "Office"},
    ]) == "Direct"


def test_current_output_preserves_a_direct_status_name_from_the_legacy_alias(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_playback(backend.client.playback_from_status({"playback": {
        "output_device": "Direct name", "device": {"id": "speaker", "active": True},
        "devices": [{"id": "speaker", "name": "Inventory name"}],
    }}))

    assert backend.currentOutputDisplayName == "Direct name"


@pytest.mark.parametrize("outcome", [
    "confirmed", "stale", "offline", "third_output", "rejected", "wrong_backend", "profile", "output_changed",
])
def test_backend_output_choice_confirms_the_exact_id_with_bounded_reads(tmp_path: Path, monkeypatch, outcome: str) -> None:
    ensure_app()
    monkeypatch.setattr("djconnect_pi.app.OUTPUT_CONFIRMATION_DELAYS", (0, 0, 0))
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_revision = 4
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend._set_backend_available(True)
    backend._run = Mock()
    backend.playback = Playback(title="Playing track", uri="fixture:current", volume=27, volume_output_id="speaker-a",
        output_device="Speaker", output_device_id="speaker-a", output_device_active=True,
        output_devices=("Speaker", "Speaker"), output_device_details=(
        {"name": "Speaker", "value": "speaker-a"}, {"name": "Speaker", "value": "speaker-b"},
    ))
    backend.client.command = Mock(return_value={"success": outcome != "rejected"})
    backend._refresh_worker = Mock()
    transport = backend.djSession.transport
    reads = 0

    def observe(binding):
        nonlocal reads
        reads += 1
        assert binding == transport.binding()
        assert backend.pendingOutputChoiceName == "Speaker" and backend.outputDeviceId == "speaker-a"
        backend.client.command.assert_called_once_with("set_output", value="speaker-b", scope_current=ANY)
        if outcome == "offline":
            raise SessionError("offline")
        active = "speaker-a"
        if outcome == "third_output":
            active = "unrelated-speaker"
        elif outcome in {"confirmed", "profile", "output_changed"} and reads == 2:
            active = "speaker-b"
        return {
            "success": True, "backend_available": True, "music_backend_available": True,
            "music_backend": "music_assistant" if outcome == "wrong_backend" else "spotify_direct",
            "music_backend_revision": 4, "music_backend_capabilities": {"supports_volume": True},
            "playback": {"title": "Never replace playback here", "uri": "fixture:current", "volume_percent": 15,
                         "devices": [{"id": "decoy", "name": "Decoy", "active": True}],
                         "device": {"id": active, "name": "Speaker", "active": True,
                                    "supports_volume": True, "is_restricted": False}},
        }

    transport.playback_status = Mock(side_effect=observe)
    backend.setOutputChoice("speaker-b")
    assert backend.pendingOutputChoiceName == "Speaker" and backend.outputDeviceId == "speaker-a"
    backend.setOutputChoice("speaker-b")
    backend._run.assert_called_once()
    command = backend._run.call_args
    command.args[1]()
    backend.client.command.assert_called_once_with("set_output", value="speaker-b", scope_current=ANY)
    backend._refresh_worker.assert_not_called()
    assert backend.outputDeviceId == "speaker-a"
    assert reads == {"confirmed": 2, "stale": 3, "rejected": 0, "profile": 2, "output_changed": 2}.get(outcome, 1)
    if outcome == "profile":
        backend.cfg.active_profile_id = "successor"
        backend.profileChanged.emit()
    if outcome == "output_changed":
        backend._apply_playback(replace(backend.playback, output_device_id="successor-speaker"))
    command.kwargs["done"]()
    assert not backend.pendingOutputChoiceName
    assert backend.outputDeviceId == {"confirmed": "speaker-b", "output_changed": "successor-speaker"}.get(outcome, "speaker-a")
    assert backend.playback.title == "Playing track" and backend.outputDevice == "Speaker"
    assert backend.volume == (15 if outcome == "confirmed" else 27)
    assert backend.outputChoiceUnconfirmed is (outcome not in {"confirmed", "profile", "output_changed"})
    if outcome == "stale":
        backend._apply_playback(Playback(output_device="Speaker", output_device_id="speaker-b", output_device_active=True))
        assert not backend.outputChoiceUnconfirmed


@pytest.mark.parametrize("outcome", ["success", "empty", "failed"])
def test_compact_output_refresh_updates_inventory_without_changing_playback(tmp_path: Path, outcome: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._set_backend_available(True)
    backend._run = Mock()
    backend.playback = Playback(output_device="Active speaker", output_device_id="active", output_devices=("Old",))
    devices = [{"id": "new", "name": "New"}] if outcome == "success" else []
    backend.client.command = Mock(return_value={"success": outcome != "failed", "devices": devices})
    backend.refreshControlOutputs(False)
    backend.refreshControlOutputs(False)
    assert backend.controlOutputsRefreshing
    backend._run.assert_called_once()
    backend._run.call_args.args[1]()
    backend.client.command.assert_called_once_with("devices", scope_current=ANY)
    backend._run.call_args.kwargs["done"]()
    assert not backend.controlOutputsRefreshing and backend.outputDeviceId == "active"
    assert backend.controlOutputsStatus == ("unavailable" if outcome == "failed" else "ready")
    assert backend.outputDevice == "Active speaker"
    assert backend.outputDevices == {"success": ["New"], "empty": [], "failed": ["Old"]}[outcome]


@pytest.mark.parametrize("outcome", ["confirmed", "inactive", "cached", "failed", "stale", "profile", "inventory_failed"])
def test_manual_control_output_refresh_rechecks_the_active_device_without_replacing_playback(tmp_path: Path, outcome: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend._set_backend_available(True)
    backend._run = Mock()
    backend.playback = Playback(title="Original track", uri="fixture:original", output_device="Previous",
                                output_device_id="before", output_device_active=True, volume_output_id="before")
    inventory = {"success": outcome != "inventory_failed", "devices": [
        {"id": "decoy", "name": "Unrelated", "active": True},
        {"id": "after", "name": "New speaker"},
    ]}
    status = {"success": True, "backend_available": True, "playback": {
        "title": "Ignored track from speaker query",
        "device": {"id": "after", "name": "New speaker", "active": outcome != "inactive", "cached": outcome == "cached"},
    }}
    backend.client.command = Mock(return_value=inventory)
    transport = backend.djSession.transport
    binding = transport.binding()
    transport.playback_status = Mock(return_value=status, side_effect=SessionError("offline") if outcome == "failed" else None)
    backend.refreshControlOutputs()
    task = backend._run.call_args
    task.args[1]()
    if outcome == "stale":
        backend._apply_playback(Playback(title="Newer track", output_device="Newer speaker",
                                         output_device_id="newer", output_device_active=True))
    elif outcome == "profile":
        backend.cfg.active_profile_id = "another-profile"
    task.kwargs["done"]()
    backend.client.command.assert_called_once_with("devices", scope_current=ANY)
    transport.playback_status.assert_called_once_with(binding)
    expected_output = {"confirmed": "after", "inventory_failed": "after", "stale": "newer"}.get(outcome, "before")
    assert backend.outputDeviceId == expected_output
    assert backend.playback.title == ("Newer track" if outcome == "stale" else "Original track")
    assert backend.playback.volume_output_id == ("before" if expected_output == "before" else "")
    assert not backend.controlOutputsRefreshing


@pytest.mark.parametrize("operation", ["inventory", "select"])
@pytest.mark.parametrize("change_during_send", [False, True])
def test_control_outputs_cannot_restore_an_old_profile(tmp_path: Path, monkeypatch, operation, change_during_send):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture",
        active_profile_id="original", explicit_profile_id="original",
        music_backend="spotify_direct", music_backend_available=True,
    ))
    backend = DJConnectBackend(path)
    backend._set_backend_available(True)
    backend._run = Mock()
    backend._read_active_control_output = Mock()
    backend.playback = Playback(title="Current track", uri="fixture:current",
        output_device="Original", output_device_id="before", output_device_active=True,
        output_devices=("Original", "Selected"), output_device_details=(
            {"name": "Original", "value": "before"}, {"name": "Selected", "value": "after"},
        ))

    def change_profile():
        backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "replacement"

    def return_to_https(*_args, **_kwargs):
        if not change_during_send:
            change_profile()

    def reply(*_args, **_kwargs):
        change_profile()
        response = Mock(status_code=200, content=b"reply", history=[])
        response.json.return_value = {"success": True, "profile_id": "original", "devices": []}
        return response

    monkeypatch.setattr(backend.client, "_try_websocket", return_to_https)
    post = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    if operation == "inventory":
        backend.refreshControlOutputs()
    else:
        backend.setOutputChoice("after")
    task = backend._run.call_args
    task.args[1]()
    task.kwargs["done"]()

    assert post.call_count == int(change_during_send)
    assert backend.cfg.active_profile_id == "replacement"
    assert backend.outputDeviceId == "before" and backend.outputDevices == ["Original", "Selected"]
    assert not backend.controlOutputsRefreshing and not backend.pendingOutputChoiceName
    backend._read_active_control_output.assert_not_called()


def test_backend_manual_refresh_clears_pending_output_device(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")

    backend._pending_output_device = "Slaapkamer"
    backend._pending_output_until = 999999
    backend.manualRefresh()

    assert backend._pending_output_device == ""
    assert backend._pending_output_until == 0
    assert backend.toastText == backend.t("refreshing")


@pytest.mark.parametrize("failure", [False, True])
def test_backend_ask_dj_refresh_shows_toast(tmp_path: Path, failure: bool) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    calls: list[tuple[str, object, object]] = []

    def fake_run(label: str, worker, done=None) -> None:
        calls.append((label, worker, done))

    backend._run = fake_run  # type: ignore[method-assign]
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]
    original = {"id": "history-fixture", "role": "assistant", "text": "Previously loaded"}
    backend._apply_ask_dj_data({"success": True, "messages": [original]})
    backend.client.ask_dj_history = Mock(
        side_effect=requests.ConnectionError("Fixture network failure") if failure else None,
        return_value={"success": True, "messages": []},
    )

    backend.refreshAskDjHistory()

    assert backend.toastText == backend.t("refreshing")
    assert backend.askDjHistoryLoading
    backend.refreshAskDjHistory()
    assert len(calls) == 1
    assert calls[0][0] == backend.t("ask_dj")
    calls[0][1]()
    calls[0][2]()
    assert not backend.askDjHistoryLoading
    result_key = "ask_dj_history_refresh_failed" if failure else "ask_dj_history_updated"
    assert backend.toastText == backend.t(result_key) and backend.toastIcon == "chat"
    assert backend.backendAvailable is not failure
    assert [item["id"] for item in backend.askDjMessages] == ["history-fixture"]
    backend._set_ask_dj_busy(True)
    assert not backend.askDjHistoryLoading


def test_ask_dj_history_denial_withdraws_history_without_forgetting_pairing(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture-token"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = "owner"
    backend._sync_config_from_disk = Mock()
    backend._session_executor.submit = Mock()
    backend.client.ask_dj_message = Mock()
    backend.client.ask_dj_action = Mock()
    backend.client.ask_dj_history_clear = Mock()
    backend._apply_ask_dj_data({"success": True, "messages": [{"id": "previous", "role": "assistant", "text": "Previous"}]})
    assert backend.askDjMessages and backend.backendAvailable

    response = Mock(status_code=403, content=b"fixture")
    response.json.return_value = {"success": False, "error": "history_not_allowed"}
    backend._executor.submit = lambda worker: worker()
    with patch("djconnect_pi.ha.requests.get", return_value=response):
        backend.refreshAskDjHistory()
    assert backend.paired and backend.cfg.device_token == "fixture-token" and backend.backendAvailable
    assert backend.askDjHistoryDenied and not backend.askDjMessages
    assert backend.askDjDeliveryKey == "ask_dj_history_access_denied"
    assert not backend.sendAskDjQuestion("Do not send")
    assert not backend.sendAskDjAction('{"kind":"track"}')
    backend.clearAskDjHistory()
    backend.client.ask_dj_message.assert_not_called()
    backend.client.ask_dj_action.assert_not_called()
    backend.client.ask_dj_history_clear.assert_not_called()

    reply = {"success": True, "history_scope": "profile", "owner_profile_id": "owner", "messages": []}
    assert not backend._apply_ask_dj_data(reply) and backend.askDjHistoryDenied
    response.status_code = 200
    response.json.return_value = reply
    with patch("djconnect_pi.ha.requests.get", return_value=response) as history:
        backend.refreshAskDjHistory()
        assert history.call_args.args[0].endswith("ask_dj/history?since_revision=0")
    assert not backend.askDjHistoryDenied and not backend.askDjDeliveryKey


def test_backend_music_dna_refresh_shows_toast(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    calls: list[tuple[str, object, object]] = []

    def fake_run(label: str, worker, done=None) -> None:
        calls.append((label, worker, done))

    backend._run = fake_run  # type: ignore[method-assign]
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]

    backend.refreshMusicDna()

    assert backend.toastText == backend.t("refreshing")
    assert backend.toastIcon == "heart"
    assert calls
    assert calls[0][0] == backend.t("music_dna")


@pytest.mark.parametrize(("outcome", "notice_key"), [
    ("encoding_failed", "track_insight_clip_encoding_failed"),
    ("failed", "track_insight_clip_save_failed"),
])
def test_track_insight_distinguishes_clip_encoder_failure_from_save_failure(tmp_path, outcome, notice_key):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    clip = backend._track_insight_clip = Mock()
    notice = Mock()
    backend.trackInsightExportFinished.connect(notice)

    backend._finish_track_insight_clip(clip, outcome)

    notice.assert_called_once_with(notice_key, False)
    assert not backend.trackInsightClipRunning


def test_backend_track_insight_refresh_requests_fresh_analysis_and_shows_toast(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.playback = Playback(title="Fixture track")
    calls: list[tuple[str, object, object]] = []

    def fake_run(label: str, worker, done=None, *, interactive=True, executor=None) -> None:
        assert not interactive and executor is backend._track_insight_executor
        calls.append((label, worker, done))

    backend._run = fake_run  # type: ignore[method-assign]
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]
    backend._persist_backend_summary = Mock()
    backend.client.track_insight = Mock(return_value={"error": "transient"})

    backend._set_ask_dj_busy(True)
    backend._apply_track_insight_data({"error": "rate_limited"})
    assert backend.trackInsightError == backend.t("track_insight_rate_limited")
    backend.refreshTrackInsight()

    assert backend.trackInsightLoading and backend.askDjBusy
    assert not backend.trackInsightError
    assert backend.toastText == backend.t("refreshing")
    assert backend.toastIcon == "trackInsight"
    assert calls
    assert calls[0][0] == backend.t("track_insight")
    backend.refreshTrackInsight()
    assert len(calls) == 1
    worker = calls[0][1]
    worker()
    backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=True)
    calls[0][2]()
    assert backend.askDjBusy and not backend.trackInsightLoading
    assert backend.trackInsightError == backend.t("track_insight_retry")


def _pending_track_insight_backend(tmp_path, *, real_executor=False):
    ensure_app()
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(tmp_path / "config.json")
    for timer in backend.findChildren(QTimer):
        timer.stop()
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._sync_config_from_disk = Mock()
    if not real_executor:
        backend._run = Mock()
    backend._persist_backend_summary = Mock()
    backend.playback = Playback(title="Fixture track", uri="fixture:exact-track", is_playing=True)
    backend.client.track_insight = Mock(return_value={
        "track": {"title": "Fixture track"}, "analysis": {"summary": "Current fixture analysis."},
    })
    return backend


def test_track_insight_queued_read_expires_and_explicit_retry_dispatches_only_once(tmp_path, monkeypatch):
    monkeypatch.setattr("djconnect_pi.app.TRACK_INSIGHT_REQUEST_TIMEOUT_MS", 60, raising=False)
    backend = _pending_track_insight_backend(tmp_path)
    backend.openTrackInsight()
    first = backend._run.call_args
    assert backend.trackInsightLoading

    # The shared worker hasn't begun, but the paired Qt UI must become retryable.
    QTest.qWait(130)
    assert not backend.trackInsightLoading
    assert backend.trackInsightError == backend.t("track_insight_retry")
    backend.client.track_insight.assert_not_called()

    backend.refreshTrackInsight()
    second = backend._run.call_args
    assert backend.trackInsightLoading and not backend.trackInsightError
    first.args[1]()
    first.kwargs["done"]()
    backend.client.track_insight.assert_not_called()
    assert backend.trackInsightLoading

    second.args[1]()
    second.kwargs["done"]()
    backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=True)
    assert backend.trackInsightText == "Current fixture analysis."
    assert not backend.trackInsightLoading and not backend.trackInsightError


def test_track_insight_cannot_apply_result_queued_before_deadline_after_same_scope_retry(tmp_path, monkeypatch):
    monkeypatch.setattr("djconnect_pi.app.TRACK_INSIGHT_REQUEST_TIMEOUT_MS", 60, raising=False)
    backend = _pending_track_insight_backend(tmp_path)
    delivered = []
    backend._trackInsightReady.disconnect(backend._apply_track_insight_data)
    backend._trackInsightReady.connect(delivered.append)
    backend.openTrackInsight()
    first = backend._run.call_args
    first.args[1]()
    late, = delivered
    assert backend.trackInsightLoading

    QTest.qWait(130)
    assert not backend.trackInsightLoading and backend.trackInsightError
    backend.refreshTrackInsight()
    second = backend._run.call_args
    backend._apply_track_insight_data(late)
    first.kwargs["done"]()
    assert backend.trackInsightLoading and not backend.trackInsightText

    second.args[1]()
    backend._apply_track_insight_data(delivered[-1])
    second.kwargs["done"]()
    assert backend.trackInsightText == "Current fixture analysis."
    assert not backend.trackInsightLoading


def _wait_for_track_insight(predicate):
    for _ in range(60):
        if predicate():
            return
        QTest.qWait(20)
    assert predicate()


def test_track_insight_runs_while_single_general_ui_worker_is_stalled(tmp_path):
    backend = _pending_track_insight_backend(tmp_path, real_executor=True)
    release_ui = Event()
    shared = backend._executor.submit(release_ui.wait, 5)
    try:
        backend.openTrackInsight()
        _wait_for_track_insight(lambda: not backend.trackInsightLoading)
        assert not shared.done()
        assert backend.trackInsightText == "Current fixture analysis."
        backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=False)
    finally:
        release_ui.set()


def test_track_insight_expired_running_read_excludes_duplicate_same_scope_transport(tmp_path):
    backend = _pending_track_insight_backend(tmp_path, real_executor=True)
    started, release = Event(), Event()

    def stalled_reply(*args, force_refresh=False):
        if not force_refresh:
            started.set()
            assert release.wait(5)
            return {"track": {"title": "Late"}, "analysis": {"summary": "Stale result"}}
        return backend.client.track_insight.return_value

    backend.client.track_insight.side_effect = stalled_reply
    try:
        backend.openTrackInsight()
        _wait_for_track_insight(started.is_set)
        backend._expire_pending_track_insight()
        assert not backend.trackInsightLoading and backend.trackInsightError
        backend.refreshTrackInsight()
        QTest.qWait(50)
        backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=False)
        assert backend.trackInsightLoading and not backend.trackInsightText
        release.set()
        _wait_for_track_insight(lambda: not backend.trackInsightLoading)
        assert backend.client.track_insight.call_count == 2
        assert backend.trackInsightText == "Current fixture analysis."
        assert not backend.trackInsightError
    finally:
        release.set()


def test_track_insight_cancels_expired_future_before_the_worker_picks_it_up(tmp_path, monkeypatch):
    monkeypatch.setattr("djconnect_pi.app.TRACK_INSIGHT_REQUEST_TIMEOUT_MS", 60, raising=False)
    backend = _pending_track_insight_backend(tmp_path, real_executor=True)
    release = Event()
    backend._track_insight_executor.submit(release.wait, 5)
    try:
        backend.openTrackInsight()
        pending = backend._track_insight_future
        assert pending is not None and not pending.running()
        _wait_for_track_insight(lambda: not backend.trackInsightLoading)
        assert pending.cancelled() and backend.trackInsightError
        backend.client.track_insight.assert_not_called()
    finally:
        release.set()


def test_track_insight_transport_timeout_retains_manual_retry(tmp_path):
    backend = _pending_track_insight_backend(tmp_path)
    backend.client.track_insight.side_effect = requests.Timeout("fixture")
    backend.openTrackInsight()
    first = backend._run.call_args
    first.args[1]()
    first.kwargs["done"]()
    assert not backend.trackInsightLoading and not backend.trackInsightText
    assert backend.trackInsightError == backend.t("track_insight_retry")
    backend.client.track_insight.side_effect = None
    backend.refreshTrackInsight()
    second = backend._run.call_args
    second.args[1]()
    second.kwargs["done"]()
    assert backend.trackInsightText == "Current fixture analysis."
    assert not backend.trackInsightLoading and not backend.trackInsightError


def test_track_insight_starts_for_new_track_before_old_request_finishes(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.client.track_insight = Mock(return_value={
        "track": {"title": "Track B"}, "analysis": {"summary": "New track analysis."},
    })

    backend._apply_playback(Playback(title="Track A", uri="fixture:a", is_playing=True))
    backend.openTrackInsight()
    original = backend._run.call_args
    backend._apply_playback(Playback(title="Track B", uri="fixture:b", is_playing=True))
    backend.openTrackInsight()
    backend.openTrackInsight()
    assert backend._run.call_count == 2
    current = backend._run.call_args

    original.args[1]()
    original.kwargs["done"]()
    backend.client.track_insight.assert_not_called()
    assert backend.trackInsightLoading

    current.args[1]()
    current.kwargs["done"]()
    assert backend.trackInsightTitle == "Track B"
    assert not backend.trackInsightLoading


@pytest.mark.parametrize("explicit", [False, True])
def test_backend_track_insight_auto_open_requires_playing_track(tmp_path: Path, explicit: bool) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    calls: list[tuple[str, object, object]] = []

    def fake_run(label: str, worker, done=None, *, interactive=True, executor=None) -> None:
        assert not interactive and executor is backend._track_insight_executor
        calls.append((label, worker, done))

    backend._run = fake_run  # type: ignore[method-assign]
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]

    backend.openTrackInsight(explicit)
    assert calls == []

    backend.playback = Playback(title="Fixture track", is_playing=not explicit)
    backend.openTrackInsight(explicit)
    assert calls
    assert calls[0][0] == backend.t("track_insight")
    assert backend.trackInsightLoading and not backend.askDjBusy


@pytest.mark.parametrize("connection", ["home_assistant", "music_provider"])
def test_track_insight_blocks_offline_requests_and_restarts_after_reconnect(tmp_path, connection):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.client.track_insight = Mock(return_value={"analysis": {"summary": "Current analysis"}})
    backend._persist_backend_summary = Mock()
    backend.playback = Playback(title="Previously observed track", uri="fixture:old")

    def set_connected(connected):
        if connection == "home_assistant":
            backend._set_backend_available(connected)
        else:
            backend.cfg.music_backend_available = connected
            backend.settingsChanged.emit()

    assert backend.trackInsightPlaybackAvailable
    backend.refreshTrackInsight()
    original = backend._run.call_args
    assert backend.trackInsightLoading

    before_outage = time.monotonic()
    set_connected(False)
    assert not backend.trackInsightPlaybackAvailable and not backend.trackInsightLoading
    backend.refreshTrackInsight()
    backend.openTrackInsight(True)
    backend._run.assert_called_once()

    set_connected(True)
    assert not backend.trackInsightPlaybackAvailable
    backend._apply_playback_status(backend.playback, backend._about_music_scope(), before_outage, {})
    assert not backend.trackInsightPlaybackAvailable
    backend.refreshTrackInsight()
    backend._run.assert_called_once()

    backend._apply_playback_status(backend.playback, backend._about_music_scope(), time.monotonic(), {})
    assert backend.trackInsightPlaybackAvailable
    backend.openTrackInsight()  # Paused playback does not request automatic analysis.
    backend._run.assert_called_once()
    backend.openTrackInsight(True)
    current = backend._run.call_args
    assert backend._run.call_count == 2
    original.args[1]()
    original.kwargs["done"]()
    backend.client.track_insight.assert_not_called()
    assert backend.trackInsightLoading

    current.args[1]()
    current.kwargs["done"]()
    backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=False)
    assert not backend.trackInsightLoading


def test_track_insight_refresh_accepts_an_explicit_active_playback_status(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()

    backend._apply_playback(backend.client.playback_from_status({"playback": {"has_playback": False}}))
    backend.refreshTrackInsight()
    backend._run.assert_not_called()

    backend._apply_playback(backend.client.playback_from_status({"playback": {"has_playback": True}}))
    backend.refreshTrackInsight()
    assert backend.trackInsightPlaybackAvailable and backend.trackInsightLoading
    backend._run.assert_called_once()

    backend._apply_playback_status(backend.playback, backend._about_music_scope(), time.monotonic(),
                                   {"backend_available": False})
    assert not backend.trackInsightPlaybackAvailable and not backend.trackInsightLoading


def test_track_insight_reuses_current_analysis_after_artwork_update(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend._apply_playback(Playback(title="Track A", uri="fixture:a", is_playing=True))
    backend._apply_track_insight_data(
        {"track": {"title": "Track A"}, "analysis": {"summary": "Analysis A."}}
    )
    backend._apply_playback(
        Playback(title="Track A", uri="fixture:a", is_playing=True, image_url="file:///fixture.jpg")
    )
    backend.openTrackInsight()
    assert backend.trackInsightTitle == "Track A"
    backend._run.assert_not_called()

    backend.refreshTrackInsight()
    assert backend._run.call_count == 1


@pytest.mark.parametrize("change", ["none", "track", "track_return", "output", "same_output_name", "same_output_name_return", "output_renamed", "backend", "profile", "foreground_return", "language", "language_return"])
def test_track_insight_applies_queued_answer_only_in_original_scope(tmp_path: Path, change: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = "original"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()

    def observed_playback(output_id, name="room-a"):
        return backend.client.playback_from_status({"playback": {
            "title": "Track A", "uri": "fixture:a", "is_playing": True,
            "device": {"id": output_id, "name": name},
        }})

    track_a = observed_playback("speaker-a")
    backend._apply_playback(track_a)
    backend.client.track_insight = Mock(return_value={
        "track": {"title": "Track A"},
        "analysis": {"summary": "Analysis A."},
    })
    backend.openTrackInsight()
    worker = backend._run.call_args.args[1]
    queued = []
    backend._trackInsightReady.disconnect(backend._apply_track_insight_data)
    backend._trackInsightReady.connect(queued.append)
    worker()
    backend.client.track_insight.assert_called_once_with(track_a, force_refresh=False)
    assert len(queued) == 1

    if change in {"track", "track_return"}:
        backend._apply_playback(Playback(title="Track B", uri="fixture:b", output_device="room-a"))
        if change == "track_return":
            backend._apply_playback(track_a)
    elif change == "output":
        backend._apply_playback(observed_playback("speaker-b", "room-b"))
    elif change in {"same_output_name", "same_output_name_return"}:
        backend._apply_playback(observed_playback("speaker-b"))
        if change == "same_output_name_return":
            backend._apply_playback(track_a)
    elif change == "output_renamed":
        backend._apply_playback(observed_playback("speaker-a", "renamed"))
    elif change == "backend":
        backend.cfg.music_backend_revision += 1
    elif change == "profile":
        backend.cfg.active_profile_id = "other"
    elif change in {"language", "language_return"}:
        original_language = backend.cfg.language
        backend.setLanguage("es")
        if change == "language_return":
            backend.setLanguage(original_language)
    elif change == "foreground_return":
        backend.djSession.refresh = Mock()
        backend.setApplicationForeground(False)
        backend.setApplicationForeground(True)
    backend._apply_track_insight_data(queued[0])
    assert backend.trackInsightTitle == ("Track A" if change in {"none", "output_renamed"} else "")


def test_track_insight_profile_clear_also_removes_visualizer(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_track_insight_data({
        "track": {"title": "Track A"},
        "analysis": {"summary": "Analysis A."},
        "visualisation": {"bars": [0.1, 0.4, 0.9]},
    })
    assert backend.trackInsightVisualizer["available"]
    backend._clear_profile_scoped_caches(preserve_session=True)
    assert backend.trackInsightTitle == ""
    assert backend.trackInsightVisualizer == {}


def test_track_insight_backgrounding_withdraws_cached_analysis(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.explicit_profile_id = backend.cfg.active_profile_id = "linked"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend._apply_playback(Playback(title="Track A", uri="fixture:a", is_playing=True))
    backend._apply_track_insight_data({
        "track": {"title": "Track A"},
        "analysis": {"summary": "Analysis A."},
        "visualisation": {"bars": [0.1, 0.4, 0.9]},
    })
    assert backend.trackInsightVisualizer["available"]

    backend.setApplicationForeground(False)

    assert backend.trackInsightTitle == ""
    assert backend.trackInsightVisualizer == {}
    backend.openTrackInsight()
    backend.refreshTrackInsight()
    backend._run.assert_not_called()


def test_backend_music_discovery_refresh_shows_toast(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    calls: list[tuple[str, object, object]] = []

    def fake_run(label: str, worker, done=None) -> None:
        calls.append((label, worker, done))

    backend._run = fake_run  # type: ignore[method-assign]
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]

    backend.refreshMusicDiscovery()

    assert backend.toastText == backend.t("refreshing")
    assert backend.toastIcon == "discover"
    assert calls
    assert calls[0][0] == backend.t("music_discovery")


@pytest.mark.parametrize("status", [404, 429, 503])
@pytest.mark.parametrize("change", ["none", "profile", "consent", "timeout"])
def test_discover_refresh_reads_existing_feed_only_with_current_scope(tmp_path: Path, status: int, change: str) -> None:
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(paired=True, device_token="test-token", ha_url="http://fixture.invalid",
                            active_profile_id="profile", explicit_profile_id="profile",
                            websocket_fast_path_enabled=False))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend.client.music_discovery_feed = Mock(return_value={"success": True, "enabled": True, "sections": []})

    def missing_refresh(*_args, **_kwargs):
        if change == "timeout":
            raise requests.Timeout("refresh result was not received")
        if change == "profile":
            backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "another-profile"
        elif change == "consent":
            backend._music_discovery_consent_epoch += 1
        response = requests.Response()
        response.status_code = status
        response._content = b'{"error":"route_not_found"}' if status == 404 else b'{"message":"Try again later"}'
        return response

    backend.refreshMusicDiscovery()
    backend._executor.submit.assert_called_once()
    with patch("djconnect_pi.ha.requests.post", side_effect=missing_refresh) as post:
        backend._executor.submit.call_args.args[0]()
    post.assert_called_once()
    assert backend.paired and backend.cfg.device_token == "test-token"
    assert backend.client.music_discovery_feed.call_count == int(change == "none")
    if change == "none":
        assert backend.toastText == backend.t("music_discovery_existing_feed")


def test_backend_sync_config_updates_live_settings(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    updated = load_config(config_path)
    updated.language = "nl" if backend.language == "en" else "en"
    updated.language_follows_system = False
    updated.log_level = "DEBUG"
    updated.screen_brightness_percent = 42
    updated.screen_timeout_seconds = 300
    updated.update_channel = "beta"
    save_config(config_path, updated)

    logging_setup = Mock()
    monkeypatch.setattr("djconnect_pi.app.setup_logging", logging_setup)
    backend._sync_config_from_disk()

    assert backend.language == updated.language
    assert backend.translationVersion == 1
    logging_setup.assert_called_once_with(updated.log_file, "DEBUG")
    assert backend.logLevel == "DEBUG"
    assert backend.screenBrightnessPercent == 42
    assert backend.screenTimeoutSeconds == 300
    assert backend.updateChannel == "beta"


def test_backend_sync_config_updates_device_name_when_it_is_the_only_change(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    backend = DJConnectBackend(config_path)
    settings_changed = Mock()
    backend.settingsChanged.connect(settings_changed)
    renamed = load_config(config_path)
    renamed.device_name = "Living room Pi"
    save_config(config_path, renamed)

    backend._sync_config_from_disk()

    assert backend.deviceName == "Living room Pi"
    settings_changed.assert_called_once()


@pytest.mark.parametrize(("field", "replacement"), [
    ("ha_url", "https://external.fixture.invalid"),
    ("device_id", "djconnect-raspberry-pi-999999999999"),
    ("device_token", "replacement-fixture-token"),
    ("paired", False),
    ("explicit_profile_id", "replacement-profile"),
    ("private_session", True),
])
def test_config_reload_withdraws_media_from_the_previous_pairing_scope(tmp_path: Path, field, replacement) -> None:
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(paired=True, device_token="fixture-token", ha_url="http://ha.fixture.invalid",
                             device_id="djconnect-raspberry-pi-111111111111", active_profile_id="fixture-profile"))
    backend = DJConnectBackend(path)
    backend._set_backend_available(True)
    backend._queue_items = [{"title": "Old queue"}]
    backend._playlist_items = [{"title": "Old playlist"}]
    backend.djSession._session = {"session_id": "old-session", "runtime_state": "active"}
    backend._music_dna_summary = "Old Music DNA"
    backend.playback = Playback(title="Old track", output_device="Old output", output_device_id="old-output")
    backend._pending_output_device = "Pending old output"
    previous_revision = backend.musicDnaContextRevision
    previous_context = backend._private_read_context()
    backend._apply_about_connection_origin(previous_context, "http://ha.fixture.invalid", elapsed_time())
    assert backend.aboutConnectionOrigin
    replacement_config = load_config(path)
    setattr(replacement_config, field, replacement)
    save_config(path, replacement_config)

    backend._sync_config_from_disk()

    assert getattr(backend.cfg, field) == replacement
    assert backend.client.fast_path.cfg is backend.cfg
    assert not backend.queueItems and not backend.playlistItems
    assert not backend.djSession.runtimeHeader["session_id"]
    assert not backend.aboutConnectionOrigin and not backend.musicDnaSummary
    assert backend.musicDnaContextRevision != previous_revision
    assert not backend._profile_result_current(backend._profile_read_result({}, previous_context))
    pairing_changed = field in {"ha_url", "device_id", "device_token", "paired"}
    assert backend.playback.title == ("" if pairing_changed else "Old track")
    assert backend.playback.output_device == ("" if pairing_changed else "Old output")
    assert backend._pending_output_device == ("" if pairing_changed else "Pending old output")
    assert backend._backend_available is not pairing_changed
    backend.shutdown()


def test_profile_reload_rejects_an_export_picker_from_the_previous_profile(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    config = Config(paired=True, device_token="fixture-token", active_profile_id="original",
                    active_profile_type="personal")
    save_config(config_path, config)
    backend = DJConnectBackend(config_path)
    backend._set_backend_available(True)
    backend._executor.submit = Mock()
    revision = backend.musicDnaContextRevision
    destination = tmp_path / "profile.zip"

    config.active_profile_id = "replacement"
    save_config(config_path, config)
    backend._sync_config_from_disk()
    backend.exportProfile(QUrl.fromLocalFile(str(destination)), revision)

    assert backend.personalProfileExportAllowed
    assert backend.musicDnaContextRevision != revision
    backend._executor.submit.assert_not_called()
    assert not destination.exists()
    backend.shutdown()


@pytest.mark.parametrize(("profile_changes", "failed"), [(False, False), (True, False), (False, True)])
def test_profile_zip_only_saves_for_original_profile(
    tmp_path: Path, profile_changes: bool, failed: bool,
) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture-token", active_profile_id="original",
                                    active_profile_type="personal"))
    backend = DJConnectBackend(config_path)
    backend._set_backend_available(True)
    backend._executor.submit = Mock()
    destination = tmp_path / "profile.zip"
    export = b"PK\x03\x04archive"
    if failed:
        destination.write_text("Existing export", encoding="utf-8")

    def read_export(*, scope_current):
        assert scope_current()
        if failed:
            raise DJConnectError("invalid_archive")
        if profile_changes:
            backend.cfg.active_profile_id = "another"
        return export

    backend.client.profile_archive = Mock(side_effect=read_export)
    progress = []
    backend.profileExportProgress.connect(lambda _, state: progress.append(state))
    url = QUrl.fromLocalFile(str(destination))
    backend.exportProfile(url, backend.musicDnaContextRevision - 1)
    backend._executor.submit.assert_not_called()

    backend.exportProfile(url, backend.musicDnaContextRevision)
    assert progress == ['saving']
    backend._executor.submit.call_args.args[0]()
    backend.client.profile_archive.assert_called_once()
    assert not backend.askDjBusy
    if profile_changes:
        assert progress[-1] == ''
        assert not destination.exists()
    elif failed:
        assert progress[-1] == 'read_failed'
        assert destination.read_text(encoding="utf-8") == "Existing export"
        assert backend.toastText == backend.t("profile_export_read_failed")
    else:
        assert progress[-1] == 'saved'
        assert destination.read_bytes() == export
        assert destination.stat().st_mode & 0o077 == 0
        assert backend.toastText == backend.t("profile_export_saved")


def test_profile_zip_uses_core_policy_when_profile_is_unresolved(tmp_path: Path) -> None:
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture-token", active_profile_type="household"))
    backend = DJConnectBackend(config_path)
    backend._set_backend_available(True)
    backend._executor.submit = Mock()
    backend.client.profile_archive = Mock(
        side_effect=ProfileContextError("profile_export_denied", "fixture"))
    destination = tmp_path / "profile.zip"
    progress = []
    backend.profileExportProgress.connect(lambda _, state: progress.append(state))
    try:
        backend.exportProfile(QUrl.fromLocalFile(str(destination)), backend.musicDnaContextRevision)
        backend._executor.submit.call_args.args[0]()
        backend.client.profile_archive.assert_called_once()
        assert backend.paired and progress == ["saving", "denied"]
        assert not destination.exists()
        assert backend.toastText == backend.t("profile_export_denied")
    finally:
        backend.shutdown()


def test_backend_displays_package_version_separately_from_protocol_version(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.version = "99.0.0"

    assert backend.version == __version__
    assert backend.protocolVersion == "99.0.0"


def test_current_track_insight_proof_uses_exact_recording_and_the_original_shorter_expiry() -> None:
    recording = "spotify:track:" + "a" * 22
    subject = {"schema_version": 1, "mode": "current", "media_identity": recording,
               "observation_id": "fixture-epoch", "expires_in": 24, "expires_at": 120}
    assert _current_track_insight_proof(subject, recording, 100, 115) == ("fixture-epoch", 120)
    assert _current_track_insight_proof({**subject, "expires_at": 140}, recording, 100, 115) == ("fixture-epoch", 124)
    assert _current_track_insight_proof(subject, recording, 100, 120) is None
    assert _current_track_insight_proof(subject, recording[:-1] + "b", 100, 115) is None
    for invalid in ({"schema_version": True}, {"expires_in": 31}, {"expires_at": float("inf")}, {"observation_id": ""}):
        assert _current_track_insight_proof({**subject, **invalid}, recording, 100, 115) is None


@pytest.mark.parametrize("failure", [None, "timeout", "rate_limit", "forbidden", "wrong_track", "expired_timeout"])
def test_qualified_track_insight_clears_at_expiry_and_rejects_replayed_observation(tmp_path: Path, failure: str | None) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    owner = backend.djSession
    backend.cfg.ha_url = "http://fixture.invalid"
    backend.cfg.paired, backend.cfg.device_token = True, "fixture-token"
    owner.transport.track_insight_capabilities = Mock(return_value={
        "capabilities": {"current_track_insight_subject_v1": True},
        "contract_versions": {"current_track_insight_subject": 1},
    })
    owner._clock = Mock()
    owner._clock.now.return_value = 100
    recording = "spotify:track:" + "a" * 22
    backend.playback = Playback(title="Track", uri=recording, is_playing=True)
    backend._persist_backend_summary = Mock()
    backend.client.track_insight = Mock()
    backend.client.current_track_insight = Mock(return_value={
        "success": True, "track": {"title": "Track"},
        "analysis": {"summary": "Qualified analysis", "basis": "qualified_credit_and_interpretation_v1",
                     "measured_audio": False, "verified_context": "Verified recording credit",
                     "source_attribution": {"provider": "Fixture", "license": "CC0-1.0",
                                            "url": "https://fixture.invalid/credit"}},
        "subject": {"schema_version": 1, "mode": "current", "media_identity": recording,
                    "observation_id": "original", "expires_in": 10, "expires_at": 120},
    })

    backend._track_insight_worker(backend.playback, backend._track_insight_scope(), force_refresh=False)
    assert backend.trackInsightTitle == "Track" and backend.trackInsightText
    owner.transport.track_insight_capabilities.assert_called_once_with(owner.transport.binding())

    if failure:
        original_deadline = backend._track_insight_deadline
        original_response = backend.client.current_track_insight.return_value
        owner._clock.now.return_value = original_deadline if failure == "expired_timeout" else original_deadline - 1
        if failure in {"timeout", "expired_timeout"}:
            backend.client.current_track_insight.side_effect = requests.Timeout("fixture")
        elif failure == "rate_limit":
            backend.client.current_track_insight.return_value = {"success": False, "error": "rate_limited"}
        elif failure == "forbidden":
            backend.client.current_track_insight.side_effect = ProfileContextError("invalid_profile", "fixture")
        else:
            backend.client.current_track_insight.return_value = {**original_response, "subject": {
                **original_response["subject"], "media_identity": "spotify:track:" + "b" * 22,
            }}
        backend._track_insight_worker(backend.playback, backend._track_insight_scope(), force_refresh=True)
        if failure not in {"timeout", "rate_limit"}:
            assert not backend.trackInsightText and not backend.trackInsightShareText
            assert backend._track_insight_deadline is None
            return
        assert backend.trackInsightText == "Qualified analysis"
        assert backend._track_insight_deadline == original_deadline
        assert not backend.trackInsightError and backend.trackInsightShareText
        backend.client.current_track_insight.side_effect = None
        backend.client.current_track_insight.return_value = original_response

    with patch("djconnect_pi.app.QGuiApplication.clipboard") as clipboard:
        assert backend.copyTrackInsight()
        shared = clipboard.return_value.setText.call_args.args[0]
        assert all(part in shared for part in (
            "Track", "Qualified analysis", "Verified recording credit", "CC0-1.0", "https://fixture.invalid/credit",
        ))
        owner._clock.now.return_value = 110
        assert not backend.copyTrackInsight()
        clipboard.return_value.setText.assert_called_once()
    backend._expire_track_insight()
    assert backend.trackInsightText == ""
    backend._track_insight_worker(backend.playback, backend._track_insight_scope(), force_refresh=True)
    assert backend.trackInsightText == ""
    backend.client.track_insight.assert_not_called()
    if failure is not None:
        return

    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    capabilities = owner.transport.track_insight_capabilities
    original_capabilities = capabilities.return_value
    capabilities.return_value = {}
    backend.client.current_track_insight.reset_mock()
    backend.renewTrackInsight()
    task = backend._run.call_args
    task.args[1]()
    task.kwargs["done"]()
    backend.client.track_insight.assert_not_called()
    backend.client.current_track_insight.assert_not_called()
    assert backend.trackInsightRenewalNeeded
    assert not backend.trackInsightText and not backend.trackInsightShareText

    capabilities.return_value = original_capabilities
    backend.client.current_track_insight.return_value["subject"]["observation_id"] = "new-observation"
    backend.renewTrackInsight()
    task = backend._run.call_args
    task.args[1]()
    task.kwargs["done"]()
    backend.client.current_track_insight.assert_called_once_with(force_refresh=False)
    assert backend.trackInsightText and backend._track_insight_deadline == 120
    assert not backend.trackInsightRenewalNeeded


@pytest.mark.parametrize("probe_fails", [False, True])
def test_first_track_insight_only_uses_legacy_after_a_confirmed_absence(tmp_path: Path, probe_fails: bool) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.ha_url = "http://fixture.invalid"
    backend.cfg.paired, backend.cfg.device_token = True, "fixture-token"
    backend.playback = Playback(title="Track", uri="spotify:track:" + "a" * 22, is_playing=True)
    backend._persist_backend_summary = Mock()
    transport = backend.djSession.transport
    transport.track_insight_capabilities = Mock(return_value={},
        side_effect=SessionError("offline") if probe_fails else None)
    backend.client.current_track_insight = Mock()
    backend.client.track_insight = Mock(return_value={"success": True, "track": {"title": "Track"}})

    backend._track_insight_worker(backend.playback, backend._track_insight_scope(), force_refresh=False)

    backend.client.current_track_insight.assert_not_called()
    if probe_fails:
        backend.client.track_insight.assert_not_called()
        assert backend.trackInsightError == backend.t("track_insight_retry")
    else:
        backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=False)


def test_confirmed_session_style_changes_reject_a_late_track_insight_result(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    owner = backend.djSession
    owner._caps = {"capabilities": {"current_track_insight_subject_v1": True},
                   "contract_versions": {"current_track_insight_subject": 1}}
    owner._clock = Mock()
    owner._clock.now.return_value = 100
    original = {"session_id": "fixture-session", "runtime_state": "active", "selected_mood": "groove", "mood_revision": 1}
    owner._session = original
    owner.changed.emit()
    recording = "spotify:track:" + "a" * 22
    backend.playback = Playback(title="Track", uri=recording, is_playing=True)
    backend._persist_backend_summary = Mock()
    backend.client.current_track_insight = Mock(return_value={
        "success": True, "track": {"title": "Track"}, "analysis": {"summary": "Old style"},
        "subject": {"schema_version": 1, "mode": "current", "media_identity": recording,
                    "observation_id": "original", "expires_in": 10, "expires_at": 110},
    })
    queued = []
    backend._trackInsightReady.disconnect(backend._apply_track_insight_data)
    backend._trackInsightReady.connect(queued.append)
    backend._track_insight_worker(backend.playback, backend._track_insight_scope(), force_refresh=False)
    assert len(queued) == 1
    owner._session = {**original, "mood_revision": 2}
    owner.changed.emit()
    owner._session = original
    owner.changed.emit()

    backend._apply_track_insight_data(queued[0])
    assert not backend.trackInsightTitle


def test_log_selection_can_only_copy_from_the_current_visible_snapshot(tmp_path, monkeypatch):
    ensure_app()
    config = tmp_path / "client.json"
    logfile = tmp_path / "client.log"
    logfile.write_text("old row\nlatest <b>café</b>\n", encoding="utf-8")
    save_config(config, Config(log_level="INFO", log_file=str(logfile)))
    backend = DJConnectBackend(config)
    clipboard = Mock()
    monkeypatch.setattr("djconnect_pi.app.QGuiApplication.clipboard", lambda: clipboard)

    backend.showLogs()
    revision = backend.logsRevision
    assert backend.copyLogSelection(0, revision, "<b>café</b>")
    clipboard.setText.assert_called_once_with("<b>café</b>")
    clipboard.reset_mock()

    backend.refreshLogs()
    assert not backend.copyLogSelection(0, revision, "<b>café</b>")
    assert not backend.copyLogSelection(1, backend.logsRevision, "<b>café</b>")
    assert not backend.copyLogSelection(0, backend.logsRevision, "")
    backend.hideLogs()
    assert not backend.copyLogSelection(0, backend.logsRevision, "<b>café</b>")
    clipboard.setText.assert_not_called()


@pytest.mark.parametrize("clear_fails", [False, True])
def test_switching_logging_off_clears_app_logs_and_hides_the_open_view(tmp_path, monkeypatch, clear_fails):
    ensure_app()
    config = tmp_path / "client.json"
    log_file = tmp_path / "client.log"
    save_config(config, Config(log_level="INFO", log_file=str(log_file)))
    log_paths = [log_file, *(tmp_path / f"client.log.{i}" for i in range(1, 4))]
    for path in log_paths:
        path.write_text("previous diagnostics")
    unrelated = tmp_path / "watchdog.log"
    unrelated.write_text("watchdog")
    backend = DJConnectBackend(config)
    logging_setup = Mock(return_value=log_file)
    monkeypatch.setattr("djconnect_pi.app.setup_logging", logging_setup)

    backend.showLogs()
    assert backend.logsVisible
    if clear_fails:
        clear = Mock(side_effect=PermissionError("fixture"))
        monkeypatch.setattr("djconnect_pi.app.clear_log_files", clear)

        assert not backend.setLogLevel("OFF")

        clear.assert_called_once_with(log_file)
        assert [call.args for call in logging_setup.call_args_list] == [
            (str(log_file), "OFF"), (str(log_file), "INFO"),
        ]
        assert backend.logLevel == load_config(config).log_level == "INFO"
        assert all(path.exists() for path in log_paths)
        assert backend.logsVisible
        return

    assert backend.setLogLevel("OFF")

    logging_setup.assert_called_once_with(str(log_file), "OFF")
    assert load_config(config).log_level == "OFF"
    assert not any(path.exists() for path in log_paths)
    assert unrelated.read_text() == "watchdog"
    assert not backend.logsVisible
    backend.showLogs()
    assert not backend.logsVisible


def test_clear_logs_erases_app_rotations_and_keeps_the_active_writer(tmp_path):
    ensure_app()
    config = tmp_path / "client.json"
    active = tmp_path / "client.log"
    save_config(config, Config(log_level="INFO", log_file=str(active)))
    active.write_text("Old app diagnostics")
    rotations = [tmp_path / f"client.log.{index}" for index in range(1, 4)]
    for rotation in rotations:
        rotation.write_text("Older app diagnostics")
    sibling = tmp_path / "client-api.log"
    sibling.write_text("Unrelated service diagnostics")
    backend = DJConnectBackend(config)
    backend.showLogs()
    previous_revision = backend.logsRevision
    with active.open("a") as writer:
        backend.clearLogs()
        assert active.read_text() == ""
        assert not any(rotation.exists() for rotation in rotations)
        assert not backend.logsText and backend.logsRevision > previous_revision
        assert backend.toastText == backend.t("logs_cleared")
        writer.write("Fresh app diagnostics")

    assert active.read_text() == "Fresh app diagnostics"
    assert sibling.read_text() == "Unrelated service diagnostics"
    assert backend.logsVisible and backend.logLevel == "INFO"


def test_backend_output_device_can_be_cleared_locally(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback.output_device = "Slaapkamer"
    calls: list[str] = []
    backend._run = lambda label, worker: calls.append(label)  # type: ignore[method-assign]

    backend.setOutputDevice("")

    assert backend.outputDevice == ""
    assert calls == []


def test_backend_output_device_worker_rolls_back_rejected_device(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback.output_device = "Woonkamer"
    backend.playback.output_devices = ("Woonkamer", "Keuken")

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            return {"playback": {"output_device": "Badkamer", "output_devices": ["Woonkamer", "Keuken"]}}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return HAClient(backend.cfg).playback_from_status(data)

    backend.client = FakeClient()  # type: ignore[assignment]

    with pytest.raises(Exception, match="Output device not available"):
        backend._set_output_worker("Badkamer", "Woonkamer")

    assert backend.outputDevice == "Woonkamer"


def test_backend_cached_output_device_failure_shows_friendly_message(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback.output_device = "Woonkamer"
    backend.playback.output_devices = ("Woonkamer", "Slaapkamer")
    backend.playback.output_device_details = (
        {"name": "Woonkamer", "value": "speaker-live"},
        {"name": "Slaapkamer", "value": "speaker-cached", "cached": True},
    )

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            raise DJConnectError("Spotify output unavailable")

    backend.client = FakeClient()  # type: ignore[assignment]
    with pytest.raises(DJConnectError):
        backend._set_output_worker("Slaapkamer", "Woonkamer")

    assert backend.outputDevice == "Woonkamer"
    assert backend.toastText == backend.tr_key("spotify_cached_output_unavailable")


def test_backend_refresh_deduplicates_without_global_busy_or_unchanged_config_signals(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.ha_url = "http://fixture.invalid"
    save_config(backend.config_path, backend.cfg)
    original = backend.config_path.stat()
    submit = backend._executor.submit = Mock()
    signals = Mock()
    backend.busyChanged.connect(signals.busy)
    backend.settingsChanged.connect(signals.settings)
    backend.controlVolumeChanged.connect(signals.volume)
    backend.client.command = Mock(return_value={})
    backend.client.status = Mock(return_value={})
    backend.client.playback_from_status = Mock(return_value=Playback(
        output_device="Fixture speaker", output_devices=("Fixture speaker",)))
    backend.playback = backend.client.playback_from_status.return_value

    backend.refresh()
    backend.refresh()
    submit.assert_called_once()
    submit.call_args.args[0]()
    assert backend.config_path.stat().st_ino == original.st_ino
    assert not signals.mock_calls

    def changed_summary(*args, **kwargs):
        backend.cfg.music_backend_revision = 3
        return {}

    backend.client.status.side_effect = changed_summary
    backend.refresh()
    assert submit.call_count == 2
    submit.call_args.args[0]()
    assert load_config(backend.config_path).music_backend_revision == 3
    signals.settings.assert_called_once()
    signals.busy.assert_not_called()


@pytest.mark.parametrize("stage", ["status", "devices", "supplementary"])
def test_playback_refresh_ignores_actual_https_reply_from_old_profile(tmp_path: Path, monkeypatch, stage):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
    ))
    backend = DJConnectBackend(path)
    backend.playback = Playback(title="Current track")
    calls = []

    def reply(_url, *, json, **_kwargs):
        route = json.get("command") or "supplementary"
        calls.append(route)
        if route == stage:
            backend.cfg.active_profile_id = "replacement"
        response = Mock(status_code=200, content=b"reply", history=[])
        response.json.return_value = {"success": True, "profile_id": "original",
                                      "playback": {"title": "Original profile track"}}
        return response

    monkeypatch.setattr(backend.client, "_try_websocket", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", reply)
    backend._refresh_worker()

    assert calls[-1] == stage
    assert backend.cfg.active_profile_id == "replacement"
    assert backend.title == "Current track"


def test_playback_refresh_keeps_a_new_authoritative_profile_resolution(tmp_path: Path, monkeypatch):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(ha_url="https://fixture.invalid", paired=True, device_token="fixture"))
    backend = DJConnectBackend(path)
    response = Mock(status_code=200, content=b"reply", history=[])
    response.json.return_value = {"success": True, "profile_id": "resolved",
                                  "playback": {"title": "Track from a newly resolved profile"}}
    post = Mock(return_value=response)
    monkeypatch.setattr(backend.client, "_try_websocket", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)

    backend._refresh_worker()

    post.assert_called_once()
    assert backend.cfg.active_profile_id == load_config(path).active_profile_id == "resolved"


def test_backend_refresh_loads_output_devices_when_status_omits_them(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    parser = HAClient(backend.cfg)
    calls: list[tuple[str, dict[str, object]]] = []
    statuses: list[object] = []

    class FakeClient:
        def command(self, command: str, *, scope_current, **payload: object) -> dict[str, object]:
            assert scope_current()
            calls.append((command, payload))
            if command == "status":
                return {"playback": {"title": "Song", "artist": "Artist"}}
            if command == "devices":
                return {"devices": [{"name": "Slaapkamer R + Slaapkamer L"}]}
            return {}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return parser.playback_from_status(data)

        def status(self, playback: object, queue_items: list[dict[str, object]] | None = None, *, scope_current) -> dict[str, object]:
            assert scope_current()
            statuses.append((playback, queue_items))
            return {"success": True}

    backend.client = FakeClient()  # type: ignore[assignment]
    backend._refresh_worker()

    assert [call[0] for call in calls] == ["status", "devices"]
    assert statuses
    assert statuses[0][0].output_devices == ("Slaapkamer R + Slaapkamer L",)
    assert statuses[0][1] == []


@pytest.mark.parametrize("succeeds", [True, False])
def test_status_refresh_stays_pending_until_gui_processes_readback(tmp_path: Path, succeeds: bool) -> None:
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(paired=True, device_token="test-token", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    observed = []
    backend.statusRefreshingChanged.connect(lambda: observed.append((backend.statusRefreshing, backend.playback.title)))

    def read_status():
        if not succeeds:
            raise DJConnectError("temporary status failure")
        backend._playbackReady.emit(Playback(title="Confirmed title"))

    backend._refresh_worker = read_status
    backend.refresh()
    backend.refresh()
    backend._executor.submit.assert_called_once()
    assert backend.statusRefreshing and not backend.busy
    worker = Thread(target=backend._executor.submit.call_args.args[0])
    worker.start()
    worker.join(timeout=3)
    assert not worker.is_alive()
    assert backend.statusRefreshing and backend.playback.title == ""
    QCoreApplication.processEvents()
    assert observed == [(True, ""), (False, "Confirmed title" if succeeds else "")]


def test_backend_refresh_replaces_local_output_list_with_latest_ha_list(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.playback.output_devices = ("Woonkamer", "Cached Old")
    backend.playback.output_device_details = (
        {"name": "Woonkamer", "value": "speaker-live"},
        {"name": "Cached Old", "value": "speaker-old", "cached": True},
    )
    parser = HAClient(backend.cfg)

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            if command == "status":
                return {
                    "playback": {
                        "title": "Song",
                        "artist": "Artist",
                        "output_device": "Woonkamer",
                        "output_devices": [{"name": "Woonkamer", "is_active": True}],
                    }
                }
            return {}

        def playback_from_status(self, data: dict[str, object]) -> Playback:
            return parser.playback_from_status(data)

        def status(self, playback: object, queue_items: list[dict[str, object]] | None = None, *, scope_current) -> dict[str, object]:
            assert scope_current()
            return {"success": True}

    backend.client = FakeClient()  # type: ignore[assignment]
    backend._refresh_worker()

    assert backend.playback.output_devices == ("Woonkamer",)
    assert backend.outputDeviceChoices == [{"name": "Woonkamer", "value": "Woonkamer", "is_active": True}]


def test_backend_refresh_caches_now_playing_artwork_before_render(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    parser = HAClient(backend.cfg)
    playback_updates: list[Playback] = []

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            if command == "status":
                return {"playback": {"title": "Song", "artist": "Artist", "image_url": "https://example.test/art.jpg"}}
            return {}

        def playback_from_status(self, data: dict[str, object]) -> Playback:
            return parser.playback_from_status(data)

        def status(self, playback: object, queue_items: list[dict[str, object]] | None = None, *, scope_current) -> dict[str, object]:
            assert scope_current()
            return {"success": True}

    monkeypatch.setattr("djconnect_pi.app.cached_image_url", lambda url, **kwargs: "file:///cache/art.jpg")
    backend._playbackReady.connect(lambda playback: playback_updates.append(playback))
    backend.client = FakeClient()  # type: ignore[assignment]

    backend._refresh_worker()

    assert playback_updates[-1].image_url == "file:///cache/art.jpg"


def test_scoped_artwork_skip_status_cannot_be_overwritten_by_an_older_poll(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.music_backend = "spotify_direct"
    before = backend._about_music_scope()
    backend.apply_artwork_skip_status(100, {"success": True, "backend_available": True, "music_backend_available": True,
        "music_backend": "spotify_direct", "music_backend_revision": backend.cfg.music_backend_revision,
        "playback": {"title": "New", "uri": "spotify:track:new", "is_playing": True, "has_playback": True,
                     "device": {"id": "speaker", "name": "Speaker", "active": True}}})
    item = backend.trackInsightPlaybackItemId
    subject = (None, 0, ("session", item, "", "spotify_direct", backend.cfg.music_backend_revision, "Speaker"), "speaker")
    assert backend.has_artwork_skip_status(99, subject)
    backend._apply_playback_status(Playback(title="Old"), before, 99, {})
    assert backend.playback.title == "New"
    backend.cfg.active_profile_id = "another-profile"
    backend._apply_playback_status(Playback(title="Old profile"), before, 101, {})
    assert backend.playback.title == "New"
    assert not backend.has_artwork_skip_status(99, subject)
    backend._apply_playback_status(Playback(title="New profile"), backend._about_music_scope(), 102, {})
    assert backend.playback.title == "New profile"


def test_backend_refresh_loads_active_output_device_when_status_omits_it(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    parser = HAClient(backend.cfg)
    statuses: list[object] = []

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            if command == "status":
                return {
                    "playback": {
                        "title": "Song",
                        "artist": "Artist",
                        "output_devices": [{"name": "Slaapkamer"}, {"name": "Tuin"}],
                    }
                }
            if command == "devices":
                return {"devices": [{"name": "Slaapkamer", "is_active": False}, {"name": "Tuin", "is_active": True}]}
            return {}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return parser.playback_from_status(data)

        def status(self, playback: object, queue_items: list[dict[str, object]] | None = None, *, scope_current) -> dict[str, object]:
            assert scope_current()
            statuses.append(playback)
            return {"success": True}

    backend.client = FakeClient()  # type: ignore[assignment]
    backend._refresh_worker()

    assert statuses
    assert statuses[0].output_device == "Tuin"
    assert statuses[0].output_devices == ("Slaapkamer", "Tuin")


def test_backend_refresh_preserves_selected_output_device_when_status_omits_it(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    backend.playback.output_device = "Keuken"
    parser = HAClient(backend.cfg)
    statuses: list[object] = []

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            if command == "status":
                return {"playback": {"title": "Song", "artist": "Artist"}}
            if command == "devices":
                return {"devices": [{"name": "Woonkamer"}, {"name": "Keuken"}]}
            return {}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return parser.playback_from_status(data)

        def status(self, playback: object, queue_items: list[dict[str, object]] | None = None, *, scope_current) -> dict[str, object]:
            assert scope_current()
            statuses.append(playback)
            return {"success": True}

    backend.client = FakeClient()  # type: ignore[assignment]
    backend._refresh_worker()

    assert statuses
    assert statuses[0].output_device == "Keuken"
    assert statuses[0].output_devices == ("Woonkamer", "Keuken")


@pytest.mark.parametrize("screen, slot, items", [
    ("queue", "loadQueue", "queueItems"),
    ("playlists", "loadPlaylists", "playlistItems"),
])
def test_media_list_demo_and_unpaired_never_dispatch(tmp_path: Path, screen, slot, items) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    backend.client.command = Mock()
    load = getattr(backend, slot)

    load()
    assert not getattr(backend, items)
    assert screen not in backend._media_loads_in_flight
    backend.enterDemoMode()
    load()
    assert getattr(backend, items)
    backend._executor.submit.assert_not_called()
    backend.client.command.assert_not_called()


@pytest.mark.parametrize("kind", ["queue", "playlists"])
@pytest.mark.parametrize("outcome", ["empty", "rejected", "missing", "malformed"])
def test_manual_media_list_refresh_reports_outcome(tmp_path, kind, outcome):
    ensure_app()
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(paired=True, device_token="fixture", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(config_path)
    backend._executor.submit = Mock()
    setattr(backend, f"_{'queue' if kind == 'queue' else 'playlist'}_items", [{"title": "Previous list"}])
    responses = {
        "empty": {"success": True, kind: []},
        "rejected": {"success": False, kind: []},
        "missing": {"success": True},
        "malformed": {"success": True, kind: {"unexpected": []}},
    }
    backend.client.command = Mock(return_value=responses[outcome])
    failure = outcome != "empty"
    refresh = backend.loadQueue if kind == "queue" else backend.loadPlaylists
    failed_property = "queueLoadFailed" if kind == "queue" else "playlistsLoadFailed"

    refresh(True)
    assert not getattr(backend, failed_property)
    assert backend.toastText == backend.t("refreshing") and backend.toastIcon == kind
    backend._executor.submit.call_args.args[0]()

    items = backend.queueItems if kind == "queue" else backend.playlistItems
    assert items == ([{"title": "Previous list"}] if failure else [])
    assert getattr(backend, failed_property) is failure
    assert backend.toastText == backend.t(f"{kind}_{'update_failed' if failure else 'updated'}")
    assert backend.toastIcon == kind


def test_media_list_requests_coalesce_per_list_and_release_after_failure(tmp_path: Path) -> None:
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(paired=True, device_token="test-token", ha_url="http://fixture.invalid"))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend.client.command = Mock(side_effect=DJConnectError("temporary fixture failure"))

    backend.loadQueue()
    backend.loadQueue()
    backend.loadPlaylists()
    backend.loadPlaylists()
    assert backend._executor.submit.call_count == 2
    assert backend._media_loads_in_flight == {"queue", "playlists"}

    queue_job, playlist_job = [call.args[0] for call in backend._executor.submit.call_args_list]
    queue_job()
    backend.client.command.assert_called_once_with("queue", limit=100, scope_current=ANY)
    assert backend._media_loads_in_flight == {"playlists"}

    backend.loadQueue()
    backend.loadPlaylists()
    assert backend._executor.submit.call_count == 3

    playlist_job()
    assert backend.client.command.call_args.args == ("playlists",)
    assert backend._media_loads_in_flight == {"queue"}
    backend._executor.submit.call_args.args[0]()
    assert not backend._media_loads_in_flight


@pytest.mark.parametrize("kind", ["queue", "playlists"])
@pytest.mark.parametrize("change_during_send", [False, True])
def test_media_list_reads_cannot_restore_an_old_profile(tmp_path: Path, monkeypatch, kind, change_during_send):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
    ))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend._cache_media_artwork_async = Mock()

    def change_profile():
        backend.cfg.active_profile_id = "replacement"

    def return_to_https(*_args, **_kwargs):
        if not change_during_send:
            change_profile()

    def reply(*_args, **_kwargs):
        change_profile()
        response = Mock(status_code=200, content=b"reply")
        response.json.return_value = {"success": True, "profile_id": "original",
                                      kind: [{"name": "Original list", "uri": "spotify:playlist:fixture"}]}
        return response

    monkeypatch.setattr(backend.client, "_try_websocket", return_to_https)
    post = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    load = backend.loadQueue if kind == "queue" else backend.loadPlaylists
    load()
    backend._executor.submit.call_args.args[0]()

    assert post.call_count == int(change_during_send)
    assert backend.cfg.active_profile_id == "replacement"
    assert not backend.queueItems and not backend.playlistItems
    assert not backend.queueLoading and not backend.playlistsLoading
    backend._cache_media_artwork_async.assert_not_called()


def test_backend_queue_request_is_limited_to_100_items(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[tuple[str, dict[str, object]]] = []

    class FakeClient:
        def command(self, command: str, *, scope_current, **payload: object) -> dict[str, object]:
            assert scope_current()
            calls.append((command, payload))
            return {"queue": {"items": []}}

    backend.client = FakeClient()  # type: ignore[assignment]
    backend._load_queue_worker()

    assert calls == [("queue", {"limit": 100})]


def test_backend_queue_item_worker_sends_direct_uri_without_required_context(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    parser = HAClient(backend.cfg)
    calls: list[tuple[str, dict[str, object]]] = []
    backend._refresh_worker = lambda: None  # type: ignore[method-assign]

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            calls.append((command, payload))
            return {"playback": {"title": "Episode"}}

        def playback_from_status(self, data: dict[str, object]) -> Playback:
            return parser.playback_from_status(data)

    backend.client = FakeClient()  # type: ignore[assignment]

    backend._play_media_item_worker(
        "play_context_at",
        media_item_payload("play_context_at", {"title": "Episode", "uri": "spotify:episode:episode-1"}),
    )

    assert calls == [
        (
            "play_context_at",
            {
                "value": {
                    "uri": "spotify:episode:episode-1",
                    "title": "Episode",
                },
                "play": True,
            },
        ),
    ]


@pytest.mark.parametrize("command", ["play_context_at", "start_playlist"])
def test_media_command_ack_waits_for_playback_status_without_clearing_current_track(tmp_path: Path, command: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback = Playback(title="Current track")
    backend.client.command = Mock(return_value={"success": True})
    backend.client.playback_from_status = Mock()
    backend._refresh_worker = Mock()
    backend._load_queue_worker = Mock()

    assert backend._play_media_item_worker(command, {"value": "fixture:uri"})

    assert backend.title == "Current track"
    backend.client.playback_from_status.assert_not_called()
    backend._refresh_worker.assert_not_called()
    backend._load_queue_worker.assert_not_called()


@pytest.mark.parametrize("command", ["play_context_at", "start_playlist"])
@pytest.mark.parametrize("context_change", [None, "profile", "session", "shutdown"])
def test_media_start_reads_after_provider_transition(tmp_path, monkeypatch, command, context_change):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    backend.playback = Playback(title="Previous track")
    timer = Mock()
    reads = []
    wakes = []
    backend.temporaryWakeRequested.connect(lambda _seconds, navigate: wakes.append(navigate))
    backend.client.command = Mock(return_value={"success": True})

    def read_queue(*, ticket):
        reads.append(("queue", ticket))

    def read_status(*, ticket):
        reads.append(("status", ticket))
        backend._apply_playback(Playback(title="Selected track", is_playing=True))

    monkeypatch.setattr(QTimer, "singleShot", timer)
    backend._load_queue_worker = read_queue
    backend._refresh_worker = read_status
    ticket = backend._private_read_context()

    backend.playMediaItem(command, "spotify:track:fixture")
    backend._executor.submit.call_args.args[0]()

    delay, owner, read_back = timer.call_args.args
    assert delay == 1100 and owner is backend
    backend.client.command.assert_called_once()
    assert backend.mediaPlaybackBusy and not backend.busy and reads == []
    assert backend.title == "Previous track"
    backend.playMediaItem(command, "spotify:track:duplicate")
    backend._executor.submit.assert_called_once()

    unrelated = Mock(side_effect=lambda: backend._apply_playback(Playback(title="Previous track")))
    backend._run("unrelated", unrelated, interactive=False)
    backend._executor.submit.call_args.args[0]()
    unrelated.assert_called_once()
    assert backend.mediaPlaybackBusy and reads == []

    if context_change == "profile":
        backend.cfg.active_profile_id = "another"
    elif context_change == "session":
        backend.djSession._loaded = True
        backend.djSession._session = {"session_id": "replacement", "runtime_state": "active"}
    elif context_change == "shutdown":
        backend.shutdown()
    read_back()
    if context_change:
        assert backend._executor.submit.call_count == 2
        assert reads == []
        assert backend.title == "Previous track"
    else:
        assert backend._executor.submit.call_count == 3 and backend.mediaPlaybackBusy
        backend._executor.submit.call_args.args[0]()
        assert reads == [("queue", ticket), ("status", ticket)]
        assert backend.title == "Selected track"
        assert wakes == [command != "play_context_at"]
    backend.client.command.assert_called_once()
    assert not backend.mediaPlaybackBusy


@pytest.mark.parametrize(("command", "notice_key"), [
    ("play_context_at", "media_track_start_failed"),
    ("start_playlist", "media_playlist_start_failed"),
])
def test_media_command_rejection_preserves_current_track(tmp_path: Path, command: str, notice_key: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback = Playback(title="Current track")
    backend.client.command = Mock(return_value={"success": False, "playback": {"title": "Unconfirmed track"}})
    backend._persist_backend_summary = Mock()
    backend._refresh_worker = Mock()
    backend._load_queue_worker = Mock()

    backend._play_media_item_worker(command, {"value": "fixture:uri"})

    assert backend.title == "Current track"
    assert backend.toastText == backend.t(notice_key)
    backend._refresh_worker.assert_not_called()
    backend._load_queue_worker.assert_not_called()


@pytest.mark.parametrize("reply", [
    {}, {"action_outcome": {"state": "unknown"}}, {"success": "true", "playback": {"title": "Unconfirmed track"}},
])
def test_media_command_missing_confirmation_preserves_current_track(tmp_path: Path, reply: dict) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.playback = Playback(title="Current track")
    backend.client.command = Mock(return_value=reply)
    backend.client.playback_from_status = Mock()
    backend._refresh_worker = Mock()
    backend._load_queue_worker = Mock()

    backend._play_media_item_worker("start_playlist", {"value": "fixture:uri"})

    assert backend.title == "Current track"
    assert backend.toastText == backend.t("session_uncertain")
    backend.client.command.assert_called_once()
    backend.client.playback_from_status.assert_not_called()
    backend._refresh_worker.assert_not_called()
    backend._load_queue_worker.assert_not_called()


@pytest.mark.parametrize("switch_during_request", [False, True])
def test_media_start_from_an_old_profile_cannot_change_playback(tmp_path: Path, switch_during_request: bool) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.active_profile_id = "original"
    backend.playback = Playback(title="Current track")
    backend._executor.submit = Mock()
    backend._refresh_worker = Mock()
    backend._load_queue_worker = Mock()

    def read(*_args, **_kwargs):
        backend.cfg.active_profile_id = "another"
        return {"success": True, "playback": {"title": "Previous profile track"}}

    backend.client.command = Mock(side_effect=read)
    backend.playMediaItem("start_playlist", json.dumps({"uri": "spotify:playlist:fixture"}))
    if not switch_during_request:
        backend.cfg.active_profile_id = "another"
    backend._executor.submit.call_args.args[0]()

    assert backend.client.command.call_count == int(switch_during_request)
    assert backend.title == "Current track"
    assert not backend.mediaPlaybackBusy
    backend._refresh_worker.assert_not_called()
    backend._load_queue_worker.assert_not_called()


@pytest.mark.parametrize("change_during_send", [False, True])
def test_https_media_start_cannot_restore_an_old_profile(tmp_path: Path, monkeypatch, change_during_send):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
    ))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend.playback = Playback(title="Current track")

    def change_profile():
        backend.cfg.active_profile_id = "replacement"

    def return_to_https(*_args, **_kwargs):
        if not change_during_send:
            change_profile()

    def reply(*_args, **_kwargs):
        change_profile()
        response = Mock(status_code=200, content=b"reply")
        response.json.return_value = {
            "success": True, "profile_id": "original", "playback": {"title": "Original profile track"},
        }
        return response

    monkeypatch.setattr(backend.client, "_try_websocket", return_to_https)
    post = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    timer = Mock()
    with patch.object(QTimer, "singleShot", timer):
        backend.playMediaItem("start_playlist", "spotify:playlist:fixture")
        backend._executor.submit.call_args.args[0]()

    assert post.call_count == int(change_during_send)
    assert backend.cfg.active_profile_id == "replacement"
    assert backend.title == "Current track"
    assert not backend.mediaPlaybackBusy
    timer.assert_not_called()


def test_backend_queue_item_play_uses_play_context_at_command(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    parser = HAClient(backend.cfg)
    calls: list[tuple[str, dict[str, object]]] = []
    runs: list[str] = []
    backend._refresh_worker = Mock()

    def run_now(status: str, worker, **_: object) -> None:
        runs.append(status)
        worker()

    class FakeClient:
        def command(self, command: str, *, scope_current, **payload: object) -> dict[str, object]:
            assert scope_current()
            calls.append((command, payload))
            return {"playback": {"title": "Queued Track"}}

        def playback_from_status(self, data: dict[str, object]) -> Playback:
            return parser.playback_from_status(data)

    backend._run = run_now  # type: ignore[method-assign]
    backend.client = FakeClient()  # type: ignore[assignment]

    backend.playMediaItem(
        "play_context_at",
        json.dumps({"title": "Queued Track", "uri": "spotify:track:track-1", "index": 2}),
    )

    assert runs == ["play_context_at"]
    assert calls == [
        (
            "play_context_at",
            {
                "value": {
                    "uri": "spotify:track:track-1",
                    "title": "Queued Track",
                    "index": 2,
                },
                "play": True,
                "expected_session_id": "",
            },
        ),
    ]


def test_backend_media_item_play_does_not_navigate_to_now_playing(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    parser = HAClient(backend.cfg)
    wakes: list[tuple[int, bool]] = []
    backend.temporaryWakeRequested.connect(lambda seconds, navigate: wakes.append((seconds, navigate)))
    backend._refresh_worker = Mock()

    def run_now(status: str, worker, **_: object) -> None:
        worker()

    class FakeClient:
        def command(self, command: str, **payload: object) -> dict[str, object]:
            return {"playback": {"title": "Queued Track", "artist": "Artist", "playing": True}}

        def playback_from_status(self, data: dict[str, object]) -> Playback:
            return parser.playback_from_status(data)

    backend._run = run_now  # type: ignore[method-assign]
    backend.client = FakeClient()  # type: ignore[assignment]

    backend.playMediaItem(
        "play_context_at",
        json.dumps({"title": "Queued Track", "uri": "spotify:track:track-1", "index": 2}),
    )
    QCoreApplication.processEvents()

    assert wakes == [(10, False)]


def test_playlist_start_reads_back_playback_even_if_the_command_returns_a_track(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.client.command = Mock(return_value={"success": True, "playback": {"title": "Old track"}})
    backend._executor.submit = Mock()
    backend._load_queue_worker = Mock(side_effect=DJConnectError("queue temporarily unavailable"))
    backend._refresh_worker = Mock()
    timer = Mock()
    monkeypatch.setattr(QTimer, "singleShot", timer)

    backend.playMediaItem("start_playlist", json.dumps({"uri": "spotify:playlist:fixture"}))
    ticket = backend._private_read_context()
    backend._executor.submit.call_args.args[0]()
    timer.call_args.args[2]()
    backend._executor.submit.call_args.args[0]()

    backend.client.command.assert_called_once()
    backend._load_queue_worker.assert_called_once_with(ticket=ticket)
    backend._refresh_worker.assert_called_once_with(ticket=ticket)


@pytest.mark.parametrize("command", ["play_context_at", "start_playlist"])
def test_media_start_ack_does_not_replace_newer_independent_playback(tmp_path, command):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    timer = Mock()

    def command_reply(*_args, **_kwargs):
        backend._apply_playback_status(Playback(title="Newer playback"), backend._about_music_scope(),
                                       time.monotonic(), {"success": True})
        return {"success": True, "playback": {"title": "Previous playback"}}

    backend.client.command = Mock(side_effect=command_reply)
    with patch.object(QTimer, "singleShot", timer):
        backend.playMediaItem(command, "spotify:track:fixture")
        backend._executor.submit.call_args.args[0]()
    assert backend.title == "Newer playback"
    assert timer.call_args.args[0] == 1100
    backend.client.command.assert_called_once()
    backend.shutdown()


def test_backend_playlists_are_emitted_before_artwork_cache(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    calls: list[tuple[str, dict[str, object]]] = []
    emitted: list[tuple[str, list[dict[str, object]]]] = []
    submitted: list[object] = []
    backend._mediaListReady.connect(lambda kind, items, _ticket: emitted.append((kind, items)))
    monkeypatch.setattr("djconnect_pi.app.prepare_media_artwork", lambda items: items)

    class FakeExecutor:
        def submit(self, worker):
            submitted.append(worker)

    class FakeClient:
        def command(self, command: str, *, scope_current, **payload: object) -> dict[str, object]:
            assert scope_current()
            calls.append((command, payload))
            return {"playlists": [{"name": "Friday Night", "uri": "spotify:playlist:1", "image_url": "https://example.test/a.jpg"}]}

    backend._executor = FakeExecutor()  # type: ignore[assignment]
    backend.client = FakeClient()  # type: ignore[assignment]

    backend._load_playlists_worker()

    assert calls == [("playlists", {"limit": 100})]
    assert emitted[0][0] == "playlists"
    assert emitted[0][1][0]["title"] == "Friday Night"
    assert emitted[0][1][0]["imageUrl"] == "https://example.test/a.jpg"
    assert submitted


def test_backend_artwork_cache_is_limited_and_deduplicated(tmp_path: Path, monkeypatch) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    submitted: list[object] = []
    processed_lengths: list[int] = []

    def fake_prepare(items: list[dict[str, object]]) -> list[dict[str, object]]:
        processed_lengths.append(len(items))
        return items

    class FakeExecutor:
        def submit(self, worker):
            submitted.append(worker)

    backend._executor = FakeExecutor()  # type: ignore[assignment]
    monkeypatch.setattr("djconnect_pi.app.prepare_media_artwork", fake_prepare)
    items = [{"title": f"Item {index}", "imageUrl": f"https://example.test/{index}.jpg"} for index in range(40)]

    backend._cache_media_artwork_async("playlists", items)
    backend._cache_media_artwork_async("playlists", items)

    assert len(submitted) == 1
    submitted[0]()
    assert processed_lengths == [6]


def test_delayed_queue_artwork_cannot_replace_a_newer_queue_snapshot(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    original = [{"title": "Earlier track"}]
    ticket = backend._private_read_context()
    backend._mediaListReady.emit("queue", original, ticket)
    backend._mediaArtworkReady.emit("queue", original, [{"title": "Earlier track", "imageUrl": "file:///cached"}])
    assert backend.queueItems[0]["imageUrl"] == "file:///cached"
    backend._mediaListReady.emit("queue", [{"title": "Updated track"}], ticket)
    backend._mediaArtworkReady.emit("queue", original, [{"title": "Earlier track", "imageUrl": "file:///cached"}])
    assert backend.queueItems == [{"title": "Updated track"}]


@pytest.mark.parametrize("kind", ["queue", "playlists"])
def test_equivalent_media_reads_do_not_republish_but_advance_artwork_identity(tmp_path: Path, kind: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    ticket = backend._private_read_context()
    changed = Mock()
    backend.mediaListsChanged.connect(changed)
    original = [{"title": "Track", "imageUrl": "file:///original"}]
    equivalent = [original[0].copy()]
    backend._mediaListReady.emit(kind, original, ticket)
    backend._mediaListReady.emit(kind, equivalent, ticket)
    changed.assert_called_once_with()

    cached = [{"title": "Track", "imageUrl": "file:///cache"}]
    backend._mediaArtworkReady.emit(kind, original, cached)
    changed.assert_called_once_with()
    backend._mediaArtworkReady.emit(kind, equivalent, cached)
    assert changed.call_count == 2

    backend.cfg.active_profile_id = "different"
    backend._clear_profile_scoped_caches()
    backend._mediaListReady.emit(kind, original, ticket)
    backend._mediaArtworkReady.emit(kind, equivalent, cached)
    assert backend.queueItems == backend.playlistItems == [] and changed.call_count == 3
    backend.shutdown()


def test_media_lists_and_queued_readbacks_are_withdrawn_on_profile_change(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.active_profile_id = "original"
    ticket = backend._private_read_context()
    old_rows = [{"title": "Original list"}]
    for kind in ("queue", "playlists"):
        backend._mediaListReady.emit(kind, old_rows, ticket)
    assert backend.queueItems == old_rows and backend.playlistItems == old_rows

    backend.cfg.active_profile_id = "different"
    backend._clear_profile_scoped_caches()
    for kind in ("queue", "playlists"):
        backend._mediaListReady.emit(kind, old_rows, ticket)
    assert backend.queueItems == [] and backend.playlistItems == []


def test_backend_skips_duplicate_media_loads_while_in_flight(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "token"
    calls: list[tuple[str, object, object]] = []

    def fake_run(label: str, worker, done=None, *, interactive=True) -> None:
        assert not interactive
        calls.append((label, worker, done))

    backend._run = fake_run  # type: ignore[method-assign]
    backend._sync_config_from_disk = lambda: None  # type: ignore[method-assign]

    backend.loadQueue()
    backend.loadQueue()
    backend.loadPlaylists()
    backend.loadPlaylists()

    assert len(calls) == 2
    assert not backend.toastVisible
    assert backend.queueLoading and backend.playlistsLoading
    assert calls[0][0] == backend.t("queue")
    assert calls[1][0] == backend.t("playlists")

    assert calls[0][2] is not None
    calls[0][2]()  # type: ignore[operator]
    assert not backend.queueLoading and backend.playlistsLoading
    backend.loadQueue()

    assert len(calls) == 3


def test_media_play_during_unrelated_busy_state_dispatches_once(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    backend._play_media_item_worker = Mock(side_effect=DJConnectError("fixture failure"))
    item = json.dumps({"uri": "spotify:track:fixture"})

    backend._set_busy(True)
    backend.playMediaItem("play_context_at", item)
    backend.playMediaItem("play_context_at", item)
    assert backend.mediaPlaybackBusy
    backend._executor.submit.assert_called_once()

    backend._executor.submit.call_args.args[0]()
    assert not backend.mediaPlaybackBusy
    backend._play_media_item_worker.assert_called_once()


@pytest.mark.parametrize("kind", ["queue", "playlists"])
@pytest.mark.parametrize("changed", [False, True])
def test_queued_media_start_revalidates_its_selected_list_item(tmp_path, kind, changed):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    backend._play_media_item_worker = Mock(return_value=False)
    if kind == "queue":
        command = "play_context_at"
        row = {"uri": "spotify:track:chosen", "contextUri": "spotify:playlist:source", "index": 4}
        changed_row = {**row, "uri": "spotify:track:replacement"}
    else:
        command = "start_playlist"
        row = {"uri": "spotify:playlist:chosen"}
        changed_row = {"uri": "spotify:playlist:replacement"}
    backend._apply_media_list(kind, [row])
    backend.playMediaItem(command, json.dumps(row), True)
    backend._apply_media_list(kind, [changed_row if changed else {**row, "imageUrl": "file:///local-cover.jpg"}])
    backend._executor.submit.call_args.args[0]()
    assert backend._play_media_item_worker.call_count == (0 if changed else 1)
    assert not backend.mediaPlaybackBusy
    backend.shutdown()


@pytest.mark.parametrize("command", ["start_playlist", "play_context_at"])
def test_queued_media_start_cannot_switch_to_a_replacement_session(tmp_path, command):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    backend.client.command = Mock()
    owner = backend.djSession
    owner._loaded = True
    owner._session = {"session_id": "original", "runtime_state": "active"}

    backend.playMediaItem(command, "spotify:playlist:fixture" if command == "start_playlist" else "spotify:track:fixture")
    backend._executor.submit.assert_called_once()
    owner._session = {"session_id": "replacement", "runtime_state": "active"}
    backend._executor.submit.call_args.args[0]()

    backend.client.command.assert_not_called()
    assert not backend.mediaPlaybackBusy
    backend.shutdown()


@pytest.mark.parametrize(("initial_positions", "new_positions", "expected_position"), [
    ([4], [5], 5),
    ([4], [5, 6], None),
    ([4], [4, 5], 4),
    ([4, 9], [9], None),
    ([4, 9], [4], 4),
])
def test_queued_playback_follows_a_moved_track_only_when_its_position_is_known(
        tmp_path, initial_positions, new_positions, expected_position):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    backend._play_media_item_worker = Mock(return_value=False)
    row = {"uri": "spotify:track:chosen", "contextUri": "spotify:playlist:source", "index": 4}
    backend._apply_media_list("queue", [{**row, "index": position} for position in initial_positions])
    backend.playMediaItem("play_context_at", json.dumps(row), True)
    backend._apply_media_list("queue", [{**row, "index": position} for position in new_positions])
    backend._executor.submit.call_args.args[0]()
    if expected_position is None:
        backend._play_media_item_worker.assert_not_called()
    else:
        backend._play_media_item_worker.assert_called_once()
        assert backend._play_media_item_worker.call_args.args[1]["value"]["index"] == expected_position
    backend.shutdown()


def test_backend_shuffle_and_repeat_dispatch_commands(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture-token"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend._apply_playback(Playback(output_device="Kitchen", output_device_id="speaker", output_device_active=True))
    backend._executor.submit = Mock()
    backend.client.command = Mock(side_effect=[
        {"success": False, "playback": {"shuffle": True, "title": "Rejected snapshot"}},
        *[{"success": True}] * 4,
    ])
    backend.djSession.transport.playback_status = Mock(side_effect=[
        {"success": True, "playback": {mode: value, "device": {"id": "speaker", "active": True}}}
        for mode, value in (("shuffle", True), ("repeat_state", "track"), ("repeat_state", "context"), ("repeat_state", "off"))
    ])
    original_title = backend.title

    backend.toggleShuffle()
    assert backend.playbackModePending and backend.shuffle is True
    assert backend.playback.shuffle is False
    backend.toggleShuffle()
    backend._executor.submit.assert_called_once()
    backend._executor.submit.call_args.args[0]()
    assert not backend.playbackModePending
    assert backend.shuffle is False
    assert backend.title == original_title
    assert backend.toastText == backend.tr_key("command_failed")
    backend._executor.submit = lambda worker: worker()
    backend.toggleShuffle()
    assert backend.shuffle is True
    backend.cycleRepeat()
    assert backend.repeat == "track"
    backend.cycleRepeat()
    assert backend.repeat == "context"
    backend.cycleRepeat()
    backend.setPlaybackRepeatMode("unknown")
    assert backend.repeat == "off"

    assert backend.client.command.call_args_list == [
        call("set_shuffle", value=True, scope_current=ANY),
        call("set_shuffle", value=True, scope_current=ANY),
        call("set_repeat", value="track", scope_current=ANY),
        call("set_repeat", value="context", scope_current=ANY),
        call("set_repeat", value="off", scope_current=ANY),
    ]
    assert backend.djSession.transport.playback_status.call_count == 4


@pytest.mark.parametrize("outcome", [
    "confirmed", "delayed", "stale", "other_output", "missing_output", "wrong_backend",
    "malformed_revision", "invalid_mode", "offline", "late_scope",
])
@pytest.mark.parametrize(("mode", "previous", "value"), [("shuffle", False, True), ("repeat", "off", "track")])
def test_playback_mode_confirmation_is_bound_to_the_observed_output(
    tmp_path: Path, monkeypatch, outcome: str, mode: str, previous: bool | str, value: bool | str,
) -> None:
    ensure_app()
    monkeypatch.setattr("djconnect_pi.app.MODE_CONFIRMATION_DELAY", 0)
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture-token"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_revision = 4
    playback = Playback(output_device="Kitchen", output_device_id="speaker-a", output_device_active=True)
    backend._apply_playback(playback)
    backend._run = Mock()
    backend.client.command = Mock(return_value={"success": True, "playback": {
        mode: value, "device": {"id": "speaker-a", "active": True},
    }})
    transport = backend.djSession.transport
    reads = 0

    def observe(binding):
        nonlocal reads
        reads += 1
        assert binding == transport.binding()
        assert backend.playbackModePending and getattr(backend, mode) == value
        assert getattr(backend.playback, mode) == previous
        if outcome == "offline":
            raise SessionError("offline")
        observed = previous if outcome == "stale" or (outcome == "delayed" and reads == 1) else value
        if outcome == "invalid_mode":
            observed = 1 if mode == "shuffle" else "unexpected"
        outputs = {"other_output": "speaker-b", "missing_output": None}
        return {
            "success": True, "music_backend": "music_assistant" if outcome == "wrong_backend" else "spotify_direct",
            "music_backend_revision": True if outcome == "malformed_revision" else 4,
            "playback": {mode: observed, "device": {"id": outputs.get(outcome, "speaker-a"), "active": True}},
        }

    transport.playback_status = Mock(side_effect=observe)

    if mode == "shuffle":
        backend.toggleShuffle()
    else:
        backend.cycleRepeat()
    assert backend.playbackModePending
    action = backend._run.call_args
    action.args[1]()
    if outcome == "late_scope":
        backend._apply_playback(replace(playback, output_device_id="speaker-b"))
    action.kwargs["done"]()
    assert not backend.playbackModePending
    assert getattr(backend, mode) == (value if outcome in {"confirmed", "delayed"} else previous)
    assert reads == (2 if outcome in {"delayed", "stale"} else 1)
    if outcome not in {"confirmed", "delayed", "late_scope"}:
        assert backend.toastText == backend.tr_key("session_uncertain")
    backend.client.command.assert_called_once_with(f"set_{mode}", value=value, scope_current=ANY)


@pytest.mark.parametrize("mode", ["shuffle", "repeat"])
@pytest.mark.parametrize("change_during_send", [False, True])
def test_playback_modes_cannot_restore_an_old_profile(tmp_path: Path, monkeypatch, mode, change_during_send):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
        music_backend="spotify_direct", music_backend_available=True,
    ))
    backend = DJConnectBackend(path)
    backend._apply_playback(Playback(title="Current track", uri="fixture:current",
                                     output_device="Original", output_device_id="before", output_device_active=True))
    backend._run = Mock()
    backend.djSession.transport.playback_status = Mock(return_value={})

    def change_profile():
        backend.cfg.active_profile_id = "replacement"

    def return_to_https(*_args, **_kwargs):
        if not change_during_send:
            change_profile()

    def reply(*_args, **_kwargs):
        change_profile()
        response = Mock(status_code=200, content=b"reply", history=[])
        response.json.return_value = {"success": True, "profile_id": "original"}
        return response

    monkeypatch.setattr(backend.client, "_try_websocket", return_to_https)
    post = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    if mode == "shuffle":
        backend.toggleShuffle()
    else:
        backend.cycleRepeat()
    task = backend._run.call_args
    task.args[1]()
    task.kwargs["done"]()

    assert post.call_count == int(change_during_send)
    assert backend.cfg.active_profile_id == "replacement"
    assert not backend.playbackModePending and not backend.shuffle and backend.repeat == "off"
    backend.djSession.transport.playback_status.assert_not_called()


def test_shared_settings_quick_controls_do_not_persist_or_optimistically_confirm(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture-token"
    backend._shared_settings.managed = True
    backend._shared_settings_state = {"values": {"mood": "chill"}, "available": True}
    before = backend.config_path.read_bytes()
    backend._executor.submit = Mock()
    backend._session_executor.submit = backend._executor.submit
    backend._question_executor.submit = backend._executor.submit
    backend.setMoodValue(95)
    assert backend.moodValue == 0
    assert backend.config_path.read_bytes() == before
    assert backend.sharedSettingsBusy is True
    assert backend.sharedSettings["values"]["mood"] == "chill"
    backend.shutdown()


def test_shared_settings_delayed_old_profile_result_is_discarded(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    old_context = backend._shared_settings.context()
    old_epoch = backend._shared_settings_epoch
    backend.cfg.active_profile_id = "replacement"
    backend._invalidate_shared_settings_if_context_changed()
    backend._apply_shared_settings({"epoch": old_epoch, "context": old_context,
                                    "projection": {"values": {"mood": "party"}}})
    assert backend.sharedSettings == {}
    assert backend._settings_reconcile_timer.isActive()
    assert backend._settings_reconcile_timer.interval() == 0
    backend.shutdown()


def test_shared_settings_denied_clears_visible_choices_but_preserves_pairing(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture-token"
    backend._shared_settings_state = {"values": {"mood": "party"}}
    backend._apply_shared_settings({"epoch": backend._shared_settings_epoch,
                                    "context": backend._shared_settings.context(), "error": "denied"})
    assert "values" not in backend.sharedSettings
    assert backend.cfg.paired and backend.cfg.device_token == "fixture-token"
    backend.shutdown()


def test_rejected_discovery_feed_does_not_adopt_profile_or_display_machine_errors(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.active_profile_id = "original-profile"
    backend._music_discovery_items = [{"id": "old-result"}]
    backend._apply_music_discovery_data({
        "success": False, "error": "music_dna_context_changed", "message": "music_dna_context_changed",
        "profile_id": "foreign-profile", "sections": [{"items": [{"title": "rejected content"}]}],
    })
    assert backend.cfg.active_profile_id == "original-profile"
    assert backend.musicDiscoveryItems == []
    assert backend.musicDiscoveryEmptyText == ""
    assert backend.musicDiscoveryError == backend.tr_key("music_discovery_recovering")
    assert "music_dna_context_changed" not in backend.musicDiscoveryError
    backend.shutdown()


@pytest.mark.parametrize(("reason", "recovery"), [
    ("music_dna_context_changed", True), ("unknown_reason", False), (None, False),
])
def test_discovery_unusable_feed_does_not_offer_opt_in_or_keep_old_actions(tmp_path, reason, recovery):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = "original-profile"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()
    backend._supports_music_discovery_feedback = Mock(return_value=True)
    feed = {"success": True, "enabled": True, "feedback_supported": True, "sections": [
        {"id": "daily", "items": [{"id": "old", "kind": "track", "title": "Old track", "uri": "spotify:track:old"}]},
    ]}
    backend._apply_music_discovery_data(feed)
    assert backend.musicDiscoveryItems and backend.musicDiscoveryFeedbackSupported
    stale = _DiscoveryReadResult(feed, backend._private_read_context(), backend._music_discovery_consent_epoch)
    backend.client.music_discovery_feed = Mock(return_value={
        **feed, "enabled": False, "reason": reason, "profile_id": "different-profile",
    })

    backend._music_discovery_feed_worker()

    assert backend.cfg.active_profile_id == "original-profile"
    assert not backend.musicDiscoveryDnaDisabled and not backend.musicDnaLoaded
    assert backend.musicDiscoveryNeedsRecovery is recovery
    key = "music_discovery_recovering" if recovery else "music_discovery_load_failed"
    assert backend.musicDiscoveryError == backend.t(key)
    assert backend.musicDiscoveryItems == [] and not backend.musicDiscoveryFeedbackSupported
    backend._supports_music_discovery_feedback.assert_not_called()
    backend._apply_music_discovery_data(stale)
    backend.playMusicDiscoveryItem('{"discovery_item_id":"old","section_id":"daily"}')
    backend.sendMusicDiscoveryFeedback('{"discovery_item_id":"old","section_id":"daily"}', "not_for_me")
    assert backend.musicDiscoveryItems == []
    backend._run.assert_not_called()

    backend.client.music_discovery_feed.return_value = feed
    backend._music_discovery_feed_worker()
    assert backend.musicDiscoveryItems and backend.musicDiscoveryFeedbackSupported
    assert not backend.musicDiscoveryNeedsRecovery
    assert backend.musicDiscoveryError == ""


def test_shutdown_late_settings_result_cannot_rearm_network_poll(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    old_epoch, old_context = backend._shared_settings_epoch, backend._shared_settings.context()
    backend.shutdown()
    backend._apply_shared_settings({"epoch": old_epoch - 1, "context": old_context, "projection": {}})
    assert not backend._settings_reconcile_timer.isActive()
    assert not backend._shared_settings_timer.isActive()
    backend._start_shared_settings = Mock()
    backend.pollSharedSettings()
    backend.saveSharedSettings({"mood": "party"})
    backend._start_shared_settings.assert_not_called()


@pytest.mark.parametrize("stage", ["mkdir", "exists", "stat"])
def test_optional_album_cache_permission_failure_does_not_break_refresh(stage, tmp_path, monkeypatch):
    monkeypatch.setattr("djconnect_pi.app.DEFAULT_LOG_PATH", tmp_path / "state" / "log" / "client.log")
    with patch.object(Path, "exists", return_value=stage == "stat"), patch.object(Path, stage, side_effect=PermissionError("synthetic cache denied")), patch("djconnect_pi.app.requests.get") as get:
        assert cached_image_url("https://fixture.invalid/art.jpg") == "https://fixture.invalid/art.jpg"
    get.assert_not_called()


@pytest.mark.parametrize("code", ["music_dna_context_changed", "profile_device_mismatch", "music_dna_unavailable"])
def test_music_dna_failure_is_not_disabled_or_profile_authority(tmp_path, code):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.active_profile_id = "original"
    backend._music_dna_enabled = True
    backend._music_dna_summary = "old-profile-summary"
    backend._apply_music_dna_data({"success": False, "error": code, "profile_id": "foreign",
                                  "enabled": True, "profile": {"summary": "rejected"}})
    assert backend.cfg.active_profile_id == "original"
    assert backend.musicDnaSummary == ""
    assert backend.musicDnaSections == []
    expected = "backend_unavailable" if code == "music_dna_unavailable" else "session_profile_missing"
    assert backend.musicDnaError == backend.tr_key(expected)
    assert code not in backend.musicDnaError
    backend._apply_music_dna_data({"success": True, "enabled": False, "profile": {}})
    assert backend.musicDnaError == "" and not backend.musicDnaEnabled


@pytest.mark.parametrize("action", ["profile", "settings", "clear"])
@pytest.mark.parametrize("error_type", [AuthenticationError, ProtocolVersionMismatch])
def test_music_dna_workers_preserve_authentication_and_protocol_classification(tmp_path, action, error_type):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    error = error_type("invalid auth") if error_type is AuthenticationError else error_type("4.0", "5.0")
    setattr(backend.client, "music_dna_" + action, Mock(side_effect=error))
    with pytest.raises(error_type):
        getattr(backend, "_music_dna_" + action + "_worker")()


@pytest.mark.parametrize("action", ["profile", "settings", "clear"])
@pytest.mark.parametrize("profile_error", [True, False])
def test_music_dna_worker_errors_show_retry_without_content_or_replay(tmp_path, action, profile_error):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "original-token"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "original-profile"
    error = ProfileContextError("music_dna_context_changed", "private detail") if profile_error else DJConnectError("private unavailable")
    request = Mock(side_effect=error)
    setattr(backend.client, "music_dna_" + action, request)
    getattr(backend, "_music_dna_" + action + "_worker")()
    assert request.call_count == 1
    key = "session_profile_missing" if profile_error else "backend_unavailable"
    if action == "profile" and profile_error:
        key = "music_dna_recovering"
    assert backend.musicDnaError == backend.tr_key(key)
    assert "private" not in backend.musicDnaError
    assert backend.cfg.paired and backend.cfg.device_token == "original-token"
    assert backend.cfg.active_profile_id == backend.cfg.explicit_profile_id == "original-profile"
    assert not backend.musicDnaSummary and not backend.musicDnaSections


def test_music_dna_context_fence_withdraws_discovery_until_a_fresh_read(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture-profile"
    backend._sync_config_from_disk = Mock()
    backend._persist_backend_summary = Mock()
    backend._run = Mock()
    backend.client.music_dna_settings = Mock()
    backend.client.music_dna_clear = Mock()
    backend._apply_music_dna_data({"success": True, "enabled": True, "profile": {"summary": "Old summary"}})
    feed = {"success": True, "enabled": True, "feedback_supported": True, "sections": [
        {"id": "daily", "items": [{"id": "old", "kind": "track", "title": "Old track", "uri": "spotify:track:old"}]},
    ]}
    backend._apply_music_discovery_data(feed)
    assert backend.musicDnaLoaded and backend.musicDnaEnabled and backend.musicDnaSummary == "Old summary"
    assert backend.musicDiscoveryItems and backend.musicDiscoveryFeedbackSupported
    old_revision = backend.musicDnaContextRevision
    stale_feed = _DiscoveryReadResult(feed, backend._private_read_context(), backend._music_discovery_consent_epoch)
    fence = ProfileContextError("music_dna_context_changed", "Private backend detail")
    backend.client.music_dna_profile = Mock(side_effect=[
        fence, fence, {"success": True, "enabled": True, "profile": {"summary": "Current summary"}},
    ])

    def run_read():
        backend.loadMusicDna()
        call = backend._run.call_args
        call.args[1]()
        call.kwargs["done"]()

    run_read()
    assert backend.musicDnaNeedsRecovery and not backend.musicDnaLoaded and not backend.musicDnaSummary
    assert backend.musicDnaContextRevision != old_revision
    assert not backend.musicDiscoveryItems and not backend.musicDiscoveryFeedbackSupported
    backend._apply_music_discovery_data(stale_feed)
    backend.setMusicDnaEnabled(False, old_revision)
    assert not backend.musicDiscoveryItems and backend._run.call_count == 1

    fenced_revision = backend.musicDnaContextRevision
    run_read()
    assert backend.musicDnaNeedsRecovery and backend.musicDnaContextRevision == fenced_revision
    run_read()
    assert backend.musicDnaLoaded and backend.musicDnaEnabled and backend.musicDnaSummary == "Current summary"
    assert not backend.musicDnaNeedsRecovery
    backend.client.music_dna_settings.assert_not_called()
    backend.client.music_dna_clear.assert_not_called()


@pytest.mark.parametrize("slot,signal", [
    ("_apply_ask_dj_data", "askDjChanged"),
    ("_apply_music_dna_data", "musicDnaChanged"),
    ("_apply_music_discovery_data", "musicDiscoveryChanged"),
    ("_apply_track_insight_data", "trackInsightChanged"),
])
def test_private_gui_result_cannot_cross_owner_permission_epoch(tmp_path, slot, signal):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    result = backend._profile_read_result({"success": False, "error": "transient"}, backend._private_read_context())
    changed = Mock()
    getattr(backend, signal).connect(changed)
    backend._session_controller._owner_epoch += 1
    getattr(backend, slot)(result)
    changed.assert_not_called()
    assert not backend._profile_result_current(result)


@pytest.mark.parametrize("field,value", [("device_token", "changed"), ("language", "de"), ("paired", True)])
def test_private_gui_result_is_bound_to_original_device_context(tmp_path, field, value):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    result = backend._profile_read_result({"success": True}, backend._private_read_context())
    assert backend._profile_result_current(result)
    setattr(backend.cfg, field, value)
    assert not backend._profile_result_current(result)


def test_owner_scope_notification_clears_private_views_without_invalidating_current_session(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    controller = backend._session_controller
    controller._session = {"session_id": "current"}
    backend._music_dna_summary = "private"
    backend._music_discovery_items = [{"title": "private"}]
    backend._track_insight_text = "private"
    with patch.object(controller, "invalidate") as invalidated:
        backend._session_owner_changed()
    invalidated.assert_not_called()
    assert controller._session == {"session_id": "current"}
    assert not backend._music_dna_summary and not backend._music_discovery_items and not backend._track_insight_text
    assert backend._settings_reconcile_timer.isActive()


def test_worker_drops_changed_owner_before_profile_metadata_adoption(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    def delayed(*, scope_current):
        assert scope_current()
        backend._session_controller._owner_epoch += 1
        return {"success": True, "profile_id": "stale-private"}
    backend.client.music_dna_profile = Mock(side_effect=delayed)
    with patch.object(backend, "_apply_profile_context") as adopt:
        backend._music_dna_profile_worker()
    adopt.assert_not_called()
    assert backend.cfg.active_profile_id != "stale-private"


@pytest.mark.parametrize("operation", ["profile", "settings", "clear", "consent", "export"])
def test_music_dna_ignores_actual_https_reply_from_old_profile(tmp_path: Path, monkeypatch, operation):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture",
        active_profile_type="personal", active_profile_id="original", music_dna_key="original-key",
    ))
    backend = DJConnectBackend(path)
    backend._executor.submit = Mock()
    backend._set_backend_available(True)
    destination = tmp_path / "profile-export.json"

    def reply(*_args, **_kwargs):
        backend.cfg.active_profile_id = "replacement"
        backend.cfg.music_dna_key = "replacement-key"
        response = Mock(status_code=200, content=b"reply")
        response.json.return_value = {
            "success": True, "profile_id": "original", "music_dna_key": "original-key",
            "enabled": True, "profile": {"summary": "Original profile"},
        }
        if operation == "export":
            response.json.return_value.update(
                format="djconnect.music_dna.export", schema_version=1,
                profile={"music_dna_key": "original-key", "enabled": True, "profile": {"summary": "Original"}},
            )
        return response

    post = Mock(side_effect=reply)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    if operation == "profile":
        backend._music_dna_profile_worker()
    elif operation == "settings":
        backend._music_dna_settings_worker(enabled=False)
    elif operation == "clear":
        backend._music_dna_clear_worker()
    elif operation == "consent":
        backend._music_discovery_accept_worker()
    else:
        backend._music_dna_loaded = backend._music_dna_enabled = True
        backend.exportProfile(QUrl.fromLocalFile(str(destination)), backend.musicDnaContextRevision)
        backend._executor.submit.call_args.args[0]()

    post.assert_called_once()
    assert backend.cfg.active_profile_id == "replacement"
    assert backend.cfg.music_dna_key == "replacement-key"
    assert not backend.musicDnaSummary
    assert not destination.exists()


@pytest.mark.parametrize("action,method", [
    ("loadMusicDna", "music_dna_profile"), ("setMusicDnaEnabled", "music_dna_settings"),
    ("clearMusicDna", "music_dna_clear"),
])
def test_queued_music_dna_action_does_not_cross_profile_switch(tmp_path, action, method):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = "profile-a"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    with patch.object(backend.client, method) as send:
        getattr(backend, action)(*((True,) if action == "setMusicDnaEnabled" else ()))
        worker = backend._run.call_args.args[1]
        backend.cfg.active_profile_id = "profile-b"
        worker()
        send.assert_not_called()


@pytest.mark.parametrize("action", ["disable", "clear", "enable", "discovery"])
@pytest.mark.parametrize("transition", ["none", "revision", "disk"])
def test_music_dna_confirmation_is_bound_to_original_profile(tmp_path, action, transition):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = "profile-a"
    revision = backend.musicDnaContextRevision
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    if transition == "revision":
        backend._clear_profile_scoped_caches(preserve_session=True)
    elif transition == "disk":
        backend._sync_config_from_disk.side_effect = lambda: setattr(backend.cfg, "active_profile_id", "profile-b")

    if action == "clear":
        backend.clearMusicDna(revision)
    elif action == "discovery":
        backend.acceptMusicDiscoveryConsent(revision)
    else:
        backend.setMusicDnaEnabled(action == "enable", revision)

    assert backend._run.call_count == (1 if transition == "none" else 0)


def test_queued_discovery_consent_does_not_enable_music_dna_in_another_profile(tmp_path):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = "profile-a"
    backend._sync_config_from_disk = Mock()
    backend._run = Mock()
    backend.acceptMusicDiscoveryConsent(backend.musicDnaContextRevision)
    worker = backend._run.call_args.args[1]
    backend.cfg.active_profile_id = "profile-b"
    with patch.object(backend.client, "music_dna_settings") as send:
        worker()
    send.assert_not_called()


def test_playback_notifies_compact_slider_of_updates_within_the_same_second(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend._apply_playback(Playback(position_seconds=2, duration_seconds=3, progress_ms=2450, duration_ms=3800))
    changed = Mock()
    backend.progressChanged.connect(changed)

    backend._apply_playback(Playback(position_seconds=2, duration_seconds=3, progress_ms=2800, duration_ms=3800))

    changed.assert_called_once()
    assert (backend.positionMilliseconds, backend.durationMilliseconds) == (2800, 3800)
    assert (backend.positionSeconds, backend.durationSeconds, backend.progressLabel) == (2, 3, "0:02/0:03")


@pytest.mark.parametrize("transition", [
    "pause", "offline", "background", "speaker", "item", "profile", "backend", "expired", "duration",
])
def test_compact_progress_is_a_bounded_view_of_a_confirmed_playing_position(tmp_path, monkeypatch, transition):
    ensure_app()
    now = [100.0]
    monkeypatch.setattr("djconnect_pi.app.time.monotonic", lambda: now[0])
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_revision = 3
    backend.compactPlaybackProgressVisible = True
    duration = 14_000 if transition == "duration" else 180_000
    original = Playback(uri="fixture:track", output_device_id="speaker", output_device_active=True,
                        is_playing=True, progress_ms=12_250, duration_ms=duration)
    backend._apply_playback(original)
    assert not backend._compact_progress_timer.isActive()  # A raw update is no independent timing receipt.
    backend._compactProgressReady.emit(original, backend._about_music_scope(), now[0])
    assert backend._compact_progress_timer.isActive()
    now[0] += 1.25
    assert backend.compactPlaybackPositionMilliseconds == 13_500
    assert backend.positionMilliseconds == original.progress_ms == 12_250
    if transition == "pause":
        backend._apply_playback(replace(original, is_playing=False, progress_ms=13_200))
    elif transition == "offline":
        backend._set_backend_available(False)
    elif transition == "background":
        backend.setApplicationForeground(False)
    elif transition == "speaker":
        backend._apply_playback(replace(original, output_device_id="other-output"))
    elif transition == "item":
        backend._apply_playback(replace(original, uri="fixture:other"))
    elif transition == "profile":
        backend.cfg.active_profile_id = "other"
        backend.profileChanged.emit()
    elif transition == "backend":
        backend.cfg.music_backend_revision += 1
        backend.settingsChanged.emit()
    else:
        now[0] += 10
        backend._sync_compact_playback_progress()
    expected = {"pause": 13_200, "duration": 14_000, "expired": 18_250}.get(transition, 12_250)
    assert backend.compactPlaybackPositionMilliseconds == expected
    assert not backend._compact_progress_timer.isActive()
    now[0] += 10
    assert backend.compactPlaybackPositionMilliseconds == expected
    backend.shutdown()


@pytest.mark.parametrize("playing", [True, False, "true"])
def test_only_independent_typed_status_reanchors_compact_progress(tmp_path, monkeypatch, playing):
    ensure_app()
    now = [100.0]
    monkeypatch.setattr("djconnect_pi.app.time.monotonic", lambda: now[0])
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.client.status = Mock(return_value={})
    status = {"success": True, "playback": {"uri": "fixture:track", "duration_ms": 180_000,
        "progress_ms": 12_250, "is_playing": playing,
        "device": {"id": "speaker", "name": "Kitchen", "active": True},
        "devices": [{"id": "speaker", "name": "Kitchen", "active": True}],
    }}
    backend.client.command = Mock(return_value=status)
    backend.compactPlaybackProgressVisible = True

    backend._refresh_worker()
    now[0] += 1.25
    assert backend.compactPlaybackPositionMilliseconds == (13_500 if playing is True else 12_250)
    status["playback"]["progress_ms"] = 12_750
    backend._refresh_worker()
    assert backend.compactPlaybackPositionMilliseconds == 12_750
    now[0] += 2
    assert backend.compactPlaybackPositionMilliseconds == (14_750 if playing is True else 12_750)
    assert backend.positionMilliseconds == 12_750
    assert backend.client.command.call_args_list == [call("status", scope_current=ANY), call("status", scope_current=ANY)]
    backend.shutdown()


@pytest.mark.parametrize("reported_device", ["speaker-a", "speaker-b"])
@pytest.mark.parametrize(("mode", "target", "expected_delta"), [
    ("relative", 15_000, None),
    ("seconds", 40, 21_875),
    ("milliseconds", 18_824, 699),
    ("milliseconds", 18_625, 500),
    ("milliseconds", 18_624, None),
])
@pytest.mark.parametrize("playing", [True, False])
def test_now_playing_seek_requires_the_same_observed_output(
    tmp_path: Path, reported_device: str, mode: str, target: int, expected_delta: int | None, playing: bool,
) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "http://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_available = True
    backend.cfg.music_backend_revision = 3
    backend.cfg.music_backend_capabilities = {"supports_seek": True}
    backend._apply_playback(Playback(uri="fixture:track", duration_seconds=240, output_device_id="speaker-a",
                                     is_playing=playing))
    backend._run = Mock()
    backend._refresh_worker = Mock()
    notifications = []
    backend._toastReady.connect(lambda *args: notifications.append(args))
    transport = backend.djSession.transport
    transport.playback_status = Mock(return_value={
        "music_backend": "spotify_direct", "music_backend_revision": 3,
        "backend_available": True, "music_backend_available": True,
        "music_backend_capabilities": {"supports_seek": True},
        "playback": {"uri": "fixture:track", "has_playback": True, "is_playing": playing,
                     "progress_ms": 18125, "duration_ms": 240000,
                     "device": {"id": reported_device, "active": True, "is_restricted": False}},
    })
    transport.playback_adjustment = Mock()
    transport.playback_seek_offset = Mock()
    if mode == "seconds":
        backend.commitPlaybackSeek(backend.beginPlaybackSeek(), target)
    elif mode == "milliseconds":
        backend.commitPlaybackSeekMilliseconds(backend.beginPlaybackSeek(), target)
    else:
        backend.seekPlayback(target)
    backend._run.assert_called_once()
    command = backend._run.call_args
    expected_preview = -1 if mode == "relative" else target * 1000 if mode == "seconds" else target
    assert backend.pendingSeekPositionMilliseconds == expected_preview
    assert backend.positionMilliseconds == 0
    command.args[1]()
    if reported_device == "speaker-a":
        if expected_delta is not None:
            transport.playback_seek_offset.assert_called_once_with(transport.binding(), expected_delta, scope_current=ANY)
        else:
            transport.playback_seek_offset.assert_not_called()
        if mode == "relative":
            transport.playback_adjustment.assert_called_once_with(transport.binding(), "seek_relative", target, scope_current=ANY)
        assert backend._refresh_worker.call_count == int(mode == "relative" or expected_delta is not None)
        assert not notifications
    else:
        transport.playback_adjustment.assert_not_called()
        transport.playback_seek_offset.assert_not_called()
        backend._refresh_worker.assert_not_called()
        assert notifications == [(backend.tr_key("playback_seek_unconfirmed"), 3500, "connectivity")]
    if command.kwargs["done"] is not None:
        command.kwargs["done"]()
    assert backend.pendingSeekPositionMilliseconds == -1
    assert backend.positionMilliseconds == 0


@pytest.mark.parametrize("outcome", ["confirmed", "failed", "profile", "speaker", "item", "session", "new_seek"])
def test_compact_seek_preview_does_not_replace_playback_or_survive_its_scope(tmp_path: Path, outcome: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_available = True
    backend.cfg.music_backend_revision = 3
    backend.cfg.music_backend_capabilities = {"supports_seek": True}
    original = Playback(uri="fixture:track", position_seconds=2, duration_seconds=10,
                        output_device_id="speaker", progress_ms=2800, duration_ms=10_000)
    backend._apply_playback(original)
    backend._run = Mock()
    backend._refresh_worker = Mock()
    transport = backend.djSession.transport
    transport.playback_status = Mock(return_value={
        "music_backend": "spotify_direct", "music_backend_revision": 3,
        "backend_available": True, "music_backend_available": True,
        "music_backend_capabilities": {"supports_seek": True},
        "playback": {"uri": original.uri, "has_playback": True, "progress_ms": 2800, "duration_ms": 10_000,
                     "device": {"id": "speaker", "active": True, "is_restricted": False}},
    })
    transport.playback_seek_offset = Mock(side_effect=SessionError("uncertain") if outcome == "failed" else None)

    backend.commitPlaybackSeekMilliseconds(backend.beginPlaybackSeek(), 0)
    command = backend._run.call_args
    assert backend.pendingSeekPositionMilliseconds == 0 and backend.playback is original
    command.args[1]()
    transport.playback_seek_offset.assert_called_once_with(transport.binding(), -2800, scope_current=ANY)
    if outcome == "failed":
        backend._refresh_worker.assert_not_called()
        command.kwargs["done"]()
        assert backend.pendingSeekPositionMilliseconds == -1 and backend.playback is original
        return
    scope = backend._refresh_worker.call_args.kwargs["seek_scope"]

    if outcome == "profile":
        backend.cfg.active_profile_id = "successor"
        backend.profileChanged.emit()
    elif outcome == "speaker":
        backend._apply_playback(replace(original, output_device_id="successor"))
    elif outcome == "item":
        backend._apply_playback(replace(original, uri="fixture:successor"))
    elif outcome == "session":
        backend.djSession._session = {"session_id": "successor", "runtime_state": "active"}
        backend.djSession.changed.emit()
    elif outcome == "new_seek":
        backend.commitPlaybackSeekMilliseconds(backend.beginPlaybackSeek(), 5000)
    assert backend.pendingSeekPositionMilliseconds == {"confirmed": 0, "new_seek": 5000}.get(outcome, -1)

    backend._seekPlaybackReady.emit(*scope, replace(original, position_seconds=0, progress_ms=130))
    command.kwargs["done"]()
    assert backend.positionMilliseconds == (130 if outcome == "confirmed" else 2800)
    assert backend.pendingSeekPositionMilliseconds == (5000 if outcome == "new_seek" else -1)


@pytest.mark.parametrize(("success", "progress_ms", "publish"), [
    (True, 0, True), (False, 0, False), (True, "0", False), (True, None, False),
])
def test_seek_readback_publishes_only_fresh_typed_status(tmp_path, success, progress_ms, publish):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.client.command = Mock(return_value={
        "success": success, "playback": {"uri": "fixture:track", "duration_ms": 10_000, "progress_ms": progress_ms,
                                        "device": {"id": "speaker", "name": "Kitchen", "active": True},
                                        "devices": [{"id": "speaker", "name": "Kitchen", "active": True}]},
    })
    backend.client.status = Mock(return_value={})
    ready = Mock()
    backend._seekPlaybackReady.connect(ready)

    backend._refresh_worker(ticket=backend._private_read_context(), seek_scope=(1, ("fixture",)))

    assert ready.call_count == int(publish)
    if publish:
        assert ready.call_args.args[2].progress_ms == 0


@pytest.mark.parametrize("phase", ["unchanged", "held", "queued", "returned", "during_status"])
def test_now_playing_seek_stays_with_its_original_dj_session(tmp_path: Path, phase: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_available = True
    backend.cfg.music_backend_revision = 3
    backend.cfg.music_backend_capabilities = {"supports_seek": True}
    backend._apply_playback(Playback(uri="fixture:track", duration_seconds=240, output_device_id="speaker-a"))
    backend._run = Mock()
    backend._refresh_worker = Mock()
    owner = backend.djSession

    def observe(session_id):
        owner._session = {"session_id": session_id, "runtime_state": "active"}
        owner.changed.emit()

    observe("original")
    transport = owner.transport

    def status(_binding):
        if phase == "during_status":
            observe("successor")
        return {
            "music_backend": "spotify_direct", "music_backend_revision": 3,
            "backend_available": True, "music_backend_available": True,
            "music_backend_capabilities": {"supports_seek": True},
            "playback": {"uri": "fixture:track", "has_playback": True, "progress_ms": 18000,
                         "duration_ms": 240000, "device": {"id": "speaker-a", "active": True, "is_restricted": False}},
        }

    transport.playback_status = Mock(side_effect=status)
    transport.playback_seek_offset = Mock()
    cancelled = Mock()
    backend.playbackSeekCancelled.connect(cancelled)
    gesture = backend.beginPlaybackSeek()
    assert gesture
    if phase == "held":
        observe("successor")
        cancelled.assert_called_once()
    backend.commitPlaybackSeekMilliseconds(gesture, 40_000)
    if phase == "held":
        backend._run.assert_not_called()
    else:
        backend._run.assert_called_once()
        if phase in {"queued", "returned"}:
            observe("successor")
        if phase == "returned":
            observe("original")
        backend._run.call_args.args[1]()
    if phase == "unchanged":
        transport.playback_seek_offset.assert_called_once_with(transport.binding(), 22000, scope_current=ANY)
    else:
        transport.playback_seek_offset.assert_not_called()
    assert transport.playback_status.call_count == int(phase in {"unchanged", "during_status"})


@pytest.mark.parametrize("route", ["websocket", "https_fallback"])
def test_seek_drops_a_replaced_track_at_transport_dispatch(tmp_path, monkeypatch, route):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture",
        active_profile_id="original", explicit_profile_id="original", music_backend="spotify_direct",
        music_backend_available=True, music_backend_revision=3, music_backend_capabilities={"supports_seek": True},
    ))
    backend = DJConnectBackend(path)
    backend._apply_playback(Playback(uri="fixture:original", duration_seconds=240, output_device_id="speaker-a"))
    backend._run = Mock()
    backend._refresh_worker = Mock()
    transport = backend.djSession.transport
    transport.active_session_id = lambda: "active-session"
    transport.playback_status = Mock(return_value={
        "music_backend": "spotify_direct", "music_backend_revision": 3,
        "backend_available": True, "music_backend_available": True,
        "music_backend_capabilities": {"supports_seek": True},
        "playback": {"uri": "fixture:original", "has_playback": True,
                     "device": {"id": "speaker-a", "active": True, "is_restricted": False}},
    })
    sent = Mock()

    def request(operation, payload, *, write, current, **_kwargs):
        assert write and operation == "command" and payload["session_id"] == "active-session"
        backend._apply_playback(Playback(uri="fixture:replacement", duration_seconds=240, output_device_id="speaker-a"))
        if route == "https_fallback":
            return None
        if not current():
            raise PairedDenied("profile_changed")
        sent(payload)
        return PairedReply(200, {"success": True})

    transport.paired_websocket = Mock()
    transport.paired_websocket.request.side_effect = request
    fallback = Mock(side_effect=SessionError("uncertain"))
    monkeypatch.setattr("djconnect_pi.session_transport.requests.Session.request", fallback)

    backend.seekPlayback(15_000)
    backend._run.call_args.args[1]()

    transport.paired_websocket.request.assert_called_once()
    sent.assert_not_called()
    fallback.assert_not_called()
    backend._refresh_worker.assert_not_called()


@pytest.mark.parametrize("transition", [
    "none", "speaker", "profile", "item", "foreground", "fresh_speaker", "offline", "provider", "version",
    "rejection", "uncertain", "rejection_after_handoff", "rejection_after_rebind", "session_rejection",
    "readback", "zero_readback", "wrong_readback", "offline_readback", "late_readback",
    "delayed_readback", "already_at_target", "followup_offline", "late_followup",
])
def test_control_volume_rechecks_original_context_before_sending(tmp_path: Path, monkeypatch, transition: str) -> None:
    ensure_app()
    monkeypatch.setattr("djconnect_pi.app.VOLUME_CONFIRMATION_DELAY", 0)
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "http://fixture.invalid"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_revision = 3
    backend.cfg.music_backend_capabilities = {"supports_volume": True}
    backend._apply_playback(Playback(
        uri="fixture:a", volume=25, volume_output_id="speaker-a",
        output_device="Kitchen", output_device_id="speaker-a",
        output_device_details=({"name": "Garden", "value": "speaker-b"},),
    ))
    backend._refresh_worker = Mock()
    backend._run = Mock()
    transport = backend.djSession.transport
    status = {
        "music_backend": "spotify_direct", "music_backend_revision": 3,
        "backend_available": True, "music_backend_available": True,
        "music_backend_capabilities": {"supports_volume": True},
        "playback": {"uri": "fixture:a", "has_playback": True, "volume_percent": 25, "device": {
            "id": "speaker-b" if transition == "fresh_speaker" else "speaker-a",
            "active": True, "supports_volume": True, "is_restricted": False,
        }},
    }
    def observe(_binding):
        reads = transport.playback_status.call_count
        if reads > 1:
            assert backend.pendingControlVolumePercent == 40
            assert backend.volume == 25
            if transition == "offline_readback" or (transition == "followup_offline" and reads == 3):
                raise SessionError("offline")
            if transition == "wrong_readback":
                return {**status, "playback": {**status["playback"],
                    "device": {**status["playback"]["device"], "id": "speaker-b"}}}
            if transition in {"readback", "zero_readback", "late_readback"}:
                return {**status, "playback": {**status["playback"],
                    "volume_percent": 0 if transition == "zero_readback" else 38}}
            if transition in {"delayed_readback", "late_followup"} and reads == 3:
                return {**status, "playback": {**status["playback"], "volume_percent": 38}}
        if transition in {"delayed_readback", "already_at_target"}:
            return {**status, "playback": {**status["playback"],
                "volume_percent": 40 if transition == "already_at_target" else 22}}
        return status

    transport.playback_status = Mock(side_effect=observe)
    error = ("uncertain" if transition == "uncertain" else "volume_unsupported"
             if transition.startswith("rejection") else "")
    transport.playback_volume = Mock(side_effect=SessionError(error) if error else None)
    if transition == "session_rejection":
        backend.djSession.record_playback_volume_rejection(transport.binding(), ("spotify_direct", 3), "speaker-a")
        assert backend.controlVolumeRejected and not backend.controlVolumeAvailable
        assert backend.beginControlVolume() == 0
        return
    lease = backend.beginControlVolume()
    assert lease > 0
    assert backend.controlVolumeIntentLease == lease
    backend.commitControlVolume(lease, 40)
    backend.commitControlVolume(lease, 41)
    backend._run.assert_called_once()
    assert backend.volume == 25 and backend.pendingControlVolumePercent == 40
    assert backend.controlVolumeIntentLease == 0
    if transition == "speaker":
        backend._apply_playback(Playback(uri="fixture:a", volume=25, volume_output_id="speaker-b"))
        backend._apply_playback(Playback(uri="fixture:a", volume=25, volume_output_id="speaker-a"))
    elif transition == "profile":
        backend.cfg.active_profile_id = "other"
    elif transition == "item":
        backend._apply_playback(Playback(uri="fixture:b", volume=25, volume_output_id="speaker-a"))
    elif transition == "foreground":
        backend.djSession.setForeground(False)
    elif transition in {"offline", "provider", "version"}:
        if transition == "offline":
            backend._set_backend_available(False)
        elif transition == "provider":
            backend.cfg.music_backend_available = False
            backend.settingsChanged.emit()
        else:
            backend._trigger_update_service = Mock()
            backend._apply_version_mismatch("4.1.0", "4.2.0")
        assert not backend.controlAudioAvailable and backend.controlVolumeKnown
        assert backend.beginControlVolume() == 0
        backend.setOutputChoice("speaker-b")
        backend.refreshControlOutputs()
        backend._run.assert_called_once()
        if transition == "provider":
            backend.cfg.music_backend_available = True
            backend.settingsChanged.emit()
        elif transition == "version":
            backend._apply_compatible_status(backend._version_recovery_context())
        backend._set_backend_available(True)
        assert backend.controlAudioAvailable
    backend._run.call_args.args[1]()
    followup = {"none", "delayed_readback", "followup_offline", "late_followup"}
    readback = followup | {"readback", "zero_readback", "wrong_readback", "offline_readback", "late_readback", "already_at_target"}
    if transition in readback | {"rejection", "uncertain", "rejection_after_handoff", "rejection_after_rebind"}:
        transport.playback_volume.assert_called_once_with(transport.binding(), 40, "spotify_direct", scope_current=ANY)
    else:
        transport.playback_volume.assert_not_called()
    if transition in {"offline", "provider", "version"}:
        transport.playback_status.assert_not_called()
    if transition in {"rejection_after_handoff", "late_readback", "late_followup"}:
        backend._apply_playback(Playback(uri="fixture:a", volume=25, volume_output_id="speaker-b",
                                         output_device_id="speaker-b"))
        assert backend.pendingControlVolumePercent == -1
    if transition == "rejection_after_rebind":
        backend.cfg.device_token = "new-fixture"
    backend._run.call_args.kwargs["done"]()
    assert backend.pendingControlVolumePercent == -1
    assert backend.volume == {"readback": 38, "zero_readback": 0,
                              "delayed_readback": 38, "already_at_target": 40}.get(transition, 25)
    if transition in readback:
        assert transport.playback_status.call_count == (3 if transition in followup else 2)
    if error:
        backend._refresh_worker.assert_not_called()
        assert backend.controlAudioAvailable
        assert backend.controlVolumeRejected is (transition == "rejection")
        assert backend.djSession._playback_control.volume_supported() is (transition != "rejection")
        assert backend.controlVolumeAvailable is (transition != "rejection")


@pytest.mark.parametrize("route", ["websocket", "https_fallback"])
def test_compact_volume_does_not_send_after_the_output_changes_at_transport_dispatch(tmp_path, monkeypatch, route):
    ensure_app()
    path = tmp_path / "config.json"
    save_config(path, Config(
        ha_url="https://fixture.invalid", paired=True, device_token="fixture", active_profile_id="original",
        explicit_profile_id="original", music_backend="spotify_direct",
        music_backend_available=True, music_backend_capabilities={"supports_volume": True},
    ))
    backend = DJConnectBackend(path)
    backend._apply_playback(Playback(uri="fixture:track", output_device_id="before", volume_output_id="before", volume=25))
    backend._run = Mock()
    transport = backend.djSession.transport
    transport.active_session_id = lambda: "active"
    transport.playback_status = Mock(return_value={
        "success": True, "music_backend": "spotify_direct", "music_backend_revision": 0,
        "backend_available": True, "music_backend_available": True,
        "music_backend_capabilities": {"supports_volume": True},
        "playback": {"uri": "fixture:track", "has_playback": True, "volume_percent": 25,
                     "device": {"id": "before", "active": True, "supports_volume": True, "is_restricted": False}},
    })
    sent = Mock()
    fallback = Mock(side_effect=SessionError("uncertain"))
    monkeypatch.setattr("djconnect_pi.session_transport.requests.Session.request", fallback)

    def send(operation, payload, *, write, current, **_kwargs):
        assert operation == "command" and write and payload["session_id"] == "active" and current()
        backend._apply_playback(Playback(uri="fixture:track", output_device_id="after", volume_output_id="after", volume=10))
        if route == "https_fallback":
            return None
        if not current():
            raise PairedDenied("profile_changed")
        sent(payload)
        return PairedReply(200, {"success": True})

    transport.paired_websocket = Mock()
    transport.paired_websocket.request.side_effect = send
    lease = backend.beginControlVolume()
    assert lease > 0
    backend.commitControlVolume(lease, 35)
    run = backend._run.call_args
    run.args[1]()
    run.kwargs["done"]()

    transport.paired_websocket.request.assert_called_once()
    sent.assert_not_called()
    fallback.assert_not_called()
    assert backend.volume == 10 and backend.controlVolumeAvailable


def test_output_row_volume_rejection_requires_the_exact_active_sink(tmp_path: Path) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.ha_url = "https://fixture.invalid"
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_revision = 3
    playback = Playback(output_device_id="other-output", output_device_active=True, volume_output_id="rejected-output")
    backend._apply_playback(playback)
    owner = backend.djSession
    owner.record_playback_volume_rejection(owner.transport.binding(), ("spotify_direct", 3), "rejected-output")
    assert backend.controlVolumeRejected and not backend.activeOutputVolumeRejected

    backend._apply_playback(replace(playback, output_device_id="rejected-output", output_device_active=False))
    assert not backend.activeOutputVolumeRejected
    change = Mock()
    backend.controlVolumeChanged.connect(change)
    backend._apply_playback(replace(playback, output_device_id="rejected-output", output_device_active=True))
    assert backend.activeOutputVolumeRejected
    change.assert_called_once()
    backend._apply_playback(replace(playback, volume_output_id="other-output"))
    assert not backend.activeOutputVolumeRejected


@pytest.mark.parametrize("provider", ["spotify_direct", "music_assistant"])
@pytest.mark.parametrize("observation", ["zero", "missing", "conflicting", "restricted", "no_capability"])
def test_control_volume_requires_observed_volume_and_writable_output(tmp_path: Path, provider: str, observation: str) -> None:
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.cfg.paired = True
    backend.cfg.device_token = "fixture"
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "fixture"
    backend.cfg.music_backend = provider
    backend.cfg.music_backend_capabilities = {"supports_volume": True}
    device = {"id": "speaker-id", "name": "Speaker", "supports_volume": True,
              "active": True, "is_restricted": False, "entity_id": "speaker-id"}
    playback = {"volume": 0, "uri": "fixture:item", "device": device}
    status = {"music_backend": provider, "backend_available": True, "music_backend_available": True,
              "music_backend_capabilities": {"supports_volume": True}, "playback": playback}
    if observation == "missing":
        playback.pop("volume")
    elif observation == "conflicting":
        playback["volume_percent"] = 30
    elif observation == "restricted":
        device.update(is_restricted=True, entity_id="other")
    elif observation == "no_capability":
        status["music_backend_capabilities"]["supports_volume"] = False

    backend._apply_playback(backend.client.playback_from_status(status))

    assert backend.controlVolumeAvailable is (observation == "zero")
    if observation == "zero":
        assert backend.volume == 0

@pytest.mark.parametrize(("payload", "expected"), [
    ({"analysis": {"genre": "Analysis"}, "genre": "Payload"}, "Analysis"),
    ({"analysis": {"metrics": {"genre": "Nested metrics"}}, "metrics": {"genre": "Outer metrics"}}, "Nested metrics"),
    ({"metrics": {"genre": "Metrics"}, "genre": "Payload"}, "Metrics"),
    ({"genre": "Payload", "sections": [{"id": "genre", "value": "Section"}]}, "Payload"),
    ({"sections": [{"title": "GENRE", "summary": "Section"}]}, "Section"),
    ({"track": {"genres": [" ", "alternative metal", "gothic rock", "rock", "other"]}}, "alternative metal, gothic rock, rock"),
    ({"track": {"genres": [42, {}, "[debug]"]}}, ""),
])
def test_track_insight_body_uses_apple_genre_priority(payload, expected):
    from djconnect_pi.app import _track_insight_body_descriptors

    track_payload = {"track": {"genres": ["Catalogue fallback"]}, **payload}
    analysis = {"basis": "unmeasured_metadata_only_v1", "mood": "Unknown", **payload.get("analysis", {})}
    assert _track_insight_body_descriptors(track_payload, analysis, credit=False) == (
        [{"id": "genre", "title": "genre", "value": expected}] if expected else []
    )


@pytest.mark.parametrize("measured", [False, True])
def test_track_insight_body_preserves_legitimate_metadata_and_clears_with_scope(tmp_path, measured):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    try:
        analysis = {"summary": "No measurements" if not measured else "Richer saved analysis",
                    "genre": "alternative metal", "mood": "melancholic", "texture": "layered",
                    "vibe": "dramatic", "energy": 0.6}
        if not measured:
            analysis.update(basis="unmeasured_metadata_only_v1", measured_audio=False)
        backend._apply_track_insight_data({
            "track": {"title": "My Immortal", "artist": "Evanescence", "album": "Fallen"},
            "analysis": analysis,
        })
        result = {item["id"]: item["value"] for item in backend.trackInsightBodyDescriptors}
        assert result["genre"] == "alternative metal"
        assert set(result) == ({"genre", "mood", "vibe", "texture"} if measured else {"genre"})
        assert bool(backend.trackInsightShareMeters) is measured
        assert not any(section["id"] in {"genre", "vibe"} for section in backend.trackInsightSections)
        backend._apply_track_insight_data({"error": "current_track_unavailable"})
        assert not backend.trackInsightBodyDescriptors
    finally:
        backend.shutdown()


@pytest.mark.parametrize(("context", "icon"), [
    ("trackinsight", "trackInsight"), ("musicdna", "heart"), ("discover", "discover"),
])
@pytest.mark.parametrize("completion", ["success", "error", "withdrawn", "replacement"])
def test_pending_manual_refresh_notice_lasts_until_completion(tmp_path, context, icon, completion):
    ensure_app()
    backend = DJConnectBackend(tmp_path / "config.json")
    backend.showToast("Older toast")
    assert backend._toast_timer.isActive()

    backend._show_pending_refresh_toast(context)
    assert backend.toastVisible
    assert backend.toastText == backend.t("refreshing")
    assert backend.toastIcon == icon
    assert not backend._toast_timer.isActive()
    backend._finish_pending_refresh_toast("unrelated")
    assert backend.toastVisible

    if completion == "success":
        backend._show_toast("Updated", 2200, context)
    elif completion == "error":
        backend._show_toast("Refresh failed", 2200, context)
    elif completion == "replacement":
        backend.showToast("Another action")

    backend._finish_pending_refresh_toast(context)
    if completion == "withdrawn":
        assert not backend.toastVisible
        assert not backend._toast_timer.isActive()
    else:
        expected = {"success": "Updated", "error": "Refresh failed", "replacement": "Another action"}
        assert backend.toastText == expected[completion]
        assert backend._toast_timer.isActive()
