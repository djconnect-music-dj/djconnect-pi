"""Presentation of an event attached to an admitted Live Impression."""

import re
from datetime import date
from unicodedata import category

_DATE_SHAPES = {
    "year": (r"[0-9]{4}", "-01-01"),
    "month": (r"[0-9]{4}-[0-9]{2}", "-01"),
    "day": (r"[0-9]{4}-[0-9]{2}-[0-9]{2}", ""),
}


def _event_text(value, *, optional=False):
    return (isinstance(value, str) and (optional or bool(value.strip()))
            and len(value.encode(errors="surrogatepass")) <= 4096
            and all(category(char) not in ("Cc", "Cs") for char in value))


def live_impression_event(payload):
    if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        return {}
    event = payload.get("event")
    if (not isinstance(event, dict)
            or not all(_event_text(event.get(field)) for field in ("event_id", "artist", "venue"))
            or not _event_text(event.get("city"), optional=True)
            or event.get("relationship") not in ("same_artist", "song_performed", "exact_recording")):
        return {}
    precision, event_date = event.get("date_precision"), event.get("date")
    if not isinstance(precision, str) or precision not in _DATE_SHAPES or not isinstance(event_date, str):
        return {}
    pattern, suffix = _DATE_SHAPES[precision]
    if not re.fullmatch(pattern, event_date):
        return {}
    try:
        date.fromisoformat(event_date + suffix)
    except ValueError:
        return {}
    return {field: event[field] for field in ("artist", "venue", "city", "date")}


def impression_photos(payload):
    photos = payload.get("photos") if isinstance(payload, dict) else None
    return photos if isinstance(photos, list) and 1 <= len(photos) <= 3 else []


def impression_photo_ids(payload):
    identities = [photo.get("photo_id") for photo in impression_photos(payload) if isinstance(photo, dict)]
    return [identity for identity in identities if isinstance(identity, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identity) and identities.count(identity) == 1]


def live_impression_moment(moment):
    intent = moment.get("knowledge_intent")
    if (moment.get("type") != "live_impression" or not isinstance(intent, dict)
            or intent.get("type") != "live_impression" or moment.get("actions") != []
            or moment.get("artwork") is not None or moment.get("settings_confirmation") is not None
            or not _event_text(moment.get("title")) or not _event_text(moment.get("summary"))
            or not isinstance(moment.get("content"), str) or not 1 <= len(moment["content"]) <= 4000):
        return {}
    event = live_impression_event(moment.get("live_impression"))
    return {**event, "lead": moment["summary"]} if event else {}
