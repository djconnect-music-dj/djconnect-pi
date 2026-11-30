"""Owner-only image lease for the original photo of a requested Live Impression."""

import re

from .session_artwork import PATH, fetch_artwork
from .session_forecast_image import ForecastImages
from .session_projection import safe_link, text, timestamp
from .session_transport import private_binding_allowed


def requested_photo_lease(result, session_id, moment_id, language, now, card_expiry):
    photos = result["moment"]["live_impression"].get("photos")
    rows = result.get("session_media")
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
    matching = [row for row in rows if isinstance(row, dict) and row.get("photo_id") == photo_id]
    if len(matching) != 1:
        return None
    row = matching[0]
    artwork = row.get("artwork")
    if (type(row.get("schema_version")) is not int or row["schema_version"] != 3
            or row.get("session_id") != session_id or row.get("moment_id") != moment_id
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
            or artwork.get("active_flow_display_allowed") is not True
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


class RequestedImpressionImages(ForecastImages):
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
