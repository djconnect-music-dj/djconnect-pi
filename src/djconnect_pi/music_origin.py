"""Validated presentation data for a Core Music Origin v1 contribution."""

from unicodedata import category

_ORIGINAL_RELATIONS = {"sample", "interpolation", "cover", "remake", "remix", "earlier_performance"}
_RELATIONS = _ORIGINAL_RELATIONS | {"media_use", "shared_source", "influence"}


def _label(value, limit, *, optional=False):
    return (isinstance(value, str) and (optional or bool(value))
            and len(value) <= limit and value.strip() == value
            and all(category(char) not in {"Cc", "Cs"} for char in value))


def music_origin(value):
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        return {}
    subject, relation = value.get("subject"), value.get("relation")
    if not isinstance(subject, dict) or not isinstance(relation, dict):
        return {}
    target = relation.get("target")
    if not isinstance(target, dict):
        return {}
    kind, direction, uncertainty = (relation.get(key) for key in ("kind", "direction", "uncertainty"))
    target_kind = target.get("kind")
    if (not isinstance(kind, str) or kind not in _RELATIONS
            or direction not in ("current_to_related", "related_to_current")
            or uncertainty not in ("stated", "likely", "possible")
            or target_kind not in ("recording", "work", "media")
            or (kind == "media_use") != (target_kind == "media")
            or (target_kind == "media" and direction != "current_to_related")
            or not _label(subject.get("title"), 160) or not _label(subject.get("artist"), 160)
            or not _label(target.get("title"), 240) or not _label(target.get("artist"), 160, optional=True)):
        return {}
    relation_key = f"music_origin_{kind}_{direction}"
    if kind == "cover" and subject["title"].casefold() == target["title"].casefold():
        relation_key = "music_origin_cover_related_version"
    return {
        "subject_title": subject["title"], "subject_artist": subject["artist"],
        "target_title": target["title"], "target_artist": target["artist"],
        "relation_key": relation_key, "uncertainty": uncertainty,
        "has_original": direction == "current_to_related" and kind in _ORIGINAL_RELATIONS,
    }


def music_origin_moment(moment):
    intent = moment.get("knowledge_intent")
    body = moment.get("content")
    if (moment.get("type") != "music_origin"
            or not isinstance(intent, dict) or intent.get("type") != "music_origin_story"
            or not all(isinstance(moment.get(key), str) and moment[key].strip() for key in ("title", "summary"))
            or not isinstance(body, str) or not body.strip() or len(body.encode(errors="surrogatepass")) > 8_000):
        return {}
    return music_origin(moment.get("music_origin"))
