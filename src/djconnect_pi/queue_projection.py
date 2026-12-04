"""Queue presentation shared by the touch client and client API daemon."""

import re

_CONTEXT_KEYS = ("context_uri", "contextUri", "queue_context", "queueContext")


def queue_context_uri(source: dict[str, object], keys: tuple[str, ...] = _CONTEXT_KEYS) -> str:
    for key in keys:
        value = source.get(key)
        if isinstance(value, str):
            context = value.strip()
            if context and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in context):
                return context
    return ""


def queue_items_and_context(
    response: dict[str, object], inherited_context: str = "",
) -> tuple[object, str] | None:
    context = inherited_context or queue_context_uri(response)
    queue = response.get("queue")
    if isinstance(queue, dict):
        return queue.get("items"), queue_context_uri(queue, ("context", *_CONTEXT_KEYS)) or context
    if queue is not None:
        return queue, context
    for key in ("data", "result"):
        envelope = response.get(key)
        if isinstance(envelope, dict):
            snapshot = queue_items_and_context(envelope, context)
            if snapshot is not None:
                return snapshot
    return None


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
            item.get("contextUri"),
            queue_duration_ms(item),
            position,
        )
        if not uri or key != previous:
            compacted.append(item)
        elif not compacted[-1].get("imageUrl") and item.get("imageUrl"):
            # Fill the missing cover while retaining the first row's playback position.
            compacted[-1] = {**compacted[-1], "imageUrl": item["imageUrl"]}
        previous = key
    if len(items) >= 4 and len(signatures) == 1 and not any(signature[0] for signature in signatures):
        return []
    return compacted
