"""Prepared Moment conformance; synthetic joins never claim producer/live proof."""
import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PySide6.QtTest import QTest

from djconnect_pi.expiry_clock import ExpiryClock
from djconnect_pi.session_artwork import ArtworkGate, artwork_lease, fetch_artwork
from djconnect_pi.session_forecast_image import decode_pixels
from djconnect_pi.session_history_view import live_presentations
from djconnect_pi.session_projection import timestamp
from djconnect_pi.session_retained_artwork import retained_artwork_lease
from djconnect_pi.session_transport import SessionBinding

pytest_plugins=['test_session_controller']
ROOT=Path(__file__).parent/'fixtures/session_core'
MEDIA=json.loads((ROOT/'artwork-transport-v1.json').read_text())
NATIVE=json.loads((ROOT/'native-expressive-snapshots.json').read_text())
PIXELS=(ROOT/'forecast-test-pixels.png').read_bytes()


def thumbnail_entry(example):
    projection = deepcopy(MEDIA["examples"][example]["projection"])
    art = projection["artwork"]
    return {"kind": "playback_observed", "session_id": projection["session_id"], "entry_id": projection["entry_id"],
            "historical_view_only": True, "current_display_allowed": False, "retained_until": "2099-01-01T00:00:00Z",
            "playback": {"provider": "Spotify", "coverage": "observed_playing_not_full_listen",
                         "source_url": art["source_url"], "album_uri": art["subject"]["album_uri"]},
            "session_media": projection}


def captured_reply_entry():
    fixture = json.loads((ROOT / "captured-reply-artwork-v1.json").read_text())
    media, = fixture["prepare_response"]["session_media"]
    return {"kind": "conversation_dj", "role": "assistant", "session_id": media["session_id"],
            "entry_id": media["entry_id"], "historical_view_only": True, "current_display_allowed": False,
            "text": "A retained answer", "retained_until": "2099-01-01T00:00:00Z", "session_media": media}


def setup_retained_preparation(owner, entry, view):
    collection = owner._retained_entry_artwork
    media = entry.pop("session_media")
    sid, eid = entry["session_id"], entry["entry_id"]
    host = SimpleNamespace(wall=timestamp(media["artwork"]["captured_at"]) + 1)
    owner._clock = ExpiryClock(lambda: host.wall, lambda: 0)
    owner._caps = {"capabilities": {"session_artwork": True, "session_conversation_history": True,
                                   "captured_reply_artwork": True},
                   "contract_versions": {"session_artwork": 1, "session_history_entries": 2, "captured_reply_artwork": 1},
                   "session_artwork": {"contract_version": 1, "captured_reply_subjects": True, "explicit_prepare": True,
                                       "owner_only": True, "image_requires_device_auth": True}}
    if view == "flow":
        owner._session = {"session_id": sid, "runtime_state": "active"}
        owner._retained_flow = [entry]
    else:
        owner._timeline = {"session": {"session_id": sid, "lifecycle_status": "ENDED", "read_only": True},
                           "entries": [entry]}
    response = {"success": True, "contract_version": 1, "session_media": [media]}
    owner.transport.prepare_retained_artwork = Mock(return_value=response)
    queued = []
    collection.executor.shutdown()
    collection.executor = SimpleNamespace(submit=queued.append, shutdown=lambda **_kwargs: None)
    owner.observeRetainedEntryArtwork(view, sid, [eid])
    return sid, eid, response, host, queued


def setup_reply_preparation(owner):
    return setup_retained_preparation(owner, captured_reply_entry(), "flow")


@pytest.mark.parametrize(("view", "example"), [("timeline", "older_entry_refresh"), ("flow", "playback_cover")])
def test_visible_retained_playback_prepares_exact_cover_once(controller, view, example):
    owner, _ = controller
    entry = thumbnail_entry(example)
    entry["session_media"]["artwork"]["current_display_allowed"] = False
    sid, eid, _, _, queued = setup_retained_preparation(owner, entry, view)
    owner.observeVisibleRetainedEntryArtwork(view, sid, [eid], [eid], False)
    assert not queued
    owner.observeVisibleRetainedEntryArtwork(view, sid, [eid], [eid], True)
    assert len(queued) == 1
    assert not owner.prepareRetainedEntryArtwork(view, sid, eid)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", side_effect=lambda _b, _a, allowed: "pixels" if allowed() else ""):
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once_with(owner.transport.binding(), sid, eid)
    assert owner.retainedEntryArtwork[eid]["source"] == "pixels"
    owner.observeVisibleRetainedEntryArtwork(view, sid, [], [], True)
    assert eid not in owner.retainedEntryArtwork
    owner.observeVisibleRetainedEntryArtwork(view, sid, [eid], [eid], True)
    assert not queued


@pytest.mark.parametrize("withdrawal", ["viewport", "profile", "source"])
def test_automatic_preparation_withdraws_queued_work(controller, withdrawal):
    owner, backend = controller
    entry = thumbnail_entry("older_entry_refresh")
    sid, eid, _, _, queued = setup_retained_preparation(owner, entry, "timeline")
    owner.observeVisibleRetainedEntryArtwork("timeline", sid, [eid], [eid], True)
    assert len(queued) == 1
    if withdrawal == "viewport":
        owner.observeVisibleRetainedEntryArtwork("timeline", sid, [], [], True)
    elif withdrawal == "profile":
        backend.cfg.active_profile_id = "other-profile"
    else:
        owner._timeline["entries"] = [{**entry, "state": "source_withdrawn"}]
    queued.pop()()
    owner.transport.prepare_retained_artwork.assert_not_called()
    assert not owner.retainedEntryArtwork.get(eid, {}).get("source")


def test_automatic_failures_leave_capacity_for_later_visible_tracks(controller):
    owner, _ = controller
    entry = thumbnail_entry("older_entry_refresh")
    sid, eid, response, _, queued = setup_retained_preparation(owner, entry, "timeline")
    targets = [f"unavailable-{index}" for index in range(5)] + [eid]
    owner._timeline["entries"] = [{**entry, "entry_id": target} for target in targets]
    owner.transport.prepare_retained_artwork.side_effect = (
        lambda _binding, _sid, target: response if target == eid else {"success": False}
    )
    owner.observeVisibleRetainedEntryArtwork("timeline", sid, targets, targets, True)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", side_effect=lambda _b, _a, allowed: "pixels" if allowed() else ""):
        for target in targets:
            assert len(queued) == 1
            queued.pop()()
            owner.transport.prepare_retained_artwork.assert_called_with(owner.transport.binding(), sid, target)
    assert not queued
    assert owner.retainedEntryArtwork[eid]["source"] == "pixels"
    assert all(owner.retainedEntryArtwork[target]["can_prepare"] for target in targets[:-1])


def test_automatic_preparation_waits_for_connection_recovery(controller):
    owner, _ = controller
    entry = thumbnail_entry("older_entry_refresh")
    sid, eid, _, _, queued = setup_retained_preparation(owner, entry, "timeline")
    owner._connection_offline = True
    owner.observeVisibleRetainedEntryArtwork("timeline", sid, [eid], [eid], True)
    assert not queued and owner.retainedEntryArtwork[eid]["can_prepare"]
    owner._connection_offline = False
    owner.changed.emit()
    assert len(queued) == 1
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", side_effect=lambda _b, _a, allowed: "pixels" if allowed() else ""):
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once_with(owner.transport.binding(), sid, eid)
    assert owner.retainedEntryArtwork[eid]["source"] == "pixels"


@pytest.mark.parametrize("edition", ["same", "unknown", "different"])
def test_automatic_music_announcement_requires_its_exact_original_album(controller, edition):
    owner, _ = controller
    entry = thumbnail_entry("older_entry_refresh")
    art = entry["session_media"]["artwork"]
    art["role"] = "cover"
    subject = art["subject"]
    entry.update(kind="dj_moment", moment_type="music_announcement", music_announcement_display=True,
                 archive_basis="owner_metadata_narration_v1", spotify_source_url=art["source_url"],
                 source_attribution={"provider": "Spotify", "license": "Spotify-Policy", "url": art["source_url"]},
                 generation_metadata={"context_source": "track_start_announcement", "occurrence_id": "original",
                                      "realization": "generated"},
                 music_announcement={"schema_version": 1, "automatic_deadline_seconds": 12,
                                     "occurrence_id": "original", "realization": "generated",
                                     "media_uri": subject["uri"], "title": "Original", "artist": "Artist",
                                     "album_uri": subject["album_uri"] if edition != "unknown" else None})
    if edition == "different":
        subject["album_uri"] = "spotify:album:" + "z" * 22
    sid, eid, _, _, queued = setup_retained_preparation(owner, entry, "timeline")
    owner.observeVisibleRetainedEntryArtwork("timeline", sid, [eid], [eid], True)
    if edition == "unknown":
        assert not queued and owner.retainedEntryArtwork[eid]["can_prepare"]
        return
    assert len(queued) == 1
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", side_effect=lambda _b, _a, allowed: "pixels" if allowed() else "") as fetch:
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once_with(owner.transport.binding(), sid, eid)
    assert fetch.called is (edition == "same")
    assert bool(owner.retainedEntryArtwork[eid].get("source")) is (edition == "same")


@pytest.mark.parametrize(("view", "example"), [("timeline", "older_entry_refresh"), ("flow", "playback_cover")])
def test_retained_playback_prepares_the_original_cover_only_after_a_tap(controller, view, example):
    owner, _ = controller
    entry = thumbnail_entry(example)
    if view == "flow":
        entry["session_media"]["artwork"]["current_display_allowed"] = False
    sid, eid, response, host, queued = setup_retained_preparation(owner, entry, view)
    owner._caps["capabilities"]["captured_reply_artwork"] = False
    owner._caps["session_artwork"]["captured_reply_subjects"] = False
    assert owner.retainedEntryArtwork[eid]["can_prepare"] and not queued
    other_view = "flow" if view == "timeline" else "timeline"
    assert not owner.prepareRetainedEntryArtwork(other_view, sid, eid)
    owner.transport.prepare_retained_artwork.assert_not_called()
    assert owner.prepareRetainedEntryArtwork(view, sid, eid)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", side_effect=lambda _b, _a, allowed: "pixels" if allowed() else ""):
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once_with(owner.transport.binding(), sid, eid)
    artwork = owner.retainedEntryArtwork[eid]
    assert artwork["source"] == "pixels" and artwork["role"] == "playback_thumbnail"
    assert artwork["source_url"] == entry["playback"]["source_url"]
    host.wall = timestamp(response["session_media"][0]["artwork"]["expires_at"])
    assert not owner.retainedEntryArtwork[eid].get("source")
    retained = owner._timeline["entries"] if view == "timeline" else owner._retained_flow
    assert retained == [entry] and not queued


def test_explicit_artwork_preparation_waits_for_a_worker_and_stays_busy(controller):
    owner, _ = controller
    entry = thumbnail_entry("older_entry_refresh")
    sid, eid, _, _, queued = setup_retained_preparation(owner, entry, "timeline")
    collection = owner._retained_entry_artwork
    collection.submit(lambda: None)
    collection.submit(lambda: None)
    assert owner.prepareRetainedEntryArtwork("timeline", sid, eid)
    pending = owner.retainedEntryArtwork[eid]
    assert pending["prepare_busy"] and pending["status"] == "loading"
    assert not owner.prepareRetainedEntryArtwork("timeline", sid, eid)
    assert len(queued) == 2
    queued.pop(0)()
    assert len(queued) == 2
    queued.pop(0)()
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", return_value="pixels"):
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once()
    assert owner.retainedEntryArtwork[eid]["source"] == "pixels"


@pytest.mark.parametrize(("view", "example"), [("timeline", "older_entry_refresh"), ("flow", "playback_cover")])
def test_retained_playback_without_original_album_never_queues_preparation(controller, view, example):
    owner, _ = controller
    entry = thumbnail_entry(example)
    entry["playback"]["album_uri"] = ""
    sid, eid, _, _, queued = setup_retained_preparation(owner, entry, view)
    assert not owner.retainedEntryArtwork
    assert not owner.prepareRetainedEntryArtwork(view, sid, eid)
    assert not queued


@pytest.mark.parametrize(("field", "value"), [
    ("historical_display_allowed", False), ("edition_basis", "provider_resolved_now"),
    ("current_display_allowed", True), ("active_flow_display_allowed", True),
    ("subject", {"provider": "spotify", "type": "track", "uri": "spotify:track:" + "A" * 22,
                 "album_uri": "spotify:album:" + "Z" * 22}),
])
def test_saved_playback_never_fetches_a_replacement_cover(field, value, controller):
    owner, _ = controller
    entry = thumbnail_entry("older_entry_refresh")
    sid, eid, response, _, queued = setup_retained_preparation(owner, entry, "timeline")
    response["session_media"][0]["artwork"][field] = value
    assert owner.prepareRetainedEntryArtwork("timeline", sid, eid)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork") as fetch:
        queued.pop()()
    fetch.assert_not_called()
    assert owner.retainedEntryArtwork[eid]["status"] == "unavailable" and not queued
    assert owner._timeline["entries"][0] == entry


def test_retained_reply_preparation_sends_only_the_exact_entry_after_a_tap(controller):
    owner, _ = controller
    sid, eid, response, host, queued = setup_reply_preparation(owner)
    assert not queued and owner.retainedEntryArtwork[eid]["can_prepare"]
    owner.transport.prepare_retained_artwork.assert_not_called()
    assert owner.prepareRetainedEntryArtwork("flow", sid, eid)
    assert owner.retainedEntryArtwork[eid]["status"] == "loading"
    assert not owner.prepareRetainedEntryArtwork("flow", sid, eid)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork", side_effect=lambda _b, _a, allowed: "pixels" if allowed() else ""):
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once_with(owner.transport.binding(), sid, eid)
    assert owner.retainedEntryArtwork[eid]["source"] == "pixels"
    assert not owner.prepareRetainedEntryArtwork("flow", sid, eid)
    assert owner._retained_flow[0]["text"] == "A retained answer" and "session_media" not in owner._retained_flow[0]
    host.wall = timestamp(response["session_media"][0]["artwork"]["expires_at"])
    assert not owner.retainedEntryArtwork[eid].get("source")
    assert not queued


@pytest.mark.parametrize("change", ["view", "owner", "row", "capability"])
def test_pending_reply_preparation_is_withdrawn_before_queued_post(controller, change):
    owner, backend = controller
    sid, eid, _, _, queued = setup_reply_preparation(owner)
    assert owner.prepareRetainedEntryArtwork("flow", sid, eid)
    if change == "view":
        owner.setSavedImpressionView("timeline")
        owner.observeRetainedEntryArtwork("flow", sid, [eid])
    elif change == "owner":
        backend.cfg.active_profile_id = "other-profile"
    elif change == "row":
        owner._retained_flow = []
    else:
        owner._caps["session_artwork"]["captured_reply_subjects"] = False
    queued.pop()()
    owner.transport.prepare_retained_artwork.assert_not_called()
    assert not owner.retainedEntryArtwork.get(eid, {}).get("source")


def test_reply_preparation_rejects_wrong_target_and_preserves_text(controller):
    owner, _ = controller
    sid, eid, response, _, queued = setup_reply_preparation(owner)
    response["session_media"][0]["entry_id"] = "unrelated-answer"
    assert owner.prepareRetainedEntryArtwork("flow", sid, eid)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork") as fetch:
        queued.pop()()
    fetch.assert_not_called()
    assert owner.retainedEntryArtwork[eid]["status"] == "unavailable"
    assert owner._retained_flow[0]["text"] == "A retained answer" and not queued


def test_reply_preparation_does_not_fetch_when_row_is_withdrawn_during_prepare(controller):
    owner, _ = controller
    sid, eid, response, _, queued = setup_reply_preparation(owner)

    def withdraw(*_args):
        owner._retained_flow = [{**owner._retained_flow[0], "state": "source_withdrawn"}]
        return response

    owner.transport.prepare_retained_artwork.side_effect = withdraw
    assert owner.prepareRetainedEntryArtwork("flow", sid, eid)
    with patch("djconnect_pi.session_retained_artwork.fetch_artwork") as fetch:
        queued.pop()()
    owner.transport.prepare_retained_artwork.assert_called_once()
    fetch.assert_not_called()
    assert not owner.retainedEntryArtwork.get(eid, {}).get("source")


def test_retained_media_transport_uses_version_one_entry_shape(controller):
    owner, _ = controller
    binding = owner.transport.binding()
    with patch.object(owner.transport, "_request", return_value={}) as request:
        owner.transport.prepare_retained_artwork(binding, "session-a", "entry-b")
        request.assert_called_once_with(binding, "POST", "session/media/prepare",
            {"contract_version": 1, "session_id": "session-a", "targets": [{"entry_id": "entry-b"}]},
            isolated=True, timeout=(5, 22))


def test_captured_reply_artwork_keeps_its_own_source_and_audience():
    entry = captured_reply_entry()
    art = entry["session_media"]["artwork"]
    expiry = timestamp(art["expires_at"])
    lease = retained_artwork_lease(entry, "reply", "en", expiry - 1)
    assert lease["role"] == "captured_reply_subject" and lease["source_url"] == art["source_url"]
    assert lease["deadline"] == expiry
    assert retained_artwork_lease(entry, "reply", "en", expiry) is None
    assert retained_artwork_lease(entry, "active_flow", "en", expiry - 1) is None
    assert retained_artwork_lease(entry, "historical", "en", expiry - 1) is None
    art["historical_display_allowed"] = True
    assert retained_artwork_lease(entry, "historical", "en", expiry - 1)
    assert retained_artwork_lease(entry, "reply", "en", expiry - 1) is None


@pytest.mark.parametrize(("field", "value"), [
    ("reply_display_allowed", False), ("current_display_allowed", True), ("active_flow_display_allowed", True),
    ("usage_basis", "spotify_display_current_only"), ("edition_basis", "provider_resolved_now"),
    ("role", "playback_thumbnail"), ("source_url", "https://open.spotify.com/track/" + "Z" * 22),
])
def test_reply_artwork_rejects_other_grants_without_mutating_the_entry(field, value):
    entry = captured_reply_entry()
    art = entry["session_media"]["artwork"]
    art[field] = value
    original = deepcopy(entry)
    assert retained_artwork_lease(entry, "reply", "en", timestamp(art["expires_at"]) - 1) is None
    assert entry == original


@pytest.mark.parametrize(("example", "audience", "wrong_audience"), [
    ("playback_cover", "active_flow", "historical"),
    ("older_entry_refresh", "historical", "active_flow"),
])
def test_prepared_playback_thumbnail_is_bound_to_its_original_entry_and_audience(example, audience, wrong_audience):
    entry = thumbnail_entry(example)
    art = entry["session_media"]["artwork"]
    expiry = timestamp(art["expires_at"])
    lease = retained_artwork_lease(entry, audience, "nl", expiry - 1)
    assert lease["deadline"] == expiry and lease["path"] == art["url"]
    assert lease["source_url"] == entry["playback"]["source_url"] and lease["alt"] == art["alt_text"]["nl"]
    assert retained_artwork_lease(entry, audience, "nl", expiry) is None
    assert retained_artwork_lease(entry, audience, "nl", expiry - 1, session_deadline=expiry - 2) is None
    assert retained_artwork_lease(entry, wrong_audience, "nl", expiry - 1) is None
    entry["state"] = "source_withdrawn"
    assert retained_artwork_lease(entry, audience, "nl", expiry - 1) is None


@pytest.mark.parametrize(("example", "view", "audience"), [
    ("playback_cover", "flow", "active_flow"),
    ("older_entry_refresh", "timeline", "historical"),
])
def test_retained_contribution_uses_only_its_ready_entry_grant_or_explicit_prepare(controller, example, view, audience):
    owner, _ = controller
    entry = thumbnail_entry(example)
    artwork = entry["session_media"]["artwork"]
    entry.update(kind="dj_moment", spotify_source_url=artwork["source_url"])
    artwork["role"] = "cover"
    now = timestamp(artwork["expires_at"]) - 1
    lease = retained_artwork_lease(entry, audience, "nl", now)
    assert lease["role"] == "cover" and lease["entry_id"] == entry["entry_id"]
    assert retained_artwork_lease(entry, "reply", "nl", now) is None
    assert retained_artwork_lease(entry, "historical" if audience == "active_flow" else "active_flow", "nl", now) is None
    other = deepcopy(entry)
    other["session_media"]["entry_id"] = "another-contribution"
    assert retained_artwork_lease(other, audience, "nl", now) is None
    other["session_media"]["entry_id"] = entry["entry_id"]
    other["session_media"]["artwork"]["role"] = "playback_thumbnail"
    assert retained_artwork_lease(other, audience, "nl", now) is None
    sid, eid, _response, _host, queued = setup_retained_preparation(owner, entry, view)
    assert owner.retainedEntryArtwork[eid]["can_prepare"] and not queued
    assert owner.prepareRetainedEntryArtwork(view, sid, eid)
    assert len(queued) == 1
    owner.observeRetainedEntryArtwork(view, sid, [])
    queued.pop()()
    owner.transport.prepare_retained_artwork.assert_not_called()


def test_retained_thumbnail_rejects_other_entry_track_and_edition():
    entry = thumbnail_entry("playback_cover")
    art = entry["session_media"]["artwork"]
    now = timestamp(art["expires_at"]) - 1
    for position, key, value in [
        ("session_media", "entry_id", "different-entry"),
        ("playback", "source_url", "https://open.spotify.com/track/ZZZZZZZZZZZZZZZZZZZZZZ"),
        ("playback", "album_uri", "spotify:album:ZZZZZZZZZZZZZZZZZZZZZZ"),
    ]:
        candidate = deepcopy(entry)
        candidate[position][key] = value
        assert retained_artwork_lease(candidate, "active_flow", "nl", now) is None


def test_queued_retained_thumbnail_cannot_publish_after_owner_replaces_the_grant(controller):
    owner, _ = controller
    collection = owner._retained_entry_artwork
    entry = thumbnail_entry("playback_cover")
    sid, eid = entry["session_id"], entry["entry_id"]
    art = entry["session_media"]["artwork"]
    now = timestamp(art["expires_at"]) - 1
    owner._clock = ExpiryClock(lambda: now, lambda: 0)
    owner._caps = {"capabilities": {"session_artwork": True, "session_conversation_history": True},
                   "contract_versions": {"session_artwork": 1, "session_history_entries": 2}}
    owner._session = {"session_id": sid, "runtime_state": "active"}
    owner._retained_flow = [entry]
    queued = []
    collection.executor.shutdown()
    collection.executor = SimpleNamespace(submit=queued.append, shutdown=lambda **_kwargs: None)
    owner.observeRetainedEntryArtwork("flow", sid, [eid])
    assert len(queued) == 1
    image = collection.images[("flow", sid, eid)]
    checked = Mock(side_effect=lambda _binding, _lease, allowed: "pixels" if allowed() else "")
    image.fetch = checked
    owner._retained_flow = [{**entry, "state": "source_withdrawn"}]
    queued.pop()()
    checked.assert_called_once()
    assert owner.retainedEntryArtwork == {}


def test_retained_thumbnails_only_submit_visible_targets_when_workers_free(controller, monkeypatch):
    owner, _ = controller
    collection = owner._retained_entry_artwork
    template = thumbnail_entry("playback_cover")
    sid = template["session_id"]
    now = timestamp(template["session_media"]["artwork"]["expires_at"]) - 1
    owner._clock = ExpiryClock(lambda: now, lambda: 0)
    owner._caps = {"capabilities": {"session_artwork": True, "session_conversation_history": True},
                   "contract_versions": {"session_artwork": 1, "session_history_entries": 2}}
    owner._session = {"session_id": sid, "runtime_state": "active"}
    owner._retained_flow = []
    for index in range(32):
        entry = deepcopy(template)
        entry_id = f"entry-{index}"
        entry["entry_id"] = entry["session_media"]["entry_id"] = entry_id
        owner._retained_flow.append(entry)
    queued = []
    collection.executor.shutdown()
    collection.executor = SimpleNamespace(submit=queued.append, shutdown=lambda **_kwargs: None)
    fetch = Mock(side_effect=lambda _binding, _lease, allowed: "pixels" if allowed() else "")
    monkeypatch.setattr("djconnect_pi.session_retained_artwork.fetch_artwork", fetch)

    owner.observeRetainedEntryArtwork("flow", sid, ["entry-0", "entry-1"])
    for index in range(2, 32):
        owner.observeRetainedEntryArtwork("flow", sid, [f"entry-{index}"])
    assert len(queued) == 2
    first, second = queued[:]
    queued.clear()

    def finish_held_jobs():
        first()
        second()

    worker = Thread(target=finish_held_jobs)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive() and not queued
    QTest.qWait(20)
    assert len(queued) == 1
    queued.pop()()
    assert list(owner.retainedEntryArtwork) == ["entry-31"]
    assert not queued


def frame(language='nl', kind='artist_story'):
    family='birth' if kind=='artist_story' else 'edition'
    snap=deepcopy(next(s for s in NATIVE[family][language]['home_dj'] if s['native_delivery']['current_moment_id']))
    sid=snap['session']['session_id'];mid=snap['native_delivery']['current_moment_id']
    grant=next(g for g in snap['native_delivery']['admissions'] if g['moment_id']==mid)
    now=timestamp(grant['display_expires_at'])-1
    p=deepcopy(MEDIA['examples'][kind]['projection']);p['session_id']=sid;p['moment_id']=mid
    # Explicit synthetic current-artist grant overlay; original fixture is flow-only.
    a=p['artwork'];a['current_display_allowed']=True;a['url']='/api/djconnect/v1/session/media/image/'+sid+'/synthetic-resource'
    a['captured_at']=datetime.fromtimestamp(now-1,UTC).isoformat()
    a['expires_at']=datetime.fromtimestamp(now+.5,UTC).isoformat()
    a.pop('media_revision',None);p['revision']=hashlib.sha256(json.dumps(a,sort_keys=True).encode()).hexdigest()[:24]
    a['media_revision']=p['revision'];snap['session_media']=[p]
    binding=SessionBinding('https://fixture.invalid','synthetic-device','synthetic-secret','profile-a','profile-a',False,'personal','private',language)
    caps={'capabilities':{'session_artwork':True},'contract_versions':{'session_artwork':1}}
    return {**snap['session'],'broadcast':snap},caps,binding,now


class Response:
    def __init__(self,body=PIXELS,status=200,mime='image/png'):
        self.body=body;self.status_code=status;self.headers={'Content-Type':mime,'Content-Length':str(len(body))}
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def iter_content(self,size):yield self.body


class Client:
    def __init__(self,response):self.get=Mock(return_value=response);self.trust_env=True
    def __enter__(self):return self
    def __exit__(self,*args):pass


def prepare(owner):
    s,c,_binding,n=frame();owner._session=s;owner._caps=c
    host=SimpleNamespace(wall=n,tick=0);owner._clock=ExpiryClock(lambda:host.wall,lambda:host.tick)
    owner._moments=live_presentations(s,now=n)
    jobs=[];store=owner._moment_images;store.executor=SimpleNamespace(submit=jobs.append,shutdown=lambda **kw:None)
    return host,jobs,store


@pytest.mark.parametrize('lang',['en','nl','de','fr','es'])
@pytest.mark.parametrize('kind',['artist_story','album_story'])
def test_exact_current_native_and_independent_prepared_subject_grant(lang,kind):
    s,c,b,n=frame(lang,kind);lease=artwork_lease(s,c,b,n)
    assert lease and lease['moment_id']==s['broadcast']['native_delivery']['current_moment_id']
    assert lease['deadline']<=n+.5 and lease['artist']==s['broadcast']['session_media'][0]['artwork']['alt_text'][lang]
    assert live_presentations(s,now=n)


@pytest.mark.parametrize('field,bad',[
 ('state','loading'),('role','playback_thumbnail'),('current_display_allowed',False),
 ('current_display_allowed',1),('historical_display_allowed',True),('active_flow_display_allowed',False),
 ('crop_allowed',True),('requires_device_auth',False),('cache_policy','disk'),
 ('usage_basis','spotify_display_current_only'),('resolution_basis','observed'),
 ('edition_basis','original_bound'),('source_url','https://open.spotify.com/artist/'+'Z'*22),
 ('attribution',{}),('media_revision','unknown'),('captured_at','2099-01-01T00:00:00Z'),
 ('expires_at','2099-01-01T00:00:00Z'),('expires_at','no-zone'),('width',True),('height',4096),
 ('subject',{'provider':'spotify','type':'artist','uri':'same-name'}),
 ('url','https://external.invalid/image.png'),('url','/api/djconnect/v1/session/forecast/art/s/a')])
def test_bad_artwork_degrades_without_removing_valid_native_text(field,bad):
    s,c,b,n=frame();s['broadcast']['session_media'][0]['artwork'][field]=bad
    assert artwork_lease(s,c,b,n) is None and live_presentations(s,now=n)


@pytest.mark.parametrize('bad',['caps','versionbool','foreignsession','entry','duplicate','wrongmoment','nativewithdrawn'])
def test_root_scope_never_borrows_history_or_playback_authority(bad):
    s,c,b,n=frame();p=s['broadcast']['session_media'][0]
    if bad=='caps':c['capabilities']['session_artwork']=False
    elif bad=='versionbool':c['contract_versions']['session_artwork']=True
    elif bad=='foreignsession':p['session_id']='foreign'
    elif bad=='entry':p['entry_id']='retained-row'
    elif bad=='duplicate':s['broadcast']['session_media'].append(deepcopy(p))
    elif bad=='wrongmoment':p['moment_id']='foreign'
    else:s['broadcast']['native_delivery']['current_moment_id']=None
    assert artwork_lease(s,c,b,n) is None


def test_paired_image_get_sends_exact_owner_identity_and_no_ambient_credentials():
    s,c,b,n=frame();lease=artwork_lease(s,c,b,n);client=Client(Response())
    with patch('djconnect_pi.session_artwork.requests.Session',return_value=client):out=fetch_artwork(b,lease,lambda:True)
    assert out.startswith('data:image/png;base64,') and client.trust_env is False
    args,kwargs=client.get.call_args
    assert args==(b.ha_url+lease['path'],)
    assert kwargs['headers']=={'Authorization':'Bearer '+b.token,'X-DJConnect-Device-ID':b.device_id,
        'X-DJConnect-Client-Type':'raspberry_pi','X-DJConnect-Profile-ID':b.profile_id,
        'Accept':'image/png,image/jpeg','Cache-Control':'no-store','Accept-Language':'nl-NL'}
    assert kwargs['params']==b.identity() and kwargs['allow_redirects'] is False and kwargs['timeout']==(4,4)
    assert kwargs['stream'] is True


@pytest.mark.parametrize('bad',['forecast','cdn','foreignsession','userinfo','originpath','profile','guest','private'])
def test_credentials_never_forward_to_wrong_route_origin_or_context(bad):
    s,c,b,n=frame();lease=artwork_lease(s,c,b,n)
    if bad=='forecast':lease['path']='/api/djconnect/v1/session/forecast/art/s/a'
    elif bad=='cdn':lease['path']='https://i.scdn.co/image/'+'a'*40
    elif bad=='foreignsession':lease['session_id']='foreign'
    elif bad=='userinfo':b=replace(b,ha_url='https://user:pw@fixture.invalid')
    elif bad=='originpath':b=replace(b,ha_url='https://fixture.invalid/ha')
    elif bad=='profile':b=replace(b,resolved_profile_id='foreign')
    elif bad=='guest':b=replace(b,profile_type='guest')
    else:b=replace(b,private_session=True)
    with patch('djconnect_pi.session_artwork.requests.Session') as request:
        assert not fetch_artwork(b,lease,lambda:True)
    request.assert_not_called()


@pytest.mark.parametrize('status',[301,302,401,403,404,500])
def test_denied_or_redirected_bytes_have_no_fallback_or_retry(status):
    s,c,b,n=frame();client=Client(Response(status=status))
    with patch('djconnect_pi.session_artwork.requests.Session',return_value=client):
        assert not fetch_artwork(b,artwork_lease(s,c,b,n),lambda:True)
    assert client.get.call_count==1


def test_declared_dimensions_bind_actual_pixels_and_late_cancel_drops_bytes():
    s,c,b,n=frame();lease=artwork_lease(s,c,b,n)
    client=Client(Response());lease['width']=65
    with patch('djconnect_pi.session_artwork.requests.Session',return_value=client):
        assert not fetch_artwork(b,lease,lambda:True)
    assert not decode_pixels(PIXELS,'image/png',lambda:True,(65,64))
    assert not decode_pixels(PIXELS,'image/gif',lambda:True)
    permitted=iter([True,True,False])
    with patch('djconnect_pi.session_artwork.requests.Session',return_value=Client(Response())):
        assert not fetch_artwork(b,artwork_lease(s,c,b,n),lambda:next(permitted))


def test_impression_photo_bytes_must_match_the_original_digest(controller):
    owner, _ = controller
    session, caps, binding, now = frame()
    lease = artwork_lease(session, caps, binding, now)
    lease["revision"] = hashlib.sha256(PIXELS).hexdigest()
    with patch("djconnect_pi.session_artwork.requests.Session", return_value=Client(Response())):
        assert owner._flow_impression_images.fetch(binding, lease, lambda: True).startswith("data:image/png;base64,")
    lease["revision"] = "0" * 64
    with patch("djconnect_pi.session_artwork.requests.Session", return_value=Client(Response())):
        assert not owner._flow_impression_images.fetch(binding, lease, lambda: True)


def test_opaque_revision_is_equality_not_sort_order_and_rollback_cannot_revive():
    s,c,b,n=frame();p=s['broadcast']['session_media'][0];gate=ArtworkGate()
    p['revision']='f'*24;assert gate.admit(s,c,b,n)
    p['revision']='0'*24;assert gate.admit(s,c,b,n)
    p['revision']='f'*24;assert gate.admit(s,c,b,n) is None


def test_observed_withdrawal_and_same_revision_content_change_latch():
    s,c,b,n=frame();gate=ArtworkGate();assert gate.admit(s,c,b,n)
    original=deepcopy(s);s['broadcast']['session_media']=[];assert gate.admit(s,c,b,n) is None
    assert gate.admit(original,c,b,n) is None
    s=deepcopy(original);gate=ArtworkGate();assert gate.admit(s,c,b,n)
    s['broadcast']['session_media'][0]['artwork']['alt_text']['nl']='different'
    assert gate.admit(s,c,b,n) is None and gate.admit(original,c,b,n) is None


def test_metadata_budget_and_asset_expiry_are_original_and_bounded():
    s,c,b,n=frame();gate=ArtworkGate();first=gate.admit(s,c,b,n);p=s['broadcast']['session_media'][0]
    for i in range(100):p['revision']=f'{i:024x}';gate.admit(s,c,b,n)
    assert len(gate.seen)==32 and len(gate.revoked)<=32 and len(gate.floors)<=32
    gate=ArtworkGate();assert gate.admit(s,c,b,n)
    p['revision']='e'*24;p['artwork']['expires_at']=datetime.fromtimestamp(n+.9,UTC).isoformat()
    assert gate.admit(s,c,b,n)['deadline']==first['deadline']
    assert gate.admit(s,c,b,n+.6) is None


@pytest.mark.parametrize('reason',['foreground','profile','end','expiry','capability','native','hidden'])
def test_queued_reads_stop_before_paired_credentials_are_dispatched(controller,reason):
    owner,backend=controller;host,jobs,store=prepare(owner);owner.setMomentArtworkVisible(True);job=jobs.pop()
    if reason=='foreground':owner.setForeground(False)
    elif reason=='profile':backend.cfg.active_profile_id='foreign';owner.invalidate()
    elif reason=='end':owner.end(owner._session['session_id'])
    elif reason=='expiry':host.tick=.6
    elif reason=='capability':owner._caps['capabilities']['session_artwork']=False;owner.changed.emit()
    elif reason=='native':owner._session['broadcast']['native_delivery']['current_moment_id']=None;owner.changed.emit()
    else:owner.setMomentArtworkVisible(False)
    with patch('djconnect_pi.session_artwork.requests.Session') as request:job()
    request.assert_not_called();assert not owner.momentArtwork and not store.public


def test_image_only_expiry_preserves_native_text_and_notifies_after_atomic_clear(controller):
    owner,_=controller;host,jobs,store=prepare(owner);owner.setMomentArtworkVisible(True)
    from base64 import b64encode
    with patch('djconnect_pi.session_artwork.fetch_artwork',return_value='data:image/png;base64,'+b64encode(PIXELS).decode()):jobs.pop()()
    assert owner.momentArtwork['moment_id'] and live_presentations(owner._session,now=owner._clock.now())
    host.tick=.6;assert not owner.momentArtwork and not store.public
    store._tick();assert live_presentations(owner._session,now=owner._clock.now())


def test_original_flow_only_artist_projection_is_not_promoted_to_current():
    s,c,b,n=frame()
    s['broadcast']['session_media'][0]['artwork']['current_display_allowed']=False
    assert artwork_lease(s,c,b,n) is None
