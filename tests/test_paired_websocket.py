import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call

import pytest
import websocket

from djconnect_pi.config import Config
from djconnect_pi.ha import DJConnectError, HAClient, StaleBackendAction
from djconnect_pi.paired_websocket import (
    ACTION_PATH,
    ACTIONS,
    ASK_DJ_AGENT_UNAVAILABLE,
    BROADCAST,
    BROADCAST_PATH,
    EXECUTE,
    MOMENT_SPEAKER_PLAY,
    PERSONA_REACTION,
    PERSONA_REACTION_CANCEL,
    PERSONA_REACTION_OBSERVE,
    READ,
    RECOVER,
    SETTINGS_UPDATE,
    STATUS,
    SUBSCRIBE,
    PairedDenied,
    PairedWebSocket,
    PairedWriteUnconfirmed,
)
from djconnect_pi.session_transport import SessionError, SessionTransport
from djconnect_pi.shared_settings import SharedSettingsClient

POLICY = {
    "requires_authenticated_tls": True, "after_send_retry": "reconcile_original_operation_only",
    "commands": [READ, EXECUTE, STATUS], "read_operations": ["session/active", "command", "ask_dj/moments"],
    "action_operations": ["command", "ask_dj/message", "ask_dj/moments/request"],
    "read_commands": ["status"], "action_commands": ["next"],
}
CONTEXT = {"success": True, "contract_version": 1, "ha_install_id": "installation-fixture", "pi_wss": POLICY}
ORIGIN = "https://ha-dev.example.test"


def http_response(body):
    response = Mock(status_code=200)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.json.return_value = body
    return response


class Socket:
    def __init__(self, packets, *, audience=ACTIONS, installation=CONTEXT["ha_install_id"], status=101):
        auth = {"type": "auth_ok", "audience": audience, "protocol_version": 1}
        if audience == ACTIONS:
            auth.update(CONTEXT, connection_id="connection", operation_epoch="epoch",
                        commands=POLICY["commands"], read_operations=POLICY["read_operations"],
                        action_operations=POLICY["action_operations"], ha_install_id=installation)
        else:
            auth["commands"] = [SUBSCRIBE, RECOVER]
        challenge = {"type": "auth_required", "audience": audience, "protocol_version": 1}
        self.frames = iter([challenge, auth, *packets])
        self.sent = []
        self.timeout = None
        self.status = status
        self.shutdown = Mock()

    def getstatus(self):
        return self.status

    def recv(self):
        frame = next(self.frames)
        if isinstance(frame, Exception):
            raise frame
        if callable(frame):
            frame = frame(self.sent[-1])
        return json.dumps(frame)

    def recv_data(self, *, control_frame):
        assert control_frame
        return websocket.ABNF.OPCODE_TEXT, self.recv().encode()

    def send(self, raw):
        self.sent.append(json.loads(raw))

    def settimeout(self, value):
        self.timeout = value


def result(body, status=200):
    return {"type": "result", "id": 1, "connection_id": "connection", "success": status < 400,
            "status": status, "result": body}


@pytest.fixture
def connection(monkeypatch):
    cfg = Config(ha_url=ORIGIN, paired=True, device_id="djconnect-raspberry-pi-ABCDEF123456",
                 device_token="fixture-token", active_profile_id="owner", explicit_profile_id="owner",
                 active_profile_type="personal", active_profile_privacy_mode="private", language="nl")
    http = Mock()
    scope = Mock()
    scope.__enter__ = Mock(return_value=http)
    scope.__exit__ = Mock(return_value=False)
    http.get.return_value = http_response({
        "success": True,
        "hybrid_transport": {"available": True, "version": 1, "audience": ACTIONS, "path": ACTION_PATH,
                             "client_types": ["raspberry_pi"], "client_policy": {"raspberry_pi": POLICY}},
        "session_broadcast": {"paired_owner_websocket": {
            "available": True, "version": 1, "audience": BROADCAST, "path": BROADCAST_PATH,
            "client_types": ["raspberry_pi"], "commands": [SUBSCRIBE, RECOVER],
        }},
    })
    http.post.return_value = http_response(CONTEXT)
    monkeypatch.setattr("djconnect_pi.paired_websocket.requests.Session", lambda: scope)
    connect = Mock()
    monkeypatch.setattr("djconnect_pi.paired_websocket.websocket.create_connection", connect)
    return cfg, http, connect


@pytest.mark.parametrize("advertised", (False, True))
def test_timeline_read_requires_advertised_paired_policy(connection, monkeypatch, advertised):
    cfg, _, connect = connection
    if advertised:
        monkeypatch.setitem(POLICY, "read_operations", [*POLICY["read_operations"], "session/history"])
    page = {"success": True, "entries": [], "revision": "rev"}
    socket = Socket([result(page)])
    connect.return_value = socket
    client = PairedWebSocket(lambda: cfg)
    query = {"session_id": "saved-session", "window": "before", "anchor_entry_id": "entry-92",
             "revision": "rev", "history_contract_version": 2, "cursor": "opaque", "limit": 20}

    reply = client.request("session/history", query)

    if advertised:
        assert reply.body == page
        assert socket.sent[-1] == {"id": 1, "type": READ, "operation": "session/history",
                                   "payload": {**query, "profile_id": "owner"}}
    else:
        assert reply is None
        connect.assert_not_called()


def test_ask_dj_history_sends_both_profile_revisions_and_preserves_clear_marker(connection, monkeypatch):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "read_operations", [*POLICY["read_operations"], "ask_dj/history"])
    page = {"success": True, "owner_profile_id": "owner", "history_scope": "profile",
            "history_revision": 13, "clear_revision": 12, "ask_dj_clear_required": True, "messages": []}
    socket = Socket([result(page)])
    connect.return_value = socket
    http = Mock()
    monkeypatch.setattr("djconnect_pi.ha.requests.get", http)
    client = HAClient(cfg)

    assert client.ask_dj_history(10, clear_revision=4) == page
    assert socket.sent[-1] == {"id": 1, "type": READ, "operation": "ask_dj/history", "payload": {
        "conversation_scope": "profile", "profile_id": "owner", "since_revision": 10, "clear_revision": 4,
    }}
    http.assert_not_called()


def test_ask_dj_history_falls_back_only_for_oversized_projection(connection, monkeypatch):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "read_operations", [*POLICY["read_operations"], "ask_dj/history"])
    connect.side_effect = [
        Socket([result({"success": False, "error": "projection_too_large"}, status=413)]),
        Socket([result({"success": False, "error": "history_not_allowed"}, status=403)]),
    ]
    page = {"success": True, "owner_profile_id": "owner", "history_scope": "profile",
            "history_revision": 13, "clear_revision": 12, "messages": []}
    response = http_response(page)
    response.content = json.dumps(page).encode()
    http = Mock(return_value=response)
    monkeypatch.setattr("djconnect_pi.ha.requests.get", http)
    client = HAClient(cfg)

    assert client.ask_dj_history(10, clear_revision=4) == page
    assert http.call_args.args == (ORIGIN + "/api/djconnect/v1/ask_dj/history?since_revision=10",)
    assert http.call_args.kwargs["params"]["profile_id"] == "owner"
    assert client.ask_dj_history(10, clear_revision=4)["error"] == "history_not_allowed"
    http.assert_called_once()


@pytest.mark.parametrize("outcome", ("direct", "confirmed", "unknown", "foreign"))
def test_discovery_feedback_returns_the_original_receipt_without_resending(connection, monkeypatch, outcome):
    cfg, _, connect = connection
    operation = "music_discovery/feedback"
    monkeypatch.setitem(POLICY, "action_operations", [*POLICY["action_operations"], operation])
    post = Mock()
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)

    def receipt(frame):
        return {"contract_version": 1, "operation_id": frame["operation_id"],
                "operation_epoch": "different" if outcome == "foreign" else frame["operation_epoch"],
                "phase": "unknown" if outcome == "unknown" else "confirmed"}

    def direct(frame):
        return result({"success": True, "feedback": "not_for_me", "item": {"id": "fixture-item"},
                       "operation_receipt": receipt(frame)})

    def status(frame):
        return result({"success": outcome != "unknown", "result_available": False,
                       "operation_receipt": receipt(frame)})

    mutation = Socket([direct if outcome == "direct" else websocket.WebSocketConnectionClosedException()])
    recovery = Socket([status])
    connect.side_effect = [mutation, recovery]
    client = HAClient(cfg)
    assert client.music_discovery_feedback_supported() is True
    item = {"id": "fixture-item", "section_id": "daily", "uri": "must-not-be-sent"}
    if outcome in ("unknown", "foreign"):
        with pytest.raises(DJConnectError):
            client.music_discovery_feedback(item, "not_for_me")
    else:
        reply = client.music_discovery_feedback(item, "not_for_me")
        assert reply["operation_receipt"] == receipt(mutation.sent[-1])
        if outcome == "confirmed":
            assert reply["result_available"] is False and "item" not in reply

    frame = mutation.sent[-1]
    assert len(mutation.sent) == 2 and frame["type"] == EXECUTE and frame["operation"] == operation
    assert frame["payload"] == {"feedback": "not_for_me", "discovery_item_id": "fixture-item",
                                "section_id": "daily", "profile_id": "owner"}
    if outcome != "direct":
        assert recovery.sent[-1] == {"id": 1, "type": STATUS, "contract_version": 1,
                                    "operation_id": frame["operation_id"], "operation_epoch": frame["operation_epoch"]}
    else:
        assert connect.call_count == 1
    post.assert_not_called()


def test_discovery_feedback_uses_https_when_paired_policy_does_not_advertise_it(connection, monkeypatch):
    cfg, _, connect = connection
    page = {"success": True, "feedback": "not_for_me", "item": {"id": "fixture-item"}}
    response = http_response(page)
    response.content = json.dumps(page).encode()
    post = Mock(return_value=response)
    monkeypatch.setattr("djconnect_pi.ha.requests.post", post)
    client = HAClient(cfg)

    assert client.music_discovery_feedback_supported() is False
    assert client.music_discovery_feedback({"id": "fixture-item"}, "not_for_me") == page
    connect.assert_not_called()
    post.assert_called_once()
    assert post.call_args.args == (ORIGIN + "/api/djconnect/v1/music_discovery/feedback",)
    assert post.call_args.kwargs["json"]["discovery_item_id"] == "fixture-item"


def test_active_read_uses_discovery_owner_context_and_exact_paired_socket(connection):
    cfg, http, connect = connection
    socket = Socket([result({"success": True, "session": {"session_id": "active"}})])
    connect.return_value = socket
    adapter = PairedWebSocket(lambda: cfg)
    transport = SessionTransport(lambda: cfg, paired_websocket=adapter)
    assert transport.active(transport.binding())["session"] == {"session_id": "active"}
    assert connect.call_args.args == ("wss://ha-dev.example.test" + ACTION_PATH,)
    assert connect.call_args.kwargs["redirect_limit"] == 0
    assert http.get.call_args.args == (ORIGIN + "/api/djconnect/v1/capabilities",)
    assert http.post.call_args.args == (ORIGIN + "/api/djconnect/v1/transport/context",)
    assert http.post.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture-token"
    assert socket.sent[0] == {"type": "auth", "protocol_version": 1, "audience": ACTIONS,
        "device_id": cfg.device_id, "client_type": "raspberry_pi", "device_token": "fixture-token"}
    assert socket.sent[1] == {"id": 1, "type": READ, "operation": "session/active",
                             "payload": {"profile_id": "owner", "language": "nl-NL"}}


@pytest.mark.parametrize("observation_id", [2, True, 3])
def test_persona_reaction_requires_original_live_observer(connection, monkeypatch, observation_id):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "commands", [*POLICY["commands"], PERSONA_REACTION_OBSERVE])
    monkeypatch.setitem(POLICY, "action_operations",
                        [*POLICY["action_operations"], PERSONA_REACTION, PERSONA_REACTION_CANCEL])
    accepted = {"success": True, "persona_reaction": {"text": "Test"}, "operation_receipt": {
        "contract_version": 1, "operation_id": "original", "operation_epoch": "epoch", "phase": "confirmed",
    }}
    observation = {"contract_version": 1, "observation_id": observation_id, "reaction_id": "original",
                   "session_id": "active", "state": "valid", "cache_policy": "private,no-store"}
    socket = Socket([result(accepted), {**result({"success": True, "reaction_observation": observation}), "id": 2},
                     {"type": "event", "event_type": "session/persona/reaction/withdrawn"}])
    connect.return_value = socket
    adapter = PairedWebSocket(lambda: cfg)
    callbacks = Mock()
    callbacks.admit.return_value = float("inf")
    adapter.request = callbacks.cancel
    payload = {"contract_version": 1, "session": {"session_id": "active"}, "kind": "playful"}

    adapter.watch_persona_reaction(
        adapter.ticket(), "original", payload, lambda: True, callbacks.admit, callbacks.withdraw)

    assert [frame["type"] for frame in socket.sent] == ["auth", EXECUTE, PERSONA_REACTION_OBSERVE]
    assert socket.sent[1]["payload"] == payload
    assert socket.sent[2]["payload"] == {
        "contract_version": 1, "operation_id": "original", "operation_epoch": "epoch", "session_id": "active",
    }
    if observation_id == 2:
        callbacks.admit.assert_called_once_with(accepted, observation)
    else:
        callbacks.admit.assert_not_called()
    assert [entry[0] for entry in callbacks.mock_calls][-2:] == ["withdraw", "cancel"]
    assert callbacks.cancel.call_args.args == (PERSONA_REACTION_CANCEL, {
        "contract_version": 1, "session_id": "active", "reaction_id": "original", "reason": "dismissed",
    })


def test_oversized_active_read_reports_the_paired_socket_limit_without_https_fallback(connection, monkeypatch):
    cfg, _, connect = connection
    socket = Socket([{
        "type": "result", "id": 1, "connection_id": "connection", "success": False,
        "status": 413, "error": {"code": "projection_too_large"},
    }])
    connect.return_value = socket
    https = Mock()
    monkeypatch.setattr("djconnect_pi.session_transport.requests.request", https)
    transport = SessionTransport(lambda: cfg, paired_websocket=PairedWebSocket(lambda: cfg))

    with pytest.raises(SessionError, match="^session_projection_too_large$"):
        transport.active(transport.binding())

    connect.assert_called_once()
    assert len(socket.sent) == 2  # Authenticate, then read the active Session.
    assert socket.sent[1]["operation"] == "session/active"
    https.assert_not_called()


def test_existing_device_pairing_can_read_active_session_without_a_local_profile(connection):
    cfg, _, connect = connection
    cfg.explicit_profile_id = cfg.active_profile_id = ""
    socket = Socket([result({"success": True, "session": None})])
    connect.return_value = socket
    adapter = PairedWebSocket(lambda: cfg)
    transport = SessionTransport(lambda: cfg, paired_websocket=adapter)

    assert transport.active(transport.binding())["session"] is None
    assert socket.sent[1]["payload"] == {"language": "nl-NL"}


def test_paired_status_preserves_the_authenticated_tls_origin(connection):
    cfg, _, connect = connection
    connect.return_value = Socket([result({"success": True})])
    client = HAClient(cfg)

    status = client.command("status")

    assert status.via_websocket and status.authenticated_origin == ORIGIN
    assert connect.call_args.args == ("wss://ha-dev.example.test" + ACTION_PATH,)


def test_horizon_prefers_the_paired_socket_with_an_exact_read_payload(connection, monkeypatch):
    cfg, http, connect = connection
    monkeypatch.setitem(POLICY, "read_operations", [*POLICY["read_operations"], "session/forecast"])
    forecast = {"session_id": "active", "revision": 42}
    socket = Socket([result({"success": True, "contract_version": 1, "session_id": "active", "forecast": forecast})])
    connect.return_value = socket
    transport = SessionTransport(lambda: cfg, paired_websocket=PairedWebSocket(lambda: cfg))

    assert transport.forecast(transport.binding(), "active") == forecast
    assert connect.call_args.args == ("wss://ha-dev.example.test" + ACTION_PATH,)
    assert socket.sent[1] == {"id": 1, "type": READ, "operation": "session/forecast",
                             "payload": {"contract_version": 1, "session_id": "active"}}
    http.request.assert_not_called()


@pytest.mark.parametrize("command", ["next", "set_current_track_favorite"])
def test_after_send_loss_reconciles_original_without_https_fallback(connection, monkeypatch, command):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "action_commands", [*POLICY["action_commands"], command])
    mutation = Socket([websocket.WebSocketConnectionClosedException()])
    def receipt(phase):
        def response(frame):
            return {**result({"success": True, "result_available": False, "operation_receipt": {
                "contract_version": 1, "operation_id": frame["operation_id"],
                "operation_epoch": frame["operation_epoch"], "phase": phase,
            }}, 202 if phase == "accepted" else 200), "id": frame["id"]}
        return response
    recovery = Socket([receipt("accepted"), receipt("confirmed")])
    connect.side_effect = [mutation, recovery]
    monkeypatch.setattr("djconnect_pi.paired_websocket.sleep", lambda _: None)
    https = Mock(side_effect=AssertionError("HTTPS must not replay a dispatched operation"))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    client = HAClient(cfg)
    client.active_session_id = lambda: "active"
    with pytest.raises(DJConnectError):
        client.command(command, **({"value": False} if command == "set_current_track_favorite" else {}))
    sent, status = mutation.sent[1], recovery.sent[1]
    assert sent["type"] == EXECUTE and sent["payload"]["session_id"] == "active"
    assert sent["payload"]["command"] == command
    assert status == {**{k: sent[k] for k in ("contract_version", "operation_id", "operation_epoch")},
                      "id": 1, "type": STATUS}
    assert recovery.sent[2] == {**status, "id": 2}
    https.assert_not_called()


@pytest.mark.parametrize("lost_reply", [False, True])
def test_moment_speaker_uses_the_original_paired_socket_operation(connection, monkeypatch, lost_reply):
    cfg, http, connect = connection
    monkeypatch.setitem(POLICY, "action_operations", [*POLICY["action_operations"], MOMENT_SPEAKER_PLAY])
    payload = {"contract_version": 3, "client_type": "raspberry_pi", "device_id": cfg.device_id,
               "reference": {"session_id": "active", "moment_id": "original-moment"},
               "processor": "ha_configured", "target": "ha_speaker", "intent": "manual"}

    def confirmed(frame):
        return result({"success": True, "operation_receipt": {"contract_version": 1,
            "operation_id": frame["operation_id"], "operation_epoch": frame["operation_epoch"], "phase": "confirmed"}})

    mutation = Socket([websocket.WebSocketConnectionClosedException() if lost_reply else confirmed])
    recovery = Socket([confirmed])
    connect.side_effect = [mutation, recovery] if lost_reply else [mutation]
    transport = PairedWebSocket(lambda: cfg)
    if lost_reply:
        with pytest.raises(PairedWriteUnconfirmed):
            transport.request(MOMENT_SPEAKER_PLAY, payload, write=True)
        readback = recovery.sent[1]
        assert readback["type"] == STATUS and readback["operation_id"] == mutation.sent[1]["operation_id"]
    else:
        assert transport.request(MOMENT_SPEAKER_PLAY, payload, write=True).status == 200
    assert mutation.sent[1]["operation"] == MOMENT_SPEAKER_PLAY
    assert mutation.sent[1]["payload"] == payload
    assert len(mutation.sent) == 2
    http.post.assert_called_once()  # Owner context discovery only.


def test_favorites_use_the_paired_session_and_preserve_playback_readback(connection, monkeypatch):
    cfg, _, connect = connection
    commands = ["save_current_track", "set_current_track_favorite"]
    monkeypatch.setitem(POLICY, "action_commands", [*POLICY["action_commands"], *commands])
    https = Mock(side_effect=AssertionError("HTTPS must not carry a qualified paired action"))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    adapter = PairedWebSocket(lambda: cfg)
    transport = SessionTransport(lambda: cfg, paired_websocket=adapter, active_session_id=lambda: "active")

    def confirmed(frame):
        return result({"success": True, "playback": {"favorite_status": frame["payload"].get("value", True)},
            "operation_receipt": {"contract_version": 1, "operation_id": frame["operation_id"],
                                  "operation_epoch": frame["operation_epoch"], "phase": "confirmed"}})

    saved, removed = Socket([confirmed]), Socket([confirmed])
    connect.side_effect = [saved, removed]
    client = HAClient(cfg)
    client.active_session_id = lambda: "active"
    assert client.command("save_current_track")["playback"]["favorite_status"] is True
    assert transport.playback_favorite(transport.binding(), False)["playback"]["favorite_status"] is False
    for socket, command in zip((saved, removed), commands, strict=True):
        sent = socket.sent[1]
        assert sent["type"] == EXECUTE and sent["operation"] == "command"
        assert sent["payload"]["session_id"] == "active" and sent["payload"]["command"] == command
    assert removed.sent[1]["payload"]["value"] is False
    https.assert_not_called()


@pytest.mark.parametrize("status,error", [(200, ""), (503, "current_track_unavailable"), (429, "rate_limited"), (None, "")])
def test_current_track_insight_uses_paired_operation_without_restarting_analysis(connection, monkeypatch, status, error):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "action_operations", [*POLICY["action_operations"], "track_insight"])
    https = Mock(side_effect=AssertionError("HTTPS must not replay a dispatched Track Insight request"))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    analysis = {"summary": "Track Insight fixture"}

    def receipt(frame):
        doc = {"success": False, "error": error} if error else {"analysis": analysis}
        return result({**doc, "operation_receipt": {"contract_version": 1,
            "operation_id": frame["operation_id"], "operation_epoch": frame["operation_epoch"],
            "phase": "unknown" if error else "confirmed", "response_status": status, "error": error}}, status or 200)

    mutation = Socket([receipt if status else websocket.WebSocketConnectionClosedException()])
    recovery = Socket([receipt])
    connect.side_effect = [mutation] if status else [mutation, recovery]
    client = HAClient(cfg)

    if status:
        observed = client.current_track_insight(force_refresh=True)
        if error:
            assert observed["error"] == error
        else:
            assert observed["analysis"] == analysis
    else:
        with pytest.raises(DJConnectError):
            client.current_track_insight(force_refresh=True)
        assert recovery.sent[1]["type"] == STATUS
        assert recovery.sent[1]["operation_id"] == mutation.sent[1]["operation_id"]
    sent = mutation.sent[1]
    assert sent["type"] == EXECUTE and sent["operation"] == "track_insight"
    assert sent["payload"]["track_insight_subject"] == {"schema_version": 1, "mode": "current"}
    assert sent["payload"]["force_refresh"] is True
    assert not {"session_id", "track", "uri"} & sent["payload"].keys()
    https.assert_not_called()


def test_moment_track_insight_keeps_exact_subject_on_the_paired_socket(connection, monkeypatch):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "action_operations", [*POLICY["action_operations"], "track_insight"])
    reference = {"schema_version": 1, "session_id": "active", "moment_id": "moment", "action_id": "insight-moment"}
    media = "spotify:track:" + "a" * 22
    doc = {"subject": {"mode": "explicit", "reference": reference, "media_identity": media, "expires_in": 120},
           "track": {"uri": media, "media_identity": media}}

    def receipt(frame):
        return result({**doc, "operation_receipt": {"contract_version": 1, "operation_id": frame["operation_id"],
                       "operation_epoch": frame["operation_epoch"], "phase": "confirmed"}})

    socket = Socket([receipt])
    connect.return_value = socket
    transport = SessionTransport(lambda: cfg, paired_websocket=PairedWebSocket(lambda: cfg))
    assert transport.moment_track_insight(transport.binding(), reference)["subject"] == doc["subject"]
    assert socket.sent[1]["operation"] == "track_insight"
    assert socket.sent[1]["payload"]["track_insight_target"] == reference


@pytest.mark.parametrize("command", ["ask_dj_play_recommendation_on_output", "ask_dj_play_request_on_output"])
@pytest.mark.parametrize("lost_reply", [False, True])
def test_ask_dj_speaker_choice_uses_same_paired_session_and_never_replays(connection, monkeypatch, command, lost_reply):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "action_commands", [*POLICY["action_commands"], command])
    https = Mock(side_effect=AssertionError("HTTPS must not replay a dispatched speaker choice"))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    action = {"kind": "output", "command": command, "title": "Keuken",
              "value": {"output": "fixture-output", "original_request": {"kind": "track", "uri": "spotify:track:fixture"}}}

    def confirmed(frame):
        return result({"success": True, "operation_receipt": {"contract_version": 1,
            "operation_id": frame["operation_id"], "operation_epoch": frame["operation_epoch"], "phase": "confirmed"}})

    mutation = Socket([websocket.WebSocketConnectionClosedException() if lost_reply else confirmed])
    recovery = Socket([confirmed])
    connect.side_effect = [mutation, recovery] if lost_reply else [mutation]
    client = HAClient(cfg)
    client.active_session_id = lambda: "active"
    if lost_reply:
        with pytest.raises(DJConnectError):
            client.ask_dj_action(action)
    else:
        assert client.ask_dj_action(action)["success"] is True

    sent = mutation.sent[1]
    assert sent["type"] == EXECUTE and sent["operation"] == "command"
    assert sent["payload"]["session_id"] == "active"
    assert sent["payload"]["command"] == command and sent["payload"]["value"] == action
    if lost_reply:
        status = recovery.sent[1]
        assert status["type"] == STATUS and status["operation_id"] == sent["operation_id"]
    https.assert_not_called()


@pytest.mark.parametrize("receipt_change", [{}, {"operation_id": "different"}, {"operation_epoch": "different"},
                                             {"phase": "unknown"}])
def test_lost_ask_dj_result_accepts_only_original_confirmed_operation(connection, monkeypatch, receipt_change):
    cfg, _, connect = connection
    mutation = Socket([websocket.WebSocketConnectionClosedException()])
    recovery = Socket([lambda frame: result({"success": True, "result_available": False,
        "operation_receipt": {"contract_version": 1, "operation_id": frame["operation_id"],
                              "operation_epoch": frame["operation_epoch"], "phase": "confirmed", **receipt_change}})])
    connect.side_effect = [mutation, recovery]
    https = Mock(side_effect=AssertionError("HTTPS must not replay the question"))
    monkeypatch.setattr("djconnect_pi.session_transport.requests.request", https)
    adapter = PairedWebSocket(lambda: cfg)
    transport = SessionTransport(lambda: cfg, paired_websocket=adapter)

    with pytest.raises(SessionError) as failure:
        transport.standalone_question(transport.binding(), "Question", "test-message", "owner")

    assert failure.value.category == "uncertain"
    assert failure.value.code == ("" if receipt_change else "operation_confirmed")
    assert mutation.sent[1]["type"] == EXECUTE
    assert recovery.sent[1]["type"] == STATUS
    assert mutation.sent[1]["operation_id"] == recovery.sent[1]["operation_id"]
    https.assert_not_called()


@pytest.mark.parametrize("lost_reply", [False, True])
def test_profile_settings_uses_dedicated_update_and_owner_receipt(connection, monkeypatch, lost_reply):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "commands", [*POLICY["commands"], SETTINGS_UPDATE])
    monkeypatch.setitem(POLICY, "read_operations", [*POLICY["read_operations"], "profile/settings", "profile/settings/operation"])
    snapshot = json.loads((Path(__file__).parent / "fixtures/shared_settings/active.json").read_text())
    read = Socket([result(snapshot)])
    written = {}

    def update(frame):
        written.update(frame["payload"])
        if lost_reply:
            raise websocket.WebSocketConnectionClosedException()
        return result({"success": True, "accepted": True, "operation_id": written["operation_id"]})

    def receipt(frame):
        assert frame["operation"] == "profile/settings/operation"
        assert frame["payload"] == {"contract_version": 3, "client_type": "raspberry_pi", "device_id": cfg.device_id,
            "binding": written["binding"], "operation_id": written["operation_id"]}
        return result({"success": True, "contract_version": 3, "phase": "accepted",
                       "receipt": {"accepted": True, "operation_id": written["operation_id"]}})

    def refreshed(frame):
        assert frame["operation"] == "profile/settings"
        snapshot["snapshot"]["session"]["settings"]["mood"] = "energy"
        return result(snapshot)

    mutation = Socket([update])
    sockets = [read, mutation]
    if lost_reply:
        sockets.append(Socket([receipt]))
    sockets.append(Socket([refreshed]))
    connect.side_effect = sockets
    https_patch = Mock(side_effect=AssertionError("An attempted WSS settings update cannot replay over HTTPS"))
    monkeypatch.setattr("djconnect_pi.shared_settings.requests.patch", https_patch)
    adapter = PairedWebSocket(lambda: cfg)
    settings = SharedSettingsClient(lambda: cfg, paired_websocket=adapter)
    original = settings.read()
    assert settings.update({"mood": "energy"}, original["edit_token"])["values"]["mood"] == "energy"
    assert mutation.sent[1] == {"id": 1, "type": SETTINGS_UPDATE, "payload": written}
    assert written["patch"] == {"mood": "energy"}
    assert set(written["expected_session"]) == {"session_id", "generation", "revision"}
    assert "profile_id" not in written
    https_patch.assert_not_called()


def test_agent_scope_error_is_preserved_without_replaying_question(connection, monkeypatch):
    cfg, _, connect = connection
    socket = Socket([lambda frame: result({"success": False, "error": ASK_DJ_AGENT_UNAVAILABLE,
        "operation_receipt": {"contract_version": 1, "operation_id": frame["operation_id"],
                              "operation_epoch": frame["operation_epoch"], "phase": "unknown"}}, 503)])
    connect.return_value = socket
    https = Mock(side_effect=AssertionError("Do not replay after a server response"))
    monkeypatch.setattr("djconnect_pi.session_transport.requests.request", https)
    adapter = PairedWebSocket(lambda: cfg)
    transport = SessionTransport(lambda: cfg, paired_websocket=adapter)

    with pytest.raises(SessionError) as failure:
        transport.standalone_question(transport.binding(), "Question", "test-message", "owner")

    assert failure.value.category == "uncertain"
    assert failure.value.code == ASK_DJ_AGENT_UNAVAILABLE
    connect.assert_called_once()
    https.assert_not_called()


def test_profile_settings_falls_back_on_origins_without_wss_admission(connection, monkeypatch):
    cfg, _, connect = connection
    snapshot = json.loads((Path(__file__).parent / "fixtures/shared_settings/active.json").read_text())
    https_get = Mock(return_value=http_response(snapshot))
    monkeypatch.setattr("djconnect_pi.shared_settings.requests.get", https_get)
    adapter = PairedWebSocket(lambda: cfg)
    settings = SharedSettingsClient(lambda: cfg, paired_websocket=adapter)

    assert settings.read()["active"]
    connect.assert_not_called()
    assert https_get.call_args.args == (ORIGIN + "/api/djconnect/v1/profile/settings",)


def test_acknowledged_playback_keeps_exact_owner_and_receipt(connection):
    cfg, _, connect = connection
    def receipt(frame):
        return result({"success": True, "operation_receipt": {
            "contract_version": 1, "operation_id": frame["operation_id"],
            "operation_epoch": frame["operation_epoch"], "phase": "confirmed",
        }})
    socket = Socket([receipt])
    connect.return_value = socket
    client = HAClient(cfg)
    client.active_session_id = lambda: "active"
    assert client.command("next")["success"]
    assert socket.sent[1]["payload"]["profile_id"] == "owner"


@pytest.mark.parametrize(("command", "payload"), [
    ("start_playlist", {"value": "spotify:playlist:" + "p" * 22}),
    ("play_context_at", {"value": {"context_uri": "spotify:playlist:" + "p" * 22,
        "uri": "spotify:track:" + "t" * 22, "index": 8}, "play": True}),
])
@pytest.mark.parametrize("outcome", ["confirmed", "receipt_only", "unknown", "not_advertised", "no_session"])
def test_media_list_start_uses_paired_wss_or_the_existing_pre_send_fallback(connection, monkeypatch, command, payload, outcome):
    cfg, _, connect = connection
    if outcome != "not_advertised":
        monkeypatch.setitem(POLICY, "action_commands", [*POLICY["action_commands"], command])

    def receipt(frame):
        state = "unknown" if outcome == "unknown" else "confirmed"
        return result({"success": True, "operation_receipt": {
            "contract_version": 1, "operation_id": frame["operation_id"],
            "operation_epoch": frame["operation_epoch"], "phase": state,
        }})

    mutation = Socket([receipt if outcome == "confirmed" else websocket.WebSocketConnectionClosedException()])
    recovery = Socket([receipt])
    connect.side_effect = [mutation, recovery]
    https = Mock(return_value=http_response({"success": True}))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    client = HAClient(cfg)
    expected_session_id = "" if outcome == "no_session" else "active"
    client.active_session_id = lambda: expected_session_id

    if outcome == "unknown":
        assert client.command(command, expected_session_id=expected_session_id, **payload) == {
            "action_outcome": {"state": "unknown"},
        }
    else:
        assert client.command(command, expected_session_id=expected_session_id, **payload)["success"]

    if outcome in {"not_advertised", "no_session"}:
        connect.assert_not_called()
        https.assert_called_once()
        assert https.call_args.kwargs["json"]["value"] == payload["value"]
        assert "session_id" not in https.call_args.kwargs["json"]
        return
    https.assert_not_called()
    sent = mutation.sent[1]
    assert sent["type"] == EXECUTE and sent["operation"] == "command"
    assert sent["payload"]["command"] == command and sent["payload"]["session_id"] == "active"
    assert sent["payload"]["profile_id"] == "owner"
    assert all(sent["payload"][key] == value for key, value in payload.items())
    if outcome != "confirmed":
        assert recovery.sent[1] == {
            "id": 1, "type": STATUS, **{key: sent[key] for key in ("contract_version", "operation_id", "operation_epoch")},
        }


def test_session_change_during_handshake_blocks_playback_dispatch(connection, monkeypatch):
    cfg, _, connect = connection
    socket = Socket([])
    connect.return_value = socket
    https = Mock(side_effect=AssertionError("The stale playback request must not be dispatched"))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    client = HAClient(cfg)
    client.active_session_id = Mock(side_effect=["old-session", "new-session"])

    with pytest.raises(DJConnectError):
        client.command("next")

    assert len(socket.sent) == 1
    https.assert_not_called()


def test_bound_media_start_does_not_move_to_a_replacement_session_during_handshake(connection, monkeypatch):
    cfg, _, connect = connection
    monkeypatch.setitem(POLICY, "action_commands", [*POLICY["action_commands"], "start_playlist"])
    https = Mock(side_effect=AssertionError("The stale media start must not be sent over HTTPS"))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    client = HAClient(cfg)
    client.active_session_id = lambda: "original"
    socket = Socket([])

    def replace_session(*_args, **_kwargs):
        client.active_session_id = lambda: "replacement"
        return socket

    connect.side_effect = replace_session

    with pytest.raises(StaleBackendAction):
        client.command("start_playlist", value="spotify:playlist:" + "p" * 22, expected_session_id="original")

    assert len(socket.sent) == 1
    https.assert_not_called()


@pytest.mark.parametrize("transport", ["wss", "https"])
def test_bound_media_start_ignores_reply_after_session_replacement(connection, monkeypatch, transport):
    cfg, _, connect = connection
    cfg.music_backend_available = True
    client = HAClient(cfg)
    session_id = "original"
    client.active_session_id = lambda: session_id
    reply = {"success": True, "music_backend_available": False}

    def replace_before_reply():
        nonlocal session_id
        session_id = "replacement"
        return reply

    def received(frame):
        return result({**replace_before_reply(), "operation_receipt": {
            "contract_version": 1, "operation_id": frame["operation_id"],
            "operation_epoch": frame["operation_epoch"], "phase": "confirmed",
        }})

    https = Mock(side_effect=lambda *_args, **_kwargs: http_response(replace_before_reply()))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    if transport == "wss":
        monkeypatch.setitem(POLICY, "action_commands", [*POLICY["action_commands"], "start_playlist"])
        socket = Socket([received])
        connect.return_value = socket

    with pytest.raises(StaleBackendAction):
        client.command("start_playlist", value="spotify:playlist:" + "p" * 22, expected_session_id="original")

    assert cfg.music_backend_available is True
    if transport == "wss":
        assert len(socket.sent) == 2
        https.assert_not_called()
    else:
        https.assert_called_once()
        connect.assert_not_called()


def test_missing_pi_admission_selects_existing_https_route(connection, monkeypatch):
    cfg, http, connect = connection
    http.get.return_value = http_response({"success": True})
    https = Mock(return_value=http_response({"success": True}))
    monkeypatch.setattr("djconnect_pi.ha.requests.post", https)
    client = HAClient(cfg)
    client.active_session_id = lambda: "active"
    assert client.command("next")["success"]
    connect.assert_not_called()
    http.post.assert_not_called()
    https.assert_called_once()
    assert https.call_args.args == (ORIGIN + "/api/djconnect/v1/command",)


def test_moments_keep_existing_uuid_epoch_and_domain_projection(connection):
    from uuid import uuid7
    cfg, _, connect = connection
    operation_id = str(uuid7())
    socket = Socket([result({"success": True, "contract_version": 1, "state": "accepted",
        "operation_receipt": {"contract_version": 1, "phase": "confirmed",
                              "operation_id": operation_id, "operation_epoch": "epoch"}})])
    connect.return_value = socket
    adapter = PairedWebSocket(lambda: cfg)
    transport = SessionTransport(lambda: cfg, paired_websocket=adapter)
    reply = transport.moments_action(transport.binding(), "active", "epoch", operation_id,
                                    selection={"type_id": "artist_story", "subject_ref": "subject"})
    assert reply["state"] == "accepted"
    assert socket.sent[1] == {"id": 1, "type": EXECUTE, "contract_version": 1,
        "operation_id": operation_id, "operation_epoch": "epoch", "operation": "ask_dj/moments/request",
        "payload": {"contract_version": 1, "session_id": "active", "type_id": "artist_story",
                    "subject_ref": "subject"}}


def test_rejected_redirect_and_unqualified_operations_never_send_credentials(connection):
    cfg, http, connect = connection
    adapter = PairedWebSocket(lambda: cfg)
    assert adapter.request("command", {"command": "save_current_track"}, write=True) is None
    connect.assert_not_called()
    http.get.assert_not_called()
    redirected = Socket([], status=302)
    connect.return_value = redirected
    assert adapter.request("session/active", {}) is None
    assert not redirected.sent
    redirected.shutdown.assert_called_once()


def test_wrong_installation_withdraws_action_authority(connection):
    cfg, _, connect = connection
    socket = Socket([], installation="other-install")
    connect.return_value = socket
    adapter = PairedWebSocket(lambda: cfg)
    with pytest.raises(PairedDenied, match="installation_changed"):
        adapter.request("session/active", {})
    assert len(socket.sent) == 1


def test_broadcast_reconnect_uses_the_original_opaque_cursor(connection):
    cfg, _, connect = connection
    def subscribed(cursor):
        return {"type": "result", "id": 1, "success": True,
                "result": {"session_id": "active", "recovery_cursor": cursor}}
    first = Socket([subscribed("initial"), {
        "type": "event", "event_type": "djconnect/session/broadcast",
        "data": {"session_id": "active", "event_type": "presence_changed"},
    }, websocket.WebSocketConnectionClosedException()], audience=BROADCAST)
    second = Socket([subscribed("recovered")], audience=BROADCAST)
    connect.side_effect = [first, second]
    adapter = PairedWebSocket(lambda: cfg)
    stop = Event()
    stop.wait = Mock(return_value=False)
    updates = []
    def notify(event):
        updates.append(event)
        if len(updates) == 3:
            stop.set()

    adapter.watch(adapter.ticket(), "active", stop, notify)
    assert first.sent[1] == {"id": 1, "type": SUBSCRIBE, "session_id": "active"}
    assert second.sent[1] == {"id": 1, "type": RECOVER, "session_id": "active", "recovery_cursor": "initial"}
    assert connect.call_args_list == [call("wss://ha-dev.example.test" + BROADCAST_PATH,
        timeout=5, redirect_limit=0, suppress_origin=True)] * 2


def test_broadcast_waits_through_core_heartbeat_interval(connection, monkeypatch):
    cfg, _, connect = connection
    socket = Socket([{"type": "result", "id": 1, "success": True,
                      "result": {"session_id": "active"}}], audience=BROADCAST)
    connect.return_value = socket
    stop = Event()
    now = 0
    monkeypatch.setattr("djconnect_pi.paired_websocket.monotonic", lambda: now)

    def receive(*, control_frame):
        nonlocal now
        assert control_frame
        now += 1
        if now < 30:
            raise websocket.WebSocketTimeoutException()
        stop.set()
        return websocket.ABNF.OPCODE_PING, b""

    socket.recv_data = receive
    notify = Mock()
    adapter = PairedWebSocket(lambda: cfg)
    adapter.watch(adapter.ticket(), "active", stop, notify)

    connect.assert_called_once()
    notify.assert_not_called()


def test_broadcast_refreshes_after_oversized_replay_requires_a_snapshot(connection):
    cfg, _, connect = connection
    stop = Event()
    stop.wait = Mock(return_value=False)

    def subscribed(cursor):
        return {"type": "result", "id": 1, "success": True,
                "result": {"session_id": "active", "recovery_cursor": cursor}}

    initial = Socket([subscribed("original-cursor")], audience=BROADCAST)
    initial.recv_data = Mock(return_value=(websocket.ABNF.OPCODE_CLOSE, b"\x03\xf1"))
    replay = Socket([{"type": "result", "id": 1, "success": False,
                      "error": {"code": "projection_too_large"}}], audience=BROADCAST)
    fresh = Socket([subscribed("fresh-cursor")], audience=BROADCAST)

    def no_later_event(*, control_frame):
        assert control_frame
        stop.set()
        return websocket.ABNF.OPCODE_PING, b""

    fresh.recv_data = no_later_event
    connect.side_effect = [initial, replay, fresh]
    notify = Mock()
    adapter = PairedWebSocket(lambda: cfg)
    adapter.watch(adapter.ticket(), "active", stop, notify)

    assert replay.sent[1] == {"id": 1, "type": RECOVER, "session_id": "active",
                              "recovery_cursor": "original-cursor"}
    assert fresh.sent[1] == {"id": 1, "type": SUBSCRIBE, "session_id": "active"}
    assert notify.call_args_list == [call("refresh"), call("refresh")]
