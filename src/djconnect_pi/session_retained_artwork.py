"""Temporary, prepared artwork bound to the original retained entry."""
import re
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from math import ceil

from PySide6.QtCore import QObject, Signal, Slot

from .session_artwork import PATH, fetch_artwork
from .session_forecast_image import ForecastImages
from .session_projection import music_announcement_track_url, text, timestamp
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
        elif entry.get("kind") == "dj_moment":
            if not _contribution_artwork_matches(art, subject_type, album, audience):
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


def _contribution_artwork_matches(art, subject_type, album, audience):
    # Already granted exact entry, never use a playback/captured-reply role or
    # reinterpret a moment/current-only grant as a historic asset.
    if (audience not in ("active_flow", "historical")
            or art.get("historical_display_allowed") is not (audience == "historical")
            or art.get("active_flow_display_allowed") is not (audience == "active_flow")
            or type(art.get("current_display_allowed")) is not bool
            or (audience == "historical" and art["current_display_allowed"] is not False)):
        return False
    role, edition = art.get("role"), art.get("edition_basis")
    if subject_type == "artist":
        return role == "contextual_artist" and edition == "not_applicable" and album is None
    if subject_type == "album":
        return role == "cover" and edition == "original_bound" and album is None
    return role == "cover" and (edition == "provider_resolved_now" or edition == "original_bound" and album is not None)


def _spotify_playback_observation(entry):
    observation = entry.get("playback")
    if (entry.get("kind") == "playback_observed" and isinstance(observation, dict)
            and observation.get("provider") == "Spotify"
            and observation.get("coverage") == "observed_playing_not_full_listen"
            and re.fullmatch(r"https://open\.spotify\.com/track/[A-Za-z0-9]{22}", text(observation.get("source_url"), 64))):
        return observation
    return {}


def _playback_thumbnail_matches(entry, art, subject_type, source_url, album, audience):
    observation = _spotify_playback_observation(entry)
    original_album = observation.get("album_uri")
    return (audience != "reply" and observation.get("source_url") == source_url
            and subject_type == "track" and art.get("role") == "playback_thumbnail"
            and art.get("edition_basis") in ("original_bound", "provider_resolved_now")
            and (album or art["edition_basis"] == "provider_resolved_now")
            and (not original_album or original_album == album and art["edition_basis"] == "original_bound")
            and (audience != "historical" or (art.get("current_display_allowed") is False
                                               and art.get("active_flow_display_allowed") is False))
            and art.get(audience + "_display_allowed") is True)


class RetainedImageReader(ForecastImages):
    def __init__(self, collection):
        super().__init__(collection.owner, executor=collection)
        self.collection = collection

    def _start(self):
        if self.collection.has_worker_slot:
            super()._start()


class RetainedEntryImage(RetainedImageReader):
    def __init__(self, collection, target):
        super().__init__(collection)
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


class RetainedArtworkPreparation(RetainedImageReader):
    def __init__(self, collection, *, announcement_source=None):
        super().__init__(collection)
        self.announcement_source = announcement_source
        self.asset = None
        self.asset_deadline = None
        self.finished = False

    def reference(self, target):
        binding, entry, audience, session_deadline = self.collection.context(target)
        capability = self.owner._caps.get("session_artwork")
        if (not entry or not isinstance(capability, dict)
                or type(capability.get("contract_version")) is not int or capability["contract_version"] != 1
                or capability.get("explicit_prepare") is not True or capability.get("owner_only") is not True
                or capability.get("image_requires_device_auth") is not True
                or entry.get("historical_view_only") is not True or entry.get("current_display_allowed") is not False):
            return None, None
        if entry.get("kind") == "conversation_dj":
            if (capability.get("captured_reply_subjects") is not True or entry.get("role") != "assistant"
                    or not text(entry.get("text")).strip()):
                return None, None
        elif entry.get("kind") == "dj_moment":
            # The private provider reference deliberately isn't in the retained
            # projection. Only expose the existing explicit prepare affordance
            # for visibly Spotify-linked contributions; Core decides eligibility.
            if audience not in ("active_flow", "historical") or not re.fullmatch(
                    r"https://open\.spotify\.com/(track|album|artist)/[A-Za-z0-9]{22}",
                    text(entry.get("spotify_source_url"), 100)):
                return None, None
        elif not re.fullmatch(r"spotify:album:[A-Za-z0-9]{22}",
                text(_spotify_playback_observation(entry).get("album_uri"), 36)):
            return None, None
        retained = timestamp(entry.get("retained_until"))
        if retained is None:
            return None, None
        deadline = min(retained, session_deadline) if session_deadline is not None else retained
        if deadline <= self.owner._clock.now():
            return None, None
        return binding, {"target": target, "session_id": entry["session_id"], "deadline": None,
                         "retained_until": deadline, "audience": audience,
                         "epoch": self.owner._view_epoch, "entry": {key: value for key, value in entry.items() if key != "session_media"},
                         "media": entry.get("session_media")}

    def available(self, target):
        binding, reference = self.reference(target)
        if not reference:
            return False
        media = reference["media"]
        if media is not None:
            if (not isinstance(media, dict) or media.get("session_id") != target[1] or media.get("entry_id") != target[2]
                    or type(media.get("schema_version")) is not int or media["schema_version"] != 1
                    or "moment_id" in media or not isinstance(media.get("artwork"), dict)):
                return False
            artwork = media["artwork"]
            if artwork.get("state") in ("loading", "withdrawn") or artwork.get("reason") == "source_withdrawn":
                return False
        return retained_artwork_lease({**reference["entry"], "session_media": media}, reference["audience"],
                                      binding.language, self.owner._clock.now(), reference["retained_until"]) is None

    @property
    def busy(self):
        return self.running or (self.desired is not None and not self.attempted)

    def start(self, target):
        if (self.closed or self.busy or not self.available(target)
                or (self.desired and target == self.desired["target"] and self.snapshot())):
            return False
        binding, reference = self.reference(target)
        if not reference:
            return False
        self.clear()
        self.visible = True
        self.attempts = 0
        self._set_lease(binding, deepcopy(reference))
        self.changed.emit()
        return True

    def clear(self):
        self.asset = self.asset_deadline = None
        self.finished = False
        self.visible = False
        self._set_lease(None, None)

    def sync(self):
        if self.desired and not self._valid(self.generation):
            self.clear()

    def _valid(self, generation):
        if not super()._valid(generation) or (self.asset_deadline is not None
                                              and self.owner._clock.now() >= self.asset_deadline):
            return False
        binding, reference = self.reference(self.desired["target"])
        if not reference or binding != self.binding:
            return False
        media = reference["media"]
        if self.asset is not None and media == self.asset:
            reference["media"] = self.desired["media"]
        return reference == self.desired

    def fetch(self, binding, lease, allowed):
        if not allowed():
            return None
        _view, sid, entry_id = lease["target"]
        response = self.owner.transport.prepare_retained_artwork(binding, sid, entry_id)
        if (not allowed() or not isinstance(response, dict) or response.get("success") is not True
                or type(response.get("contract_version")) is not int or response["contract_version"] != 1):
            return None
        rows = response.get("session_media")
        if not isinstance(rows, list) or len(rows) != 1:
            return None
        media = rows[0]
        asset = retained_artwork_lease({**lease["entry"], "session_media": media}, lease["audience"],
                                     binding.language, self.owner._clock.now(), lease["retained_until"])
        if not asset:
            return None
        if self.announcement_source:
            subject = media["artwork"]["subject"]
            if (asset["role"] != "cover"
                    or (asset["source_url"], subject.get("album_uri")) != self.announcement_source):
                return None
        pixels = fetch_artwork(binding, asset, lambda: allowed() and self.owner._clock.now() < asset["deadline"])
        return (pixels, asset, media) if pixels else None

    def public_pixels(self, result):
        pixels, asset, self.asset = result
        self.asset_deadline = asset["deadline"]
        self.deadline_timer.start(max(1, ceil(1000 * (self.asset_deadline - self.owner._clock.now()))))
        fields = ("alt", "source_url", "role", "width", "height")
        view, sid, _entry_id = self.desired["target"]
        return {"source": pixels, **{field: asset[field] for field in fields},
                "view": view, "session_id": sid, "explicit": True}

    @Slot(object)
    def _finish(self, result):
        generation, outcome = result
        self.finished = self._valid(generation)
        if outcome and self.owner._clock.now() >= outcome[1]["deadline"]:
            outcome = None
        super()._finish((generation, outcome))
        self.changed.emit()

    def _deadline_tick(self):
        self.sync()
        super()._deadline_tick()


class RetainedEntryArtwork(QObject):
    changed = Signal()
    aboutToChange = Signal()
    _worker_released = Signal()
    _worker_count = 2

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.targets = []
        self.images = {}
        self.preparable = set()
        self.automatic_targets = []
        self.automatic_images = {}
        self.automatic_attempts = {}
        self.automatic_attempted_visible = set()
        self.automatic_binding = None
        self.automatic_settled = False
        self.executor = ThreadPoolExecutor(max_workers=self._worker_count, thread_name_prefix="djconnect-retained-artwork")
        self._running_workers = 0
        self._worker_released.connect(self._release_worker)
        self.closed = False
        self.view = ""
        self.preparation = RetainedArtworkPreparation(self)
        self.preparation.changed.connect(self.changed.emit)
        self.preparation.aboutToChange.connect(self.aboutToChange.emit)

    @property
    def has_worker_slot(self):
        return not self.closed and self._running_workers < self._worker_count

    def submit(self, work):
        self._running_workers += 1

        def run():
            try:
                work()
            finally:
                try:
                    self._worker_released.emit()
                except RuntimeError:
                    pass  # The collection was destroyed while the worker was running.

        return self.executor.submit(run)

    @Slot()
    def _release_worker(self):
        self._running_workers -= 1
        self.preparation._start()
        for target in self.targets:
            if not self.has_worker_slot:
                break
            image = self.images.get(target)
            if image is not None:
                image._start()
        self._sync_automatic()

    def set_view(self, view):
        if view != self.view:
            self.observe(view, "", [])

    def observe(self, view, session_id, entry_ids, automatic_ids=(), settled=False):
        if self.closed:
            return
        unique = dict.fromkeys(entry_id for entry_id in entry_ids[:12] if text(entry_id, 128))
        targets = [(view, session_id, entry_id) for entry_id in unique] if view in ("flow", "timeline") and text(session_id, 128) else []
        self.view = view
        self.targets = targets
        visible = set(automatic_ids[:12])
        self.automatic_targets = [target for target in targets if target[2] in visible]
        self.automatic_attempted_visible.intersection_update(self.automatic_targets)
        self.automatic_settled = settled
        self.sync()

    def _sync_automatic(self):
        binding = self.context(self.automatic_targets[0])[0] if self.automatic_targets else None
        if binding and binding != self.automatic_binding:
            self.automatic_binding = binding
            self.automatic_attempts.clear()
            self.automatic_attempted_visible.clear()
        for target, image in list(self.automatic_images.items()):
            if (target not in self.automatic_targets or binding != image.binding
                    or (image.finished and not image.snapshot())):
                self.automatic_images.pop(target)
                image.shutdown()
                image.deleteLater()
            else:
                image.sync()
        self._start_automatic()

    def _start_automatic(self):
        # Leave both workers available for already admitted art and an explicit tap.
        if (self.closed or self.owner._connection_offline or not self.automatic_settled or self._running_workers
                or self.preparation.busy or len(self.automatic_images) >= 4):
            return
        now = self.owner._clock.now()
        for target in self.automatic_targets:
            if (target in self.automatic_attempted_visible or target not in self.preparable
                    or now < self.automatic_attempts.get(target, 0)
                    or target == (self.preparation.desired or {}).get("target")):
                continue
            _, entry, _, _ = self.context(target)
            if not entry:
                continue
            announcement = None
            if not _spotify_playback_observation(entry):
                if (entry.get("music_announcement_display") is not True
                        or entry.get("archive_basis") != "owner_metadata_narration_v1"):
                    continue
                source_url = music_announcement_track_url(entry)
                album_uri = entry["music_announcement"].get("album_uri") if source_url else None
                if not album_uri:
                    continue
                announcement = (source_url, album_uri)
            self.automatic_attempted_visible.add(target)
            self.automatic_attempts[target] = now + 30
            if len(self.automatic_attempts) > 64:
                self.automatic_attempts.pop(next(iter(self.automatic_attempts)))
            image = RetainedArtworkPreparation(self, announcement_source=announcement)
            self.automatic_images[target] = image
            image.changed.connect(self.changed.emit)
            image.aboutToChange.connect(self.aboutToChange.emit)
            if image.start(target):
                return
            self.automatic_images.pop(target)
            image.shutdown()
            image.deleteLater()

    def context(self, target):
        view, sid, entry_id = target
        owner = self.owner
        if (self.closed or target not in self.targets or not owner._foreground or owner.backend.demoMode
                or owner._running_action in ("start", "end") or not private_scope_allowed(owner)
                or not owner._history_supported() or owner._caps.get("capabilities", {}).get("session_artwork") is not True
                or type(owner._caps.get("contract_versions", {}).get("session_artwork")) is not int
                or owner._caps["contract_versions"]["session_artwork"] != 1):
            return None, None, None, None
        active = owner._session.get("session_id") == sid and owner._session.get("runtime_state") == "active"
        header = owner._timeline.get("session", {})
        historical = (view == "timeline" and header.get("read_only") is True
                      and header.get("lifecycle_status") in ("ENDED", "INTERRUPTED") and not active)
        live = active and (view == "flow" and owner._view_active or view == "timeline" and header.get("read_only") is False)
        if not historical and not live:
            return None, None, None, None
        try:
            binding = owner.transport.binding()
            if not private_binding_allowed(binding):
                return None, None, None, None
            entry = owner._entry_selection_row({"session_id": sid, "entry_id": entry_id}, view)
            reply = entry and entry.get("kind") == "conversation_dj"
            if reply:
                supported = owner._caps["contract_versions"].get("captured_reply_artwork")
                if (owner._caps["capabilities"].get("captured_reply_artwork") is not True
                        or type(supported) is not int or supported != 1):
                    return None, None, None, None
            audience = "historical" if historical else "reply" if reply else "active_flow"
            return binding, entry, audience, owner._timeline.get("_session_deadline") if view == "timeline" else None
        except (SessionError, AttributeError, KeyError, TypeError, ValueError):
            return None, None, None, None

    def admission(self, target):
        binding, entry, audience, session_deadline = self.context(target)
        lease = retained_artwork_lease(entry, audience, binding.language, self.owner._clock.now(), session_deadline) if entry else None
        return (binding, lease) if lease else (None, None)

    def prepare(self, target):
        automatic = self.automatic_images.get(target)
        if automatic and (automatic.busy or automatic.snapshot()):
            return False
        return self.preparation.start(target)

    def sync(self):
        if self.closed:
            return
        self.preparation.sync()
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
        preparable = {target for target in self.targets if self.preparation.available(target)}
        if preparable != self.preparable:
            self.preparable = preparable
            self.changed.emit()
        self._sync_automatic()

    def _remove(self, target):
        image = self.images.pop(target)
        image.shutdown()
        image.deleteLater()

    def snapshot(self):
        images = {target[2]: pixels for target, image in self.images.items() if (pixels := image.snapshot())}
        prepared = self.preparation.snapshot()
        for target in self.targets:
            view, sid, entry_id = target
            automatic = self.automatic_images.get(target)
            if target == (self.preparation.desired or {}).get("target") and prepared:
                images[entry_id] = prepared
            elif automatic and (pixels := automatic.snapshot()):
                images[entry_id] = pixels
            elif entry_id not in images and target in self.preparable:
                selected = target == (self.preparation.desired or {}).get("target")
                loading = (selected and self.preparation.busy) or (automatic is not None and automatic.busy)
                status = "loading" if loading else "unavailable" if selected and self.preparation.finished else ""
                images[entry_id] = {"view": view, "session_id": sid, "can_prepare": True, "status": status,
                                    "prepare_busy": self.preparation.busy or loading}
        return images

    def shutdown(self):
        self.closed = True
        self.preparation.shutdown()
        for image in self.automatic_images.values():
            image.shutdown()
        self.automatic_images.clear()
        for target in list(self.images):
            self._remove(target)
        self.executor.shutdown(wait=False, cancel_futures=True)
