"""Actual controller with held explicit command jobs; no HA/player effects."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import ANY, Mock

import pytest
import requests

from djconnect_pi.ha import Playback
from djconnect_pi.paired_websocket import PairedDenied, PairedReply
from djconnect_pi.session_transport import SessionError, SessionTransport

pytest_plugins = ["test_session_controller"]
URI = "spotify:track:0000000000000000000001"
ITEM_ID = sha256(URI.encode()).hexdigest()[:24]


def setup(controller):
    owner, backend = controller
    backend.cfg.music_backend = "spotify_direct"
    backend.cfg.music_backend_available = True
    backend.cfg.music_backend_revision = 4
    backend.cfg.music_backend_capabilities = {"supports_favorites": True}
    owner._session = {"session_id": "synthetic-session", "runtime_state": "active", "broadcast": {
        "session": {"session_id": "synthetic-session"}, "playback": {
            "state": "playing", "item_id": ITEM_ID, "title": "<b>Literal</b> 🎵", "source_url": "",
            "updated_at": "2026-10-20T12:00:00Z"}}}
    owner._playback_control.executor = SimpleNamespace(submit=backend.jobs.append, shutdown=lambda **kw: None)
    owner.transport.active = Mock(side_effect=lambda *args, **kw: {"success": True, "session": deepcopy(owner._session)})
    owner.transport.playback_status = Mock(return_value={"success": True, "music_backend": "spotify_direct", "music_backend_revision": 4, "music_backend_available": True,
        "backend_available": True, "music_backend_capabilities": {"supports_favorites": True},
        "playback": {"uri": URI, "has_playback": True, "is_playing": True}})
    owner.transport.playback_command = Mock(return_value={"success": True, "playback": {"title": "Never imported"}})
    owner.setPlaybackControlsVisible(True)
    return owner, backend


def test_session_progress_uses_only_fresh_matching_runtime_observations(controller, monkeypatch):
    owner, backend = setup(controller)
    elapsed = 0.0
    utc = 1_800_000_000.0
    monkeypatch.setattr(owner._clock, "now", lambda: utc + elapsed)
    monkeypatch.setattr("djconnect_pi.session_controller.monotonic", lambda: 100 + elapsed)
    monkeypatch.setattr("djconnect_pi.session_playback_control.monotonic", lambda: 100 + elapsed)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=True)
    owner.setViewActive(True)
    sample = owner._session["broadcast"]["playback"]

    def update(position, *, duration=180_000, age=0, state="playing"):
        sample.update(state=state, position_ms=position, duration_ms=duration, target_name="Speaker",
                      updated_at=datetime.fromtimestamp(utc + elapsed - age, UTC).isoformat())

    def refresh():
        owner.refresh()
        backend.jobs.pop(0)()

    update(12_000)
    owner.transport.active.side_effect = lambda *args, **kw: {
        "success": True, "session": {"session_id": "synthetic-session", "runtime_state": "active",
                                    "broadcast": {"session": {"session_id": "synthetic-session"},
                                                  "playback": deepcopy(sample)}}}
    assert owner.displayedPlaybackPositionMilliseconds == -1
    refresh()
    elapsed += 1.25
    assert owner.displayedPlaybackPositionMilliseconds == 13_250
    assert owner.screenState["playback"]["position_ms"] == 12_000
    elapsed += 3
    refresh()  # A repeat of the same timestamp leaves its deadline in place.
    elapsed += 2
    owner._playback_control.sync_progress()
    assert owner.displayedPlaybackPositionMilliseconds == 18_000
    assert not owner._playback_control._progress_timer.isActive()
    refresh()
    assert owner.displayedPlaybackPositionMilliseconds == -1

    update(19_000, duration=20_000)
    refresh()
    elapsed += 1.25
    owner._playback_control.sync_progress()
    assert owner.displayedPlaybackPositionMilliseconds == 20_000
    assert not owner._playback_control._progress_timer.isActive()
    update(18_500)
    refresh()
    assert owner.displayedPlaybackPositionMilliseconds == 18_500
    update(18_800, state="paused")
    refresh()
    assert owner.displayedPlaybackPositionMilliseconds == -1
    assert owner.screenState["playback"]["position_ms"] == 18_800

    update(19_000)
    refresh()
    owner._set_connection_offline(True)
    assert owner.displayedPlaybackPositionMilliseconds == -1
    owner._set_connection_offline(False)
    assert not owner._playback_control._progress_timer.isActive()
    refresh()
    original = backend.playback
    ongoing = owner.transport.active.side_effect

    def change_output_during_read(*args, **kwargs):
        backend.playback = replace(original, output_device_id="different-id")
        owner.changed.emit()
        return ongoing(*args, **kwargs)

    owner.transport.active.side_effect = change_output_during_read
    refresh()
    assert owner.displayedPlaybackPositionMilliseconds == -1
    backend.playback = original
    owner.changed.emit()
    owner.transport.active.side_effect = ongoing
    update(19_000, age=-60)
    refresh()
    assert owner.displayedPlaybackPositionMilliseconds == -1
    update(19_000)
    refresh()
    assert owner._playback_control._progress_timer.isActive()

    def bounce_output_during_read(*args, **kwargs):
        response = change_output_during_read(*args, **kwargs)
        backend.playback = original
        owner.changed.emit()
        return response

    owner.transport.active.side_effect = bounce_output_during_read
    refresh()
    assert owner.displayedPlaybackPositionMilliseconds == -1
    owner.transport.active.side_effect = ongoing
    refresh()
    owner.setViewActive(False)
    owner.setViewActive(True)
    assert owner.displayedPlaybackPositionMilliseconds == -1


@pytest.mark.parametrize("command", ["pause", "next", "previous", "save_current_track", "play"])
def test_explicit_command_once_then_independent_owner_read_without_optimism(controller, command):
    owner, backend = setup(controller)
    if command == "play":
        owner._session["broadcast"]["playback"]["state"] = "paused"
        owner.transport.playback_status.return_value["playback"]["is_playing"] = False
    original = deepcopy(owner._session)
    assert owner.playbackCommand("synthetic-session", ITEM_ID, command)
    assert owner.busy and owner.state["playback_control"]["status"] == "sending"
    assert owner.state["playback_control"]["pending_command"] == command
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, command)
    backend.jobs.pop()()
    owner.transport.playback_command.assert_called_once_with(owner.transport.binding(), command, scope_current=ANY)
    assert owner._session == original  # No response/optimistic Runtime overwrite.
    assert owner.state["playback_control"]["status"] == "accepted"
    assert not owner.state["playback_control"]["pending_command"]
    assert len(backend.jobs) == 1 and owner._running_action == "refresh"


@pytest.mark.parametrize("change", ["none", "local_output", "status_output", "view", "profile"])
def test_artwork_command_rechecks_exact_output_and_view_before_dispatch(controller, change):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=True)
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    status = owner.transport.playback_status.return_value["playback"]
    status["device"] = {"id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False}
    owner.changed.emit()
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert not owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "next", epoch, "stale-id")
    assert not owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "next", epoch - 1, "speaker-id")
    assert owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "next", epoch, "speaker-id")
    assert owner.artworkPlaybackFeedback == "next"
    if change == "local_output":
        backend.playback = replace(backend.playback, output_device_id="other-same-name")
    elif change == "status_output":
        status["device"]["id"] = "other-same-name"
    elif change == "view":
        owner.setViewActive(False)
    elif change == "profile":
        backend.cfg.active_profile_id = "other-profile"
        backend.cfg.explicit_profile_id = "other-profile"
    backend.jobs.pop(0)()
    if change == "none":
        owner.transport.playback_command.assert_called_once_with(owner.transport.binding(), "next", scope_current=ANY)
        assert owner.artworkPlaybackFeedback == "next"
        backend.playback = replace(backend.playback, uri="spotify:track:another")
        owner.changed.emit()
        assert not owner.artworkPlaybackFeedback
    else:
        owner.transport.playback_command.assert_not_called()
        assert not owner.artworkPlaybackFeedback


@pytest.mark.parametrize("accepted", [False, True])
def test_artwork_pause_feedback_preserves_only_the_same_track_and_output(controller, accepted):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=True)
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    owner.transport.playback_status.return_value["playback"]["device"] = {
        "id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False}
    if not accepted:
        owner.transport.playback_command.side_effect = SessionError("uncertain")
    owner.changed.emit()
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "pause", epoch, "speaker-id")
    assert owner.artworkPlaybackFeedback == "pause"
    assert owner._playback_control._artwork_feedback_timer.interval() == 2000
    backend.jobs.pop(0)()
    assert owner.screenState["playback"]["state"] == "playing"
    assert owner.artworkPlaybackFeedback == ("pause" if accepted else "")
    if accepted:
        backend.playback = replace(backend.playback, is_playing=False)
        owner._session["broadcast"]["playback"]["state"] = "paused"
        owner.changed.emit()
        assert owner.artworkPlaybackFeedback == "pause"
        backend.playback = replace(backend.playback, output_device_id="other-same-name")
        owner.changed.emit()
        assert not owner.artworkPlaybackFeedback


@pytest.mark.parametrize("observed_playing", [False, True])
@pytest.mark.parametrize("fresh_readback", [False, True])
def test_artwork_toggle_can_follow_only_a_matching_independent_status(controller, monkeypatch, observed_playing, fresh_readback):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    monkeypatch.setattr("djconnect_pi.session_playback_control.monotonic", lambda: 102)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=observed_playing)
    runtime = "paused" if observed_playing else "playing"
    owner._session["broadcast"]["playback"].update(state=runtime, target_name="Speaker")
    status = owner.transport.playback_status.return_value
    status["playback"].update(is_playing=observed_playing, device={
        "id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False})
    owner.changed.emit()
    assert not owner.artworkToggleCommand
    ticket = owner.artwork_status_ticket()
    owner.record_artwork_status(ticket, 101, 102, status)
    command = "pause" if observed_playing else "play"
    opposite = "play" if observed_playing else "pause"
    assert owner.artworkToggleCommand == command
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, command, epoch)
    assert not owner.playbackArtworkCommand("synthetic-session", ITEM_ID, opposite, epoch, "speaker-id")
    assert owner.playbackArtworkCommand("synthetic-session", ITEM_ID, command, epoch, "speaker-id")
    status["playback"]["is_playing"] = observed_playing if fresh_readback else not observed_playing
    backend.jobs.pop(0)()
    if fresh_readback:
        owner.transport.playback_command.assert_called_once_with(owner.transport.binding(), command, scope_current=ANY)
    else:
        owner.transport.playback_command.assert_not_called()
    assert owner.screenState["playback"]["state"] == runtime


@pytest.mark.parametrize("scope_change", ["output", "track", "profile", "view", "expired"])
def test_artwork_status_rejects_late_old_and_out_of_scope_observations(controller, monkeypatch, scope_change):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    clock = 103
    monkeypatch.setattr("djconnect_pi.session_playback_control.monotonic", lambda: clock)
    playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker", output_device_active=True)
    backend.playback = playback
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    backend.cfg.music_backend_capabilities["supports_volume"] = True
    owner.changed.emit()
    original = owner.artwork_status_ticket()
    status = owner.transport.playback_status.return_value
    status["music_backend_capabilities"]["supports_volume"] = True
    status["playback"].update(is_playing=False, volume_percent=0,
                              device={"id": "speaker-id", "active": True, "name": "Speaker",
                                      "supports_volume": True, "is_restricted": False})
    owner.record_artwork_status(original, 101, 102, status)
    assert owner.artworkToggleCommand == "play"
    assert owner.observedSessionVolume == 0
    assert not owner.state["playback_control"]["volume"]
    older = deepcopy(status)
    older["playback"]["is_playing"] = True
    owner.record_artwork_status(original, 100, 103, older)
    assert owner.artworkToggleCommand == "play"
    if scope_change == "output":
        backend.playback = replace(playback, output_device_id="other-same-name")
    elif scope_change == "track":
        backend.playback = replace(playback, uri="spotify:track:another")
    elif scope_change == "profile":
        backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "another-profile"
    elif scope_change == "view":
        owner.setViewActive(False)
    else:
        clock = 108
        owner._playback_control._artwork_status_timer.timeout.emit()
    owner.changed.emit()
    assert not owner.artworkToggleCommand
    assert owner.observedSessionVolume == -1
    owner.record_artwork_status(original, 101.5, 102, status)
    assert not owner.artworkToggleCommand


@pytest.mark.parametrize("outcome", ["fast", "delayed", "stale", "other_output", "offline", "profile",
                                    "read_error", "newer_status", "late_read", "already_confirmed", "not_accepted"])
def test_artwork_command_confirms_once_with_bounded_independent_reads(controller, monkeypatch, outcome):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    clock = 100.0
    waits = []
    monkeypatch.setattr("djconnect_pi.session_playback_control.monotonic", lambda: clock)
    monkeypatch.setattr("djconnect_pi.session_playback_control.sleep", waits.append)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=False)
    owner._session["broadcast"]["playback"].update(state="paused", target_name="Speaker")
    status = owner.transport.playback_status.return_value
    status["playback"].update(is_playing=False, device={"id": "speaker-id", "active": True, "name": "Speaker"})
    after_send = []

    def observe(binding, *, timeout=None):
        nonlocal clock
        if timeout is None:
            return status
        assert 0 < timeout[0] <= 1 and 0 < timeout[1] <= 1.5
        after_send.append(binding)
        if outcome == "read_error":
            raise SessionError("offline")
        if outcome == "profile":
            backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "another-profile"
            owner.changed.emit()
        if outcome == "newer_status":
            clock += 0.1
            owner.record_artwork_status(owner.artwork_status_ticket(), clock, clock, status)
        if outcome == "late_read":
            clock += 4.1
        observed = deepcopy(status)
        observed["playback"]["is_playing"] = outcome != "stale" and (outcome != "delayed" or len(after_send) == 2)
        if outcome == "other_output":
            observed["playback"]["device"]["id"] = "other-same-name"
        return observed

    def play_once(*args, **_kwargs):
        if outcome == "offline":
            owner._set_connection_offline(True)
        if outcome == "not_accepted":
            raise SessionError("uncertain")
        # A command payload that claims playing is never independent evidence.
        return {"success": True, "playback": {"is_playing": True}}

    owner.transport.playback_status = Mock(side_effect=observe)
    owner.transport.playback_command.side_effect = play_once
    if outcome == "already_confirmed":
        def capture_periodic_confirmation(result):
            if not result.get("error"):
                confirmed = deepcopy(status)
                confirmed["playback"]["is_playing"] = True
                owner.record_artwork_status(owner.artwork_status_ticket(), clock, clock, confirmed)

        owner._playback_control.ready.connect(capture_periodic_confirmation)
    owner.changed.emit()
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "play", epoch, "speaker-id")
    backend.jobs.pop(0)()
    owner.transport.playback_command.assert_called_once()
    assert len(after_send) == (0 if outcome in {"offline", "not_accepted", "already_confirmed"} else
                               2 if outcome in {"delayed", "stale"} else 1)
    assert waits == ([0.35] if outcome in {"delayed", "stale"} else [])
    assert owner.artworkToggleCommand == ("pause" if outcome in {"fast", "delayed", "already_confirmed"} else
                                          "play" if outcome == "newer_status" else "")
    assert owner.screenState["playback"]["state"] == "paused"
    if outcome in {"fast", "delayed", "stale", "read_error", "other_output", "newer_status"}:
        assert owner.screenState["playback_control"]["status"] == "accepted"
        assert owner._running_action == "refresh"


@pytest.mark.parametrize("completion", ["accepted", "uncertain", "rejected", "expired", "output_changed", "new_track"])
def test_artwork_skip_holds_only_resume_until_its_scoped_completion(controller, completion):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=False)
    owner._session["broadcast"]["playback"].update(state="paused", target_name="Speaker")
    owner.transport.playback_status.return_value["playback"].update(is_playing=False, device={
        "id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False})
    control = owner._playback_control
    owner.changed.emit()
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "previous", epoch, "speaker-id")
    assert owner.artworkResumeSuppressed and owner.artworkPlaybackFeedback == "previous"
    assert control._artwork_skip_timer.interval() == 6000
    if completion == "expired":
        control._artwork_skip_timer.timeout.emit()
        assert not owner.artworkResumeSuppressed
    elif completion == "output_changed":
        original = backend.playback
        backend.playback = replace(original, output_device_id="speaker-secondary")
        owner.changed.emit()
        backend.playback = original
        owner.changed.emit()
        assert not owner.artworkResumeSuppressed
    elif completion in {"uncertain", "rejected"}:
        owner.transport.playback_command.side_effect = SessionError(
            "uncertain" if completion == "uncertain" else "unavailable")
    elif completion == "new_track":
        def finish_after_track_change(*args, **kwargs):
            uri = "spotify:track:another"
            backend.playback = replace(backend.playback, uri=uri)
            owner._session["broadcast"]["playback"]["item_id"] = sha256(uri.encode()).hexdigest()[:24]
            owner.changed.emit()

        owner.transport.playback_command.side_effect = finish_after_track_change
    backend.jobs.pop(0)()
    if completion in {"accepted", "uncertain", "new_track"}:
        assert owner.artworkResumeSuppressed
        assert control._artwork_skip_timer.interval() == 3000
        control._artwork_skip_timer.timeout.emit()
    assert not owner.artworkResumeSuppressed


@pytest.mark.parametrize("outcome", ["fast", "delayed", "late_runtime", "other_track", "other_output",
                                    "already_observed", "offline", "new_owner"])
def test_artwork_skip_reads_only_the_track_confirmed_by_runtime(controller, monkeypatch, outcome):
    owner, backend = setup(controller)
    owner.setViewActive(True)
    backend.playback = Playback(uri=URI, output_device_id="speaker-id", output_device="Speaker",
                                output_device_active=True, is_playing=True)
    backend.has_artwork_skip_status = Mock(return_value=outcome == "already_observed")
    backend.apply_artwork_skip_status = Mock()
    owner.transport.timeline = Mock(side_effect=SessionError("unavailable"))
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    initial = deepcopy(owner._session)
    next_uri = "spotify:track:0000000000000000000002"
    next_item = sha256(next_uri.encode()).hexdigest()[:24]
    next_session = deepcopy(initial)
    next_session["broadcast"]["playback"]["item_id"] = next_item
    runtime_reads = 0

    def runtime(binding, *, isolated=False):
        nonlocal runtime_reads
        if isolated:
            return {"success": True, "session": deepcopy(initial)}
        runtime_reads += 1
        session = initial if outcome == "late_runtime" and runtime_reads == 1 else next_session
        return {"success": True, "session": deepcopy(session)}

    status = owner.transport.playback_status.return_value
    status["playback"]["device"] = {"id": "speaker-id", "active": True, "name": "Speaker"}
    confirmations = []

    def observe(binding, *, timeout=None):
        if timeout is None:
            return status
        confirmations.append(binding)
        if outcome == "new_owner":
            backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = "another-profile"
        row = deepcopy(status)
        row["playback"]["uri"] = (URI if outcome == "delayed" and len(confirmations) == 1
                                   else "spotify:track:unrelated" if outcome == "other_track" else next_uri)
        if outcome == "other_output":
            row["playback"]["device"]["id"] = "different-id"
        return row

    monkeypatch.setattr("djconnect_pi.session_playback_control.sleep", lambda delay: None)
    owner.transport.active.side_effect = runtime
    owner.transport.playback_status.side_effect = observe
    owner.changed.emit()
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert owner.playbackArtworkCommand("synthetic-session", ITEM_ID, "next", epoch, "speaker-id")
    backend.jobs.pop(0)()  # One write, then the existing independent Runtime read.
    backend.jobs.pop(0)()
    if outcome == "late_runtime":
        assert not backend.jobs
        owner._playback_control._artwork_skip_runtime_timer.timeout.emit()
        backend.jobs.pop(0)()
    if outcome == "offline":
        owner._set_connection_offline(True)
    if backend.jobs:
        backend.jobs.pop(0)()
    owner.transport.playback_command.assert_called_once()
    assert len(confirmations) == (0 if outcome in {"already_observed", "offline"} else 2 if outcome == "delayed" else 1)
    if outcome in {"fast", "delayed", "late_runtime"}:
        applied = backend.apply_artwork_skip_status.call_args.args[1]
        assert applied["playback"]["uri"] == next_uri
        assert owner.screenState["playback"]["item_id"] == next_item
    else:
        backend.apply_artwork_skip_status.assert_not_called()


@pytest.mark.parametrize("change", ["none", "offline", "closed", "changed_track", "active_speaker"])
def test_speaker_question_admits_live_choices_and_only_explicitly_sets_output(controller, change):
    owner, backend = setup(controller)
    owner._loaded = True
    owner.setViewActive(True)
    owner._caps = {"capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
                   "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1}}
    backend.playback = Playback(uri=URI)
    provider_caps = {"supports_outputs": True, "supports_transfer_or_output_selection": True}
    backend.cfg.music_backend_capabilities = provider_caps
    selection = {"kind": "selected_entry", "session_id": "synthetic-session", "entry_id": "kept"}
    owner._selection, owner._selection_source = selection, "flow"
    owner._retained_flow = [{"session_id": "synthetic-session", "entry_id": "kept",
                            "retained_until": "2099-01-01T00:00:00Z"}]
    owner._session["broadcast"]["playback"]["state"] = "paused"
    empty_status = {**owner.transport.playback_status.return_value, "music_backend_capabilities": provider_caps}
    empty_status["playback"] = {"uri": URI, "is_playing": False, "device": None, "has_playback": True}
    owner.transport.playback_status.return_value = empty_status

    def answer(binding, request):
        assert request["text"] == "Toon beschikbare speakers."
        assert not request.get("selected")
        if change == "closed":
            owner.cancelSessionSpeakerChoice()
        if change == "changed_track":
            owner._session["broadcast"]["playback"]["item_id"] = "another-item"
        return {"success": True, "owner_profile_id": binding.resolved_profile_id,
                "client_message_id": request["client_message_id"],
                "conversation": {"schema_version": 1, "input_type": "text", "turn_id": "turn",
                                 "context": {"session_id": "synthetic-session"}, "entry_ids": []},
                "intent": {"intent": "list_outputs"},
                "playback_actions": [{"kind": "output", "command": "set_output", "value": "kitchen",
                    "device_id": "kitchen", "device_name": "Kitchen", "backend": "spotify_direct", "active": False}]}

    owner.transport.question = Mock(side_effect=answer)
    owner.transport.timeline = Mock(side_effect=SessionError("unavailable"))
    owner.transport.playback_output = Mock()
    epoch = owner.screenState["playback_control"]["transport_epoch"]
    assert owner.requestSessionSpeakerChoice("synthetic-session", ITEM_ID, epoch)
    assert not owner.requestSessionSpeakerChoice("synthetic-session", ITEM_ID, epoch)
    if change == "offline":
        owner._set_connection_offline(True)
    backend.jobs.pop(0)()
    assert owner._selection == selection and owner._selection_source == "flow"
    owner.transport.playback_command.assert_not_called()
    owner.transport.playback_output.assert_not_called()
    choices = owner.screenState["playback_control"]["outputs"]
    if change in {"offline", "closed", "changed_track"}:
        assert not choices
        assert owner.transport.question.call_count == (0 if change == "offline" else 1)
        return

    owner.transport.question.assert_called_once()
    assert choices["choices"] == [{"id": "kitchen", "name": "Kitchen", "active": False}]
    assert not choices["origin"]
    inactive = {"id": "kitchen", "name": "Kitchen", "active": change == "active_speaker",
                "cached": False, "is_restricted": False}
    owner.transport.playback_outputs = Mock(side_effect=[
        {**empty_status, "devices": [inactive]}, {**empty_status, "devices": [{**inactive, "active": True}]}])
    assert owner.setPlaybackOutput("synthetic-session", ITEM_ID, choices["lease"], "kitchen")
    backend.jobs.pop(0)()
    if change == "active_speaker":
        owner.transport.playback_output.assert_not_called()
    else:
        owner.transport.playback_output.assert_called_once_with(owner.transport.binding(), "kitchen", False)
        assert owner.screenState["playback_control"]["outputs"]["origin"] == "kitchen"
    owner.transport.playback_command.assert_not_called()


@pytest.mark.parametrize(("command", "wire", "value", "previous_repeat"), [
    ("seek_back_15", "seek_relative", -15000, "off"),
    ("seek_forward_15", "seek_relative", 15000, "off"),
    ("shuffle", "set_shuffle", False, "off"),
    ("repeat", "set_repeat", "track", "off"),
    ("repeat", "set_repeat", "context", "track"),
    ("repeat", "set_repeat", "off", "context"),
    ("toggle_favorite", "set_current_track_favorite", True, "off"),
])
@pytest.mark.parametrize("changed_output", [False, True])
def test_overlay_intent_rechecks_output_and_sends_only_one_explicit_adjustment(
    controller, command, wire, value, previous_repeat, changed_output,
):
    owner, backend = setup(controller)
    caps = {"supports_favorites": True, "supports_seek": True, "supports_shuffle": True, "supports_repeat": True}
    backend.cfg.music_backend_capabilities = caps
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    status = owner.transport.playback_status.return_value
    status["music_backend_capabilities"] = caps
    status["playback"].update(shuffle=True, repeat_state=previous_repeat, favorite_status=False, device={
        "id": "speaker-id", "name": "Another speaker" if changed_output else "Speaker",
        "active": True, "is_restricted": False,
    })
    owner.transport.playback_adjustment = Mock()
    owner.transport.playback_favorite = Mock()
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert owner.playbackCommand("synthetic-session", ITEM_ID, command, epoch)
    assert owner.state["playback_control"]["toggling_favorite"] == (command == "toggle_favorite")
    backend.jobs.pop()()
    assert not owner.state["playback_control"]["toggling_favorite"]
    owner.transport.playback_command.assert_not_called()
    if changed_output:
        owner.transport.playback_adjustment.assert_not_called()
        owner.transport.playback_favorite.assert_not_called()
        assert not backend.jobs
    elif command == "toggle_favorite":
        owner.transport.playback_favorite.assert_called_once_with(owner.transport.binding(), value, scope_current=ANY)
    else:
        owner.transport.playback_adjustment.assert_called_once_with(owner.transport.binding(), wire, value, scope_current=ANY)


@pytest.mark.parametrize(("liked", "alias", "observed_output", "expected"), [
    (True, True, "speaker-id", {"toggle_favorite": True}),
    (False, False, "speaker-id", {"toggle_favorite": False}),
    (True, False, "speaker-id", {}),
    (True, True, "different-id", {}),
])
def test_favorite_overlay_read_checks_exact_output_and_consistent_favorite_fields(
    controller, liked, alias, observed_output, expected,
):
    owner, backend = setup(controller)
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    backend.outputDeviceId = "speaker-id"
    owner.transport.playback_status.return_value["playback"].update(
        favorite_status=liked, is_liked=alias,
        device={"id": observed_output, "name": "Speaker", "active": True, "is_restricted": False},
    )
    owner.transport.playback_favorite = Mock()
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert owner.readPlaybackOverlay("synthetic-session", ITEM_ID, epoch, backend.outputDeviceId)
    backend.jobs.pop()()
    assert owner.state["playback_control"]["overlay_state"] == expected
    owner.transport.playback_favorite.assert_not_called()
    owner.transport.playback_command.assert_not_called()
    assert not backend.jobs


def test_favorite_toggle_does_not_reverse_an_externally_changed_favorite(controller):
    owner, backend = setup(controller)
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    backend.outputDeviceId = "speaker-id"
    playback = owner.transport.playback_status.return_value["playback"]
    playback.update(favorite_status=False,
                    device={"id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False})
    owner.transport.playback_favorite = Mock()
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert owner.readPlaybackOverlay("synthetic-session", ITEM_ID, epoch, backend.outputDeviceId)
    backend.jobs.pop()()
    assert owner.state["playback_control"]["overlay_state"] == {"toggle_favorite": False}

    playback["favorite_status"] = True
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "toggle_favorite", epoch)
    backend.jobs.pop()()
    owner.transport.playback_favorite.assert_not_called()
    assert not owner.state["playback_control"]["overlay_state"]


def test_same_playback_change_fences_an_older_overlay_observation(controller):
    owner, backend = setup(controller)
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    backend.outputDeviceId = "speaker-id"
    owner.transport.playback_status.return_value["playback"].update(
        favorite_status=True,
        device={"id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False},
    )
    epoch = owner.state["playback_control"]["transport_epoch"]
    revision = owner.state["playback_control"]["overlay_revision"]
    assert owner.readPlaybackOverlay("synthetic-session", ITEM_ID, epoch, "speaker-id")
    owner.playback_overlay_observation_changed("spotify:track:other", "speaker-id")
    owner.playback_overlay_observation_changed(URI, "other-output")
    assert owner.state["playback_control"]["overlay_revision"] == revision
    owner.playback_overlay_observation_changed(URI, "speaker-id")
    backend.jobs.pop()()
    assert owner.state["playback_control"]["overlay_revision"] == revision + 1
    assert owner.state["playback_control"]["overlay_state"] == {}
    assert owner.readPlaybackOverlay("synthetic-session", ITEM_ID, epoch, "speaker-id")
    backend.jobs.pop()()
    assert owner.state["playback_control"]["overlay_state"] == {"toggle_favorite": True}
    assert not backend.jobs


@pytest.mark.parametrize("command", ["repeat", "shuffle"])
@pytest.mark.parametrize("outcome", [
    "confirmed", "delayed", "still_old", "read_offline", "read_scope", "unreported",
    "stale_mode", "wrong_output", "close", "expired", "failed",
])
def test_overlay_mode_preview_preserves_other_confirmed_modes(controller, monkeypatch, command, outcome):
    monkeypatch.setattr("djconnect_pi.session_playback_control.MODE_CONFIRMATION_DELAY", 0)
    owner, backend = setup(controller)
    caps = {"supports_repeat": True, "supports_shuffle": True}
    backend.cfg.music_backend_capabilities = caps
    backend.outputDeviceId = "speaker-id"
    owner._session["broadcast"]["playback"]["target_name"] = "Speaker"
    status = owner.transport.playback_status.return_value
    status["music_backend_capabilities"] = caps
    status["playback"].update(repeat_state="track", shuffle=True,
        device={"id": backend.outputDeviceId, "name": "Speaker", "active": True, "is_restricted": False})
    owner.transport.playback_adjustment = Mock(side_effect=SessionError("uncertain") if outcome == "failed" else None)
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert owner.readPlaybackOverlay("synthetic-session", ITEM_ID, epoch, backend.outputDeviceId)
    backend.jobs.pop()()
    before = {"repeat": "track", "shuffle": True}
    target = "context" if command == "repeat" else False
    assert owner.state["playback_control"]["overlay_state"] == before
    assert owner.state["playback_control"]["next_repeat_mode"] == "context"

    assert owner.playbackCommand("synthetic-session", ITEM_ID, command, epoch)
    playback = owner.state["playback_control"]
    assert playback["overlay_preview"] == {command: target}
    assert playback["overlay_preview_output"] == backend.outputDeviceId
    assert playback["overlay_state"] == before
    assert playback["next_repeat_mode"] == ("off" if command == "repeat" else "context")
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, command, epoch)
    if outcome == "stale_mode":
        status["playback"].update(repeat_state="off", shuffle=False)
    elif outcome == "wrong_output":
        status["playback"]["device"]["id"] = "same-name-other-id"
    elif outcome == "close":
        owner.cancelPlaybackIntent()
    elif outcome == "expired":
        owner._playback_control._expire_mode_preview()
    backend.jobs.pop()()
    playback = owner.state["playback_control"]
    readback = {"confirmed", "delayed", "still_old", "read_offline", "read_scope", "unreported"}
    assert playback["overlay_preview"] == ({command: target} if outcome in readback else {})
    assert playback["overlay_state"] == ({} if outcome == "close" else before)

    if outcome in readback | {"expired", "failed"}:
        owner.transport.playback_adjustment.assert_called_once_with(owner.transport.binding(), "set_" + command, target, scope_current=ANY)
    else:
        owner.transport.playback_adjustment.assert_not_called()
    if outcome in readback:
        assert len(backend.jobs) == 1
        backend.jobs.pop()()  # Independent Runtime read.
        assert owner.state["playback_control"]["overlay_preview"] == {command: target}
        field = "repeat_state" if command == "repeat" else "shuffle"
        reads = 0

        def verify(_binding):
            nonlocal reads
            reads += 1
            assert owner.state["playback_control"]["overlay_preview"] == {command: target}
            if outcome == "confirmed" or (outcome == "delayed" and reads == 2):
                status["playback"][field] = target
            elif outcome == "unreported":
                status["playback"].pop(field)
            elif outcome == "read_offline" and reads == 2:
                raise SessionError("offline")
            elif outcome == "read_scope" and reads == 2:
                backend.outputDeviceId = "other-output"
                owner.playback_output_changed()
                status["playback"][field] = target
            return status

        owner.transport.playback_status.side_effect = verify
        epoch = owner.state["playback_control"]["transport_epoch"]
        assert owner.readPlaybackOverlay("synthetic-session", ITEM_ID, epoch, backend.outputDeviceId)
        backend.jobs.pop()()
        playback = owner.state["playback_control"]
        assert not playback["overlay_preview"]
        assert reads == (1 if outcome in {"confirmed", "unreported"} else 2)
        expected = {**before, command: target} if outcome in {"confirmed", "delayed"} else before
        if outcome == "unreported":
            expected.pop(command)
        assert playback["overlay_state"] == ({} if outcome == "read_scope" else expected)
        owner.transport.playback_adjustment.assert_called_once()


@pytest.mark.parametrize(("output_id", "progress_ms", "offset"), [
    ("speaker-id", 18_000, 42_000),
    ("other-id", 18_000, None),
    ("speaker-id", 59_301, 699),
    ("speaker-id", 59_500, 500),
    ("speaker-id", 59_501, None),
    ("speaker-id", True, None),
])
def test_session_seek_uses_fresh_progress_and_rechecks_the_exact_output(controller, output_id, progress_ms, offset):
    owner, backend = setup(controller)
    backend.outputDeviceId = "speaker-id"
    caps = {"supports_seek": True}
    backend.cfg.music_backend_capabilities = caps
    owner._session["broadcast"]["playback"].update(
        target_name="Speaker", duration_ms=180_000, position_ms=12_000)
    status = owner.transport.playback_status.return_value
    status["music_backend_capabilities"] = caps
    status["playback"].update(
        progress_ms=progress_ms, duration_ms=180_000,
        device={"id": output_id, "name": "Speaker", "active": True, "is_restricted": False})
    owner.transport.playback_seek_offset = Mock()
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert not owner.setPlaybackPosition("synthetic-session", ITEM_ID, epoch - 1, 60_000, "speaker-id")
    assert not owner.setPlaybackPosition("synthetic-session", ITEM_ID, epoch, 180_001, "speaker-id")
    assert not owner.setPlaybackPosition("synthetic-session", ITEM_ID, epoch, 60_000, "other-id")
    assert owner.setPlaybackPosition("synthetic-session", ITEM_ID, epoch, 60_000, "speaker-id")
    assert owner.state["playback_control"]["pending_seek_position_ms"] == 60_000
    assert owner.state["playback"]["position_ms"] == 12_000
    backend.jobs.pop()()
    if offset is None:
        owner.transport.playback_seek_offset.assert_not_called()
        assert owner.state["playback_control"]["pending_seek_position_ms"] == -1
        if progress_ms == 59_501:
            assert owner.state["playback_control"]["status"] == ""
    else:
        owner.transport.playback_seek_offset.assert_called_once_with(owner.transport.binding(), offset, scope_current=ANY)


@pytest.mark.parametrize("outcome", ["confirmed", "failed", "speaker", "item", "session", "closed"])
def test_session_seek_preview_ends_at_its_scoped_runtime_read(controller, outcome):
    owner, backend = setup(controller)
    backend.outputDeviceId = "speaker-id"
    caps = {"supports_seek": True}
    backend.cfg.music_backend_capabilities = caps
    owner._session["broadcast"]["playback"].update(
        target_name="Speaker", duration_ms=180_000, position_ms=12_000)
    status = owner.transport.playback_status.return_value
    status["music_backend_capabilities"] = caps
    status["playback"].update(progress_ms=18_000, duration_ms=180_000,
        device={"id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False})
    owner.transport.playback_seek_offset = Mock()
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert owner.setPlaybackPosition("synthetic-session", ITEM_ID, epoch, 0, "speaker-id")
    backend.jobs.pop()()
    assert owner.state["playback_control"]["pending_seek_position_ms"] == 0
    assert owner.state["playback"]["position_ms"] == 12_000
    assert owner.refreshing and len(backend.jobs) == 1
    owner.transport.playback_seek_offset.assert_called_once_with(owner.transport.binding(), -18_000, scope_current=ANY)

    readback = deepcopy(owner._session)
    readback["broadcast"]["playback"]["position_ms"] = 120
    owner.transport.active.side_effect = lambda *args, **kwargs: {"success": True, "session": readback}
    if outcome == "failed":
        owner._last_runtime_read = (owner.transport.binding(), owner._clock.now())
        owner.transport.active.side_effect = SessionError("offline")
    elif outcome == "speaker":
        backend.outputDeviceId = "successor-speaker"
        owner.playback_output_changed()
    elif outcome == "item":
        owner._session["broadcast"]["playback"]["item_id"] = "successor"
    elif outcome == "session":
        owner._session["session_id"] = "successor"
        owner._session["broadcast"]["session"]["session_id"] = "successor"
    elif outcome == "closed":
        owner.cancelPlaybackIntent()
    if outcome not in {"confirmed", "failed"}:
        assert owner.state["playback_control"]["pending_seek_position_ms"] == -1

    backend.jobs.pop()()
    assert owner.state["playback_control"]["pending_seek_position_ms"] == -1
    assert owner.state["playback"]["position_ms"] == (120 if outcome == "confirmed" else 12_000)
    assert not backend.jobs


@pytest.mark.parametrize("changed", ["item", "state", "profile", "backend_revision", "credential", "hidden"])
def test_transport_press_cannot_target_new_context_at_release(controller, changed):
    owner, backend = setup(controller)
    pressed_epoch = owner.state["playback_control"]["transport_epoch"]
    playback = owner._session["broadcast"]["playback"]
    if changed == "item":
        playback["item_id"] = "replacement"
    elif changed == "state":
        playback["state"] = "paused"
    elif changed == "profile":
        backend.cfg.active_profile_id = "replacement"
    elif changed == "backend_revision":
        backend.cfg.music_backend_revision += 1
    elif changed == "credential":
        backend.cfg.device_token = "replacement"
    else:
        owner.cancelPlaybackIntent()
    assert not owner.playbackCommand("synthetic-session", playback["item_id"], "next", pressed_epoch)
    assert not backend.jobs
    owner.transport.playback_command.assert_not_called()


def test_observed_item_round_trip_does_not_revalidate_a_transport_press(controller):
    owner, backend = setup(controller)
    pressed_epoch = owner.state["playback_control"]["transport_epoch"]
    playback = owner._session["broadcast"]["playback"]
    playback["item_id"] = "replacement"
    assert owner.state["playback_control"]["transport_epoch"] != pressed_epoch
    playback["item_id"] = ITEM_ID
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, "next", pressed_epoch)
    assert not backend.jobs


def test_transport_press_survives_position_update(controller):
    owner, backend = setup(controller)
    pressed_epoch = owner.state["playback_control"]["transport_epoch"]
    owner._session["broadcast"]["playback"].update(position_ms=1000, duration_ms=60000)
    assert owner.state["playback_control"]["transport_epoch"] == pressed_epoch
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next", pressed_epoch)
    assert len(backend.jobs) == 1


@pytest.mark.parametrize("reason", ["foreground", "hide", "session", "item", "state", "profile", "backend", "backend_revision", "unavailable", "private", "favorite", "end"])
def test_withdrawal_before_queued_command_prevents_dispatch_without_tick(controller, reason):
    owner, backend = setup(controller)
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "save_current_track")
    work = backend.jobs.pop()
    if reason == "foreground": owner.setForeground(False)
    elif reason == "hide": owner.setPlaybackControlsVisible(False)
    elif reason == "session": owner._session["session_id"] = "other"
    elif reason == "item": owner._session["broadcast"]["playback"]["item_id"] = "other"
    elif reason == "state": owner._session["broadcast"]["playback"]["state"] = "paused"
    elif reason == "profile": backend.cfg.active_profile_id = "other"
    elif reason == "backend": backend.cfg.music_backend = "later_manual"
    elif reason == "backend_revision": backend.cfg.music_backend_revision += 1
    elif reason == "unavailable": backend.cfg.music_backend_available = False
    elif reason == "private": backend.cfg.private_session = True
    elif reason == "favorite": backend.cfg.music_backend_capabilities["supports_favorites"] = False
    else: owner.end("synthetic-session")
    work()
    owner.transport.playback_command.assert_not_called()
    assert not owner._playback_control.running


@pytest.mark.parametrize("reason", ["foreground", "profile", "item", "hide", "end"])
def test_started_command_can_finish_but_late_success_cannot_publish_or_read(controller, reason):
    owner, backend = setup(controller)
    def late(*args, **_kwargs):
        if reason == "foreground": owner.setForeground(False)
        elif reason == "profile": backend.cfg.active_profile_id = "other"
        elif reason == "item": owner._session["broadcast"]["playback"]["item_id"] = "other"
        elif reason == "hide": owner.setPlaybackControlsVisible(False)
        else: owner.end("synthetic-session")
        return {"success": True}
    owner.transport.playback_command.side_effect = late
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    backend.jobs.pop()()
    owner.transport.playback_command.assert_called_once()
    owner.transport.active.assert_called_once()  # The preflight; no follow-up after withdrawal.
    assert owner.state["playback_control"]["status"] == ""


@pytest.mark.parametrize("error", ["uncertain", "offline", "unavailable", "invalid"])
def test_uncertain_command_never_replays_and_blocks_until_explicit_refresh(controller, error):
    owner, backend = setup(controller)
    owner.transport.playback_command.side_effect = SessionError(error)
    original = deepcopy(owner._session)
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    backend.jobs.pop()()
    assert not backend.jobs and owner._session == original
    assert owner.state["playback_control"]["status"] == "uncertain"
    owner.changed.emit();owner._expire()
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    owner.refreshPlayback()
    assert owner._running_action == "refresh" and len(backend.jobs) == 1
    assert owner.state["playback_control"]["status"] == "uncertain"
    owner.transport.playback_command.assert_called_once()


def test_observed_change_and_back_cannot_revive_queued_intent(controller):
    owner, backend = setup(controller)
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    owner._session["broadcast"]["playback"]["item_id"] = "other";owner.changed.emit()
    owner._session["broadcast"]["playback"]["item_id"] = ITEM_ID;owner.changed.emit()
    backend.jobs.pop()()
    owner.transport.playback_command.assert_not_called()


def test_denial_withdraws_only_current_private_client_context(controller):
    owner, backend = setup(controller)
    owner.transport.playback_command.side_effect = SessionError("denied")
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    backend.jobs.pop()()
    assert not owner.state["session_id"] and owner.state["error"] == "denied"
    assert backend.cfg.paired


@pytest.mark.parametrize("command", ["set_volume", "seek", "toggle", "", None, ["next"]])
def test_only_closed_supported_command_inputs_are_accepted(controller, command):
    owner, backend = setup(controller)
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, command)
    assert not backend.jobs


def test_favorite_requires_strict_advertised_capability(controller):
    owner, backend = setup(controller)
    backend.cfg.music_backend_capabilities = {"supports_favorites": "true"}
    assert not owner.state["playback_control"]["favorite"]
    assert not owner.playbackCommand("synthetic-session", ITEM_ID, "save_current_track")


def test_hide_round_trip_cancels_queued_intent_and_preserves_draft_context(controller):
    owner, backend = setup(controller)
    owner._selection = {"unchanged": "selection"}
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "pause")
    owner.setPlaybackControlsVisible(False);owner.setPlaybackControlsVisible(True)
    backend.jobs.pop()()
    owner.transport.playback_command.assert_not_called()
    assert owner._selection == {"unchanged": "selection"}


@pytest.mark.parametrize("reason", ["denied", "backend", "available", "capability", "profile", "item", "foreground"])
def test_fresh_owner_preflight_cannot_authorize_stale_or_unsupported_write(controller, reason):
    owner, backend = setup(controller)
    status = deepcopy(owner.transport.playback_status.return_value)
    def check(*args):
        if reason == "denied": raise SessionError("denied")
        if reason == "backend": status["music_backend"] = "music_assistant"
        elif reason == "available": status["backend_available"] = False
        elif reason == "capability": status["music_backend_capabilities"]["supports_favorites"] = False
        elif reason == "profile": backend.cfg.active_profile_id = "other"
        elif reason == "item": owner._session["broadcast"]["playback"]["item_id"] = "other"
        else: owner.setForeground(False)
        return status
    owner.transport.playback_status.side_effect = check
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "save_current_track")
    backend.jobs.pop()()
    owner.transport.playback_command.assert_not_called()



def test_real_held_command_does_not_block_end_in_isolated_qt_process():
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = """
from threading import Event
from copy import deepcopy
from unittest.mock import ANY, Mock
from PySide6.QtCore import QCoreApplication
from djconnect_pi.session_controller import SessionController
from test_session_controller import Backend
from test_session_playback_control import setup, ITEM_ID
app=QCoreApplication([]);backend=Backend();owner=SessionController(backend);owner._deadline_timer.stop()
setup((owner,backend));owner._playback_control.executor=None
entered=Event();release=Event()
owner.transport.end=Mock(return_value={'success':True})
owner.transport.active=Mock(side_effect=lambda *args, **kw:{'success':True,'session':None if owner._running_action=='end' else deepcopy(owner._session)})
owner.transport.capabilities=Mock(return_value={})
def held(*args, **_kwargs):
    entered.set()
    assert release.wait(3)
    return {'success':True}
owner.transport.playback_command.side_effect=held
assert owner.playbackCommand('synthetic-session',ITEM_ID,'next') and entered.wait(2)
owner.end('synthetic-session');assert len(backend.jobs)==1
backend.jobs.pop()()
owner.transport.end.assert_called_once()
assert not owner.state['session_id'] and not release.is_set()
release.set();owner._playback_control.executor.shutdown(wait=True);app.processEvents()
assert owner.transport.active.call_count==2 and not owner.state['session_id']
owner.shutdownImages()
"""
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root/"src")+os.pathsep+str(root/"tests")}
    result = subprocess.run([sys.executable, "-c", script], cwd=root, env=env, capture_output=True, text=True, timeout=12, check=False)
    assert result.returncode == 0, result.stdout + result.stderr



def test_closing_popout_before_dispatch_revokes_queued_command(controller):
    owner, backend = setup(controller)
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    owner.cancelPlaybackIntent()
    assert owner._playback_control.request is None
    backend.jobs.pop()()
    owner.transport.playback_status.assert_not_called()
    owner.transport.playback_command.assert_not_called()


@pytest.mark.parametrize("reason", ["item", "state", "missing", "revision"])
def test_fresh_backend_observation_must_match_original_rendered_item(controller, reason):
    owner, backend = setup(controller)
    status = owner.transport.playback_status.return_value
    if reason == "item": status["playback"]["uri"] = "spotify:track:0000000000000000000002"
    elif reason == "state": status["playback"]["is_playing"] = False
    elif reason == "missing": status.pop("playback")
    else: status["music_backend_revision"] += 1
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    backend.jobs.pop()()
    owner.transport.playback_command.assert_not_called()


def test_owner_session_withdrawn_at_preflight_cannot_dispatch_or_keep_old_context(controller):
    owner, backend = setup(controller)
    owner.transport.active.side_effect = None
    owner.transport.active.return_value = {"success": True, "session": None}
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    backend.jobs.pop()()
    owner.transport.playback_command.assert_not_called()
    assert not owner.state["session_id"]


@pytest.mark.parametrize("boundary", ["owner", "status", "command"])
@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("body", ["malformed", "non_object"])
def test_real_transport_denial_withdraws_current_session_and_draft_without_unpairing(controller, monkeypatch, boundary, status, body):
    owner, backend = setup(controller)
    token = backend.cfg.device_token
    draft = {"text": "Synthetic private draft"}
    owner.contextCleared.connect(lambda: draft.update(text=""))
    response = Mock(status_code=status)
    if body == "non_object": response.json.return_value = []
    else: response.json.side_effect = ValueError("not JSON")
    request = Mock(return_value=response)
    class IsolatedSession:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def request(self, *args, **kwargs):
            assert self.trust_env is False
            return request(*args, **kwargs)
    monkeypatch.setattr(requests, "Session", IsolatedSession)
    name = {"owner": "active", "status": "playback_status", "command": "playback_command"}[boundary]
    setattr(owner.transport, name, getattr(SessionTransport, name).__get__(owner.transport, SessionTransport))
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next")
    backend.jobs.pop()()
    assert not owner.state["session_id"] and not owner._session
    assert owner.state["error"] == "denied" and not draft["text"]
    assert backend.cfg.paired and backend.cfg.device_token == token
    assert not backend.jobs  # No refresh or replay after an authoritative denial.
    request.assert_called_once()
    response.json.assert_not_called()


@pytest.mark.parametrize(("action", "command", "capability"), [
    ("seek_forward_15", "seek_relative", "supports_seek"),
    ("seek_to", "seek_relative", "supports_seek"),
    ("shuffle", "set_shuffle", "supports_shuffle"),
    ("repeat", "set_repeat", "supports_repeat"),
    ("toggle_favorite", "set_current_track_favorite", "supports_favorites"),
])
@pytest.mark.parametrize("route", ["websocket", "https_fallback"])
def test_overlay_action_is_not_sent_to_replacement_output(controller, monkeypatch, action, command, capability, route):
    owner, backend = setup(controller)
    backend.outputDeviceId = "speaker-id"
    caps = {capability: True}
    backend.cfg.music_backend_capabilities = caps
    owner._session["broadcast"]["playback"].update(
        target_name="Speaker", duration_ms=180_000, position_ms=12_000)
    transport = owner.transport
    status = transport.playback_status.return_value
    status["music_backend_capabilities"] = caps
    status["playback"].update(
        progress_ms=18_000, duration_ms=180_000, shuffle=True, repeat_state="off", favorite_status=False,
        device={"id": "speaker-id", "name": "Speaker", "active": True, "is_restricted": False})
    transport.active_session_id = lambda: "synthetic-session"
    transport.paired_websocket = Mock()
    sent = Mock()
    fallback = Mock(side_effect=SessionError("uncertain"))
    monkeypatch.setattr("djconnect_pi.session_transport.requests.Session.request", fallback)

    def send(operation, payload, *, write, current, **_kwargs):
        assert operation == "command" and write and payload["command"] == command and current()
        backend.outputDeviceId = "other-id"
        owner.playback_output_changed()
        if route == "https_fallback":
            return None
        if not current():
            raise PairedDenied("profile_changed")
        sent(payload)
        return PairedReply(200, {"success": True})

    transport.paired_websocket.request.side_effect = send
    epoch = owner.state["playback_control"]["transport_epoch"]
    if action == "seek_to":
        assert owner.setPlaybackPosition("synthetic-session", ITEM_ID, epoch, 60_000, "speaker-id")
    else:
        assert owner.playbackCommand("synthetic-session", ITEM_ID, action, epoch)
    backend.jobs.pop()()
    transport.paired_websocket.request.assert_called_once()
    sent.assert_not_called()
    fallback.assert_not_called()


def test_play_request_does_not_send_after_the_current_track_is_replaced(controller):
    owner, backend = setup(controller)
    transport = owner.transport
    transport.playback_command = SessionTransport.playback_command.__get__(transport)
    transport.active_session_id = lambda: "synthetic-session"
    transport.paired_websocket = Mock()
    sent = Mock()

    def send(operation, payload, *, write, current, **_kwargs):
        assert operation == "command" and write and payload["command"] == "next" and current()
        owner._session["broadcast"]["playback"]["item_id"] = "replacement"
        owner.changed.emit()
        if not current():
            raise PairedDenied("profile_changed")
        sent(payload)
        return PairedReply(200, {"success": True})

    transport.paired_websocket.request.side_effect = send
    epoch = owner.state["playback_control"]["transport_epoch"]
    assert owner.playbackCommand("synthetic-session", ITEM_ID, "next", epoch)
    backend.jobs.pop()()
    transport.paired_websocket.request.assert_called_once()
    sent.assert_not_called()
