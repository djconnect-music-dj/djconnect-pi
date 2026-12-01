"""Narrow current-response text projection; never historical or executable rights."""
import hashlib
import json

from .session_history_view import accepted_question, live_presentations, sources
from .session_projection import timestamp
from .session_transport import SessionError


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
    if (response.get("error") is not None or not isinstance(assistant, dict) or assistant.get("role") != "assistant"
            or not isinstance(body, str) or not body.strip() or len(body) > 32768 or assistant.get("text") != body
            or response.get("is_generated_text") is not True or response.get("text_source") != "generated"
            or response.get("model_processing_basis") != "qualified_dialogue_v1"
            or receipt.get("model_source_basis") != "cc0_normalized_fields_v1"):
        raise SessionError("invalid")
    attribution = sources(response)
    if not attribution or any(row["provider"] != "MusicBrainz" or row["license"] != "CC0-1.0" or not row["links"] for row in attribution):
        raise SessionError("invalid")
    return {"text": body, "question_text": question, "reply_id": receipt["turn_id"], "session_id": request["session_id"],
        "client_message_id": request["client_message_id"],
        "reference": reference, "display_sources": attribution,
        "requires_spotify_attribution": reference["requires_spotify_attribution"], "spotify_source_url": reference["spotify_source_url"]}


def reply_valid(reply, session, *, now):
    return (bool(reply) and bool(reply.get("reference")) and reply.get("session_id") == session.get("session_id")
        and reply.get("reference") == refresh_moment_reference(session, reply["reference"], now=now))
