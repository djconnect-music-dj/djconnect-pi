"""Present the Core erasure scope and resolve only its original operation."""

import logging
from threading import RLock

from PySide6.QtCore import QObject, Signal, Slot

from .session_content_delete import (
    ContentIntent,
    ContentPreview,
    supported,
    target,
    wire_target,
)
from .session_projection import timestamp
from .session_transport import SessionError, private_scope_allowed

_LOGGER = logging.getLogger(__name__)


class ContentDeleteControl(QObject):
    ready = Signal(object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.running = False
        self.visible = False
        self.ask_dj_visible = False
        self.status = ""
        self.preview = None
        self.lease = 0
        self.pending = None
        self.receipt_validated = False
        self.closed = False
        self._completion_lock = RLock()
        self.ready.connect(self.finish)

    def binding(self):
        try:
            binding = self.owner.transport.binding()
        except SessionError:
            return None
        return binding if binding.profile_id and binding.profile_id == binding.resolved_profile_id else None

    def basis(self):
        owner = self.owner
        if (self.closed or not (self.visible or self.ask_dj_visible) or not owner._foreground
                or owner.backend.demoMode or not supported(self.capabilities()) or not private_scope_allowed(owner)):
            return None
        binding = self.binding()
        if binding is None:
            return None
        view = (owner.backend.ask_dj_content_delete_view() if self.ask_dj_visible
                else (owner._view_epoch, owner._session.get("session_id", "")))
        return binding, owner._owner_epoch, view, self.ask_dj_visible

    def capabilities(self):
        return (self.owner.backend.ask_dj_content_delete_capabilities()
                if self.ask_dj_visible else self.owner._caps)

    def preserves_other_work(self, selected=None):
        owner = self.owner
        recovery = owner._question_recovery()
        if recovery and (selected != ("request", owner._session.get("session_id", ""), recovery.get("request_id"))):
            return False
        check = getattr(owner.backend, "ask_dj_content_delete_preserves_other_work", None)
        return check is None or check(selected)

    def admitted(self, selected, requested_card=None):
        kind, sid, identifier = selected
        owner = self.owner
        if not self.preserves_other_work(selected):
            return False
        if kind == "message":
            return self.ask_dj_visible and owner.backend.ask_dj_content_delete_target(identifier) == selected
        if kind == "request":
            pending = (owner.backend.askDjUnconfirmedDeleteTarget if self.ask_dj_visible
                       else owner.question_delete_target())
            return pending.get("session_id") == sid and pending.get("request_id") == identifier
        if self.ask_dj_visible:
            return False
        if requested_card is not None:
            return owner.requestedMoments.current_card_target(sid, identifier) == requested_card
        if kind == "moment":
            return sid == owner._session.get("session_id") and any(
                row.get("moment_id") == identifier for row in owner._moments
            )
        return any(
            row.get("entry_id") == identifier and row.get("session_id") == sid
            and row.get("kind") in {"dj_moment", "conversation_user", "conversation_dj"}
            and row.get("state") != "source_withdrawn"
            and (timestamp(row.get("retained_until")) or 0) > owner._clock.now()
            for row in (*owner._retained_flow, *owner._timeline.get("entries", []))
        )

    def cancel(self):
        self.lease += 1
        self.preview = None
        if self.pending is None:
            self.status = ""
        elif self.receipt_validated:
            self.status = "readback"
        elif self.status not in {"pending", "unknown", "expired_unknown"}:
            self.status = "uncertain"

    def sync(self):
        binding = self.binding()
        if self.pending and binding is not None and self.pending.preview.binding != binding:
            self.pending = None
            self.receipt_validated = False
            self.cancel()
        if self.preview:
            basis, preview, requested_card = self.preview
            if (basis != self.basis() or not self.admitted(preview.selected, requested_card)
                    or self.owner._clock.now() >= preview.expires):
                self.cancel()

    @Slot()
    def ask_dj_changed(self):
        if self.pending is not None:
            self.owner.changed.emit()

    def snapshot(self):
        self.sync()
        preview = self.preview[1] if self.preview else None
        basis = self.basis()
        return {
            "available": basis is not None and self.pending is None,
            "status_available": basis is not None and self.pending is not None,
            "status_blocked": self.pending is not None and not self.preserves_other_work(self.pending.preview.selected),
            "flow_request_blocks_deletion": basis is not None and bool(self.owner._question_recovery()),
            "status": self.status,
            "lease": self.lease if preview else 0,
            "expires": int(preview.expires * 1000) if preview else 0,
            "unit": preview.unit[0] if preview else "",
            "remove_entries": sum(row[2] == "remove" for row in preview.entries) if preview else 0,
            "unavailable_entries": sum(row[2] == "unavailable" for row in preview.entries) if preview else 0,
            "remove_messages": len(preview.removed) if preview else 0,
            "unavailable_messages": len(preview.unavailable) if preview else 0,
            "moments": len(preview.moments) if preview else 0,
            "fenced": preview.fenced if preview else 0,
        }

    def begin(self, kind, session_id, identifier, *, from_requested_card=False):
        basis = self.basis()
        if (basis is None or self.pending or self.owner.busy or self.owner.questionBusy
                or kind not in {"entry", "moment", "message", "request"}):
            return False
        try:
            selected = target({"kind": kind, "session_id": session_id, "target_id": identifier})
        except SessionError:
            return False
        requested_card = None
        if from_requested_card:
            if kind != "moment":
                return False
            requested_card = self.owner.requestedMoments.current_card_target(session_id, identifier)
            if requested_card is None:
                return False
        elif not self.admitted(selected):
            return False
        self.cancel()
        return self.launch("prepare", basis, selected, requested_card=requested_card)

    def confirm(self, lease):
        self.sync()
        if lease != self.lease or self.preview is None or self.owner.busy or self.owner.questionBusy:
            return False
        basis, preview, requested_card = self.preview
        try:
            intent = ContentIntent.confirmed(preview, basis[1], self.capabilities(), now=self.owner._clock.now(), confirmed=True)
        except SessionError:
            self.cancel()
            return False
        self.cancel()
        self.pending = intent
        return self.launch("delete", basis, intent, requested_card=requested_card)

    def check_status(self):
        self.sync()
        basis = self.basis()
        if (basis is None or self.pending is None or self.owner.busy or self.owner.questionBusy
                or not self.preserves_other_work(self.pending.preview.selected)):
            return False
        if self.receipt_validated:
            self.finish(("status", basis, self.pending, self.lease, False, "completed", None))
            return True
        return self.launch("status", basis, self.pending)

    def launch(self, action, basis, value, *, requested_card=None):
        lease = self.lease
        owner = self.owner
        binding, epoch, *_ = basis
        self.running = True
        self.status = "loading"
        owner.changed.emit()

        def worker():
            result = None
            attempted = False
            try:
                caps = owner.transport.capabilities(binding, isolated=True)
                if self.basis() != basis or self.lease != lease or not supported(caps):
                    raise SessionError("context_changed")
                if action == "prepare" and self.admitted(value, requested_card):
                    data = owner.transport.prepare_content_delete(binding, wire_target(value))
                    result = ContentPreview.parse(data, binding, value, now=owner._clock.now())
                elif action == "delete" and self.admitted(value.preview.selected, requested_card):
                    payload = value.claim(binding, epoch, caps, now=owner._clock.now())
                    if self.basis() != basis or self.lease != lease:
                        raise SessionError("context_changed")
                    attempted = True
                    owner.transport.delete_content(binding, value, payload)
                    result = "completed"
                elif action == "status" and self.preserves_other_work(value.preview.selected):
                    result = owner.transport.content_delete_status(binding, value)
            except SessionError:
                pass  # A POST without a validated receipt has an unknown outcome.
            except (RuntimeError, TypeError, ValueError) as exc:
                _LOGGER.warning("Content erasure worker failed (%s)", type(exc).__name__)
            with self._completion_lock:
                if not self.closed:
                    self.ready.emit((action, basis, value, lease, attempted, result, requested_card))

        owner.backend._session_executor.submit(worker)
        return True

    @Slot(object)
    def finish(self, response):
        action, basis, value, lease, attempted, result, requested_card = response
        self.running = False
        if action == "prepare":
            if self.lease == lease:
                self.status = "failed"
                if (self.basis() == basis and result is not None and self.admitted(value, requested_card)
                        and self.owner._clock.now() < result.expires):
                    self.preview = basis, result, requested_card
                    self.status = "confirm"
        elif self.pending is value:
            current = self.basis()
            self.receipt_validated |= result == "completed"
            if (self.receipt_validated and current == basis
                    and self.preserves_other_work(value.preview.selected)):
                self.pending = None
                self.receipt_validated = False
                self.status = "deleted"
                preview = value.preview
                if preview.selected[0] == "request":
                    self.owner.withdraw_question_status(*preview.selected[1:])
                self.owner.applyContentWithdrawal(preview)
                if preview.removed or preview.unavailable or preview.selected[0] == "request":
                    self.owner.contentWithdrawn.emit(preview)
            elif action == "delete" and not attempted:
                self.pending = None
                self.status = "failed"
            elif self.receipt_validated:
                self.status = "readback"
            else:
                self.status = result if result in {"pending", "unknown", "expired_unknown"} else "uncertain"
        self.owner.changed.emit()

    def shutdown(self):
        with self._completion_lock:
            self.closed = True
        self.cancel()
