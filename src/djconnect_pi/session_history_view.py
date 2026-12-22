"""Read-only search/navigation and attribution presentation over Core history2."""
import re
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from html import escape
from importlib.resources import files
from unicodedata import combining, normalize
from urllib.parse import urlsplit

from .i18n import normalize_language, translate
from .live_impression import (
    impression_photo_ids,
    live_impression_event,
    live_impression_moment,
)
from .music_origin import music_origin, music_origin_moment
from .session_projection import (
    history_page,
    live_moment_projections,
    music_announcement_track_url,
    safe_link,
    settings_confirmation,
    text,
    timestamp,
)
from .session_transport import SessionError, identifier

PRIVATE_BULLETIN_FEED_TAGS = frozenset({"private_feed_headlines_v1", "private_feed_headline_v1"})


def page_cursor(value):
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or len(value) > 8192 or any(ord(c) < 32 for c in value):
        raise SessionError("invalid")
    return value


def sources(subject, *, include_titles=False):
    """Prefer the cited revision and retain distinct previous sources."""
    raw = []
    for key in ("source_attribution", "qualified_fact_attribution"):
        item = subject.get(key)
        if item:
            raw.append(item)
    extra = subject.get("sources", [])
    if not isinstance(extra, list) or len(extra) > 16:
        raise SessionError("invalid")
    prepared = []
    replaced = set()
    for item in raw + extra:
        if not isinstance(item, dict):
            raise SessionError("invalid")
        provider, license = text(item.get("provider"), 256), text(item.get("license"), 256)
        links = {}
        for key in ("url", "revision_url", "url_previous"):
            if item.get(key):
                value = safe_link(item[key])
                if not value:
                    raise SessionError("invalid")
                links[key] = value
        canonical, revision = links.get("url"), links.get("revision_url")
        if canonical and revision and canonical != revision:
            replaced.add(canonical)
        title = " ".join(text(item.get("title"), 512).split()) if include_titles else ""
        prepared.append((provider, license, revision or canonical, links.get("url_previous"), title))
    groups = {}
    for provider, license, primary, previous, title in prepared:
        links = [url for url in (primary, previous) if url and url not in replaced]
        if not links and (primary or previous):
            continue
        group = groups.setdefault((provider, license), {"provider": provider, "license": license, "links": []})
        for url in links:
            if url not in group["links"]:
                group["links"].append(url)
        if title and primary in links:
            group.setdefault("link_titles", {}).setdefault(primary, title)
    return list(groups.values())


def historical_playback(row):
    """Retained observation metadata, never a current playback/media permission."""
    if row.get("kind") != "playback_observed":
        return {}
    playback = row.get("playback")
    if not isinstance(playback, dict) or playback.get("coverage") != "observed_playing_not_full_listen":
        raise SessionError("invalid")
    result = {}
    for key in ("title", "artist", "album"):
        value = playback.get(key, "")
        if not isinstance(value, str) or len(value) > 512:
            raise SessionError("invalid")
        result[key] = value
    return result if any(value.strip() for value in result.values()) else {}


def presented_history(response):
    result = deepcopy(response)
    for index, row in enumerate(result.get("entries", [])):
        if row.get("state") == "source_withdrawn":
            # Project only identity, ordering and the original deadline. Even an
            # additive field cannot reintroduce withdrawn sources or actions.
            keys = ("entry_id", "session_id", "kind", "order", "retained_until", "occurred_at",
                    "historical_view_only", "current_display_allowed", "state", "turn_id", "role",
                    "origin_message_id", "input_type")
            result["entries"][index] = {**{key: row[key] for key in keys if key in row}, "text": ""}
            continue
        row["historical_playback"] = historical_playback(row)
        row.pop("music_announcement_display", None)
        row.pop("live_impression_display", None)
        row.pop("live_impression_photo_ids", None)
        if (row.get("kind") == "dj_moment" and row.get("archive_basis") == "public_live_impression_v1"
                and row.get("moment_type") == "live_impression"):
            event = live_impression_event(row.get("live_impression"))
            if event and (lead := text(row.get("summary"))):
                row["live_impression_display"] = {**event, "lead": lead}
                row["live_impression_photo_ids"] = impression_photo_ids(row.get("live_impression"))
        row.pop("music_origin_display", None)
        if (row.get("kind") == "dj_moment" and row.get("archive_basis") == "public_music_origin_v1"
                and row.get("moment_type") == "music_origin"):
            row["music_origin_display"] = music_origin(row.get("music_origin"))
        row["display_sources"] = sources(row)
        if type(row.get("requires_spotify_attribution", False)) is not bool:
            raise SessionError("invalid")
        # History2 can carry Spotify attribution without the native-delivery flag.
        # Requiring its logo is a presentation restriction, never an added grant.
        spotify = any(source["provider"].casefold() == "spotify" or any(
            urlsplit(link).hostname == "open.spotify.com" for link in source["links"])
            for source in row["display_sources"])
        playback = row.get("playback")
        if isinstance(playback, dict):
            spotify = spotify or urlsplit(safe_link(playback.get("source_url"))).hostname == "open.spotify.com"
        row["requires_spotify_attribution"] = row.get("requires_spotify_attribution") is True or spotify
        if row.get("kind") == "dj_moment" and row.get("moment_type") == "music_announcement":
            track_url = music_announcement_track_url(row)
            if row.get("archive_basis") != "owner_metadata_narration_v1" or not track_url:
                raise SessionError("invalid")
            row.update(music_announcement_display=True, requires_spotify_attribution=True, spotify_source_url=track_url)
        else:
            row["spotify_source_url"] = spotify_source(row)
    return result


def ask_dj_history_matches(rows, *, now):
    """Playback observations from a Profile-owned Ask DJ response."""
    if not isinstance(rows, list):
        return []
    matches = {}
    for raw in rows[:20]:
        if (not isinstance(raw, dict) or raw.get("kind") != "playback_observed"
                or raw.get("historical_view_only") is not True or raw.get("current_display_allowed") is not False
                or raw.get("state") == "source_withdrawn"
                or type(raw.get("order")) is not int or raw["order"] <= 0):
            continue
        expiry = timestamp(raw.get("retained_until"))
        if expiry is None or expiry <= now or timestamp(raw.get("occurred_at")) is None:
            continue
        try:
            session_id = identifier(raw.get("session_id"))
            entry_id = identifier(raw.get("entry_id"))
            row, = presented_history({"entries": [raw]})["entries"]
        except SessionError:
            continue
        playback = row["historical_playback"]
        spotify = row["requires_spotify_attribution"] or text(raw["playback"].get("provider"), 128).casefold() == "spotify"
        if not playback or (spotify and not row["spotify_source_url"]):
            continue
        action = row.get("open_action")
        can_open = (isinstance(action, dict) and action.get("navigation_only") is True
                    and action == {"kind": "open_session", "session_id": session_id,
                                   "entry_id": entry_id, "navigation_only": True})
        if action is not None and not can_open:
            continue
        matches.setdefault((session_id, entry_id), {
            **playback, "session_id": session_id, "entry_id": entry_id, "can_open": can_open,
            "occurred_at": row["occurred_at"], "expires_at": expiry,
            "requires_spotify_attribution": row["requires_spotify_attribution"],
            "spotify_source_url": row["spotify_source_url"],
        })
    return list(matches.values())



def ask_dj_context_entry(message_id, rows, *, now):
    """Match a retained DJ answer by its server message identity."""
    matches = set()
    withdrawn = set()
    for row in rows:
        if (row.get("kind") != "conversation_dj" or row.get("role") != "assistant"
                or row.get("origin_message_id") != message_id):
            continue
        reference = (row["session_id"], row["entry_id"])
        if row.get("state") == "source_withdrawn":
            withdrawn.add(reference)
        elif (timestamp(row.get("retained_until")) or 0) > now:
            matches.add(reference)
    matches.difference_update(withdrawn)
    if len(matches) != 1:
        return {}
    session_id, entry_id = matches.pop()
    return {"session_id": session_id, "entry_id": entry_id}


def retained_contribution_preview(row):
    body = text(row.get("text")).strip() if row else ""
    if not body:
        return {}
    return {"text": body[:600], "sources": deepcopy(row.get("display_sources", [])),
            "expires_at": timestamp(row.get("retained_until")),
            "requires_spotify_attribution": row.get("requires_spotify_attribution") is True,
            "spotify_source_url": row.get("spotify_source_url", "")}


def contribution_question(caps, language):
    key = "ask_dj_contextual_exploration"
    version = caps.get("contract_versions", {}).get(key)
    value = caps.get(key)
    if (caps.get("capabilities", {}).get(key) is not True or type(version) is not int or version != 1
            or not isinstance(value, dict)):
        return ""
    version = value.get("version")
    maximum = value.get("maximum_agent_calls")
    context = value.get("context")
    if (type(version) is not int or version != 1 or value.get("operation") != "ask_dj/message"
            or not isinstance(context, list) or sorted(map(str, context)) != ["selected_entry", "selected_moment"]
            or value.get("attribute_required") is not False or value.get("effect") != "informational"
            or value.get("subject_authority") != "qualified_selected_public_context"
            or value.get("unqualified_context") != "existing_source_unavailable_response"
            or value.get("client_gesture_owner") != "client" or type(maximum) is not int or maximum != 3):
        return ""
    questions = value.get("generic_questions")
    question = questions.get(normalize_language(language)) if isinstance(questions, dict) else None
    expected = translate(language, "ask_dj_tell_more")
    return expected if isinstance(question, str) and question.strip() == expected else ""


def retained_flow_presentation(entries, admitted_moments, session_id):
    """Order admitted history for Flow without changing the canonical timeline.

    Omit same-Session native prose duplicates and the publication receipt
    for an admitted live Bulletin. Keep original ordering for equal dates.
    """
    return sorted(_visible_retained_flow(entries, admitted_moments, session_id), key=_flow_time, reverse=True)


def _visible_retained_flow(entries, admitted_moments, session_id, *, retained_openings=frozenset()):
    moment_ids = {row["moment_id"] for row in admitted_moments
                  if isinstance(row.get("moment_id"), str) and row["moment_id"]}
    bulletin_ids = {row.get("moment_id") for row in admitted_moments
                    if row.get("flow_bulletin") and isinstance(row.get("moment_id"), str)}
    for row in reversed(entries):
        moment_id = row.get("moment_id")
        same_session = isinstance(session_id, str) and session_id and row.get("session_id") == session_id
        if same_session and isinstance(moment_id, str) and moment_id:
            if (row.get("kind") == "dj_moment" and moment_id in moment_ids
                    and row.get("entry_id") not in retained_openings):
                continue
            if (moment_id in bulletin_ids and row.get("kind") == "dj_publication"
                    and row.get("moment_type") == "dj_bulletin" and row.get("content_state") == "unavailable"
                    and row.get("unavailable_reason") == "source_retention_not_qualified"):
                continue
        yield row


def _flow_time(row):
    value = timestamp(row.get("occurred_at"))
    return value if value is not None else float("-inf")


def flow_contributions(entries, admitted_moments, session_id):
    """Place admitted bulletins and a confirmed saved welcome in reading order."""
    earlier_openings = {moment["moment_id"] for moment in admitted_moments
                        if moment.get("session_opening") and not moment.get("current")}
    saved_openings = {}
    for row in entries if earlier_openings else ():
        moment_id, entry_id = row.get("moment_id"), row.get("entry_id")
        if (row.get("session_id") == session_id and row.get("kind") == "dj_moment"
                and row.get("moment_type") == "session" and row.get("state") != "source_withdrawn"
                and text(row.get("text")).strip() and isinstance(entry_id, str) and entry_id
                and isinstance(moment_id, str) and moment_id in earlier_openings):
            saved_openings.setdefault(moment_id, entry_id)
    opening_entries = set(saved_openings.values())
    rows = [{"bulletin": False, "contribution": row,
             **({"retained_opening": True} if row.get("entry_id") in opening_entries else {})}
            for row in _visible_retained_flow(entries, admitted_moments, session_id, retained_openings=opening_entries)]
    rows.extend({"bulletin": True, "contribution": row} for row in admitted_moments
                if row.get("flow_bulletin") and not row["current"])
    return sorted(rows, key=lambda row: _flow_time(row["contribution"]), reverse=True)


def _highlight_spans(body, marks):
    if not isinstance(marks, list) or not 1 <= len(marks) <= 100:
        raise SessionError("invalid")
    indices = {0: 0}
    offset = 0
    for index, char in enumerate(body):
        codepoint = ord(char)
        if 0xD800 <= codepoint <= 0xDFFF:
            raise SessionError("invalid")
        offset += 2 if codepoint > 0xFFFF else 1
        indices[offset] = index + 1
    spans = []
    for mark in marks:
        if not isinstance(mark, dict):
            raise SessionError("invalid")
        start, length = mark.get("start_utf16"), mark.get("length_utf16")
        if (type(start) is not int or type(length) is not int or length <= 0
                or start not in indices or start + length not in indices):
            raise SessionError("invalid")
        spans.append((indices[start], indices[start + length]))
    return spans


def _highlighted_playback(body, playback, spans):
    fields = {}
    matched = False
    for key, value in playback.items():
        if not value.strip():
            continue
        start = body.find(value)
        end = start + len(value)
        marks = [(max(left, start) - start, min(right, end) - start)
                 for left, right in spans if start >= 0 and left < end and start < right]
        matched = matched or bool(marks)
        fields[key] = _render_highlighted_spans(value, marks)
    return fields if matched else {}


def _render_highlighted_spans(body, spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    fragments = []
    previous = 0
    for start, end in merged:
        fragments.extend((escape(body[previous:start]), "<b><u>", escape(body[start:end]), "</u></b>"))
        previous = end
    fragments.append(escape(body[previous:]))
    # The only generated tags are emphasis and line breaks. User markup stays literal.
    return "".join(fragments).replace("\n", "<br>")


def _unaccented_search_text(value: str) -> str:
    return value if value.isascii() else re.sub(r"[\u0300-\u036f]", "", normalize("NFD", value))


def local_search_key(value: str) -> str:
    return _unaccented_search_text(value).casefold()


def local_search_index(value: str) -> dict:
    unaccented = _unaccented_search_text(value)
    key = unaccented.casefold()
    splits = []
    if len(key) != len(unaccented):
        offset = 0
        for character in unaccented:
            part = character.casefold()
            length = len(part) + sum(ord(point) > 0xFFFF for point in part)
            if len(part) > 1:
                splits.extend(range(offset + 1, offset + length))
            offset += length
    return {"key": key, "splits": splits}


def local_highlighted_text(body, query):
    needle = local_search_key(query.strip())
    folded = local_search_key(body)
    if not needle or needle not in folded:
        return ""
    offsets = []
    for cluster in re.finditer(r".[\u0300-\u036f]*", body, re.DOTALL):
        offsets.extend([cluster.span()] * len(local_search_key(cluster[0])))
    spans = []
    start = folded.find(needle)
    while start >= 0:
        end = start + len(needle)
        if ((start == 0 or offsets[start - 1] != offsets[start])
                and (end == len(offsets) or offsets[end - 1] != offsets[end])):
            spans.append((offsets[start][0], offsets[end - 1][1]))
            start = folded.find(needle, end)
        else:
            start = folded.find(needle, start + 1)
    return _render_highlighted_spans(body, spans) if spans else ""


def demo_search_body(row):
    if row["text"]:
        return row["text"]
    playback = row.get("historical_playback", {})
    return " · ".join(value for value in (playback.get("title"), playback.get("artist"), playback.get("album")) if value)


def _canonical_casefold(value):
    return normalize("NFD", normalize("NFD", value).casefold())


def _demo_search_spans(body, needle):
    if body.isascii():
        return [match.span() for match in re.finditer(re.escape(needle), body.lower())]
    folded = _canonical_casefold(body)
    start = folded.find(needle)
    if start < 0:
        return []

    # Map whole source character boundaries so case folding cannot highlight
    # half of an expansion or ignore a combining accent at the end of a match.
    boundaries = {0: 0}
    source_start = folded_end = 0
    for source_end in range(1, len(body) + 1):
        if source_end < len(body) and combining(body[source_end]):
            continue
        cluster = body[source_start:source_end]
        folded_end += 1 if cluster.isascii() else len(_canonical_casefold(cluster))
        boundaries[folded_end] = source_end
        source_start = source_end

    spans = []
    while start >= 0:
        end = start + len(needle)
        if start in boundaries and end in boundaries:
            spans.append((boundaries[start], boundaries[end]))
            start = folded.find(needle, end)
        else:
            start = folded.find(needle, start + 1)
    return spans


def demo_search_matches(entries, query):
    needle = _canonical_casefold(query)
    if not needle:
        return []
    matches = []
    for row in entries:
        body = demo_search_body(row)
        spans = _demo_search_spans(body, needle)
        if spans:
            matches.append({**row, "highlighted_text": _render_highlighted_spans(body, spans),
                            "highlighted_playback": _highlighted_playback(body, row.get("historical_playback", {}), spans)})
    return matches


def search_page(response, session_id, query, *, now=None):
    if (not isinstance(response, dict) or response.get("session_id") != session_id
            or response.get("query") != query or not isinstance(response.get("revision"), str)
            or response.get("normalization") != "NFKC-casefold" or response.get("highlight_units") != "utf16"
            or not response["revision"] or type(response.get("complete")) is not bool):
        raise SessionError("invalid")
    matches = response.get("matches")
    if not isinstance(matches, list) or type(response.get("returned_count")) is not int or response["returned_count"] != len(matches):
        raise SessionError("invalid")
    history_page({**response, "session": {"session_id": session_id}, "entries": matches}, session_id=session_id, now=now)
    cursor = page_cursor(response.get("next_cursor"))
    if response["complete"] == bool(cursor):
        raise SessionError("invalid")
    total = response.get("total_count")
    if total is not None and (type(total) is not int or total < len(matches) or not response["complete"]):
        raise SessionError("invalid")
    result = deepcopy(response)
    result["matches"] = presented_history({"entries": matches})["entries"]
    for row in result["matches"]:
        body = text(row.get("text"))
        spans = _highlight_spans(body, row.get("highlights"))
        row["highlighted_text"] = _render_highlighted_spans(body, spans)
        row["highlighted_playback"] = _highlighted_playback(body, row.get("historical_playback", {}), spans)
    return result


def opened_entry(response, session_id, entry_id, *, now=None):
    if (not isinstance(response, dict) or response.get("navigation_only") is not True
            or type(response.get("read_only")) is not bool):
        raise SessionError("invalid")
    entry = response.get("entry")
    if not isinstance(entry, dict) or entry.get("entry_id") != identifier(entry_id):
        raise SessionError("invalid")
    history_page({**response, "revision": response.get("session", {}).get("revision"), "entries": [entry]}, session_id=session_id, now=now)
    return response


def _dialogue_deadline(raw, card, now):
    source = timestamp(card["source_expires_at"])
    display = timestamp(card["display_expires_at"])
    if card["current"]:
        return min(display, source) if source is not None else display
    # The Flow grant can outlive the headline. Core admits selected public
    # credits while the original qualified source still exists.
    if (source is not None and now < source and raw.get("type") in ("artist", "track", "album", "genre")
            and card["source_provider"] in ("MusicBrainz", "Wikidata") and card["source_license"] == "CC0-1.0"
            and card["source_links"] and urlsplit(card["source_links"][0]).hostname in (
                "musicbrainz.org", "wikidata.org", "www.wikidata.org")):
        return source
    return None


def moment_speaker_replay(grants, session_id, moment_id, body, now, *, requested=False):
    if not isinstance(grants, dict) or type(grants.get("schema_version")) is not int or grants["schema_version"] != 1:
        return None
    descriptors = grants.get("moments")
    if not isinstance(descriptors, list) or len(descriptors) > 64:
        return None
    reference = {"session_id": session_id, "moment_id": moment_id}
    matches = [item for item in descriptors if isinstance(item, dict) and item.get("reference") == reference]
    if len(matches) != 1:
        return None
    descriptor, = matches
    deadline = timestamp(descriptor.get("expires_at"))
    source_deadline = descriptor.get("source_expires_at")
    revision = text(descriptor.get("presentation_revision"), 128)
    text_revision = text(descriptor.get("text_revision"), 128)
    processors = descriptor.get("processors")
    segments = descriptor.get("segments")
    if (type(descriptor.get("schema_version")) is not int or descriptor["schema_version"] != 1
            or descriptor.get("source_kind") != "published_dj_moment" or descriptor.get("source_id") != moment_id
            or descriptor.get("session_id") != session_id or descriptor.get("state") != "available"
            or descriptor.get("manual_allowed") is not True or descriptor.get("cache_policy") != "private,no-store"
            or (descriptor.get("user_requested") is True) != requested
            or descriptor.get("processor_qualification_required") is not True
            or not isinstance(processors, list) or "ha_configured" not in processors
            or descriptor.get("locale") not in ("en", "nl", "de", "fr", "es")
            or not text_revision or not revision
            or deadline is None or now >= deadline
            or (source_deadline is not None and (timestamp(source_deadline) or 0) < deadline)
            or not text(body, 4000) or not isinstance(segments, list) or not 1 <= len(segments) <= 8):
        return None
    if any(not isinstance(segment, dict) or type(segment.get("ordinal")) is not int or segment["ordinal"] != ordinal
           or segment.get("speaker_role") != "dj" or not text(segment.get("text"), 1200)
           for ordinal, segment in enumerate(segments, 1)):
        return None
    if "".join(segment["text"] for segment in segments) != body:
        return None
    fingerprint = sha256(body.encode("utf-8", errors="surrogatepass")).hexdigest()
    return {"deadline": deadline, "revision": revision, "text_revision": text_revision, "fingerprint": fingerprint}


def live_presentations(session, *, now=None, requested=None):
    now = datetime.now(UTC).timestamp() if now is None else now
    result = []
    for card, raw in live_moment_projections(
        session, now=now, requested=requested,
        spotify_attribution_available=files("djconnect_pi.qml").joinpath("spotify-attribution.png").is_file(),
    ):
        card["moment_type"] = text(raw.get("type"), 64)
        metadata = raw.get("generation_metadata")
        if (card["moment_type"] == "session" and isinstance(metadata, dict)
                and metadata.get("purpose") == "session_opening"
                and raw.get("source_references") == ["session_direction"]
                and metadata.get("context_source") == "session_direction" and metadata.get("validated") == "true"):
            card["session_opening"] = True
        try:
            card["display_sources"] = sources(raw, include_titles=True)
            if "spotify_source_url" not in card:
                card["spotify_source_url"] = spotify_source({**raw, "requires_spotify_attribution": card["requires_spotify_attribution"]})
        except SessionError:
            continue
        if timestamp(raw.get("created_at")) is not None:
            card["occurred_at"] = raw["created_at"]
        if settings_confirmation(raw):
            card["settings_confirmation"] = True
        if raw.get("type") == "dj_bulletin":
            bulletin = bulletin_display(raw, card, card["source_expires_at"])
            if not bulletin:
                continue
            card.update(bulletin)
        if raw.get("type") == "music_origin":
            origin = music_origin_moment(raw)
            if not origin:
                continue
            card["music_origin_display"] = origin
        if impression := live_impression_moment(raw):
            card["live_impression_display"] = impression
        if requested is None and (replay := moment_speaker_replay(session["broadcast"].get("session_speech"),
                                                                 session["session_id"], card["moment_id"], card["body"], now)):
            card["speaker_replay"] = replay
        card["dialogue_deadline"] = _dialogue_deadline(raw, card, now)
        if requested is not None and (card.get("music_origin_display") or card.get("live_impression_display")):
            card["dialogue_deadline"] = timestamp(card["display_expires_at"])
        result.append(card)
    return result


def _bulletin_sources(references, private_headlines):
    """Project admitted producer references in order, with one link per destination."""
    by_url = {}
    for source in references:
        url = safe_link(source["url"])
        provider, title, license = source["provider"], source["title"], source["license"]
        headline = f"{provider}: {title}"
        credit = () if license in PRIVATE_BULLETIN_FEED_TAGS else (license,)
        by_url.setdefault(url, {
            "url": url,
            "label": headline if private_headlines else " · ".join((provider, *credit)),
            "accessible_label": headline if private_headlines else " · ".join((provider, title, *credit)),
            "published_at": source["published_at"],
        })
    return list(by_url.values())


def bulletin_display(raw, card, source_expires_at):
    metadata = raw.get("generation_metadata")
    intent = raw.get("knowledge_intent")
    presentation = raw.get("presentation_intent")
    visibility = raw.get("visibility")
    channels = ["owner"] if visibility == "owner_only" else ["broadcast", "owner", "shared"]
    references = raw.get("sources")
    valid = (
        visibility in ("owner_only", "session_shared")
        and isinstance(presentation, dict) and presentation.get("visibility") == visibility
        and presentation.get("delivery_channels") == raw.get("delivery_channels") == channels
        and isinstance(metadata, dict) and metadata.get("bulletin_schema") == "1"
        and metadata.get("context_source") == "fixed_rss_metadata_v1"
        and isinstance(intent, dict) and intent.get("type") == "dj_bulletin"
        and raw.get("source_references") == ["fixed_rss_metadata_v1"]
        and raw.get("artwork") is None and raw.get("source_attribution") is None
        and raw.get("settings_confirmation") is None and raw.get("actions") == []
        and timestamp(raw.get("created_at")) is not None and 0 < len(card["body"]) <= 1200
        and not card["requires_spotify_attribution"] and timestamp(source_expires_at) is not None
        and isinstance(references, list) and 2 <= len(references) <= 16
        and all(isinstance(source, dict)
                and all(isinstance(source.get(key), str) and source[key].strip()
                        and len(source[key].encode(errors="surrogatepass")) <= 4096 for key in ("provider", "license", "title"))
                and safe_link(source.get("url")) and timestamp(source.get("published_at")) is not None
                for source in references)
    )
    if not valid:
        return {}
    private_headlines = (
        visibility == "owner_only" and len(references) == 2
        and all(source["license"] in PRIVATE_BULLETIN_FEED_TAGS for source in references)
        and card["body"] == "\n\n".join(f"{source['provider']}: {source['title']}" for source in references)
    )
    return {"flow_bulletin": True, "occurred_at": raw["created_at"],
            "bulletin_sources": _bulletin_sources(references, private_headlines),
            "private_bulletin_headlines": private_headlines}


def spotify_source(subject):
    if subject.get("requires_spotify_attribution") is not True:
        return ""
    playback = subject.get("playback") or {}
    if not isinstance(playback, dict):
        raise SessionError("invalid")
    candidates = [playback.get("source_url")] + [url for row in sources(subject) for url in row["links"]]
    for candidate in candidates:
        value = safe_link(candidate)
        if value and urlsplit(value).hostname == "open.spotify.com":
            return value
    raise SessionError("invalid")


def accepted_question(response, binding, request):
    """Validate acceptance only; never turn transient media/actions into retained rights."""
    conversation = response.get("conversation")
    session_id = request["session_id"]
    expected = {} if session_id is None else {"session_id": session_id}
    selected = request.get("selected") or {}
    if selected:
        key = "entry_id" if selected["kind"] == "selected_entry" else "moment_id"
        expected[selected["kind"]] = {"session_id": selected["session_id"], key: selected[key]}
    if (response.get("success") is not True or response.get("owner_profile_id") != binding.resolved_profile_id
            or response.get("client_message_id") != request["client_message_id"]
            or not isinstance(conversation, dict) or type(conversation.get("schema_version")) is not int
            or conversation["schema_version"] != 1 or conversation.get("input_type") != "text"
            or conversation.get("context") != expected):
        raise SessionError("uncertain")
    try:
        identifier(conversation.get("turn_id"))
    except SessionError:
        raise SessionError("uncertain") from None
    entries = conversation.get("entry_ids")
    if not isinstance(entries, list) or len(entries) > 2 or len(set(map(str, entries))) != len(entries):
        raise SessionError("uncertain")
    try:
        for entry in entries:
            identifier(entry)
    except SessionError:
        raise SessionError("uncertain") from None
    return conversation


def conversation_entries(page):
    rows = []
    for row in page["entries"]:
        if row["kind"] not in {"conversation_user", "conversation_dj"} or row.get("state") == "source_withdrawn":
            continue
        expected_role = "user" if row["kind"] == "conversation_user" else "assistant"
        if (row.get("role") != expected_role or not isinstance(row.get("text"), str)
                or len(row["text"]) > 32768 or row.get("input_type") not in {"text", "voice"}):
            raise SessionError("invalid")
        identifier(row.get("turn_id"))
        rows.append(row)
    return presented_history({"entries": rows})["entries"]


def confirmed_question_entry(rows, receipt, *, role="assistant"):
    """Exact typed history readback, never a text match or optimistic receipt bubble."""
    ids = set(receipt.get("entry_ids", []))
    matches = [row for row in rows if row["entry_id"] in ids]
    if (len(ids) != 2 or len(matches) != 2 or {row["role"] for row in matches} != {"user", "assistant"}
            or not all(row["session_id"] == receipt["session_id"]
                and row.get("client_message_id") == receipt["client_message_id"]
                and row["turn_id"] == receipt["turn_id"] and row["input_type"] == "text"
                and row["text"].strip() for row in matches)):
        return ""
    return next((row["entry_id"] for row in matches if row["role"] == role), "")
