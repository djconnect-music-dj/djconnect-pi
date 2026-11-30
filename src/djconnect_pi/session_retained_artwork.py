"""Temporary, prepared artwork bound to the original retained entry."""
import re
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal

from .session_artwork import PATH, fetch_artwork
from .session_forecast_image import ForecastImages
from .session_projection import text, timestamp
from .session_transport import (
    SessionError,
    private_binding_allowed,
    private_scope_allowed,
)


def retained_artwork_lease(entry, audience, language, now, session_deadline=None):
    if (not isinstance(entry, dict) or audience not in ("active_flow", "historical", "reply")
            or entry.get("state") == "source_withdrawn"):
        return None
    try:
        sid, eid = entry["session_id"], entry["entry_id"]
        media = entry["session_media"]
        art = media["artwork"]
        subject = art["subject"]
        match = re.fullmatch(r"spotify:(track|album|artist):([A-Za-z0-9]{22})", text(subject.get("uri"), 36))
        if not match:
            return None
        subject_type, identity = match.groups()
        source_url = f"https://open.spotify.com/{subject_type}/{identity}"
        album = subject.get("album_uri")
        album_uri = album is not None and re.fullmatch(r"spotify:album:[A-Za-z0-9]{22}", text(album, 36))
        if album is not None and not album_uri:
            return None
        if entry.get("kind") == "conversation_dj":
            if (audience not in ("reply", "historical") or entry.get("role") != "assistant"
                    or art.get("role") != "captured_reply_subject"
                    or art.get("reply_display_allowed") is not True or art.get("current_display_allowed") is not False
                    or art.get("active_flow_display_allowed") is not False
                    or art.get("historical_display_allowed") is not (audience == "historical")
                    or (subject_type == "track" and (not album_uri or art.get("edition_basis") != "original_bound"))
                    or (subject_type == "album" and (album not in (None, subject["uri"]) or art.get("edition_basis") != "original_bound"))
                    or (subject_type == "artist" and (album is not None or art.get("edition_basis") != "not_applicable"))):
                return None
        elif not _playback_thumbnail_matches(entry, art, subject_type, source_url, album, audience):
            return None
        captured, expires = timestamp(art["captured_at"]), timestamp(art["expires_at"])
        retained = timestamp(entry["retained_until"])
        alt = art["alt_text"][language]
        path = art["url"]
        if (entry["historical_view_only"] is not True or entry["current_display_allowed"] is not False
                or type(media["schema_version"]) is not int or media["schema_version"] != 1
                or media["session_id"] != sid or media["entry_id"] != eid or "moment_id" in media
                or not re.fullmatch(r"[a-f0-9]{24}", text(media["revision"], 24))
                or not re.fullmatch(r"[a-f0-9]{24}", text(art["media_revision"], 24))
                or art["state"] != "ready" or art["resolution_basis"] != "resolved_now"
                or subject["provider"] != "spotify" or subject["type"] != subject_type
                or art["source_url"] != source_url or art["attribution"] != {"provider": "Spotify", "mark": "spotify", "url": source_url}
                or art["usage_basis"] != "spotify_temporary_owner_display" or art["cache_policy"] != "no-store"
                or art["crop_allowed"] is not False or art["requires_device_auth"] is not True
                or not text(alt, 512).strip() or not isinstance(path, str) or not re.fullmatch(PATH, path)
                or path.split("/")[-2] != sid or not 0 < expires - captured <= 300.001 or not captured <= now < expires
                or retained is None or now >= retained
                or any(type(art.get(key)) is not int or not 0 < art[key] <= 2048 for key in ("width", "height"))
                or art["width"] * art["height"] > 4_000_000):
            return None
        deadline = min(expires, retained, session_deadline if session_deadline is not None else retained)
        if now < deadline:
            return {"session_id": sid, "entry_id": eid, "path": path, "deadline": deadline,
                    "revision": media["revision"], "media_revision": art["media_revision"],
                    "alt": alt, "source_url": source_url, "width": art["width"], "height": art["height"], "role": art["role"]}
    except (KeyError, TypeError, AttributeError, ValueError):
        return None
    return None


def _playback_thumbnail_matches(entry, art, subject_type, source_url, album, audience):
    observation = entry.get("playback")
    return (audience != "reply" and entry.get("kind") == "playback_observed" and isinstance(observation, dict)
            and observation.get("provider") == "Spotify" and observation.get("source_url") == source_url
            and observation.get("coverage") == "observed_playing_not_full_listen"
            and subject_type == "track" and art.get("role") == "playback_thumbnail"
            and art.get("edition_basis") in ("original_bound", "provider_resolved_now")
            and (album or art["edition_basis"] == "provider_resolved_now")
            and observation.get("album_uri") in (None, "", album) and art.get(audience + "_display_allowed") is True)


class RetainedEntryImage(ForecastImages):
    def __init__(self, collection, target):
        super().__init__(collection.owner, executor=collection.executor)
        self.collection = collection
        self.target = target
        self.visible = True

    def sync(self):
        self._set_lease(*self.collection.admission(self.target))

    def _valid(self, generation):
        return super()._valid(generation) and self.collection.admission(self.target) == (self.binding, self.desired)

    def fetch(self, binding, lease, allowed):
        return fetch_artwork(binding, lease, allowed)

    def public_pixels(self, pixels):
        fields = ("alt", "source_url", "role", "width", "height")
        return {"source": pixels, **{field: self.desired[field] for field in fields},
                "view": self.target[0], "session_id": self.target[1], "revision": self.desired["revision"]}


class RetainedEntryArtwork(QObject):
    changed = Signal()
    aboutToChange = Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.targets = []
        self.images = {}
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="djconnect-retained-artwork")
        self.closed = False

    def observe(self, view, session_id, entry_ids):
        if self.closed:
            return
        unique = dict.fromkeys(entry_id for entry_id in entry_ids[:12] if text(entry_id, 128))
        self.targets = [(view, session_id, entry_id) for entry_id in unique] if view in ("flow", "timeline") and text(session_id, 128) else []
        self.sync()

    def admission(self, target):
        view, sid, entry_id = target
        owner = self.owner
        if (self.closed or target not in self.targets or not owner._foreground or owner.backend.demoMode
                or owner._running_action in ("start", "end") or not private_scope_allowed(owner)
                or not owner._history_supported() or owner._caps.get("capabilities", {}).get("session_artwork") is not True
                or type(owner._caps.get("contract_versions", {}).get("session_artwork")) is not int
                or owner._caps["contract_versions"]["session_artwork"] != 1):
            return None, None
        active = owner._session.get("session_id") == sid and owner._session.get("runtime_state") == "active"
        header = owner._timeline.get("session", {})
        historical = (view == "timeline" and header.get("read_only") is True
                      and header.get("lifecycle_status") in ("ENDED", "INTERRUPTED") and not active)
        live = active and (view == "flow" and owner._view_active or view == "timeline" and header.get("read_only") is False)
        if not historical and not live:
            return None, None
        try:
            binding = owner.transport.binding()
            if not private_binding_allowed(binding):
                return None, None
            entry = owner._entry_selection_row({"session_id": sid, "entry_id": entry_id}, view)
            reply = entry and entry.get("kind") == "conversation_dj"
            if reply:
                supported = owner._caps["contract_versions"].get("captured_reply_artwork")
                if (owner._caps["capabilities"].get("captured_reply_artwork") is not True
                        or type(supported) is not int or supported != 1):
                    return None, None
            audience = "historical" if historical else "reply" if reply else "active_flow"
            lease = retained_artwork_lease(entry, audience,
                binding.language, owner._clock.now(), owner._timeline.get("_session_deadline") if view == "timeline" else None)
        except (SessionError, AttributeError, KeyError, TypeError, ValueError):
            return None, None
        return (binding, lease) if lease else (None, None)

    def sync(self):
        if self.closed:
            return
        for target in list(self.images):
            if target not in self.targets:
                self._remove(target)
        for target in self.targets:
            image = self.images.get(target)
            if image is None:
                binding, lease = self.admission(target)
                if not lease:
                    continue
                image = self.images[target] = RetainedEntryImage(self, target)
                image.changed.connect(self.changed.emit)
                image.aboutToChange.connect(self.aboutToChange.emit)
                image._set_lease(binding, lease)
            else:
                image.sync()

    def _remove(self, target):
        image = self.images.pop(target)
        image.shutdown()
        image.deleteLater()

    def snapshot(self):
        return {target[2]: pixels for target, image in self.images.items() if (pixels := image.snapshot())}

    def shutdown(self):
        self.closed = True
        for target in list(self.images):
            self._remove(target)
        self.executor.shutdown(wait=False, cancel_futures=True)
