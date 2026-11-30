"""Owner-only image leases for original Live Impression photos."""

import re

from .session_artwork import PATH, fetch_artwork
from .session_forecast_image import ForecastImages
from .session_history_view import live_presentations
from .session_projection import safe_link, text, timestamp
from .session_transport import (
    SessionError,
    private_binding_allowed,
    private_scope_allowed,
)


def requested_photo_lease(result, session_id, moment_id, language, now, card_expiry):
    return prepared_photo_lease(result["moment"]["live_impression"], result.get("session_media"),
                                session_id, moment_id, language, now, card_expiry)


def prepared_photo_lease(impression, rows, session_id, moment_id, language, now, card_expiry, *, current=False):
    photos = impression.get("photos")
    if not isinstance(photos, list) or not 1 <= len(photos) <= 3 or not isinstance(photos[0], dict):
        return None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        return None
    photo = photos[0]
    photo_id = text(photo.get("photo_id"), 128)
    revision = text(photo.get("revision"), 64)
    source = safe_link(photo.get("source_url"))
    alt_text = photo.get("alt_text")
    alt = text(alt_text.get(language), 4096) if isinstance(alt_text, dict) else ""
    credit = text(photo.get("credit"), 4096)
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", photo_id) or not re.fullmatch(r"[a-f0-9]{64}", revision)
            or not source or not safe_link(photo.get("license_url")) or not alt or not credit):
        return None
    matching = [row for row in rows if isinstance(row, dict) and row.get("photo_id") == photo_id
                and row.get("moment_id") == moment_id]
    if len(matching) != 1:
        return None
    row = matching[0]
    artwork = row.get("artwork")
    if (type(row.get("schema_version")) is not int or row["schema_version"] != 3
            or row.get("session_id") != session_id
            or "entry_id" in row or not isinstance(artwork, dict)):
        return None
    expected = {
        "state": "ready", "subject": {"provider": "public_research", "type": "event_photo", "uri": photo_id},
        "role": "live_impression", "resolution_basis": "original_bound", "edition_basis": "not_applicable",
        "source_url": source, "media_revision": revision, "usage_basis": "licensed_event_image_owner_display",
        "cache_policy": "no-store",
    }
    captured, expiry = timestamp(artwork.get("captured_at")), timestamp(artwork.get("expires_at"))
    path = artwork.get("url")
    width, height = artwork.get("width"), artwork.get("height")
    if (any(artwork.get(field) != value for field, value in expected.items())
            or artwork.get("current_display_allowed" if current else "active_flow_display_allowed") is not True
            or artwork.get("historical_display_allowed") is not False
            or artwork.get("requires_device_auth") is not True
            or artwork.get("crop_allowed") is not False or artwork.get("upscale_allowed") is not False
            or not isinstance(path, str) or not re.fullmatch(PATH, path) or path.split("/")[-2] != session_id
            or captured is None or expiry is None or not captured <= now < min(expiry, card_expiry)
            or not 0 < expiry - captured <= 300
            or any(type(size) is not int or not 0 < size <= 2048 for size in (width, height))
            or width * height > 4_000_000):
        return None
    return {"session_id": session_id, "path": path, "deadline": min(expiry, card_expiry),
            "width": width, "height": height, "alt": alt, "credit": credit}


def flow_photo_lease(session, language, now):
    if session.get("runtime_state") != "active":
        return None
    broadcast = session.get("broadcast", {})
    rows = broadcast.get("session_media")
    if (not isinstance(rows, list) or not 1 <= len(rows) <= 64
            or not any(isinstance(row, dict) and row.get("schema_version") == 3 for row in rows)):
        return None
    sid = session["session_id"]
    if not isinstance(broadcast.get("session"), dict) or broadcast["session"].get("session_id") != sid:
        return None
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
        lease = prepared_photo_lease(raw["live_impression"], rows, sid, mid, language, now, deadline,
                                     current=card["current"])
        if lease:
            return {**lease, "moment_id": mid}
    return None


class ImpressionImages(ForecastImages):
    def show(self, binding=None, lease=None):
        self.visible = bool(binding and lease and private_binding_allowed(binding))
        if self.visible:
            self._set_lease(binding, lease)
        else:
            self._set_lease(None, None)

    def fetch(self, binding, lease, allowed):
        return fetch_artwork(binding, lease, allowed)

    def public_pixels(self, pixels):
        return {"source": pixels, **{key: self.desired[key] for key in ("width", "height", "alt", "credit")}}


class FlowImpressionImages(ImpressionImages):
    def sync(self):
        if self.closed:
            return
        binding = lease = None
        if (self.visible and self.owner._foreground and self.owner._running_action not in {"start", "end"}
                and private_scope_allowed(self.owner)):
            try:
                binding = self.owner.transport.binding()
                if private_binding_allowed(binding):
                    lease = flow_photo_lease(self.owner._session, binding.language, self.owner._clock.now())
            except (SessionError, KeyError, TypeError, AttributeError, ValueError):
                binding = None
        self._set_lease(binding if lease else None, lease)

    def public_pixels(self, pixels):
        return {**super().public_pixels(pixels), "moment_id": self.desired["moment_id"]}
