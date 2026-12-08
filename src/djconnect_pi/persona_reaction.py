"""Admission of a private, text-only Session persona reaction."""

from dataclasses import dataclass
from math import ceil
from threading import Event, Thread
from time import monotonic, time

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from .config import CLIENT_TYPE
from .i18n import normalize_language
from .paired_websocket import (
    PERSONA_REACTION,
    PERSONA_REACTION_OBSERVE,
    supports_persona_reactions,
)
from .session_projection import timestamp
from .shared_settings import CHOICES, operation_id

MAX_REACTION_SECONDS = 30
REACTION_KINDS = ("playful", "easter_egg")
TEXT_FALLBACK_REASONS = {
    "text_only": "announcement_text_only",
    "ha_speaker": "persona_reaction_speaker_not_qualified",
}


def _object(value):
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class ReactionScope:
    session_id: str
    generation: str
    revision: int
    persona: str
    persona_revision: int
    mood: str
    mood_revision: int
    language: str
    announcement_output: str

    def payload(self, kind: str) -> dict:
        return {
            "contract_version": 1,
            "session": {"session_id": self.session_id, "generation": self.generation,
                        "revision": self.revision},
            "kind": kind,
            "language": self.language,
            "processor": "local_on_device",
        }

    def admit(self, operation_id, kind, result, observation, dispatched_at):
        reaction = result.get("persona_reaction")
        if not isinstance(reaction, dict) or type(reaction.get("schema_version")) is not int:
            return None

        session = reaction.get("session")
        if not isinstance(session, dict) or type(session.get("revision")) is not int:
            return None
        if type(reaction.get("persona_revision")) is not int or type(reaction.get("mood_revision")) is not int:
            return None

        output = self.announcement_output
        if output not in CHOICES["announcement_output"]:
            return None
        speech = _object(reaction.get("speech"))
        reason = TEXT_FALLBACK_REASONS.get(output)
        if reason:
            local_delivery = "not_requested"
            if speech != {"state": "unavailable", "reason": reason, "segments": [], "processors": []}:
                return None
        else:
            # Core returns renderer metadata for the device output. The Pi uses
            # the curated text only and never requests or plays a speech asset.
            local_delivery = "renderer_pending"
            if (type(speech.get("schema_version")) is not int or speech["schema_version"] != 1
                    or speech.get("source_kind") != "core_owned_persona_reaction"
                    or speech.get("processor") != "local_on_device" or speech.get("audio_state") != local_delivery
                    or speech.get("state") != "available" or speech.get("cache_policy") != "private,no-store"
                    or "effective_voice" not in speech or speech["effective_voice"] is not None
                    or "audio_reference" in speech or "audio_url" in speech
                    or speech.get("reference") != {"reaction_id": operation_id, "session_id": self.session_id}):
                return None
        speaker_delivery = "not_qualified" if output in ("ha_speaker", "both") else "not_requested"
        expected = {
            "schema_version": 1,
            "reaction_id": operation_id,
            "session": self.payload(kind)["session"],
            "kind": kind,
            "locale": self.language,
            "persona": self.persona,
            "persona_revision": self.persona_revision,
            "mood": self.mood,
            "mood_revision": self.mood_revision,
            "content_basis": "core_owned_curated_reaction_v1",
            "cache_policy": "private,no-store",
        }
        if (reaction.get("history_publication") is not False
                or any(reaction.get(field) != value for field, value in expected.items())
                or result.get("delivery") != {
                    "local": local_delivery, "ha_speaker": speaker_delivery, "audible": "not_proven"
                }):
            return None

        text = reaction.get("text")
        expires_at = timestamp(reaction.get("expires_at"))
        if (not isinstance(text, str) or not text.strip() or len(text) > 1024
                or expires_at is None or timestamp(observation.get("expires_at")) != expires_at):
            return None

        now = monotonic()
        deadline = min(dispatched_at + MAX_REACTION_SECONDS, now + expires_at - time())
        return (text, deadline) if deadline > now else None


class PersonaReaction(QObject):
    changed = Signal()
    _ready = Signal(object, object)
    _ended = Signal(object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self._surface = False
        self._request = None
        self._text = ""
        self._deadline = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.dismiss)
        self._ready.connect(self._receive)
        self._ended.connect(self._finish)
        owner.changed.connect(self.sync)
        owner.contextCleared.connect(self.dismiss)
        for name in ("sharedSettingsChanged", "settingsChanged"):
            signal = getattr(owner.backend, name, None)
            if signal is not None:
                signal.connect(self.sync)
        self._observed_scope = None
        self._scope_generation = 0

    def _scope(self):
        owner = self.owner
        socket = owner._paired_ws
        if not self._surface or not socket or owner.questionBusy:
            return None
        conversation = owner._active_conversation_scope()
        ticket = socket.ticket()
        if not conversation or not ticket or not owner._bootstrap_private:
            return None
        _, session_id = conversation
        hybrid = _object(owner._caps.get("hybrid_transport"))
        pi_policy = _object(_object(hybrid.get("client_policy")).get(CLIENT_TYPE))
        if hybrid.get("available") is not True or not supports_persona_reactions(pi_policy):
            return None
        capability = _object(owner._caps.get("active_session_persona"))
        reaction = _object(capability.get("touch_reaction"))
        withdrawal = _object(reaction.get("withdrawal_contract"))
        kinds = reaction.get("kinds")
        if (reaction.get("available") is not True or type(reaction.get("version")) is not int
                or reaction["version"] != 1 or withdrawal.get("required_for_display_and_playback") is not True
                or reaction.get("operation") != PERSONA_REACTION
                or withdrawal.get("transport") != "paired_owner_actions"
                or withdrawal.get("command") != PERSONA_REACTION_OBSERVE
                or not isinstance(kinds, list) or not all(kind in kinds for kind in REACTION_KINDS)):
            return None

        settings = _object(getattr(owner.backend, "sharedSettings", None))
        context = _object(settings.get("text_reaction_context"))
        if (settings.get("available") is not True or settings.get("operation_pending")
                or settings.get("operation_unknown") or context.get("session_id") != session_id
                or not context.get("generation") or type(context.get("revision")) is not int
                or context.get("announcement_output") not in CHOICES["announcement_output"]):
            return None
        values = _object(settings.get("values"))
        session = owner._session
        broadcast = _object(session.get("broadcast"))
        rows = (session, _object(broadcast.get("session")))
        observations = set()
        for row in rows:
            if row.get("session_id") != session_id:
                continue
            revisions = (row.get("persona_revision"), row.get("mood_revision"))
            if not all(type(revision) is int and revision >= 0 for revision in revisions):
                continue
            if (row.get("dj_persona") != values.get("persona")
                    or row.get("selected_mood") != values.get("mood")):
                return None
            observations.add(revisions)
        if len(observations) != 1 or not values.get("persona") or not values.get("mood"):
            return None
        persona_revision, mood_revision = observations.pop()
        scope = ReactionScope(session_id, context["generation"], context["revision"],
                              values["persona"], persona_revision, values["mood"], mood_revision,
                              normalize_language(owner.backend.cfg.language), context["announcement_output"])
        return conversation, owner._owner_epoch, owner._view_epoch, ticket, scope

    @property
    def available(self):
        return self._observed_scope is not None

    @property
    def scope_generation(self):
        return self._scope_generation

    @property
    def text(self):
        return self._text if monotonic() < self._deadline else ""

    def set_surface(self, visible):
        self._surface = visible
        self.sync()

    def sync(self):
        scope = self._scope()
        if self._request is not None and self._request[0] != scope:
            self.dismiss()
        if scope != self._observed_scope:
            self._observed_scope = scope
            self._scope_generation += 1
            self.changed.emit()

    def request(self, kind):
        scope = self._scope()
        if kind not in REACTION_KINDS or scope is None or self._request is not None:
            return
        stop = Event()
        request = (scope, stop)
        self._request = request
        _, _, _, ticket, reaction_scope = scope
        started = monotonic()
        identifier = operation_id()
        socket = self.owner._paired_ws

        def admit(result, observation):
            if not stop.is_set() and (presentation := reaction_scope.admit(
                    identifier, kind, result, observation, started)) is not None:
                self._ready.emit(request, presentation)
                return presentation[1]
            return None

        def withdraw():
            if not stop.is_set():
                stop.set()
                self._ended.emit(request)

        def observe():
            try:
                socket.watch_persona_reaction(ticket, identifier, reaction_scope.payload(kind),
                    lambda: not stop.is_set(), admit, withdraw)
            finally:
                withdraw()

        Thread(target=observe, daemon=True).start()

    def _receive(self, request, presentation):
        if request is not self._request or request[1].is_set() or request[0] != self._scope():
            return
        text, deadline = presentation
        remaining = ceil((deadline - monotonic()) * 1000)
        if remaining <= 0:
            self.dismiss()
            return
        self._text, self._deadline = text, deadline
        self._timer.start(remaining)
        self.changed.emit()

    def _finish(self, request):
        if request is self._request:
            self.dismiss()

    def dismiss(self):
        if self._request is not None:
            self._request[1].set()
            self._request = None
        self._timer.stop()
        if self._text:
            self._text = ""
            self._deadline = 0.0
            self.changed.emit()
