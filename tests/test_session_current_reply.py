"""Synthetic native grant + unchanged released response prose; no live/model calls."""
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_session_composer import setup_composer
from test_session_controller import clock_fixture

from djconnect_pi.session_current_reply import (
    current_previous_track_reply,
    current_reply,
    moment_reference,
    reply_valid,
)
from djconnect_pi.session_projection import timestamp

pytest_plugins = ["test_session_controller"]


def test_unknown_previous_track_is_a_current_answer_without_a_source():
    response = {
        "history_persisted": False, "text_source": "qualified_private_projection",
        "is_generated_text": False, "action": "none", "text": "No previous recording could be identified.",
        "intent": {"intent": "previous_track_information"}, "items": [], "playback_actions": [], "sources": [],
        "previous_observation": {"schema_version": 1, "state": "unknown", "coverage": "partial",
                                 "basis": "stage1_distinct_accepted_observations",
                                 "as_of": "2026-12-03T18:00:00Z", "references": []},
    }
    receipt = {"history_scope": "private_ephemeral", "entry_ids": [], "turn_id": "previous-reply"}
    request = {"session_id": "", "text": "What was the previous track?", "client_message_id": "previous-question"}
    now = timestamp(response["previous_observation"]["as_of"])

    reply = current_previous_track_reply(response, receipt, request, {}, {}, now=now)

    assert reply["text"] == response["text"] and not reply["display_sources"]
    assert reply_valid(reply, {}, now=now)
    assert not reply_valid(reply, {"session_id": "new-session", "runtime_state": "opening"}, now=now)
    response["previous_observation"]["references"] = [{"session_id": "saved", "entry_id": "unexpected"}]
    assert not current_previous_track_reply(response, receipt, request, {}, {}, now=now)


def setup_reply(owner):
    setup_composer(owner)
    host = clock_fixture(owner)
    fixture = next(row for row in json.loads((Path(__file__).parent / "fixtures/session_core/contextual-dialogue-v1.json").read_text())["fixtures"] if row["case"] == "active-credit")
    def answer(binding, request):
        response = deepcopy(fixture["body"])
        response.update(owner_profile_id=binding.resolved_profile_id, client_message_id=request["client_message_id"])
        response["conversation"]["context"] = {"session_id": request["session_id"],
            "selected_moment": {"session_id": request["session_id"], "moment_id": request["selected"]["moment_id"]}}
        return response
    owner.transport.question = Mock(side_effect=answer)
    owner.selectMoment("s1", "m1")
    return host, fixture, answer


def send(owner, backend):
    assert owner.sendQuestion("Who composed this?")
    backend.jobs.pop()()


def present_temporary_catalogue_offer(owner, backend, *, relisted=False, no_results=False):
    setup_composer(owner)
    owner._loaded = True
    choice = {"kind": "album", "title": "Offered album", "subtitle": "Fixture Artist",
              "result_set_id": "set-1", "action_id": "album-1"}

    def answer(binding, request):
        response = {
            "success": True, "owner_profile_id": binding.resolved_profile_id,
            "client_message_id": request["client_message_id"], "history_persisted": False,
            "text": "Filtered albums", "text_source": "qualified_catalog_result", "is_generated_text": False,
            "action": "none", "intent": {"intent": "shown_result_list"},
            "playback_actions": [] if relisted else [choice],
            "result_set": {"schema_version": 1, "result_set_id": "set-1", "expires_in": 30, "items": [choice]},
            "conversation": {"schema_version": 1, "turn_id": "catalogue-reply", "input_type": "text",
                             "context": {"session_id": request["session_id"]}, "entry_ids": [],
                             "history_scope": "private_ephemeral"},
        }
        if no_results:
            response.pop("result_set")
            response.update(text="No matching recordings", items=[], playback_actions=[])
        return response

    owner.transport.question.side_effect = answer
    send(owner, backend)
    return answer


@pytest.mark.parametrize("relisted", [False, True])
def test_temporary_catalogue_offer_plays_by_exact_result_and_action(controller, relisted):
    owner, backend = controller
    answer = present_temporary_catalogue_offer(owner, backend, relisted=relisted)
    state = owner.screenState
    assert state["current_reply"]["text"] == "Filtered albums"
    assert not state["current_reply_actions_available"]
    assert not owner.state["conversation"]
    assert state["reply_playback"]["choices"] == [
        {"id": "album-1", "title": "Offered album", "subtitle": "Fixture Artist"},
    ]
    assert not owner.playReplyChoice("another-reply", "album-1")

    def play(binding, session_id, client_message_id, *_):
        return {**answer(binding, {"session_id": session_id, "client_message_id": client_message_id}),
                "selected_action_id": "album-1"}

    owner.transport.play_reply_choice = Mock(side_effect=play)
    assert owner.playReplyChoice("catalogue-reply", "album-1")
    backend.jobs.pop()()
    assert owner.transport.play_reply_choice.call_args.args[-2:] == ("set-1", "album-1")
    assert not owner.screenState["reply_playback"]


@pytest.mark.parametrize("withdrawal", ["expiry", "view"])
def test_temporary_catalogue_offer_withdraws_before_queued_playback(controller, withdrawal):
    owner, backend = controller
    present_temporary_catalogue_offer(owner, backend)
    owner.transport.play_reply_choice = Mock()
    assert owner.playReplyChoice("catalogue-reply", "album-1")
    if withdrawal == "expiry":
        owner._reply_playback["deadline"] = owner._clock.now()
    else:
        owner.setViewActive(False)
    backend.jobs.pop()()
    owner.transport.play_reply_choice.assert_not_called()
    assert not owner.screenState["reply_playback"]
    if withdrawal == "view":
        assert not owner.screenState["current_reply"]


def test_temporary_catalogue_reply_keeps_the_earliest_deadline_for_a_result_set(controller):
    owner, backend = controller
    present_temporary_catalogue_offer(owner, backend)
    deadline = owner._clock.now() + 4
    owner._reply_playback_deadlines["set-1"] = deadline
    send(owner, backend)
    assert owner.screenState["current_reply"]["catalogue_deadline"] == deadline
    assert owner._reply_playback["deadline"] == deadline


def test_temporary_catalogue_reply_shows_an_empty_result_without_reviving_old_choices(controller):
    owner, backend = controller
    present_temporary_catalogue_offer(owner, backend)
    assert owner.screenState["reply_playback"]

    present_temporary_catalogue_offer(owner, backend, no_results=True)

    assert owner.screenState["current_reply"]["text"] == "No matching recordings"
    assert not owner.screenState["current_reply"].get("show_generated_text")
    assert not owner.screenState["reply_playback"]
    assert not owner.playReplyChoice("catalogue-reply", "album-1")
    owner.setViewActive(False)
    assert not owner.screenState["current_reply"]


@pytest.mark.parametrize("root_only", [False, True])
def test_selected_live_credit_renders_current_text_without_history_read_or_media(controller, root_only):
    owner, backend = controller
    _, fixture, answer = setup_reply(owner)
    if root_only:
        def direct_response(binding, request):
            return {key: value for key, value in answer(binding, request).items()
                    if key not in {"assistant_message", "user_message", "messages"}}

        owner.transport.question.side_effect = direct_response
    before = owner.transport.timeline.call_count
    send(owner, backend)
    reply = owner.state["current_reply"]
    assert reply["text"] == fixture["body"]["text"]
    assert reply["show_generated_text"] is True
    assert reply["question_text"] == "Who composed this?"
    assert reply["display_sources"][0]["license"] == "CC0-1.0"
    assert owner.state["question_status"] == "current_answer"
    assert owner.transport.timeline.call_count == before
    assert owner._question_receipt == {} and not owner.state["conversation"]
    assert set(reply) == {"text", "show_generated_text", "question_text", "reply_id", "session_id", "client_message_id",
                          "reference", "display_sources", "requires_spotify_attribution", "spotify_source_url"}


def test_submitted_question_target_tracks_temporary_replies_by_the_original_request(controller):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    request_ids = []
    for _ in range(2):
        assert owner.selectMoment("s1", "m1")
        assert owner.sendQuestion("Who composed this?")
        pending = owner.screenState["submitted_question_target"]
        assert pending["kind"] == "pending"
        backend.jobs.pop()()
        assert owner.screenState["submitted_question_target"] == {**pending, "kind": "current"}
        request_ids.append(pending["client_message_id"])
    assert request_ids[0] != request_ids[1]
    host.tick = 3600
    assert not owner.screenState["submitted_question_target"]


def test_temporary_reply_feedback_only_exports_the_explicit_excerpt(controller):
    owner, backend = controller
    setup_reply(owner)
    owner._loaded = True
    send(owner, backend)
    backend._copy_ask_dj_feedback = Mock(return_value=True)
    backend.openFeedbackIssue = Mock(return_value=True)
    reply = owner.screenState["current_reply"]
    assert owner.screenState["current_reply_actions_available"]
    assert not owner.beginCurrentReplyFeedback("old-session", reply["reply_id"])
    assert not owner.beginCurrentReplyFeedback(reply["session_id"], "different-reply")
    assert owner.beginCurrentReplyFeedback(reply["session_id"], reply["reply_id"])
    assert owner.replyFeedbackAnswer == reply["text"]
    backend._copy_ask_dj_feedback.assert_not_called()
    backend.openFeedbackIssue.assert_not_called()
    assert owner.copyReplyFeedback("Details", "Edited excerpt")
    assert owner.openReplyFeedbackIssue()
    backend._copy_ask_dj_feedback.assert_called_once_with("Details", "Edited excerpt")
    backend.openFeedbackIssue.assert_called_once_with("ask_dj")
    assert not owner.screenState["retained_flow"]


def test_use_current_conversation_as_draft_returns_only_the_selected_visible_text(controller):
    owner, backend = controller
    setup_reply(owner)
    owner._loaded = True
    send(owner, backend)
    owner.clearSelection()
    reply = owner.screenState["current_reply"]
    for question, key in ((True, "question_text"), (False, "text")):
        args = (reply["session_id"], reply["reply_id"], question)
        assert owner.currentConversationDraft(*args, reply[key]) == reply[key].strip()
        assert not owner.currentConversationDraft(*args, "A different message")
        assert not owner.currentConversationDraft("other-session", args[1], question, reply[key])
        assert not owner.currentConversationDraft(args[0], "different-reply", question, reply[key])
    assert not backend.jobs
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize("change", ["expiry", "withdrawal", "profile", "view", "selection", "replacement", "too_long"])
def test_use_current_conversation_as_draft_rejects_stale_or_incompatible_text(controller, change):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    owner._loaded = True
    send(owner, backend)
    owner.clearSelection()
    reply = owner.screenState["current_reply"]
    body = reply["text"]
    if change == "expiry":
        host.tick = 3600
    elif change == "withdrawal":
        owner._session["broadcast"]["native_delivery"]["admissions"] = []
    elif change == "profile":
        backend.cfg.active_profile_id = "different-profile"
    elif change == "view":
        owner.setViewActive(False)
    elif change == "selection":
        assert owner.selectMoment(reply["session_id"], "m1")
    elif change == "replacement":
        owner._current_reply["text"] = "A replacement answer with the same ID"
    elif change == "too_long":
        body = owner._current_reply["text"] = "🎶" * 2001
    assert not owner.currentConversationDraft(reply["session_id"], reply["reply_id"], False, body)
    assert not backend.jobs
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize("change", ["expiry", "style", "withdrawal", "profile", "answer", "new_question", "view"])
def test_temporary_reply_feedback_rechecks_scope_before_export(controller, change):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    owner._loaded = True
    send(owner, backend)
    backend._copy_ask_dj_feedback = Mock()
    backend.openFeedbackIssue = Mock()
    reply = owner.screenState["current_reply"]
    assert owner.beginCurrentReplyFeedback(reply["session_id"], reply["reply_id"])
    if change == "expiry":
        host.tick = 3600
    elif change == "style":
        owner._session["selected_mood"] = "party"
    elif change == "withdrawal":
        owner._session["broadcast"]["native_delivery"]["admissions"] = []
    elif change == "profile":
        backend.cfg.active_profile_id = "different-profile"
    elif change == "answer":
        owner._current_reply["text"] = "Changed reply"
    elif change == "new_question":
        owner.sendQuestion("Another question")
    elif change == "view":
        owner.setViewActive(False)
    assert not owner.replyFeedbackAnswer
    assert not owner.copyReplyFeedback("", "Stale excerpt")
    assert not owner.openReplyFeedbackIssue()
    backend._copy_ask_dj_feedback.assert_not_called()
    backend.openFeedbackIssue.assert_not_called()


@pytest.mark.parametrize("requested", [False, True])
def test_tell_more_keeps_the_composer_selection_and_pins_the_moment(controller, monkeypatch, requested):
    owner, backend = controller
    _, fixture, _ = setup_reply(owner)
    saved = owner.state["selection"]
    key = "ask_dj_contextual_exploration"
    owner._caps["capabilities"][key] = True
    owner._caps["contract_versions"][key] = 1
    owner._caps[key] = {
        "version": 1, "operation": "ask_dj/message", "context": ["selected_entry", "selected_moment"],
        "generic_questions": {"en": "Tell me more"}, "attribute_required": False, "effect": "informational",
        "subject_authority": "qualified_selected_public_context", "unqualified_context": "existing_source_unavailable_response",
        "client_gesture_owner": "client", "maximum_agent_calls": 3,
    }
    backend.cfg.language = "en"
    explore = owner.exploreMoment
    if requested:
        monkeypatch.setattr("djconnect_pi.requested_moments.time", owner._clock.now)
        moments = owner.requestedMoments
        owner._caps["ask_dj_moments"] = {"available": True, "contract_version": 1, "owner_only": True,
                                       "client_types": ["raspberry_pi"]}
        moments._scope = moments._current_scope()
        assert moments._scope
        moments._state = "accepted"
        moments._card = {"moment_id": "m1"}
        moments._operation = "original-request"
        moments._deadline = float("inf")
        broadcast = owner._session["broadcast"]
        moment = broadcast["dj_moments"][0]
        grant = broadcast["native_delivery"]["admissions"][0]
        moment.update(type="track", source_attribution={"provider": "MusicBrainz", "license": "CC0-1.0",
                                                        "url": "https://musicbrainz.org/recording/fixture"})
        grant["source_expires_at"] = grant["display_expires_at"]
        grant["current_display_allowed"] = False
        moments._card_expires_at = timestamp(grant["display_expires_at"])
        moments._set_flow_reference(("m1", "", ("original-request", "recording_story", "original-recording")))
        explore = owner.exploreRequestedMoment
        assert not explore("s1", "m1")
        moment["visibility"] = "owner_only"
        moment["user_requested"] = {"contract_version": 1, "operation_id": "original-request",
                                    "type_id": "recording_story", "subject_ref": "another-recording"}
        assert not explore("s1", "m1")
        moment["user_requested"]["subject_ref"] = "original-recording"
        assert not owner.exploreMoment("s1", "m1")
    assert not explore("old-session", "m1")
    assert explore("s1", "m1")
    assert not explore("s1", "m1")
    if requested:
        moments.close()
    backend.jobs.pop()()
    owner.transport.question.assert_called_once()
    assert owner.transport.question.call_args.args[1]["selected"] == saved
    assert owner.state["selection"] == saved
    assert owner.state["current_reply"]["text"] == fixture["body"]["text"]
    if requested:
        grant["active_flow_display_allowed"] = False
        owner._expire()
        assert not owner.state["current_reply"]


def test_expired_headline_allows_only_a_new_question_from_the_qualified_flow_card(controller):
    from test_session_native_producer import producer_frame

    from djconnect_pi.expiry_clock import ExpiryClock

    owner, backend = controller
    host, fixture, _ = setup_reply(owner)
    session, before_deadline = producer_frame("formation", "nl", "home_dj", 1)
    authority = session["broadcast"]["native_delivery"]
    moment_id = authority["current_moment_id"]
    session_id = session["session_id"]
    grant = next(row for row in authority["admissions"] if row["moment_id"] == moment_id)
    host.wall = before_deadline
    owner._clock = ExpiryClock(lambda: host.wall, lambda: host.tick)
    owner._session = session
    owner.transport.active.return_value = {"success": True, "session": session}
    backend.cfg.language = "en"
    key = "ask_dj_contextual_exploration"
    owner._caps["capabilities"][key] = True
    owner._caps["contract_versions"][key] = 1
    owner._caps[key] = {
        "version": 1, "operation": "ask_dj/message", "context": ["selected_entry", "selected_moment"],
        "generic_questions": {"en": "Tell me more"}, "attribute_required": False, "effect": "informational",
        "subject_authority": "qualified_selected_public_context", "unqualified_context": "existing_source_unavailable_response",
        "client_gesture_owner": "client", "maximum_agent_calls": 3,
    }
    assert owner.selectMoment(session_id, moment_id)
    send(owner, backend)
    assert owner.state["current_reply"]["text"] == fixture["body"]["text"]
    assert owner.selectMoment(session_id, moment_id)

    host.tick = 1
    assert not owner.sendQuestion("An older headline draft")
    assert not backend.jobs and not owner.state["current_reply"]
    assert owner.exploreMoment(session_id, moment_id)
    backend.jobs.pop()()
    reply = owner.state["current_reply"]
    assert reply["text"] == fixture["body"]["text"] and reply["question_text"] == "Tell me more"
    assert reply["reference"]["deadline"] == timestamp(grant["source_expires_at"])
    assert not owner.state["conversation"]
    owner.transport.timeline.assert_not_called()
    owner.transport.question.reset_mock()

    assert owner.exploreMoment(session_id, moment_id)
    host.tick = timestamp(grant["source_expires_at"]) - before_deadline
    backend.jobs.pop()()
    owner.transport.question.assert_not_called()
    assert not owner.exploreMoment(session_id, moment_id) and not owner.state["current_reply"]


@pytest.mark.parametrize("mutation", ["revision", "style", "expiry", "withdrawal", "foreground", "new_question", "end"])
def test_current_reply_does_not_survive_source_or_scope_withdrawal(controller, mutation):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    send(owner, backend)
    assert owner.state["current_reply"]
    if mutation == "revision": owner._session["broadcast"]["native_delivery"]["revision"] = "r2"
    if mutation == "style": owner._session["selected_mood"] = "party"
    if mutation == "expiry": host.tick = 3600
    if mutation == "withdrawal": owner._session["broadcast"]["native_delivery"]["admissions"] = []
    if mutation == "foreground": owner.setForeground(False)
    if mutation == "new_question": owner.sendQuestion("Another question")
    if mutation == "end": owner.end("s1")
    owner._expire()
    assert not owner.state["current_reply"]


def test_gui_getter_expiry_still_notifies_next_tick_and_rollback_does_not_revive(controller):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    send(owner, backend)
    changed = Mock();owner.changed.connect(changed)
    host.tick = 3600
    assert not owner.state["current_reply"]
    assert owner._current_reply_dirty
    host.wall -= 10000
    owner._expire()
    assert changed.call_count and not owner.state["current_reply"]


def test_pending_reply_cannot_revive_after_observed_revision_changed_back(controller):
    owner, backend = controller
    _, _, answer = setup_reply(owner)
    def delayed(binding, request):
        owner._session["broadcast"]["native_delivery"]["revision"] = "r2";owner._expire()
        owner._session["broadcast"]["native_delivery"]["revision"] = "r1"
        return answer(binding, request)
    owner.transport.question.side_effect = delayed
    send(owner, backend)
    assert not owner.state["current_reply"] and not owner.state["conversation"]
    assert owner.transport.question.call_count == 1


@pytest.mark.parametrize("mutation", ["role", "text", "basis", "license", "owner", "receipt", "error"])
def test_malformed_or_unqualified_response_does_not_render(controller, mutation):
    owner, backend = controller
    _, _, answer = setup_reply(owner)
    def malformed(binding, request):
        response = answer(binding, request)
        if mutation == "error": response["error"] = "provider_failed"
        if mutation == "role": response["assistant_message"]["role"] = "system"
        if mutation == "text": response["assistant_message"]["text"] = "different"
        if mutation == "basis": response["conversation"]["model_source_basis"] = "raw_text"
        if mutation == "license": response["sources"][0]["license"] = "unknown"
        if mutation == "owner": response["owner_profile_id"] = "foreign"
        if mutation == "receipt": response["conversation"]["entry_ids"] = ["historical-id"]
        return response
    owner.transport.question.side_effect = malformed
    send(owner, backend)
    assert not owner.state["current_reply"]
    assert owner.state["question_status"] in {"uncertain", "accepted_unavailable"}


def test_live_reply_requires_original_finite_reference_and_retains_literal_prose(controller):
    owner, _ = controller
    _, _, answer = setup_reply(owner)
    request = {"text": "Literal <img> 🎧\nQuestion", "session_id": "s1", "client_message_id": "synthetic-reply", "selected": {"kind": "selected_moment", "session_id": "s1", "moment_id": "m1"}}
    request["live_reference"] = moment_reference(owner._session, request["selected"], now=owner._clock.now())
    response = answer(owner.transport.binding(), request)
    response["text"] = response["assistant_message"]["text"] = "Literal <img> 🎧\nCurrent text"
    projected = current_reply(response, owner.transport.binding(), request, owner._session, now=owner._clock.now())
    assert projected["text"] == response["text"]
    assert projected["question_text"] == request["text"]
    assert projected["reference"]["deadline"] == timestamp("2026-10-20T01:00:00Z")
    owner._session["broadcast"]["native_delivery"]["admissions"][0]["display_expires_at"] = "2026-10-20T02:00:00Z"
    assert not current_reply(response, owner.transport.binding(), request, owner._session, now=owner._clock.now())


@pytest.mark.parametrize("question", [None, True, "", "   ", "x" * 4001])
def test_current_response_rejects_missing_or_unbounded_local_question(controller, question):
    owner, _ = controller
    _, _, answer = setup_reply(owner)
    request = {"text": question, "session_id": "s1", "client_message_id": "synthetic-reply",
        "selected": {"kind": "selected_moment", "session_id": "s1", "moment_id": "m1"}}
    request["live_reference"] = moment_reference(owner._session, request["selected"], now=owner._clock.now())
    from djconnect_pi.session_transport import SessionError
    with pytest.raises(SessionError):
        current_reply(answer(owner.transport.binding(), request), owner.transport.binding(), request, owner._session, now=owner._clock.now())


def test_current_question_uses_exact_local_request_not_server_echo(controller):
    owner, backend = controller
    _, _, answer = setup_reply(owner)
    def foreign_echo(binding, request):
        response = answer(binding, request)
        response["user_message"] = {"role": "user", "text": "Foreign returned prompt"}
        return response
    owner.transport.question.side_effect = foreign_echo
    prompt = "Literal <img> 🎧\nLocal question"
    assert owner.sendQuestion(prompt)
    backend.jobs.pop()()
    shown = owner.state["current_reply"]
    assert shown["question_text"] == prompt
    shown["question_text"] = "Mutated GUI snapshot"
    assert owner.state["current_reply"]["question_text"] == prompt
    owner.setForeground(False)
    assert not owner.state["current_reply"]



def test_pending_question_is_local_bounded_input_not_an_answer_or_history(controller):
    owner, backend = controller
    setup_reply(owner)
    prompt = "Local <img> 🎧\nQuestion"
    assert owner.sendQuestion(prompt)
    pending = owner.state["pending_question"]
    assert pending["text"] == prompt and pending["session_id"] == "s1"
    assert pending["client_message_id"].startswith("pi-turn-")
    assert set(pending) == {"text", "session_id", "client_message_id"}
    assert not owner.state["current_reply"] and not owner.state["conversation"]
    owner.transport.question.assert_not_called()
    pending["text"] = "Changed GUI copy"
    assert owner.state["pending_question"]["text"] == prompt
    backend.jobs.pop()()
    assert not owner.state["pending_question"]
    assert owner.state["current_reply"]["question_text"] == prompt


@pytest.mark.parametrize("withdrawal", ["expiry", "revision", "foreground", "end"])
def test_pending_input_withdraws_before_queued_post_and_cannot_revive(controller, withdrawal):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    assert owner.sendQuestion("Pending local question")
    worker = backend.jobs.pop()
    if withdrawal == "expiry": host.tick = 3600
    if withdrawal == "revision": owner._session["broadcast"]["native_delivery"]["revision"] = "r2"
    if withdrawal == "foreground": owner.setForeground(False)
    if withdrawal == "end": owner.end("s1")
    assert not owner.state["pending_question"]
    owner._expire()
    worker()
    owner.transport.question.assert_not_called()
    assert not owner.state["pending_question"] and not owner.state["current_reply"]


def test_uncertain_delivery_clears_pending_input_without_replay(controller):
    from djconnect_pi.session_transport import SessionError
    owner, backend = controller
    setup_reply(owner)
    owner.transport.question.side_effect = SessionError("uncertain")
    assert owner.sendQuestion("Pending local question")
    backend.jobs.pop()()
    assert not owner.state["pending_question"] and not owner.state["current_reply"]
    assert owner.state["question_status"] == "uncertain"
    owner.refresh();backend.jobs.pop()()
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize("mutation", ["expiry", "revision", "withdrawal", "style"])
@pytest.mark.parametrize("observe", [False, True])
def test_question_worker_rechecks_original_source_without_gui_tick(controller, mutation, observe):
    owner, backend = controller
    host, _, _ = setup_reply(owner)
    assert owner.sendQuestion("Original queued source question")
    worker = backend.jobs.pop()
    if mutation == "expiry": host.tick = 3600
    if mutation == "revision": owner._session["broadcast"]["native_delivery"]["revision"] = "r2"
    if mutation == "withdrawal": owner._session["broadcast"]["native_delivery"]["admissions"] = []
    if mutation == "style": owner._session["selected_mood"] = "party"
    if observe: owner._expire()
    # No state getter, Qt event processing or expiry call in the unobserved cases.
    worker()
    owner.transport.question.assert_not_called()
    assert not owner._pending_question and not owner._current_reply


def test_question_worker_keeps_valid_original_intent_and_receipt(controller):
    owner, backend = controller
    setup_reply(owner)
    assert owner.sendQuestion("Original queued source question")
    expected = dict(owner._pending_question)
    backend.jobs.pop()()
    owner.transport.question.assert_called_once()
    sent = owner.transport.question.call_args.args[1]
    assert all(sent[key] == value for key, value in expected.items())
    assert owner._current_reply["question_text"] == expected["text"]


@pytest.mark.parametrize("field", ["text", "session_id", "client_message_id"])
def test_worker_cannot_substitute_replaced_pending_metadata(controller, field):
    owner, backend = controller;setup_reply(owner)
    assert owner.sendQuestion("Original queued source question")
    owner._pending_question[field] = "replacement"
    backend.jobs.pop()()
    owner.transport.question.assert_not_called()
