"""Owner-only image leases for original Live Impression photos."""

import re
from math import ceil

from PySide6.QtCore import Slot

from .i18n import normalize_language
from .live_impression import impression_photo_ids, impression_photos
from .session_artwork import PATH, fetch_artwork
from .session_forecast_image import ForecastImages
from .session_history_view import live_presentations
from .session_projection import safe_link, text, timestamp
from .session_transport import (
    SessionError,
    private_binding_allowed,
    private_scope_allowed,
)

PHOTO_FRAME_FIELDS = ("width", "height", "alt", "credit", "caption", "source_url", "license", "license_url",
                      "photo_id", "revision", "session_id", "target_id")


def requested_photo_leases(result, session_id, moment_id, language, now, card_expiry):
    return tuple(bundled_photo_leases(result["moment"]["live_impression"], language, result.get("session_media"),
                                     session_id, ("moment_id", moment_id), "active_flow", now, card_expiry))


def original_photo(impression, language, photo_id=""):
    identities = impression_photo_ids(impression)
    if not photo_id:
        photo_id = identities[0] if identities else ""
    if photo_id not in identities:
        return None
    photo = next(item for item in impression_photos(impression)
                 if isinstance(item, dict) and item.get("photo_id") == photo_id)
    return photo_projection(photo, language)


def photo_projection(photo, language):
    if not isinstance(photo, dict):
        return None
    photo_id = text(photo.get("photo_id"), 128)
    revision = text(photo.get("revision"), 64)
    source = safe_link(photo.get("source_url"))
    alt_text = photo.get("alt_text")
    alt = text(alt_text.get(language), 4096) if isinstance(alt_text, dict) else ""
    credit = text(photo.get("credit"), 4096)
    author = text(photo.get("author"), 640)
    license_url = safe_link(photo.get("license_url"))
    width, height = photo.get("width"), photo.get("height")
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", photo_id) or not re.fullmatch(r"[a-f0-9]{64}", revision)
            or not source or not license_url or not alt or not credit
            or any(type(size) is not int or not 0 < size <= 2048 for size in (width, height))
            or width * height > 4_000_000):
        return None
    if author and author != credit:
        credit = f"{credit} · {author}"
    return {"photo_id": photo_id, "revision": revision, "source_url": source, "alt": alt, "credit": credit,
            "caption": text(photo.get("caption"), 4096), "license": text(photo.get("license"), 512),
            "license_url": license_url, "width": width, "height": height}


def bundled_photo_leases(impression, language, rows, session_id, target, audience, now, card_expiry):
    photos = impression_photos(impression)
    identities = impression_photo_ids(impression)
    for candidate in photos:
        photo = photo_projection(candidate, language)
        if photo and photo["photo_id"] in identities:
            lease = prepared_photo_lease(photo, rows, session_id, target, audience, now, card_expiry)
            if lease:
                yield lease


def prepared_photo_lease(photo, rows, session_id, target, audience, now, card_expiry):
    if not photo or not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        return None
    field, target_id = target
    other_field = "entry_id" if field == "moment_id" else "moment_id"
    photo_id = photo["photo_id"]
    matching = [row for row in rows if isinstance(row, dict) and row.get("photo_id") == photo_id
                and row.get(field) == target_id]
    if len(matching) != 1:
        return None
    row = matching[0]
    artwork = row.get("artwork")
    if (type(row.get("schema_version")) is not int or row["schema_version"] != 3
            or row.get("session_id") != session_id
            or other_field in row or not isinstance(artwork, dict)):
        return None
    expected = {
        "state": "ready", "subject": {"provider": "public_research", "type": "event_photo", "uri": photo_id},
        "role": "live_impression", "resolution_basis": "original_bound", "edition_basis": "not_applicable",
        "source_url": photo["source_url"], "media_revision": photo["revision"],
        "usage_basis": "licensed_event_image_owner_display",
        "cache_policy": "no-store",
    }
    captured, expiry = timestamp(artwork.get("captured_at")), timestamp(artwork.get("expires_at"))
    path = artwork.get("url")
    width, height = artwork.get("width"), artwork.get("height")
    if (any(artwork.get(field) != value for field, value in expected.items())
            or artwork.get(audience + "_display_allowed") is not True
            or artwork.get("historical_display_allowed") is not (audience == "historical")
            or (audience == "historical" and (artwork.get("current_display_allowed") is not False
                                               or artwork.get("active_flow_display_allowed") is not False))
            or artwork.get("requires_device_auth") is not True
            or artwork.get("crop_allowed") is not False or artwork.get("upscale_allowed") is not False
            or not isinstance(path, str) or not re.fullmatch(PATH, path) or path.split("/")[-2] != session_id
            or captured is None or expiry is None or not captured <= now < min(expiry, card_expiry)
            or not 0 < expiry - captured <= 300
            or any(type(size) is not int for size in (width, height))
            or (width, height) != (photo["width"], photo["height"])):
        return None
    return {**photo, "session_id": session_id, "target_id": target_id, "path": path,
            "deadline": min(expiry, card_expiry)}


def public_photo(pixels, asset):
    return {"source": pixels, **{key: asset[key] for key in PHOTO_FRAME_FIELDS}}


def photo_was_withdrawn(row, session_id, entry_id, photo_id):
    if (not isinstance(row, dict) or type(row.get("schema_version")) is not int or row["schema_version"] != 3
            or row.get("session_id") != session_id or row.get("entry_id") != entry_id
            or row.get("photo_id") != photo_id or "moment_id" in row):
        return False
    artwork = row.get("artwork")
    return (isinstance(artwork, dict) and artwork.get("state") == "withdrawn"
            and artwork.get("reason") == "source_withdrawn" and artwork.get("url") is None
            and all(artwork.get(key) is False for key in (
                "current_display_allowed", "active_flow_display_allowed", "historical_display_allowed")))


def flow_photo_leases(session, language, now):
    if session.get("runtime_state") != "active":
        return ()
    broadcast = session.get("broadcast", {})
    rows = broadcast.get("session_media")
    if (not isinstance(rows, list) or not 1 <= len(rows) <= 64
            or not any(isinstance(row, dict) and row.get("schema_version") == 3 for row in rows)):
        return ()
    sid = session["session_id"]
    if not isinstance(broadcast.get("session"), dict) or broadcast["session"].get("session_id") != sid:
        return ()
    moments = broadcast.get("dj_moments", [])
    for card in live_presentations(session, now=now):
        if not card.get("live_impression_display") or card["requires_spotify_attribution"]:
            continue
        mid = card["moment_id"]
        raw = next(moment for moment in moments if isinstance(moment, dict) and moment.get("moment_id") == mid)
        ends = [timestamp(card["source_expires_at"])]
        if card["current"]:
            ends.append(timestamp(card["display_expires_at"]))
        deadline = min((value for value in ends if value is not None), default=float("inf"))
        leases = tuple({**lease, "moment_id": mid} for lease in bundled_photo_leases(
            raw["live_impression"], language, rows, sid, ("moment_id", mid),
            "current" if card["current"] else "active_flow", now, deadline,
        ))
        if leases:
            return leases
    return ()


class ImpressionImages(ForecastImages):
    def show(self, binding=None, lease=None, *, retry=False):
        self.visible = bool(binding and lease and private_binding_allowed(binding))
        if self.visible:
            if (retry and (binding, lease) == (self.binding, self.desired)
                    and self.attempted and not self.running and not self.public and self.attempts < 32):
                self.attempted = False
                self.changed.emit()
            self._set_lease(binding, lease)
        else:
            self._set_lease(None, None)

    def fetch(self, binding, lease, allowed):
        return fetch_artwork(binding, lease, allowed, expected_sha256=lease["revision"])

    def public_pixels(self, pixels):
        return public_photo(pixels, self.desired)

    def snapshot(self):
        pixels = super().snapshot()
        if pixels or not self._valid(self.generation):
            return pixels
        can_retry = self.attempt_session != self._attempt_bucket() or self.attempts < 32
        return {"status": "loading" if self.running or (not self.attempted and can_retry) else "unavailable",
                "can_retry": can_retry}

    @Slot(object)
    def _finish(self, result):
        generation, pixels = result
        super()._finish(result)
        if not pixels and self._valid(generation):
            self.changed.emit()


class FlowImpressionImages(ImpressionImages):
    def __init__(self, owner):
        super().__init__(owner)
        self.options = ()

    def sync(self):
        if self.closed:
            return
        binding = None
        options = ()
        if (self.visible and self.owner._foreground and self.owner._running_action not in {"start", "end"}
                and private_scope_allowed(self.owner)):
            try:
                binding = self.owner.transport.binding()
                if private_binding_allowed(binding):
                    options = flow_photo_leases(self.owner._session, binding.language, self.owner._clock.now())
            except (SessionError, KeyError, TypeError, AttributeError, ValueError):
                binding = None
        lease = options[0] if options else None
        current = self.desired
        if lease and current and binding == self.binding:
            lease = next((option for option in options if option["session_id"] == current["session_id"]
                          and option["moment_id"] == current["moment_id"]
                          and option["photo_id"] == current["photo_id"]), lease)
        options_changed = options != self.options
        selected_changed = (binding if lease else None, lease) != (self.binding, current)
        self.options = options
        self._set_lease(binding if lease else None, lease)
        if options_changed and not selected_changed:
            self.changed.emit()

    def _set_lease(self, binding, lease):
        super()._set_lease(binding, lease)
        if self.options and lease:
            deadline = min(option["deadline"] for option in self.options)
            self.deadline_timer.start(max(1, ceil((deadline - self.owner._clock.now()) * 1000)))

    def _deadline_tick(self):
        self.sync()

    def snapshot(self):
        pixels = super().snapshot()
        if not self._valid(self.generation):
            return pixels
        now = self.owner._clock.now()
        return {**pixels, "moment_id": self.desired["moment_id"], "photo_id": self.desired["photo_id"],
                "photo_ids": [lease["photo_id"] for lease in self.options if now < lease["deadline"]]}

    def select(self, session_id, moment_id, photo_id):
        self.sync()
        if (not self._valid(self.generation) or self.desired["session_id"] != session_id
                or self.desired["moment_id"] != moment_id):
            return
        now = self.owner._clock.now()
        for lease in self.options:
            if lease["photo_id"] == photo_id and now < lease["deadline"]:
                self.show(self.binding, lease, retry=True)
                return

    def public_pixels(self, pixels):
        return {**super().public_pixels(pixels), "moment_id": self.desired["moment_id"]}


class SavedImpressionImages(ForecastImages):
    def __init__(self, owner):
        super().__init__(owner)
        self.asset_deadline = None
        self.was_available = False
        self.view = ""
        self.withdrawn = False

    def set_view(self, view):
        if view not in ("flow", "timeline", "") or view == self.view:
            return
        self.view = view
        self.visible = bool(view)
        self.withdrawn = False
        self._set_lease(None, None)
        self.sync()
        self.changed.emit()

    def available(self):
        artwork = self.owner._caps.get("session_artwork")
        impression = artwork.get("live_impression") if isinstance(artwork, dict) else None
        return (self.visible and self.owner._foreground and private_scope_allowed(self.owner)
                and not self.owner.backend.demoMode and self.owner._history_supported()
                and artwork is not None and isinstance(impression, dict)
                and artwork.get("owner_only") is True and artwork.get("explicit_prepare") is True
                and artwork.get("image_requires_device_auth") is True
                and type(impression.get("schema_version")) is int and impression["schema_version"] == 1
                and type(impression.get("contract_version")) is int and impression["contract_version"] == 3)

    def reference(self, session_id, entry_id, binding, photo_id=""):
        if not self.available() or not private_binding_allowed(binding):
            return None
        runtime = self.owner._session
        same_session = runtime.get("session_id") == session_id
        active = same_session and runtime.get("runtime_state") == "active"
        if self.view == "flow":
            if not active or not self.owner._view_active:
                return None
            historical = False
            session_retained_until = None
        else:
            timeline = self.owner._timeline
            header = timeline.get("session", {})
            historical = header.get("read_only") is True
            if historical:
                if same_session or header.get("lifecycle_status") not in ("ENDED", "INTERRUPTED"):
                    return None
            elif not active or header.get("read_only") is not False:
                return None
            session_retained_until = timeline.get("_session_deadline")
        entry = self.owner._entry_selection_row({"session_id": session_id, "entry_id": entry_id}, self.view)
        if (not entry or entry.get("archive_basis") != "public_live_impression_v1"
                or not entry.get("live_impression_display") or entry.get("current_display_allowed") is not False
                or entry.get("historical_view_only") is not True):
            return None
        expiry = timestamp(entry.get("retained_until"))
        deadline = min(expiry, session_retained_until or expiry)
        photo = original_photo(entry.get("live_impression"), normalize_language(binding.language), photo_id)
        if photo and deadline > self.owner._clock.now():
            return {"session_id": session_id, "entry_id": entry_id, "retained_deadline": deadline, "photo": photo,
                    "view": self.view, "audience": "historical" if historical else "active_flow"}
        return None

    def sync(self):
        if self.desired and not self._valid(self.generation):
            self.withdrawn = False
            self._set_lease(None, None)
        available = self.available()
        if self.was_available != available:
            self.was_available = available
            self.changed.emit()

    def _valid(self, generation):
        if not super()._valid(generation):
            return False
        try:
            original = self.desired["reference"]
            return ((self.asset_deadline is None or self.owner._clock.now() < self.asset_deadline)
                    and self.reference(original["session_id"], original["entry_id"], self.binding,
                                       original["photo"]["photo_id"]) == original)
        except (SessionError, KeyError, TypeError, AttributeError, ValueError):
            return False

    def select(self, session_id, entry_id, photo_id=""):
        if self.closed or self.running:
            return False
        same_target = (self.desired and self.desired["reference"]["entry_id"] == entry_id
                       and self.desired["session_id"] == session_id
                       and (not photo_id or self.desired["reference"]["photo"]["photo_id"] == photo_id))
        if same_target and self._valid(self.generation):
            if self.withdrawn:
                return False
            if self.public:
                self._set_lease(None, None)
                return True
        try:
            binding = self.owner.transport.binding()
            reference = self.reference(session_id, entry_id, binding, photo_id)
        except (SessionError, TypeError, AttributeError, ValueError):
            return False
        if not reference:
            return False
        self._set_lease(None, None)
        self.asset_deadline = None
        self.withdrawn = False
        deadline = min(reference["retained_deadline"], self.owner._clock.now() + 300)
        self._set_lease(binding, {"session_id": session_id, "reference": reference, "deadline": deadline})
        self.changed.emit()
        return True

    def fetch(self, binding, lease, allowed):
        reference = lease["reference"]
        sid, eid, photo = reference["session_id"], reference["entry_id"], reference["photo"]
        if not allowed():
            return None
        reply = self.owner.transport.prepare_saved_impression_photo(binding, sid, eid, photo["photo_id"])
        rows = reply.get("session_media")
        if (not allowed() or reply.get("success") is not True or type(reply.get("contract_version")) is not int
                or reply["contract_version"] != 3 or not isinstance(rows, list) or len(rows) != 1):
            return None
        if photo_was_withdrawn(rows[0], sid, eid, photo["photo_id"]):
            return "withdrawn"
        asset = prepared_photo_lease(photo, rows, sid, ("entry_id", eid), reference["audience"], self.owner._clock.now(),
                                     reference["retained_deadline"])
        if not asset:
            return None
        pixels = fetch_artwork(binding, asset, lambda: allowed() and self.owner._clock.now() < asset["deadline"],
                               expected_sha256=photo["revision"])
        return (pixels, asset) if pixels else None

    def public_pixels(self, result):
        pixels, asset = result
        self.asset_deadline = asset["deadline"]
        return public_photo(pixels, asset)

    @Slot(object)
    def _finish(self, result):
        generation, outcome = result
        if outcome == "withdrawn":
            if self._valid(generation):
                self.withdrawn = True
            result = generation, None
        super()._finish(result)
        self.changed.emit()

    def state(self):
        output = {"available": self.available(), "view": self.view}
        if self.desired and self._valid(self.generation):
            photo = dict(self.public)
            reference = self.desired["reference"]
            status = "withdrawn" if self.withdrawn else "ready" if photo else "loading" if self.running else "unavailable"
            return {**output, "session_id": reference["session_id"], "entry_id": reference["entry_id"],
                    "photo_id": reference["photo"]["photo_id"], "status": status, **photo}
        return output
