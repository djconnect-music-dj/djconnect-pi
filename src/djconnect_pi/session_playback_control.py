"""Explicit Profile playback intent; one HTTP attempt, no optimistic Runtime."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from re import IGNORECASE, fullmatch
from time import monotonic, sleep
from typing import NamedTuple

from PySide6.QtCore import QCollator, QLocale, QObject, QTimer, Signal, Slot

from .config import effective_session_refresh_seconds
from .i18n import normalize_language, translate
from .session_projection import (
    active_session,
    session_playback,
    timestamp,
    volume_observation,
)
from .session_transport import SessionError, private_scope_allowed

ARTWORK_STATUS_MAX_AGE_SECONDS = 6
ARTWORK_CONFIRMATION_WINDOW = 4
ARTWORK_CONFIRMATION_DELAY = 0.35

OVERLAY_CAPABILITIES = {
    "seek_back_15": "supports_seek",
    "seek_forward_15": "supports_seek",
    "seek_to": "supports_seek",
    "shuffle": "supports_shuffle",
    "repeat": "supports_repeat",
    "toggle_favorite": "supports_favorites",
}
REPEAT_NEXT = {"off": "track", "track": "context", "context": "off"}

COMMANDS = frozenset({"play", "pause", "previous", "next", "save_current_track"})


VOLUME_COMMANDS = frozenset({"volume_read", "set_volume"})
FAVORITE_COMMANDS = frozenset({"favorite_read", "set_favorite"})
OUTPUT_COMMANDS = frozenset({"outputs_read", "set_output"})
PLAYBACK_MODE_COMMANDS = frozenset({"shuffle", "repeat"})
OBSERVED_OVERLAY_COMMANDS = PLAYBACK_MODE_COMMANDS | {"toggle_favorite"}
OBSERVATION_COMMANDS = frozenset({"volume_read", "favorite_read", "outputs_read", "overlay_read"})
OUTPUT_CONFIRMATION_DELAYS = (0, 0.35, 0.70)
MODE_CONFIRMATION_DELAY = 0.35
VOLUME_CONFIRMATION_DELAY = 0.35


def favorite_observation(status, backend):
    """Only strict, mutually consistent current-track favorite observations."""
    caps = status.get("music_backend_capabilities")
    playback = status.get("playback")
    if (backend != "spotify_direct" or not isinstance(caps, dict)
            or caps.get("supports_favorites") is not True or not isinstance(playback, dict)
            or type(playback.get("favorite_status")) is not bool
            or "is_liked" in playback and (type(playback["is_liked"]) is not bool
                                          or playback["is_liked"] != playback["favorite_status"])):
        raise SessionError("unavailable")
    return playback["favorite_status"]


def output_supported(caps, backend):
    return (backend == "spotify_direct" and isinstance(caps, dict)
            and caps.get("supports_outputs") is True
            and caps.get("supports_transfer_or_output_selection") is True)


def output_id(value):
    return (isinstance(value, str) and 1 <= len(value) <= 512 and value == value.strip()
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def output_origin(status, backend):
    playback = status.get("playback")
    device = playback.get("device") if isinstance(playback, dict) else None
    if (not output_supported(status.get("music_backend_capabilities"), backend)
            or not isinstance(device, dict) or not output_id(device.get("id"))
            or device.get("active") is not True or device.get("is_restricted") is not False):
        raise SessionError("unavailable")
    return device["id"]


def output_choices(payload, backend, revision, origin=None, *, allow_no_active=False):
    """Admit only the server's current selectable IDs, never cached fallbacks."""
    rows = payload.get("devices")
    if (not output_supported(payload.get("music_backend_capabilities"), backend)
            or payload.get("music_backend") != backend
            or type(payload.get("music_backend_revision")) is not int
            or payload["music_backend_revision"] != revision
            or payload.get("music_backend_available") is not True
            or payload.get("backend_available") is not True
            or not isinstance(rows, list) or len(rows) > 100):
        raise SessionError("unavailable")
    seen = set()
    choices = []
    active = []
    for row in rows:
        if not isinstance(row, dict) or not output_id(row.get("id")) or row["id"] in seen:
            raise SessionError("unavailable")
        seen.add(row["id"])
        if row.get("cached") is not False or row.get("is_restricted") is not False:
            continue
        if type(row.get("active")) is not bool:
            raise SessionError("unavailable")
        if row["active"]:
            active.append(row["id"])
        name = row.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 256 or any(ord(c) < 32 for c in name):
            raise SessionError("unavailable")
        choice = {"id": row["id"], "name": name, "active": row["active"]}
        if isinstance(row.get("type"), str) and len(row["type"]) <= 32:
            choice["type"] = row["type"]
        volume = row.get("volume_percent")
        if row.get("supports_volume") is True and type(volume) is int and 0 <= volume <= 100:
            choice["volume_percent"] = volume
        choices.append(choice)
    allowed_counts = (0,) if origin == "" else (0, 1) if allow_no_active else (1,)
    if len(active) not in allowed_counts or (origin and active != [origin]) or len(choices) > 32:
        raise SessionError("unavailable")
    return choices


def _named_output(value, from_identifier, active_id):
    name = value.strip() if isinstance(value, str) else ""
    if (from_identifier or name in {"Unknown", active_id}
            or fullmatch("[0-9a-f]{32,}", name.replace("-", ""), IGNORECASE)):
        return ""
    return name


def output_display_name(value, reported, from_identifier, language, *, active_id="", choices=()):
    name = _named_output(value, from_identifier, active_id)
    if name:
        return name
    if output_id(active_id):
        matching = [row for row in choices if isinstance(row, dict) and (row.get("id") or row.get("value")) == active_id
                    and row.get("cached", False) is False]
        if len(matching) == 1:
            row = matching[0]
            name = _named_output(row.get("name"), row.get("name_from_id") is True, active_id)
            if name and len(name) <= 256 and not any(ord(char) < 32 or ord(char) == 127 for char in name):
                return name
    return translate(language, "playback_output_name_unavailable") if reported or (
        isinstance(value, str) and value.strip()) else ""


def sorted_output_choices(choices, language):
    collator = QCollator(QLocale(normalize_language(language)))
    collator.setNumericMode(True)
    return sorted(choices, key=lambda row: (
        row.get("cached") is True,
        collator.sortKey(output_display_name(row["name"], True, row.get("name_from_id") is True, language)),
        row.get("id") or row.get("value") or "",
    ))


def reference(owner):
    cfg = owner.backend.cfg
    playback = session_playback(owner._session)
    if (not owner._foreground or owner.backend.demoMode
            or not private_scope_allowed(owner)
            or getattr(cfg, "music_backend", "") not in {"spotify_direct", "music_assistant"}
            or getattr(cfg, "music_backend_available", False) is not True
            or not playback):
        return None
    return (owner._session["session_id"], playback["item_id"], playback["state"], playback["source_url"],
            cfg.music_backend, getattr(cfg, "music_backend_revision", 0), playback["target_name"])


def qualified_artwork_playing(scope, status):
    if not isinstance(status, dict):
        return None
    _, _, (_, item, _, provider, revision, target), device_id = scope
    playback = status.get("playback")
    device = playback.get("device") if isinstance(playback, dict) else None
    identity = playback.get("uri") if isinstance(playback, dict) else None
    if (status.get("success") is not True or status.get("backend_available") is not True
            or status.get("music_backend_available") is not True or status.get("music_backend") != provider
            or type(status.get("music_backend_revision")) is not int or status["music_backend_revision"] != revision
            or not isinstance(identity, str) or not 1 <= len(identity) <= 2048
            or sha256(identity.strip().encode()).hexdigest()[:24] != item
            or playback.get("has_playback") is not True or type(playback.get("is_playing")) is not bool
            or not isinstance(device, dict) or device.get("id") != device_id
            or device.get("active") is not True or device.get("cached", False) is not False
            or device.get("is_restricted") is True
            or not target or target not in (device_id, device.get("name"))):
        return None
    return playback["is_playing"]


class _PlaybackOutput(NamedTuple):
    device_id: str
    name: str
    status_name: str | None
    item_id: str
    provider: str
    revision: int
    playing: bool


class PlaybackControl(QObject):
    ready = Signal(object)
    volumeRejectionChanged = Signal()
    progressChanged = Signal()
    artworkPresentationChanged = Signal()
    artworkConfirmationReady = Signal(object)
    artworkSkipStatusReady = Signal(object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.visible = False
        self.running = False
        self.closed = False
        self.request = None
        self.status = ""
        self.blocked = False
        self.executor = None
        self.volume = None
        self.volume_serial = 0
        self.volume_status = ""
        self._volume_rejection = None
        self._volume_display = None
        self._volume_write_started = float("-inf")
        self._volume_display_timer = QTimer(self)
        self._volume_display_timer.setSingleShot(True)
        self._volume_display_timer.setInterval(10000)
        self._volume_display_timer.timeout.connect(self._expire_volume_display)
        self.favorite_state = None
        self.favorite_status = ""
        self.outputs = None
        self.outputs_serial = 0
        self.outputs_status = ""
        self._speaker_offer_epoch = 0
        self.favorite_serial = 0
        self.overlay_state = None
        self.overlay_revision = 0
        self._mode_preview = None
        self._mode_preview_timer = QTimer(self)
        self._mode_preview_timer.setSingleShot(True)
        self._mode_preview_timer.setInterval(12000)
        self._mode_preview_timer.timeout.connect(self._expire_mode_preview)
        self._transport_context = None
        self._transport_epoch = 0
        self._seek_refresh_serial = 0
        self._progress_anchor = None
        self._observed_output = None
        self._output_epoch = 0
        self._artwork_feedback = None
        self._artwork_feedback_timer = QTimer(self)
        self._artwork_feedback_timer.setSingleShot(True)
        self._artwork_feedback_timer.timeout.connect(self.clear_artwork_feedback)
        self._artwork_status_context = None
        self._artwork_status_epoch = 0
        self._artwork_status_started = float("-inf")
        self._artwork_status = None
        self._artwork_status_timer = QTimer(self)
        self._artwork_status_timer.setSingleShot(True)
        self._artwork_status_timer.timeout.connect(self._clear_artwork_status)
        self._playback_write_serial = 0
        self._artwork_skip = None
        self._artwork_skip_readback = None
        self._artwork_skip_runtime_retried = False
        self._artwork_skip_runtime_timer = QTimer(self)
        self._artwork_skip_runtime_timer.setSingleShot(True)
        self._artwork_skip_runtime_timer.timeout.connect(self._retry_artwork_skip_runtime)
        self._artwork_skip_serial = 0
        self._artwork_skip_timer = QTimer(self)
        self._artwork_skip_timer.setSingleShot(True)
        self._artwork_skip_timer.timeout.connect(self._clear_artwork_skip)
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(250)
        self._progress_timer.timeout.connect(self.sync_progress)
        self.ready.connect(self.finish)
        self.artworkConfirmationReady.connect(self._apply_artwork_confirmation)
        self.artworkSkipStatusReady.connect(self._apply_artwork_skip_status)

    def valid(self):
        try:
            request = self.request
            return (not self.closed and self.visible and request is not None
                    and not self.owner._connection_offline
                    and self.owner._running_action not in {"start", "end"}
                    and request["binding"] == self.owner.transport.binding()
                    and self._matching_reference(request, reference(self.owner))
                    and ("artwork_scope" not in request or request["artwork_scope"] == self._artwork_scope())
                    and ("speaker_scope" not in request or request["speaker_scope"] == self.speaker_scope())
                    and (request["command"] != "seek_to"
                         or request["value"][1] == getattr(self.owner.backend, "outputDeviceId", ""))
                    and ("mode_output" not in request or request["mode_output"] == self.owner.backend.outputDeviceId)
                    and (request["command"] != "save_current_track" or self.favorite_supported())
                    and (request["command"] not in VOLUME_COMMANDS or self.volume_supported())
                    and (request["command"] not in FAVORITE_COMMANDS or self.favorite_read_supported())
                    and (request["command"] not in OUTPUT_COMMANDS or self.outputs_supported())
                    and (request["command"] not in OVERLAY_CAPABILITIES
                         or request["command"] in self.overlay_commands()))
        except (SessionError, AttributeError, KeyError, TypeError, ValueError, RuntimeError):
            return False

    @staticmethod
    def _matching_reference(request, current):
        expected = request["reference"]
        if "artwork_playing" not in request:
            return current == expected
        return current is not None and current[:2] == expected[:2] and current[3:] == expected[3:]

    def overlay_commands(self):
        cfg = self.owner.backend.cfg
        caps = getattr(cfg, "music_backend_capabilities", {})
        if getattr(cfg, "music_backend", None) != "spotify_direct" or not isinstance(caps, dict):
            return []
        return [command for command, capability in OVERLAY_CAPABILITIES.items() if caps.get(capability) is True]

    def favorite_supported(self):
        caps = getattr(self.owner.backend.cfg, "music_backend_capabilities", {})
        return isinstance(caps, dict) and caps.get("supports_favorites") is True

    def volume_supported(self):
        caps = getattr(self.owner.backend.cfg, "music_backend_capabilities", {})
        return (isinstance(caps, dict) and caps.get("supports_volume") is True
                and not self.volume_rejected(getattr(self.owner.backend, "outputDeviceId", "")))

    def volume_rejected(self, output):
        if self._volume_rejection is None:
            return False
        try:
            binding = self.owner.transport.binding()
        except SessionError:
            return False
        cfg = self.owner.backend.cfg
        return self._volume_rejection == (binding, (cfg.music_backend, cfg.music_backend_revision), output)

    def record_volume_rejection(self, binding, backend_scope, output):
        rejection = (binding, backend_scope, output)
        if self._volume_rejection != rejection:
            self._volume_rejection = rejection
            self.volumeRejectionChanged.emit()

    def volume_valid(self):
        try:
            return (self.volume is not None and not self.closed and self.visible and self.volume_supported()
                    and self.owner._running_action not in {"start", "end"}
                    and self.volume["binding"] == self.owner.transport.binding()
                    and self.volume["reference"] == reference(self.owner))
        except (SessionError, AttributeError, KeyError, TypeError, ValueError, RuntimeError):
            return False

    def favorite_read_supported(self):
        return self.favorite_supported() and getattr(self.owner.backend.cfg, "music_backend", None) == "spotify_direct"

    def favorite_valid(self):
        try:
            return (self.favorite_state is not None and not self.closed and self.visible
                    and self.favorite_read_supported() and self.owner._running_action not in {"start", "end"}
                    and self.favorite_state["binding"] == self.owner.transport.binding()
                    and self.favorite_state["reference"] == reference(self.owner))
        except (SessionError, AttributeError, KeyError, TypeError, ValueError, RuntimeError):
            return False

    def outputs_supported(self):
        return output_supported(getattr(self.owner.backend.cfg, "music_backend_capabilities", None),
                                getattr(self.owner.backend.cfg, "music_backend", None))

    def outputs_valid(self):
        try:
            return (self.outputs is not None and not self.closed and self.visible and self.outputs_supported()
                    and self.owner._running_action not in {"start", "end"}
                    and self.outputs["binding"] == self.owner.transport.binding()
                    and self.outputs["reference"] == reference(self.owner)
                    and ("speaker_scope" not in self.outputs or self.outputs["speaker_scope"] == self.speaker_scope()))
        except (SessionError, AttributeError, KeyError, TypeError, ValueError, RuntimeError):
            return False

    def output_observation(self):
        if not self.outputs_valid():
            return {}
        observation = self.outputs
        choices = deepcopy(observation["choices"])
        origin = observation["origin"]
        if self._volume_rejection == (observation["binding"], observation["reference"][4:6], origin):
            for choice in choices:
                if choice["id"] == origin and choice["active"]:
                    choice.pop("volume_percent", None)
                    break
        return {"choices": choices, "origin": origin, "lease": observation["serial"]}

    def speaker_scope(self):
        playback = getattr(self.owner.backend, "playback", None)
        current = reference(self.owner)
        if (current is None or getattr(playback, "output_device_active", None) is not False
                or not self.owner._view_active or not self.visible or self.owner._connection_offline
                or not getattr(self.owner.backend, "backendAvailable", True)
                or not self.outputs_supported() or not self.owner._composer_supported()
                or self.owner._running_action in {"start", "end"}):
            return None
        uri = playback.uri.strip()
        item = sha256(uri.encode()).hexdigest()[:24] if uri else ""
        if item and item != current[1]:
            return None
        return (self.owner._view_epoch, self._output_epoch, current, item, self._speaker_offer_epoch)

    def admit_speakers(self, binding, scope, choices):
        if scope != self.speaker_scope():
            return
        if choices is None:
            self.outputs_status = "unavailable"
            return
        self.outputs_serial += 1
        self.outputs = {"binding": binding, "reference": scope[2], "speaker_scope": scope,
                        "serial": self.outputs_serial, "origin": "",
                        "choices": sorted_output_choices(choices, binding.language)}
        self.outputs_status = ""

    def cancel_speaker_choice(self):
        self._speaker_offer_epoch += 1
        if self.outputs and "speaker_scope" in self.outputs:
            self.outputs = None
        self.outputs_status = ""

    @staticmethod
    def speaker_choices(response, provider):
        intent = response.get("intent")
        rows = response.get("playback_actions")
        if (not isinstance(intent, dict) or intent.get("intent") != "list_outputs"
                or not isinstance(rows, list) or len(rows) > 32 or response.get("error")):
            return None
        choices = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                return None
            target, name = row.get("device_id"), row.get("device_name")
            if (row.get("kind") != "output" or row.get("command") != "set_output"
                    or row.get("backend") != provider or row.get("active") is not False
                    or not output_id(target) or row.get("value") != target or target in seen
                    or not isinstance(name, str) or not 1 <= len(name.strip()) <= 256
                    or any(ord(char) < 32 for char in name)):
                return None
            seen.add(target)
            choices.append({"id": target, "name": name, "active": False})
        return choices

    def sync(self):
        if self.outputs and not self.outputs_valid():
            self.outputs = None
            self.outputs_status = ""
        if self.favorite_state and not self.favorite_valid():
            self.favorite_state = None
            self.favorite_status = ""
        if self.volume and not self.volume_valid():
            self.volume = None
            self.volume_status = ""
        if self.request and (not self.valid()
                or self._seek_refresh_serial and self._seek_refresh_serial != self.owner._running):
            self.request = None
            self.status = ""
            self._seek_refresh_serial = 0

    def _clear_volume_display(self):
        self._volume_display = None
        self._volume_display_timer.stop()

    def _expire_volume_display(self):
        self._clear_volume_display()
        self.owner.changed.emit()

    def _display_volume(self, percent):
        self._volume_display = {"context": (self.request["reference"], self.request["binding"]),
                                "percent": percent}
        self._volume_display_timer.start()

    def _clear_mode_preview(self):
        self._mode_preview = None
        self._mode_preview_timer.stop()

    def _expire_mode_preview(self):
        self._clear_mode_preview()
        self.owner.changed.emit()

    def output_changed(self):
        command = self.request["command"] if self.request else ""
        if command == "seek_to":
            self.sync()
        current_output = getattr(self.owner.backend, "outputDeviceId", "")
        mode_changed = self._mode_preview is not None and current_output != self._mode_preview["output_id"]
        if mode_changed:
            self._clear_mode_preview()
        if (command == "set_output" and output_id(current_output)
                and current_output not in {self.request["origin"], self.request["value"]}):
            self.request = None
            self.status = ""
        volume_request = self.request is not None and self.request["command"] in VOLUME_COMMANDS
        if self._volume_rejection and output_id(current_output) and current_output != self._volume_rejection[2]:
            self._volume_rejection = None
            self.volumeRejectionChanged.emit()
        self.volume = None
        self.volume_status = ""
        self._clear_volume_display()
        if volume_request:
            self.request = None

    def hide(self, *, reset=False, keep_volume_display=False):
        self._transport_context = None
        self.overlay_state = None
        self._clear_mode_preview()
        self.outputs = None
        self.outputs_status = ""
        self.favorite_state = None
        self.favorite_status = ""
        self.volume = None
        self.volume_status = ""
        if not keep_volume_display:
            self._clear_volume_display()
        self.request = None
        self._seek_refresh_serial = 0
        if reset:
            self.blocked = False
        self.status = "uncertain" if self.blocked else ""

    def set_visible(self, value):
        self.visible = bool(value)
        if not self.visible:
            self.hide()
            self.clear_artwork_presentation()
        self.sync_progress()
        self.sync_artwork_presentation()

    def _playback_output_scope(self):
        backend = self.owner.backend
        playback = getattr(backend, "playback", None)
        if (getattr(playback, "output_device_active", False) is not True
                or not output_id(playback.output_device_id)
                or not isinstance(playback.uri, str) or not playback.uri.strip()):
            return None
        item = sha256(playback.uri.strip().encode()).hexdigest()[:24]
        return _PlaybackOutput(playback.output_device_id, playback.output_device, playback.output_device_status_name, item,
                               getattr(backend.cfg, "music_backend", ""), getattr(backend.cfg, "music_backend_revision", 0),
                               playback.is_playing)

    def playback_output_ticket(self):
        output = self._playback_output_scope()
        return (output, self._output_epoch) if output else None

    def _progress_scope(self):
        if (self.closed or not self.visible or not self.owner._view_active or self.owner._connection_offline
                or not getattr(self.owner.backend, "backendAvailable", True)):
            return None
        current = reference(self.owner)
        output = self.playback_output_ticket()
        playback = session_playback(self.owner._session)
        if current is None or output is None or current[2] != "playing" or "position_ms" not in playback:
            return None
        device = output[0]
        if (device.playing is not True or current[1] != device.item_id or current[4:6] != (device.provider, device.revision)
                or not current[6] or current[6] not in (device.device_id, device.name, device.status_name)):
            return None
        try:
            binding = self.owner.transport.binding()
        except SessionError:
            return None
        return binding, current, output, playback["position_ms"], playback["duration_ms"]

    def record_progress(self, binding, receipt):
        self._progress_anchor = None
        if receipt is None:
            return
        scope = self._progress_scope()
        if scope is None or (binding, receipt[0]) != (scope[0], scope[2]):
            return
        _, observed_at, observed_utc = receipt
        updated_at = timestamp(self.owner._session["broadcast"]["playback"].get("updated_at"))
        age = observed_utc - updated_at
        if -2 <= age < self._progress_max_age():
            # Core stamps the position when it publishes it. Repeated reads of
            # that position keep the original deadline, even if a reply is slow.
            self._progress_anchor = (scope, observed_at - max(0, age))

    def _progress_max_age(self):
        return min(effective_session_refresh_seconds(self.owner.backend.cfg) + 1, 16)

    def progress_position(self):
        anchor = self._progress_anchor
        if not anchor or anchor[0] != self._progress_scope():
            return -1
        position, duration = anchor[0][-2:]
        elapsed_ms = int(min(max(0, monotonic() - anchor[1]), self._progress_max_age()) * 1000)
        return min(duration, position + elapsed_ms)

    @Slot()
    def sync_progress(self):
        output = self._playback_output_scope()
        if output != self._observed_output:
            self._observed_output = output
            self._output_epoch += 1
        position = self.progress_position()
        anchor = self._progress_anchor
        if position < 0:
            self._progress_anchor = None
        if (position >= 0 and position < anchor[0][-1]
                and monotonic() - anchor[1] < self._progress_max_age()):
            if not self._progress_timer.isActive():
                self._progress_timer.start()
        else:
            self._progress_timer.stop()
        self.progressChanged.emit()

    def snapshot(self):
        self.sync()
        context = None
        try:
            current = reference(self.owner) if self.visible else None
            if current:
                context = (current, self.owner.transport.binding())
        except SessionError:
            pass
        online_context = None if self.owner._connection_offline else context
        # Expose only a generation, never the credentials in the binding.
        if online_context != self._transport_context:
            self._transport_context = online_context
            self._transport_epoch += 1
        available = context is not None
        overlay_commands = self.overlay_commands() if available and current[6] else []
        if self.overlay_state and (
                self.overlay_state["context"] != context
                or self.overlay_state["output_id"] != self.owner.backend.outputDeviceId):
            self.overlay_state = None
        overlay_state = ({mode: self.overlay_state[mode] for mode in OBSERVED_OVERLAY_COMMANDS.intersection(overlay_commands)
                  if mode in self.overlay_state} if self.overlay_state else {})
        if self._mode_preview and (self._mode_preview["context"] != online_context
                or self._mode_preview["output_id"] != self.owner.backend.outputDeviceId
                or self._mode_preview["command"] not in overlay_commands):
            self._clear_mode_preview()
        overlay_preview = ({self._mode_preview["command"]: self._mode_preview["target"]}
                           if self._mode_preview else {})
        repeat = overlay_preview.get("repeat", overlay_state.get("repeat"))
        if self._volume_display and (self._volume_display["context"] != context or not self.volume_supported()):
            self._clear_volume_display()
        busy = bool(self.running or self.owner._running and not self.owner._passive_runtime_poll
                    or self.owner._question_running or self.owner._artwork_prepare.running
                    or getattr(getattr(self.owner, "_archive_delete", None), "running", False))
        pending_command = self.request["command"] if self.running and self.request else ""
        sending = self.running and pending_command != "overlay_read" and self.valid()
        seek_preview = (self.request["value"][0] if self.request and self.request["command"] == "seek_to"
                        and (sending or self.status == "accepted") else -1)
        return {"available": available, "enabled": online_context is not None and not busy and not self.blocked,
                "speaker_choice_available": self.speaker_scope() is not None,
                "transport_epoch": self._transport_epoch if online_context is not None else 0,
                "overlay_commands": overlay_commands,
                "overlay_state": overlay_state, "overlay_output": self.overlay_state["output_id"] if overlay_state else "",
                "overlay_preview": overlay_preview,
                "overlay_preview_output": self._mode_preview["output_id"] if self._mode_preview else "",
                "next_repeat_mode": REPEAT_NEXT.get(repeat, ""),
                "overlay_revision": self.overlay_revision,
                "favorite": self.favorite_read_supported(), "running": self.running,
                "favorite_observation": {"liked": self.favorite_state["liked"], "lease": self.favorite_state["serial"]} if self.favorite_valid() else {},
                "favorite_status": self.favorite_status,
                "outputs_supported": self.outputs_supported(),
                "outputs": self.output_observation(),
                "outputs_status": self.outputs_status,
                "reading_outputs": bool(self.running and self.request and self.request["command"] == "outputs_read"),
                "reading_favorite": bool(self.running and self.request and self.request["command"] == "favorite_read"),
                "toggling_favorite": pending_command == "toggle_favorite",
                "pending_command": pending_command,
                "pending_seek_position_ms": seek_preview,
                "volume_supported": self.volume_supported(),
                "volume": {**self.volume["observation"], "lease": self.volume["serial"]} if self.volume_valid() else {},
                "display_volume_percent": self._volume_display["percent"] if self._volume_display else None,
                "pending_volume_percent": self.request["value"] if sending and pending_command == "set_volume" else None,
                "volume_status": self.volume_status,
                "reading_volume": bool(self.running and self.request and self.request["command"] == "volume_read"),
                "status": "sending" if sending else "uncertain" if self.blocked else self.status}

    def start(self, session_id, item_id, command, *, transport_epoch=None):
        if not isinstance(command, str) or command == "seek_to" or (command not in COMMANDS and command not in OVERLAY_CAPABILITIES):
            return False
        return self._start(session_id, item_id, command, transport_epoch=transport_epoch)

    def _artwork_scope(self):
        ticket = self.playback_output_ticket()
        if not self.owner._view_active or ticket is None:
            return None
        return self.owner._view_epoch, ticket

    def _artwork_feedback_scope(self):
        if (self.closed or not self.visible or not self.owner._view_active or self.owner._connection_offline
                or not getattr(self.owner.backend, "backendAvailable", True)
                or self.owner._running_action in {"start", "end"}):
            return None
        current = reference(self.owner)
        output = self._playback_output_scope()
        if current is None or output is None or current[1] != output.item_id:
            return None
        try:
            binding = self.owner.transport.binding()
        except SessionError:
            return None
        # A play/pause readback may change the state without changing the feedback target.
        return binding, self.owner._view_epoch, (*current[:2], *current[3:]), output[:-1]

    def artwork_feedback(self):
        feedback = self._artwork_feedback
        return feedback[1] if feedback and feedback[0] == self._artwork_feedback_scope() else ""

    @Slot()
    def sync_artwork_presentation(self):
        context = self._artwork_status_scope()
        if context != self._artwork_status_context:
            self._artwork_status_context = context
            self._artwork_status_epoch += 1
            self._artwork_status_started = float("-inf")
            self._clear_artwork_status()
        if self._artwork_feedback and not self.artwork_feedback():
            self.clear_artwork_feedback()
        if self._artwork_skip and not self.artwork_resume_suppressed():
            self._clear_artwork_skip()
        if self._artwork_skip_readback and not self._artwork_skip_readback_current(self._artwork_skip_readback):
            self._artwork_skip_readback = None
            self._artwork_skip_runtime_timer.stop()

    @Slot()
    def clear_artwork_feedback(self):
        if self._artwork_feedback is None:
            return
        self._artwork_feedback = None
        self._artwork_feedback_timer.stop()
        self.artworkPresentationChanged.emit()

    def _show_artwork_feedback(self, command):
        scope = self._artwork_feedback_scope()
        if scope is not None:
            self._artwork_feedback = (scope, command)
            self._artwork_feedback_timer.start(2000 if command == "pause" else 850)
            self.artworkPresentationChanged.emit()

    def _artwork_skip_scope(self):
        backend = self.owner.backend
        playback = getattr(backend, "playback", None)
        session = self.owner._session
        if (self.closed or not self.visible or not self.owner._view_active or not self.owner._foreground
                or self.owner._connection_offline or backend.demoMode
                or not getattr(backend, "backendAvailable", True)
                or getattr(backend.cfg, "music_backend_available", None) is not True
                or self.owner._running_action in {"start", "end"}
                or session.get("runtime_state") != "active" or not private_scope_allowed(self.owner)
                or getattr(playback, "output_device_active", None) is not True
                or not output_id(playback.output_device_id)):
            return None
        try:
            binding = self.owner.transport.binding()
        except SessionError:
            return None
        # A skip may replace the track while the same Session and output remain active.
        return (binding, self.owner._view_epoch, session["session_id"], playback.output_device_id,
                getattr(backend.cfg, "music_backend", ""), getattr(backend.cfg, "music_backend_revision", 0))

    def artwork_resume_suppressed(self):
        return self._artwork_skip is not None and self._artwork_skip[1] == self._artwork_skip_scope()

    def _begin_artwork_skip(self):
        scope = self._artwork_skip_scope()
        if scope is None:
            return None
        self._artwork_skip_serial += 1
        ticket = self._artwork_skip_serial
        self._artwork_skip = (ticket, scope)
        # A missing callback cannot leave the cover in the transition indefinitely.
        self._artwork_skip_timer.start(6000)
        self.artworkPresentationChanged.emit()
        return ticket

    @Slot()
    def _clear_artwork_skip(self):
        if self._artwork_skip is None:
            return
        self._artwork_skip = None
        self._artwork_skip_timer.stop()
        self.artworkPresentationChanged.emit()

    def clear_artwork_presentation(self):
        self.clear_artwork_feedback()
        self._clear_artwork_skip()
        self.sync_artwork_presentation()

    def _artwork_status_scope(self):
        context = self._artwork_feedback_scope()
        if context is not None:
            binding, view_epoch, session, output = context
            return binding, view_epoch, session, output[0]
        return None

    def artwork_status_ticket(self):
        scope = self._artwork_status_scope()
        if scope is not None and scope == self._artwork_status_context:
            return scope, self._artwork_status_epoch
        return None

    @Slot(object, float, float, object)
    def record_artwork_status(self, ticket, started, observed, status):
        if ticket != self.artwork_status_ticket() or ticket is None or started <= self._artwork_status_started:
            return
        self._artwork_status_started = started
        now = monotonic()
        age = now - started
        playing = qualified_artwork_playing(ticket[0], status)
        if not 0 <= age < ARTWORK_STATUS_MAX_AGE_SECONDS or not started <= observed <= now or playing is None:
            self._clear_artwork_status()
            return
        try:
            percent = volume_observation(status, status["music_backend"])["percent"]
        except SessionError:
            percent = -1
        self._artwork_status = (ticket, started, playing, percent)
        self._artwork_status_timer.start(max(1, int((ARTWORK_STATUS_MAX_AGE_SECONDS - age) * 1000)))
        self.artworkPresentationChanged.emit()

    def _confirm_artwork_toggle(self, ticket, serial, binding, expected, accepted_at):
        deadline = accepted_at + ARTWORK_CONFIRMATION_WINDOW
        for delay in (0, ARTWORK_CONFIRMATION_DELAY):
            if delay:
                sleep(delay)
            started = monotonic()
            if (started >= deadline or serial != self._playback_write_serial
                    or ticket != self.artwork_status_ticket()):
                return
            previous = self._artwork_status
            if previous and previous[0] == ticket and previous[1] >= accepted_at and previous[2] is expected:
                return  # The regular status reader already confirmed this write.
            timeout = min(1.5, (deadline - started) / 2)
            try:
                status = self.owner.transport.playback_status(binding, timeout=(min(1.0, timeout), timeout))
            except SessionError:
                return
            observed = monotonic()
            if (observed >= deadline or serial != self._playback_write_serial
                    or ticket != self.artwork_status_ticket()):
                return
            playing = qualified_artwork_playing(ticket[0], status)
            if playing is None:
                return
            if playing is expected:
                self.artworkConfirmationReady.emit((serial, ticket, started, observed, status, deadline))
                return

    @Slot(object)
    def _apply_artwork_confirmation(self, result):
        serial, ticket, started, observed, status, deadline = result
        if serial == self._playback_write_serial and monotonic() < deadline:
            self.record_artwork_status(ticket, started, observed, status)

    def _artwork_skip_readback_current(self, readback):
        serial, scope, _, accepted_at = readback
        return (serial == self._playback_write_serial and monotonic() < accepted_at + ARTWORK_CONFIRMATION_WINDOW
                and scope is not None and scope == self._artwork_skip_scope())

    def admit_artwork_skip_runtime(self, *, retry_if_unchanged=True):
        readback = self._artwork_skip_readback
        current = reference(self.owner)
        if not readback or not current or not self._artwork_skip_readback_current(readback):
            return
        _, scope, old_item, accepted_at = readback
        item = current[1]
        if item == old_item:
            if retry_if_unchanged and not self._artwork_skip_runtime_retried:
                self._artwork_skip_runtime_retried = True
                self._artwork_skip_runtime_timer.start(int(ARTWORK_CONFIRMATION_DELAY * 1000))
            return
        self._artwork_skip_readback = None
        self._artwork_skip_runtime_timer.stop()
        backend = self.owner.backend
        has_status = getattr(backend, "has_artwork_skip_status", None)
        binding, view_epoch, _, output, _, _ = scope
        subject = (binding, view_epoch, (*current[:2], *current[3:]), output)
        if has_status is None or has_status(accepted_at, subject):
            return
        self.executor.submit(lambda: self._read_artwork_skip_status(readback, subject))

    @Slot()
    def _retry_artwork_skip_runtime(self):
        readback = self._artwork_skip_readback
        if readback and self._artwork_skip_readback_current(readback):
            self.owner.refresh()

    def _artwork_skip_subject_current(self, readback, subject):
        current = reference(self.owner)
        return (self._artwork_skip_readback_current(readback) and current is not None
                and (*current[:2], *current[3:]) == subject[2])

    def _read_artwork_skip_status(self, readback, subject):
        binding, view_epoch, session, output = subject
        _, _, old_item, accepted_at = readback
        old_subject = (binding, view_epoch, (session[0], old_item, *session[2:]), output)
        deadline = accepted_at + ARTWORK_CONFIRMATION_WINDOW
        for delay in (0, ARTWORK_CONFIRMATION_DELAY):
            if delay:
                sleep(delay)
            started = monotonic()
            if started >= deadline or not self._artwork_skip_subject_current(readback, subject):
                return
            if self.owner.backend.has_artwork_skip_status(accepted_at, subject):
                return
            timeout = min(1.5, (deadline - started) / 2)
            try:
                status = self.owner.transport.playback_status(binding, timeout=(min(1.0, timeout), timeout))
            except SessionError:
                return
            if not self._artwork_skip_subject_current(readback, subject):
                return
            if qualified_artwork_playing(subject, status) is not None:
                try:
                    self.artworkSkipStatusReady.emit((readback, subject, started, status))
                except RuntimeError:
                    pass
                return
            if qualified_artwork_playing(old_subject, status) is None:
                return

    @Slot(object)
    def _apply_artwork_skip_status(self, result):
        readback, subject, started, status = result
        if self._artwork_skip_subject_current(readback, subject):
            self.owner.backend.apply_artwork_skip_status(started, status)

    @Slot()
    def _clear_artwork_status(self):
        if self._artwork_status is None:
            return
        self._artwork_status = None
        self._artwork_status_timer.stop()
        self.artworkPresentationChanged.emit()

    def _current_artwork_status(self):
        status = self._artwork_status
        if (status and status[0] == self.artwork_status_ticket()
                and 0 <= monotonic() - status[1] < ARTWORK_STATUS_MAX_AGE_SECONDS):
            return status
        return None

    def _artwork_observed_playing(self):
        status = self._current_artwork_status()
        return status[2] if status else None

    def observed_session_volume(self):
        # This is a label value. A volume edit still requires the separate observation lease.
        status = self._current_artwork_status()
        if status and status[1] > self._volume_write_started and self.volume_supported():
            return status[3]
        return -1

    def artwork_toggle_command(self):
        playing = self._artwork_observed_playing()
        return "" if playing is None else "pause" if playing else "play"

    def _finish_artwork_skip(self, ticket, error):
        if self._artwork_skip is None or self._artwork_skip[0] != ticket:
            return
        if not self.artwork_resume_suppressed() or error not in (None, "uncertain"):
            self._clear_artwork_skip()
        else:
            self._artwork_skip_timer.start(3000)

    def artwork_command(self, session_id, item_id, command, transport_epoch, expected_output):
        scope = self._artwork_scope()
        if (scope is None or command not in {"play", "pause", "next", "previous"}
                or type(transport_epoch) is not int or transport_epoch <= 0):
            return False
        _, (output, _) = scope
        if (expected_output, item_id) != (output.device_id, output.item_id):
            return False
        return self._start(session_id, item_id, command, transport_epoch=transport_epoch, artwork_scope=scope)

    def seek_to(self, session_id, item_id, transport_epoch, target_ms, expected_output):
        duration = session_playback(self.owner._session).get("duration_ms", 0)
        if (type(transport_epoch) is not int or transport_epoch <= 0 or not output_id(expected_output)
                or expected_output != getattr(self.owner.backend, "outputDeviceId", "")
                or type(target_ms) is not int or not 0 <= target_ms <= duration or duration <= 0):
            return False
        return self._start(session_id, item_id, "seek_to",
                           value=(target_ms, expected_output), transport_epoch=transport_epoch)

    def overlay_observation_changed(self, uri, origin):
        """Withdraw a possibly stale value and let the open controls request an isolated read."""
        if (self.closed or not self.visible or not output_id(origin)
                or origin != self.owner.backend.outputDeviceId
                or not OBSERVED_OVERLAY_COMMANDS.intersection(self.overlay_commands())):
            return False
        current = reference(self.owner)
        if not current or not current[6] or sha256(uri.strip().encode()).hexdigest()[:24] != current[1]:
            return False
        self.overlay_state = None
        self.overlay_revision += 1
        return True

    def read_overlay(self, session_id, item_id, transport_epoch, expected_output):
        if (not output_id(expected_output) or expected_output != self.owner.backend.outputDeviceId
                or not OBSERVED_OVERLAY_COMMANDS.intersection(self.overlay_commands())):
            return False
        return self._start(session_id, item_id, "overlay_read",
                           value=expected_output, transport_epoch=transport_epoch)

    def read_volume(self, session_id, item_id):
        if not self.volume_supported():
            return False
        return self._start(session_id, item_id, "volume_read")

    def set_volume(self, session_id, item_id, lease, value):
        if (type(value) is not int or not 0 <= value <= 60 or type(lease) is not int
                or not self.volume_valid() or self.volume["serial"] != lease
                or value == self.volume["observation"]["percent"]):
            return False
        return self._start(session_id, item_id, "set_volume", value=value)

    def read_favorite(self, session_id, item_id):
        if not self.favorite_read_supported():
            return False
        return self._start(session_id, item_id, "favorite_read")

    def set_favorite(self, session_id, item_id, lease, value):
        if (type(value) is not bool or type(lease) is not int or not self.favorite_valid()
                or self.favorite_state["serial"] != lease or value == self.favorite_state["liked"]):
            return False
        return self._start(session_id, item_id, "set_favorite", value=value)

    def read_outputs(self, session_id, item_id):
        if not self.outputs_supported():
            return False
        return self._start(session_id, item_id, "outputs_read")

    def set_output(self, session_id, item_id, lease, target):
        if (type(lease) is not int or not output_id(target) or not self.outputs_valid()
                or self.outputs["serial"] != lease or target == self.outputs["origin"]
                or not any(row["id"] == target for row in self.outputs["choices"])):
            return False
        return self._start(session_id, item_id, "set_output", value=target,
                           speaker_scope=self.outputs.get("speaker_scope"))

    def _start(self, session_id, item_id, command, *, value=None, transport_epoch=None,
               artwork_scope=None, speaker_scope=None):
        if self.closed:
            return False
        state = self.snapshot()
        if (not state["enabled"] or (transport_epoch is not None
                and transport_epoch != state["transport_epoch"])):
            return False
        current = reference(self.owner)
        artwork_playing = (self._artwork_observed_playing()
                           if artwork_scope is not None and command in {"play", "pause"} else None)
        playing = artwork_playing if artwork_playing is not None else current and current[2] == "playing"
        if (current is None or current[:2] != (session_id, item_id)
                or command in OVERLAY_CAPABILITIES and command not in state["overlay_commands"]
                or command in state["overlay_preview"]
                or command == "save_current_track" and not self.favorite_supported()
                or command == "play" and playing
                or command == "pause" and not playing):
            return False
        try:
            binding = self.owner.transport.binding()
        except SessionError:
            return False
        if self.owner._passive_runtime_poll:
            if command == "overlay_read":
                return False
            # A user action rechecks Runtime and ordinary owner status independently.
            # Supersede the old passive response so it cannot overwrite the readback.
            self.owner._set_running()
        self.request = {"binding": binding, "reference": current, "command": command}
        if artwork_scope is not None:
            self.request["artwork_scope"] = artwork_scope
        if artwork_playing is not None:
            self.request["artwork_playing"] = artwork_playing
        if speaker_scope is not None:
            self.request["speaker_scope"] = speaker_scope
        if command != "overlay_read":
            self._clear_mode_preview()
        if command in OBSERVED_OVERLAY_COMMANDS:
            mode_output = getattr(self.owner.backend, "outputDeviceId", "")
            if output_id(mode_output):
                self.request["mode_output"] = mode_output
        if command == "toggle_favorite" and command in state["overlay_state"]:
            self.request["previous_favorite"] = state["overlay_state"][command]
        if command in PLAYBACK_MODE_COMMANDS and command in state["overlay_state"]:
            previous = state["overlay_state"][command]
            self.request["previous_mode"] = previous
            self._mode_preview = {
                "context": (current, binding), "output_id": mode_output, "command": command,
                "target": not previous if command == "shuffle" else REPEAT_NEXT[previous],
                "previous": previous, "accepted": False,
            }
            self._mode_preview_timer.start()
        if command == "volume_read":
            self.request["rejected_output"] = self._volume_rejection
        if command == "set_volume":
            self.request.update(value=value, volume=deepcopy(self.volume["observation"]))
            self._volume_write_started = monotonic()
        if command == "set_favorite":
            self.request.update(value=value, liked=self.favorite_state["liked"])
        if command == "set_output":
            self.request.update(value=value, origin=self.outputs["origin"])
        if command in {"seek_to", "overlay_read"}:
            self.request["value"] = value
        if command == "overlay_read":
            self.request["overlay_revision"] = self.overlay_revision
            preview = self._mode_preview
            if preview and preview["accepted"] and preview["output_id"] == value:
                self.request["mode_readback"] = preview["command"], preview["previous"]
        if command in OBSERVED_OVERLAY_COMMANDS or command == "set_output":
            self.overlay_revision += 1
            if command not in PLAYBACK_MODE_COMMANDS:
                self.overlay_state = None
        if command != "overlay_read":
            self.outputs = None
            self.outputs_status = ""
            self.volume = None
            self.volume_status = ""
            self._clear_volume_display()
            self.favorite_state = None
            self.favorite_status = ""
            self.status = ""
        request = deepcopy(self.request)
        self.running = True
        if command in {"play", "pause", "next", "previous", "set_output"}:
            self._playback_write_serial += 1
        write_serial = self._playback_write_serial
        confirmation = (self.artwork_status_ticket()
                        if artwork_scope is not None and command in {"play", "pause"} else None)
        artwork_skip_ticket = None
        artwork_skip_scope = None
        if artwork_scope is not None:
            self._show_artwork_feedback(command)
            if command in {"next", "previous"}:
                artwork_skip_ticket = self._begin_artwork_skip()
                artwork_skip_scope = self._artwork_skip_scope()
            else:
                self._clear_artwork_skip()
        self.owner.changed.emit()

        def worker():
            result = {"artwork_command": True} if artwork_scope is not None else {}
            accepted_at = None
            if artwork_skip_ticket is not None:
                result["artwork_skip_ticket"] = artwork_skip_ticket
            try:
                playback, status, observed = self._fresh_playback(request, result)
                # Existing global command semantics: no invented Session/item/output CAS fields.
                if command in OVERLAY_CAPABILITIES:
                    if self._run_overlay_adjustment(binding, request, playback, status, observed) is False:
                        result["unchanged"] = True
                elif command == "overlay_read":
                    result["overlay_state"] = self._read_overlay(request, result, playback, status, observed)
                elif command in OUTPUT_COMMANDS:
                    origin = "" if "speaker_scope" in request else output_origin(status, request["reference"][4])
                    if command == "set_output" and origin != request["origin"]:
                        raise SessionError("context_changed")
                    inventory = self.owner.transport.playback_outputs(binding)
                    if not self.valid() or self.request != request:
                        raise SessionError("context_changed")
                    choices = output_choices(inventory, request["reference"][4], request["reference"][5], origin)
                    if command == "outputs_read":
                        result.update(origin=origin, choices=choices)
                    else:
                        if not any(row["id"] == request["value"] for row in choices):
                            raise SessionError("context_changed")
                        if not self.valid() or self.request != request:
                            raise SessionError("context_changed")
                        self.owner.transport.playback_output(binding, request["value"], request["reference"][2] == "playing")
                        choices = self._confirm_output(binding, request)
                        result.update(origin=request["value"], choices=choices)
                elif command in FAVORITE_COMMANDS:
                    liked = favorite_observation(status, request["reference"][4])
                    if command == "favorite_read":
                        result["liked"] = liked
                    else:
                        if liked != request["liked"] or not self.valid() or self.request != request:
                            raise SessionError("context_changed")
                        self.owner.transport.playback_favorite(binding, request["value"])
                elif command in VOLUME_COMMANDS:
                    observation = volume_observation(status, request["reference"][4])
                    if command == "volume_read":
                        if request["rejected_output"] == (binding, request["reference"][4:6], observation["output_id"]):
                            raise SessionError("volume_unsupported")
                        result["volume"] = observation
                    else:
                        previous = request["volume"]
                        if any(observation[key] != previous[key] for key in ("output_id", "percent")):
                            raise SessionError("context_changed")
                        if not self.valid() or self.request != request:
                            raise SessionError("context_changed")
                        self.owner.transport.playback_volume(
                            binding, request["value"], request["reference"][4],
                            scope_current=lambda: self.valid() and self.request == request)
                        confirmed_volume = self._confirm_volume(request, result)
                        if confirmed_volume is not None:
                            result["confirmed_volume"] = confirmed_volume
                else:
                    selected_output = getattr(self.owner.backend, "outputDeviceId", "")
                    reply = self.owner.transport.playback_command(
                        binding, command, scope_current=lambda: self.valid() and self.request == request
                        and selected_output == getattr(self.owner.backend, "outputDeviceId", ""))
                    if confirmation and isinstance(reply, dict) and reply.get("success") is True:
                        accepted_at = monotonic()
                    if artwork_skip_scope and isinstance(reply, dict) and reply.get("success") is True:
                        result["artwork_skip_readback"] = (write_serial, artwork_skip_scope, item_id, monotonic())
            except SessionError as exc:
                result["error"] = exc.category
            except Exception:  # noqa: BLE001 - a failed write callback cannot be retried or report success.
                result["error"] = "uncertain"
            try:
                self.ready.emit(result)
                if accepted_at is not None:
                    self._confirm_artwork_toggle(confirmation, write_serial, binding, command == "play", accepted_at)
            except RuntimeError:
                pass
        if self.executor is None:
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="djconnect-playback-intent")
        self.executor.submit(worker)
        return True

    def _fresh_playback(self, request, result):
        binding = request["binding"]
        expected = request["reference"]
        if not self.valid() or self.request != request:
            raise SessionError("context_changed")
        fresh = active_session(self.owner.transport.active(binding, isolated=True))
        if not self.valid() or self.request != request:
            raise SessionError("context_changed")
        if fresh.get("session_id") != expected[0] or fresh.get("runtime_state") != "active":
            result["withdraw_session"] = True
            raise SessionError("context_changed")
        playback = session_playback(fresh)
        playing_state = playback.get("state")
        if ((playback.get("item_id"), playback.get("source_url")) != (expected[1], expected[3])
                or playing_state not in {"playing", "paused"}
                or ("artwork_playing" not in request and playing_state != expected[2])):
            raise SessionError("context_changed")
        # Resolve current owner backend/capabilities; persisted UI metadata grants no write.
        status = self.owner.transport.playback_status(binding)
        if not self.valid() or self.request != request:
            raise SessionError("context_changed")
        caps = status.get("music_backend_capabilities")
        observed = status.get("playback")
        identity = observed.get("uri") if isinstance(observed, dict) else None
        if "speaker_scope" in request:
            device = observed.get("device") if isinstance(observed, dict) else None
            if (not isinstance(observed, dict)
                    or playback.get("target_name", "") != expected[6]
                    or device is not None and (not isinstance(device, dict) or device.get("active") is not False)
                    or identity not in ("", None) and (not isinstance(identity, str) or len(identity) > 2048
                        or sha256(identity.strip().encode()).hexdigest()[:24] != expected[1])):
                raise SessionError("context_changed")
        elif (not isinstance(identity, str) or not 1 <= len(identity) <= 2048
                or observed.get("has_playback") is not True
                or type(observed.get("is_playing")) is not bool
                or observed["is_playing"] != request.get("artwork_playing", expected[2] == "playing")
                or sha256(identity.strip().encode()).hexdigest()[:24] != expected[1]):
            raise SessionError("context_changed")
        # A known Runtime speaker must describe the same fresh, uncached output
        # before showing or changing its volume or opening a transfer inventory.
        if (expected[6] and "speaker_scope" not in request
                and request["command"] in VOLUME_COMMANDS | OUTPUT_COMMANDS):
            device = observed.get("device")
            if (not isinstance(device, dict) or device.get("cached", False) is not False
                    or playback.get("target_name") != expected[6]
                    or expected[6] not in (device.get("id"), device.get("name"))):
                raise SessionError("context_changed")
        if "artwork_scope" in request:
            device = observed.get("device")
            _, (output, _) = request["artwork_scope"]
            if (not isinstance(device, dict) or device.get("active") is not True
                    or device.get("id") != output.device_id
                    or device.get("is_restricted") is True or device.get("cached", False) is not False
                    or playback.get("target_name", "") != expected[6]):
                raise SessionError("context_changed")
        if (status.get("music_backend") != expected[4]
                or type(status.get("music_backend_revision")) is not int or status["music_backend_revision"] != expected[5]
                or status.get("music_backend_available") is not True or status.get("backend_available") is not True
                or request["command"] == "save_current_track"
                and (not isinstance(caps, dict) or caps.get("supports_favorites") is not True)):
            raise SessionError("unavailable")
        return playback, status, observed

    def _overlay_observation(self, request, playback, status, observed):
        if self._overlay_device(request, playback, observed)["id"] != request["value"]:
            raise SessionError("context_changed")
        state = {}
        caps = status.get("music_backend_capabilities")
        if isinstance(caps, dict):
            shuffle = observed.get("shuffle")
            repeat = observed.get("repeat_state")
            if caps.get("supports_shuffle") is True and type(shuffle) is bool:
                state["shuffle"] = shuffle
            if caps.get("supports_repeat") is True and isinstance(repeat, str) and repeat in REPEAT_NEXT:
                state["repeat"] = repeat
        try:
            state["toggle_favorite"] = favorite_observation(status, request["reference"][4])
        except SessionError:
            pass
        return state

    def _read_overlay(self, request, result, playback, status, observed):
        state = self._overlay_observation(request, playback, status, observed)
        if "mode_readback" not in request or self._mode_preview is None:
            return state
        mode, previous = request["mode_readback"]
        if state.get(mode) != previous:
            return state
        sleep(MODE_CONFIRMATION_DELAY)
        if self._mode_preview is None or request["overlay_revision"] != self.overlay_revision:
            return state
        playback, status, observed = self._fresh_playback(request, result)
        return self._overlay_observation(request, playback, status, observed)

    def _confirm_output(self, binding, request):
        for delay in OUTPUT_CONFIRMATION_DELAYS:
            if delay:
                sleep(delay)
            if not self.valid() or self.request != request:
                raise SessionError("context_changed")
            try:
                inventory = self.owner.transport.playback_outputs(binding)
                choices = output_choices(inventory, *request["reference"][4:6],
                                         allow_no_active="speaker_scope" in request)
            except SessionError as exc:
                if exc.category in {"context_changed", "denied", "unpaired"}:
                    raise
                return None
            if not self.valid() or self.request != request:
                raise SessionError("context_changed")
            active = next((row["id"] for row in choices if row["active"]), "")
            if active == request["value"]:
                return choices
            if active != request["origin"]:
                return None
        return None

    def _confirm_volume(self, request, result):
        previous = request["volume"]
        for attempt in range(2):
            if attempt:
                sleep(VOLUME_CONFIRMATION_DELAY)
            try:
                _, readback, _ = self._fresh_playback(request, result)
                volume = volume_observation(readback, request["reference"][4])
            except SessionError as exc:
                if exc.category in {"denied", "unpaired"} or result.get("withdraw_session"):
                    raise
                return None
            if volume["output_id"] != previous["output_id"]:
                return None
            if attempt or volume["percent"] != previous["percent"]:
                return volume["percent"]
        return None

    @staticmethod
    def _overlay_device(request, playback, observed):
        target = request["reference"][6]
        device = observed.get("device")
        if (not target or playback.get("target_name") != target
                or not isinstance(device, dict) or not output_id(device.get("id"))
                or device.get("name") != target
                or device.get("active") is not True or device.get("is_restricted") is not False):
            raise SessionError("unavailable")
        return device

    def _run_overlay_adjustment(self, binding, request, playback, status, observed):
        command = request["command"]
        backend = request["reference"][4]
        caps = status.get("music_backend_capabilities")
        if not isinstance(caps, dict) or caps.get(OVERLAY_CAPABILITIES[command]) is not True:
            raise SessionError("unavailable")
        device = self._overlay_device(request, playback, observed)
        if request.get("mode_output", device["id"]) != device["id"]:
            raise SessionError("context_changed")
        if command == "toggle_favorite":
            liked = favorite_observation(status, backend)
            if request.get("previous_favorite", liked) != liked:
                return False
            wire_command, value = "set_current_track_favorite", not liked
        elif command == "seek_to":
            target_ms, expected_output = request["value"]
            progress, duration = observed.get("progress_ms"), observed.get("duration_ms")
            if (device["id"] != expected_output or type(progress) is not int or type(duration) is not int
                    or not 0 <= progress <= duration or not 0 <= target_ms <= duration or duration <= 0):
                raise SessionError("context_changed")
            value = target_ms - progress
        elif command == "shuffle":
            shuffle = observed.get("shuffle")
            if type(shuffle) is not bool:
                raise SessionError("unavailable")
            if request.get("previous_mode", shuffle) != shuffle:
                return False
            wire_command, value = "set_shuffle", not shuffle
        elif command == "repeat":
            repeat = observed.get("repeat_state")
            if not isinstance(repeat, str) or repeat not in REPEAT_NEXT:
                raise SessionError("unavailable")
            if request.get("previous_mode", repeat) != repeat:
                return False
            wire_command, value = "set_repeat", REPEAT_NEXT[repeat]
        else:
            wire_command, value = "seek_relative", -15000 if command == "seek_back_15" else 15000
        selected_output = getattr(self.owner.backend, "outputDeviceId", "")

        def current():
            return (self.valid() and self.request == request
                    and selected_output == getattr(self.owner.backend, "outputDeviceId", ""))

        if (selected_output and selected_output != device["id"]) or not current():
            raise SessionError("context_changed")
        if command == "toggle_favorite":
            self.owner.transport.playback_favorite(binding, value, scope_current=current)
        elif command == "seek_to":
            if abs(value) < 500:
                return False
            self.owner.transport.playback_seek_offset(binding, value, scope_current=current)
        else:
            self.owner.transport.playback_adjustment(binding, wire_command, value, scope_current=current)

    @Slot(object)
    def finish(self, result):
        valid = self.valid()
        command = self.request["command"] if self.request else ""
        self.running = False
        if result.get("artwork_command") and result.get("error"):
            self.clear_artwork_feedback()
        if "artwork_skip_ticket" in result:
            self._finish_artwork_skip(result["artwork_skip_ticket"], result.get("error"))
        skip_readback = result.get("artwork_skip_readback")
        if skip_readback and self._artwork_skip_readback_current(skip_readback):
            self._artwork_skip_readback = skip_readback
            self._artwork_skip_runtime_retried = False
            self._artwork_skip_runtime_timer.stop()
            self.admit_artwork_skip_runtime(retry_if_unchanged=False)
        if command in PLAYBACK_MODE_COMMANDS and (not valid or result.get("error") or result.get("unchanged")):
            self._clear_mode_preview()
        elif command in PLAYBACK_MODE_COMMANDS and self._mode_preview:
            self._mode_preview["accepted"] = True
        if not valid:
            self.request = None
            self.status = ""
        elif result.get("error") == "denied" or result.get("withdraw_session"):
            self.owner.invalidate()
            self.owner._error = "denied" if result.get("error") == "denied" else "context_changed"
        elif command == "overlay_read":
            if (self.request["value"] == self.owner.backend.outputDeviceId
                    and self.request["overlay_revision"] == self.overlay_revision):
                self._clear_mode_preview()
                if not result.get("error"):
                    self.overlay_state = {**result["overlay_state"], "output_id": self.request["value"],
                                  "context": (self.request["reference"], self.request["binding"])}
        elif command == "outputs_read" or command == "set_output" and not result.get("error"):
            self.status = "accepted" if command == "set_output" and result.get("choices") else ""
            self.outputs_status = "unavailable" if result.get("error") else ""
            if command == "set_output" and not result.get("choices"):
                self.outputs_status = "switch_unconfirmed"
            if result.get("choices"):
                self.outputs_serial += 1
                choices = sorted_output_choices(result["choices"], self.owner.backend.cfg.language)
                self.outputs = {"binding": self.request["binding"], "reference": self.request["reference"],
                                "serial": self.outputs_serial, "origin": result["origin"], "choices": choices}
        elif command == "favorite_read":
            self.status = ""
            self.favorite_status = "unavailable" if result.get("error") else ""
            if not result.get("error"):
                self.favorite_serial += 1
                self.favorite_state = {"binding": self.request["binding"], "reference": self.request["reference"],
                                       "serial": self.favorite_serial, "liked": result["liked"]}
        elif command == "volume_read":
            self.status = ""
            self.volume_status = "unavailable" if result.get("error") else ""
            if not result.get("error"):
                self.volume_serial += 1
                self.volume = {"binding": self.request["binding"], "reference": self.request["reference"],
                               "serial": self.volume_serial, "observation": result["volume"]}
                self._display_volume(result["volume"]["percent"])
        elif command == "set_volume" and result.get("error") == "volume_unsupported":
            self.record_volume_rejection(self.request["binding"], self.request["reference"][4:6],
                                         self.request["volume"]["output_id"])
            self.status = ""
        elif command == "set_volume" and not result.get("error"):
            self.status = "accepted"
            self.volume_status = "" if "confirmed_volume" in result else "unavailable"
            if "confirmed_volume" in result:
                # Post-write status proves a display sample, without issuing a new write lease.
                self._display_volume(result["confirmed_volume"])
        elif result.get("error"):
            self.blocked = True
            self.status = "uncertain"
        elif result.get("unchanged"):
            self.status = ""
        else:
            self.status = "accepted"
        confirm_seek = valid and not result.get("error") and not result.get("unchanged") and command == "seek_to"
        if confirm_seek:
            # Only the Runtime read associated with this seek can finish its preview.
            self.owner.refresh(seek_confirmation=True)
        if command == "seek_to" and not self._seek_refresh_serial:
            self.request = None
        self.owner.changed.emit()
        # An independent owner read owns playback; never project the command response.
        if valid and not result.get("error") and command not in OBSERVATION_COMMANDS and not confirm_seek:
            self.owner.refresh()

    def start_seek_refresh(self, serial):
        self._seek_refresh_serial = serial

    def finish_seek_refresh(self, serial):
        if self._seek_refresh_serial != serial:
            return False
        valid = self.valid()
        self._seek_refresh_serial = 0
        self.request = None
        if not valid:
            self.status = ""
        return valid

    def refresh(self):
        if self.running or self.owner.busy or self.owner.refreshing:
            return
        self.owner.refresh(playback_confirmation=True)
        if self.owner.refreshing:
            self.hide()
            self.owner.changed.emit()

    def shutdown(self):
        self.closed = True
        self.hide(reset=True)
        self.clear_artwork_presentation()
        self._progress_timer.stop()
        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)
