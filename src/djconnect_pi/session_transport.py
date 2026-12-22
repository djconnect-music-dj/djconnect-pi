"""Paired, Profile-bound Session HTTP transport shared by both Pi targets.

Core owns every identity, ordering, grant and effect. This transport has no
persistent Session cache and never automatically retries a write.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import Any
from urllib.parse import quote, unquote, urlsplit
from uuid import UUID

import requests

from .ask_dj_help import HELP_RESPONSE_BYTES, HELP_ROUTE, HelpObservation, HelpRequest
from .config import CLIENT_TYPE, PROTOCOL_VERSION
from .i18n import locale_for_language
from .paired_websocket import (
    ASK_DJ_AGENT_UNAVAILABLE,
    ASK_DJ_HISTORY_READ,
    FORECAST_READ,
    READ_COMMANDS,
    SESSION_HISTORY_READ,
    TRACK_INSIGHT,
    PairedDenied,
    PairedWriteConfirmed,
    PairedWriteUnconfirmed,
)
from .shared_settings import MOOD_VALUES

PREFIX = "/api/djconnect/v1/"
AI_COSTS_ROUTE = "ai/usage/costs"
AI_COST_CHANNELS = ("ask_dj", "tts", "stt", "music_canvas", "dj_session", "other")
# Pi resource ceilings, not producer wire limits or display permissions. History
# allows 50 x 32768-character escaped Unicode bodies (~19 MiB) plus metadata.
JSON_CONTROL_BYTES = 2 * 1024 * 1024
JSON_SESSION_BYTES = 8 * 1024 * 1024
JSON_HISTORY_BYTES = 32 * 1024 * 1024
JSON_CHUNK_BYTES = 16 * 1024
CANVAS_PREVIEW_BYTES = 8 * 1024 * 1024
CANVAS_FIELDS = {
    "read": set(),
    "update": {"binding", "operation_id", "expected_revision", "patch"},
    "operation": {"binding", "operation_id"},
    "new_artwork": {"binding", "operation_id", "expected_revision", "target_id"},
    "setup": {"binding", "operation_id", "target_id", "screen"},
    "forget": {"binding", "operation_id", "target_id", "cleanup_remote", "allow_remaining_art"},
    "preview": {"target_id"},
}


def response_budget(route: str) -> int:
    if route == AI_COSTS_ROUTE:
        return 16 * 1024
    if route == HELP_ROUTE:
        return HELP_RESPONSE_BYTES
    if route in {"session/history", "ask_dj/history"} or (route.startswith("session/history/") and route != "session/history/open"):
        return JSON_HISTORY_BYTES
    if route in {"session/active", "session/broadcast/snapshot", "session/start", "ask_dj/message"}:
        return JSON_SESSION_BYTES
    return JSON_CONTROL_BYTES


class _JSONShape:
    """Bound structural allocation before the JSON decoder sees a complete body."""
    def __init__(self):
        self.quoted = False
        self.escaped = False
        self.depth = 0
        self.tokens = 0

    def accept(self, chunk: bytes) -> bool:
        for value in chunk:
            if self.quoted:
                if self.escaped:
                    self.escaped = False
                elif value == 92:
                    self.escaped = True
                elif value == 34:
                    self.quoted = False
            elif value == 34:
                self.quoted = True
            elif value in (123, 91, 125, 93, 44, 58):
                self.tokens += 1
                if value in (123, 91):
                    self.depth += 1
                elif value in (125, 93):
                    self.depth -= 1
                if not 0 <= self.depth <= 64 or self.tokens > 100_000:
                    return False
        return True


# Closed producer codes. Never retain an arbitrary personal server error string.
HISTORY_DELETE_ERRORS = {
    400: frozenset({"invalid_history_delete_request"}),
    404: frozenset({"history_unavailable"}),
    409: frozenset({"session_not_archived", "history_revision_conflict", "history_delete_operation_conflict", "history_delete_snapshot_conflict"}),
    503: frozenset({"history_unavailable", "history_delete_outcome_unknown", "history_delete_capacity"}),
}
HISTORY_TEMPORARY_UNAVAILABLE = "history_temporarily_unavailable"


def deletion_identifier(value, maximum):
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise SessionError("invalid")
    return value


def deletion_operation(value):
    try:
        parsed = UUID(value)
        if parsed.version != 7 or str(parsed) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise SessionError("invalid") from None
    return value


MOODS = frozenset({"chill", "groove", "energy", "party"})


class SessionError(Exception):
    def __init__(self, category: str, code: str = ""):
        self.category = category
        self.code = code
        super().__init__(category)  # Never surface private JSON, URLs or identifiers.


def _volume_unsupported(method, route, request, status, response):
    return (method == "POST" and route == "command" and status == 200 and request.get("command") == "set_volume"
            and response.get("success") is False and response.get("command") == "set_volume"
            and response.get("error_scope") == "command"
            and response.get("error") == "unsupported_backend_capability"
            and response.get("capability") == "supports_volume")


def _reply_choice_failure(binding, method, route, body, status, reply):
    choice = body.get("choice_action")
    if (method != "POST" or route != "ask_dj/message" or not isinstance(choice, dict)
            or choice.get("operation") != "play" or reply.get("success") is not False):
        return ""
    if status == 409 and reply.get("error") in ("choice_expired", "choice_changed"):
        return "reply_choice_unavailable"
    outcome = reply.get("action_outcome")
    if (status == 200 and reply.get("owner_profile_id") == binding.resolved_profile_id
            and reply.get("client_message_id") == body.get("client_message_id")
            and reply.get("selected_action_id") == choice.get("action_id")
            and isinstance(outcome, dict) and outcome.get("state") == "rejected"
            and outcome.get("retry_automatically") is False):
        return "rejected"
    return ""


def playback_volume_value(percent: object, backend: str) -> int | float:
    if (type(percent) is not int or not 0 <= percent <= 60
            or not isinstance(backend, str) or backend not in {"spotify_direct", "music_assistant"}):
        raise SessionError("invalid")
    # Music Assistant accepts fractions. Integer 1 would mean 100%.
    return percent / 100 if backend == "music_assistant" else percent


def session_profile_id(cfg) -> str:
    """Use the server-resolved device mapping without a second client selection.

    An existing explicit choice must still agree. This is only a request/context
    fence: Core freshly authenticates the device and verifies the mapped owner.
    No mapping, Profile permission or persistent selection is created here.
    """
    active = getattr(cfg, "active_profile_id", "")
    explicit = getattr(cfg, "explicit_profile_id", "")
    if (not isinstance(active, str) or not 1 <= len(active) <= 512
            or active != active.strip() or any(ord(c) < 32 or ord(c) == 127 for c in active)
            or not isinstance(explicit, str) or (explicit and explicit != active)):
        return ""
    return active


@dataclass(frozen=True)
class SessionBinding:
    ha_url: str
    device_id: str
    token: str = field(repr=False)
    profile_id: str
    resolved_profile_id: str
    private_session: bool
    profile_type: str
    privacy_mode: str
    language: str
    profile_selection: str = ""
    private_authorized: bool = False
    owner_epoch: int = 0

    @classmethod
    def capture(cls, cfg):
        if not cfg.paired or not cfg.device_token or not cfg.ha_url:
            raise SessionError("unpaired")
        return cls(cfg.ha_url.rstrip("/"), cfg.device_id, cfg.device_token,
                   cfg.explicit_profile_id or session_profile_id(cfg), cfg.active_profile_id,
                   cfg.private_session, cfg.active_profile_type, cfg.active_profile_privacy_mode, cfg.language, cfg.explicit_profile_id)

    def identity(self) -> dict[str, Any]:
        result = {"device_id": self.device_id, "client_type": CLIENT_TYPE}
        if self.profile_id:
            result["profile_id"] = self.profile_id
        if self.private_session:
            result["private_session"] = True
        return result


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 512 or any(ord(c) < 32 for c in value):
        raise SessionError("invalid")
    return value


def moment_insight_reference(value: object) -> bool:
    if (not isinstance(value, dict) or set(value) != {"schema_version", "session_id", "moment_id", "action_id"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1):
        return False
    identifiers = (value["session_id"], value["moment_id"], value["action_id"])
    return (all(isinstance(item, str) and 1 <= len(item) <= 128
                and not any(ord(char) < 32 or ord(char) == 127 for char in item) for item in identifiers)
            and value["action_id"] == "insight-" + value["moment_id"])


class SessionTransport:
    def __init__(self, config: Callable, timeout: float = 8.0, *, owner_scope=None, paired_websocket=None, active_session_id=None):
        self.config = config
        self.timeout = timeout
        self.owner_scope = owner_scope
        self.paired_websocket = paired_websocket
        self.active_session_id = active_session_id

    def _paired_request(self, binding, method, route, payload, timeout, current):
        if self.paired_websocket is None or binding.private_session:
            return None
        operation, body, envelope, session_id = route, dict(payload or {}), None, ""
        write = method == "POST"
        if route == "command":
            write = body["command"] not in READ_COMMANDS
            if write:
                session_id = self.active_session_id() if self.active_session_id else ""
                body["session_id"] = session_id
        elif method == "GET" and route.startswith(FORECAST_READ + "/"):
            operation = FORECAST_READ
        elif (method == "GET" and route.startswith(SESSION_HISTORY_READ + "/")
              and body.get("window") in ("before", "after")):
            operation = SESSION_HISTORY_READ
            body["session_id"] = unquote(route.removeprefix(SESSION_HISTORY_READ + "/"))
        elif method == "GET" and route == ASK_DJ_HISTORY_READ and set(body) == {"conversation_scope", "profile_id"}:
            operation = ASK_DJ_HISTORY_READ
        elif route in {"transport/operation", "transport/read"}:
            operation, body = body["operation"], body["payload"]
            write = route == "transport/operation"
            if write:
                envelope = {"contract_version": 1, "operation_id": payload["operation_id"],
                            "operation_epoch": payload["operation_epoch"]}
        elif route not in {"session/active", "session/broadcast/snapshot", "ask_dj/message", TRACK_INSIGHT}:
            return None
        if route == "session/active":
            body["language"] = locale_for_language(binding.language)
        if binding.profile_id and operation != FORECAST_READ and not operation.startswith("ask_dj/moments"):
            body.setdefault("profile_id", binding.profile_id)
        try:
            reply = self.paired_websocket.request(operation, body, write=write,
                timeout=(timeout[-1] if isinstance(timeout, tuple) else timeout) or self.timeout, envelope=envelope,
                current=lambda: current() and (not session_id or session_id == self.active_session_id()))
        except PairedDenied:
            raise SessionError("denied") from None
        except PairedWriteConfirmed:
            raise SessionError("uncertain", "operation_confirmed") from None
        except PairedWriteUnconfirmed:
            raise SessionError("uncertain") from None
        if reply is None:
            return None
        if not current():
            raise SessionError("context_changed")
        code = reply.body.get("error")
        if (operation in (SESSION_HISTORY_READ, ASK_DJ_HISTORY_READ)
                and reply.status == 413 and code == "projection_too_large"):
            return None
        if _volume_unsupported(method, route, body, reply.status, reply.body):
            raise SessionError("volume_unsupported")
        if route == "session/active" and reply.status == 413 and code == "projection_too_large":
            raise SessionError("session_projection_too_large", code)
        if route == "ask_dj/message" and reply.status == 503 and code == ASK_DJ_AGENT_UNAVAILABLE:
            raise SessionError("uncertain", ASK_DJ_AGENT_UNAVAILABLE)
        if reply.status in (401, 403):
            raise SessionError("denied")
        if failure := _reply_choice_failure(binding, method, route, body, reply.status, reply.body):
            raise SessionError(failure)
        if route == TRACK_INSIGHT and reply.status == 410:
            raise SessionError("expired")
        if route == TRACK_INSIGHT and reply.status == 429:
            raise SessionError("rate_limited")
        if route in {"transport/operation", "transport/read"} and (
                reply.status in (200, 202) or type(reply.body.get("contract_version")) is int
                and reply.body["contract_version"] == 1 and isinstance(reply.body.get("state"), str)):
            return reply.body
        if code in ("conversation_busy", "choice_expired"):
            raise SessionError(code)
        if code == "session_context_changed":
            raise SessionError("session_changed")
        if code in ("history_unavailable", "source_withdrawn", "conversation_source_withdrawn") and body.get("conversation_context", {}).get("selected_entry"):
            raise SessionError("reference_unavailable")
        if reply.status == 409:
            raise SessionError("conflict")
        direct_insight = route == TRACK_INSIGHT and reply.status == 200
        if reply.status >= 400 or reply.body.get("success", direct_insight) is not True:
            raise SessionError("unavailable" if reply.status >= 400 or not write else "uncertain")
        return reply.body

    def binding(self) -> SessionBinding:
        binding = SessionBinding.capture(self.config())
        if self.owner_scope is not None and not binding.profile_id and not binding.resolved_profile_id:
            scope = self.owner_scope()
            if scope is not None:
                owner, private, epoch = scope
                identifier(owner)
                if owner != owner.strip() or any(ord(c) == 127 for c in owner) or type(private) is not bool or type(epoch) is not int or epoch < 0:
                    raise SessionError("invalid")
                binding = replace(binding, profile_id=owner, resolved_profile_id=owner,
                                  profile_type="", privacy_mode="", private_authorized=private, owner_epoch=epoch)
        return binding

    def _request(
        self, binding: SessionBinding, method: str, route: str, payload=None, *,
        timeout=None, isolated=False, archive_delete=False, content_delete=False,
        private_probe=False, display_owner=False, optional_capabilities=False,
        help_request=None, canvas=False, hybrid_moments=False, scope_current=None,
    ) -> dict | HelpObservation | bytes:
        def current():
            return binding == self.binding() and (scope_current is None or scope_current())

        if not current():
            raise SessionError("context_changed")
        ai_costs = route == AI_COSTS_ROUTE
        if ai_costs:
            if (method != "GET" or payload is not None or not binding.profile_id
                    or binding.profile_id != binding.resolved_profile_id
                    or not binding.device_id or not binding.token or binding.private_session):
                raise SessionError("denied")
            isolated = True
        canvas_preview = canvas and route == "music_canvas/preview"
        if private_probe:
            if (method != "GET" or route != "ask_dj/history"
                    or payload != {"conversation_scope": "profile", "history_contract_version": 2}):
                raise SessionError("invalid")
            isolated = True
        if archive_delete:
            # Only these released typed archive routes get closed identity and
            # bounded error bodies; callers cannot select an arbitrary effect.
            shapes = {
                ("POST", "session/history/delete"): {"session_id", "expected_revision", "operation_id", "confirmed", "history_contract_version"},
                ("POST", "session/history/delete_all"): {"snapshot_id", "operation_id", "confirmed", "history_contract_version"},
                ("GET", "session/history/delete_snapshot"): {"history_contract_version"},
            }
            expected = shapes.get((method, route))
            if method == "GET" and route == "session/history/delete/status" and isinstance(payload, dict):
                mode = payload.get("operation")
                if isinstance(mode, str) and mode in {"single", "all"}:
                    expected = {"contract_version", "operation_id", "operation"} | (
                        {"session_id", "expected_revision"} if mode == "single" else {"snapshot_id"})
            if not isinstance(payload, dict) or set(payload) != expected:
                raise SessionError("invalid")
            isolated = True
        if content_delete:
            shapes = {
                ("POST", "session/content/delete/prepare"): {"contract_version", "target"},
                ("POST", "session/content/delete"): {"contract_version", "confirmation_id", "operation_id", "confirmed"},
                ("GET", "session/content/delete/status"): {"contract_version", "confirmation_id", "operation_id"},
            }
            if (archive_delete or not isinstance(payload, dict)
                    or set(payload) != shapes.get((method, route))
                    or type(payload.get("contract_version")) is not int or payload["contract_version"] != 1):
                raise SessionError("invalid")
            isolated = True
        if display_owner:
            shapes = {
                "display/owner/context": ({"session_id"},),
                "display/owner/resolve": ({"code"},),
                "display/owner/approve": ({"session_id", "issuer_epoch", "claim_id", "browser_generation", "code", "share"},),
                "display/owner/revoke": (
                    {"session_id", "share_id"},
                    {"session_id", "share_id", "display_id"},
                    {"session_id", "share_id", "display_id", "issuer_epoch", "connection_generation"},
                ),
                "participation/owner/context": ({"session_id", "share_id"},),
                "participation/owner/configure": ({"session_id", "share_id", "policy"},),
                "participation/owner/presentation": (
                    {"session_id", "share_id", "mode"},
                    {"session_id", "share_id", "mode", "dynamics"},
                ),
            }
            if method != "POST" or not isinstance(payload, dict) or set(payload) not in shapes.get(route, ()):
                raise SessionError("invalid")
            if "connection_generation" in payload and (
                    type(payload["connection_generation"]) is not int
                    or not 0 <= payload["connection_generation"] <= 2**53 - 1
                    or any(not isinstance(payload[key], str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", payload[key])
                           for key in ("issuer_epoch", "share_id", "display_id"))):
                raise SessionError("invalid")
            isolated = True
        if isolated:
            try:
                base = urlsplit(binding.ha_url)
                if (base.scheme not in {"http", "https"} or not base.hostname
                        or base.username is not None or base.password is not None
                        or base.query or base.fragment
                        or any(ord(c) <= 32 or ord(c) == 127 for c in binding.ha_url)):
                    raise ValueError
                _ = base.port  # Reject malformed/out-of-range ports before request preparation.
            except ValueError:
                raise SessionError("invalid") from None
            if hybrid_moments and base.scheme != "https":
                raise SessionError("https_required")
        paired = self._paired_request(binding, method, route, payload, timeout, current)
        if scope_current is not None and not current():
            raise SessionError("context_changed")
        if paired is not None:
            return paired
        headers = {
            "Authorization": "Bearer " + binding.token,
            "X-DJConnect-Device-ID": binding.device_id,
            "X-DJConnect-Client-Type": CLIENT_TYPE,
            "Accept": "application/json", "Cache-Control": "no-store",
            "Accept-Language": locale_for_language(binding.language),
        }
        if binding.profile_id and not (display_owner or canvas or hybrid_moments) and help_request is None:
            headers["X-DJConnect-Profile-ID"] = binding.profile_id
        identity = ({"device_id": binding.device_id, "client_type": CLIENT_TYPE}
                    if archive_delete or content_delete or canvas else binding.identity())
        body = {**identity, **(payload or {})}
        if method == "GET" and route.startswith(FORECAST_READ + "/"):
            body = {"device_id": binding.device_id, "client_type": CLIENT_TYPE, "contract_version": 1}
        if canvas_preview:
            headers["Accept"] = "image/jpeg"
        if ai_costs:
            body = {}
        elif help_request is not None:
            body = help_request.query()
        if display_owner or hybrid_moments:
            body = {"contract_version": 1, "identity": {"device_id": binding.device_id,
                    "client_type": CLIENT_TYPE}, **payload}
        if method == "GET":
            body = {key: str(value).lower() if isinstance(value, bool) else value for key, value in body.items()}
        category = "invalid" if method == "GET" else "uncertain"
        try:
            with ExitStack() as stack:
                options = {"headers": headers, "timeout": self.timeout if timeout is None else timeout,
                           "allow_redirects": False, "stream": True,
                           **({"params": body} if method == "GET" else {"json": body})}
                if isolated:
                    # Keep the isolated session alive until its streamed response closes.
                    session = stack.enter_context(requests.Session())
                    session.trust_env = False
                    if scope_current is not None and not current():
                        raise SessionError("context_changed")
                    response = session.request(method, binding.ha_url + PREFIX + route, **options)
                else:
                    if scope_current is not None and not current():
                        raise SessionError("context_changed")
                    response = requests.request(method, binding.ha_url + PREFIX + route, **options)
                stack.callback(response.close)
                if not current():
                    raise SessionError("context_changed")
                # Denial is authoritative before any header/body allocation or JSON decode.
                if response.status_code in (401, 403):
                    # This closed read can deny personal access while a separately
                    # authenticated current Session remains a shared display.
                    if private_probe and response.status_code == 403:
                        raise SessionError("private_scope_denied")
                    raise SessionError("denied")
                if canvas and response.status_code != 200:
                    if response.status_code == 409:
                        raise SessionError("conflict")
                    if response.status_code == 429 and route == "music_canvas/read":
                        raise SessionError("rate_limited")
                    if response.status_code >= 500:
                        raise SessionError("uncertain")
                    raise SessionError("unavailable" if response.status_code in (404, 405, 426) else "rejected")
                if canvas_preview and response.headers.get("Content-Type", "").split(";", 1)[0] != "image/jpeg":
                    raise SessionError("invalid")
                if method == "POST" and route == TRACK_INSIGHT:
                    if response.status_code == 410:
                        raise SessionError("expired")
                    if response.status_code == 429:
                        raise SessionError("rate_limited")
                if (help_request is not None or ai_costs) and response.status_code != 200:
                    raise SessionError("unavailable")
                if optional_capabilities and method == "GET" and route == "capabilities" and response.status_code == 404:
                    return {}
                history_service_error = (response.status_code == 503 and method == "GET" and not archive_delete
                    and (route == SESSION_HISTORY_READ or (
                        route.startswith(SESSION_HISTORY_READ + "/") and route.count("/") == 2
                        and body.get("window") not in {"before", "after"})))
                if 300 <= response.status_code < 400 or (response.status_code >= 500
                        and not archive_delete and not history_service_error):
                    raise SessionError("unavailable" if method == "GET" else "uncertain")
                # A proxy may return a plain 404 for the current route while HA
                # reloads. Decode bounded JSON when present to retain explicit absence.
                if method == "GET" and route == "session/active" and response.status_code == 404:
                    category = "unavailable"
                maximum = CANVAS_PREVIEW_BYTES if canvas_preview else response_budget(route)
                if archive_delete or history_service_error:
                    maximum = JSON_CONTROL_BYTES
                if history_service_error:
                    category = "unavailable"
                declared = response.headers.get("Content-Length")
                if declared is not None and (not isinstance(declared, str) or not declared.isascii()
                        or not declared.isdecimal() or len(declared) > 20 or int(declared) > maximum):
                    raise SessionError(category)
                raw = bytearray()
                shape = _JSONShape()
                for chunk in response.iter_content(chunk_size=JSON_CHUNK_BYTES):
                    if not current():
                        raise SessionError("context_changed")
                    if not isinstance(chunk, bytes) or len(chunk) > maximum - len(raw):
                        raise SessionError(category)
                    if not canvas_preview and not shape.accept(chunk):
                        raise SessionError(category)
                    raw.extend(chunk)  # iter_content counts decoded bytes, including compressed responses.
                if not current():
                    raise SessionError("context_changed")
                if canvas_preview:
                    if not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
                        raise SessionError("invalid")
                    return bytes(raw)
                try:
                    data = (HelpObservation.decode(raw, help_request) if help_request is not None
                            else json.loads(raw))
                except (ValueError, TypeError, RecursionError, OSError):
                    raise SessionError(category) from None
                if not current():
                    raise SessionError("context_changed")
                if help_request is not None:
                    return data
                if not isinstance(data, dict):
                    raise SessionError(category)
                code = data.get("error") if isinstance(data.get("error"), str) else ""
                if history_service_error:
                    transient = data.get("success") is False and code == "history_unavailable"
                    raise SessionError("unavailable", HISTORY_TEMPORARY_UNAVAILABLE if transient else "")
                if hybrid_moments:
                    if response.status_code == 426:
                        raise SessionError("https_required")
                    if (route == "transport/operation" and body["operation"] == "ask_dj/moments/request"
                            and response.status_code == 409 and data.get("success") is False
                            and code == "moment_request_subject_expired"):
                        raise SessionError("choice_expired")
                    if response.status_code in (200, 202) or (
                        route != "transport/context" and type(data.get("contract_version")) is int
                        and data["contract_version"] == 1 and isinstance(data.get("state"), str)
                    ):
                        return data  # The Moments adapter validates the domain response and scope.
                    raise SessionError("unavailable")
                if archive_delete:
                    if response.status_code == 200 and data.get("success") is True:
                        return data  # The typed method below validates the exact receipt.
                    admitted = code if (data.get("success") is False
                        and code in HISTORY_DELETE_ERRORS.get(response.status_code, ())) else ""
                    category = ("conflict" if response.status_code == 409 else "unavailable"
                        if admitted and admitted != "history_delete_outcome_unknown" else "uncertain")
                    raise SessionError(category, admitted)
                if method == "POST" and route == "ask_dj/message" and data.get("success") is False:
                    if failure := _reply_choice_failure(binding, method, route, body, response.status_code, data):
                        raise SessionError(failure)
                    if response.status_code == 503 and code == ASK_DJ_AGENT_UNAVAILABLE:
                        raise SessionError("uncertain", ASK_DJ_AGENT_UNAVAILABLE)
                    if response.status_code == 409 and code == "conversation_busy":
                        raise SessionError("conversation_busy")
                    selected_context = body.get("conversation_context")
                    unavailable = (response.status_code == 404 and code == "history_unavailable"
                        or response.status_code == 409 and code in {"source_withdrawn", "conversation_source_withdrawn"})
                    if isinstance(selected_context, dict):
                        if unavailable and selected_context.get("selected_entry"):
                            raise SessionError("reference_unavailable")
                        if (response.status_code == 409 and code == "session_context_changed"
                                and selected_context.get("session_id")):
                            raise SessionError("session_changed")
                if response.status_code in (404, 405, 426) or code == "history_contract_upgrade_required":
                    raise SessionError("unavailable", code if code in {"history_unavailable", "active_session_not_found", "history_contract_upgrade_required"} else "")
                if response.status_code == 409:
                    if code in {"device_not_mapped", "profile_required", "invalid_profile", "profile_access_denied"}:
                        raise SessionError("profile_unavailable")
                    raise SessionError("conflict")
                if _volume_unsupported(method, route, body, response.status_code, data):
                    raise SessionError("volume_unsupported")
                # Track Insight returns its document directly on HTTP 200.
                direct_insight = method == "POST" and route == TRACK_INSIGHT and response.status_code == 200
                if response.status_code >= 400 or data.get("success", direct_insight or ai_costs) is not True:
                    raise SessionError("unavailable" if method == "GET" or response.status_code >= 400 else "uncertain")
                # Parsing creates a fresh exclusively owned tree; no second deep-copy allocation.
                return data
        except requests.RequestException:
            if not current():
                raise SessionError("context_changed") from None
            raise SessionError("offline" if method == "GET" else "uncertain") from None

    def ai_costs(self, binding):
        data = self._request(binding, "GET", AI_COSTS_ROUTE, timeout=(4, 8))
        rows = data.get("channels")
        if (data.get("profile_id") != binding.profile_id or data.get("currency") != "EUR"
                or type(data.get("window_days")) is not int or data["window_days"] != 30
                or not isinstance(rows, list) or len(rows) > 32):
            raise SessionError("invalid")
        channels = {}
        for row in rows:
            if not isinstance(row, dict):
                raise SessionError("invalid")
            channel, amount, partial = row.get("id"), row.get("estimated_cost_eur"), row.get("partial", False)
            if (not isinstance(channel, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", channel)
                    or channel in channels or type(partial) is not bool
                    or (amount is not None and (type(amount) not in (int, float) or not 0 <= amount < 1e15))):
                raise SessionError("invalid")
            channels[channel] = {"channel": channel, "amount": amount, "partial": partial}
        return [channels[channel] for channel in AI_COST_CHANNELS if channel in channels]

    def private_scope_owner(self, binding):
        """Existing Apple/Core Profile conversation read; discard all message bodies.

        A successful owner-scoped read confirms personal-read permission, not a
        Profile type, permanent grant, response lifetime or permission for media.
        Each consuming resource retains its own fresh authority and admission.
        """
        try:
            data = self._request(binding, "GET", "ask_dj/history",
                {"conversation_scope": "profile", "history_contract_version": 2}, private_probe=True)
        except SessionError as exc:
            if exc.category == "private_scope_denied":
                return None
            raise
        owner = identifier(data.get("owner_profile_id"))
        if (owner != owner.strip() or any(ord(c) == 127 for c in owner)
                or data.get("history_scope") != "profile" or data.get("user_id") is not None
                or not isinstance(data.get("messages"), list) or len(data["messages"]) > 1000
                or any(not isinstance(row, dict) for row in data["messages"])
                or (binding.profile_id and owner != binding.profile_id)):
            raise SessionError("invalid")
        return owner

    def prepare_content_delete(self, binding, selected):
        from .session_content_delete import target, wire_target
        selected = wire_target(target(selected))
        return self._request(binding, "POST", "session/content/delete/prepare",
                             {"contract_version": 1, "target": selected}, content_delete=True)

    def delete_content(self, binding, intent, values):
        if (not isinstance(values, dict) or values.get("confirmed") is not True
                or binding != intent.preview.binding or values != {"contract_version": 1,
                "confirmation_id": intent.preview.confirmation, "operation_id": intent.operation, "confirmed": True}):
            raise SessionError("invalid")
        result = self._request(binding, "POST", "session/content/delete", values, content_delete=True)
        intent.receipt(result)

    def content_delete_status(self, binding, intent):
        if binding != intent.preview.binding:
            raise SessionError("context_changed")
        result = self._request(binding, "GET", "session/content/delete/status", {
            "contract_version": 1, "confirmation_id": intent.preview.confirmation,
            "operation_id": intent.operation}, content_delete=True)
        return intent.outcome(result)

    def display_owner(self, binding, action, payload, *, timeout=None):
        if binding.ha_url.startswith("http://"):
            raise SessionError("https_required")
        return self._request(binding, "POST", "display/owner/" + action, payload, display_owner=True, timeout=timeout)

    def vibecast_owner(self, binding, action, session_id, share_id, *, timeout=None, **change):
        if binding.ha_url.startswith("http://"):
            raise SessionError("https_required")
        if not isinstance(share_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{43}", share_id) is None:
            raise SessionError("invalid")
        if action == "configure":
            policy = change.get("policy")
            if (not isinstance(policy, dict) or set(policy) != {"information", "requests", "max_pending", "screen_focus"}
                    or type(policy["information"]) is not bool or policy["screen_focus"] is not False
                    or policy["requests"] != ("auto_queue" if policy["information"] else "disabled")
                    or type(policy["max_pending"]) is not int or not 1 <= policy["max_pending"] <= 10):
                raise SessionError("invalid")
        elif action == "presentation":
            dynamics = change.get("dynamics", 0)
            if change.get("mode") not in ("flow", "vibescape") or type(dynamics) not in (int, float) or not 0 <= dynamics <= 1:
                raise SessionError("invalid")
        elif action != "context":
            raise SessionError("invalid")
        return self._request(binding, "POST", "participation/owner/" + action,
                             {"session_id": identifier(session_id), "share_id": share_id, **change},
                             display_owner=True, timeout=timeout)

    def capabilities(self, binding, *, isolated=False):
        return self._request(binding, "GET", "capabilities", isolated=isolated)

    def music_canvas(self, binding, action, payload):
        fields = CANVAS_FIELDS.get(action)
        if action == "preview" and "preview_revision" in payload:
            fields = fields | {"preview_revision"}
        elif action == "preview" and "last_confirmed_preview_revision" in payload:
            fields = fields | {"last_confirmed_preview_revision"}
        if fields is None or set(payload) != fields or binding.private_session:
            raise SessionError("invalid")
        return self._request(
            binding, "POST", "music_canvas/" + action, {"contract_version": 1, **payload},
            isolated=True, canvas=True, timeout=(5, 25) if action in {"setup", "forget", "preview"} else None,
        )

    def moments_context(self, binding):
        return self._request(binding, "POST", "transport/context", {}, isolated=True, hybrid_moments=True)

    def moments_read(self, binding, session_id, operation_id=None):
        payload = {"contract_version": 1, "session_id": identifier(session_id)}
        operation = "ask_dj/moments"
        if operation_id is not None:
            operation += "/status"
            payload["operation_id"] = deletion_operation(operation_id)
        return self._request(binding, "POST", "transport/read", {"operation": operation, "payload": payload},
                             isolated=True, hybrid_moments=True)

    def moments_action(self, binding, session_id, epoch, operation_id, *, selection=None, cancel_id=None):
        payload = {"contract_version": 1, "session_id": identifier(session_id)}
        if selection is not None:
            operation = "ask_dj/moments/request"
            payload.update(type_id=identifier(selection["type_id"]), subject_ref=identifier(selection["subject_ref"]))
        else:
            operation = "ask_dj/moments/cancel"
            payload["request_operation_id"] = deletion_operation(cancel_id)
        return self._request(binding, "POST", "transport/operation", {
            "operation_epoch": identifier(epoch), "operation_id": deletion_operation(operation_id),
            "operation": operation, "payload": payload,
        }, timeout=(8, 15), isolated=True, hybrid_moments=True)

    def track_insight_capabilities(self, binding):
        return self._request(binding, "GET", "capabilities", isolated=True, optional_capabilities=True)

    def moment_track_insight(self, binding, reference, *, mood=None):
        """Read one existing Moment via the private owner route without playback fallback."""
        if not moment_insight_reference(reference):
            raise SessionError("invalid")
        if not binding.profile_id or binding.profile_id != binding.resolved_profile_id:
            raise SessionError("denied")
        payload = {
            "track_insight_target": dict(reference),
            "locale": locale_for_language(binding.language),
            "include_visual_profile": True,
        }
        if isinstance(mood, str) and mood in MOOD_VALUES:
            payload["mood"] = MOOD_VALUES[mood]
        data = self._request(binding, "POST", TRACK_INSIGHT, payload,
                             timeout=max(self.timeout, 10.0), isolated=True)
        subject = data.get("subject")
        if (not isinstance(subject, dict) or subject.get("mode") != "explicit"
                or not moment_insight_reference(subject.get("reference")) or subject["reference"] != reference):
            raise SessionError("invalid")
        lifetime = subject.get("expires_in")
        media = subject.get("media_identity")
        if (type(lifetime) not in (int, float) or not 0 < lifetime <= 600
                or not isinstance(media, str) or re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", media) is None):
            raise SessionError("invalid")
        track = data.get("track")
        if not isinstance(track, dict) or track.get("media_identity") != media or track.get("uri") != media:
            raise SessionError("invalid")
        return data

    def ask_dj_help(self, binding, surface, session_id=None) -> HelpObservation:
        try:
            request = HelpRequest(surface, binding.language, session_id)
        except (ValueError, TypeError):
            raise SessionError("invalid") from None
        return self._request(binding, "GET", HELP_ROUTE, isolated=True, help_request=request)

    def active(self, binding, *, isolated=False, scope_current=None):
        return self._request(binding, "GET", "session/active", isolated=isolated, scope_current=scope_current)

    def forecast(self, binding, session_id):
        sid = identifier(session_id)
        if binding.private_session or not binding.profile_id or binding.profile_id != binding.resolved_profile_id:
            raise SessionError("denied")
        if len(sid) > 128 or sid != sid.strip() or "\x7f" in sid:
            raise SessionError("invalid")
        result = self._request(binding, "GET", FORECAST_READ + "/" + quote(sid, safe=""),
                               {"contract_version": 1, "session_id": sid}, isolated=True)
        forecast = result.get("forecast")
        if (result.get("success") is not True or type(result.get("contract_version")) is not int
                or result["contract_version"] != 1 or result.get("session_id") != sid
                or not isinstance(forecast, dict) or forecast.get("session_id") != sid):
            raise SessionError("invalid")
        return forecast

    def start(self, binding, mood: str):
        if not isinstance(mood, str) or mood not in MOODS:
            raise SessionError("invalid")
        return self._request(binding, "POST", "session/start", {
            "mood": mood, "language": locale_for_language(binding.language), "for_you_manual": True})

    def prepare_artwork(self, binding, session_id: str, moment_id: str):
        sid, mid = identifier(session_id), identifier(moment_id)
        if len(sid) > 128 or len(mid) > 128:
            raise SessionError("invalid")
        return self._request(binding, "POST", "session/media/prepare", {
            "contract_version": 1, "session_id": sid, "targets": [{"moment_id": mid}]}, timeout=24.0)

    def prepare_retained_artwork(self, binding, session_id, entry_id):
        if not private_binding_allowed(binding) or any(
                not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is None
                for value in (session_id, entry_id)):
            raise SessionError("invalid")
        return self._request(binding, "POST", "session/media/prepare", {
            "contract_version": 1, "session_id": session_id, "targets": [{"entry_id": entry_id}],
        }, isolated=True, timeout=(5, 22))

    def prepare_saved_impression_photo(self, binding, session_id, entry_id, photo_id):
        if not private_binding_allowed(binding) or any(
                not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is None
                for value in (session_id, entry_id, photo_id)):
            raise SessionError("invalid")
        return self._request(binding, "POST", "session/media/prepare", {
            "contract_version": 3, "session_id": session_id, "targets": [{"entry_id": entry_id, "photo_id": photo_id}],
        }, isolated=True, timeout=(5, 22))

    def playback_status(self, binding, *, timeout=None):
        return self._request(binding, "POST", "command", {
            "command": "status", "request_source": "device_command", "app_version": PROTOCOL_VERSION},
            isolated=True, timeout=timeout)

    def playback_command(self, binding, command: str, *, scope_current=None):
        if not isinstance(command, str) or command not in {"play", "pause", "previous", "next", "save_current_track"}:
            raise SessionError("invalid")
        return self._request(binding, "POST", "command", {
            "command": command, "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True, scope_current=scope_current)

    def playback_adjustment(self, binding, command: str, value: int | bool | str, *, scope_current=None):
        if not (
            command == "seek_relative" and type(value) is int and value in (-15000, 15000)
            or command == "set_shuffle" and type(value) is bool
            or command == "set_repeat" and isinstance(value, str) and value in ("off", "context", "track")
        ):
            raise SessionError("invalid")
        return self._request(binding, "POST", "command", {
            "command": command, "value": value,
            "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True, scope_current=scope_current)

    def playback_seek_offset(self, binding, milliseconds: int, *, scope_current=None):
        if type(milliseconds) is not int or milliseconds == 0:
            raise SessionError("invalid")
        return self._request(binding, "POST", "command", {
            "command": "seek_relative", "value": milliseconds,
            "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True, scope_current=scope_current)

    def playback_volume(self, binding, value: int, backend: str, *, scope_current=None):
        wire_value = playback_volume_value(value, backend)
        return self._request(binding, "POST", "command", {
            "command": "set_volume", "value": wire_value,
            "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True, scope_current=scope_current)

    def playback_favorite(self, binding, value: bool, *, scope_current=None):
        if type(value) is not bool:
            raise SessionError("invalid")
        return self._request(binding, "POST", "command", {
            "command": "set_current_track_favorite", "value": value,
            "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True, scope_current=scope_current)

    def playback_outputs(self, binding):
        return self._request(binding, "POST", "command", {
            "command": "devices", "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True)

    def playback_output(self, binding, target: str, play: bool):
        if (not isinstance(target, str) or not 1 <= len(target) <= 512 or target != target.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in target) or type(play) is not bool):
            raise SessionError("invalid")
        return self._request(binding, "POST", "command", {
            "command": "set_output", "value": target, "play": play,
            "request_source": "device_command", "app_version": PROTOCOL_VERSION}, isolated=True)

    def delete_history(self, binding, session_id: str, expected_revision: str,
                       operation_id: str, *, confirmed: bool):
        """One explicit archive mutation; no retries or optimistic projection.

        The caller must bind a fresh detail read and confirmation to its original
        epoch and UUIDv7 lifetime. This adapter cannot create/renew consent.
        List SQL revisions are deliberately rejected, never converted to CAS.
        """
        sid = deletion_identifier(session_id, 200)
        revision = deletion_identifier(expected_revision, 4096)
        op = deletion_operation(operation_id)
        if (confirmed is not True or not binding.resolved_profile_id
                or binding.profile_id != binding.resolved_profile_id):
            raise SessionError("invalid")
        data = self._request(binding, "POST", "session/history/delete", {
            "session_id": sid, "expected_revision": revision,
            "operation_id": op, "confirmed": True, "history_contract_version": 2}, archive_delete=True)
        if (type(data.get("schema_version")) is not int or data["schema_version"] != 1
                or data.get("operation_id") != op or data.get("owner_profile_id") != binding.resolved_profile_id
                or data.get("deleted_session_id") != sid or data.get("deleted") is not True):
            raise SessionError("uncertain")
        return {"operation_id": op, "owner_profile_id": binding.resolved_profile_id,
                "deleted_session_id": sid, "deleted": True}

    def history_delete_snapshot(self, binding):
        if not binding.profile_id or binding.profile_id != binding.resolved_profile_id:
            raise SessionError("invalid")
        return self._request(binding, "GET", "session/history/delete_snapshot",
                             {"history_contract_version": 2}, archive_delete=True)

    def delete_all_history(self, binding, snapshot_id, operation_id, target_count, *, confirmed):
        token = deletion_identifier(snapshot_id, 200)
        op = deletion_operation(operation_id)
        if (confirmed is not True or type(target_count) is not int or target_count <= 0
                or not binding.profile_id or binding.profile_id != binding.resolved_profile_id):
            raise SessionError("invalid")
        data = self._request(binding, "POST", "session/history/delete_all", {
            "snapshot_id": token, "operation_id": op, "confirmed": True,
            "history_contract_version": 2}, archive_delete=True)
        if (type(data.get("schema_version")) is not int or data["schema_version"] != 1
                or data.get("operation_id") != op or data.get("owner_profile_id") != binding.resolved_profile_id
                or data.get("snapshot_id") != token or data.get("deleted") is not True
                or type(data.get("deleted_session_count")) is not int
                or data["deleted_session_count"] != target_count):
            raise SessionError("uncertain")
        return {"operation_id": op, "owner_profile_id": binding.resolved_profile_id,
                "snapshot_id": token, "deleted": True, "deleted_session_count": target_count}

    def history_delete_status(self, binding, operation, operation_id, body, *, target_count=None):
        """Read only the ORIGINAL archive body/ID; never claim a new send ticket."""
        op = deletion_operation(operation_id)
        if (not binding.profile_id or binding.profile_id != binding.resolved_profile_id
                or not isinstance(body, dict) or not isinstance(operation, str) or operation not in {"single", "all"}
                or set(body) != ({"session_id", "expected_revision"} if operation == "single" else {"snapshot_id"})):
            raise SessionError("invalid")
        for key, value in body.items():
            deletion_identifier(value, 4096 if key == "expected_revision" else 200)
        if operation == "all" and (type(target_count) is not int or target_count <= 0):
            raise SessionError("invalid")
        digest = sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        data = self._request(binding, "GET", "session/history/delete/status", {
            "contract_version": 1, "operation_id": op, "operation": operation, **body}, archive_delete=True)
        state = data.get("state")
        if (type(data.get("schema_version")) is not int or data["schema_version"] != 1
                or data.get("owner_profile_id") != binding.resolved_profile_id or data.get("operation_id") != op
                or data.get("operation") != operation or data.get("request_digest") != digest
                or any(data.get(key) != value for key, value in body.items())
                or not isinstance(state, str) or state not in {"unknown", "pending", "completed", "expired_unknown"}
                or data.get("definitive") is not (state == "completed")):
            raise SessionError("uncertain")
        receipt = data.get("receipt")
        if state == "completed":
            if (not isinstance(receipt, dict) or receipt.get("success") is not True
                    or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1
                    or receipt.get("owner_profile_id") != binding.resolved_profile_id
                    or receipt.get("operation_id") != op or receipt.get("deleted") is not True
                    or (operation == "single" and receipt.get("deleted_session_id") != body["session_id"])
                    or (operation == "all" and (receipt.get("snapshot_id") != body["snapshot_id"]
                        or type(receipt.get("deleted_session_count")) is not int
                        or receipt["deleted_session_count"] != target_count))):
                raise SessionError("uncertain")
        elif receipt is not None:
            raise SessionError("uncertain")
        return {"state": state, "definitive": state == "completed"}

    def end(self, binding, session_id: str):
        return self._request(binding, "POST", "session/end", {"session_id": identifier(session_id)})

    def broadcast(self, binding, session_id: str):
        return self._request(binding, "GET", "session/broadcast/snapshot", {"session_id": identifier(session_id)})

    def history(self, binding, *, cursor: str = "", limit: int = 20):
        return self._request(binding, "GET", "session/history", self._page(cursor, limit))

    def timeline(self, binding, session_id: str, *, cursor: str = "", limit: int = 20,
                 window: str | None = "tail", anchor_entry_id: str = "", isolated=False, scope_current=None):
        if window not in {None, "tail", "anchor"} or (cursor and window is not None):
            raise SessionError("invalid")
        page = self._page(cursor, limit)
        if window is not None:
            page["window"] = window
        if window == "anchor":
            page["anchor_entry_id"] = identifier(anchor_entry_id)
        route = "session/history/" + quote(identifier(session_id), safe="")
        if scope_current is not None:
            return self._request(binding, "GET", route, page, isolated=isolated, scope_current=scope_current)
        return self._request(binding, "GET", route, page, isolated=isolated)

    def timeline_before(self, binding, session_id: str, *, anchor_entry_id: str, revision: str,
                        limit: int = 20, cursor: str = "", scope_current=None):
        return self._timeline_direction(binding, session_id, "before", anchor_entry_id, revision,
                                        limit, cursor, scope_current)

    def timeline_after(self, binding, session_id: str, *, anchor_entry_id: str, revision: str,
                       limit: int = 20, cursor: str = "", scope_current=None):
        return self._timeline_direction(binding, session_id, "after", anchor_entry_id, revision,
                                        limit, cursor, scope_current)

    def _timeline_direction(self, binding, session_id, window, anchor_entry_id, revision,
                            limit, cursor, scope_current):
        anchor = identifier(anchor_entry_id)
        if (len(anchor) > 256 or not isinstance(revision, str) or not 1 <= len(revision) <= 1024
                or any(ord(char) < 32 for char in revision)
                or not isinstance(cursor, str) or len(cursor) > 4096):
            raise SessionError("invalid")
        page = self._page(cursor, limit)
        page.update(window=window, anchor_entry_id=anchor, revision=revision)
        return self._request(binding, "GET", "session/history/" + quote(identifier(session_id), safe=""), page,
                             scope_current=scope_current)

    def search(self, binding, session_id: str, query: str, *, cursor: str = "", limit: int = 20):
        if not isinstance(query, str):
            raise SessionError("invalid")
        query = query.strip()
        if not 1 <= len(query) <= 200:
            raise SessionError("invalid")
        route = "session/history/" + quote(identifier(session_id), safe="") + "/search"
        return self._request(binding, "GET", route, {**self._page(cursor, limit), "q": query})

    def standalone_history(self, binding, owner: str):
        result = self._request(binding, "GET", "ask_dj/history", {
            "conversation_scope": "profile", "profile_id": identifier(owner),
        }, isolated=True)
        if result.get("owner_profile_id") != owner or result.get("history_scope") != "profile":
            raise SessionError("context_changed")
        return result

    def standalone_question(self, binding, text: str, message_id: str, owner: str, *,
                            selected_entry=None, active_session_id=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise SessionError("invalid")
        contextual = selected_entry is not None or active_session_id is not None
        context = {"session_id": active_session_id} if contextual else {}
        context_ids = [message_id]
        if active_session_id is not None:
            context_ids.append(active_session_id)
        if selected_entry is not None:
            if not isinstance(selected_entry, dict) or set(selected_entry) != {"session_id", "entry_id"}:
                raise SessionError("invalid")
            context_ids.extend(selected_entry.values())
            context["selected_entry"] = dict(selected_entry)
        if contextual and any(len(identifier(value)) > 128 or value != value.strip() for value in context_ids):
            raise SessionError("invalid")
        result = self._request(binding, "POST", "ask_dj/message", {
            "text": text.strip(), "client_message_id": identifier(message_id),
            "conversation_context": context, "conversation_scope": "profile", "profile_id": identifier(owner),
            "language": locale_for_language(binding.language), "audio_response": "never",
        }, timeout=(8, 120), isolated=True)
        if result.get("owner_profile_id") != owner or result.get("client_message_id") != message_id:
            raise SessionError("uncertain")
        conversation = result.get("conversation")
        private = isinstance(conversation, dict) and conversation.get("history_scope") == "private_ephemeral"
        if contextual or private:
            # Core can detach a selected entry when the question names an independent topic.
            expected_contexts = (context, {"session_id": active_session_id}) if contextual else (context,)
            if (result.get("success") is not True or not isinstance(conversation, dict)
                    or type(conversation.get("schema_version")) is not int or conversation["schema_version"] != 1
                    or conversation.get("input_type") != "text"
                    or (not private and conversation.get("history_scope") != "profile")
                    or conversation.get("context") not in expected_contexts):
                raise SessionError("uncertain")
            entries = conversation.get("entry_ids")
            if private and (result.get("history_persisted") is not False
                            or "history_revision" in result or "clear_revision" in result):
                raise SessionError("uncertain")
            expected_entries = 2 if active_session_id is not None and not private else 0
            if not isinstance(entries, list) or len(entries) != expected_entries:
                raise SessionError("uncertain")
            try:
                identifier(conversation.get("turn_id"))
                if len(set(map(identifier, entries))) != len(entries):
                    raise SessionError("uncertain")
            except SessionError:
                raise SessionError("uncertain") from None
        return result

    def question(self, binding, request):
        body = request["text"].strip() if isinstance(request.get("text"), str) else ""
        if not body or len(body) > 4000:
            raise SessionError("invalid")
        context = {"session_id": identifier(request["session_id"])}
        selected = request.get("selected") or {}
        if selected:
            kind = selected.get("kind")
            if kind not in {"selected_entry", "selected_moment"}:
                raise SessionError("invalid")
            key = "entry_id" if kind == "selected_entry" else "moment_id"
            context[kind] = {"session_id": identifier(selected["session_id"]), key: identifier(selected[key])}
        values = [request["client_message_id"], context["session_id"]]
        if selected:
            values.extend(context[selected["kind"]].values())
        if any(len(identifier(value)) > 128 or value != value.strip() for value in values):
            raise SessionError("invalid")
        return self._request(binding, "POST", "ask_dj/message", {
            "text": body, "client_message_id": request["client_message_id"],
            "conversation_context": context, "conversation_scope": "profile",
            "language": locale_for_language(binding.language), "audio_response": "never"}, timeout=(8, 120))

    def open_for_you(self, binding, session_id, message_id, *, scope_current):
        if not private_binding_allowed(binding):
            raise SessionError("denied")
        return self._request(binding, "POST", "ask_dj/message", {
            "for_you_action": "open", "text": "", "client_message_id": identifier(message_id),
            "conversation_context": {"session_id": identifier(session_id)}, "conversation_scope": "profile",
            "language": locale_for_language(binding.language), "audio_response": "never",
        }, timeout=(8, 120), scope_current=scope_current)

    def for_you_action(self, binding, *, context, operation, result_id="", action_id="",
                       text="", message_id="", scope_current):
        if not private_binding_allowed(binding) or set(context) != {"session_id", "thread_id"}:
            raise SessionError("denied")
        context = {key: identifier(value) for key, value in context.items()}
        if any(len(value) > 256 or value != value.strip() for value in context.values()):
            raise SessionError("invalid")
        payload = {"conversation_context": context, "conversation_scope": "profile",
                   "language": locale_for_language(binding.language), "audio_response": "never"}
        if operation in ("select", "dismiss"):
            payload["choice_action"] = {
                "operation": operation, "result_set_id": identifier(result_id),
                "action_id": identifier(action_id) if operation == "select" else "",
            }
        elif operation != "refresh":
            raise SessionError("invalid")
        if operation != "dismiss":
            if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 720:
                raise SessionError("invalid")
            payload.update(text=text, client_message_id=identifier(message_id))
        return self._request(binding, "POST", "ask_dj/message", payload,
                             timeout=(8, 120), scope_current=scope_current)

    def play_reply_choice(self, binding, session_id, message_id, result_id, action_id):
        context = {} if session_id is None else {"session_id": identifier(session_id)}
        return self._request(binding, "POST", "ask_dj/message", {
            "text": "Play", "client_message_id": identifier(message_id),
            "conversation_context": context,
            "conversation_scope": "profile", "language": locale_for_language(binding.language),
            "audio_response": "never", "choice_action": {
                "result_set_id": identifier(result_id), "action_id": identifier(action_id), "operation": "play",
            },
        }, timeout=(8, 120))

    def open_entry(self, binding, session_id: str, entry_id: str):
        return self._request(binding, "POST", "session/history/open", {
            "history_contract_version": 2,
            "action": {"kind": "open_session", "session_id": identifier(session_id),
                       "entry_id": identifier(entry_id), "navigation_only": True}})

    @staticmethod
    def _page(cursor, limit):
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise SessionError("invalid")
        page = {"limit": limit, "history_contract_version": 2}
        if cursor:
            if not isinstance(cursor, str) or len(cursor) > 8192 or any(ord(c) < 32 for c in cursor):
                raise SessionError("invalid")
            page["cursor"] = cursor
        return page


def private_binding_allowed(binding):
    return (not binding.private_session and bool(binding.profile_id)
        and binding.profile_id == binding.resolved_profile_id
        and (binding.private_authorized or (binding.profile_type == "personal"
            and binding.privacy_mode == "private")))


def private_scope_allowed(owner):
    cfg = owner.backend.cfg
    if cfg.private_session:
        return False
    if getattr(owner, "_bootstrap_binding", None) is not None:
        return owner._bootstrap_current() and owner._bootstrap_private
    return (bool(session_profile_id(cfg)) and cfg.active_profile_type == "personal"
        and cfg.active_profile_privacy_mode == "private")
