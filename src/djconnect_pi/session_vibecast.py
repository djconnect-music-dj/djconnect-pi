"""Owner-side controls for the released VibeCast B v1 display contract."""

import math
import re
import time
from dataclasses import dataclass, field, replace
from threading import Lock

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from .config import CLIENT_TYPE
from .i18n import format_duration_minutes, normalize_language
from .session_transport import SessionError

CODE = re.compile(r"[0-9]{6}")
OPAQUE = re.compile(r"[A-Za-z0-9_-]{43}")
SHARE_SECONDS = 4 * 60 * 60
# Bound the readback to the iPad's observation interval as well as the share deadline.
DISPLAY_STATUS_SECONDS = 3
REMOTE_ACTIONS = ("remote_party", "remote_mode", "remote_dynamics")
DISPLAY_PATH = "/djconnect/vibecast/display"
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DISPLAY_URL = re.compile(rf"https://((?:{HOST_LABEL}\.)+[a-z]{{2,63}}){DISPLAY_PATH}")
RESERVED_SUFFIXES = {"local", "localhost", "internal", "invalid", "test", "example", "lan", "home", "onion", "arpa"}


@dataclass(frozen=True)
class DisplayObservation:
    revision: int
    active: bool
    deadline: float
    stop_target: tuple[str, str, int] | None
    slot: str | None = None


@dataclass(frozen=True)
class VibeCastRemote:
    mode: str
    dynamics: float
    information: bool
    requests: str
    max_pending: int


@dataclass(frozen=True)
class DisplayContext:
    entry_url: str
    issuer_epoch: str
    share: tuple[str, int] | None
    share_deadline: float = field(default=math.inf, compare=False)
    display_receipt: tuple[str, float] | None = field(default=None, compare=False)
    live_observation: DisplayObservation | None = field(default=None, compare=False)
    advertises_live_status: bool = field(default=False, compare=False)
    advertises_remote: bool = field(default=False, compare=False)
    remote: VibeCastRemote | None = field(default=None, compare=False)

    def can_disconnect(self):
        return self.display_receipt is not None and time.monotonic() < self.display_receipt[1]

    def screen_stop_target(self):
        observation = self.live_observation
        return observation.stop_target if observation and time.monotonic() < observation.deadline else None

    def can_select_screen(self):
        if not self.advertises_live_status:
            return True
        observation = self.live_observation
        return bool(observation and observation.slot == "available" and time.monotonic() < observation.deadline)


def display_entry_url(data):
    value = data.get("display_entry_url")
    match = DISPLAY_URL.fullmatch(value) if isinstance(value, str) and len(value) <= 2048 else None
    if match is None:
        raise SessionError("invalid")
    host = match[1]
    labels = host.split(".")
    if len(host) > 253 or labels[-1] in RESERVED_SUFFIXES or any(label.startswith("xn--") for label in labels):
        raise SessionError("invalid")
    return value


def supported(capabilities):
    broadcast = capabilities.get("session_broadcast") if isinstance(capabilities, dict) else None
    cap = broadcast.get("paired_display_admission") if isinstance(broadcast, dict) else None
    if not isinstance(cap, dict):
        return False
    clients = cap.get("owner_client_types")
    return (
        cap.get("supported") is True and type(cap.get("version")) is int and cap["version"] == 1
        and cap.get("owner_authentication") == "paired_device_bearer"
        and cap.get("owner_context_path") == "/api/djconnect/v1/display/owner/context"
        and cap.get("entry_path") == DISPLAY_PATH
        and isinstance(clients, list) and CLIENT_TYPE in clients
    )


def opaque(data, field):
    value = data.get(field)
    if not isinstance(value, str) or OPAQUE.fullmatch(value) is None:
        raise SessionError("invalid")
    return value


def generation(data):
    value = data.get("share_generation")
    if type(value) is not int or not 1 <= value <= 2**53 - 1:
        raise SessionError("invalid")
    return value


def duration(data, field, maximum):
    value = data.get(field)
    if type(value) not in (int, float) or not 0 < value <= maximum or not math.isfinite(value):
        raise SessionError("invalid")
    return value


def live_display_observation(data, share, deadline):
    """Project only the external display observation for the current share."""
    status = data.get("live_display_status")
    if not isinstance(status, dict) or type(status.get("version")) is not int or status["version"] != 1:
        return None
    revision, displays = status.get("observation_revision"), status.get("displays")
    if type(revision) is not int or not 1 <= revision <= 2**53 - 1 or not isinstance(displays, list) or len(displays) > 64:
        return None

    def identity(row, minimum=1):
        if not isinstance(row, dict):
            raise SessionError("invalid")
        connection = row.get("connection_generation")
        if type(connection) is not int or not minimum <= connection <= 2**53 - 1:
            raise SessionError("invalid")
        return (opaque(row, "display_id"), opaque(row, "share_id"), connection)

    try:
        identities = [identity(row) for row in displays]
        if identities and (not share or any(row[1] != share[0] for row in identities)
                           or len({row[0] for row in identities}) != len(identities)):
            return None
        slot = status.get("screen_slot")
        state = None
        stop_target = identities[0] if len(identities) == 1 else None
        if slot is not None:
            if not isinstance(slot, dict) or type(slot.get("version")) is not int or slot["version"] != 1:
                return None
            state, display = slot.get("state"), slot.get("display")
            if state == "live":
                if identities != [identity(display)]:
                    return None
            elif state == "reserved":
                stop_target = identity(display, minimum=0)
                if identities or not share or stop_target[1] != share[0]:
                    return None
            elif state not in ("available", "unavailable") or display is not None or identities:
                return None
    except SessionError:
        return None
    return DisplayObservation(revision, bool(identities), deadline, stop_target, state)


def display_owner_context(data, session_id, requested):
    if (data.get("success") is not True or type(data.get("contract_version")) is not int or data["contract_version"] != 1
            or data.get("session_id") != session_id or data.get("route_trust") != "paired_owner_response"):
        raise SessionError("context_changed")
    share = None
    deadline = math.inf
    if "share_id" in data:
        share = (opaque(data, "share_id"), generation(data))
        deadline = requested + duration(data, "expires_in", 28800)
    observation = live_display_observation(data, share, min(deadline, requested + DISPLAY_STATUS_SECONDS))
    view = data.get("view")
    advertises_remote = bool(share and type(data.get("live")) is bool and isinstance(view, dict)
                             and view.get("mode") in ("flow", "vibescape"))
    return DisplayContext(display_entry_url(data), opaque(data, "issuer_epoch"), share, deadline,
                          live_observation=observation, advertises_live_status="live_display_status" in data,
                          advertises_remote=advertises_remote)


def vibecast_remote(data):
    policy, view = data.get("policy"), data.get("view")
    if (data.get("success") is not True or type(data.get("contract_version")) is not int
            or data["contract_version"] != 1 or not isinstance(policy, dict) or not isinstance(view, dict)):
        raise SessionError("invalid")
    mode, dynamics = view.get("mode"), view.get("dynamics")
    information, requests, max_pending = policy.get("information"), policy.get("requests"), policy.get("max_pending")
    if (mode not in ("flow", "vibescape") or type(dynamics) not in (int, float) or not 0 <= dynamics <= 1
            or type(information) is not bool or type(policy.get("screen_focus")) is not bool
            or requests not in ("disabled", "review", "auto_queue")
            or type(max_pending) is not int or not 1 <= max_pending <= 10):
        raise SessionError("invalid")
    return VibeCastRemote(mode, float(dynamics), information, requests, max_pending)


class VibeCastSender(QObject):
    ready = Signal(object)
    status_ready = Signal(object)
    visit_ready = Signal(object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.visible = False
        self.running = False
        self.status = ""
        self.remote_notice = ""
        self.epoch = 0
        self.scope = None
        self.context = None
        self._manual_code_context = None
        self.claim = None
        self.visit_scope = None
        self.visit_context = None
        self.visit_running = False
        self.visit_writing = False
        self.visit_pending_dynamics = None
        self.observed_dynamics = None
        self._display_status_scope = None
        self._display_status_revision = None
        self._active_display_until = 0
        self._status_epoch = 0
        self._status_running = False
        self._refresh_after_disconnect = False
        self._status_last_started = -math.inf
        self.closed = False
        self._lock = Lock()
        self.ready.connect(self.finish)
        self.visit_ready.connect(self.finish_visit)
        self.status_ready.connect(self.finish_status)
        self._claim_timer = QTimer(self)
        self._claim_timer.setSingleShot(True)
        self._claim_timer.timeout.connect(self.expire_claim)
        self._receipt_timer = QTimer(self)
        self._receipt_timer.setSingleShot(True)
        self._receipt_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._receipt_timer.timeout.connect(self.owner.changed.emit)
        self._display_status_timer = QTimer(self)
        self._display_status_timer.setSingleShot(True)
        self._display_status_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._display_status_timer.timeout.connect(self.owner.changed.emit)
        self._dialog_status_timer = QTimer(self, singleShot=True)
        self._dialog_status_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._dialog_status_timer.timeout.connect(self.refresh_dialog_status)
        self._share_timer = QTimer(self, singleShot=True)
        self._share_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._share_timer.timeout.connect(self.refresh_share_countdown)

    def basis(self):
        owner = self.owner
        cfg = owner.backend.cfg
        session_id = owner._session.get("session_id")
        if (self.closed or not owner._foreground or owner.backend.demoMode
                or owner._session.get("runtime_state") != "active" or not session_id or owner.lifecycleBusy
                or cfg.private_session or not supported(owner._caps)
                or (owner._bootstrap_binding is not None
                    and not (owner._bootstrap_current() and owner._bootstrap_private))):
            return None
        try:
            binding = owner.transport.binding()
        except SessionError:
            return None
        if not binding.profile_id or binding.profile_id != binding.resolved_profile_id:
            return None
        return (binding, session_id, owner._owner_epoch, owner._view_epoch,
                getattr(cfg, "music_backend", ""), getattr(cfg, "music_backend_revision", 0))

    def sync(self):
        basis = self.basis()
        if self.observed_dynamics is not None and self.observed_dynamics[0] != basis:
            self.observed_dynamics = None
        if self.visit_scope is not None and self.visit_scope[0] != basis:
            self.clear_visit()
        if self.visible and self.scope != basis:
            self.hide()
        if self._display_status_scope != basis:
            self._display_status_scope = basis
            self._display_status_revision = None
            self._status_last_started = -math.inf
            self.clear_toolbar()
        elif self.owner._connection_offline or not self.owner._view_active:
            self.clear_toolbar()
        if self.owner._connection_offline:
            self._manual_code_context = None

    def snapshot(self):
        basis = self.basis()
        current = self.visible and self.scope == basis
        display_active = (basis is not None and self._display_status_scope == basis and self.owner._view_active
                          and not self.running and not self.owner._connection_offline
                          and time.monotonic() < self._active_display_until)
        observation = self.context.live_observation if self.context else None
        revision = self.observed_revision(self.context)
        screen_status_unknown = bool(current and self.context and self.context.advertises_live_status
            and (observation is None or observation.slot is None or observation.revision != revision
                 or time.monotonic() >= observation.deadline))
        can_stop_screen = bool(current and not self.running and self.owner._view_active and not self.owner._connection_offline
                               and observation and self.context.screen_stop_target()
                               and (display_active or observation.slot == "reserved")
                               and revision == observation.revision)
        can_select = bool(current and self.context and self.context.can_select_screen()
                          and (observation.revision == revision if observation else revision is None)
                          and (self.status != "sharing" or self.context.advertises_live_status))
        remaining = self.share_seconds_left() if current else 0
        expired_share = bool(current and self.context and self.context.share and remaining <= 0)
        status = "stopped" if expired_share and self.status in ("active", "sharing", "display_stopped") else self.status
        remote = self.context.remote if remaining > 0 else None
        # The local editor is not permission to resolve the code. A 3s
        # observation can expire between two ordinary 3s reads; do not throw
        # away a draft that was opened for the still-current owner context.
        can_enter_code = bool(current and self.context and not self.owner._connection_offline
                              and not expired_share and self.remote_notice != "share_changed"
                              and (can_select or self._manual_code_context == self.context))
        return {
            "available": basis is not None,
            "open": current,
            "busy": self.running,
            "status": status if current else "",
            "has_display": current and self.context is not None and self.context.can_disconnect(),
            "has_share": remaining > 0,
            "share_remaining": (format_duration_minutes(self.owner.backend.cfg.language, int(remaining // 60))
                                if remaining > 0 else ""),
            "display_active": display_active,
            "screen_status_unknown": screen_status_unknown,
            "remote": {"party": remote.information, "mode": remote.mode, "dynamics": remote.dynamics}
                if remote is not None else {},
            "remote_notice": self.remote_notice if current else "",
            "can_edit_remote": bool(remote is not None and not self.running and self.status != "confirm"
                                    and self.owner._view_active and not self.owner._connection_offline),
            "can_select_screen": can_select,
            "can_enter_code": can_enter_code,
            "can_stop_screen": can_stop_screen,
            "can_disconnect_display": can_stop_screen or bool(
                current and not self.owner._connection_offline and self.context
                and not self.context.advertises_live_status and revision is None and self.context.can_disconnect()),
        }

    def observed_revision(self, context):
        previous = self._display_status_revision
        return previous[1] if context and previous and previous[0] == context.issuer_epoch else None

    def share_seconds_left(self):
        if self.context is None or self.context.share is None:
            return 0
        return max(0, self.context.share_deadline - time.monotonic())

    def schedule_share_countdown(self):
        self._share_timer.stop()
        remaining = self.share_seconds_left()
        if remaining > 0:
            # Wake just beyond the next displayed minute boundary or the expiry.
            self._share_timer.start(math.ceil(remaining % 60 * 1000) + 1)

    def refresh_share_countdown(self):
        self.sync()
        self.schedule_share_countdown()
        self.owner.changed.emit()

    def open(self):
        scope = self.basis()
        if scope is None or self.running or self.visit_scope is not None:
            return False
        self.clear_toolbar()
        self.visible = True
        self.scope = scope
        return self.action("context")

    def expire_claim(self):
        self.claim = None
        self.status = "expired"
        self.owner.changed.emit()

    def hide(self):
        self._claim_timer.stop()
        self._receipt_timer.stop()
        self._dialog_status_timer.stop()
        self._share_timer.stop()
        self._refresh_after_disconnect = False
        self.clear_toolbar()
        self.epoch += 1
        self.visible = False
        self.scope = self.context = self.claim = None
        self._manual_code_context = None
        self.status = ""
        self.remote_notice = ""
        self.clear_visit()

    def clear_visit(self):
        self.visit_scope = None
        self.visit_context = None
        self.visit_running = False
        self.visit_writing = False
        self.visit_pending_dynamics = None

    def set_visit(self, active):
        if active == (self.visit_scope is not None):
            return
        self.clear_visit()
        scope = self.basis()
        if active and scope is not None and not self.visible and not self.running and not self.owner._connection_offline:
            self.visit_scope = (scope, object())
            self.run_visit("context")
        self.owner.changed.emit()

    def _visit_target(self):
        context = self.visit_context
        if (self.visit_scope is not None and self.visit_scope[0] == self.basis() and context is not None
                and not self.owner._connection_offline and time.monotonic() < context.share_deadline):
            return context
        return None

    def visit_dynamics(self):
        target = self._visit_target()
        return target.remote.dynamics if target is not None and not self.visit_writing else -1.0

    def commit_visit_dynamics(self, value):
        scope = self.basis()
        if (not 0 <= value <= 1 or scope is None or self.visit_scope is None
                or self.visit_scope[0] != scope or self.owner._connection_offline):
            return
        self.observed_dynamics = (scope, value)
        if self._visit_target() is None:
            return
        if self.visit_writing:
            self.visit_pending_dynamics = value
        elif not self.visit_running:
            self.run_visit("remote_dynamics", value)

    def run_visit(self, action, value=0.0):
        ticket = self.visit_scope
        scope, _ = ticket
        context = self.visit_context
        self.visit_running = True
        self.visit_writing = action == "remote_dynamics"

        def current():
            return self.visit_scope is ticket and self.basis() == scope and not self.owner._connection_offline

        def worker():
            result = None
            lost_share = False
            if current():
                try:
                    _, result = self.perform(action, value, context, None, scope, current, lambda _: None)
                except SessionError as exc:
                    lost_share = exc.category == "context_changed"
            with self._lock:
                if not self.closed:
                    self.visit_ready.emit((ticket, result, lost_share))

        self.owner.backend._session_executor.submit(worker)

    @Slot(object)
    def finish_visit(self, reply):
        ticket, result, lost_share = reply
        if self.visit_scope is ticket and self.basis() == ticket[0]:
            self.visit_running = False
            self.visit_writing = False
            pending = self.visit_pending_dynamics
            self.visit_pending_dynamics = None
            if self.owner._connection_offline:
                return
            if lost_share:
                self.visit_context = None
            elif result is not None:
                self.visit_context = result if result.remote is not None and result.remote.mode == "vibescape" else None
                target = self._visit_target()
                if target is not None and pending is not None and pending != target.remote.dynamics:
                    self.run_visit("remote_dynamics", pending)
                    return
            self.owner.changed.emit()

    def _clear_display_status(self):
        self._display_status_timer.stop()
        self._active_display_until = 0

    def clear_toolbar(self):
        self._status_epoch += 1
        self._clear_display_status()

    def _apply_display_status(self, context, *, show_active):
        if context is None or context.live_observation is None or self.owner._connection_offline:
            self._clear_display_status()
            return False
        observation = context.live_observation
        issuer = context.issuer_epoch
        previous = self.observed_revision(context)
        if previous is not None and observation.revision <= previous:
            return False
        self._clear_display_status()
        self._display_status_revision = (issuer, observation.revision)
        remaining = math.ceil((observation.deadline - time.monotonic()) * 1000)
        if remaining > 0:
            if show_active and observation.active:
                self._active_display_until = observation.deadline
            self._display_status_timer.start(remaining)
        return True

    def _sync_manual_code_context(self, accepted):
        context = self.context
        if self._manual_code_context != context:
            self._manual_code_context = None
        observation = context.live_observation if context else None
        if (accepted and observation and observation.slot is not None
                and time.monotonic() < observation.deadline):
            self._manual_code_context = context if observation.slot == "available" else None

    def _confirmed_dialog_context_switch(self, context):
        if context is None or context == self.context:
            return False
        observation = context.live_observation
        revision = self.observed_revision(context)
        # A conflicting but omitted, malformed, old or expired observation
        # must not retire an otherwise current draft. An authoritative newer
        # read can close the old dialog, but never silently adopt the new share.
        return bool(observation and observation.slot is not None and time.monotonic() < observation.deadline
                    and (revision is None or observation.revision > revision))

    def _status_scope(self, dialog):
        if self.visible != dialog or self.running or not self.owner._view_active or self.owner._connection_offline:
            return None
        scope = self.basis()
        if dialog and (scope != self.scope or self.context is None or not self.context.advertises_live_status):
            return None
        return scope if scope and scope[0].ha_url.startswith("https://") else None

    def refresh_toolbar(self):
        self._refresh_status(dialog=False)

    def refresh_dialog_status(self):
        self._refresh_status(dialog=True)
        if self.visible and self.context is not None and self.context.advertises_live_status:
            remaining = self._status_last_started + DISPLAY_STATUS_SECONDS - time.monotonic()
            delay = min(remaining, DISPLAY_STATUS_SECONDS) if remaining > 0 else DISPLAY_STATUS_SECONDS
            self._dialog_status_timer.start(math.ceil(delay * 1000))

    def observe_remote(self, context, binding, session_id, current):
        if not context.advertises_remote or time.monotonic() >= context.share_deadline or not current():
            return context
        try:
            remote = vibecast_remote(self.owner.transport.vibecast_owner(
                binding, "context", session_id, context.share[0], timeout=(1, 2)))
            if current() and time.monotonic() < context.share_deadline:
                return replace(context, remote=remote)
        except SessionError:
            pass
        return context

    def _refresh_status(self, *, dialog):
        self.sync()
        scope = self._status_scope(dialog)
        now = time.monotonic()
        after_disconnect = dialog and self._refresh_after_disconnect
        if (scope is None or self._status_running
                or (not after_disconnect and now - self._status_last_started < DISPLAY_STATUS_SECONDS)):
            return
        if after_disconnect:
            self._refresh_after_disconnect = False
        binding, session_id, *_ = scope
        epoch = self._status_epoch
        self._status_running = True
        self._status_last_started = now

        def current():
            return self._status_scope(dialog) == scope and self._status_epoch == epoch

        def worker():
            context = None
            requested = None
            denied = False
            if current():
                try:
                    requested = time.monotonic()
                    data = self.owner.transport.display_owner(binding, "context", {"session_id": session_id}, timeout=(1, 2))
                    context = display_owner_context(data, session_id, requested)
                    if dialog:
                        context = self.observe_remote(context, binding, session_id, current)
                except SessionError as exc:
                    denied = exc.category in {"denied", "https_required"}
            with self._lock:
                if not self.closed:
                    self.status_ready.emit((scope, epoch, dialog, requested, context, denied))

        self.owner.backend._session_executor.submit(worker)

    @Slot(object)
    def finish_status(self, reply):
        self._status_running = False
        scope, epoch, dialog, requested, context, denied = reply
        if self._status_scope(dialog) == scope and self._status_epoch == epoch:
            if dialog and (denied or self._confirmed_dialog_context_switch(context)):
                self.hide()
                self.owner.changed.emit()
                return
            remote_observed = context is not None and context.remote is not None
            if requested is not None:
                self._status_last_started = requested
            if dialog:
                # A passive read only updates the live observation of the admitted share.
                if context is None or context != self.context or context.live_observation is None:
                    context = None
                else:
                    live = context.live_observation
                    live = replace(live, deadline=min(live.deadline, self.context.share_deadline))
                    context = replace(self.context, live_observation=live,
                                      advertises_remote=context.advertises_remote,
                                      remote=context.remote or (self.context.remote if context.advertises_remote else None),
                                      share_deadline=min(context.share_deadline, self.context.share_deadline))
            if self._apply_display_status(context, show_active=True) and dialog:
                self.context = context
                self._sync_manual_code_context(accepted=True)
                if remote_observed and self.remote_notice == "uncertain":
                    self.remote_notice = ""
                self.schedule_share_countdown()
            self.owner.changed.emit()
        if self._refresh_after_disconnect:
            self.refresh_dialog_status()

    def shutdown(self):
        with self._lock:
            self.closed = True
        self.hide()

    def action(self, action, code=""):
        self.sync()
        if not self.visible or self.running or (action != "context" and self.owner._connection_offline):
            return False
        context, claim = self.context, self.claim
        remote_action = action in REMOTE_ACTIONS
        if remote_action and not self.snapshot()["can_edit_remote"]:
            return False
        if action in {"resolve", "approve"} and not self.snapshot()["can_select_screen"]:
            return False
        if action == "resolve" and CODE.fullmatch(code) is None:
            return False
        if action == "approve" and (self.status != "confirm" or claim is None or time.monotonic() >= claim[1]):
            return False
        if action == "revoke" and self.share_seconds_left() <= 0:
            return False
        if action == "disconnect":
            state = self.snapshot()
            if not state["can_disconnect_display"] or self.status == "confirm":
                return False
            if state["can_stop_screen"]:
                action = "disconnect_screen"
        self._claim_timer.stop()
        self.claim = None  # Approval consumes the local confirmation before dispatch.
        self._status_epoch += 1
        scope, epoch = self.scope, self.epoch
        observed = self.observed_dynamics
        host_dynamics = observed[1] if action == "remote_mode" and observed and observed[0] == scope else None
        self.running = True
        if remote_action:
            self.remote_notice = ""
        else:
            self.status = "loading"
        self.owner.changed.emit()

        def current():
            return (self.visible and self.epoch == epoch and self.basis() == scope
                    and (not remote_action or self.owner._view_active)
                    and (action == "context" or not self.owner._connection_offline))

        def worker():
            result, status = None, "failed"
            write_attempted = False
            stop_revision_floor = None

            def mark_write_attempt(revision_floor):
                nonlocal write_attempted, stop_revision_floor
                write_attempted = True
                stop_revision_floor = revision_floor

            try:
                if current():
                    status, result = self.perform(action, code, context, claim, scope, current,
                                                  mark_write_attempt, host_dynamics=host_dynamics)
            except SessionError as exc:
                if write_attempted:
                    status = "uncertain"
                elif remote_action and exc.category == "context_changed":
                    status = "share_changed"
                elif exc.category == "https_required":
                    status = "https_required"
            with self._lock:
                if not self.closed:
                    self.ready.emit((epoch, action, status, result, stop_revision_floor))

        self.owner.backend._session_executor.submit(worker)
        return True

    def perform(self, action, code, context, claim, scope, current, mark_write_attempt, *, host_dynamics=None):
        binding, session_id, *_ = scope

        def call(route, payload, *, revision_floor=None):
            if not current():
                raise SessionError("context_changed")
            if route in {"approve", "revoke"}:
                mark_write_attempt(revision_floor)
            data = self.owner.transport.display_owner(binding, route, payload)
            if not current() or data.get("success") is not True or type(data.get("contract_version")) is not int or data["contract_version"] != 1:
                raise SessionError("context_changed")
            return data

        def fresh_context():
            requested = time.monotonic()
            data = call("context", {"session_id": session_id})
            return display_owner_context(data, session_id, requested)

        if action == "context":
            fresh = self.observe_remote(fresh_context(), binding, session_id, current)
            return ("active" if fresh.share is not None else "ready"), fresh
        fresh = fresh_context()
        if action in REMOTE_ACTIONS:
            return self.change_remote(action, code, context, fresh, fresh_context, binding, session_id, current,
                                      mark_write_attempt, host_dynamics=host_dynamics)
        if fresh.entry_url != context.entry_url or fresh.issuer_epoch != context.issuer_epoch:
            raise SessionError("context_changed")
        revision = self.observed_revision(context)
        observation = fresh.live_observation
        can_select = fresh.can_select_screen() and (revision is None or bool(observation and observation.revision > revision))
        if action == "resolve":
            if not can_select:
                return "screen_unavailable", (fresh, None)
            if fresh == context and context.can_disconnect():
                display_id, deadline = context.display_receipt
                fresh = replace(fresh, display_receipt=(display_id, min(deadline, fresh.share_deadline)))
            start = time.monotonic()
            try:
                data = call("resolve", {"code": code})
            except SessionError:
                return "lookup_failed", (fresh, None)
            if opaque(data, "issuer_epoch") != fresh.issuer_epoch:
                raise SessionError("context_changed")
            payload = {"issuer_epoch": fresh.issuer_epoch, "claim_id": opaque(data, "claim_id"),
                       "browser_generation": opaque(data, "browser_generation"), "code": code}
            claim = payload, start + duration(data, "expires_in", 120)
            return "confirm", (fresh, claim)
        if fresh.share != context.share:
            if action == "disconnect_screen":
                raise SessionError("context_changed")
            # Another sender may have ended or replaced the share. A new
            # user action is required for the newly observed state.
            return "share_changed", fresh
        if action == "disconnect_screen":
            observed, rechecked = context.live_observation, fresh.live_observation
            target = context.screen_stop_target()
            if (not target or not rechecked or rechecked.revision < observed.revision
                    or rechecked.slot != observed.slot or fresh.screen_stop_target() != target):
                raise SessionError("context_changed")
            display_id, share_id, connection_generation = target
            data = call("revoke", {
                "session_id": session_id, "share_id": share_id, "display_id": display_id,
                "issuer_epoch": fresh.issuer_epoch, "connection_generation": connection_generation,
            }, revision_floor=(fresh.issuer_epoch, rechecked.revision))
            revision = data.get("observation_revision")
            if type(revision) is not int or not rechecked.revision < revision <= 2**53 - 1:
                raise SessionError("invalid")
            return "display_stopped", replace(fresh, live_observation=DisplayObservation(revision, False, 0, None))
        if action in {"revoke", "disconnect"}:
            payload = {"session_id": session_id, "share_id": context.share[0]}
            if action == "disconnect":
                if fresh.advertises_live_status or not context.can_disconnect() or time.monotonic() >= fresh.share_deadline:
                    raise SessionError("unavailable")
                payload["display_id"] = context.display_receipt[0]
            call("revoke", payload)
            if action == "disconnect":
                return "display_stopped", fresh
            return "stopped", replace(fresh, share=None)

        requested = time.monotonic()
        if requested >= claim[1]:
            return "expired", fresh
        if requested >= min(context.share_deadline, fresh.share_deadline):
            raise SessionError("unavailable")
        if not can_select:
            return "screen_unavailable", fresh
        share = ({"mode": "create", "consent": True, "lifetime_seconds": SHARE_SECONDS,
                  "language": normalize_language(binding.language), "live": code is True}
                 if context.share is None else
                 {"mode": "existing", "share_id": context.share[0], "share_generation": context.share[1]})
        data = call("approve", {"session_id": session_id, **claim[0], "share": share})
        if data.get("state") != "approved" or data.get("session_id") != session_id:
            raise SessionError("invalid")
        display_id = opaque(data, "display_id")
        maximum = SHARE_SECONDS if context.share is None else 28800
        deadline = min(requested + duration(data, "share_expires_in", maximum),
                       context.share_deadline, fresh.share_deadline)
        if time.monotonic() >= min(deadline, claim[1]):
            raise SessionError("invalid")
        approved = (opaque(data, "share_id"), generation(data))
        if (context.share is None and approved[1] != 1) or (context.share is not None and approved != context.share):
            raise SessionError("context_changed")
        return "sharing", replace(fresh, share=approved, share_deadline=deadline,
                                   display_receipt=(display_id, deadline), live_observation=None)

    def change_remote(self, action, value, original, fresh, fresh_context, binding, session_id, current,
                      mark_write_attempt, *, host_dynamics=None):
        if fresh != original or time.monotonic() >= min(original.share_deadline, fresh.share_deadline):
            raise SessionError("context_changed")
        before = self.observe_remote(fresh, binding, session_id, current)
        remote = before.remote
        if remote is None:
            raise SessionError("unavailable")
        store = self.owner.transport.vibecast_owner
        if action == "remote_party":
            requests = "auto_queue" if value else "disabled"
            matches = lambda state: state.information is value and state.requests == requests
            route = "configure"
            change = {"policy": {"information": value, "requests": requests,
                                 "max_pending": remote.max_pending, "screen_focus": False}}
        else:
            mode = value if action == "remote_mode" else remote.mode
            change = {"mode": mode}
            if action == "remote_dynamics":
                if mode != "vibescape":
                    raise SessionError("context_changed")
                change["dynamics"] = value
            elif mode == "vibescape" and host_dynamics is not None:
                change["dynamics"] = host_dynamics
            matches = lambda state: state.mode == mode and (
                "dynamics" not in change or state.dynamics == change["dynamics"])
            route = "presentation"
        if matches(remote):
            return "", before
        if not current() or time.monotonic() >= min(original.share_deadline, before.share_deadline):
            raise SessionError("context_changed")
        mark_write_attempt(None)
        receipt = store(binding, route, session_id, fresh.share[0], **change)
        if (receipt.get("success") is not True or type(receipt.get("contract_version")) is not int
                or receipt["contract_version"] != 1):
            raise SessionError("uncertain")
        after = fresh_context()
        if after != original:
            raise SessionError("context_changed")
        after = self.observe_remote(after, binding, session_id, current)
        if after.remote is None or not matches(after.remote):
            raise SessionError("uncertain")
        return "", after

    @Slot(object)
    def finish(self, reply):
        epoch, action, status, result, stop_revision_floor = reply
        self.running = False
        self.sync()
        if action in REMOTE_ACTIONS:
            if self.visible and self.epoch == epoch and self.context is not None and self.owner._view_active:
                self.remote_notice = status
                if result is not None and result == self.context:
                    self.context = replace(self.context, remote=result.remote,
                                           share_deadline=min(result.share_deadline, self.context.share_deadline))
                elif status in ("uncertain", "share_changed"):
                    self.context = replace(self.context, remote=None)
                self.refresh_dialog_status()
            self.owner.changed.emit()
            return
        if self.visible and self.epoch == epoch:
            previous = self.context
            if stop_revision_floor is not None:
                self._display_status_revision = stop_revision_floor
            self.status = status
            self._receipt_timer.stop()
            if action == "resolve":
                self.context, self.claim = result if result is not None else (None, None)
                if self.claim is not None:
                    remaining = max(0, math.ceil((self.claim[1] - time.monotonic()) * 1000))
                    self._claim_timer.start(remaining)
            else:
                if action == "context" and result is not None and result == self.context and self.context.can_disconnect():
                    display_id, deadline = self.context.display_receipt
                    result = replace(result, display_receipt=(display_id, min(deadline, result.share_deadline)))
                self.context = result
            if previous != self.context or (action == "context" and result is not None and result.remote is not None):
                self.remote_notice = ""
            if self.context is not None and self.context.can_disconnect():
                remaining = math.ceil((self.context.display_receipt[1] - time.monotonic()) * 1000)
                self._receipt_timer.start(max(0, remaining))
            accepted = self._apply_display_status(self.context, show_active=status not in (
                "failed", "lookup_failed", "uncertain", "stopped", "display_stopped", "sharing"))
            if not accepted and self.context is not None and self.context.live_observation is not None:
                if previous == self.context:
                    self.context = replace(self.context, live_observation=previous.live_observation,
                                           share_deadline=previous.share_deadline)
                else:
                    self.context = replace(self.context, live_observation=None)
            if previous is not None and previous == self.context and previous.share is not None:
                self.context = replace(self.context, share_deadline=min(previous.share_deadline, self.context.share_deadline))
            self._sync_manual_code_context(accepted)
            self.schedule_share_countdown()
            if self.context is None or not self.context.advertises_live_status:
                self._dialog_status_timer.stop()
            elif action == "disconnect_screen" and status == "display_stopped":
                self._refresh_after_disconnect = True
                self.refresh_dialog_status()
            elif not self._dialog_status_timer.isActive():
                self._dialog_status_timer.start(DISPLAY_STATUS_SECONDS * 1000)
        self.owner.changed.emit()
