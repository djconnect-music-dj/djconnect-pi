"""Short-lived read-only projection of an owner Horizon preview."""
from hashlib import sha256
from re import fullmatch

from .session_projection import text, timestamp

WINDOW_SECONDS = 45


class HorizonPreview:
    def __init__(self):
        self._scope = None
        self._deadlines = {}
        self._card = None
        self._deadline = 0

    def receive(self, session, scope, playback, now):
        self._card = None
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
            self._card = {"title": title, "artist": artist, "text": story, "source_url": source}

    def snapshot(self, scope, now):
        return self._card.copy() if self._card and scope == self._scope and now < self._deadline else {}

    def expire(self, scope, now):
        if self._card and (scope != self._scope or now >= self._deadline):
            self._card = None
            return True
        return False
