"""Pi v1 paired actions and owner Broadcast on the configured TLS origin."""

import json
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid7

import requests
import websocket

from .config import CLIENT_TYPE

PREFIX = "/api/djconnect/v1/"
ACTIONS = "paired_owner_actions"
BROADCAST = "active_owner_broadcast"
ACTION_PATH = PREFIX + "actions/paired"
BROADCAST_PATH = PREFIX + "session/broadcast/paired"
SUBSCRIBE = "djconnect/session/broadcast/subscribe"
RECOVER = "djconnect/session/broadcast/recover"
READ = "djconnect/read"
EXECUTE = "djconnect/operation/execute"
STATUS = "djconnect/operation/status"
SETTINGS_UPDATE = "djconnect/profile/settings/update"
PERSONA_REACTION = "session/persona/reaction"
PERSONA_REACTION_CANCEL = PERSONA_REACTION + "/cancel"
PERSONA_REACTION_OBSERVE = "djconnect/persona/reaction/observe"
FORECAST_READ = "session/forecast"
SESSION_HISTORY_READ = "session/history"
ASK_DJ_HISTORY_READ = "ask_dj/history"
DISCOVERY_FEEDBACK = "music_discovery/feedback"
MOMENT_SPEAKER_PLAY = "session/speech/play"
TRACK_INSIGHT = "track_insight"
TRACK_INSIGHT_NO_RESULT = frozenset({
    (401, "unauthorized"), (403, "history_not_allowed"), (403, "track_insight_target_forbidden"),
    (403, "track_insight_target_withdrawn"), (404, "no_track_playing"), (404, "current_track_unavailable"),
    (409, "track_insight_context_changed"), (410, "track_insight_target_expired"),
    (410, "track_insight_target_withdrawn"), (429, "rate_limited"), (503, "current_track_unavailable"),
})
ASK_DJ_AGENT_UNAVAILABLE = "conversation_agent_scope_unqualified"
READ_COMMANDS = frozenset({"status", "devices", "queue", "playlists", "search_tracks",
                           "search_albums", "search_playlists", "search_media"})
MEDIA_START_COMMANDS = frozenset({"start_playlist", "play_context_at"})
WRITE_COMMANDS = MEDIA_START_COMMANDS | frozenset({"play", "play_uris", "pause", "next", "previous", "set_output",
                            "set_volume", "volume_delta", "set_shuffle", "set_repeat", "seek_relative",
                            "save_current_track", "set_current_track_favorite",
                            "ask_dj_play_recommendation", "ask_dj_play_recommendation_on_output",
                            "ask_dj_play_request_on_output", "ask_dj_followup_response"})
READ_OPERATIONS = frozenset({"session/active", "session/broadcast/snapshot", "session/broadcast/recover",
                             FORECAST_READ, SESSION_HISTORY_READ, ASK_DJ_HISTORY_READ,
                             "ask_dj/moments", "ask_dj/moments/status", "command",
                             "profile/settings", "profile/settings/operation"})
WRITE_OPERATIONS = frozenset({"ask_dj/message", "ask_dj/moments/request", "ask_dj/moments/cancel", "command", TRACK_INSIGHT,
                              "profile/settings", PERSONA_REACTION_CANCEL, MOMENT_SPEAKER_PLAY, DISCOVERY_FEEDBACK})
AUTHORITY_ERRORS = frozenset({"invalid_identity", "unauthorized", "pairing_revoked",
                              "profile_changed", "profile_unavailable", "profile_device_mismatch",
                              "profile_access_denied"})


class PairedUnavailable(Exception):
    pass


class PairedDenied(PairedUnavailable):
    pass


class PairedWriteUnconfirmed(PairedUnavailable):
    pass


class PairedWriteConfirmed(PairedUnavailable):
    pass


@dataclass(frozen=True)
class PairedReply:
    status: int
    body: dict
    authenticated_origin: str = ""


def tls_origin(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                and parts.path in ("", "/") and not parts.query and not parts.fragment
                and not any(ord(ch) <= 32 or ord(ch) == 127 for ch in url)):
            _ = parts.port
            return urlunsplit(("https", parts.netloc, "", "", ""))
    except (TypeError, ValueError):
        pass
    return ""


def _supports(policy, field, value):
    values = policy.get(field)
    return isinstance(values, list) and value in values


def _object(value):
    return value if isinstance(value, dict) else {}


def _version(data, key):
    return type(data.get(key)) is int and data[key] == 1


def supports_persona_reactions(policy):
    return (
        all(_supports(policy, "commands", command) for command in (EXECUTE, PERSONA_REACTION_OBSERVE))
        and all(_supports(policy, "action_operations", operation)
                for operation in (PERSONA_REACTION, PERSONA_REACTION_CANCEL))
    )


def _receive(socket, *, limit=65_536):
    raw = socket.recv()
    if not isinstance(raw, str) or not raw or len(raw.encode()) > limit:
        raise PairedUnavailable("invalid_frame")
    packet = _object(json.loads(raw))
    if packet.get("type") == "auth_invalid":
        code = packet.get("code")
        if isinstance(code, str) and code in AUTHORITY_ERRORS:
            raise PairedDenied(code)
        raise PairedUnavailable("socket_auth_unavailable")
    return packet


def _send(socket, packet, *, limit=65_536):
    raw = json.dumps(packet, separators=(",", ":"), allow_nan=False)
    if len(raw.encode()) > limit:
        raise PairedUnavailable("frame_too_large")
    socket.send(raw)


def _error_code(frame):
    code = _object(frame.get("error")).get("code")
    return code if isinstance(code, str) else "websocket_result_unavailable"


class PairedWebSocket:
    def __init__(self, config):
        self.config = config
        self._lock = Lock()
        self._qualified = None
        self._retry_after = None
        self._install_identity = None
        self.last_transport = "http"

    def ticket(self):
        cfg = self.config()
        origin = tls_origin(cfg.ha_url)
        if (not origin or not cfg.websocket_fast_path_enabled or not cfg.paired or not cfg.device_token
                or not cfg.device_id or cfg.private_session):
            return None
        profile = cfg.explicit_profile_id or cfg.active_profile_id
        if cfg.active_profile_id and profile != cfg.active_profile_id:
            return None
        return origin, cfg.device_id, cfg.device_token, profile

    def _require_current(self, ticket):
        if self.ticket() != ticket:
            raise PairedDenied("profile_changed")

    def broadcast_ticket(self):
        ticket = self.ticket()
        qualified = self._qualified
        return ticket if qualified and qualified[0] == ticket and qualified[4] else None

    def supports_action(self, operation):
        ticket = self.ticket()
        if not ticket or operation not in WRITE_OPERATIONS:
            return False
        try:
            _, policy, _ = self._qualify(ticket)
        except PairedUnavailable:
            return False
        return _supports(policy, "commands", EXECUTE) and _supports(policy, "action_operations", operation)

    def _qualify(self, ticket):
        self._require_current(ticket)
        with self._lock:
            now = monotonic()
            if self._qualified and self._qualified[0] == ticket and now < self._qualified[1]:
                return self._qualified[2:]
            if self._retry_after and self._retry_after[0] == ticket and now < self._retry_after[1]:
                raise PairedUnavailable("discovery_backoff")
            try:
                origin, device, token, _ = ticket
                identity = {"device_id": device, "client_type": CLIENT_TYPE}
                with requests.Session() as session:
                    session.trust_env = False
                    with session.get(origin + PREFIX + "capabilities", timeout=4, allow_redirects=False) as response:
                        if response.status_code != 200:
                            raise PairedUnavailable("capability_unavailable")
                        discovery = _object(response.json())
                    hybrid = _object(discovery.get("hybrid_transport"))
                    live = _object(_object(discovery.get("session_broadcast")).get("paired_owner_websocket"))
                    policy = _object(_object(hybrid.get("client_policy")).get(CLIENT_TYPE))
                    if (discovery.get("success") is not True
                            or hybrid.get("available") is not True or not _version(hybrid, "version")
                            or hybrid.get("audience") != ACTIONS or hybrid.get("path") != ACTION_PATH
                            or not _supports(hybrid, "client_types", CLIENT_TYPE)
                            or policy.get("requires_authenticated_tls") is not True
                            or policy.get("after_send_retry") != "reconcile_original_operation_only"):
                        raise PairedUnavailable("pi_policy_unavailable")
                    headers = {"Authorization": f"Bearer {token}", "X-DJConnect-Device-ID": device,
                               "Cache-Control": "no-store"}
                    self._require_current(ticket)
                    with session.post(origin + PREFIX + "transport/context",
                                      json={"contract_version": 1, "identity": identity}, headers=headers,
                                      timeout=4, allow_redirects=False) as response:
                        if response.status_code in (401, 403):
                            code = _object(response.json()).get("error")
                            if isinstance(code, str) and code in AUTHORITY_ERRORS:
                                raise PairedDenied("transport_context_denied")
                        if response.status_code != 200:
                            raise PairedUnavailable("transport_context_unavailable")
                        context = _object(response.json())
                self._require_current(ticket)
                install = context.get("ha_install_id")
                if (context.get("success") is not True or not _version(context, "contract_version")
                        or context.get("pi_wss") != policy or not isinstance(install, str) or not install):
                    raise PairedUnavailable("installation_unqualified")
                # Existing Pi installations provision only a paired origin and device token.
                # Pin the authenticated context to that pairing for this process.
                if self._install_identity and self._install_identity[0] == ticket[:3] and self._install_identity[1] != install:
                    raise PairedDenied("installation_changed")
                self._install_identity = (ticket[:3], install)
                live_enabled = (live.get("available") is True and _version(live, "version")
                                and live.get("path") == BROADCAST_PATH and live.get("audience") == BROADCAST
                                and _supports(live, "client_types", CLIENT_TYPE)
                                and all(_supports(live, "commands", cmd) for cmd in (SUBSCRIBE, RECOVER)))
                self._qualified = (ticket, now + 60, install, policy, live_enabled)
                return self._qualified[2:]
            except PairedDenied:
                raise
            except (PairedUnavailable, requests.RequestException, ValueError, OSError):
                self._retry_after = (ticket, now + 15)
                raise PairedUnavailable("discovery_unavailable") from None

    @contextmanager
    def _connection(self, ticket, path, audience, timeout):
        self._require_current(ticket)
        origin, device, token, _ = ticket
        socket = websocket.create_connection("wss" + origin[5:] + path, timeout=min(timeout, 5),
                                             redirect_limit=0, suppress_origin=True)
        try:
            if socket.getstatus() != 101:
                raise PairedUnavailable("upgrade_rejected")
            challenge = _receive(socket)
            if (challenge.get("type") != "auth_required" or not _version(challenge, "protocol_version")
                    or (audience == ACTIONS and challenge.get("audience") != ACTIONS)):
                raise PairedUnavailable("unexpected_challenge")
            self._require_current(ticket)
            frame = {"type": "auth", "protocol_version": 1, "device_id": device,
                     "client_type": CLIENT_TYPE, "device_token": token}
            if audience == ACTIONS:
                frame["audience"] = audience
            _send(socket, frame)
            auth = _receive(socket)
            self._require_current(ticket)
            if (auth.get("type") != "auth_ok" or not _version(auth, "protocol_version")
                    or auth.get("audience") != audience):
                raise PairedUnavailable("unexpected_auth")
            socket.settimeout(timeout)
            yield socket, auth
        finally:
            with suppress(OSError, websocket.WebSocketException):
                socket.shutdown()

    @contextmanager
    def _actions(self, ticket, install, policy, timeout):
        with self._connection(ticket, ACTION_PATH, ACTIONS, timeout) as (socket, auth):
            if auth.get("ha_install_id") != install:
                raise PairedDenied("installation_changed")
            if (not _version(auth, "contract_version") or auth.get("pi_wss") != policy
                    or not isinstance(auth.get("connection_id"), str)
                    or not isinstance(auth.get("operation_epoch"), str)):
                raise PairedUnavailable("action_context_unqualified")
            yield socket, auth

    def _result(self, ticket, socket, auth, request_id):
        response = _receive(socket)
        self._require_current(ticket)
        if (response.get("type") != "result" or type(response.get("id")) is not int
                or response["id"] != request_id or response.get("connection_id") != auth["connection_id"]
                or type(response.get("status")) is not int or type(response.get("success")) is not bool):
            raise PairedUnavailable("invalid_result")
        return response

    def request(self, operation, payload, *, write=False, timeout=8, envelope=None, current=None):
        self.last_transport = "http"
        ticket = self.ticket()
        if not ticket or operation not in (WRITE_OPERATIONS if write else READ_OPERATIONS):
            return None
        if ticket[3] and payload.get("profile_id", ticket[3]) != ticket[3]:
            raise PairedDenied("profile_device_mismatch")
        command = payload.get("command") if operation == "command" else None
        if operation == "command" and (not isinstance(command, str)
                or command not in (WRITE_COMMANDS if write else READ_COMMANDS)
                or (write and not payload.get("session_id"))):
            return None
        sent = False
        active_envelope = None
        settings_write = write and operation == "profile/settings"
        try:
            install, policy, _ = self._qualify(ticket)
            frame_type = SETTINGS_UPDATE if settings_write else EXECUTE if write else READ
            operation_field = "action_operations" if write else "read_operations"
            command_field = "action_commands" if write else "read_commands"
            if (not _supports(policy, "commands", frame_type)
                    or (not settings_write and not _supports(policy, operation_field, operation))
                    or (command and not _supports(policy, command_field, command))):
                return None
            # These operations accept only their typed payload plus socket identity.
            body = dict(payload)
            if (ticket[3] and operation not in (FORECAST_READ, PERSONA_REACTION_CANCEL, MOMENT_SPEAKER_PLAY)
                    and not operation.startswith(("ask_dj/moments", "profile/settings"))):
                body.setdefault("profile_id", ticket[3])
            with self._actions(ticket, install, policy, timeout) as (socket, auth):
                if (not _supports(auth, "commands", frame_type)
                        or (not settings_write and not _supports(auth, operation_field, operation))):
                    return None
                if write and not settings_write:
                    active_envelope = envelope if envelope is not None else {
                        "contract_version": 1, "operation_id": str(uuid7()),
                        "operation_epoch": auth["operation_epoch"],
                    }
                    if active_envelope["operation_epoch"] != auth["operation_epoch"]:
                        raise PairedDenied("operation_epoch_changed")
                frame = {"id": 1, "type": frame_type, "payload": body}
                if not settings_write:
                    frame.update({"operation": operation, **(active_envelope or {})})
                encoded = json.dumps(frame, separators=(",", ":"), allow_nan=False)
                if len(encoded.encode()) > 65_536:
                    return None
                self._require_current(ticket)
                if current is not None and not current():
                    raise PairedDenied("profile_changed")
                sent = True
                self.last_transport = "websocket"
                socket.send(encoded)
                response = self._result(ticket, socket, auth, 1)
            result = _object(response.get("result"))
            if settings_write:
                if response["status"] >= 500:
                    raise PairedUnavailable("settings_result_unavailable")
                return PairedReply(response["status"], result or {"success": False, "error": _error_code(response)})
            if not write and response["status"] >= 500:
                raise PairedUnavailable("read_unavailable")
            if (operation == "ask_dj/message" and response["status"] == 503 and not response["success"]
                    and (result.get("error") if result else _error_code(response)) == ASK_DJ_AGENT_UNAVAILABLE
                    and (not result or self._receipt_matches(_object(result.get("operation_receipt")), active_envelope))):
                return PairedReply(503, {"success": False, "error": ASK_DJ_AGENT_UNAVAILABLE})
            if write and result:
                receipt = _object(result.get("operation_receipt"))
                if not self._receipt_matches(receipt, active_envelope):
                    raise PairedUnavailable("missing_operation_receipt")
                # Core journals these typed analysis failures as unknown. Report the no-result response
                # from the original authenticated socket without treating it as a confirmed analysis.
                status, error = response["status"], result.get("error")
                if (operation == TRACK_INSIGHT and not response["success"] and result.get("success") is False
                        and isinstance(error, str) and (status, error) in TRACK_INSIGHT_NO_RESULT
                        and receipt.get("phase") == "unknown" and receipt.get("response_status") == status
                        and receipt.get("error") == error):
                    return PairedReply(status, result)
                if receipt.get("phase") not in ("confirmed", "rejected", "cancelled") or (
                        operation != DISCOVERY_FEEDBACK and result.get("result_available") is False
                        and receipt.get("phase") == "confirmed"):
                    raise PairedUnavailable("operation_result_unavailable")
            elif write and (response["success"] or response["status"] >= 500):
                raise PairedUnavailable("operation_result_unavailable")
            return PairedReply(response["status"], result or {
                "success": False, "error": _error_code(response),
            }, authenticated_origin=ticket[0])
        except (PairedUnavailable, websocket.WebSocketException, OSError, ValueError) as exc:
            if write and sent:
                if settings_write:
                    # The Settings owner checks its own operation receipt.
                    raise PairedWriteUnconfirmed("settings_result_unavailable") from None
                confirmed = self._reconcile(ticket, install, policy, active_envelope, timeout)
                if confirmed and operation == DISCOVERY_FEEDBACK:
                    self._require_current(ticket)
                    if current is None or current():
                        return confirmed
                if confirmed and (command in MEDIA_START_COMMANDS
                                  or (operation == "ask_dj/message" and "choice_action" not in body)):
                    self._require_current(ticket)
                    if current is None or current():
                        raise PairedWriteConfirmed("operation_confirmed") from None
                raise PairedWriteUnconfirmed("operation_result_unavailable") from None
            if isinstance(exc, PairedDenied):
                raise
            self.last_transport = "http"
            return None

    @staticmethod
    def _receipt_matches(receipt, envelope):
        return (_version(receipt, "contract_version") and receipt.get("operation_id") == envelope["operation_id"]
                and receipt.get("operation_epoch") == envelope["operation_epoch"])

    def watch_persona_reaction(self, ticket, operation_id, payload, current, admit, withdraw):
        """Send the original reaction once and publish only under its live observer."""
        if ticket is None or not current():
            return
        sent = False
        deadline = None
        session_id = payload["session"]["session_id"]
        try:
            install, policy, _ = self._qualify(ticket)
            if not supports_persona_reactions(policy):
                return
            with self._actions(ticket, install, policy, 5) as (socket, auth):
                if not supports_persona_reactions(auth) or not current():
                    return
                envelope = {"contract_version": 1, "operation_id": operation_id,
                            "operation_epoch": auth["operation_epoch"]}
                sent = True
                _send(socket, {"id": 1, "type": EXECUTE, "operation": PERSONA_REACTION,
                               **envelope, "payload": payload}, limit=8192)
                response = self._result(ticket, socket, auth, 1)
                result = _object(response.get("result"))
                receipt = _object(result.get("operation_receipt"))
                if (response["status"] != 200 or not response["success"] or result.get("success") is not True
                        or not self._receipt_matches(receipt, envelope) or receipt.get("phase") != "confirmed"
                        or not current()):
                    return
                _send(socket, {"id": 2, "type": PERSONA_REACTION_OBSERVE,
                               "payload": {**envelope, "session_id": session_id}}, limit=8192)
                response = self._result(ticket, socket, auth, 2)
                observation_result = _object(response.get("result"))
                observation = _object(observation_result.get("reaction_observation"))
                if (response["status"] != 200 or not response["success"] or not current()
                        or observation_result.get("success") is not True
                        or not _version(observation, "contract_version")
                        or type(observation.get("observation_id")) is not int or observation["observation_id"] != 2
                        or observation.get("reaction_id") != operation_id or observation.get("session_id") != session_id
                        or observation.get("state") != "valid" or observation.get("cache_policy") != "private,no-store"):
                    return
                deadline = admit(result, observation)
                if deadline is None:
                    return
                socket.settimeout(0.25)
                while current() and monotonic() < deadline:
                    self._require_current(ticket)
                    try:
                        _receive(socket)
                    except websocket.WebSocketTimeoutException:
                        continue
                    # The observation has no update frames. Any frame ends local admission.
                    break
        except (PairedUnavailable, websocket.WebSocketException, OSError, ValueError):
            pass
        finally:
            withdraw()
            if sent and self.ticket() == ticket:
                reason = "completed" if deadline is not None and monotonic() >= deadline else "dismissed"
                with suppress(PairedUnavailable):
                    self.request(PERSONA_REACTION_CANCEL, {"contract_version": 1, "session_id": session_id,
                                "reaction_id": operation_id, "reason": reason}, write=True, timeout=2,
                                current=lambda: self.ticket() == ticket)

    def _reconcile(self, ticket, install, policy, envelope, timeout):
        # A status response is evidence about the original effect. It does not
        # reconstruct a missing private result or authorize another operation.
        try:
            with self._actions(ticket, install, policy, min(timeout, 5)) as (socket, auth):
                if _supports(auth, "commands", STATUS):
                    for request_id in range(1, 4):
                        _send(socket, {"id": request_id, "type": STATUS, **envelope})
                        result = self._result(ticket, socket, auth, request_id)
                        body = _object(result.get("result"))
                        receipt = _object(body.get("operation_receipt"))
                        if not self._receipt_matches(receipt, envelope):
                            break
                        phase = receipt.get("phase")
                        if phase not in ("accepted", "sent_unknown"):
                                if (phase == "confirmed" and result["status"] == 200
                                        and result["success"] is True and body.get("success") is True):
                                    return PairedReply(result["status"], body, authenticated_origin=ticket[0])
                                break
                        if request_id < 3:
                            sleep(0.25)
        except (PairedUnavailable, websocket.WebSocketException, OSError, ValueError):
            pass
        return None

    def watch(self, ticket, session_id, stop, notify):
        cursor = ""
        resubscribing = False
        while not stop.is_set():
            try:
                _, _, enabled = self._qualify(ticket)
                if not enabled:
                    if stop.wait(30):
                        return
                    continue
                with self._connection(ticket, BROADCAST_PATH, BROADCAST, 20) as (socket, auth):
                    command = RECOVER if cursor else SUBSCRIBE
                    if not _supports(auth, "commands", command):
                        return
                    frame = {"id": 1, "type": command, "session_id": session_id}
                    if cursor:
                        frame["recovery_cursor"] = cursor
                    _send(socket, frame, limit=16_384)
                    result = _receive(socket, limit=262_144)
                    data = _object(result.get("result"))
                    if (result.get("type") != "result" or type(result.get("id")) is not int or result["id"] != 1
                            or result.get("success") is not True or data.get("session_id") != session_id):
                        if _error_code(result) in AUTHORITY_ERRORS:
                            raise PairedDenied("broadcast_scope_withdrawn")
                        if cursor:
                            cursor = ""
                            resubscribing = True
                            continue
                        return
                    cursor = data.get("recovery_cursor")
                    cursor = cursor if isinstance(cursor, str) else ""
                    if (command == RECOVER or resubscribing) and not stop.is_set():
                        self._require_current(ticket)
                        notify("refresh")
                    resubscribing = False
                    last_frame = monotonic()
                    socket.settimeout(1)
                    while not stop.is_set():
                        # Core Broadcast pings every 30 seconds. Receive control frames so
                        # ping/pong also bounds the stop and lease checks.
                        try:
                            opcode, raw = socket.recv_data(control_frame=True)
                        except websocket.WebSocketTimeoutException:
                            if monotonic() - last_frame >= 45:
                                raise PairedUnavailable("broadcast_heartbeat_missing") from None
                            continue
                        last_frame = monotonic()
                        if opcode in (websocket.ABNF.OPCODE_PING, websocket.ABNF.OPCODE_PONG):
                            continue
                        if opcode != websocket.ABNF.OPCODE_TEXT or len(raw) > 262_144:
                            raise PairedUnavailable("broadcast_closed")
                        item = _object(json.loads(raw))
                        if item.get("type") == "auth_invalid":
                            code = item.get("code")
                            if isinstance(code, str) and code in AUTHORITY_ERRORS:
                                raise PairedDenied(code)
                            raise PairedUnavailable("broadcast_lease_closed")
                        event = _object(item.get("data"))
                        if (item.get("type") == "event" and item.get("event_type") == "djconnect/session/broadcast"
                                and event.get("session_id") == session_id and not stop.is_set()):
                            self._require_current(ticket)
                            if event.get("event_type") != "playback_progress":
                                notify("refresh")
            except PairedDenied:
                if not stop.is_set():
                    notify("withdraw")
                return
            except (PairedUnavailable, websocket.WebSocketException, OSError, ValueError):
                if stop.wait(3):
                    return
                notify("refresh")
