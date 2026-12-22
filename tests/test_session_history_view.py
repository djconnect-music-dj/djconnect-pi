import json
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from djconnect_pi.music_origin import music_origin
from djconnect_pi.requested_moments import admitted_card
from djconnect_pi.session_history_view import (
    conversation_entries,
    demo_search_matches,
    flow_contributions,
    live_presentations,
    local_highlighted_text,
    opened_entry,
    presented_history,
    search_page,
    sources,
)
from djconnect_pi.session_projection import history_page, timestamp
from djconnect_pi.session_transport import SessionError


@pytest.mark.parametrize(("body", "query", "highlighted"), [
    ("Fixture. And fixture?", "fixture.", "<b><u>Fixture.</u></b> And fixture?"),
    ("STRASSE", "Straße", "<b><u>STRASSE</u></b>"),
    ("Café", "CAFE\u0301", "<b><u>Café</u></b>"),
    ("Cafe\u0301", "CAFÉ", "<b><u>Cafe\u0301</u></b>"),
    ("😀 Straße & STRASSE", "strasse", "😀 <b><u>Straße</u></b> &amp; <b><u>STRASSE</u></b>"),
    ("sß", "ss", "s<b><u>ß</u></b>"),
    ("ßs", "s", "ß<b><u>s</u></b>"),
    ("Café", "cafe", None),
    ("Cafe\u0301", "cafe", None),
    ("İstanbul", "istanbul", None),
])
def test_demo_timeline_search_highlights_the_original_casefolded_text(body, query, highlighted):
    row = {"text": body}
    matches = demo_search_matches([row], query)
    if highlighted is None:
        assert matches == []
    else:
        assert len(matches) == 1
        assert matches[0]["text"] == body
        assert matches[0]["highlighted_text"] == highlighted
    assert row == {"text": body}


def timeline_fixture():
    return json.loads((Path(__file__).parent / 'fixtures/session_core/retention-v2-touch.json').read_text())['tail_window']


def retained_music_announcement_page():
    path = Path(__file__).parent / "fixtures/session_core/music-announcement-moment-v1.json"
    return json.loads(path.read_text())["retained_example"]["page"]


@pytest.mark.parametrize("kind", ["music_announcement", "track"])
def test_saved_announcement_search_preserves_validated_category_source_and_highlight(kind):
    page = retained_music_announcement_page()
    row = page["entries"][0]
    query = row["text"].split()[0]
    row.update(moment_type=kind, highlights=[{"start_utf16": 0, "length_utf16": len(query.encode("utf-16-le")) // 2}])
    sid = row["session_id"]
    now = timestamp(row["retained_until"]) - 1
    response = {"success": True, "schema_version": 2, "history_contract_version": 2,
                "session_id": sid, "query": query, "revision": page["revision"], "matches": [row],
                "returned_count": 1, "total_count": 1, "complete": True, "next_cursor": None,
                "normalization": "NFKC-casefold", "highlight_units": "utf16"}
    match, = search_page(response, sid, query, now=now)["matches"]
    assert match.get("music_announcement_display", False) is (kind == "music_announcement")
    assert match["text"] == row["text"] and match["highlighted_text"].startswith(f"<b><u>{query}</u></b>")
    assert match["spotify_source_url"] == row["source_attribution"]["url"]
    assert (match["session_id"], match["entry_id"]) == (sid, row["entry_id"])
    row["state"] = "source_withdrawn"
    with pytest.raises(SessionError, match="invalid"):
        search_page(response, sid, query, now=now)


def test_retained_music_announcement_keeps_its_original_copy_credit_and_deadline():
    page = retained_music_announcement_page()
    source = deepcopy(page["entries"][0])
    deadline = timestamp(source["retained_until"])
    session_id = page["session"]["session_id"]
    shown, = presented_history(history_page(page, session_id=session_id, now=deadline - 1))["entries"]
    assert shown["music_announcement_display"] is True
    assert shown["spotify_source_url"] == source["source_attribution"]["url"]
    assert shown["requires_spotify_attribution"] is True
    for field in ("text", "summary", "retained_until", "current_display_allowed", "session_media", "session_speech"):
        assert shown[field] == source[field]
    assert page["entries"] == [source]
    with pytest.raises(SessionError, match="unavailable"):
        history_page(page, session_id=session_id, now=deadline)


def test_old_track_and_withdrawn_entries_do_not_inherit_the_announcement_heading():
    page = retained_music_announcement_page()
    row = page["entries"][0]
    row.update(moment_type="track", music_announcement_display=True)
    assert "music_announcement_display" not in presented_history(page)["entries"][0]
    row.update(moment_type="music_announcement", state="source_withdrawn")
    withdrawn, = presented_history(page)["entries"]
    assert "music_announcement_display" not in withdrawn and "spotify_source_url" not in withdrawn
    assert withdrawn["text"] == ""


@pytest.mark.parametrize(("field", "value"), [
    ("source_attribution", None),
    ("source_attribution", {"provider": "Spotify", "license": "Spotify-Policy", "url": "https://open.spotify.com/track/BBBBBBBBBBBBBBBBBBBBBB"}),
    ("archive_basis", "cc0_normalized_fields_v1"),
])
def test_retained_music_announcement_cannot_borrow_other_source_or_retention_authority(field, value):
    page = retained_music_announcement_page()
    page["entries"][0][field] = value
    with pytest.raises(SessionError, match="invalid"):
        presented_history(page)


@pytest.fixture
def music_origin_payload():
    return {
        "schema_version": 1,
        "subject": {"title": "Current track", "artist": "Current artist"},
        "relation": {"kind": "sample", "direction": "related_to_current", "uncertainty": "possible",
                     "target": {"kind": "recording", "title": "Related track", "artist": "Related artist"}},
    }


@pytest.mark.parametrize("direction", ["current_to_related", "related_to_current"])
def test_music_origin_labels_same_title_covers_without_claiming_direction(music_origin_payload, direction):
    relation = music_origin_payload["relation"]
    relation.update(kind="cover", direction=direction)
    relation["target"]["title"] = music_origin_payload["subject"]["title"].upper()
    result = music_origin(music_origin_payload)
    assert result["relation_key"] == "music_origin_cover_related_version"
    assert result["uncertainty"] == "possible"
    assert result["can_discover_original"] is True

    relation["target"]["title"] = "Different recording title"
    assert music_origin(music_origin_payload)["relation_key"] == f"music_origin_cover_{direction}"


def test_music_origin_requested_card_and_history_share_the_typed_projection(music_origin_payload):
    page = timeline_fixture()
    session_id = page["session"]["session_id"]
    row = next(row for row in page["entries"] if row["kind"] == "dj_moment")
    row.update(archive_basis="public_music_origin_v1", moment_type="music_origin", title="Music origins",
               music_origin=music_origin_payload)
    page["entries"] = [row]
    now = timestamp(row["retained_until"]) - 1
    moment_id = row["moment_id"]
    response = {"moment_id": moment_id, "result": {
        "moment": {"moment_id": moment_id, "session_id": session_id, "type": "music_origin",
                   "title": row["title"], "summary": row["summary"], "content": row["text"],
                   "knowledge_intent": {"type": "music_origin_story"}, "music_origin": music_origin_payload},
        "presentation_admission": {"contract_version": 1, "moment_id": moment_id, "owner_only": True,
                                   "display_allowed": True, "expires_at": row["retained_until"],
                                   "requires_spotify_attribution": False},
    }}
    card, _ = admitted_card(response, session_id, "music_origin", now)
    history_page(page, session_id=session_id, now=now)
    retained, = presented_history(page)["entries"]
    assert retained["music_origin_display"] == card["music_origin_display"]
    assert card["music_origin_display"]["relation_key"] == "music_origin_sample_related_to_current"
    assert card["music_origin_display"]["uncertainty"] == "possible"
    assert card["music_origin_display"]["can_discover_original"] is True
    assert history_page(page, session_id=session_id, now=now)["entries"][0]["current_display_allowed"] is False

    music_origin_payload["relation"].update(kind="media_use", target={"kind": "media", "title": "Film", "artist": ""})
    with pytest.raises(SessionError):
        history_page(page, session_id=session_id, now=now)
    with pytest.raises(SessionError):
        admitted_card(response, session_id, "music_origin", now)

    music_origin_payload["relation"]["direction"] = "current_to_related"
    card, _ = admitted_card(response, session_id, "music_origin", now)
    assert card["music_origin_display"]["relation_key"] == "music_origin_media_use_current_to_related"
    assert card["music_origin_display"]["can_discover_original"] is False


def test_live_impression_history_keeps_original_narrative_when_event_cannot_be_displayed():
    page = timeline_fixture()
    session_id = page["session"]["session_id"]
    row = next(row for row in page["entries"] if row["kind"] == "dj_moment")
    event = {"event_id": "event-a", "artist": "Current artist", "venue": "The hall",
             "city": "", "date": "2024-02-29", "date_precision": "day", "relationship": "same_artist"}
    row.update(archive_basis="public_live_impression_v1", moment_type="live_impression",
               title="Night at the hall", live_impression={"schema_version": 1, "event": event})
    page["entries"] = [row]
    now = timestamp(row["retained_until"]) - 1
    moment_id = row["moment_id"]
    response = {"moment_id": moment_id, "result": {
        "moment": {"moment_id": moment_id, "session_id": session_id, "type": "live_impression",
                   "title": row["title"], "summary": row["summary"], "content": row["text"], "actions": [],
                   "knowledge_intent": {"type": "live_impression"}, "live_impression": row["live_impression"]},
        "presentation_admission": {"contract_version": 1, "moment_id": moment_id, "owner_only": True,
                                   "display_allowed": True, "expires_at": row["retained_until"],
                                   "requires_spotify_attribution": False},
    }}
    card, _ = admitted_card(response, session_id, "live_impression", now)
    history_page(page, session_id=session_id, now=now)
    retained, = presented_history(page)["entries"]
    assert retained["live_impression_display"] == card["live_impression_display"]
    assert retained["live_impression_display"]["date"] == "2024-02-29"
    assert retained["live_impression_display"]["lead"] == row["summary"]

    event["date"] = "2025-02-29"
    row["live_impression_display"] = {"artist": "Untrusted projection"}
    history_page(page, session_id=session_id, now=now)
    retained, = presented_history(page)["entries"]
    assert "live_impression_display" not in retained
    assert retained["text"] == row["text"]
    assert retained["current_display_allowed"] is False
    wrong_type = {**page, "entries": [{**row, "moment_type": "artist"}]}
    with pytest.raises(SessionError):
        history_page(wrong_type, session_id=session_id, now=now)


def search_fixture():
    # Synthetic search envelope using an unchanged, producer-pinned retained row.
    tail = timeline_fixture()
    row = deepcopy(tail['entries'][0])
    row['highlights'] = [{'start_utf16': 2, 'length_utf16': 9}]
    return {'success': True, 'schema_version': 2, 'history_contract_version': 2,
        'session_id': tail['session']['session_id'], 'query': 'synthetic',
        'revision': tail['revision'], 'matches': [row], 'returned_count': 1,
        'total_count': 1, 'complete': True, 'next_cursor': None,
        'normalization': 'NFKC-casefold', 'highlight_units': 'utf16'}


@pytest.mark.parametrize("version", [1, True, 2, None])
def test_live_settings_confirmation_uses_core_marker_without_rewriting_prose(version):
    from test_session_projection import settings_confirmation_session

    session, moment, grant = settings_confirmation_session()
    now = timestamp(grant["display_expires_at"]) - 1
    moment["settings_confirmation"]["schema_version"] = version
    rows = live_presentations(session, now=now)
    if type(version) is int and version == 1:
        row, = rows
        assert row["title"] == moment["title"] and row["body"] == moment["content"]
        assert row["settings_confirmation"] is True and row["occurred_at"] == moment["created_at"]
    else:
        assert rows == []


@pytest.mark.parametrize("validated", ("true", "false"))
def test_live_welcome_uses_the_validated_core_opening_metadata(validated):
    from test_session_projection import settings_confirmation_session

    session, moment, grant = settings_confirmation_session()
    session["broadcast"]["native_delivery"].update(current_moment_id=None,
                                                    active_flow_moment_ids=[moment["moment_id"]])
    grant["active_flow_display_allowed"] = True
    moment.pop("settings_confirmation")
    moment.update(type="session", source_references=["session_direction"],
                  generation_metadata={"purpose": "session_opening", "context_source": "session_direction",
                                       "validated": validated})
    row, = live_presentations(session, now=timestamp(grant["display_expires_at"]) - 1)
    assert row.get("session_opening", False) is (validated == "true")
    assert not row["current"]


def test_attribution_keeps_primary_previous_and_revision_urls_without_changing_prose():
    raw = timeline_fixture()
    original = deepcopy(raw)
    rendered = presented_history(raw)
    assert raw == original
    for original_row, displayed in zip(raw['entries'], rendered['entries']):
        assert displayed['text'] == original_row['text']
    researched = next(row for row in rendered['entries'] if row.get('archive_basis') == 'public_artist_narration_v1')
    links = [link for source in researched['display_sources'] for link in source['links']]
    assert 'https://en.wikipedia.org/w/index.php?oldid=1' in links
    assert 'https://en.wikipedia.org/wiki/Example' not in links
    assert any(urlsplit(link).hostname == 'musicbrainz.org' for link in links)
    assert sources({'source_attribution': {'provider':'MusicBrainz','license':'CC0-1.0',
        'url':'https://example.org/current','url_previous':'https://example.org/previous'}})[0]['links'] == ['https://example.org/current','https://example.org/previous']


def test_sources_group_the_same_credit_without_losing_distinct_destinations():
    credit = {"provider": "MusicBrainz", "license": "CC0-1.0"}
    primary = "https://musicbrainz.org/recording/first"
    previous = "https://musicbrainz.org/recording/previous"
    display = sources({"source_attribution": {**credit, "url": primary}, "sources": [
        {**credit, "url": previous},
        {**credit, "url": primary},
        {**credit, "license": "CC-BY-SA-4.0", "url": primary},
    ]})
    assert display == [
        {**credit, "links": [primary, previous]},
        {**credit, "license": "CC-BY-SA-4.0", "links": [primary]},
    ]


def test_moment_sources_label_the_cited_revision_without_changing_destinations():
    credit = {"provider": "Archive", "license": "CC0-1.0"}
    canonical = "https://example.org/current"
    revision = "https://example.org/cited-revision"
    previous = "https://example.org/previous"
    subject = {"source_attribution": {**credit, "url": canonical}, "sources": [
        {**credit, "url": canonical, "revision_url": revision, "title": " Original credit "},
        {**credit, "url": previous},
    ]}
    assert sources(subject, include_titles=True) == [
        {**credit, "links": [revision, previous], "link_titles": {revision: "Original credit"}},
    ]


def test_search_decodes_exact_session_query_and_retained_entry_not_live_permission():
    data = search_fixture()
    parsed = search_page(data, data['session_id'], data['query'])
    assert parsed['matches'][0]['current_display_allowed'] is False
    assert parsed['matches'][0]['historical_view_only'] is True
    assert parsed['matches'][0]['display_sources'][0]['provider'] == 'MusicBrainz'
    with pytest.raises(SessionError):
        search_page(data, 'other-session', data['query'])
    with pytest.raises(SessionError):
        search_page(data, data['session_id'], 'another query')


@pytest.mark.parametrize('mutation', [
    lambda s: s.update(returned_count=8),
    lambda s: s.update(complete=False),
    lambda s: s.update(next_cursor=[]),
    lambda s: s.pop("normalization"),
    lambda s: s.update(normalization="NFC"),
    lambda s: s.pop("highlight_units"),
    lambda s: s.update(highlight_units="utf8"),
    lambda s: s['matches'][0].update(entry_id=[]),
    lambda s: s['matches'][0].update(highlights=[{'start_utf16':0,'length_utf16':999999}]),
    lambda s: s['matches'][0].update(highlights=[{'start_utf16':True,'length_utf16':1}]),
    lambda s: s['matches'][0].update(historical_view_only=False),
])
def test_malformed_search_never_reaches_presentation(mutation):
    data = search_fixture()
    mutation(data)
    with pytest.raises(SessionError):
        search_page(data, data['session_id'], data['query'])


def test_navigation_revalidates_exact_entry_and_is_never_playback():
    tail = timeline_fixture()
    row = tail['entries'][0]
    data = {'success':True,'schema_version':2,'history_contract_version':2,
        'session':tail['session'],'entry':row,'read_only':True,'navigation_only':True}
    assert opened_entry(data, row['session_id'], row['entry_id']) == data
    with pytest.raises(SessionError):
        opened_entry(data, row['session_id'], 'foreign-entry')
    data['navigation_only'] = False
    with pytest.raises(SessionError):
        opened_entry(data, row['session_id'], row['entry_id'])


def test_spotify_row_needs_valid_source_url_and_no_foreign_credentials():
    tail = timeline_fixture()
    row = tail['entries'][0]
    row['requires_spotify_attribution'] = True
    with pytest.raises(SessionError):
        presented_history(tail)
    row['playback'] = {'source_url': 'https://open.spotify.com/track/exact-source'}
    assert presented_history(tail)['entries'][0]['spotify_source_url'].endswith('exact-source')
    row['playback']['source_url'] = 'https://user:password@open.spotify.com/track/x'
    with pytest.raises(SessionError):
        presented_history(tail)


def test_server_highlights_keep_literal_markup_emoji_and_linebreaks_without_duplicate_prose():
    from PySide6.QtGui import QTextDocument
    data = search_fixture()
    body = '<img src="https://untrusted.invalid/leak"> & 😀\nhello & goodbye'
    data['matches'][0]['text'] = body
    start = len(body[:body.index('😀')].encode('utf-16-le')) // 2
    data['matches'][0]['highlights'] = [
        {'start_utf16': start + 3, 'length_utf16': 5},
        {'start_utf16': start, 'length_utf16': 8},
        {'start_utf16': start, 'length_utf16': 2},
    ]
    parsed = search_page(data, data['session_id'], data['query'])
    row = parsed['matches'][0]
    assert row['text'] == body and 'highlighted_text' not in data['matches'][0]
    markup = row['highlighted_text']
    assert '<img' not in markup and '<a' not in markup and '<br>' in markup
    assert markup.count('<b><u>') == 1  # overlapping ranges are merged
    document = QTextDocument()
    document.setHtml(markup)
    assert document.toPlainText() == body


def test_local_highlights_match_accented_words_and_preserve_literal_text():
    body = '<img> 🎧 Café\nCAFE\u0301 & música'
    assert local_highlighted_text(body, " cafe ") == (
        '&lt;img&gt; 🎧 <b><u>Café</u></b><br><b><u>CAFE\u0301</u></b> &amp; música'
    )
    assert local_highlighted_text(body, "missing") == ""


def test_search_rejects_highlight_that_splits_emoji_surrogate_pair():
    data = search_fixture()
    data['matches'][0]['text'] = 'A😀B'
    data['matches'][0]['highlights'] = [{'start_utf16': 2, 'length_utf16': 1}]
    with pytest.raises(SessionError):
        search_page(data, data['session_id'], data['query'])


def test_search_reports_invalid_text_with_unpaired_surrogate():
    data = search_fixture()
    data["matches"][0]["text"] = "Invalid \ud800 text"
    with pytest.raises(SessionError, match="invalid"):
        search_page(data, data["session_id"], data["query"])


def test_emphasis_follows_server_range_without_local_query_matching():
    data = search_fixture()
    data['matches'][0]['text'] = 'before 😀 after'
    data['matches'][0]['highlights'] = [{'start_utf16': 7, 'length_utf16': 2}]
    parsed = search_page(data, data['session_id'], data['query'])
    assert parsed['matches'][0]['highlighted_text'] == 'before <b><u>😀</u></b> after'


def test_playback_search_preserves_server_emphasis_across_metadata_fields():
    data = search_fixture()
    row = data["matches"][0]
    row.pop("archive_basis", None)
    row.update(kind="playback_observed", text="🎧 <Live> · Café & Ray · On Air",
               playback={"coverage": "observed_playing_not_full_listen", "title": "🎧 <Live>",
                         "artist": "Café & Ray", "album": "On Air"},
               highlights=[{"start_utf16": 7, "length_utf16": 8}])
    parsed, = search_page(data, data["session_id"], data["query"])["matches"]
    assert parsed["highlighted_playback"] == {
        "title": "🎧 &lt;Liv<b><u>e&gt;</u></b>",
        "artist": "<b><u>Caf</u></b>é &amp; Ray",
        "album": "On Air",
    }


def test_historical_playback_fields_preserve_observation_without_promoting_it():
    row = {'kind': 'playback_observed', 'historical_view_only': True, 'current_display_allowed': False,
           'text': 'Original joined observation', 'requires_spotify_attribution': True,
           'playback': {'coverage': 'observed_playing_not_full_listen', 'title': '<img> 🎧',
                        'artist': 'Observed artist', 'album': 'Observed album',
                        'source_url': 'https://open.spotify.com/track/0000000000000000000001',
                        'artwork_url': 'https://unqualified.invalid/image', 'position_ms': 9000}}
    shown = presented_history({'entries': [row]})['entries'][0]
    assert shown['historical_playback'] == {'title': '<img> 🎧', 'artist': 'Observed artist', 'album': 'Observed album'}
    assert shown['text'] == row['text'] and shown['current_display_allowed'] is False
    assert shown['spotify_source_url'] == row['playback']['source_url']
    assert 'artwork_url' not in shown['historical_playback'] and 'position_ms' not in shown['historical_playback']
    assert 'historical_playback' not in row


@pytest.mark.parametrize('playback', [None, {}, {'coverage': 'full_listen'},
    {'coverage': 'observed_playing_not_full_listen', 'title': []},
    {'coverage': 'observed_playing_not_full_listen', 'title': 'x' * 513}])
def test_malformed_observed_playback_does_not_gain_typed_presentation(playback):
    with pytest.raises(SessionError):
        presented_history({'entries': [{'kind': 'playback_observed', 'playback': playback}]})


def test_empty_observation_keeps_original_text_fallback():
    row = {'kind': 'playback_observed', 'playback': {'coverage': 'observed_playing_not_full_listen'}, 'text': 'Original observation'}
    shown = presented_history({'entries': [row]})['entries'][0]
    assert shown['historical_playback'] == {} and shown['text'] == row['text']


@pytest.mark.parametrize('flag', [None, False])
def test_released_spotify_history_without_native_flag_requires_packaged_logo(flag):
    page = timeline_fixture()
    row = page['entries'][2]
    if flag is None: row.pop('requires_spotify_attribution', None)
    else: row['requires_spotify_attribution'] = flag
    original = deepcopy(page)
    rendered = presented_history(page)['entries'][2]
    assert rendered['requires_spotify_attribution'] is True
    assert urlsplit(rendered['spotify_source_url']).hostname == 'open.spotify.com'
    assert page == original


def test_spotify_history_link_alone_requires_attribution_and_invalid_provider_link_fails_closed():
    page = timeline_fixture()
    row = page['entries'][2]
    row['source_attribution']['provider'] = ''
    assert presented_history(page)['entries'][2]['requires_spotify_attribution']
    row['source_attribution'].update(provider='Spotify', url='https://example.org/no-spotify-source')
    with pytest.raises(SessionError): presented_history(page)


@pytest.mark.parametrize('flag', ['true', 1, None])
def test_malformed_historical_spotify_flag_does_not_become_a_display_grant(flag):
    page = timeline_fixture();page['entries'][2]['requires_spotify_attribution'] = flag
    with pytest.raises(SessionError): presented_history(page)



def test_flow_native_join_is_presentation_only_exact_same_session_moment_id():
    from djconnect_pi.session_history_view import retained_flow_presentation
    entries = [{"entry_id": "retained-m", "session_id": "s", "kind": "dj_moment", "moment_id": "m", "text": "retained body", "retained_until": "original"},
               {"entry_id": "other", "session_id": "s", "kind": "dj_moment", "moment_id": "other", "text": "same native text"}]
    native = [{"moment_id": "m", "body": "same native text", "display_expires_at": "independent"}]
    original = deepcopy((entries, native))
    assert retained_flow_presentation(entries, native, "s") == [entries[1]]
    assert (entries, native) == original
    assert retained_flow_presentation(entries, [], "s") == entries[::-1]


@pytest.mark.parametrize("change", [
    {"kind": "dj_publication"}, {"kind": "dj_silence"}, {"kind": "conversation_user"},
    {"kind": "conversation_dj"}, {"kind": "playback_observed"},
    {"session_id": "foreign"}, {"moment_id": "different"}, {"moment_id": "M"},
    {"moment_id": None}, {"moment_id": ""}, {"moment_id": 1}, {"moment_id": True},
])
def test_flow_native_join_never_hides_other_kinds_foreign_ids_or_text_twins(change):
    from djconnect_pi.session_history_view import retained_flow_presentation
    row = {"entry_id": "entry", "session_id": "s", "kind": "dj_moment", "moment_id": "m", "text": "identical text"}
    row.update(change)
    assert retained_flow_presentation([row], [{"moment_id": "m", "body": "identical text"}], "s") == [row]


@pytest.mark.parametrize("sid", ["", None, True])
def test_flow_native_join_requires_original_current_session(sid):
    from djconnect_pi.session_history_view import retained_flow_presentation
    row = {"session_id": sid, "kind": "dj_moment", "moment_id": "m"}
    assert retained_flow_presentation([row], [{"moment_id": "m"}], sid) == [row]


def test_flow_uses_original_dates_then_reverse_canonical_order_without_promoting_grants():
    from djconnect_pi.session_history_view import retained_flow_presentation
    rows = [
        {"session_id": "s", "kind": "dj_moment", "moment_id": "newer", "order": 1,
         "occurred_at": "2026-10-20T00:03:00Z", "retained_until": "original"},
        {"session_id": "s", "kind": "dj_moment", "moment_id": "native", "order": 2,
         "occurred_at": "2026-10-20T00:04:00Z"},
        {"session_id": "s", "kind": "playback_observed", "order": 3,
         "occurred_at": "2026-10-20T00:01:00Z"},
        {"session_id": "s", "kind": "conversation_dj", "order": 4,
         "occurred_at": "2026-10-20T01:01:00+01:00", "state": "source_withdrawn"},
        {"session_id": "s", "kind": "dj_silence", "order": 5},
    ]
    original = deepcopy(rows)
    assert retained_flow_presentation(rows, [{"moment_id": "native"}], "s") == [
        rows[0], rows[3], rows[2], rows[4],
    ]
    assert retained_flow_presentation(rows, [], "s") == [
        rows[1], rows[0], rows[3], rows[2], rows[4],
    ]
    assert rows == original


def test_flow_interleaves_admitted_previous_bulletins_and_preserves_the_current_header():
    before = {"entry_id": "before", "occurred_at": "2026-10-31T19:48:00Z", "flow_bulletin": True}
    after = {"entry_id": "after", "occurred_at": "2026-10-31T19:49:00Z"}
    bulletin = {"flow_bulletin": True, "current": False, "moment_id": "bulletin",
                "occurred_at": "2026-10-31T19:48:15Z", "source_expires_at": "original"}
    duplicate = {"entry_id": "dup", "session_id": "s", "kind": "dj_moment", "moment_id": "bulletin"}
    current = {**bulletin, "current": True, "moment_id": "current"}
    other = {**bulletin, "flow_bulletin": False, "moment_id": "other"}
    entries = [before, after, duplicate]
    moments = [current, bulletin, other]

    assert flow_contributions(entries, moments, "s") == [
        {"bulletin": False, "contribution": after},
        {"bulletin": True, "contribution": bulletin},
        {"bulletin": False, "contribution": before},
    ]
    assert [item["contribution"] for item in flow_contributions(entries, [current, other], "s")] == [
        after, before, duplicate,
    ]
    assert bulletin["source_expires_at"] == "original"


@pytest.mark.parametrize(("current", "session_id", "body", "saved"), [
    (False, "s", "Welkom", True),
    (True, "s", "Welkom", False),
    (False, "different-session", "Welkom", False),
    (False, "s", "", False),
])
def test_flow_places_only_an_earlier_matched_welcome_at_its_retained_position(current, session_id, body, saved):
    welcome = {"entry_id": "welcome", "kind": "dj_moment", "moment_type": "session", "moment_id": "open",
               "session_id": session_id, "text": body, "occurred_at": "2026-10-31T19:00:00Z"}
    later = {"entry_id": "later", "session_id": "s", "occurred_at": "2026-10-31T19:15:00Z"}
    live = {"session_opening": True, "current": current, "moment_id": "open"}
    before = deepcopy(welcome)
    entries = [welcome, later]
    if saved:
        entries.append({**welcome, "entry_id": "duplicate"})
    rows = flow_contributions(entries, [live], "s")
    assert rows[0] == {"bulletin": False, "contribution": later}
    assert len(rows) == (2 if saved or session_id != "s" else 1)
    assert any(row.get("retained_opening") for row in rows) is saved
    assert all(row["contribution"]["entry_id"] != "duplicate" for row in rows)
    assert welcome == before


@pytest.mark.parametrize("current", [False, True])
def test_flow_coalesces_only_the_live_bulletins_own_publication_receipt(current):
    bulletin = {"flow_bulletin": True, "current": current, "moment_id": "m",
                "occurred_at": "2026-10-31T19:48:15Z"}
    receipt = {"session_id": "s", "kind": "dj_publication", "moment_id": "m",
               "moment_type": "dj_bulletin", "content_state": "unavailable",
               "unavailable_reason": "source_retention_not_qualified"}
    entries = [
        receipt,
        {**receipt, "session_id": "other-session"},
        {**receipt, "moment_id": "other-bulletin"},
        {**receipt, "moment_type": "other-type"},
        {**receipt, "unavailable_reason": "source_withdrawn"},
    ]
    original = deepcopy(entries)

    visible = flow_contributions(entries, [bulletin], "s")
    assert [row["contribution"] for row in visible if not row["bulletin"]] == entries[:0:-1]
    assert [row["contribution"] for row in visible if row["bulletin"]] == ([] if current else [bulletin])
    assert [row["contribution"] for row in flow_contributions(entries, [], "s")] == entries[::-1]
    assert entries == original


def withdrawn_timeline(kind):
    tail = timeline_fixture()
    row = tail["entries"][0]
    sid = row["session_id"]
    # Core #1517 keeps the identity and original retention but removes prose.
    tail["entries"] = [{
        **{key: row[key] for key in ("entry_id", "session_id", "order", "retained_until", "occurred_at")},
        "kind": kind, "role": "user" if kind == "conversation_user" else "assistant",
        "turn_id": "turn-a", "origin_message_id": "message-a", "input_type": "text",
        "state": "source_withdrawn", "context": {"session_id": sid}, "text": "",
        "historical_view_only": True, "current_display_allowed": False,
    }]
    return tail, sid


@pytest.mark.parametrize("kind", ["conversation_user", "conversation_dj"])
def test_withdrawn_conversation_keeps_position_without_body_or_actions(kind):
    page, sid = withdrawn_timeline(kind)
    row = page["entries"][0]
    row.update(sources=[{"url": "https://example.org/old"}], navigation_actions=[{"id": "old"}])
    original = deepcopy(page)
    admitted = history_page(page, session_id=sid)
    projected = presented_history(admitted)["entries"][0]
    assert page == original
    assert projected["entry_id"] == row["entry_id"]
    assert projected["order"] == row["order"]
    assert projected["retained_until"] == row["retained_until"]
    assert projected["state"] == "source_withdrawn" and projected["text"] == ""
    assert "sources" not in projected and "navigation_actions" not in projected
    assert conversation_entries(admitted) == []


@pytest.mark.parametrize("changes", [
    {"text": "withdrawn original body"},
    {"context": {"session_id": "foreign"}},
    {"context": {"session_id": "session-basis-contract", "selected": {"entry_id": "old"}}},
    {"role": "user"},
    {"origin_message_id": ""},
    {"turn_id": None},
    {"input_type": "other"},
    {"current_display_allowed": True},
])
def test_withdrawn_conversation_rejects_body_or_inexact_identity(changes):
    page, sid = withdrawn_timeline("conversation_dj")
    page["entries"][0].update(changes)
    with pytest.raises(SessionError):
        history_page(page, session_id=sid)
