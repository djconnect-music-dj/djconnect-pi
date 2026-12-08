"""Play an admitted live DJ Moment on the configured Home Assistant speaker."""

from PySide6.QtCore import QObject, Signal

from .config import CLIENT_TYPE
from .paired_websocket import (
    EXECUTE,
    MOMENT_SPEAKER_PLAY,
    PairedDenied,
    PairedWriteUnconfirmed,
    _supports,
)


class MomentSpeaker(QObject):
    changed = Signal()
    _result = Signal(object, str)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.surface = ""
        self._surface_epoch = 0
        self.pending = None
        self.uncertain = {}
        self._result.connect(self._finish)
        owner.changed.connect(self.changed.emit)
        for name in ("sharedSettingsChanged", "settingsChanged"):
            signal = getattr(owner.backend, name, None)
            if signal is not None:
                signal.connect(self.changed.emit)

    def set_surface(self, surface):
        if self.surface != surface:
            self.surface = surface
            self._surface_epoch += 1
            self.changed.emit()

    def _context(self):
        owner = self.owner
        socket = owner._paired_ws
        if not self.surface or not socket or owner.questionBusy or not owner._bootstrap_private:
            return None
        conversation = owner._active_conversation_scope()
        ticket = socket.ticket()
        if conversation is None or ticket is None:
            return None
        settings = getattr(owner.backend, "sharedSettings", None) or {}
        context = settings.get("text_reaction_context", {})
        if (settings.get("available") is not True or settings.get("speaker_available") is not True
                or settings.get("voice_available") is not True or settings.get("operation_pending")
                or settings.get("operation_unknown") or context.get("session_id") != conversation[1]
                or context.get("announcement_output") not in ("ha_speaker", "both")
                or not context.get("generation") or type(context.get("revision")) is not int):
            return None
        hybrid = owner._caps.get("hybrid_transport", {})
        clients = hybrid.get("client_policy", {}) if isinstance(hybrid, dict) else {}
        policy = clients.get(CLIENT_TYPE, {}) if isinstance(clients, dict) else {}
        if (not isinstance(hybrid, dict) or hybrid.get("available") is not True
                or not isinstance(policy, dict) or policy.get("requires_authenticated_tls") is not True
                or not _supports(policy, "commands", EXECUTE)
                or not _supports(policy, "action_operations", MOMENT_SPEAKER_PLAY)):
            return None
        return conversation, ticket, owner._owner_epoch, owner._view_epoch, context["generation"], context["revision"]

    def _scope(self, moment_id):
        context = self._context()
        if context is None:
            return None
        target = None
        if self.surface == "requested":
            replay, target = self.owner._requested_moments.speaker_replay(context[0][1], moment_id) or (None, None)
        else:
            replay = next((moment.get("speaker_replay") for moment in self.owner._moments
                           if moment["moment_id"] == moment_id), None)
        if not replay or self.owner._clock.now() >= replay["deadline"]:
            return None
        source = replay["revision"], replay["text_revision"], replay["fingerprint"]
        return context, moment_id, source, replay["deadline"], target

    def state(self):
        return {"surface": self.surface if self._context() is not None else "",
                "pending": self.pending[1] if self.pending else "",
                "uncertain": [moment_id for moment_id, scope in self.uncertain.items()
                              if scope == self._scope(moment_id)]}

    def play(self, moment_id):
        scope = self._scope(moment_id)
        if scope is None or self.pending is not None or scope == self.uncertain.get(moment_id):
            return
        self.pending = scope
        surface_epoch = self._surface_epoch
        _, session_id = scope[0][0]
        _, device_id, _, _ = scope[0][1]
        payload = {"contract_version": 3, "device_id": device_id, "client_type": CLIENT_TYPE,
                   "reference": {"session_id": session_id, "moment_id": moment_id},
                   "processor": "ha_configured", "target": "ha_speaker", "intent": "manual"}

        def current():
            return surface_epoch == self._surface_epoch and scope == self._scope(moment_id)

        def execute():
            outcome = "session_speaker_replay_unavailable"
            try:
                reply = self.owner._paired_ws.request(MOMENT_SPEAKER_PLAY, payload, write=True, timeout=20,
                                                      current=current) if current() else None
                if reply is not None and reply.status == 200 and reply.body.get("success") is True:
                    descriptor = reply.body.get("session_speech")
                    outcome = "session_speaker_replay_uncertain"
                    if (isinstance(descriptor, dict) and descriptor.get("reference") == payload["reference"]
                            and "audio_reference" not in descriptor and reply.body.get("delivery") == {
                                "ha_speaker": "queued", "local": "not_requested", "audible": "not_proven"}):
                        outcome = "session_speaker_replay_queued"
            except PairedDenied:
                pass
            except PairedWriteUnconfirmed:
                outcome = "session_speaker_replay_uncertain"
            self._result.emit(scope, outcome)

        self.changed.emit()
        self.owner.backend._question_executor.submit(execute)

    def _finish(self, scope, outcome):
        if self.pending != scope:
            return
        self.pending = None
        if outcome == "session_speaker_replay_uncertain":
            now = self.owner._clock.now()
            self.uncertain = {moment_id: value for moment_id, value in self.uncertain.items() if value[3] > now}
            self.uncertain[scope[1]] = scope
        if scope == self._scope(scope[1]):
            backend = self.owner.backend
            backend.showToastForContext(backend.tr_key(outcome), "session")
        self.changed.emit()
