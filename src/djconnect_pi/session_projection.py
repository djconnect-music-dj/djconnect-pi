"""Closed, ephemeral Session projections. Historical rows never become live grants."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from itertools import pairwise
from urllib.parse import urlsplit

from .music_origin import music_origin
from .session_transport import SessionError, identifier, moment_insight_reference

HISTORY_KINDS = {"playback_observed", "dj_moment", "conversation_user", "conversation_dj", "dj_publication", "dj_silence"}
NATIVE_FLOW_TYPES = ("track", "artist", "album", "genre", "session", "transition",
                     "dj_bulletin", "music_origin", "live_impression")
SPOTIFY_ALBUM_URL = re.compile(r"https://open\.spotify\.com/album/[A-Za-z0-9]{22}")
SPOTIFY_METADATA_LICENSE = "Spotify metadata display"
ARCHIVE_BASES = {
    "cc0_normalized_fields_v1", "runtime_authored_direction_v1", "runtime_accepted_settings_v1",
    "owner_metadata_narration_v1", "public_artist_narration_v1", "public_music_origin_v1", "public_live_impression_v1",
}


def _parse_timestamp(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Timestamp has no timezone")
    return result.timestamp()


# Cache only short, valid, timezone-aware values. Expiry checks still compare
# the numeric deadline against the current clock on every read.
_cached_timestamp = lru_cache(maxsize=256)(_parse_timestamp)


def timestamp(value):
    try:
        if type(value) is str and len(value) <= 64:
            return _cached_timestamp(value)
        return _parse_timestamp(value)
    except (AttributeError, ValueError, TypeError):
        return None


def safe_link(value):
    if not isinstance(value, str) or len(value) > 4096 or any(c.isspace() or ord(c) < 32 for c in value):
        return ""
    try:
        url = urlsplit(value)
        return value if url.scheme == "https" and url.hostname and not url.username and not url.password else ""
    except ValueError:
        return ""


_TRACK_INSIGHT_LEGACY_UNAVAILABLE = frozenset({
    ("No qualified musical analysis is available for this recording. Playback metadata is shown separately; "
     "no audio was measured."),
    ("Er is geen gekwalificeerde muzikale analyse voor deze opname beschikbaar. Playbackmetadata staat apart; "
     "de audio is niet gemeten."),
    ("Für diese Aufnahme ist keine qualifizierte musikalische Analyse verfügbar. Wiedergabemetadaten stehen separat; "
     "das Audio wurde nicht gemessen."),
    ("Aucune analyse musicale qualifiée n’est disponible pour cet enregistrement. Les métadonnées de lecture "
     "sont séparées ; l’audio n’a pas été mesuré."),
    ("No hay un análisis musical cualificado para esta grabación. Los metadatos de reproducción se muestran aparte; "
     "no se ha medido el audio."),
})


def track_insight_summary_key(summary: str, basis: object, verified_credit: object) -> str:
    if summary in _TRACK_INSIGHT_LEGACY_UNAVAILABLE and (basis == "unmeasured_metadata_only_v1" or not verified_credit):
        return "track_insight_analysis_unavailable"
    return ""


def track_insight_verified_credit(analysis: dict[str, object]) -> dict[str, str]:
    if analysis.get("basis") != "qualified_credit_and_interpretation_v1" or analysis.get("measured_audio") is not False:
        return {}
    context = analysis.get("verified_context")
    source = analysis.get("source_attribution")
    if not isinstance(context, str) or not isinstance(source, dict) or source.get("license") != "CC0-1.0":
        return {}
    context = context.strip()
    if not 1 <= len(context) <= 16_384 or (context[0], context[-1]) in {("{", "}"), ("[", "]")}:
        return {}
    provider = source.get("provider")
    url = safe_link(source.get("url"))
    if not isinstance(provider, str) or not 1 <= len(provider.strip()) <= 128 or not url:
        return {}
    return {"context": context, "provider": provider.strip(), "url": url, "license": "CC0-1.0"}


def text(value, maximum=32768):
    return value if isinstance(value, str) and len(value) <= maximum else ""


def requested_moment_provenance(value):
    if (not isinstance(value, dict) or type(value.get("contract_version")) is not int
            or value["contract_version"] != 1):
        return None
    members = tuple(text(value.get(key), 512) for key in ("operation_id", "type_id", "subject_ref"))
    return members if all(members) else None


def requested_moment_fingerprint(provenance):
    return sha256(json.dumps(provenance, separators=(",", ":")).encode()).hexdigest()


def settings_confirmation(moment):
    confirmation = moment.get("settings_confirmation")
    if (moment.get("type") != "session" or not isinstance(confirmation, dict)
            or type(confirmation.get("schema_version")) is not int or confirmation["schema_version"] != 1):
        return False
    confirmation_id = text(confirmation.get("confirmation_id"), 41)
    fields = confirmation.get("changed_fields")
    accepted = timestamp(confirmation.get("accepted_at"))
    if (not re.fullmatch(r"settings-[a-f0-9]{32}", confirmation_id)
            or moment.get("moment_id") != "moment-" + confirmation_id.removeprefix("settings-")
            or not isinstance(fields, list) or not 1 <= len(fields) <= 3
            or any(field not in ("mood", "persona", "presence") for field in fields)
            or len(set(fields)) != len(fields)
            or accepted is None or timestamp(moment.get("created_at")) != accepted):
        return False
    presentation = moment.get("presentation_intent")
    knowledge = moment.get("knowledge_intent")
    metadata = moment.get("generation_metadata")
    return (moment.get("visibility") == "owner_only" and moment.get("delivery_channels") == ["owner"]
            and isinstance(presentation, dict) and presentation.get("visibility") == "owner_only"
            and presentation.get("delivery_channels") == ["owner"]
            and moment.get("source_references") == ["accepted_settings"] and moment.get("source_attribution") is None
            and isinstance(knowledge, dict) and knowledge.get("type") == "session_direction"
            and isinstance(metadata, dict) and metadata.get("purpose") == "accepted_settings_change"
            and metadata.get("validated") == "true" and moment.get("artwork") is None and moment.get("actions") == [])


def _matches_current_playback(moment, snapshot):
    if "playback" not in snapshot and "playback_item_id" not in moment:
        return True  # Older snapshots provide the server's native admission only.
    playback = snapshot.get("playback")
    if not isinstance(playback, dict) or playback.get("state") != "playing":
        return False
    item_id = text(playback.get("item_id"), 512)
    return bool(item_id) and moment.get("playback_item_id") == item_id


def music_announcement_track_url(subject):
    metadata = subject.get("music_announcement")
    if (not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int
            or metadata["schema_version"] != 1 or metadata.get("automatic_deadline_seconds") != 12):
        return ""
    media_uri = text(metadata.get("media_uri"), 36)
    album_uri = metadata.get("album_uri")
    occurrence = text(metadata.get("occurrence_id"), 128)
    realization = metadata.get("realization")
    if (not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", media_uri)
            or (album_uri not in (None, "") and not re.fullmatch(r"spotify:album:[A-Za-z0-9]{22}", text(album_uri, 36)))
            or not occurrence or len(occurrence.encode(errors="surrogatepass")) > 128
            or realization not in ("generated", "degraded")
            or any(not text(metadata.get(key), 2000).strip()
                   or len(metadata[key].encode(errors="surrogatepass")) > 2000 for key in ("title", "artist"))):
        return ""
    source_url = "https://open.spotify.com/track/" + media_uri.removeprefix("spotify:track:")
    generation = subject.get("generation_metadata")
    if (not isinstance(generation, dict) or generation.get("context_source") != "track_start_announcement"
            or generation.get("occurrence_id") != occurrence or generation.get("realization") != realization
            or subject.get("source_attribution") != {"provider": "Spotify", "license": "Spotify-Policy", "url": source_url}):
        return ""
    return source_url


def _music_announcement_source(moment, playback):
    if not isinstance(playback, dict) or playback.get("state") != "playing":
        return ""
    source_url = music_announcement_track_url(moment)
    if not source_url:
        return ""
    # Core exposes a recording URI on the announcement and its digest on both
    # the playback observation and the bound Moment.
    item_id = sha256(moment["music_announcement"]["media_uri"].encode("ascii")).hexdigest()[:24]
    knowledge = moment.get("knowledge_intent")
    if (playback.get("item_id") != item_id or moment.get("playback_item_id") != item_id
            or playback.get("source_url") != source_url or timestamp(moment.get("created_at")) is None
            or not text(moment.get("content"), 4000) or moment.get("actions") != [] or moment.get("artwork") is not None
            or moment.get("source_references") != ["spotify_playback_status"]
            or not isinstance(knowledge, dict) or knowledge.get("type") != "track_context"):
        return ""
    return source_url


def moment_insight_palette(visual):
    if (not isinstance(visual, dict) or visual.get("basis") != "decorative_unmeasured_v1"
            or visual.get("audio_reactive") is not False):
        return []
    colors = visual.get("palette")
    if (not isinstance(colors, list) or len(colors) != 3
            or not all(isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color) for color in colors)):
        return []
    return colors.copy()


def active_session(response):
    if not isinstance(response, dict) or response.get("success") is not True:
        raise SessionError("invalid")
    if "session" not in response:
        raise SessionError("invalid")
    session = response["session"]
    if session is None:
        return {}
    if not isinstance(session, dict):
        raise SessionError("invalid")
    session_id = identifier(session.get("session_id"))
    if not isinstance(session.get("runtime_state"), str) or session.get("runtime_state") not in {"opening", "active", "ending", "ended", "interrupted"}:
        raise SessionError("invalid")
    broadcast = session.get("broadcast")
    if not isinstance(broadcast, dict) or not isinstance(broadcast.get("session"), dict) or broadcast["session"].get("session_id") != session_id:
        raise SessionError("invalid")
    if session["runtime_state"] in {"ended", "interrupted"}:
        return {}
    return session


def session_persona_observation(session, *, demo=False):
    unavailable = {"persona": "", "revision": -1}
    if session.get("runtime_state") != "active" or not session.get("session_id"):
        return unavailable
    allowed = ("home_dj", "radio_dj", "club_dj", "festival_dj")
    if demo:
        value = session.get("dj_persona")
        return {**unavailable, "persona": value} if value in allowed else unavailable
    broadcast = session.get("broadcast")
    nested = broadcast.get("session") if isinstance(broadcast, dict) else None
    candidates = {}
    for row in (session, nested):
        if not isinstance(row, dict) or row.get("session_id") != session["session_id"]:
            continue
        value, revision = row.get("dj_persona"), row.get("persona_revision")
        if type(revision) is int and 0 <= revision < 2**53:
            at_revision = candidates.setdefault(revision, set())
            if value in allowed:
                at_revision.add(value)
    if not candidates:
        return unavailable
    revision = max(candidates)
    latest = candidates[revision]
    return {"persona": next(iter(latest)) if len(latest) == 1 else "", "revision": revision}


def session_current_idle(session, *, now=None, withdrawn=False):
    """The compact listening header when no automatic contribution can be shown."""
    if not session or session.get("runtime_state") != "active":
        return False
    snapshot = session.get("broadcast")
    if not isinstance(snapshot, dict):
        return False
    runtime = snapshot.get("session")
    authority = snapshot.get("native_delivery")
    session_id = session.get("session_id")
    if (not text(session_id, 256) or not isinstance(runtime, dict)
            or runtime.get("session_id") != session_id or runtime.get("runtime_state") != "active"
            or not isinstance(authority, dict) or type(authority.get("schema_version")) is not int
            or authority["schema_version"] != 1 or authority.get("session_id") != session_id
            or authority.get("revocation_scope") != "session"
            or not text(authority.get("revision"), 256).strip()
            or authority.get("current_silence_moment_id", False) is not None):
        return False
    current_id = authority.get("current_moment_id", False)
    if current_id is None:
        return True
    if not text(current_id, 512):
        return False
    if withdrawn:
        return True
    moments = snapshot.get("dj_moments")
    if not isinstance(moments, list) or len(moments) > 512:
        return False
    matches = [moment for moment in moments if isinstance(moment, dict) and moment.get("moment_id") == current_id]
    if len(matches) != 1 or matches[0].get("session_id") != session_id:
        return False
    if matches[0].get("user_requested") is not None:
        return True
    admissions = authority.get("admissions")
    if not isinstance(admissions, list) or len(admissions) > 512:
        return False
    grants = [grant for grant in admissions if isinstance(grant, dict) and grant.get("moment_id") == current_id]
    if len(grants) != 1:
        return False
    grant = grants[0]
    if (grant.get("qualification") != "qualified" or type(grant.get("current_display_allowed")) is not bool
            or "source_expires_at" not in grant):
        return False
    display_deadline = timestamp(grant.get("display_expires_at"))
    source_deadline = timestamp(grant["source_expires_at"])
    if display_deadline is None or (grant["source_expires_at"] is not None and source_deadline is None):
        return False
    now = datetime.now(UTC).timestamp() if now is None else now
    return (not grant["current_display_allowed"] or display_deadline <= now
            or (source_deadline is not None and source_deadline <= now))


def session_playback(session):
    """Only the current Runtime's renderer-safe observation, never global/history data."""
    if not session or session.get("runtime_state") != "active":
        return {}
    snapshot = session.get("broadcast")
    if (not isinstance(snapshot, dict) or not isinstance(snapshot.get("session"), dict)
            or snapshot["session"].get("session_id") != session.get("session_id")):
        return {}
    playback = snapshot.get("playback")
    if not isinstance(playback, dict) or playback.get("state") not in ("playing", "paused"):
        return {}
    if not text(playback.get("item_id"), 256) or timestamp(playback.get("updated_at")) is None:
        return {}
    source = playback.get("source_url")
    # Released Core emits either no source or one canonical Spotify track URL.
    if source is not None and not isinstance(source, str):
        return {}
    source = source or ""
    if source:
        parts = urlsplit(safe_link(source))
        track = parts.path.removeprefix("/track/")
        if (parts.hostname != "open.spotify.com" or parts.netloc != "open.spotify.com"
                or parts.query or parts.fragment or not parts.path.startswith("/track/")
                or len(track) != 22 or not track.isascii() or not track.isalnum()):
            return {}
    result = {key: text(playback.get(key), 256) for key in ("title", "artist", "album", "target_name")}
    if not any(result[key].strip() for key in ("title", "artist", "album")):
        return {}
    result.update(state=playback["state"], item_id=playback["item_id"], source_url=source,
                  requires_spotify_attribution=bool(source))
    duration, position = playback.get("duration_ms"), playback.get("position_ms")
    if type(duration) is int and 0 < duration <= 2**31 - 1 and type(position) is int and position >= 0:
        current = min(position, duration)
        result.update(progress=current / duration, position_ms=current, duration_ms=duration,
                      time_label=f"{current // 60000}:{current // 1000 % 60:02d} / {duration // 60000}:{duration // 1000 % 60:02d}")
    return result


def volume_observation(status, backend):
    """Validate a writable output and its observed volume, including zero."""
    caps = status.get("music_backend_capabilities")
    playback = status.get("playback")
    device = playback.get("device") if isinstance(playback, dict) else None
    if (not isinstance(caps, dict) or caps.get("supports_volume") is not True
            or not isinstance(device, dict)):
        raise SessionError("unavailable")
    output = device.get("id")
    if (not isinstance(output, str) or not 1 <= len(output) <= 512 or output != output.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in output)):
        raise SessionError("unavailable")
    if backend == "spotify_direct":
        if (device.get("supports_volume") is not True or device.get("is_restricted") is not False
                or device.get("active") is not True):
            raise SessionError("unavailable")
    elif backend != "music_assistant" or device.get("entity_id", output) != output:
        raise SessionError("unavailable")
    values = [value for value in (playback.get("volume_percent"), playback.get("volume"),
                                 device.get("volume_percent")) if value is not None]
    if (not values or any(type(value) is not int or not 0 <= value <= 100 for value in values)
            or any(value != values[0] for value in values)):
        raise SessionError("unavailable")
    name = device.get("name")
    return {"output_id": output, "percent": values[0],
            "output_name": name if isinstance(name, str) and len(name) <= 256 else ""}


def _unique_live_rows(rows, moment_ids):
    indexed = {}
    for row in rows:
        moment_id = row.get("moment_id") if isinstance(row, dict) else None
        if isinstance(moment_id, str) and moment_id in moment_ids:
            # A second row makes the reference ambiguous, even if both rows agree.
            indexed[moment_id] = None if moment_id in indexed else row
    return indexed


def live_moments(session, now=None, *, spotify_attribution_available=False, requested=None):
    return [card for card, _ in live_moment_projections(
        session, now, spotify_attribution_available=spotify_attribution_available, requested=requested,
    )]


def live_moment_projections(session, now=None, *, spotify_attribution_available=False, requested=None):
    """Return each display card with its uniquely matched original row."""
    now = datetime.now(UTC).timestamp() if now is None else now
    if not session or session.get("runtime_state") != "active":
        return []
    session_id = session["session_id"]
    snapshot = session.get("broadcast", {})
    authority = snapshot.get("native_delivery")
    if not isinstance(authority, dict) or authority.get("schema_version") != 1 or authority.get("session_id") != session_id or authority.get("revocation_scope") != "session" or not authority.get("revision"):
        return []
    current_id = authority.get("current_moment_id")
    if current_id is not None and not isinstance(current_id, str):
        return []
    if not isinstance(authority.get("revision"), str) or type(authority.get("schema_version")) is not int:
        return []
    if not isinstance(snapshot.get("dj_moments"), list) or len(snapshot["dj_moments"]) > 512:
        return []
    if not isinstance(authority.get("admissions"), list) or len(authority["admissions"]) > 512:
        return []
    flow_object = snapshot.get("session_flow")
    if not isinstance(flow_object, dict) or not isinstance(flow_object.get("items"), list):
        return []
    # The original server order is preserved. No sorting or locally invented Flow.
    flow = flow_object["items"]
    flow_ids = {item["moment_id"] for item in flow if isinstance(item, dict) and item.get("item_type") == "dj_moment"
                and isinstance(item.get("moment_id"), str)}
    admitted_flow = authority.get("active_flow_moment_ids", [])
    if not isinstance(admitted_flow, list) or len(admitted_flow) > 512 or any(not isinstance(value, str) for value in admitted_flow):
        return []
    ids = dict.fromkeys(value for value in admitted_flow if value in flow_ids)
    if current_id:
        ids.setdefault(current_id, None)
    if requested is not None:
        requested_id = requested[0]
        ids = {requested_id: None} if isinstance(requested_id, str) and requested_id in ids else {}
    if not ids:
        return []
    admissions = _unique_live_rows(authority["admissions"], ids)
    moments = _unique_live_rows(snapshot["dj_moments"], ids)
    admitted_flow_ids = set(admitted_flow)
    result = []
    for moment_id in ids:
        grant, moment = admissions.get(moment_id), moments.get(moment_id)
        if grant is None or moment is None:
            continue
        if type(grant.get("requires_spotify_attribution", False)) is not bool:
            continue
        if grant.get("qualification") != "qualified" or grant.get("executable_actions") != []:
            continue
        # Explicit requests belong to the request card and retained owner history.
        # A malformed non-null marker still prevents automatic resurfacing.
        marker = moment.get("user_requested")
        if moment.get("session_id") != session_id or not text(moment.get("content")):
            continue
        if requested is None and marker is not None:
            continue
        if requested is not None and requested_moment_fingerprint(requested_moment_provenance(marker)) != requested[1]:
            continue
        intent = moment.get("presentation_intent")
        if not isinstance(intent, dict) or not isinstance(intent.get("visibility"), str) or intent.get("visibility") not in {"owner_only", "session_shared", "public_broadcast"}:
            continue
        if requested is not None and (moment.get("visibility") != "owner_only"
                or intent.get("visibility") != "owner_only" or grant.get("current_display_allowed") is not False):
            continue
        if "source_expires_at" not in grant or "display_expires_at" not in grant:
            continue
        source_expiry = timestamp(grant.get("source_expires_at"))
        display_expiry = timestamp(grant.get("display_expires_at"))
        if grant.get("source_expires_at") is not None and (source_expiry is None or now >= source_expiry):
            continue
        references = moment.get("source_references")
        claims_confirmation = (moment.get("settings_confirmation") is not None
                               or (isinstance(references, list) and "accepted_settings" in references))
        if claims_confirmation and (not settings_confirmation(moment) or grant.get("requires_spotify_attribution") is True
                                    or grant["source_expires_at"] is not None or display_expiry is None or now >= display_expiry):
            continue
        announcement_url = ""
        if moment.get("type") == "music_announcement":
            announcement_url = _music_announcement_source(moment, snapshot.get("playback"))
            if (not announcement_url or claims_confirmation or source_expiry is None
                    or grant.get("requires_spotify_attribution") is not True):
                continue
        current = (moment_id == current_id and authority.get("current_silence_moment_id") is None
                   and (bool(announcement_url) or claims_confirmation or _matches_current_playback(moment, snapshot)))
        if current:
            current_allowed = grant.get("current_display_allowed")
            if type(current_allowed) is not bool or display_expiry is None:
                continue
            current = current_allowed and now < display_expiry
            if not current and moment.get("type") not in NATIVE_FLOW_TYPES:
                continue
        if not current and (moment_id not in flow_ids or moment_id not in admitted_flow_ids
                            or grant.get("active_flow_display_allowed") is not True):
            continue
        attribution = moment.get("source_attribution") or {}
        if not isinstance(attribution, dict):
            continue
        links = [safe_link(attribution.get(key)) for key in ("url", "url_previous") if attribution.get(key)]
        if any(not value for value in links):
            continue
        requires_spotify = grant.get("requires_spotify_attribution") is True
        has_spotify_link = any(urlsplit(value).hostname == "open.spotify.com" for value in links)
        spotify_album_url = ""
        if moment.get("type") == "album" and (requires_spotify or has_spotify_link
                                             or attribution.get("provider") == "Spotify"
                                             or attribution.get("license") == SPOTIFY_METADATA_LICENSE):
            spotify_album_url = safe_link(attribution.get("url"))
            if (not requires_spotify or attribution.get("provider") != "Spotify"
                    or attribution.get("license") != SPOTIFY_METADATA_LICENSE or source_expiry is None
                    or not SPOTIFY_ALBUM_URL.fullmatch(spotify_album_url)):
                continue
        if requires_spotify and (not spotify_attribution_available or not current or not has_spotify_link):
            continue
        card = {"moment_id": moment_id, "title": text(moment.get("title"), 512),
            "body": moment["content"], "current": current, "source_links": links,
            "source_provider": text(attribution.get("provider"), 128),
            "source_license": text(attribution.get("license"), 256),
            "requires_spotify_attribution": requires_spotify,
            "display_expires_at": grant.get("display_expires_at"),
            "source_expires_at": grant.get("source_expires_at")}
        if announcement_url or spotify_album_url:
            card["spotify_source_url"] = announcement_url or spotify_album_url
        if current and source_expiry is not None and moment.get("type") == "track":
            navigation = _moment_insight_navigation(moment, grant, now, source_expiry)
            if navigation:
                card["insight_navigation"] = navigation
        if current:
            result.insert(0, (card, moment))
        else:
            result.append((card, moment))
    return result


def _moment_insight_navigation(moment, grant, now, source_expiry):
    actions = grant.get("navigation_actions")
    published = timestamp(moment.get("created_at"))
    if not isinstance(actions, list) or len(actions) != 1 or published is None:
        return {}
    deadline = min(published + 600, source_expiry)
    if deadline <= now:
        return {}
    offer = actions[0]
    if not isinstance(offer, dict):
        return {}
    session_id, moment_id = moment["session_id"], moment["moment_id"]
    action_id = "insight-" + moment_id
    reference = {"schema_version": 1, "session_id": session_id, "moment_id": moment_id, "action_id": action_id}
    incoming = offer.get("reference")
    if (type(offer.get("schema_version")) is not int or offer["schema_version"] != 1
            or offer.get("kind") != "navigation" or offer.get("target") != "track_insight"
            or offer.get("required_capability") != "moment_track_insight_navigation_v1"
            or offer.get("action_id") != action_id or not text(offer.get("label"), 256).strip()
            or not moment_insight_reference(incoming) or incoming != reference):
        return {}
    return {"reference": reference, "expires_at": deadline}


def history_page(response, *, session_id=None, now=None):
    now = datetime.now(UTC).timestamp() if now is None else now
    if not isinstance(response, dict) or response.get("success") is not True or response.get("schema_version") != 2 or response.get("history_contract_version") != 2:
        raise SessionError("invalid")
    if session_id is None:
        sessions = response.get("sessions")
        if not isinstance(sessions, list) or len(sessions) > 50:
            raise SessionError("invalid")
        days = response.get("retention_days")
        if sessions and (type(days) is not int or not 1 <= days <= 90):
            raise SessionError("invalid")
        ids = set()
        projected = []
        for header in sessions:
            if not isinstance(header, dict):
                raise SessionError("invalid")
            revision = header.get("revision")
            # List headers carry SQL metadata, not the opaque detail/CAS token.
            # Preserve its original type; never manufacture a detail revision.
            if not ((type(revision) is int and revision >= 0)
                    or (isinstance(revision, str) and revision)):
                raise SessionError("invalid")
            value = identifier(header.get("session_id"))
            if value in ids:
                raise SessionError("invalid")
            ids.add(value)
            status = header.get("lifecycle_status")
            if status not in {"OPENING", "ACTIVE", "ENDED", "INTERRUPTED"}:
                raise SessionError("invalid")
            stamp = header.get("ended_at") or header.get("interrupted_at") or header.get("created_at")
            started = timestamp(stamp)
            if started is None:
                raise SessionError("invalid")
            # Core public_session has no wire expiry; reproduce its released
            # session_retained rule using only the explicit response policy.
            deadline = started + days * 86400 if status in {"ENDED", "INTERRUPTED"} else None
            if deadline is not None and deadline <= now:
                raise SessionError("unavailable")
            projected.append({**header, "_history_deadline": deadline})
        return {**response, "sessions": projected}
    header = response.get("session")
    if not isinstance(header, dict) or header.get("session_id") != session_id:
        raise SessionError("invalid")
    if not isinstance(response.get("revision"), str) or not response["revision"]:
        raise SessionError("invalid")
    # Cursors are opaque, but malformed values must never become navigation state.
    cursor = response.get("next_cursor")
    if cursor is not None and (not isinstance(cursor, str) or not cursor or len(cursor) > 8192 or any(ord(c) < 32 for c in cursor)):
        raise SessionError("invalid")
    entries = response.get("entries")
    if not isinstance(entries, list) or len(entries) > 50:
        raise SessionError("invalid")
    seen = set()
    for row in entries:
        if not isinstance(row, dict):
            raise SessionError("invalid")
        entry_id = identifier(row.get("entry_id"))
        if (row.get("session_id") != session_id or entry_id in seen
                or type(row.get("order")) is not int or row["order"] < 0
                or not isinstance(row.get("kind"), str) or row["kind"] not in HISTORY_KINDS):
            raise SessionError("invalid")
        seen.add(entry_id)
        deadline = timestamp(row.get("retained_until"))
        if deadline is None or deadline <= now or timestamp(row.get("occurred_at")) is None:
            raise SessionError("unavailable")
        if row.get("historical_view_only") is not True or row.get("current_display_allowed") is not False:
            raise SessionError("invalid")
        if row.get("state") == "source_withdrawn":
            # Core history2 preserves the typed navigation identity, never the body.
            roles = {"conversation_user": "user", "conversation_dj": "assistant"}
            if (row["kind"] not in roles or row.get("role") != roles[row["kind"]]
                    or row.get("text") != "" or row.get("context") != {"session_id": session_id}
                    or row.get("input_type") not in ("text", "voice")):
                raise SessionError("invalid")
            identifier(row.get("turn_id"))
            identifier(row.get("origin_message_id"))
        if row["kind"] == "dj_moment" and (not isinstance(row.get("archive_basis"), str) or row["archive_basis"] not in ARCHIVE_BASES):
            raise SessionError("invalid")
        if (row["kind"] == "dj_moment" and row["archive_basis"] == "public_music_origin_v1"
                and (row.get("moment_type") != "music_origin" or not music_origin(row.get("music_origin"))
                     or not all(text(row.get(key)).strip() for key in ("title", "summary", "text")))):
            raise SessionError("invalid")
        if (row["kind"] == "dj_moment" and row["archive_basis"] == "public_live_impression_v1"
                and (row.get("moment_type") != "live_impression"
                     or not all(text(row.get(key)).strip() for key in ("title", "summary", "text")))):
            raise SessionError("invalid")
        if row["kind"] in {"dj_publication", "dj_silence"} and (row.get("text") is not None or row.get("speech_available") is not False):
            raise SessionError("invalid")
    if any(a["order"] >= b["order"] for a, b in pairwise(entries)):
        raise SessionError("invalid")
    return response
