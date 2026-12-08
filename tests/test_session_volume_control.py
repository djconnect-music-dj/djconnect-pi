"""Real Session controller and HTTP boundary, synthetic owner/output only."""
from copy import deepcopy
from unittest.mock import ANY, Mock

import pytest
import requests
from PySide6.QtTest import QTest
from test_session_playback_control import ITEM_ID, setup

from djconnect_pi.paired_websocket import PairedDenied, PairedReply
from djconnect_pi.session_playback_control import volume_observation
from djconnect_pi.session_transport import SessionError, SessionTransport

pytest_plugins = ["test_session_controller", "test_session_transport"]
SID = "synthetic-session"


def setup_volume(controller, provider="spotify_direct", percent=30):
    owner, backend = setup(controller)
    backend.cfg.music_backend = provider
    backend.cfg.music_backend_capabilities["supports_volume"] = True
    status = owner.transport.playback_status.return_value
    status["music_backend"] = provider
    status["music_backend_capabilities"]["supports_volume"] = True
    status["playback"].update(volume_percent=percent, volume=percent,
        device={"id": "synthetic-output", "name": "<b>Literal output</b>",
                "active": True, "is_restricted": False, "supports_volume": True})
    if provider == "music_assistant":
        status["playback"]["device"] = {"id": "media_player.synthetic", "entity_id": "media_player.synthetic", "name": "Synthetic MA", "is_active": True}
    owner.transport.playback_volume = Mock(return_value={"success": True, "playback": {"volume_percent": 99}})
    return owner, backend, status


def read_ready(owner, backend):
    assert owner.readPlaybackVolume(SID, ITEM_ID)
    assert owner.busy
    backend.jobs.pop()()
    observation = owner.state["playback_control"]["volume"]
    assert observation and not owner.busy
    assert not backend.jobs  # No independent refresh is invented for an observation.
    return observation


def test_offline_session_keeps_the_last_display_volume_without_its_lease(controller):
    owner, backend, _ = setup_volume(controller, percent=0)
    prior = read_ready(owner, backend)

    owner._set_connection_offline(True)
    control = owner.state["playback_control"]
    assert control["display_volume_percent"] == 0
    assert not control["enabled"] and not control["volume"]
    assert not owner.readPlaybackVolume(SID, ITEM_ID)
    owner._set_connection_offline(False)
    assert not owner.setPlaybackVolume(SID, ITEM_ID, prior["lease"], 15)
    assert read_ready(owner, backend)["lease"] != prior["lease"]
    owner.transport.playback_volume.assert_not_called()


@pytest.mark.parametrize("withdrawal", ["timer", "output", "output_identity", "hide"])
def test_closed_volume_keeps_a_short_display_sample_without_a_write_lease(controller, withdrawal):
    owner, backend, _ = setup_volume(controller, percent=0)
    observation = read_ready(owner, backend)
    owner.dismissPlaybackVolume()

    control = owner.state["playback_control"]
    assert control["display_volume_percent"] == 0
    assert not control["volume"]
    assert not owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 20)
    assert not backend.jobs

    if withdrawal == "timer":
        owner._playback_control._volume_display_timer.start(1)
        QTest.qWait(20)
    elif withdrawal == "output":
        owner._session["broadcast"]["playback"]["target_name"] = "Replacement output"
    elif withdrawal == "output_identity":
        owner.playback_output_changed()
    else:
        owner.setPlaybackControlsVisible(False)
    assert owner.state["playback_control"]["display_volume_percent"] is None


@pytest.mark.parametrize("provider", ["spotify_direct", "music_assistant"])
@pytest.mark.parametrize("percent", [0, 1, 60, 85])
def test_explicit_read_preserves_actual_zero_or_above_limit_without_writing(controller, provider, percent):
    owner, backend, _ = setup_volume(controller, provider, percent)
    original = deepcopy(owner._session)
    owner._selection = {"synthetic": "unchanged"}
    observation = read_ready(owner, backend)
    assert observation["percent"] == percent
    assert observation["output_id"]
    assert owner._session == original and owner._selection == {"synthetic": "unchanged"}
    owner.transport.active.assert_called_once()
    owner.transport.playback_status.assert_called_once()
    owner.transport.playback_volume.assert_not_called()
    owner.transport.playback_command.assert_not_called()


@pytest.mark.parametrize("provider", ["spotify_direct", "music_assistant"])
@pytest.mark.parametrize("state", ["playing", "paused"])
@pytest.mark.parametrize("target", [0, 1, 60])
def test_one_explicit_intent_checks_fresh_target_and_never_imports_command_volume(
    controller, monkeypatch, provider, state, target,
):
    monkeypatch.setattr("djconnect_pi.session_playback_control.VOLUME_CONFIRMATION_DELAY", 0)
    owner, backend, status = setup_volume(controller, provider)
    owner._session["broadcast"]["playback"]["state"] = state
    status["playback"]["is_playing"] = state == "playing"
    if provider == "music_assistant":
        status["playback"]["device"]["is_active"] = state == "playing"
    observation = read_ready(owner, backend)
    original = deepcopy(owner._session)
    assert owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], target)
    assert owner.state["playback_control"]["pending_volume_percent"] == target
    assert not owner.state["playback_control"]["volume"]
    assert not owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], target)
    backend.jobs.pop()()
    owner.transport.playback_volume.assert_called_once_with(owner.transport.binding(), target, provider, scope_current=ANY)
    assert owner._session == original and not owner.state["playback_control"]["volume"]
    assert owner.state["playback_control"]["status"] == "accepted"
    assert owner.state["playback_control"]["display_volume_percent"] == 30
    assert owner._running_action == "refresh" and len(backend.jobs) == 1


@pytest.mark.parametrize("outcome", [
    "fresh", "zero", "offline", "wrong_output", "conflict", "late_scope",
    "transient", "still_old", "followup_offline", "late_followup",
])
def test_accepted_volume_uses_independent_display_readback_without_a_write_lease(controller, monkeypatch, outcome):
    monkeypatch.setattr("djconnect_pi.session_playback_control.VOLUME_CONFIRMATION_DELAY", 0)
    owner, backend, status = setup_volume(controller)
    backend.outputDeviceId = "synthetic-output"
    initial = read_ready(owner, backend)
    original = deepcopy(owner._session)
    owner.transport.playback_status.reset_mock()
    followup = {"transient", "still_old", "followup_offline", "late_followup"}

    def observe(binding):
        assert binding == owner.transport.binding()
        reads = owner.transport.playback_status.call_count
        if reads == 1:
            return status
        assert owner.state["playback_control"]["pending_volume_percent"] == 40
        assert owner.state["playback_control"]["display_volume_percent"] is None
        assert not owner.state["playback_control"]["volume"]
        owner.transport.playback_volume.assert_called_once()
        if outcome == "offline" or (outcome == "followup_offline" and reads == 3):
            raise SessionError("offline")
        if outcome in followup and reads == 2:
            return status
        observed = deepcopy(status)
        percent = {"zero": 0, "still_old": 30}.get(outcome, 38)
        observed["playback"].update(volume_percent=percent, volume=percent)
        if outcome == "wrong_output":
            observed["playback"]["device"]["id"] = "other-output"
        elif outcome == "conflict":
            observed["playback"]["volume"] = 25
        elif outcome in {"late_scope", "late_followup"}:
            backend.outputDeviceId = "other-output"
            owner.playback_output_changed()
        return observed

    owner.transport.playback_status.side_effect = observe
    assert owner.setPlaybackVolume(SID, ITEM_ID, initial["lease"], 40)
    backend.jobs.pop()()
    control = owner.state["playback_control"]
    assert owner._session == original and not control["volume"]
    assert control["pending_volume_percent"] is None
    expected = {"fresh": 38, "zero": 0, "transient": 38, "still_old": 30}.get(outcome)
    assert control["display_volume_percent"] == expected
    assert not owner.setPlaybackVolume(SID, ITEM_ID, initial["lease"], 35)
    owner.transport.playback_volume.assert_called_once_with(owner.transport.binding(), 40, "spotify_direct", scope_current=ANY)
    assert owner.transport.playback_status.call_count == (3 if outcome in followup else 2)
    if outcome in {"late_scope", "late_followup"}:
        assert not backend.jobs
    else:
        assert len(backend.jobs) == 1
        assert control["status"] == "accepted"
        assert control["volume_status"] == ("" if expected is not None else "unavailable")


@pytest.mark.parametrize("provider", ["spotify_direct", "music_assistant"])
@pytest.mark.parametrize("reason", ["missing", "none", "bool", "string", "float", "conflict", "no_target", "capability"])
def test_unsupported_or_missing_observation_never_gets_a_default(controller, provider, reason):
    owner, backend, status = setup_volume(controller, provider)
    playback = status["playback"]
    if reason in {"missing", "none"}:
        playback.pop("volume_percent");playback.pop("volume")
        if reason == "none": playback["volume_percent"] = None
    elif reason in {"bool", "string", "float"}:
        playback["volume_percent"] = {"bool": True, "string": "30", "float": 30.0}[reason]
    elif reason == "conflict": playback["volume"] = 31
    elif reason == "no_target": playback["device"]["id"] = ""
    else: status["music_backend_capabilities"]["supports_volume"] = False
    assert owner.readPlaybackVolume(SID, ITEM_ID)
    backend.jobs.pop()()
    assert not owner.state["playback_control"]["volume"]
    assert owner.state["playback_control"]["volume_status"] == "unavailable"
    assert owner.state["playback_control"]["enabled"]  # A failed read is not a write-uncertainty latch.
    owner.transport.playback_volume.assert_not_called()


@pytest.mark.parametrize("field,value", [("active", False), ("supports_volume", False), ("supports_volume", "true"), ("is_restricted", True), ("is_restricted", None)])
def test_spotify_current_output_requires_strict_writable_device_fields(controller, field, value):
    owner, backend, status = setup_volume(controller)
    status["playback"]["device"][field] = value
    assert owner.readPlaybackVolume(SID, ITEM_ID)
    backend.jobs.pop()()
    assert not owner.state["playback_control"]["volume"]
    owner.transport.playback_volume.assert_not_called()


@pytest.mark.parametrize("reason", ["output", "observed_volume", "backend_revision", "backend", "capability", "restricted", "uri", "state"])
def test_fresh_status_change_rejects_queued_volume_without_any_effect(controller, reason):
    owner, backend, status = setup_volume(controller)
    observation = read_ready(owner, backend)
    assert owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 40)
    if reason == "output": status["playback"]["device"]["id"] = "other-output"
    elif reason == "observed_volume": status["playback"].update(volume=31, volume_percent=31)
    elif reason == "backend_revision": status["music_backend_revision"] += 1
    elif reason == "backend": status["music_backend"] = "music_assistant"
    elif reason == "capability": status["music_backend_capabilities"]["supports_volume"] = False
    elif reason == "restricted": status["playback"]["device"]["is_restricted"] = True
    elif reason == "uri": status["playback"]["uri"] = "other-track"
    else: status["playback"]["is_playing"] = False
    backend.jobs.pop()()
    owner.transport.playback_volume.assert_not_called()
    assert owner.state["playback_control"]["status"] == "uncertain"
    assert not backend.jobs


@pytest.mark.parametrize("reason", ["hide", "close", "foreground", "profile", "item", "output_identity", "backend", "capability", "end"])
def test_local_withdrawal_cancels_queued_volume_before_owner_or_status_read(controller, reason):
    owner, backend, _ = setup_volume(controller)
    observation = read_ready(owner, backend)
    owner.transport.active.reset_mock();owner.transport.playback_status.reset_mock()
    assert owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 40)
    work = backend.jobs.pop()
    if reason == "hide": owner.setPlaybackControlsVisible(False)
    elif reason == "close": owner.cancelPlaybackIntent()
    elif reason == "foreground": owner.setForeground(False)
    elif reason == "profile": backend.cfg.active_profile_id = "other"
    elif reason == "item": owner._session["broadcast"]["playback"]["item_id"] = "other"
    elif reason == "output_identity": owner.playback_output_changed()
    elif reason == "backend": backend.cfg.music_backend_revision += 1
    elif reason == "capability": backend.cfg.music_backend_capabilities["supports_volume"] = False
    else: owner.end(SID)
    work()
    owner.transport.active.assert_not_called()
    owner.transport.playback_status.assert_not_called()
    owner.transport.playback_volume.assert_not_called()
    assert not owner.state["playback_control"]["volume"]


@pytest.mark.parametrize("target", [True, -1, 61, 100, 1.0, None, "1"])
def test_untyped_or_out_of_range_release_does_not_queue(controller, target):
    owner, backend, _ = setup_volume(controller)
    observation = read_ready(owner, backend)
    assert not owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], target)
    assert not backend.jobs
    owner.transport.playback_volume.assert_not_called()


def test_lease_close_reopen_and_new_observation_cannot_authorize_old_drag(controller):
    owner, backend, _ = setup_volume(controller)
    old = read_ready(owner, backend)
    owner.cancelPlaybackIntent()
    assert not owner.setPlaybackVolume(SID, ITEM_ID, old["lease"], 40)
    current = read_ready(owner, backend)
    assert current["lease"] != old["lease"]
    assert not owner.setPlaybackVolume(SID, ITEM_ID, old["lease"], 40)
    assert not backend.jobs


@pytest.mark.parametrize("error", ["uncertain", "offline", "unavailable"])
def test_unconfirmed_volume_is_never_replayed_or_displayed_optimistically(controller, error):
    owner, backend, _ = setup_volume(controller)
    observation = read_ready(owner, backend)
    owner.transport.playback_volume.side_effect = SessionError(error)
    assert owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 40)
    backend.jobs.pop()()
    assert not owner.state["playback_control"]["volume"]
    owner.changed.emit();owner._expire()
    assert not owner.readPlaybackVolume(SID, ITEM_ID)
    assert not owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 40)
    owner.transport.playback_volume.assert_called_once()
    assert not backend.jobs


@pytest.mark.parametrize("boundary", ["read", "write"])
def test_denial_withdraws_session_volume_but_preserves_pairing(controller, boundary):
    owner, backend, _ = setup_volume(controller)
    if boundary == "read":
        owner.transport.playback_status.side_effect = SessionError("denied")
        assert owner.readPlaybackVolume(SID, ITEM_ID)
    else:
        observation = read_ready(owner, backend)
        owner.transport.playback_volume.side_effect = SessionError("denied")
        assert owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 40)
    backend.jobs.pop()()
    assert not owner.state["session_id"] and owner.state["error"] == "denied"
    assert backend.cfg.paired and not owner.state["playback_control"]["volume"]


@pytest.mark.parametrize("provider", ["spotify_direct", "music_assistant"])
@pytest.mark.parametrize("target", [0, 1, 2, 59, 60])
def test_actual_http_volume_payload_uses_pinned_backend_units_once(transport, provider, target):
    client, _, request, _ = transport
    client.playback_volume(client.binding(), target, provider)
    assert request.call_count == 1
    args, kwargs = request.call_args
    assert args[0] == "POST" and args[1].endswith("/api/djconnect/v1/command")
    assert kwargs["json"]["command"] == "set_volume"
    assert kwargs["json"]["client_type"] == "raspberry_pi"
    wire = kwargs["json"]["value"]
    assert wire == (target / 100 if provider == "music_assistant" else target)
    assert type(wire) is (float if provider == "music_assistant" else int)
    assert not ({"expected_session", "session_id", "item_id", "output_id", "backend"} & set(kwargs["json"]))
    assert kwargs["allow_redirects"] is False and kwargs["stream"] is True


@pytest.mark.parametrize("value", [True, -1, 61, 1.0, None, "1"])
def test_transport_rejects_untyped_volume_without_http(transport, value):
    client, _, request, _ = transport
    with pytest.raises(SessionError, match="invalid"):
        client.playback_volume(client.binding(), value, "music_assistant")
    request.assert_not_called()


@pytest.mark.parametrize("provider", [None, True, [], "", "later_manual"])
def test_transport_rejects_unknown_backend_without_http(transport, provider):
    client, _, request, _ = transport
    with pytest.raises(SessionError, match="invalid"):
        client.playback_volume(client.binding(), 1, provider)
    request.assert_not_called()


def test_actual_volume_http_timeout_has_no_fallback_or_retry(transport):
    client, _, request, _ = transport
    request.side_effect = requests.Timeout()
    with pytest.raises(SessionError, match="uncertain"):
        client.playback_volume(client.binding(), 1, "music_assistant")
    assert request.call_count == 1


@pytest.mark.parametrize(("changes", "status", "command", "category"), [
    ({}, 200, "set_volume", "volume_unsupported"),
    ({"success": 0}, 200, "set_volume", "uncertain"),
    ({"error_scope": "backend"}, 200, "set_volume", "uncertain"),
    ({"command": "volume_delta"}, 200, "set_volume", "uncertain"),
    ({"error": "volume_command_failed"}, 200, "set_volume", "uncertain"),
    ({"capability": "supports_seek"}, 200, "set_volume", "uncertain"),
    ({}, 409, "set_volume", "conflict"),
    ({}, 200, "pause", "uncertain"),
])
def test_http_recognizes_only_the_matching_volume_capability_rejection(transport, changes, status, command, category):
    client, _, request, response = transport
    response.status_code = status
    response.json.return_value = {"success": False, "error_scope": "command", "command": "set_volume",
                                  "error": "unsupported_backend_capability", "capability": "supports_volume",
                                  **changes}
    binding = client.binding()
    with pytest.raises(SessionError, match=f"^{category}$"):
        if command == "set_volume":
            client.playback_volume(binding, 20, "spotify_direct")
        else:
            client.playback_command(binding, command)
    assert request.call_count == 1


@pytest.mark.parametrize("provider", ["spotify_direct", "music_assistant"])
def test_confirmed_volume_rejection_only_hides_volume_on_the_observed_output(controller, provider):
    owner, backend, status = setup_volume(controller, provider)
    device = status["playback"]["device"]
    backend.outputDeviceId = device["id"]
    original = deepcopy(owner._session)
    volume = read_ready(owner, backend)
    owner.transport.playback_volume.side_effect = SessionError("volume_unsupported")
    assert owner.setPlaybackVolume(SID, ITEM_ID, volume["lease"], 20)
    backend.jobs.pop()()
    control = owner.state["playback_control"]
    assert control["enabled"] and not control["volume_supported"] and not control["status"]
    assert not control["volume"] and control["display_volume_percent"] is None
    assert not backend.jobs and owner._session == original
    assert backend.cfg.music_backend_capabilities["supports_volume"] is True
    assert not owner.readPlaybackVolume(SID, ITEM_ID)
    owner.setPlaybackControlsVisible(False)
    owner.setPlaybackControlsVisible(True)
    assert not owner.state["playback_control"]["volume_supported"]
    owner._playback_control.hide(reset=True)
    assert not owner.state["playback_control"]["volume_supported"]

    backend.outputDeviceId = ""
    owner.playback_output_changed()
    assert owner.readPlaybackVolume(SID, ITEM_ID)
    backend.jobs.pop()()
    assert not owner.state["playback_control"]["volume"]  # An older UI snapshot grants no lease.
    backend.outputDeviceId = device["id"]
    owner.playback_output_changed()
    assert not owner.state["playback_control"]["volume_supported"]

    backend.outputDeviceId = "media_player.replacement"
    device.update(id=backend.outputDeviceId, entity_id=backend.outputDeviceId)
    owner.playback_output_changed()
    assert owner.state["playback_control"]["volume_supported"]
    assert read_ready(owner, backend)["output_id"] == backend.outputDeviceId
    owner.transport.playback_volume.assert_called_once_with(owner.transport.binding(), 20, provider, scope_current=ANY)
    assert owner.playbackCommand(SID, ITEM_ID, "pause")
    backend.jobs.pop()()
    owner.transport.playback_command.assert_called_once_with(owner.transport.binding(), "pause", scope_current=ANY)


def test_raw_aliases_and_ma_identity_must_not_contradict(controller):
    _, _, status = setup_volume(controller, "music_assistant", 0)
    assert volume_observation(status, "music_assistant")["percent"] == 0
    status["playback"]["device"]["entity_id"] = "media_player.other"
    with pytest.raises(SessionError): volume_observation(status, "music_assistant")


@pytest.mark.parametrize("boundary", ["read", "write"])
@pytest.mark.parametrize("reason", ["hide", "foreground", "profile", "item", "end"])
def test_started_volume_result_after_withdrawal_cannot_publish_or_refresh(controller, boundary, reason):
    owner, backend, _ = setup_volume(controller)
    if boundary == "write":
        lease = read_ready(owner, backend)["lease"]
        assert owner.setPlaybackVolume("synthetic-session", ITEM_ID, lease, 1)
    else:
        assert owner.readPlaybackVolume("synthetic-session", ITEM_ID)
    work = backend.jobs.pop()
    def late(*args, **kwargs):
        if reason == "hide": owner.setPlaybackControlsVisible(False)
        elif reason == "foreground": owner.setForeground(False)
        elif reason == "profile": backend.cfg.active_profile_id = "other"
        elif reason == "item": owner._session["broadcast"]["playback"]["item_id"] = "other"
        else: owner.end("synthetic-session")
        return {"success": True} if boundary == "write" else owner.transport.playback_status.return_value
    target = owner.transport.playback_volume if boundary == "write" else owner.transport.playback_status
    target.side_effect = late
    owner.transport.active.reset_mock()
    work()
    assert not owner.state["playback_control"]["volume"]
    assert owner.state["playback_control"]["status"] == ""
    owner.transport.active.assert_called_once()
    if reason != "end": assert not backend.jobs


@pytest.mark.parametrize("boundary", ["read", "write"])
def test_real_held_volume_worker_keeps_end_available(boundary):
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
from test_session_volume_control import setup_volume, read_ready, ITEM_ID
app=QCoreApplication([]);backend=Backend();owner=SessionController(backend);owner._deadline_timer.stop()
setup_volume((owner,backend))
boundary=BOUNDARY
if boundary=='write': lease=read_ready(owner,backend)['lease']
owner._playback_control.executor=None
entered=Event();release=Event()
owner.transport.end=Mock(return_value={'success':True})
owner.transport.active=Mock(side_effect=lambda *a,**k:{'success':True,'session':None if owner._running_action=='end' else deepcopy(owner._session)})
owner.transport.capabilities=Mock(return_value={})
def held(*args, **kwargs):
    entered.set();assert release.wait(3)
    return {'success':True} if boundary=='write' else owner.transport.playback_status.return_value
if boundary=='write': owner.transport.playback_volume.side_effect=held
else: owner.transport.playback_status.side_effect=held
assert (owner.setPlaybackVolume('synthetic-session',ITEM_ID,lease,1) if boundary=='write' else owner.readPlaybackVolume('synthetic-session',ITEM_ID))
assert entered.wait(2)
owner.end('synthetic-session');assert len(backend.jobs)==1
backend.jobs.pop()();owner.transport.end.assert_called_once()
assert not owner.state['session_id'] and not release.is_set()
release.set();owner._playback_control.executor.shutdown(wait=True);app.processEvents()
assert not owner.state['playback_control']['volume'] and not owner.state['session_id']
assert owner.transport.active.call_count==2
owner.shutdownImages()
""".replace("BOUNDARY", repr(boundary))
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root/"src")+os.pathsep+str(root/"tests")}
    result = subprocess.run([sys.executable, "-c", script], cwd=root, env=env,
                            capture_output=True, text=True, timeout=12, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("route", ["websocket", "https_fallback"])
def test_wide_volume_does_not_send_after_the_output_changes_at_transport_dispatch(controller, monkeypatch, route):
    owner, backend, _ = setup_volume(controller)
    transport = owner.transport
    transport.playback_volume = SessionTransport.playback_volume.__get__(transport)
    transport.active_session_id = lambda: SID
    transport.paired_websocket = Mock()
    sent = Mock()
    fallback = Mock(side_effect=SessionError("uncertain"))
    monkeypatch.setattr("djconnect_pi.session_transport.requests.Session.request", fallback)

    def send(operation, payload, *, write, current, **_kwargs):
        assert operation == "command" and write and payload["session_id"] == SID
        assert payload["command"] == "set_volume" and current()
        backend.outputDeviceId = "replacement"
        owner.playback_output_changed()
        if route == "https_fallback":
            return None
        if not current():
            raise PairedDenied("profile_changed")
        sent(payload)
        return PairedReply(200, {"success": True})

    transport.paired_websocket.request.side_effect = send
    observation = read_ready(owner, backend)
    assert owner.setPlaybackVolume(SID, ITEM_ID, observation["lease"], 40)
    backend.jobs.pop()()

    transport.paired_websocket.request.assert_called_once()
    sent.assert_not_called()
    fallback.assert_not_called()
    assert not owner.state["playback_control"]["volume"]
