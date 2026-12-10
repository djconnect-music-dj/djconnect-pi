"""Short-lived read-only projection of an owner Horizon preview."""
from hashlib import sha256
from re import fullmatch

from .session_forecast_image import fetch_proxy_pixels
from .session_playback_artwork import PROXY_PATH, PlaybackArtwork, rounded_rendition
from .session_projection import text, timestamp

WINDOW_SECONDS = 45


class HorizonPreview:
    def __init__(self):
        self._scope = None
        self._deadlines = {}
        self._card = None
        self._deadline = 0
        self._artwork = None

    def receive(self, session, scope, playback, now):
        self._card = None
        self._artwork = None
        if scope is None or playback.get("state") != "playing":
            return
        if self._scope != scope:
            self._scope = scope
            self._deadlines.clear()
        broadcast = session.get("broadcast", {})
        if not isinstance(broadcast, dict):
            return
        preview = broadcast.get("horizon_moment")
        runtime = broadcast.get("session", {})
        if not isinstance(preview, dict) or not isinstance(runtime, dict):
            return
        session_id = session.get("session_id")
        preview_id = text(preview.get("preview_id"), 64)
        story = text(preview.get("text"), 4096)
        expiry = timestamp(preview.get("expires_at"))
        track = preview.get("track")
        remaining = playback.get("duration_ms", 0) - playback.get("position_ms", 0)
        if (runtime.get("runtime_state") != "active" or runtime.get("session_id") != session_id
                or type(preview.get("contract_version")) is not int or preview["contract_version"] != 1
                or preview.get("type") != "horizon" or not fullmatch(r"[a-f0-9]{64}", preview_id)
                or preview.get("session_id") != session_id or preview.get("current_item_id") != playback.get("item_id")
                or not story.strip() or expiry is None or expiry <= now or not isinstance(track, dict)
                or not 0 < remaining <= WINDOW_SECONDS * 1000):
            return
        title, artist = (text(track.get(key), 1024) for key in ("title", "artist"))
        source = text(track.get("source_url"), 100)
        match = fullmatch(r"https://open\.spotify\.com/track/([A-Za-z0-9]{22})", source)
        if (not title.strip() or not artist.strip() or not match
                or sha256(f"spotify:track:{match[1]}".encode()).hexdigest()[:24] != track.get("item_id")):
            return
        if preview_id not in self._deadlines and len(self._deadlines) >= 128:
            return
        deadline = min(expiry, now + remaining / 1000, self._deadlines.get(preview_id, float("inf")))
        self._deadlines[preview_id] = deadline
        if now < deadline:
            self._deadline = deadline
            self._card = {"preview_id": preview_id, "title": title, "artist": artist,
                          "text": story, "source_url": source}
            path = track.get("artwork_url")
            if isinstance(path, str) and PROXY_PATH.fullmatch(path):
                self._artwork = {"session_id": session_id, "preview_id": preview_id, "item_id": track["item_id"],
                                 "source_url": source, "path": path, "deadline": deadline}

    def snapshot(self, scope, now):
        return self._card.copy() if self._card and scope == self._scope and now < self._deadline else {}

    def artwork(self, scope, now):
        if self._artwork and self._card and scope == self._scope and now < self._deadline:
            return self._artwork.copy()
        return None

    def expire(self, scope, now):
        if self._card and (scope != self._scope or now >= self._deadline):
            self._card = None
            self._artwork = None
            return True
        return False


class HorizonPreviewArtwork(PlaybackArtwork):
    def sync(self):
        if self.closed:
            return
        binding, lease = self.owner.horizon_artwork_lease() if self.visible else (None, None)
        self._set_lease(binding, lease)

    def _valid(self, generation):
        return super()._valid(generation) and (self.binding, self.desired) == self.owner.horizon_artwork_lease()

    def fetch(self, binding, lease, allowed):
        path = lease["path"]
        if not PROXY_PATH.fullmatch(path):
            return ""
        # Horizon has one 84–100 px cover, not the current track's dual hero/inline renditions.
        result = fetch_proxy_pixels(
            binding, path, allowed, rendition=lambda image: rounded_rendition(image, limit=128, fraction=0.11),
        )
        return result[1] if result else ""

    def public_pixels(self, pixels):
        return {"source": pixels, **{key: self.desired[key] for key in ("session_id", "preview_id", "source_url")}}
