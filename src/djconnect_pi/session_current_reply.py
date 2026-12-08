"""Current Ask DJ reply projections backed by the direct response."""
import hashlib
import json
import re

from .i18n import translate
from .session_forecast import projection as forecast_projection
from .session_history_view import (
    accepted_question,
    live_presentations,
    presented_history,
    sources,
    spotify_source,
)
from .session_projection import session_playback, timestamp
from .session_projection import text as bounded_text
from .session_transport import SessionError, identifier


def catalogue_caption(text, items):
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        return text
    rows = set()
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            return text
        kind = str(item.get("kind") or "").lower()
        title = " ".join(str(item.get("title") or item.get("name") or "").split())
        if not title or kind not in {"track", "album", "artist", "playlist"}:
            return text
        subtitle = " ".join(str(item.get("subtitle") or item.get("artist") or item.get("artist_name") or "").split())
        detail = f"{title} — {subtitle}" if subtitle and subtitle != title else title
        rows.add(f"{index}. {detail}")
    return "\n".join(line for line in text.splitlines() if " ".join(line.split()) not in rows).strip()


def reply_playback_offer(response, receipt, request, owner_id, *, now):
    assistant = response.get("assistant_message")
    if (response.get("error") is not None or len(receipt["entry_ids"]) != 2
            or receipt.get("history_scope") == "private_ephemeral"
            or not isinstance(assistant, dict) or assistant.get("role") != "assistant"
            or assistant.get("message_kind") in ("system", "status")
            or assistant.get("client_message_id") != request["client_message_id"]):
        return {}
    origin, body = assistant.get("id"), assistant.get("text")
    if (not isinstance(origin, str) or not 1 <= len(origin.strip()) <= 128
            or not isinstance(body, str) or not 1 <= len(body) <= 32768 or not body.strip()):
        return {}
    if is_direct_queue_answer(response):
        if body != response.get("text") or assistant.get("playback_actions") != response.get("playback_actions"):
            return {}
        offer = observed_queue_offer(response, {"queue_reference": True, "reply_id": receipt["turn_id"]}, owner_id, now=now)
        offer.pop("reply_id", None)
    else:
        offer = frozen_playback_offer(response, assistant.get("playback_actions"), now=now)
    if not offer:
        return {}
    caption = (catalogue_caption(body, assistant.get("items"))
               if assistant.get("text_source") == "qualified_catalog_result" else "")
    return {**offer, "origin": origin, "text": body, "caption": caption}


def frozen_playback_offer(response, actions, *, now, output=False):
    result = response.get("result_set")
    if not isinstance(result, dict) or type(result.get("schema_version")) is not int or result["schema_version"] != 1:
        return {}
    result_id, remaining = result.get("result_set_id"), result.get("expires_in")
    if (not isinstance(result_id, str) or not 1 <= len(result_id.strip()) <= 256
            or type(remaining) not in {int, float} or not 0 < remaining <= 600):
        return {}
    server_time = timestamp(response.get("server_time"))
    deadline = min(now, server_time if server_time is not None else now) + remaining
    offered = result.get("items")
    if deadline <= now or not isinstance(actions, list) or not isinstance(offered, list):
        return {}
    choices = {}
    kinds = {}
    for action in actions[:51]:
        if (not isinstance(action, dict) or action.get("result_set_id") != result_id
                or action.get("active") is True or action not in offered):
            continue
        kind, command = action.get("kind"), action.get("command")
        if output:
            if kind != "output" or command != "ask_dj_play_recommendation_on_output" or not action.get("device_id"):
                continue
        elif (kind not in ("track", "album", "artist", "playlist", "track_mix")
                or command not in (None, "", "ask_dj_play_recommendation")):
            continue
        action_id, title = action.get("action_id"), action.get("title") or action.get("label")
        if not isinstance(action_id, str) or not 1 <= len(action_id.strip()) <= 256:
            continue
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 512:
            continue
        if action_id in choices:
            return {}
        choice = {"id": action_id, "title": title.strip()}
        if not output:
            for key in ("subtitle", "artist", "artist_name"):
                subtitle = bounded_text(action.get(key), 512).strip()
                if subtitle and subtitle != choice["title"]:
                    choice["subtitle"] = subtitle
                    break
        choices[action_id] = choice
        kinds[action_id] = kind
    return {"result_id": result_id, "deadline": deadline, "choices": choices,
            "kinds": kinds, "output": output} if choices else {}


def moment_reference(session, selected, *, now, requested=None):
    if selected.get("kind") != "selected_moment" or selected.get("session_id") != session.get("session_id"):
        return {}
    moment_id = selected.get("moment_id")
    projection = (moment_id, requested[0]) if requested else None
    moment = next((m for m in live_presentations(session, now=now, requested=projection) if m["moment_id"] == moment_id), None)
    if not moment:
        return {}
    deadline = moment["dialogue_deadline"]
    if requested and deadline is not None:
        deadline = min(deadline, requested[1], timestamp(moment["display_expires_at"]) or 0,
                       timestamp(moment["source_expires_at"]) or float("inf"))
    if deadline is None or deadline <= now:
        return {}
    style = {key: session.get(key) for key in ("selected_mood", "selected_presence", "dj_persona", "persona_revision")}
    signature = hashlib.sha256(json.dumps([moment, style, session.get("broadcast", {}).get("native_delivery", {}).get("revision")], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"signature": signature, "deadline": deadline, "selected": selected,
        **({"requested": requested} if requested else {}),
        "requires_spotify_attribution": moment["requires_spotify_attribution"], "spotify_source_url": moment.get("spotify_source_url", "")}


def refresh_moment_reference(session, reference, *, now):
    return moment_reference(session, reference["selected"], now=now, requested=reference.get("requested"))


def current_reply(response, binding, request, session, *, now):
    receipt = accepted_question(response, binding, request)
    if receipt.get("history_scope") != "private_ephemeral" or receipt["entry_ids"] != [] or response.get("history_persisted") is not False:
        return {}
    reference = refresh_moment_reference(session, request["live_reference"], now=now) if request.get("live_reference") else {}
    if not reference or reference != request.get("live_reference") or reference["selected"] != request.get("selected"):
        return {}
    question = request.get("text")
    if not isinstance(question, str) or not 1 <= len(question) <= 4000 or not question.strip():
        raise SessionError("invalid")
    assistant = response.get("assistant_message")
    body = response.get("text")
    # Current Core leaves private replies at the root and omits the archive row.
    # Older Core versions may include a duplicate, which must agree with the root.
    if "assistant_message" in response and (
        not isinstance(assistant, dict) or assistant.get("role") != "assistant" or assistant.get("text") != body
    ):
        raise SessionError("invalid")
    if (response.get("error") is not None or not isinstance(body, str) or not body.strip() or len(body) > 32768
            or response.get("is_generated_text") is not True or response.get("text_source") != "generated"
            or response.get("model_processing_basis") != "qualified_dialogue_v1"
            or receipt.get("model_source_basis") != "cc0_normalized_fields_v1"):
        raise SessionError("invalid")
    attribution = sources(response)
    if not attribution or any(row["provider"] != "MusicBrainz" or row["license"] != "CC0-1.0" or not row["links"] for row in attribution):
        raise SessionError("invalid")
    return {"text": body, "show_generated_text": True, "question_text": question,
        "reply_id": receipt["turn_id"], "session_id": request["session_id"],
        "client_message_id": request["client_message_id"],
        "reference": reference, "display_sources": attribution,
        "requires_spotify_attribution": reference["requires_spotify_attribution"], "spotify_source_url": reference["spotify_source_url"]}


def _catalogue_result_items(result):
    if not isinstance(result, dict) or not isinstance(items := result.get("items"), list):
        return []
    if len(items) <= 50:
        return items
    presentation = result.get("presentation")
    if len(items) != 51 or not isinstance(presentation, dict) or presentation.get("kind") != "album_tracks":
        return []
    album, *tracks = items
    if (not isinstance(album, dict) or album.get("kind") != "album"
            or album.get("action_id") != presentation.get("primary_action_id")
            or not isinstance(uri := album.get("uri"), str) or not uri.startswith("spotify:album:")
            or album.get("context_uri") != uri):
        return []
    if not all(isinstance(track, dict) and track.get("kind") == "track"
               and isinstance(track.get("uri"), str) and track["uri"].startswith("spotify:track:") for track in tracks):
        return []
    return items if [track.get("action_id") for track in tracks] == presentation.get("track_action_ids") else []


def current_catalogue_reply(response, receipt, request, *, now):
    """Project a temporary, typed catalogue offer with no history entry."""
    intent, body, question = response.get("intent"), response.get("text"), request.get("text")
    if (receipt.get("history_scope") != "private_ephemeral" or receipt["entry_ids"] != []
            or response.get("history_persisted") is not False or response.get("error") is not None
            or response.get("text_source") != "qualified_catalog_result"
            or response.get("is_generated_text") is not False or response.get("action") != "none"
            or not isinstance(intent, dict) or intent.get("intent") not in (
                "shown_result_list", "clarification_needed", "result_list_unavailable")
            or not isinstance(body, str) or not body.strip() or len(body) > 32768
            or not isinstance(question, str) or not question.strip() or len(question) > 4000):
        return {}, {}
    actions = response.get("playback_actions")
    repeated = actions == []
    result = response.get("result_set")
    if repeated:
        actions = _catalogue_result_items(result)
    offer = frozen_playback_offer(response, actions, now=now)
    empty = (repeated and response.get("items") == []
             and (result is None or (isinstance(result, dict) and result.get("items") == [])))
    if not empty and (not offer or (repeated and len(offer["choices"]) != len(actions))):
        return {}, {}
    reply_id = receipt["turn_id"]
    reply = {
        "text": catalogue_caption(body, response.get("items")) or body,
        "question_text": question, "reply_id": reply_id, "session_id": request["session_id"],
        "client_message_id": request["client_message_id"], "catalogue_deadline": offer.get("deadline"),
        "display_sources": sources(response), "spotify_source_url": spotify_source(response),
        "requires_spotify_attribution": response.get("requires_spotify_attribution") is True,
    }
    return reply, {**offer, "reply_id": reply_id} if offer else {}


def is_forecast_observation(response, receipt):
    intent = response.get("intent")
    return (receipt.get("history_scope") == "private_ephemeral" and receipt["entry_ids"] == []
            and response.get("history_persisted") is False and response.get("error") is None
            and response.get("text_source") == "qualified_private_projection"
            and response.get("is_generated_text") is False and response.get("action") == "none"
            and isinstance(intent, dict) and intent.get("intent") == "session_forecast_information"
            and "session_forecast" in response)


def current_forecast_reply(response, receipt, request, session, caps, *, now, language):
    question, session_id = bounded_text(request.get("text"), 4000), request["session_id"]
    if not question.strip() or not is_forecast_observation(response, receipt):
        return {}
    forecast = forecast_projection(session, caps, now)
    if session_id:
        if (not forecast or forecast["state"] == "withdrawn" or session.get("session_id") != session_id
                or response["session_forecast"] != session["broadcast"].get("session_forecast")):
            return {}
        summary = forecast.get("summary") or translate(language, "session_forecast_reply_unavailable")
        source_url = forecast.get("source_url", "") if forecast.get("summary") else ""
    elif session or response["session_forecast"] is not None:
        return {}
    else:
        summary = translate(language, "session_forecast_reply_no_session")
        source_url = ""
    return {
        "text": summary,
        "question_text": question, "reply_id": receipt["turn_id"],
        "session_id": request["session_id"], "client_message_id": request["client_message_id"],
        "forecast_reference": forecast, "display_sources": [],
        "requires_spotify_attribution": bool(source_url), "spotify_source_url": source_url,
    }


def _queue_observation(response, owner_id, now):
    queue = response.get("queue_observation")
    if (not owner_id or not isinstance(queue, dict)
            or type(queue.get("schema_version")) is not int or queue["schema_version"] != 1
            or queue.get("owner_profile_id") != owner_id or queue.get("coverage") != "bounded_provider_snapshot"):
        return "", None
    observed, expires = timestamp(queue.get("as_of")), timestamp(queue.get("valid_until"))
    if observed is None or expires is None or not observed <= now < expires or expires - observed > 60:
        return "", None
    return bounded_text(queue.get("state"), 32), expires


def forecast_queue_notice(response, reply, owner_id, *, now):
    state, deadline = _queue_observation(response, owner_id, now)
    if "forecast_reference" not in reply or response.get("items") != [] or response.get("playback_actions") != []:
        return {}
    keys = {"known_empty": "session_forecast_queue_empty",
            "unavailable": "session_forecast_queue_unavailable",
            "unsupported": "session_forecast_queue_unsupported"}
    return {"key": keys[state], "deadline": deadline} if state in keys else {}


def observed_queue_offer(response, reply, owner_id, *, now):
    state, expires = _queue_observation(response, owner_id, now)
    actions, result = response.get("playback_actions"), response.get("result_set")
    if (("forecast_reference" not in reply and "queue_reference" not in reply)
            or state not in ("present", "partial") or not isinstance(actions, list) or not 1 <= len(actions) <= 12
            or response.get("items") != actions or not isinstance(result, dict) or result.get("items") != actions):
        return {}
    previous_position = -1
    for action in actions:
        position = action.get("queue_position") if isinstance(action, dict) else None
        if type(position) is not int or not previous_position < position < 12:
            return {}
        uri = action.get("uri")
        if (action.get("kind") != "track" or not isinstance(uri, str)
                or not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", uri)
                or action.get("id") != f"queue:{position}:{uri}"):
            return {}
        previous_position = position
    offer = frozen_playback_offer(response, actions, now=now)
    if len(offer.get("choices", {})) != len(actions):
        return {}
    return {**offer, "deadline": min(offer["deadline"], expires), "reply_id": reply["reply_id"],
            "queue_source_url": "https://open.spotify.com/track/" + actions[0]["uri"].rsplit(":", 1)[1],
            "show_queue_heading": "forecast_reference" in reply}


def is_direct_queue_answer(response):
    intent = response.get("intent")
    generated = response.get("is_generated_text")
    return (response.get("error") is None and response.get("text_source") in (None, "core")
            and (generated is None or generated is False) and response.get("action") == "none"
            and isinstance(intent, dict) and intent.get("intent") == "next_track_info" and intent.get("action") == "queue")


def current_queue_reply(response, receipt, request, owner_id, *, now):
    question, body = bounded_text(request.get("text"), 4000), bounded_text(response.get("text"))
    if (receipt.get("history_scope") != "private_ephemeral" or receipt["entry_ids"] != []
            or response.get("history_persisted") is not False or not is_direct_queue_answer(response)
            or not question.strip() or not body.strip()):
        return {}
    state, deadline = _queue_observation(response, owner_id, now)
    if not state or state not in ("present", "partial", "known_empty", "unavailable", "unsupported"):
        return {}
    if state not in ("present", "partial") and (response.get("items") != [] or response.get("playback_actions") != []):
        return {}
    return {"text": body, "question_text": question, "reply_id": receipt["turn_id"],
            "session_id": request["session_id"], "client_message_id": request["client_message_id"],
            "queue_reference": {"deadline": deadline}, "display_sources": [],
            "requires_spotify_attribution": False, "spotify_source_url": ""}


def previous_track_observation(response, receipt):
    intent, observation = response.get("intent"), response.get("previous_observation")
    if (receipt.get("history_scope") != "private_ephemeral" or receipt["entry_ids"] != []
            or response.get("history_persisted") is not False or response.get("error") is not None
            or response.get("text_source") != "qualified_private_projection"
            or response.get("is_generated_text") is not False or response.get("action") != "none"
            or response.get("playback_actions") != [] or response.get("items") != []
            or not isinstance(intent, dict) or intent.get("intent") != "previous_track_information"
            or not isinstance(observation, dict) or type(observation.get("schema_version")) is not int
            or observation["schema_version"] != 1 or observation.get("state") not in ("observed", "unknown")
            or observation.get("basis") != "stage1_distinct_accepted_observations"
            or observation.get("coverage") != "partial" or timestamp(observation.get("as_of")) is None):
        return {}
    if observation["state"] == "unknown" and (observation.get("references") != [] or response.get("sources") != []):
        return {}
    return observation


def previous_track_reference(observation, session_id):
    refs = observation.get("references")
    if (observation.get("state") != "observed"
            or not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict)
            or set(refs[0]) != {"session_id", "entry_id"}
            or (session_id and refs[0]["session_id"] != session_id)):
        return None
    try:
        return identifier(refs[0]["session_id"]), identifier(refs[0]["entry_id"])
    except SessionError:
        return None


def current_previous_track_reply(response, receipt, request, session, entry, *, now):
    question, body = bounded_text(request.get("text"), 4000), bounded_text(response.get("text"))
    observation = previous_track_observation(response, receipt)
    session_id = request["session_id"]
    anchor = session_playback(session).get("item_id")
    if (not question.strip() or not body.strip() or not observation
            or (session_id and (session.get("session_id") != session_id or session.get("runtime_state") != "active"))
            or (not session_id and session)):
        return {}
    reply = {"text": body, "question_text": question, "reply_id": receipt["turn_id"],
             "session_id": session_id, "client_message_id": request["client_message_id"]}
    if not entry and observation["state"] == "unknown":
        return {**reply, "previous_track": {"anchor": anchor, "deadline": None},
                "display_sources": [], "requires_spotify_attribution": False, "spotify_source_url": ""}
    observed = bounded_text(entry.get("text"))
    if (not observed.strip() or f": {observed}. " not in body or (session_id and not anchor)
            or entry.get("kind") != "playback_observed"
            or (entry.get("session_id"), entry.get("entry_id")) != previous_track_reference(observation, session_id)
            or entry.get("current_display_allowed") is not False or entry.get("historical_view_only") is not True
            or entry.get("state") == "source_withdrawn"):
        return {}
    deadline = timestamp(entry.get("retained_until"))
    if deadline is None or now >= deadline:
        return {}
    rendered, = presented_history({"entries": [entry]})["entries"]
    previous_item = bounded_text(entry["playback"].get("item_id"), 256)
    if (not previous_item or previous_item == anchor or not rendered["historical_playback"]
            or (rendered["requires_spotify_attribution"] and not rendered["spotify_source_url"])):
        return {}
    return {
        **reply,
        "previous_track": {"session_id": entry["session_id"], "entry_id": entry["entry_id"],
                           "kind": entry["kind"], "anchor": anchor, "deadline": deadline},
        "display_sources": rendered["display_sources"],
        "requires_spotify_attribution": rendered["requires_spotify_attribution"],
        "spotify_source_url": rendered["spotify_source_url"],
    }


def reply_valid(reply, session, *, now, caps=None):
    if "queue_reference" in reply:
        return (now < reply["queue_reference"]["deadline"] and reply["session_id"] == session.get("session_id", "")
                and (not reply["session_id"] or session.get("runtime_state") == "active"))
    if "previous_track" in reply:
        previous = reply["previous_track"]
        deadline = previous["deadline"]
        return ((deadline is None or now < deadline) and reply["session_id"] == session.get("session_id", "")
                and (not reply["session_id"] or session.get("runtime_state") == "active")
                and previous["anchor"] == session_playback(session).get("item_id"))
    if "forecast_reference" in reply:
        forecast = reply["forecast_reference"]
        if forecast is None:
            return not reply["session_id"] and not session
        return reply["session_id"] == session.get("session_id") and forecast == forecast_projection(session, caps, now)
    if "catalogue_deadline" in reply:
        deadline = reply["catalogue_deadline"]
        return (reply["session_id"] == session.get("session_id") and session.get("runtime_state") == "active"
                and (deadline is None or now < deadline))
    return (bool(reply) and bool(reply.get("reference")) and reply.get("session_id") == session.get("session_id")
        and reply.get("reference") == refresh_moment_reference(session, reply["reference"], now=now))
