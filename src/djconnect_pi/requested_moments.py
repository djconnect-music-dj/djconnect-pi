"""Ephemeral Ask DJ: Moments interaction for the active, paired Session."""

from math import ceil
from time import monotonic, time
from uuid import uuid7

from PySide6.QtCore import Property, QObject, Qt, QTimer, Signal, Slot

from .i18n import normalize_language
from .live_impression import live_impression_moment
from .music_origin import music_origin_moment
from .session_current_reply import moment_reference
from .session_history_view import (
    bulletin_display,
    moment_speaker_replay,
    sources,
    spotify_source,
)
from .session_live_impression_photo import (
    ImpressionImages,
    requested_photo_leases,
)
from .session_projection import (
    requested_moment_fingerprint,
    requested_moment_provenance,
    text,
    timestamp,
)
from .session_transport import (
    SessionError,
    identifier,
    private_binding_allowed,
    private_scope_allowed,
)

READ_OPERATIONS = {"ask_dj/moments", "ask_dj/moments/status"}
ACTION_OPERATIONS = {"ask_dj/moments/request", "ask_dj/moments/cancel"}
RESPONSE_STATES = {"pending", "accepted", "accepted_result_unavailable", "cancelled", "denied",
                   "not_found", "temporarily_unavailable"}
RELOADABLE_STATES = {"choice_expired", "not_found", "temporarily_unavailable", "denied"}
HIDDEN_CHOICE_REASONS = ("subject_evidence_unavailable", "capability_unavailable", "producer_unavailable")
STATUS_INTERVAL = 2
AUTHORITY_LOSS = {"denied", "unpaired", "context_changed", "profile_unavailable", "https_required"}
_WRITE_NOT_SENT = object()
_STATUS_NOT_SENT = object()


def supports_moments(capability):
    return (isinstance(capability, dict) and capability.get("available") is True
            and type(capability.get("contract_version")) is int and capability["contract_version"] == 1
            and capability.get("owner_only") is True
            and isinstance(capability.get("client_types"), list) and "raspberry_pi" in capability["client_types"])


def household_moments_candidate(binding):
    return (not binding.private_session and binding.profile_type == "household"
            and binding.privacy_mode == "shared" and bool(binding.profile_id)
            and binding.profile_id == binding.resolved_profile_id)


def catalogue(data, session, language):
    rows = data.get("types")
    if (data.get("success") is not True or type(data.get("contract_version")) is not int
            or data["contract_version"] != 1 or data.get("session_id") != session
            or not isinstance(rows, list) or not 1 <= len(rows) <= 24):
        raise SessionError("invalid")
    choices = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or type(row.get("order")) is not int or row["order"] != index:
            raise SessionError("invalid")
        reference = row.get("subject")
        labels = row.get("label")
        reason_labels = row.get("reason_labels")
        localized_reason = text(reason_labels.get(language), 512) if isinstance(reason_labels, dict) else ""
        kind = identifier(row.get("type_id"))
        if (kind in choices or type(row.get("available")) is not bool or not isinstance(reference, dict)
                or not isinstance(labels, dict) or not text(labels.get(language), 256)):
            raise SessionError("invalid")
        choices[kind] = {
            "type_id": kind, "moment_type": identifier(row.get("moment_type")),
            "subject_ref": identifier(reference.get("subject_ref")),
            "subject_title": text(reference.get("title"), 512),
            "subject_subtitle": text(reference.get("subtitle"), 512),
            "title": text(labels[language], 256), "available": row["available"],
            "visible": row["available"] or row.get("reason") not in HIDDEN_CHOICE_REASONS,
            "reason": localized_reason or text(row.get("reason_text"), 512),
            "pending_text": text(row.get("pending_text"), 1024),
        }
    context = data.get("subject_context")
    if context is None:
        return choices, {}
    if not isinstance(context, dict):
        raise SessionError("invalid")
    context_reference = identifier(context.get("subject_ref"))
    if any(row["subject_ref"] != context_reference for row in choices.values()):
        raise SessionError("invalid")
    subject_context = {
        key: value for key in ("artist", "album", "track_title")
        if (value := text(context.get(key), 512)).strip()
    }
    return choices, subject_context


def admitted_card(data, session, moment_type, now):
    result = data.get("result")
    if not isinstance(result, dict):
        raise SessionError("invalid")
    grant, moment = result.get("presentation_admission"), result.get("moment")
    if not isinstance(grant, dict) or not isinstance(moment, dict):
        raise SessionError("invalid")
    expiry = timestamp(grant.get("expires_at"))
    source_expiry = timestamp(grant.get("source_expires_at"))
    if (type(grant.get("contract_version")) is not int or grant["contract_version"] != 1
            or grant.get("owner_only") is not True or grant.get("display_allowed") is not True
            or moment.get("session_id") != session or moment.get("type") != moment_type
            or identifier(data.get("moment_id")) != grant.get("moment_id") or data["moment_id"] != moment.get("moment_id")
            or expiry is None or expiry <= now
            or (grant.get("source_expires_at") is not None and (source_expiry is None or source_expiry <= now))
            or type(grant.get("requires_spotify_attribution")) is not bool
            or not text(moment.get("content"))):
        raise SessionError("invalid")
    card = {
        "moment_id": data["moment_id"], "title": text(moment.get("title"), 512),
        "body": text(moment.get("content")), "current": False, "moment_type": moment_type,
        "display_sources": sources(moment, include_titles=True),
        "requires_spotify_attribution": grant["requires_spotify_attribution"],
        "spotify_source_url": spotify_source({**moment, "requires_spotify_attribution": grant["requires_spotify_attribution"]}),
    }
    if timestamp(moment.get("created_at")) is not None:
        card["occurred_at"] = moment["created_at"]
    if moment_type == "dj_bulletin":
        bulletin = bulletin_display(moment, card, grant.get("source_expires_at"))
        if not bulletin or moment.get("visibility") != "owner_only":
            raise SessionError("invalid")
        card.update(bulletin)
    if moment_type == "music_origin":
        origin = music_origin_moment(moment)
        if not origin:
            raise SessionError("invalid")
        card["music_origin_display"] = origin
    if impression := live_impression_moment(moment):
        card["live_impression_display"] = impression
    deadline = min(expiry, source_expiry if source_expiry is not None else expiry)
    if replay := moment_speaker_replay(result.get("session_speech"), session, card["moment_id"], card["body"], now,
                                      requested=True):
        card["speaker_replay"] = {**replay, "deadline": min(deadline, replay["deadline"])}
    return card, deadline


def confirmed_retention(result, receipt_entry_id):
    entry_id = result.get("entry_id")
    state = (result.get("retention"), result.get("history_state"))
    if state == ("not_retained", "not_retained") and entry_id is None and receipt_entry_id is None:
        return "not_retained"
    if (not isinstance(entry_id, str) or not entry_id or entry_id != receipt_entry_id
            or entry_id != entry_id.strip() or not entry_id.isprintable() or len(entry_id.encode()) > 256):
        return ""
    if state == ("retained", "content_retained"):
        return "retained"
    if state == ("not_retained", "receipt_only"):
        return "not_retained"
    return ""


class RequestedMoments(QObject):
    changed = Signal()
    flowVisibilityChanged = Signal()
    photoChanged = Signal()
    _ready = Signal(object, int, str, object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self._scope = None
        self._generation = 0
        self._connection_revision = 0
        self._was_offline = self._connection_offline()
        self._epoch = ""
        self._choices = {}
        self._subject_context = {}
        self._operation = ""
        self._selection = None
        self._state = ""
        self._message = ""
        self._outcome_unknown = False
        self._manual_status_required = False
        self._card = {}
        self._photo_leases = ()
        self._accepted_entry_id = ""
        self._flow_reference = None
        self._deadline = 0.0
        self._card_expires_at = 0.0
        self._card_expires_monotonic = 0.0
        self._held_remaining = None
        self._next_status_read = 0.0
        self._photos = ImpressionImages(owner)
        self._photos.changed.connect(self.photoChanged.emit)
        self._timer = QTimer(self, interval=STATUS_INTERVAL * 1000)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._polling = False
        self._ready.connect(self._apply, Qt.ConnectionType.QueuedConnection)
        owner.changed.connect(self.scope_changed)
        owner.contextCleared.connect(self.scope_changed)

    def _current_scope(self):
        owner = self.owner
        if (not owner._foreground or not owner._view_active or owner.backend.demoMode
                or owner._session.get("runtime_state") != "active"
                or not supports_moments(owner._caps.get("ask_dj_moments"))):
            return None
        try:
            binding = owner.transport.binding()
            if not (private_scope_allowed(owner) or household_moments_candidate(binding)):
                return None
            return binding, identifier(owner._session.get("session_id")), owner._view_epoch
        except SessionError:
            return None

    @Property(bool, notify=changed)
    def available(self):
        return self._current_scope() is not None

    @Property("QVariantMap", notify=changed)
    def presentation(self):
        if self._scope is None or self._scope != self._current_scope():
            return {}
        return {"state": self._state, "message": self._message, "subject_context": self._subject_context,
                "can_reload_choices": self._state in RELOADABLE_STATES,
                "dialogue_available": bool(self._card and self.dialogue_reference(self._scope[1], self._card["moment_id"])),
                "outcome_unknown": self._state == "pending" and self._outcome_unknown,
                "can_check_status": self._state == "pending" and (self._outcome_unknown or self._connection_offline()),
                "checking_status": self._state == "pending" and self._polling,
                "choices": [
                    {key: row[key] for key in ("type_id", "title", "subject_title", "subject_subtitle", "available", "reason")}
                    for row in self._choices.values() if row["visible"]
                ],
                "card": self._card, "generation": self._generation,
                "photo_ids": self._available_photo_ids(),
                "photo_id": self._photos.desired["photo_id"] if self._photos.desired else ""}

    def _available_photo_ids(self):
        if not self._scope or not self._card or not self.current_card_target(self._scope[1], self._card["moment_id"]):
            return []
        now = self.owner._clock.now()
        return [lease["photo_id"] for lease in self._photo_leases if now < lease["deadline"]]

    def _expire_photos(self):
        now = self.owner._clock.now()
        remaining = tuple(lease for lease in self._photo_leases if now < lease["deadline"])
        changed = remaining != self._photo_leases
        self._photo_leases = remaining
        selected = self._photos.desired
        if remaining and selected not in remaining and not self._connection_offline():
            self._photos.show(self._scope[0], remaining[0])
            changed = True
        elif selected and selected not in remaining:
            self._photos.show()
            changed = True
        if changed:
            self.changed.emit()

    @Slot(str, int, str)
    def selectPhoto(self, moment_id, generation, photo_id):
        if (generation != self._generation or self._card.get("moment_id") != moment_id
                or photo_id not in self._available_photo_ids()):
            return
        lease = next(lease for lease in self._photo_leases if lease["photo_id"] == photo_id)
        self._photos.show(self._scope[0], lease, retry=True)
        self.changed.emit()

    @Property("QVariantMap", notify=photoChanged)
    def photo(self):
        return self._photos.snapshot() if self._card and self._scope == self._current_scope() else {}

    def scope_changed(self):
        offline = self._connection_offline()
        connection_changed = offline != self._was_offline
        if offline and not self._was_offline:
            self._connection_revision += 1
        self._was_offline = offline
        if self._scope is not None and (self._scope != self._current_scope() or self._card_withdrawn()):
            self.close()
        else:
            if connection_changed and self._state == "pending":
                self._schedule_pending_status()
            self.changed.emit()

    def _connection_offline(self):
        return self.owner._connection_offline or self.owner._error == "offline"

    def _card_withdrawn(self):
        return (self._card and (self._scope[1], self._card["moment_id"]) in self.owner._withdrawn_moments
                and self.owner._withdrawn_content_scope == self.owner._content_withdrawal_scope())

    def flow_reference(self, session_id):
        if (self._flow_reference and self._scope and self._scope[1] == session_id
                and self._scope == self._current_scope()):
            return self._flow_reference
        return None

    def current_card_target(self, session_id, moment_id):
        if (self._state == "accepted" and self._scope and self._scope[1] == session_id
                and self._scope == self._current_scope() and self._card.get("moment_id") == moment_id
                and not self._card_withdrawn() and not self._connection_offline()
                and monotonic() < self._deadline and time() < self._card_expires_at):
            return self._scope, self._generation, self._operation
        return None

    def dialogue_reference(self, session_id, moment_id, *, discover_original=False):
        if not self.current_card_target(session_id, moment_id) or not self._flow_reference:
            return {}
        if discover_original and not self._card.get("music_origin_display", {}).get("can_discover_original"):
            return {}
        selected = {"kind": "selected_moment", "session_id": session_id, "moment_id": moment_id}
        return moment_reference(self.owner._session, selected, now=self.owner._clock.now(),
                                requested=(requested_moment_fingerprint(self._flow_reference[2]), self._card_expires_at))

    def speaker_replay(self, session_id, moment_id):
        target = self.current_card_target(session_id, moment_id)
        if target and (replay := self._card.get("speaker_replay")):
            return replay, target
        return None

    def _set_flow_reference(self, reference):
        if self._flow_reference != reference:
            self._flow_reference = reference
            self.flowVisibilityChanged.emit()

    def _submit(self, job, work, *, passive_status=False):
        scope = self._scope
        generation = self._generation
        connection_revision = self._connection_revision

        def worker():
            if generation != self._generation or scope != self._current_scope():
                return
            if (job in {"request", "cancel"}
                    and (self._connection_offline() or connection_revision != self._connection_revision)):
                self._ready.emit(scope, generation, job, _WRITE_NOT_SENT)
                return
            if passive_status and (self._connection_offline() or connection_revision != self._connection_revision):
                self._ready.emit(scope, generation, job, _STATUS_NOT_SENT)
                return
            try:
                value = work()
            except SessionError as error:
                value = error
            self._ready.emit(scope, generation, job, value)

        backend = self.owner.backend
        executor = backend._question_executor if job == "request" else backend._session_executor
        executor.submit(worker)

    @Slot(result=bool)
    def open(self):
        scope = self._current_scope()
        if scope is None or self._scope is not None:
            return False
        self._scope = scope
        self._load_choices(scope)
        return True

    @Slot()
    def reloadChoices(self):
        if (self._state in RELOADABLE_STATES and self._scope == self._current_scope()
                and not self._connection_offline()):
            self._load_choices(self._scope)

    def _load_choices(self, scope):
        self._epoch = ""
        self._choices, self._subject_context = {}, {}
        self._return_to_catalogue("loading")
        binding, session, _ = scope
        transport = self.owner.transport

        def inventory():
            context = transport.moments_context(binding)
            capability = context.get("ask_dj_moments")
            if (context.get("success") is not True or not supports_moments(capability)
                    or not isinstance(context.get("read_operations"), list)
                    or not all(operation in context["read_operations"] for operation in READ_OPERATIONS)
                    or not isinstance(context.get("http_operations"), list)
                    or not all(operation in context["http_operations"] for operation in ACTION_OPERATIONS)):
                raise SessionError("unavailable")
            epoch = identifier(context.get("operation_epoch"))
            # Match the owner confirmation used by the Apple client.
            if household_moments_candidate(binding) and transport.private_scope_owner(binding) != binding.profile_id:
                raise SessionError("denied")
            if self._scope != scope or scope != self._current_scope():
                raise SessionError("context_changed")
            response = transport.moments_read(binding, session)
            choices, subject_context = catalogue(response, session, normalize_language(binding.language))
            if "type_ids" in capability:
                offered_types = capability["type_ids"]
                if (not isinstance(offered_types, list) or len(offered_types) != len(choices)
                        or {identifier(type_id) for type_id in offered_types} != choices.keys()):
                    raise SessionError("invalid")
            return epoch, choices, subject_context

        self._submit("inventory", inventory)

    @Slot(str)
    def choose(self, type_id):
        row = self._choices.get(type_id)
        if (self._scope is None or self._scope != self._current_scope() or self._state != "choices"
                or not row or not row["available"] or self._connection_offline()):
            return
        binding, session, _ = self._scope
        self._operation = str(uuid7())
        operation, epoch = self._operation, self._epoch
        self._selection = row
        self._state, self._message = "pending", row["pending_text"]
        self._deadline = monotonic() + 300
        self._schedule_pending_status()
        self._submit("request", lambda: self.owner.transport.moments_action(
            binding, session, epoch, operation, selection=row))
        self.changed.emit()

    @Slot()
    def cancel(self):
        if (self._state != "pending" or not self._scope or self._scope != self._current_scope()
                or self._connection_offline()):
            return
        binding, session, _ = self._scope
        original, epoch = self._operation, self._epoch
        cancel_id = str(uuid7())
        self._state = "cancelling"
        self._timer.stop()
        self._submit("cancel", lambda: self.owner.transport.moments_action(
            binding, session, epoch, cancel_id, cancel_id=original))
        self.changed.emit()

    @Slot()
    def checkStatus(self):
        if self._state == "pending" and self._operation and (self._outcome_unknown or self._connection_offline()):
            self._tick(manual_status=True)

    @Slot()
    def close(self):
        self._timer.stop()
        self._generation += 1
        self._scope = None
        self._epoch = self._operation = self._message = self._state = ""
        self._outcome_unknown = False
        self._manual_status_required = False
        self._selection = None
        self._choices, self._subject_context, self._card = {}, {}, {}
        self._accepted_entry_id = ""
        self._photo_leases = ()
        self._photos.show()
        self._set_flow_reference(None)
        self._held_remaining = None
        self._polling = False
        self.changed.emit()

    @Slot(str, int, bool, bool)
    def setReadingPresentation(self, moment_id, generation, visible, held):
        if (generation != self._generation or not self._card or self._card["moment_id"] != moment_id
                or self._scope is None or self._scope != self._current_scope()):
            return
        now = monotonic()
        if now >= self._deadline or time() >= self._card_expires_at:
            self._tick()
            return
        paused = held or not visible
        if paused and self._held_remaining is None:
            self._held_remaining = self._deadline - now
            self._deadline = self._card_expires_monotonic
        elif not paused and self._held_remaining is not None:
            self._deadline = min(self._card_expires_monotonic, now + self._held_remaining)
            self._held_remaining = None
        else:
            return
        self._tick()

    def _schedule_pending_status(self):
        remaining = self._deadline - monotonic()
        delay = remaining if self._manual_status_required or self._connection_offline() else min(STATUS_INTERVAL, remaining)
        self._timer.start(max(1, ceil(delay * 1000)))

    def _tick(self, manual_status=False):
        now = monotonic()
        if self._scope is None or self._scope != self._current_scope():
            self.close()
        elif now >= self._deadline or (self._card and time() >= self._card_expires_at):
            self._timer.stop()
            self._state = "expired" if self._card else "unavailable"
            self._message, self._card = "", {}
            self._photo_leases = ()
            self._photos.show()
            self._set_flow_reference(None)
            self._held_remaining = None
            self.changed.emit()
        elif self._state == "pending":
            if manual_status:
                self._read_status()
            elif self._connection_offline():
                self._schedule_pending_status()
            elif not self._manual_status_required:
                self._read_status(passive=True)
        elif self._card:
            self._expire_photos()
            if now >= self._next_status_read and not self._polling:
                self._next_status_read = now + STATUS_INTERVAL
                self._read_status()
            next_check = STATUS_INTERVAL if self._polling else self._next_status_read - now
            remaining = min(next_check, self._deadline - now, self._card_expires_at - time())
            self._timer.start(max(1, ceil(remaining * 1000)))

    def _read_status(self, *, passive=False):
        if self._polling:
            return
        binding, session, _ = self._scope
        operation = self._operation
        self._polling = True
        self._submit("status", lambda: self.owner.transport.moments_read(binding, session, operation),
                     passive_status=passive)
        if self._state == "pending" and (self._outcome_unknown or self._connection_offline()):
            self.changed.emit()

    def _observe_accepted_response(self, session_id, value):
        if isinstance(value, SessionError):
            if value.category in AUTHORITY_LOSS:
                self.close()
            return
        if (isinstance(value, dict) and value.get("success") is True
                and type(value.get("contract_version")) is int and value["contract_version"] == 1
                and value.get("session_id") == session_id and value.get("operation_id") == self._operation
                and value.get("type_id") == self._selection["type_id"]
                and value.get("moment_id") == self._card["moment_id"]
                and (not self._accepted_entry_id or value.get("entry_id") == self._accepted_entry_id)
                and value.get("state") == "accepted_result_unavailable" and value.get("result") is None):
            self.close()

    def _return_to_catalogue(self, state):
        # A previous operation's completion cannot update the catalogue.
        self._generation += 1
        self._polling = self._outcome_unknown = False
        self._manual_status_required = False
        self._operation = self._message = ""
        self._selection = None
        self._state = state
        self._timer.stop()
        self.changed.emit()

    @Slot(object, int, str, object)
    def _apply(self, scope, generation, job, value):
        if (generation != self._generation or self._scope is None or scope != self._scope
                or scope != self._current_scope()):
            return
        if value is _WRITE_NOT_SENT:
            if job == "request" and self._state in {"pending", "cancelling"}:
                self._return_to_catalogue("choices")
            elif job == "cancel" and self._state == "cancelling":
                self._state = "pending"
                self._schedule_pending_status()
                self.changed.emit()
            return
        if value is _STATUS_NOT_SENT:
            self._polling = False
            if self._state == "pending":
                self._schedule_pending_status()
                self.changed.emit()
            return
        if self._state in {"pending", "cancelling"}:
            if job == "request" and isinstance(value, SessionError) and value.category == "choice_expired":
                self._return_to_catalogue("choice_expired")
                return
            if monotonic() >= self._deadline:
                self._tick()
                return
            if isinstance(value, SessionError) and value.category in AUTHORITY_LOSS:
                self.close()
                return
        if job == "status":
            self._polling = False
        if self._state == "accepted" and self._card and job in {"status", "cancel"}:
            self._observe_accepted_response(scope[1], value)
            return
        if job == "inventory" and self._state == "loading":
            if isinstance(value, SessionError):
                self._state = value.category if value.category == "https_required" else "unavailable"
            else:
                self._epoch, self._choices, self._subject_context = value
                self._state = "choices"
            self.changed.emit()
        elif self._state == "cancelling" or (self._state == "pending" and job in {"request", "status"}):
            self._apply_request(scope[1], job, value)

    def _apply_request(self, session, job, value):
        state = value.get("state") if isinstance(value, dict) else None
        confirmed = (isinstance(state, str) and state in RESPONSE_STATES
                     and type(value.get("contract_version")) is int and value["contract_version"] == 1
                     and value.get("session_id") == session and value.get("operation_id") == self._operation
                     and (state != "pending" or value.get("success") is True)
                     and (value.get("type_id") == self._selection["type_id"]
                          or (job == "cancel" and state == "cancelled")))
        if confirmed and state == "accepted_result_unavailable":
            if value.get("success") is True and value.get("result") is None:
                self.close()
                self.owner.refresh()
                return
            confirmed = False
        racing_cancel = self._state == "cancelling" and job != "cancel"
        if racing_cancel and (not confirmed or state != "accepted"):
            return
        if not confirmed or state == "pending":
            self._outcome_unknown = not confirmed
            if confirmed:
                self._manual_status_required = False
                self._state = state
                self._message = text(value.get("pending_text"), 1024) or self._selection.get("pending_text", "")
            elif job == "cancel":
                self._state, self._message = "pending", ""
            elif job == "status":
                self._manual_status_required = True
            self._schedule_pending_status()
            self.changed.emit()
            return
        message = text(value.get("message"), 1024)
        if state == "accepted":
            now = time()
            try:
                if value.get("success") is not True:
                    raise SessionError("invalid")
                card, expiry = admitted_card(value, session, self._selection["moment_type"], now)
                result = value["result"]
                expected = (self._operation, self._selection["type_id"], self._selection["subject_ref"])
                if requested_moment_provenance(result["moment"].get("user_requested")) != expected:
                    raise SessionError("invalid")
            except SessionError:
                if racing_cancel:
                    return
                # The receipt may have committed even if its presentation cannot be admitted.
                self._state, self._message = "pending", ""
                self._outcome_unknown = self._manual_status_required = True
                self._schedule_pending_status()
                self.changed.emit()
                return
        self._outcome_unknown = False
        self._timer.stop()
        self._state, self._message = state, message
        if state == "accepted":
            self._card = card
            elapsed = monotonic()
            self._card_expires_at = expiry
            self._card_expires_monotonic = elapsed + expiry - now
            self._deadline = self._card_expires_monotonic
            self._held_remaining = 20
            self._next_status_read = elapsed + STATUS_INTERVAL
            self._timer.start(max(1, ceil(min(STATUS_INTERVAL, self._deadline - elapsed) * 1000)))
            entry_id = text(result.get("entry_id"), 512)
            self._accepted_entry_id = entry_id if entry_id == value.get("entry_id") else ""
            if retention := confirmed_retention(result, value.get("entry_id")):
                card["retention"] = retention
            binding = self._scope[0]
            if card.get("live_impression_display") and private_binding_allowed(binding):
                self._photo_leases = requested_photo_leases(result, session, card["moment_id"],
                                                           normalize_language(binding.language), now, expiry)
                if self._photo_leases:
                    self._photos.show(binding, self._photo_leases[0])
            self._set_flow_reference((card["moment_id"], self._accepted_entry_id, expected))
        if state == "accepted":
            self.owner.refresh()
        self.changed.emit()

    def shutdown(self):
        self.close()
        self._photos.shutdown()
