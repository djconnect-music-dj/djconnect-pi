import json
from copy import deepcopy
from pathlib import Path

import pytest

from djconnect_pi.session_projection import (
    active_session,
    history_page,
    live_moments,
    session_current_idle,
    timestamp,
)
from djconnect_pi.session_transport import SessionError


def test_actual_producer_retention_kinds_decode_without_relabelling():
    payload = json.loads((Path(__file__).parent / 'fixtures/session_core/retention-v2-touch.json').read_text())
    tail = payload['tail_window']
    parsed = history_page(tail, session_id=tail['session']['session_id'], now=1792324800)
    assert parsed == tail
    assert {row.get('archive_basis') for row in parsed['entries'] if row['kind'] == 'dj_moment'}
    assert live_moments({'session_id':tail['session']['session_id'], 'runtime_state':'active', 'broadcast':tail}) == []


def test_expired_or_wrong_owner_history_is_not_rendered():
    payload = json.loads((Path(__file__).parent / 'fixtures/session_core/retention-v2-touch.json').read_text())['tail_window']
    with pytest.raises(SessionError):
        history_page(payload, session_id='other-owner', now=1792324800)
    with pytest.raises(SessionError, match='unavailable'):
        history_page(payload, session_id=payload['session']['session_id'], now=999999999999)


def live_fixture():
    return {'session_id':'s1','runtime_state':'active','broadcast':{
        'session_flow':{'items':[{'item_type':'dj_moment','moment_id':'m1'}]},
        'dj_moments':[{'moment_id':'m1','session_id':'s1','title':'Direction','content':'Confirmed body',
                       'presentation_intent':{'visibility':'owner_only'}}],
        'native_delivery':{'schema_version':1,'session_id':'s1','revision':'r1','revocation_scope':'session',
            'current_moment_id':'m1','active_flow_moment_ids':['m1'],'admissions':[{
                'moment_id':'m1','qualification':'qualified','executable_actions':[],
                'current_display_allowed':True,'active_flow_display_allowed':True,
                'source_expires_at':None,'display_expires_at':'2026-10-20T01:00:00+00:00'}]}}}


@pytest.mark.parametrize("field", ["admissions", "dj_moments"])
def test_live_projection_rejects_duplicate_original_rows(field):
    session = live_fixture()
    snapshot = session["broadcast"]
    now = timestamp("2026-10-20T00:00:00+00:00")
    rows = snapshot["native_delivery"][field] if field == "admissions" else snapshot[field]
    rows.append({**rows[0], "moment_id": []})
    assert [card["moment_id"] for card in live_moments(session, now=now)] == ["m1"]

    rows.append(dict(rows[0]))
    assert live_moments(session, now=now) == []


@pytest.mark.parametrize("change", [None, "expired", "different-text", "local-only", "duplicate", "wrong-moment"])
def test_live_moment_speaker_replay_requires_its_exact_original_grant(change):
    from djconnect_pi.session_history_view import live_presentations

    current = live_fixture()
    wire = current["broadcast"]
    deadline = "2026-10-20T01:00:00+00:00"
    now = timestamp(deadline) - 10
    descriptor = {
        "schema_version": 1, "reference": {"session_id": "s1", "moment_id": "m1"},
        "source_kind": "published_dj_moment", "source_id": "m1", "session_id": "s1",
        "state": "available", "manual_allowed": True, "cache_policy": "private,no-store",
        "processor_qualification_required": True, "processors": ["ha_configured"], "locale": "en",
        "text_revision": "text-revision", "presentation_revision": "presentation-revision", "expires_at": deadline,
        "segments": [{"ordinal": 1, "speaker_role": "dj", "text": "Confirmed body"}],
    }
    speech = wire["session_speech"] = {"schema_version": 1, "moments": [descriptor]}
    if change == "expired":
        descriptor["expires_at"] = "2026-10-20T00:00:00+00:00"
    elif change == "different-text":
        descriptor["segments"][0]["text"] = "Different body"
    elif change == "local-only":
        descriptor["processors"] = ["local_on_device"]
    elif change == "duplicate":
        speech["moments"].append(deepcopy(descriptor))
    elif change == "wrong-moment":
        descriptor["reference"]["moment_id"] = "other"

    card, = live_presentations(current, now=now)
    assert ("speaker_replay" in card) == (change is None)
    if change is None:
        wire["dj_moments"][0]["content"] = descriptor["segments"][0]["text"] = "Correction under the same revision"
        revised, = live_presentations(current, now=now)
        assert revised["speaker_replay"]["revision"] == card["speaker_replay"]["revision"]
        assert revised["speaker_replay"]["fingerprint"] != card["speaker_replay"]["fingerprint"]


def test_bulletin_links_preserve_producer_credit_only_during_admission():
    from djconnect_pi.requested_moments import admitted_card
    from djconnect_pi.session_history_view import live_presentations

    data = live_fixture()
    wire = data["broadcast"]
    admission = wire["native_delivery"]["admissions"][0]
    expiry = "2026-10-19T01:00:00+00:00"
    admission["source_expires_at"] = expiry
    first = {"provider": "CBS", "title": "First release", "license": "CC BY 4.0",
             "url": "https://example.org/first", "published_at": "2026-10-18T10:00:00Z"}
    second = {**first, "title": "Second release", "url": "https://example.org/second"}
    moment = wire["dj_moments"][0]
    moment.update({
        "type": "dj_bulletin", "visibility": "owner_only", "delivery_channels": ["owner"],
        "presentation_intent": {"visibility": "owner_only", "delivery_channels": ["owner"]},
        "generation_metadata": {"bulletin_schema": "1", "context_source": "fixed_rss_metadata_v1"},
        "knowledge_intent": {"type": "dj_bulletin"}, "source_references": ["fixed_rss_metadata_v1"],
        "created_at": "2026-10-18T11:00:00Z", "actions": [], "sources": [first, first, second],
    })
    card, = live_presentations(data, now=0)
    assert card["bulletin_sources"] == [
        {"url": source["url"], "label": "CBS · CC BY 4.0",
         "accessible_label": f"CBS · {source['title']} · CC BY 4.0", "published_at": source["published_at"]}
        for source in (first, second)
    ]
    requested = {"moment_id": "m1", "result": {"moment": moment, "presentation_admission": {
        "contract_version": 1, "moment_id": "m1", "display_allowed": True, "owner_only": True,
        "expires_at": admission["display_expires_at"], "source_expires_at": expiry,
        "requires_spotify_attribution": False,
    }}}
    requested_card, deadline = admitted_card(requested, "s1", "dj_bulletin", 0)
    assert requested_card["flow_bulletin"]
    assert requested_card["bulletin_sources"] == card["bulletin_sources"]
    assert not requested_card["private_bulletin_headlines"]
    assert deadline == timestamp(expiry)
    moment["sources"] = [
        {**first, "license": "private_feed_headlines_v1"},
        {**second, "license": "private_feed_headline_v1"},
    ]
    moment["content"] = "CBS: First release\n\nCBS: Second release"
    requested_card, _ = admitted_card(requested, "s1", "dj_bulletin", 0)
    assert requested_card["private_bulletin_headlines"]
    assert [(row["label"], row["accessible_label"], row["url"]) for row in requested_card["bulletin_sources"]] == [
        ("CBS: First release", "CBS: First release", first["url"]),
        ("CBS: Second release", "CBS: Second release", second["url"]),
    ]
    moment["content"] += " (edited)"
    requested_card, _ = admitted_card(requested, "s1", "dj_bulletin", 0)
    assert not requested_card["private_bulletin_headlines"]
    card, = live_presentations(data, now=0)
    assert requested_card["bulletin_sources"] == card["bulletin_sources"] == [
        {"url": source["url"], "label": "CBS", "accessible_label": f"CBS · {source['title']}",
         "published_at": source["published_at"]}
        for source in (first, second)
    ]
    moment["sources"] = [first, first, second]
    with pytest.raises(SessionError, match="invalid"):
        admitted_card(requested, "s1", "dj_bulletin", deadline)
    assert live_presentations(data, now=9999999999) == []
    second["url"] = "https://user:password@example.org/second"
    assert live_presentations(data, now=0) == []
    with pytest.raises(SessionError, match="invalid"):
        admitted_card(requested, "s1", "dj_bulletin", 0)
    second["url"] = "https://example.org/second"
    moment.update(visibility="session_shared", delivery_channels=["broadcast", "owner", "shared"])
    moment["presentation_intent"] = {"visibility": moment["visibility"], "delivery_channels": moment["delivery_channels"]}
    with pytest.raises(SessionError, match="invalid"):
        admitted_card(requested, "s1", "dj_bulletin", 0)


def test_current_grant_expires_independently_of_historical_permission():
    data=live_fixture()
    assert live_moments(data,now=0)[0]['body']=='Confirmed body'
    assert live_moments(data,now=9999999999)==[]
    data['broadcast']['native_delivery']['revocation_scope']='subscription'
    assert live_moments(data,now=0)==[]


def test_current_idle_uses_a_valid_admission_deadline_or_withdrawal():
    data = live_fixture()
    wire = data["broadcast"]
    wire["session"] = {"session_id": "s1", "runtime_state": "active"}
    authority = wire["native_delivery"]
    authority["current_silence_moment_id"] = None
    grant = authority["admissions"][0]
    deadline = timestamp(grant["display_expires_at"])
    assert not session_current_idle(data, now=deadline - 1)
    assert session_current_idle(data, now=deadline)

    grant["source_expires_at"] = "2026-10-20T00:00:00Z"
    assert session_current_idle(data, now=timestamp(grant["source_expires_at"]))
    grant["current_display_allowed"] = False
    assert session_current_idle(data, now=0)
    grant["source_expires_at"] = "malformed"
    assert not session_current_idle(data, now=deadline)
    wire["dj_moments"] = []
    assert not session_current_idle(data, now=deadline)
    assert session_current_idle(data, now=0, withdrawn=True)
    authority["current_silence_moment_id"] = "silence"
    assert not session_current_idle(data, now=deadline, withdrawn=True)


@pytest.mark.parametrize(("state", "item_id"), [("playing", "track-b"), ("paused", "track-a")])
def test_current_moment_requires_matching_playing_item_but_can_remain_in_flow(state, item_id):
    data = live_fixture()
    wire = data["broadcast"]
    wire["dj_moments"][0]["playback_item_id"] = "track-a"
    wire["playback"] = {"state": "playing", "item_id": "track-a"}
    assert live_moments(data, now=0)[0]["current"]

    wire["playback"] = {"state": state, "item_id": item_id}
    assert live_moments(data, now=0)[0]["current"] is False
    wire["native_delivery"]["admissions"][0]["active_flow_display_allowed"] = False
    assert live_moments(data, now=0) == []


def test_legacy_admission_requires_both_playback_identity_fields_to_be_absent():
    data = live_fixture()
    wire = data["broadcast"]
    assert live_moments(data, now=0)[0]["current"]
    wire["playback"] = {"state": "playing", "item_id": "track-a"}
    assert live_moments(data, now=0)[0]["current"] is False
    del wire["playback"]
    wire["dj_moments"][0]["playback_item_id"] = "track-a"
    assert live_moments(data, now=0)[0]["current"] is False


def settings_confirmation_session(index=0):
    path = Path(__file__).parent / "fixtures/session_core/settings-confirmation-moment-v1.json"
    example = json.loads(path.read_text())["examples"][index]
    moment = example["moment"]
    authority = example["native_delivery"]
    runtime = {"session_id": moment["session_id"], "runtime_state": "active"}
    wire = {"session": runtime, "native_delivery": authority, "dj_moments": [moment],
            "session_flow": {"items": [{"item_type": "dj_moment", "moment_id": moment["moment_id"]}]},
            "playback": {"state": "paused", "item_id": "track-a"}}
    grant = next(row for row in authority["admissions"] if row["moment_id"] == moment["moment_id"])
    return {**runtime, "broadcast": wire}, moment, grant


@pytest.mark.parametrize("index", [0, 1])
def test_valid_settings_confirmation_remains_current_when_paused(index):
    data, moment, grant = settings_confirmation_session(index)
    now = timestamp(moment["created_at"])
    assert live_moments(data, now=now)[0]["current"]
    assert live_moments(data, now=timestamp(grant["display_expires_at"])) == []


@pytest.mark.parametrize(("field", "value"), [
    ("confirmation_id", None),
    ("confirmation_id", "settings-" + "a" * 32),
    ("changed_fields", ["mood", "mood"]),
    ("changed_fields", ["playlist"]),
    ("changed_fields", [{}]),
    ("accepted_at", "2026-10-19T00:59:00Z"),
])
def test_partial_or_wrong_settings_identity_cannot_be_resurfaced_in_flow(field, value):
    data, moment, _ = settings_confirmation_session()
    moment["settings_confirmation"][field] = value
    assert live_moments(data, now=timestamp(moment["created_at"])) == []


@pytest.mark.parametrize(("field", "value"), [
    ("source_references", ["accepted_settings", "session_direction"]),
    ("visibility", "session_shared"),
    ("presentation_intent", {"visibility": "owner_only", "delivery_channels": ["broadcast"]}),
    ("knowledge_intent", {"type": "track"}),
    ("generation_metadata", {"purpose": "accepted_settings_change", "validated": "false"}),
    ("artwork", {"url": "https://example.invalid/cover"}),
    ("actions", [{"type": "play"}]),
    ("settings_confirmation", None),
])
def test_settings_confirmation_requires_the_owner_publication_shape_even_during_playback(field, value):
    data, moment, _ = settings_confirmation_session()
    data["broadcast"]["playback"]["state"] = "playing"
    moment.update(playback_item_id="track-a")
    moment[field] = value
    assert live_moments(data, now=timestamp(moment["created_at"])) == []


def test_settings_confirmation_uses_original_display_and_no_source_grant():
    data, moment, grant = settings_confirmation_session()
    now = timestamp(moment["created_at"])
    grant["source_expires_at"] = "2099-01-01T00:00:00Z"
    assert live_moments(data, now=now) == []
    grant["source_expires_at"] = None
    grant["requires_spotify_attribution"] = True
    assert live_moments(data, now=now, spotify_attribution_available=True) == []


def music_announcement_session(index=0):
    path = Path(__file__).parent / "fixtures/session_core/music-announcement-moment-v1.json"
    example = json.loads(path.read_text())["examples"][index]
    wire = {field: example[field] for field in ("session", "playback", "native_delivery", "session_flow")}
    moment = example["moment"]
    wire["dj_moments"] = [moment]
    grant = next(row for row in wire["native_delivery"]["admissions"] if row["moment_id"] == moment["moment_id"])
    now = timestamp(grant["display_expires_at"]) - 1
    return {**wire["session"], "broadcast": wire}, moment, grant, now


@pytest.mark.parametrize("index", [0, 1])
def test_actual_music_announcement_uses_the_bound_core_playback_identity(index):
    from djconnect_pi.session_history_view import live_presentations

    data, moment, grant, now = music_announcement_session(index)
    card, = live_presentations(data, now=now)
    assert card["current"] and card["body"] == moment["content"]
    assert card["spotify_source_url"] == moment["source_attribution"]["url"]
    assert live_moments(data, now=now, spotify_attribution_available=False) == []
    assert live_presentations(data, now=timestamp(grant["display_expires_at"])) == []


@pytest.mark.parametrize(("target", "field", "value"), [
    ("playback", "state", "paused"),
    ("playback", "item_id", "a" * 24),
    ("playback", "item_id", "spotify:track:AAAAAAAAAAAAAAAAAAAAAA"),
    ("playback", "source_url", "https://open.spotify.com/track/BBBBBBBBBBBBBBBBBBBBBB"),
    ("moment", "playback_item_id", "b" * 24),
    ("metadata", "media_uri", "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"),
    ("metadata", "schema_version", True),
    ("metadata", "album_uri", "spotify:track:BBBBBBBBBBBBBBBBBBBBBB"),
    ("metadata", "automatic_deadline_seconds", 13),
    ("metadata", "occurrence_id", "different-occurrence"),
    ("metadata", "realization", "degraded"),
    ("metadata", "title", ""),
    ("source", "url", "https://open.spotify.com/album/AAAAAAAAAAAAAAAAAAAAAA"),
    ("source", "license", "Spotify metadata display"),
    ("grant", "requires_spotify_attribution", False),
    ("grant", "current_display_allowed", False),
    ("grant", "source_expires_at", None),
    ("grant", "display_expires_at", None),
])
def test_music_announcement_does_not_borrow_an_identity_source_or_flow_grant(target, field, value):
    data, moment, grant, now = music_announcement_session()
    objects = {"playback": data["broadcast"]["playback"], "moment": moment, "grant": grant,
               "metadata": moment["music_announcement"], "source": moment["source_attribution"]}
    objects[target][field] = value
    assert live_moments(data, now=now, spotify_attribution_available=True) == []


def test_music_announcement_without_album_preserves_typed_core_fallback():
    data, moment, _, now = music_announcement_session()
    moment["music_announcement"].update(album_uri="", realization="degraded")
    moment["generation_metadata"]["realization"] = "degraded"
    assert live_moments(data, now=now, spotify_attribution_available=True)[0]["current"]


@pytest.mark.parametrize("provenance", [
    {"contract_version": 1, "operation_id": "operation-a", "type_id": "live_impression", "subject_ref": "subject-a"},
    {"unexpected": True},
])
def test_explicit_request_does_not_become_a_native_contribution_on_an_older_snapshot(provenance):
    data = live_fixture()
    wire = data["broadcast"]
    wire["session"] = {"session_id": "s1", "runtime_state": "active"}
    wire["native_delivery"]["current_silence_moment_id"] = None
    moment = wire["dj_moments"][0]
    moment["user_requested"] = provenance
    assert session_current_idle(data)
    assert live_moments(data, now=0) == []
    wire["native_delivery"]["current_moment_id"] = None
    assert live_moments(data, now=0) == []

    wire["native_delivery"]["current_moment_id"] = "m1"
    moment["session_id"] = "other-session"
    assert not session_current_idle(data, now=0)
    moment["session_id"] = "s1"
    moment["user_requested"] = None
    assert not session_current_idle(data, now=0)
    assert live_moments(data, now=0)[0]["current"]


def test_track_insight_navigation_requires_the_original_live_track_and_source():
    data = live_fixture()
    wire = data["broadcast"]
    moment = wire["dj_moments"][0]
    moment.update(type="track", created_at="2026-10-20T00:00:00Z")
    grant = wire["native_delivery"]["admissions"][0]
    grant["source_expires_at"] = "2026-10-20T00:30:00Z"
    reference = {"schema_version": 1, "session_id": "s1", "moment_id": "m1", "action_id": "insight-m1"}
    offer = {"schema_version": 1, "kind": "navigation", "target": "track_insight", "label": "View Track Insight",
             "required_capability": "moment_track_insight_navigation_v1", "action_id": "insight-m1",
             "reference": reference}
    grant["navigation_actions"] = [offer]
    published = timestamp(moment["created_at"])
    card, = live_moments(data, now=published + 1)
    assert card["insight_navigation"] == {"reference": reference, "expires_at": published + 600}
    assert "insight_navigation" not in live_moments(data, now=published + 600)[0]
    wire["native_delivery"]["current_moment_id"] = None
    assert "insight_navigation" not in live_moments(data, now=published + 1)[0]
    wire["native_delivery"]["current_moment_id"] = "m1"
    grant["navigation_actions"] = [offer, offer]
    assert "insight_navigation" not in live_moments(data, now=published + 1)[0]
    grant["navigation_actions"] = [{**offer, "reference": {**reference, "session_id": "s2"}}]
    assert "insight_navigation" not in live_moments(data, now=published + 1)[0]


@pytest.mark.parametrize('mutation',[
    lambda s:s['broadcast']['native_delivery'].update(current_moment_id=[]),
    lambda s:s['broadcast'].update(session_flow=None),
    lambda s:s['broadcast'].update(dj_moments={}),
    lambda s:s['broadcast']['native_delivery'].update(admissions=None),
    lambda s:s['broadcast']['native_delivery'].update(active_flow_moment_ids=[{}]),
    lambda s:s['broadcast']['native_delivery'].update(active_flow_moment_ids=None),
])
def test_malformed_native_authority_is_closed_without_crashing(mutation):
    data=deepcopy(live_fixture());mutation(data)
    assert live_moments(data,now=0)==[]


@pytest.mark.parametrize("state", ["opening", "ending", "ended", "interrupted"])
def test_lifecycle_transitions_never_render_live_content(state):
    data = live_fixture()
    data["runtime_state"] = state
    data["broadcast"]["session"] = {"session_id": data["session_id"]}
    decoded = active_session({"success": True, "session": data})
    assert live_moments(decoded, now=0) == []
    if state in {"ended", "interrupted"}:
        assert decoded == {}
    else:
        assert decoded["runtime_state"] == state


@pytest.mark.parametrize('field,value', [('revision', None), ('revision', ''), ('next_cursor', []), ('next_cursor', 'x' * 8193)])
def test_timeline_rejects_missing_revision_or_malformed_cursor(field, value):
    from test_session_history_view import timeline_fixture
    payload = timeline_fixture()
    payload[field] = value
    with pytest.raises(SessionError):
        history_page(payload, session_id=payload['session']['session_id'])


def test_session_playback_uses_only_current_renderer_observation():
    from copy import deepcopy

    from djconnect_pi.session_projection import session_playback
    observation = {"state": "paused", "item_id": "observed-id", "title": "<img> 🎧", "artist": "Artist", "album": "Album", "target_name": "Room", "updated_at": "2026-10-20T02:00:00Z", "duration_ms": 180000, "position_ms": 210000, "source_url": "https://open.spotify.com/track/0000000000000000000001"}
    current = {"session_id": "s", "runtime_state": "active", "broadcast": {"session": {"session_id": "s"}, "playback": observation}}
    shown = session_playback(current)
    assert shown["title"] == "<img> 🎧"
    assert shown["time_label"] == "3:00 / 3:00" and shown["progress"] == 1
    assert shown["requires_spotify_attribution"] is True
    assert "artwork_url" not in shown and "up_next" not in shown
    for field, invalid in [("state", []), ("state", "idle"), ("updated_at", "2026-10-20"), ("item_id", ""), ("source_url", "https://open.spotify.com.evil.invalid/track/0000000000000000000001"), ("source_url", "https://open.spotify.com/track/0000000000000000000001?x=1"), ("source_url", 9)]:
        changed = deepcopy(current); changed["broadcast"]["playback"][field] = invalid
        assert session_playback(changed) == {}
    for changed in [{}, {**current, "runtime_state": "ending"}, {**current, "broadcast": {"session": None}}, {**current, "broadcast": {"session": {"session_id": "other"}, "playback": observation}}]:
        assert session_playback(changed) == {}
    for field in ["duration_ms", "position_ms"]:
        changed = deepcopy(current); changed["broadcast"]["playback"][field] = True
        assert "time_label" not in session_playback(changed)


@pytest.mark.parametrize(("field", "value"), [
    ("current_moment_id", "active-moment"),
    ("current_silence_moment_id", "silent-moment"),
    ("session_id", "different-session"),
    ("revision", " "),
    ("revocation_scope", "unknown"),
    ("schema_version", True),
])
def test_current_idle_requires_confirmed_native_scope(field, value):
    native_delivery = {
        "schema_version": 1, "session_id": "current-session", "revocation_scope": "session",
        "revision": "observed", "current_moment_id": None, "current_silence_moment_id": None,
    }
    session = {
        "session_id": "current-session", "runtime_state": "active",
        "broadcast": {
            "session": {"session_id": "current-session", "runtime_state": "active"},
            "native_delivery": native_delivery,
        },
    }
    assert session_current_idle(session)
    native_delivery[field] = value
    assert not session_current_idle(session)
    native_delivery.pop(field)
    assert not session_current_idle(session)


def test_timestamp_reuses_valid_deadlines_without_caching_invalid_input():
    from djconnect_pi.session_projection import _cached_timestamp, timestamp

    _cached_timestamp.cache_clear()
    try:
        value = "2026-11-10T01:00:00+01:00"
        deadline = timestamp(value)
        assert deadline == timestamp("2026-11-10T00:00:00Z")
        assert timestamp(value) == deadline
        assert _cached_timestamp.cache_info().hits == 1
        assert timestamp("2026-11-10T01:00:00") is None
        assert timestamp("not a timestamp") is None
        assert timestamp([]) is None
        assert _cached_timestamp.cache_info().currsize == 2
        for seconds in range(1000):
            timestamp(f"2026-11-10T00:{seconds // 60:02d}:{seconds % 60:02d}Z")
        assert _cached_timestamp.cache_info().currsize == 256
    finally:
        _cached_timestamp.cache_clear()
