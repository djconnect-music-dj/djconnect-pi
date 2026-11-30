"""Queue presentation shared by the touch client and client API daemon."""

import re


def media_display_name(item: dict[str, object], keys: tuple[str, ...]) -> str:
    """Return the first usable display name, joining multipart names."""
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and all(isinstance(name, str) for name in value):
            joined = ", ".join(name.strip() for name in value if name.strip())
            if joined:
                return joined
    return ""


def queue_artist_and_album(item: dict[str, object]) -> tuple[str, str]:
    artist = media_display_name(item, ("artist", "artist_name", "artistName", "subtitle",
                                       "media_artist", "mediaArtist", "artists"))
    album = media_display_name(item, ("album", "album_name", "albumName", "media_album", "mediaAlbum"))
    return artist, album


def queue_track_uri(item: dict[str, object]) -> str:
    for key in ("uri", "track_uri"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    value = item.get("id")
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:\S+", value):
            return value
    return ""


def queue_duration_ms(item: dict[str, object]) -> int | None:
    value = item.get("duration_ms")
    return value if type(value) is int and value >= 0 else None


def compact_adjacent_tracks(items: list[dict[str, object]]) -> list[dict[str, object]]:
    compacted = []
    previous = None
    signatures = set()
    for item in items:
        uri = str(item.get("uri") or "").strip()
        signature = (
            uri,
            str(item.get("title") or "").strip().casefold(),
            str(item.get("subtitle") or "").strip().casefold(),
        )
        signatures.add(signature)
        index = item.get("index")
        position = index if type(index) is int and index >= 0 else None
        key = (
            signature,
            str(item.get("album") or "").strip().casefold(),
            str(item.get("imageUrl") or "").strip(),
            item.get("contextUri"),
            queue_duration_ms(item),
            position,
        )
        if not uri or key != previous:
            compacted.append(item)
        previous = key
    if len(items) >= 4 and len(signatures) == 1 and not any(signature[0] for signature in signatures):
        return []
    return compacted
