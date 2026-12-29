"""Music Canvas controls backed by the paired Core v1 contract."""

from base64 import b64encode
from re import fullmatch
from time import monotonic
from typing import NamedTuple
from uuid import uuid4

from PySide6.QtCore import (
    Property,
    QBuffer,
    QByteArray,
    QIODevice,
    QObject,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QImageReader

from .session_transport import SessionError, private_binding_allowed

CHOICES = {
    "composition": ("central", "free", "full"),
    "cadence": ("track", "900", "1800", "3600"),
    "matte": ("off", "matching", "contrast", "frame"),
    "matte_size": ("small", "medium", "large"),
    "frame_finish": ("white", "teak", "walnut", "sand_gold", "terracotta"),
}
KNOWN_STATES = frozenset({
    "disabled", "waiting_music", "waiting_screen", "preparing", "delivering", "displayed", "delivered_unknown",
    "canvas_switchbot_album_full", "canvas_switchbot_offline", "canvas_switchbot_cloud_error",
    "canvas_switchbot_access_denied", "canvas_switchbot_rate_limited", "canvas_switchbot_timeout",
    "canvas_switchbot_uploading", "canvas_asset_lease_busy",
    "needs_setup", "discovered", "ready", "busy", "image_provider_required",
    "canvas_image_provider_billing", "canvas_image_provider_failed", "canvas_image_invalid",
    "canvas_alternative_unchanged", "canvas_manual_takeover", "canvas_public_asset_required",
    "canvas_upload_unknown", "canvas_switchbot_setup_required", "canvas_context_changed",
})
FEATURES = {
    "composition": "per_screen_composition_and_cadence",
    "cadence": "per_screen_composition_and_cadence",
    "matte_size": "per_screen_matte_size",
    "frame_finish": "frame_matching_matte",
}
MAX_SELECTED_TARGETS = 16
UNVERSIONED_PREVIEW_INTERVAL = 15


class PreviewKey(NamedTuple):
    binding: str
    target_id: str
    revision: str | None
    artwork_revision: str | None
    last_confirmed_revision: str | None


def revision(value):
    return type(value) is int and 0 <= value < 2**53


def digest(value):
    return isinstance(value, str) and fullmatch(r"[a-f0-9]{64}", value) is not None


def validate_snapshot(data):
    try:
        prefs, targets = data["preferences"], data["targets"]
        ids = {target["id"] for target in targets}
        selected = prefs["selected_targets"]
        overrides = prefs.get("presentation_overrides", {})
        if not (data["success"] is True and type(data["contract_version"]) is int
                and data["contract_version"] == 1 and digest(data["binding"]) and revision(data["revision"])
                and type(prefs["enabled"]) is bool
                and type(targets) is list and len(ids) == len(targets) <= 64
                and type(selected) is list and len(set(selected)) == len(selected) <= MAX_SELECTED_TARGETS
                and set(selected) <= ids
                and prefs["composition"] in CHOICES["composition"]
                and prefs["matte"] in CHOICES["matte"][:3]
                and prefs["cadence"] in CHOICES["cadence"]
                and set(prefs["cadence_overrides"]) <= set(selected)
                and all(value in CHOICES["cadence"] for value in prefs["cadence_overrides"].values())
                and set(overrides) <= ids):
            raise ValueError
        for target in targets:
            if not (fullmatch(r"[A-Za-z0-9_:-]{1,128}", target["id"])
                    and isinstance(target["name"], str) and 0 < len(target["name"]) <= 128
                    and target["adapter"] in {"samsung", "switchbot"}
                    and isinstance(target["state"], str) and isinstance(target["screen"], dict)):
                raise ValueError
            last_confirmed = target.get("last_confirmed_preview_revision")
            if last_confirmed is not None and (
                target["adapter"] != "samsung" or target["id"] not in selected
                or target.get("preview_available") is not True
                or target.get("preview_revision") is not None or target.get("artwork_preview_revision") is not None
            ):
                raise ValueError
            for field in ("artwork_preview_revision", "preview_revision", "last_confirmed_preview_revision"):
                if target.get(field) is not None and not digest(target[field]):
                    raise ValueError
        for style in overrides.values():
            if not (style["matte"] in CHOICES["matte"][:3] and type(style["show_track_title"]) is bool
                    and all(field not in style or style[field] in CHOICES[field] for field in FEATURES)):
                raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError):
        raise SessionError("invalid") from None
    return data


def presentation(prefs, target):
    saved = prefs.get("presentation_overrides", {}).get(target["id"])
    if saved is not None:
        return saved.copy()
    if target["adapter"] == "switchbot":
        return {"matte": "off", "show_track_title": False}
    return {"matte": prefs["matte"], "show_track_title": prefs.get("show_track_title", False)}


def preview_url(content):
    # Scale on the worker and retain only the in-memory preview for this sheet.
    data = QByteArray(content)
    source = QBuffer(data)
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, b"jpeg")
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 34_000_000:
        raise SessionError("invalid")
    if max(size.width(), size.height()) > 960:
        reader.setScaledSize(size.scaled(960, 960, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.isNull() or not image.save(output, "JPEG", 87):
        raise SessionError("invalid")
    return QUrl("data:image/jpeg;base64," + b64encode(bytes(output.data())).decode("ascii"))


class MusicCanvas(QObject):
    changed = Signal()
    previewChanged = Signal()
    completed = Signal(object)
    previewReady = Signal(object)
    toolbarReady = Signal(object, bool)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.scope = None
        self.snapshot = None
        self.pending = None
        self.artwork_job = None
        self._activity = None
        self.notice = ""
        self.target_id = ""
        self.preview = QUrl()
        self.preview_key = None
        self.preview_read = None
        self.preview_render = None
        self.last_idle_preview = None
        self.shown_artwork_revision = None
        self.requested_previews = {}
        self.requested_previews_scope = None
        self.cleanup_failed = ""
        self.generation = 0
        self.closed = False
        self.was_available = False
        self.was_offline = owner._connection_offline
        self.connection_generation = 0
        self.snapshot_connection = None
        self.toolbar_visible = False
        self.toolbar_scope = None
        self.toolbar_request = None
        self.toolbar_active = False
        self.toolbar_poll = QTimer(self, interval=15000)
        self.toolbar_poll.timeout.connect(self.refresh_toolbar)
        self.poll = QTimer(self, interval=6000)
        self.poll.timeout.connect(self.refresh)
        self.completed.connect(self.finish)
        self.previewReady.connect(self.finish_preview)
        self.toolbarReady.connect(self.finish_toolbar)
        owner.changed.connect(self.sync)
        owner.contextCleared.connect(self.sync)

    def basis(self):
        owner = self.owner
        if self.closed or not owner._foreground or not owner._view_active or owner.backend.demoMode:
            return None
        try:
            binding = owner.transport.binding()
        except SessionError:
            return None
        session_id = owner._session.get("session_id")
        if session_id and private_binding_allowed(binding):
            return binding, owner._owner_epoch, session_id
        return None

    @Property(bool, notify=changed)
    def available(self):
        return self.basis() is not None

    @Property(bool, notify=changed)
    def activeOnToolbar(self):
        return self.toolbar_active

    @Slot(bool)
    def setToolbarVisible(self, visible):
        self.toolbar_visible = visible
        self.sync_toolbar()

    def sync_toolbar(self):
        scope = self.basis() if self.toolbar_visible and not self.owner._connection_offline else None
        if scope != self.toolbar_scope:
            self.toolbar_scope = scope
            self.toolbar_request = None
            self.set_toolbar_active(False)
        if scope is None or self.scope is not None:
            self.toolbar_poll.stop()
        elif not self.toolbar_poll.isActive():
            self.toolbar_poll.start()
            self.refresh_toolbar()

    def refresh_toolbar(self):
        if self.toolbar_request is not None or self.scope is not None or self.toolbar_scope is None:
            return
        request = self.toolbar_request = object()
        scope = self.toolbar_scope

        def worker():
            if request is not self.toolbar_request or self.basis() != scope or self.owner._connection_offline:
                return
            try:
                snapshot = validate_snapshot(self.owner.transport.music_canvas(scope[0], "read", {}))
            except SessionError:
                snapshot = None
            self.toolbarReady.emit(request, self.canvas_active(snapshot))

        self.owner.backend._session_executor.submit(worker)

    @staticmethod
    def canvas_active(snapshot):
        prefs = snapshot["preferences"] if snapshot is not None else {}
        return bool(prefs.get("enabled") and prefs.get("selected_targets"))

    def finish_toolbar(self, request, active):
        if request is self.toolbar_request:
            self.toolbar_request = None
            if self.scope is None and self.toolbar_scope == self.basis() and not self.owner._connection_offline:
                self.set_toolbar_active(active)

    def set_toolbar_active(self, active):
        if active != self.toolbar_active:
            self.toolbar_active = active
            self.changed.emit()

    @Property(bool, notify=changed)
    def opened(self):
        return self.scope is not None

    @Property(QUrl, notify=previewChanged)
    def previewSource(self):
        return self.preview

    @property
    def busy(self):
        return self._activity is not None

    @Property("QVariantMap", notify=changed)
    def state(self):
        result = {"busy": self.busy, "notice": self.notice, "loaded": self.snapshot is not None,
                  "offline": self.owner._connection_offline, "can_navigate": self.can_navigate()}
        if self.snapshot is None:
            return result
        snapshot = self.snapshot
        prefs = snapshot["preferences"]
        confirmed = self.snapshot_connection is not None
        can_manage = snapshot.get("can_manage_devices") is True
        targets = [self.project_target(item) for item in snapshot["targets"]]
        for item in targets:
            item["show_setup_hint"] = item["adapter"] == "switchbot" and item["needs_geometry"] and not can_manage
        result.update({
            "selected": prefs["selected_targets"], "enabled": prefs["enabled"],
            "selection_full": prefs["enabled"] and len(prefs["selected_targets"]) == MAX_SELECTED_TARGETS,
            "targets": targets,
            "detail_open": bool(self.target_id),
            "detail_target_id": self.target_id,
            "can_open_screen": confirmed and result["can_navigate"],
            "can_manage": confirmed and can_manage,
            "needs_provider": confirmed and snapshot.get("image_generation_available") is not True,
            "can_edit": self.can_edit(),
            "can_edit_geometry": result["can_navigate"] and self._has_editable_snapshot(),
        })
        if not confirmed:
            return result
        target = self.current_target()
        if target is None:
            return result
        style = presentation(prefs, target)
        style["composition"] = style.get("composition", prefs["composition"])
        style["cadence"] = style.get("cadence", prefs["cadence_overrides"].get(target["id"], prefs["cadence"]))
        style.setdefault("matte_size", "medium")
        style.setdefault("frame_finish", "teak")
        if style.get("match_frame"):
            style["matte"] = "frame"
        item = self.project_target(target)
        item.update({
            "screen": {key: value for key, value in target["screen"].items() if value is not None},
            "style": style,
            "last_confirmed_artwork": bool(self.preview_key and self.preview_key.last_confirmed_revision
                                           and self.preview_key == self.preview_observation_key(target)),
            "preview_available": target.get("preview_available") is True,
            "presentation_available": "presentation_overrides" in prefs,
            "per_screen": snapshot.get("per_screen_composition_and_cadence") is True,
            "matte_size_available": snapshot.get("per_screen_matte_size") is True,
            "frame_available": snapshot.get("frame_matching_matte") is True,
            "artwork_available": snapshot.get("manual_artwork_refresh") is True,
            "can_request_artwork": self.can_request_artwork(target),
            "artwork_pending": self.artwork_pending(target),
            "needs_setup": target["state"] in {"discovered", "needs_setup", "canvas_manual_takeover"}
                or item["needs_geometry"],
            "remote_cleanup": target.get("remote_cleanup") is True,
            "forgetting": target.get("forgetting") is True,
            "allow_remaining": self.cleanup_failed == target["id"],
            "shared": type(target.get("shared_profiles")) is int and target["shared_profiles"] > 1,
        })
        result["target"] = item
        return result

    @staticmethod
    def project_target(target):
        state = target["state"]
        return {"id": target["id"], "name": target["name"], "adapter": target["adapter"],
                "status": state if state in KNOWN_STATES else "unavailable",
                "needs_geometry": any(target["screen"].get(field) is None
                                      for field in ("width", "height", "orientation"))}

    def current_target(self):
        return next((target for target in self.snapshot["targets"] if target["id"] == self.target_id), None)

    def sync(self):
        basis = self.basis()
        self.discard_artwork_requests_outside(basis)
        availability_changed = self.was_available != (basis is not None)
        self.was_available = basis is not None
        offline = self.owner._connection_offline
        connection_changed = offline != self.was_offline
        if connection_changed:
            self.was_offline = offline
            self.connection_generation += 1
        self.sync_toolbar()
        if self.scope is not None and basis != self.scope:
            self.close()
        elif self.scope is not None and connection_changed and not offline and not self.busy:
            self.refresh()
        elif availability_changed or connection_changed:
            self.changed.emit()

    @Slot(result=bool)
    def open(self):
        basis = self.basis()
        self.discard_artwork_requests_outside(basis)
        if basis is None:
            return False
        if self.scope is None:
            if self.pending and self.pending[0] != basis:
                self.pending = None
            self.scope = basis
            self.toolbar_request = None
            self.sync_toolbar()
            self.poll.start()
            self.refresh()
        return True

    @Slot()
    def close(self):
        self.poll.stop()
        self.generation += 1
        if self.artwork_job is not None and self.artwork_job.cancel():
            self.requested_previews.pop(self.pending[1], None)
            if not self.requested_previews:
                self.requested_previews_scope = None
            self.pending = None
        self.artwork_job = None
        self.scope = self.snapshot = None
        self.snapshot_connection = None
        self.target_id = self.notice = self.cleanup_failed = ""
        self._activity = None
        self.discard_artwork_requests_outside(self.basis())
        self.clear_preview()
        self.sync_toolbar()
        self.changed.emit()

    def discard_artwork_requests_outside(self, basis):
        if self.requested_previews_scope != basis:
            self.requested_previews.clear()
            self.requested_previews_scope = None

    def shutdown(self):
        self.closed = True
        self.close()

    def clear_preview(self):
        self.shown_artwork_revision = None
        self.last_idle_preview = None
        self.drop_preview_image()

    def drop_preview_image(self):
        self.preview_key = None
        self.preview_read = None
        self.preview_render = None
        if not self.preview.isEmpty():
            self.preview = QUrl()
            self.previewChanged.emit()

    def can_navigate(self):
        return (self.snapshot is not None and self.scope is not None and self.basis() == self.scope
                and self._activity != "change")

    @Slot(str, result=bool)
    def select(self, target_id):
        if (not self.can_navigate() or self.target_id == target_id
                or (target_id and (self.snapshot_connection is None
                                   or not any(target["id"] == target_id for target in self.snapshot["targets"])))):
            return False
        self.target_id = target_id
        self.clear_preview()
        self.changed.emit()
        self.refresh()
        return True

    @Slot()
    @Slot(bool)
    def refresh(self, acknowledge_notice=False):
        if self.scope is not None and not self.busy:
            self.launch("read", {}, self.pending, acknowledge_notice=acknowledge_notice)

    @Slot(str)
    def toggleTarget(self, target_id):
        if not self.snapshot:
            return
        screens = {item["id"]: item for item in self.snapshot["targets"]}
        if target_id not in screens:
            return
        prefs = self.snapshot["preferences"]
        targets = prefs["selected_targets"].copy() if prefs["enabled"] else []
        if target_id in targets:
            targets.remove(target_id)
        elif len(targets) < MAX_SELECTED_TARGETS:
            targets.append(target_id)
        else:
            return
        intervals = prefs["cadence_overrides"]
        remaining = {key: value for key, value in intervals.items() if key in targets}
        patch = {
            "enabled": bool(targets), "selected_targets": targets,
            "cadence_overrides": remaining,
        }
        if self.snapshot.get("per_screen_composition_and_cadence") is True and "presentation_overrides" in prefs:
            styles = prefs["presentation_overrides"].copy()
            for key, cadence in intervals.items():
                if key in remaining:
                    continue
                style = presentation(prefs, screens[key])
                if "cadence" not in style:
                    styles[key] = {**style, "cadence": cadence}
                    patch["presentation_overrides"] = styles
        self.mutate("update", {"patch": patch})

    @Slot(str, str)
    def setChoice(self, field, value):
        if value not in CHOICES.get(field, ()):
            return
        if field in FEATURES and (not self.snapshot or self.snapshot.get(FEATURES[field]) is not True):
            return
        if value == "frame":
            if not self.snapshot or self.snapshot.get("frame_matching_matte") is not True:
                return
            self.change_style({"matte": "matching", "match_frame": True})
        elif field == "matte":
            self.change_style({"matte": value, "match_frame": False})
        else:
            self.change_style({field: value})

    @Slot(bool)
    def setTrackTitle(self, enabled):
        self.change_style({"show_track_title": enabled})

    def change_style(self, changes):
        if not self.snapshot or "presentation_overrides" not in self.snapshot["preferences"]:
            return
        target = self.current_target()
        if target is None:
            return
        prefs = self.snapshot["preferences"]
        styles = prefs["presentation_overrides"].copy()
        styles[target["id"]] = {**presentation(prefs, target), **changes}
        self.mutate("update", {"patch": {"presentation_overrides": styles}})

    def unshown_artwork_revision(self, target):
        revision = target.get("artwork_preview_revision")
        if target.get("preview_available") is True and revision != self.shown_artwork_revision:
            return revision
        return None

    def artwork_pending(self, target):
        return (target.get("artwork_request_pending") is True or target["id"] in self.requested_previews
                or self.unshown_artwork_revision(target) is not None)

    def can_request_artwork(self, target):
        return (self.snapshot.get("manual_artwork_refresh") is True
                and self.snapshot.get("image_generation_available") is True
                and target.get("can_request_artwork") is True and not self.artwork_pending(target))

    @Slot()
    def newArtwork(self):
        target = self.current_target() if self.snapshot else None
        if target and self.can_request_artwork(target):
            self.mutate("new_artwork", {"target_id": self.target_id})

    @Slot(str, str, str)
    def setup(self, width, height, orientation):
        target = self.state.get("target")
        if not target or not target["needs_setup"] or not self.state["can_manage"]:
            return
        known = target["screen"]
        screen = {}
        for key, value in (("width", width), ("height", height)):
            if key not in known:
                if not fullmatch(r"[0-9]{3,4}", value) or not 256 <= int(value) <= 8192:
                    self.notice = "geometry_invalid"
                    self.changed.emit()
                    return
                screen[key] = int(value)
        if "orientation" not in known:
            if orientation not in {"portrait", "landscape"}:
                return
            screen["orientation"] = orientation
        self.mutate("setup", {"target_id": self.target_id, "screen": screen})

    @Slot(bool)
    def forget(self, cleanup):
        target = self.state.get("target")
        if target and self.state["can_manage"]:
            self.mutate("forget", {"target_id": self.target_id, "cleanup_remote": cleanup and target["remote_cleanup"],
                                   "allow_remaining_art": target["forgetting"] or target["allow_remaining"]})

    def _has_editable_snapshot(self):
        return (self.snapshot is not None and self.snapshot_connection == self.connection_generation
                and not self.owner._connection_offline and self.pending is None)

    def can_edit(self):
        return not self.busy and self._has_editable_snapshot()

    def mutate(self, action, value):
        if not self.can_edit() or self.basis() != self.scope:
            return
        snapshot = self.snapshot
        operation = {"binding": snapshot["binding"], "operation_id": str(uuid4())}
        payload = {**operation, **value}
        if action in {"update", "new_artwork"}:
            payload["expected_revision"] = snapshot["revision"]
        self.notice = ""
        self.pending = (self.scope, self.target_id, operation)
        if action == "new_artwork":
            self.requested_previews_scope = self.scope
            self.requested_previews[self.target_id] = (
                operation["binding"], operation["operation_id"], self.current_target().get("artwork_preview_revision"))
        self.launch(action, payload, self.pending)

    def launch(self, action, payload, pending, *, acknowledge_notice=False):
        scope, generation = self.scope, self.generation
        write_connection = self.connection_generation
        binding = scope[0]
        self._activity = "read" if action == "read" and pending is None else "change"

        def call(kind, body):
            if self.generation != generation or self.basis() != scope:
                raise SessionError("context_changed")
            return self.owner.transport.music_canvas(binding, kind, body)

        def worker():
            notice, snapshot = "", None
            unresolved = bool(pending)
            try:
                if pending:
                    _, _, operation = pending
                    result = None
                    if action != "read":
                        if self.owner._connection_offline or write_connection != self.connection_generation:
                            raise SessionError("offline")
                        try:
                            result = call(action, payload)
                        except SessionError as error:
                            if error.category != "uncertain":
                                raise
                    if result is None:
                        try:
                            result = call("operation", operation)
                        except SessionError as error:
                            if error.category == "unavailable":
                                raise SessionError("not_yet_observed" if action != "read" else "unknown") from None
                            raise
                    if (type(result.get("contract_version")) is not int or result["contract_version"] != 1
                            or result.get("success") is not True
                            or any(result.get(field) != value for field, value in operation.items())):
                        raise SessionError("uncertain")
                    state = result.get("state")
                    unresolved = state == "pending"
                    if state == "cleanup_failed":
                        notice = "cleanup_failed"
                    elif state in {"pending", "unknown"}:
                        notice = "uncertain"
                    elif state == "rejected":
                        notice = "change_failed"
                    elif (state is None and not revision(result.get("revision"))) or state not in {None, "confirmed"}:
                        raise SessionError("uncertain")
            except SessionError as error:
                unresolved = error.category in {"uncertain", "not_yet_observed"}
                if error.category == "conflict":
                    notice = "conflict"
                else:
                    notice = "uncertain" if action == "read" or unresolved else "change_failed"
            read_connection = self.connection_generation
            keep_snapshot = False
            try:
                snapshot = validate_snapshot(call("read", {}))
            except SessionError as error:
                keep_snapshot = error.category in {"offline", "uncertain", "rate_limited"}
                notice = notice or ("unavailable" if error.category in {"unavailable", "denied"} else "read_failed")
            if not self.closed:
                self.completed.emit((generation, scope, pending, unresolved, notice, snapshot,
                                     read_connection, keep_snapshot, acknowledge_notice))

        job = self.owner.backend._session_executor.submit(worker)
        if action == "new_artwork":
            self.artwork_job = job
        self.changed.emit()

    def finish(self, result):
        generation, scope, pending, unresolved, notice, snapshot, read_connection, keep_snapshot, acknowledge_notice = result
        if self.closed or generation != self.generation or self.scope != scope or self.basis() != scope:
            return
        self._activity = None
        self.artwork_job = None
        if pending and not unresolved:
            self.pending = None
        confirmed_retry = (acknowledge_notice and snapshot is not None
                           and read_connection == self.connection_generation and not self.owner._connection_offline)
        if notice:
            self.notice = notice
        elif (self.notice in {"read_failed", "unavailable", "uncertain"}
              or confirmed_retry and self.notice in {"conflict", "change_failed"}):
            self.notice = ""
        if notice == "cleanup_failed" and pending:
            self.cleanup_failed = pending[1]
        if pending and notice in {"change_failed", "conflict"}:
            request = self.requested_previews.get(pending[1])
            if request and request[:2] == (pending[2]["binding"], pending[2]["operation_id"]):
                del self.requested_previews[pending[1]]
        if self.snapshot and snapshot and self.snapshot["binding"] != snapshot["binding"]:
            self.clear_preview()
        self.snapshot_connection = read_connection if snapshot is not None else None
        if snapshot is not None or not keep_snapshot:
            self.snapshot = snapshot
        target = self.current_target() if self.snapshot else None
        if (snapshot is not None and target is None) or (snapshot is None and not keep_snapshot):
            self.target_id = ""
        if snapshot is not None and read_connection == self.connection_generation and not self.owner._connection_offline:
            self.requested_previews = {
                item["id"]: request for item in snapshot["targets"]
                if (request := self.requested_previews.get(item["id"])) and request[0] == snapshot["binding"]
                and (item.get("artwork_request_pending")
                     or (item.get("artwork_preview_revision") and not item["state"].startswith("canvas_")))
            }
        if not self.requested_previews:
            self.requested_previews_scope = None
        if snapshot is None:
            self.clear_preview()
        elif self.preview_key and self.preview_key.last_confirmed_revision != (
            target.get("last_confirmed_preview_revision") if target else None
        ):
            # A live image and an explicitly historical image must never inherit each other's label.
            self.drop_preview_image()
        if scope == self.toolbar_scope and (snapshot is not None or not keep_snapshot):
            self.set_toolbar_active(read_connection == self.connection_generation
                                    and not self.owner._connection_offline and self.canvas_active(snapshot))
        self.changed.emit()
        if not self.owner._connection_offline:
            if read_connection != self.connection_generation:
                self.refresh()
            elif snapshot is not None:
                self.refresh_preview(target)

    def preview_observation_key(self, target):
        if target is None or target.get("preview_available") is not True:
            return None
        return PreviewKey(self.snapshot["binding"], target["id"], target.get("preview_revision"),
                          target.get("artwork_preview_revision"), target.get("last_confirmed_preview_revision"))

    def refresh_preview(self, target):
        if target is None or target.get("preview_available") is not True:
            self.clear_preview()
            return
        artwork_revision = target.get("artwork_preview_revision")
        request = self.requested_previews.get(target["id"])
        if request and request[2] == artwork_revision:
            return
        key = self.preview_observation_key(target)
        if self.last_idle_preview and self.last_idle_preview[0] != key:
            self.last_idle_preview = None
        if self.preview_read is not None and self.preview_read[0] == key:
            return
        stable = key.revision is not None or key.last_confirmed_revision is not None
        if key == self.preview_key and (stable or self.preview_render is not None):
            return
        if not stable and not self.artwork_pending(target):
            now = monotonic()
            if (self.last_idle_preview and self.last_idle_preview[0] == key
                    and now - self.last_idle_preview[1] < UNVERSIONED_PREVIEW_INTERVAL):
                return
            self.last_idle_preview = (key, now)
        body = {"target_id": target["id"]}
        expected_revision = self.unshown_artwork_revision(target)
        if expected_revision is not None:
            body["preview_revision"] = expected_revision
        elif key.last_confirmed_revision:
            body["last_confirmed_preview_revision"] = key.last_confirmed_revision
        ticket = (key, object())
        self.preview_read = ticket
        scope = self.scope

        def worker():
            if self.preview_read is not ticket or self.basis() != scope:
                return
            try:
                preview = preview_url(self.owner.transport.music_canvas(scope[0], "preview", body))
            except SessionError:
                preview = None
            if not self.closed:
                self.previewReady.emit((ticket, scope, preview))

        self.owner.backend._session_executor.submit(worker)

    def finish_preview(self, result):
        ticket, scope, preview = result
        if self.preview_read is not ticket or self.scope != scope or self.basis() != scope:
            return
        self.preview_read = None
        target = self.current_target() if self.snapshot else None
        key = ticket[0]
        if key != self.preview_observation_key(target):
            return
        if preview is None:
            if not self.artwork_pending(target):
                self.drop_preview_image()
            return
        self.preview_render = None
        if key.artwork_revision is not None and key.artwork_revision != self.shown_artwork_revision:
            # Distinguish the loads even if the decoded JPEG bytes are identical.
            preview = QUrl(preview)
            preview.setFragment(uuid4().hex)
            self.preview_render = (self.generation, scope, key, preview)
        self.preview_key, self.preview = key, preview
        self.previewChanged.emit()
        self.changed.emit()

    @Slot(QUrl, bool)
    def reportPreviewRendered(self, source: QUrl, ready: bool) -> None:
        if self.preview_render is None or self.snapshot is None:
            return
        generation, scope, key, expected_source = self.preview_render
        target = self.current_target()
        if (source != expected_source or generation != self.generation or scope != self.scope or scope != self.basis()
                or key != self.preview_observation_key(target)):
            return
        self.preview_render = None
        if ready:
            self.shown_artwork_revision = key.artwork_revision
            request = self.requested_previews.get(target["id"])
            if request and request[0] == key.binding and request[2] != key.artwork_revision:
                del self.requested_previews[target["id"]]
                if not self.requested_previews:
                    self.requested_previews_scope = None
            self.changed.emit()
            if target.get("artwork_request_pending") is True:
                self.refresh()
        else:
            # Poll the preview again without replaying the original operation.
            self.drop_preview_image()
