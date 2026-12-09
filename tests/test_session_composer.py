"""Profile-bound text adoption; no model/provider/HA calls in this suite."""
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_session_controller import clock_fixture, enable_search
from test_session_history_view import timeline_fixture
from test_session_projection import live_fixture

from djconnect_pi.session_history_view import accepted_question
from djconnect_pi.session_transport import SessionError

pytest_plugins = ["test_session_controller"]


def setup_composer(owner):
    clock_fixture(owner)
    enable_search(owner)
    owner._caps['capabilities']['ask_dj_contextual_dialogue'] = True
    owner._caps['contract_versions']['ask_dj_contextual_dialogue'] = 1
    active = live_fixture()
    active['broadcast']['session'] = {'session_id': active['session_id']}
    owner._session = active
    owner.transport.active.return_value = {'success': True, 'session': active}
    page = timeline_fixture()
    page['session']['session_id'] = active['session_id']
    page['entries'] = page['entries'][:2]
    for index, row in enumerate(page['entries']):
        row.update(session_id=active['session_id'], kind='conversation_user' if index == 0 else 'conversation_dj',
            turn_id='confirmed-turn', input_type='text', role='user' if index == 0 else 'assistant', text='From the server history')
    owner.transport.timeline = Mock(return_value=page)
    def answer(binding, request):
        for row in page["entries"]:
            if row["kind"] in {"conversation_user", "conversation_dj"}:
                row["client_message_id"] = request["client_message_id"]
        context = {'session_id': request['session_id']}
        selected = request.get('selected') or {}
        if selected:
            context[selected['kind']] = {k: v for k, v in selected.items() if k != 'kind'}
        return {'success': True, 'owner_profile_id': binding.resolved_profile_id,
            'client_message_id': request['client_message_id'], 'text': 'Never render this transient copy',
            'audio_url': 'https://fixture.invalid/audio', 'playback_actions': [{'action':'play'}],
            'conversation': {'schema_version':1,'turn_id':'confirmed-turn','context':context,
                'entry_ids':[row['entry_id'] for row in page['entries'] if row['kind'] in {'conversation_user', 'conversation_dj'}],'input_type':'text'}}
    owner.transport.question = Mock(side_effect=answer)
    return page


def test_pinned_real_receipt_decodes_exact_owner_client_identity_and_selected_reference():
    root = Path(__file__).parent / 'fixtures/session_core'
    raw = (root / 'contextual-dialogue-v1.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == '9be892d55c8aaee4871e54ac68ed04945fb0676ce5472e2091a83ee66b2151a8'
    fixture = next(f for f in json.loads(raw)['fixtures'] if f['case'] == 'active-credit')
    body = fixture['body']; context = body['conversation']['context']
    request = {'session_id': context['session_id'], 'client_message_id':body['client_message_id'],
        'selected': {'kind': 'selected_moment', **context['selected_moment']}}
    binding = SimpleNamespace(resolved_profile_id=body['owner_profile_id'])
    assert accepted_question(body, binding, request)['turn_id'] == body['conversation']['turn_id']
    foreign = deepcopy(body); foreign['owner_profile_id'] = 'other-owner'
    with pytest.raises(SessionError, match='uncertain'):
        accepted_question(foreign, binding, request)


def test_composer_requires_current_explicit_personal_profile_and_known_contract(controller):
    owner, backend = controller
    assert not owner.sendQuestion('question') and not backend.jobs
    setup_composer(owner)
    assert owner.state['composer_available']
    owner._caps['contract_versions']['ask_dj_contextual_dialogue'] = 2
    assert not owner.sendQuestion('question')
    owner._caps['contract_versions']['ask_dj_contextual_dialogue'] = 1
    backend.cfg.private_session = True
    assert not owner.sendQuestion('question')
    backend.cfg.private_session = False
    backend.cfg.active_profile_id = 'different-mapping'
    assert not owner.sendQuestion('question') and not backend.jobs


def test_explicit_send_reads_confirmed_conversation_not_transient_response_and_never_replays(controller):
    owner, backend = controller
    page = setup_composer(owner)
    assert owner.sendQuestion('A deliberate question')
    assert not owner.sendQuestion('A duplicate tap')
    assert owner.state['conversation'] == [] and owner.state['question_status'] == 'sending'
    backend.jobs.pop()()
    owner.transport.question.assert_called_once()
    assert owner.state['question_status'] == 'accepted'
    assert [row['text'] for row in owner.state['conversation']] == [row['text'] for row in page['entries']]
    assert owner.state['session_id'] == 's1'


def offer_reply_playback(owner, backend, *, catalogue=False, extra_choices=()):
    page = setup_composer(owner)
    owner._loaded = True
    owner.transport.play_reply_choice = Mock()
    backend.tr_key = lambda key: key
    backend.showToastForContext = Mock()
    original_answer = owner.transport.question.side_effect
    entry = page["entries"][1]
    entry["origin_message_id"] = "direct-reply"
    choice = {"kind": "track", "title": "Offered track", "result_set_id": "set-1", "action_id": "track-1"}
    if catalogue:
        entry["text"] = f"{1 + len(extra_choices)} nummer{'s' if extra_choices else ''} gevonden."
        choice["artist"] = "Pearl Jam"
    choices = [choice, *extra_choices]

    def answer(binding, request):
        response = original_answer(binding, request)
        response["assistant_message"] = {"id": "direct-reply", "role": "assistant", "text": entry["text"],
            "client_message_id": request["client_message_id"], "playback_actions": choices}
        if catalogue:
            summary = "\n".join(f"{i}. {item['title']} — {item['artist']}" for i, item in enumerate(choices, 1))
            response["assistant_message"].update(text=f"{entry['text']}\n{summary}",
                text_source="qualified_catalog_result", items=choices)
        response["result_set"] = {"schema_version": 1, "result_set_id": "set-1", "expires_in": 30, "items": choices}
        return response

    owner.transport.question.side_effect = answer
    assert owner.sendQuestion("What should I play?")
    backend.jobs.pop()()
    return entry


@pytest.mark.parametrize("replacement", [None, {"text": "Andere zoekopdracht"}, {"origin_message_id": "other-reply"}])
def test_flow_keeps_catalogue_playback_choices_with_the_archived_caption(controller, replacement):
    owner, backend = controller
    entry = offer_reply_playback(owner, backend, catalogue=True)
    assert owner.screenState["reply_playback"]["choices"] == [
        {"id": "track-1", "title": "Offered track", "subtitle": "Pearl Jam"},
    ]
    assert owner.playReplyChoice(entry["entry_id"], "track-1")
    if replacement:
        owner._retained_flow = [{**row, **replacement} if row["entry_id"] == entry["entry_id"] else row
                                for row in owner._retained_flow]
    owner.transport.play_reply_choice.side_effect = SessionError("uncertain")
    backend.jobs.pop()()
    assert owner.transport.play_reply_choice.call_count == (0 if replacement else 1)
    assert not owner.screenState["reply_playback"]


@pytest.mark.parametrize(("outcome", "toast"), [
    ("uncertain", "session_uncertain"),
    ("rejected", "ask_dj_action_rejected"),
    ("reply_choice_unavailable", "ask_dj_playback_choice_unavailable"),
])
def test_flow_playback_choice_is_scoped_to_the_direct_reply_and_dispatched_once(controller, outcome, toast):
    owner, backend = controller
    entry = offer_reply_playback(owner, backend)
    choice = {"id": "track-1", "title": "Offered track"}
    assert owner.screenState["reply_playback"] == {"entry_id": entry["entry_id"], "choices": [choice], "sending": "", "output": False}
    assert not owner.playReplyChoice("another-reply", choice["id"])
    assert owner.playReplyChoice(entry["entry_id"], choice["id"])
    assert owner.screenState["reply_playback"]["sending"] == choice["id"]
    assert not owner.playReplyChoice(entry["entry_id"], choice["id"])
    owner.transport.play_reply_choice.side_effect = SessionError(outcome)
    backend.jobs.pop()()
    owner.transport.play_reply_choice.assert_called_once()
    binding, session_id, message_id, result_id, action_id = owner.transport.play_reply_choice.call_args.args
    assert binding == owner.transport.binding() and message_id.startswith("pi-play-")
    assert (session_id, result_id, action_id) == ("s1", "set-1", "track-1")
    assert not owner.screenState["reply_playback"]
    assert not owner.playReplyChoice(entry["entry_id"], choice["id"])
    backend.showToastForContext.assert_called_once_with(toast, "playback")


def test_flow_playback_choice_revalidates_the_answer_before_dispatch(controller):
    owner, backend = controller
    entry = offer_reply_playback(owner, backend)
    assert owner.playReplyChoice(entry["entry_id"], "track-1")
    owner._retained_flow = []
    backend.jobs.pop()()
    owner.transport.play_reply_choice.assert_not_called()
    assert not owner.screenState["reply_playback"]


def test_flow_playback_choice_expires_without_extending_history_retention(controller):
    owner, backend = controller
    entry = offer_reply_playback(owner, backend)
    deadline = owner._reply_playback["deadline"]
    owner._clock = SimpleNamespace(now=lambda: deadline + 1)
    owner._expire()
    assert not owner.screenState["reply_playback"]
    assert any(row["entry_id"] == entry["entry_id"] for row in owner.screenState["retained_flow"])
    assert not owner.playReplyChoice(entry["entry_id"], "track-1")
    owner.transport.play_reply_choice.assert_not_called()


def test_flow_playback_output_choice_waits_for_an_explicit_speaker_tap(controller):
    owner, backend = controller
    entry = offer_reply_playback(owner, backend)
    output = {"kind": "output", "command": "ask_dj_play_recommendation_on_output", "device_id": "speaker-a",
        "title": "Speaker A", "result_set_id": "set-2", "action_id": "output-1"}

    def choose_output(binding, session_id, message_id, _result_id, _action_id):
        return {"success": True, "owner_profile_id": binding.resolved_profile_id, "client_message_id": message_id,
            "action": "select_output", "playback_actions": [output],
            "result_set": {"schema_version": 1, "result_set_id": "set-2", "expires_in": 60, "items": [output]},
            "conversation": {"schema_version": 1, "turn_id": "output-turn", "input_type": "text",
                "context": {"session_id": session_id}, "entry_ids": []}}

    owner.transport.play_reply_choice.side_effect = choose_output
    deadline = owner._reply_playback["deadline"]
    assert owner.playReplyChoice(entry["entry_id"], "track-1")
    backend.jobs.pop()()
    owner.transport.play_reply_choice.assert_called_once()
    assert not backend.jobs
    backend.showToastForContext.assert_not_called()
    assert owner.screenState["reply_playback"]["output"] is True
    assert owner.screenState["reply_playback"]["choices"] == [{"id": "output-1", "title": "Speaker A"}]
    assert owner._reply_playback["deadline"] == deadline
    assert not owner.playReplyChoice(entry["entry_id"], "track-1")
    def output_played(binding, session_id, message_id, result_id, action_id):
        response = choose_output(binding, session_id, message_id, result_id, action_id)
        return {**response, "action": "play", "selected_action_id": action_id}

    owner.transport.play_reply_choice.side_effect = output_played
    assert owner.playReplyChoice(entry["entry_id"], "output-1")
    backend.jobs.pop()()
    assert owner.transport.play_reply_choice.call_args.args[-2:] == ("set-2", "output-1")
    assert not owner.screenState["reply_playback"]
    backend.showToastForContext.assert_called_once_with("session_playback_sent", "playback")


def test_timeout_keeps_runtime_but_never_optimistically_adds_a_bubble(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.question.side_effect = SessionError('uncertain')
    owner.sendQuestion('Deliberate question')
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'uncertain' and owner.state['conversation'] == []
    assert owner.state['session_id'] == 's1'
    owner.transport.question.assert_called_once()


def test_submitted_question_target_follows_the_exact_pending_and_retained_user_row(controller):
    owner, backend = controller
    page = setup_composer(owner)
    owner._loaded = True
    previous_id = ""
    for index in range(2):
        question, answer = page["entries"]
        question["entry_id"] = f"question-{index}"
        answer["entry_id"] = f"answer-{index}"
        assert owner.sendQuestion("Identical question text")
        pending = owner.screenState["pending_question"]
        request_id = pending["client_message_id"]
        assert request_id != previous_id
        target_identity = {"session_id": "s1", "client_message_id": request_id}
        assert owner.screenState["submitted_question_target"] == {**target_identity, "kind": "pending"}
        backend.jobs.pop()()
        assert owner.screenState["submitted_question_target"] == {
            **target_identity, "kind": "retained", "entry_id": question["entry_id"],
        }
        previous_id = request_id
    owner.setViewActive(False)
    assert not owner.screenState["submitted_question_target"]


def test_submitted_question_target_withdraws_when_the_original_user_row_disappears(controller):
    owner, backend = controller
    setup_composer(owner)
    owner._loaded = True
    assert owner.sendQuestion("Original question")
    backend.jobs.pop()()
    assert owner.screenState["submitted_question_target"]["kind"] == "retained"
    owner._conversation = [row for row in owner._conversation if row["role"] == "assistant"]
    assert not owner.screenState["submitted_question_target"]


def uncertain_question(owner, backend, *, selected=False):
    page = setup_composer(owner)
    owner._loaded = True
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.question.side_effect = SessionError("uncertain")
    if selected:
        assert owner.selectMoment("s1", "m1")
    assert owner.sendQuestion("The original question")
    client_id = owner.screenState["pending_question"]["client_message_id"]
    backend.jobs.pop()()
    return client_id, page


def test_uncertain_typed_question_can_be_reviewed_once_without_replay(controller):
    owner, backend = controller
    client_id, _ = uncertain_question(owner, backend)
    assert owner.screenState["question_recovery"] == {"action": "review", "request_id": client_id}
    assert owner.screenState["unconfirmed_question"] == {"text": "The original question"}
    assert not owner.reviewUnconfirmedQuestion("another-request")
    assert owner.reviewUnconfirmedQuestion(client_id) == "The original question"
    assert not owner.reviewUnconfirmedQuestion(client_id)
    assert not owner.screenState["question_recovery"]
    assert not owner.screenState["unconfirmed_question"]
    assert not backend.jobs
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize("selected", [False, True])
def test_retained_question_confirms_delivery_while_its_answer_is_pending(controller, selected):
    owner, backend = controller
    client_id, page = uncertain_question(owner, backend, selected=selected)
    assert owner.screenState["unconfirmed_question"] == {"text": "The original question"}

    owner.refresh(True)
    backend.jobs.pop()()
    assert owner.screenState["unconfirmed_question"] == {"text": "The original question"}
    page["entries"][0]["client_message_id"] = client_id
    owner.refresh(True)
    backend.jobs.pop()()
    assert not owner.screenState["unconfirmed_question"]
    assert owner.screenState["question_status"] == "accepted_unavailable"
    assert owner.screenState["question_recovery"] == {"action": "refresh", "request_id": client_id}
    assert not owner.reviewUnconfirmedQuestion(client_id)
    page["entries"][1]["client_message_id"] = client_id
    owner.refresh(True)
    backend.jobs.pop()()
    assert owner.screenState["question_status"] == "accepted"
    assert not owner.screenState["question_recovery"]
    owner.transport.question.assert_called_once()


def test_rejected_question_offers_read_only_recovery(controller):
    owner, backend = controller
    setup_composer(owner)
    owner._loaded = True
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.question.side_effect = SessionError("unavailable")

    assert owner.sendQuestion("The original question")
    client_id = owner.screenState["pending_question"]["client_message_id"]
    backend.jobs.pop()()

    assert owner.screenState["question_status"] == "failed"
    assert owner.screenState["question_recovery"] == {"action": "refresh", "request_id": client_id}
    assert not owner.reviewUnconfirmedQuestion(client_id)

    owner.refresh(True)
    backend.jobs.pop()()
    owner.transport.timeline.assert_called_once()
    owner.transport.question.assert_called_once()


def test_confirmed_wss_flow_question_recovers_only_the_retained_answer(controller):
    owner, backend = controller
    page = setup_composer(owner)
    owner._loaded = True
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.question.side_effect = SessionError("uncertain", "operation_confirmed")

    assert owner.sendQuestion("The original question")
    client_id = owner.screenState["pending_question"]["client_message_id"]
    backend.jobs.pop()()

    assert owner.screenState["question_status"] == "accepted_unavailable"
    assert owner.screenState["question_recovery"] == {"action": "refresh", "request_id": client_id}
    assert not owner.reviewUnconfirmedQuestion(client_id)
    assert not owner._question_receipt
    page["entries"][0]["client_message_id"] = client_id
    page["entries"][1]["client_message_id"] = "other-question"
    backend.jobs.pop()()
    assert owner.screenState["question_status"] == "accepted_unavailable"
    assert owner.screenState["question_recovery"]["action"] == "refresh"

    page["entries"][1]["client_message_id"] = client_id
    owner.refresh(True)
    backend.jobs.pop()()
    assert owner.screenState["question_status"] == "accepted"
    assert not owner.screenState["question_recovery"]
    assert not owner._question_receipt
    assert owner.transport.timeline.call_count == 2
    owner.transport.question.assert_called_once()


def test_unavailable_flow_question_source_is_hidden_without_clearing_other_entries(controller):
    owner, backend = controller
    page = setup_composer(owner)
    owner._loaded = True
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.refresh()
    backend.jobs.pop()()
    source, other = (entry["entry_id"] for entry in page["entries"])
    assert owner.selectFlowEntry("s1", source)
    owner.transport.question.side_effect = SessionError("reference_unavailable")
    assert owner.sendQuestion("Question about this entry")
    client_id = owner.screenState["pending_question"]["client_message_id"]
    backend.jobs.pop()()

    assert owner.screenState["question_status"] == "reference_unavailable"
    assert owner.screenState["question_recovery"] == {"action": "refresh", "request_id": client_id}
    assert not owner.screenState["selection"]
    assert [row["entry_id"] for row in owner._retained_flow] == [other]
    assert not owner.reviewUnconfirmedQuestion(client_id)
    assert not backend.jobs

    page["entries"] = page["entries"][1:]
    owner.refresh(True)
    backend.jobs.pop()()
    assert not owner.screenState["question_recovery"]
    assert [row["entry_id"] for row in owner._retained_flow] == [other]
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize("scenario", ["plain", "selected", "withdrawn", "flow-entry", "withdrawn-entry", "profile-change"])
def test_core_busy_question_retries_only_after_explicit_action_with_the_same_id(controller, scenario):
    owner, backend = controller
    setup_composer(owner)
    owner._loaded = True
    owner.transport.question.side_effect = SessionError("conversation_busy")
    if scenario in {"selected", "withdrawn"}:
        assert owner.selectMoment("s1", "m1")
    elif scenario in {"flow-entry", "withdrawn-entry"}:
        owner._retained_flow = [{
            "session_id": "s1", "entry_id": "original-entry", "retained_until": "9999-01-01T00:00:00Z",
        }]
        assert owner.selectFlowEntry("s1", "original-entry")

    assert owner.sendQuestion("The original question")
    client_id = owner.screenState["pending_question"]["client_message_id"]
    backend.jobs.pop()()

    assert not backend.jobs
    assert not owner.retryBusyQuestion("different-request")
    if scenario == "profile-change":
        backend.cfg.active_profile_id = "different-profile"
    if scenario == "withdrawn":
        owner._session["broadcast"]["dj_moments"] = []
    if scenario == "withdrawn-entry":
        owner._retained_flow[0]["state"] = "source_withdrawn"
    if scenario in {"withdrawn", "withdrawn-entry", "profile-change"}:
        assert not owner.screenState["question_recovery"]
        if scenario != "profile-change":
            assert owner.screenState["question_status"] == "reference_unavailable"
        assert not owner.retryBusyQuestion(client_id)
        assert not backend.jobs
        owner.transport.question.assert_called_once()
        return
    assert owner.screenState["question_recovery"] == {"action": "retry", "request_id": client_id}
    assert owner.retryBusyQuestion(client_id)
    assert not owner.retryBusyQuestion(client_id)
    backend.jobs.pop()()
    assert len(owner.transport.question.call_args_list) == 2
    original, repeated = (call.args for call in owner.transport.question.call_args_list)
    assert original[0] == repeated[0]
    for key in ("text", "session_id", "client_message_id", "selected"):
        assert original[1][key] == repeated[1][key]
    assert original[1].get("live_reference", {}) == repeated[1]["live_reference"]


def test_flow_withdraws_only_the_original_unconfirmed_question(controller, monkeypatch):
    from test_session_content_delete import CAPS, preview
    from test_session_history_delete import NOW, OP

    from djconnect_pi import session_content_delete

    owner, backend = controller
    request_id, _ = uncertain_question(owner, backend)
    monkeypatch.setattr(owner._clock, "now", lambda: NOW)
    monkeypatch.setattr(session_content_delete, "operation_id", lambda: OP)
    owner._caps["capabilities"].update(CAPS["capabilities"])
    owner._caps["contract_versions"].update(CAPS["contract_versions"])
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.setContentDeleteVisible(True)
    target = {"kind": "request", "session_id": "s1", "target_id": request_id}
    owner.transport.prepare_content_delete = Mock(return_value=preview(
        owner.transport.binding(), target=target, unit={"kind": "attempt", "session_id": "s1", "target_id": "request"},
        affected_entries=[], removed_message_ids=[], unavailable_message_ids=[],
    ))
    owner.transport.delete_content = Mock()

    assert owner.screenState["question_delete_target"] == {"session_id": "s1", "request_id": request_id}
    assert not owner.beginContentDelete("request", "", request_id)
    assert not owner.beginContentDelete("request", "s1", "different-request")
    assert owner.beginContentDelete("request", "s1", request_id)
    backend.jobs.pop()()
    owner.transport.prepare_content_delete.assert_called_once_with(owner.transport.binding(), target)
    owner.transport.delete_content.assert_not_called()
    assert owner.confirmContentDelete(owner.screenState["content_delete"]["lease"])
    backend.jobs.pop()()
    assert not owner.screenState["question_recovery"]
    assert not owner.screenState["question_delete_target"]
    assert owner.screenState["question_status"] == ""
    owner.transport.delete_content.assert_called_once()
    owner.transport.question.assert_called_once()


def test_uncertain_question_with_a_selection_has_readback_only(controller):
    owner, backend = controller
    client_id, _ = uncertain_question(owner, backend, selected=True)
    assert owner.screenState["question_recovery"] == {"action": "refresh", "request_id": client_id}
    assert not owner.reviewUnconfirmedQuestion(client_id)
    owner.refresh()
    backend.jobs.pop()()
    owner.transport.timeline.assert_called_once()
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize("change", [
    "profile", "view", "replacement", "end", "withdrawal", "history_readback",
    "withdrawn_readback",
])
def test_uncertain_question_recovery_does_not_survive_a_change_of_authority(controller, change):
    owner, backend = controller
    client_id, page = uncertain_question(owner, backend)
    if change == "profile":
        original = backend.cfg.active_profile_id
        backend.cfg.active_profile_id = "different-profile"
        assert not owner.screenState["question_recovery"]
        backend.cfg.active_profile_id = original
    elif change == "view":
        owner.setViewActive(False)
        owner.setViewActive(True)
    elif change == "replacement":
        assert owner.sendQuestion("A separate question")
    elif change == "end":
        owner.end("s1")
    elif change == "withdrawal":
        owner.applyContentWithdrawal(SimpleNamespace(moments=[], entries=[("s1", "entry-id", "deleted")]))
    elif change in ("history_readback", "withdrawn_readback"):
        for row in page["entries"]:
            row["client_message_id"] = client_id
            if change == "withdrawn_readback":
                row.update(state="source_withdrawn", text="", context={"session_id": row["session_id"]},
                           origin_message_id="original-" + row["role"])
        owner.refresh()
        backend.jobs.pop()()
        assert owner.screenState["question_status"] == ("accepted" if change == "history_readback" else "uncertain")
    assert not owner.screenState["question_recovery"]
    assert not owner.reviewUnconfirmedQuestion(client_id)
    owner.transport.question.assert_called_once()


def test_hiding_view_during_the_post_cannot_revive_an_uncertain_draft(controller):
    owner, backend = controller
    setup_composer(owner)
    owner._loaded = True

    def lose_view(binding, request):
        owner.setViewActive(False)
        owner.setViewActive(True)
        raise SessionError("uncertain")

    owner.transport.question.side_effect = lose_view
    assert owner.sendQuestion("The original question")
    backend.jobs.pop()()
    assert owner.screenState["question_status"] == "uncertain"
    assert not owner.screenState["question_recovery"]


@pytest.mark.parametrize("answer_seen", [False, True])
def test_uncertain_result_does_not_offer_review_after_a_concurrent_flow_read(controller, answer_seen):
    owner, backend = controller
    page = setup_composer(owner)
    owner._loaded = True
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.question.side_effect = SessionError("uncertain")
    assert owner.sendQuestion("The original question")
    client_id = owner.screenState["pending_question"]["client_message_id"]
    page["entries"][0]["client_message_id"] = client_id
    if answer_seen:
        page["entries"][1]["client_message_id"] = client_id
    post = backend.jobs.pop()
    owner.refresh()
    backend.jobs.pop()()
    assert owner._retained_flow and owner.screenState["question_status"] == "sending"
    assert owner.screenState["submitted_question_target"] == {
        "kind": "retained", "session_id": "s1", "client_message_id": client_id,
        "entry_id": page["entries"][0]["entry_id"],
    }
    post()
    assert owner.screenState["question_status"] == ("accepted" if answer_seen else "accepted_unavailable")
    assert owner.screenState["question_recovery"] == (
        {} if answer_seen else {"action": "refresh", "request_id": client_id})
    assert not owner.screenState["unconfirmed_question"]
    assert not owner.reviewUnconfirmedQuestion(client_id)
    owner.transport.question.assert_called_once()


def test_post_accepted_history_failure_is_distinct_from_unconfirmed_delivery(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.timeline.side_effect = SessionError('offline')
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted_unavailable'
    assert owner.state['conversation'] == []
    assert owner.screenState["question_recovery"] == {"action": "refresh"}
    assert not owner.reviewUnconfirmedQuestion(owner._question_receipt["client_message_id"])
    profile = backend.cfg.active_profile_id
    backend.cfg.active_profile_id = "another-profile"
    assert not owner.screenState["question_recovery"]
    backend.cfg.active_profile_id = profile
    owner.transport.timeline.side_effect = None
    owner.refresh(True)
    backend.jobs.pop()()
    assert owner.state["question_status"] == "accepted"
    assert not owner.screenState["question_recovery"]
    owner.transport.question.assert_called_once()


def test_profile_or_background_invalidation_discards_late_question_result(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.sendQuestion('Question')
    work = backend.jobs.pop()
    owner.setForeground(False)
    work()
    assert owner.state['conversation'] == [] and owner.state['question_status'] == ''
    assert not owner.state['session_id']


def test_reference_is_frozen_in_the_question_and_not_inferred_from_visible_text(controller):
    owner, backend = controller
    page = setup_composer(owner)
    owner._timeline = page
    row = page['entries'][0]
    owner.selectEntry('s1', row['entry_id'])
    assert owner.sendQuestion('What about that?')
    backend.jobs.pop()()
    request = owner.transport.question.call_args.args[1]
    assert request['selected'] == {'kind': 'selected_entry', 'session_id': 's1', 'entry_id': row['entry_id']}
    assert owner.state['selection'] == {}


def test_context_change_after_acceptance_cannot_present_an_answer_in_another_session(controller):
    owner, backend = controller
    setup_composer(owner)
    new = deepcopy(owner._session)
    new['session_id'] = 'replacement-session'
    new['broadcast']['session']['session_id'] = new['session_id']
    owner.transport.active.return_value = {'success': True, 'session': new}
    owner.sendQuestion('A question')
    backend.jobs.pop()()
    assert owner.state['conversation'] == [] and owner.state['session_id'] == ''
    assert owner.state['question_status'] == 'accepted_unavailable'
    owner.transport.question.assert_called_once()


def test_selection_expiry_withdraws_the_reference_before_another_touch_can_submit_old_draft(controller):
    owner, _ = controller
    setup_composer(owner)
    host = clock_fixture(owner)
    grant = owner._session['broadcast']['native_delivery']['admissions'][0]
    grant['source_expires_at'] = '2026-10-20T00:00:05Z'
    owner.selectMoment('s1', 'm1')
    assert owner.state['selection']['moment_id'] == 'm1'
    invalidated = Mock()
    owner.selectionInvalidated.connect(invalidated)
    host.tick = 6
    owner._expire()
    assert owner.state['selection'] == {}
    invalidated.assert_called_once()


def test_flow_fallback_does_not_reopen_an_expired_dialogue_reference(controller):
    owner, backend = controller
    setup_composer(owner)
    host = clock_fixture(owner)
    wire = owner._session["broadcast"]
    wire["dj_moments"][0]["type"] = "artist"
    wire["native_delivery"]["admissions"][0]["display_expires_at"] = "2026-10-20T00:00:05Z"
    assert owner.selectMoment("s1", "m1")
    host.tick = 5
    assert not owner.sendQuestion("An expired follow-up")
    assert not backend.jobs
    owner._expire()
    assert owner.state["moments"][0]["current"] is False
    assert not owner.selectMoment("s1", "m1")


def test_history_moment_rows_never_become_current_conversation_bubbles(controller):
    owner, backend = controller
    page = setup_composer(owner)
    moment = deepcopy(timeline_fixture()['entries'][0])
    moment.update(session_id='s1', entry_id='unrelated-history-moment', order=3)
    page['entries'].append(moment)
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert {row['kind'] for row in owner.state['conversation']} == {'conversation_user', 'conversation_dj'}
    assert owner.state['question_status'] == 'accepted'


def load_flow_feedback_answer(owner, backend):
    page = setup_composer(owner)
    owner.transport.capabilities.return_value = {"success": True, **deepcopy(owner._caps)}
    owner.refresh()
    backend.jobs.pop()()
    owner.poll()
    backend.jobs.pop()()
    owner.backend._copy_ask_dj_feedback = Mock(return_value=True)
    owner.backend.openFeedbackIssue = Mock(return_value=True)
    return page["entries"][1]


def test_active_flow_feedback_copies_only_after_intent_and_opens_a_blank_draft(controller):
    owner, backend = controller
    row = load_flow_feedback_answer(owner, backend)
    assert owner.screenState["retained_conversation_actions_available"]
    assert not owner.beginReplyFeedback("different-session", row["entry_id"])
    assert owner.beginReplyFeedback(row["session_id"], row["entry_id"])
    assert owner.replyFeedbackAnswer == row["text"]
    backend._copy_ask_dj_feedback.assert_not_called()
    backend.openFeedbackIssue.assert_not_called()
    assert owner.copyReplyFeedback("details", "An edited excerpt")
    backend._copy_ask_dj_feedback.assert_called_once_with("details", "An edited excerpt")
    assert owner.openReplyFeedbackIssue()
    backend.openFeedbackIssue.assert_called_once_with("ask_dj")
    owner.clearReplyFeedback()
    assert not owner.replyFeedbackAnswer and not owner.copyReplyFeedback("", "Old excerpt")


def test_only_confirmed_active_flow_question_and_answer_can_fill_a_draft(controller):
    owner, backend = controller
    load_flow_feedback_answer(owner, backend)
    assert {row["role"] for row in owner._retained_flow} == {"user", "assistant"}
    for row in owner._retained_flow:
        args = (row["session_id"], row["entry_id"], row["turn_id"], row["text"])
        assert owner.retainedConversationDraft(*args) == row["text"]
        assert not owner.retainedConversationDraft("another-session", *args[1:])
        assert not owner.retainedConversationDraft(args[0], "another-entry", *args[2:])
        assert not owner.retainedConversationDraft(*args[:2], "another-turn", args[3])
        assert not owner.retainedConversationDraft(*args[:3], "Another body")
    assert not backend.jobs
    owner.transport.question.assert_not_called()


@pytest.mark.parametrize("change", [
    "expired", "withdrawn", "different_role", "different_input", "replaced_turn", "profile",
    "history_only", "missing_window", "no_composer", "selection", "offline",
])
def test_retained_message_cannot_fill_the_draft_after_authority_changes(controller, change):
    owner, backend = controller
    row = load_flow_feedback_answer(owner, backend)
    selected = next(entry for entry in owner._retained_flow if entry["entry_id"] == row["entry_id"])
    args = (row["session_id"], row["entry_id"], row["turn_id"], row["text"])
    if change == "expired":
        selected["retained_until"] = "2020-01-01T00:00:00Z"
    elif change == "withdrawn":
        selected["state"] = "source_withdrawn"
    elif change == "different_role":
        selected["role"] = "user"
    elif change == "different_input":
        selected["input_type"] = "unknown"
    elif change == "replaced_turn":
        selected["turn_id"] = "another-turn"
    elif change == "profile":
        backend.cfg.active_profile_id = "different-profile"
    elif change == "history_only":
        owner._timeline = {"session": {"session_id": row["session_id"]}, "entries": [selected]}
        owner._retained_flow = []
    elif change == "missing_window":
        owner._flow_window = None
    elif change == "no_composer":
        owner._caps["capabilities"]["ask_dj_contextual_dialogue"] = False
    elif change == "selection":
        assert owner.selectFlowEntry(row["session_id"], row["entry_id"])
    elif change == "offline":
        owner._connection_offline = True
    assert not owner.retainedConversationDraft(*args)
    assert not backend.jobs
    owner.transport.question.assert_not_called()


@pytest.mark.parametrize("change", ["expired", "withdrawn", "changed_body", "owner", "view", "unavailable"])
def test_flow_feedback_does_not_export_after_original_answer_loses_authority(controller, change):
    owner, backend = controller
    row = load_flow_feedback_answer(owner, backend)
    assert owner.beginReplyFeedback(row["session_id"], row["entry_id"])
    selected = next(entry for entry in owner._retained_flow if entry["entry_id"] == row["entry_id"])
    if change == "expired":
        selected["retained_until"] = "2020-01-01T00:00:00Z"
    elif change == "withdrawn":
        selected["state"] = "source_withdrawn"
    elif change == "changed_body":
        selected["text"] = "Another answer"
    elif change == "owner":
        backend.cfg.active_profile_id = "different-profile"
    elif change == "view":
        owner.setViewActive(False)
    elif change == "unavailable":
        owner._connection_offline = True
    assert not owner.replyFeedbackAnswer
    assert not owner.copyReplyFeedback("", "A stale copy")
    assert not owner.openReplyFeedbackIssue()
    backend._copy_ask_dj_feedback.assert_not_called()
    backend.openFeedbackIssue.assert_not_called()


def test_large_draft_and_shared_or_guest_mapping_never_send(controller):
    owner, backend = controller
    setup_composer(owner)
    assert not owner.sendQuestion('x' * 4001)
    backend.cfg.active_profile_privacy_mode = 'shared'
    assert not owner.sendQuestion('Question')
    backend.cfg.active_profile_privacy_mode = 'private'
    backend.cfg.active_profile_type = 'guest'
    assert not owner.sendQuestion('Question')
    backend.cfg.active_profile_type = 'household'
    assert not owner.state['composer_available']
    assert not owner.sendQuestion('Question')
    owner.transport.question.assert_not_called()


@pytest.mark.parametrize('changes', [{'role':'user'}, {'text':{'unsafe':'object'}}, {'input_type':'unknown'}, {'turn_id':None}])
def test_malformed_history_role_or_body_never_becomes_a_confirmed_answer(controller, changes):
    owner, backend = controller
    page = setup_composer(owner)
    page['entries'][1].update(changes)
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted_unavailable'
    assert owner.state['conversation'] == []


def test_older_conversation_rows_are_not_mistaken_for_the_new_question_receipt(controller):
    owner, backend = controller
    page = setup_composer(owner)
    original = owner.transport.question.side_effect
    def accepted_without_new_archive(binding, request):
        response = original(binding, request)
        response['conversation']['entry_ids'] = []
        for row in page['entries']:
            row['client_message_id'] = 'a-different-older-question'
        return response
    owner.transport.question.side_effect = accepted_without_new_archive
    owner.sendQuestion('New question')
    backend.jobs.pop()()
    assert owner.state['conversation']  # valid older history remains visible as history
    assert owner.state['question_status'] == 'accepted_unavailable'
    owner.transport.question.assert_called_once()


def test_acceptance_status_from_an_earlier_session_does_not_follow_replacement(controller):
    owner, backend = controller
    setup_composer(owner)
    owner._question_status = 'accepted'
    replacement = deepcopy(owner._session)
    replacement['session_id'] = 'replacement'
    replacement['broadcast']['session']['session_id'] = replacement['session_id']
    owner.transport.active.return_value = {'success':True,'session':replacement}
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['session_id'] == 'replacement' and owner.state['question_status'] == ''
    assert owner.state['conversation'] == []


def test_refresh_and_end_remain_available_during_a_question_and_late_reply_cannot_revive_session(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.end = Mock()
    assert owner.sendQuestion('A deliberate question')
    question = backend.jobs.pop()
    assert owner.questionBusy and not owner.busy
    owner.refresh()
    read = backend.jobs.pop()
    assert owner.busy and not owner.lifecycleBusy
    owner.end('s1')
    end = backend.jobs.pop()
    assert owner.lifecycleBusy
    owner.end('s1')
    assert not backend.jobs  # no repeated lifecycle write
    owner.transport.active.return_value = {'success': True, 'session': None}
    end()
    read()
    question()
    assert not owner.state['session_id'] and owner.state['conversation'] == []
    assert owner.state['question_status'] == '' and not owner.questionBusy
    owner.transport.end.assert_called_once()
    owner.transport.question.assert_not_called()  # revoked before dispatch


@pytest.mark.parametrize('question_first', [True, False])
def test_concurrent_refresh_is_reconciled_by_a_read_without_reposting(controller, question_first):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    assert owner.sendQuestion('One question')
    question = backend.jobs.pop()
    owner.refresh()
    read = backend.jobs.pop()
    for job in [question, read] if question_first else [read, question]:
        job()
    assert len(backend.jobs) == 1  # one new read after both snapshots, no write replay
    backend.jobs.pop()()
    assert not backend.jobs and owner.state['session_id'] == 's1'
    assert len(owner.state['conversation']) == 2
    owner.transport.question.assert_called_once()
    assert not owner.questionBusy and not owner.busy


@pytest.mark.parametrize('withdrawal', ['replacement', 'capability', 'expiry', 'end_failure'])
def test_late_question_cannot_restore_withdrawn_authority(controller, withdrawal):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    if withdrawal == 'expiry':
        host = clock_fixture(owner)
        grant = owner._session['broadcast']['native_delivery']['admissions'][0]
        grant['source_expires_at'] = '2026-10-20T00:00:05Z'
        owner.selectMoment('s1', 'm1')
    owner.sendQuestion('One question')
    question = backend.jobs.pop()
    if withdrawal == 'expiry':
        host.tick = 6
        owner._expire()
    elif withdrawal == 'end_failure':
        owner.transport.end = Mock(side_effect=SessionError('uncertain'))
        owner.end('s1')
        backend.jobs.pop()()
    else:
        if withdrawal == 'replacement':
            replacement = deepcopy(owner._session)
            replacement['session_id'] = 'replacement'
            replacement['broadcast']['session']['session_id'] = 'replacement'
            owner.transport.active.return_value = {'success': True, 'session': replacement}
        else:
            owner.transport.capabilities.return_value = {'capabilities': {}, 'contract_versions': {}}
        owner.refresh()
        backend.jobs.pop()()
    before = deepcopy(owner.state)
    question()
    assert owner.state == before
    assert not owner.questionBusy and not backend.jobs
    owner.transport.question.assert_not_called()


def test_real_worker_pools_allow_end_to_complete_before_blocked_question_returns(controller):
    # Run in a fresh Qt process: unrelated backend tests leave native timers alive.
    import os
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from PySide6.QtCore import QCoreApplication
    from PySide6.QtTest import QTest

    if not os.environ.get("PI_SESSION_WORKER_PROBE"):
        env = {**os.environ, "PI_SESSION_WORKER_PROBE": "1"}
        completed = subprocess.run([sys.executable, "-m", "pytest", __file__ + "::test_real_worker_pools_allow_end_to_complete_before_blocked_question_returns", "-q"], env=env, capture_output=True, text=True, timeout=20, check=False)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        return
    owner, backend = controller
    setup_composer(owner)
    entered, release, ended = Event(), Event(), Event()
    original = owner.transport.question.side_effect
    def blocking_question(binding, value):
        entered.set()
        assert release.wait(3)
        return original(binding, value)
    def end(binding, value):
        ended.set()
    owner.transport.question.side_effect = blocking_question
    owner.transport.end = Mock(side_effect=end)
    owner.transport.active.return_value = {'success': True, 'session': None}
    with ThreadPoolExecutor(max_workers=1) as questions, ThreadPoolExecutor(max_workers=2) as controls:
        backend._question_executor = questions
        backend._session_executor = controls
        try:
            assert owner.sendQuestion('Question')
            assert entered.wait(1)
            owner.end('s1')
            assert ended.wait(1), 'End must run before releasing the question'
            for _ in range(100):
                QCoreApplication.processEvents()
                if not owner.busy:
                    break
                QTest.qWait(5)
            assert not owner.busy and not owner.state['session_id']
            assert owner.questionBusy
        finally:
            release.set()
    QCoreApplication.processEvents()
    assert not owner.questionBusy and owner.state['conversation'] == []
    owner.transport.question.assert_called_once()
    owner.transport.end.assert_called_once()


def test_question_denial_revokes_a_concurrent_read_instead_of_reconciling_private_content(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.question.side_effect = SessionError('denied')
    owner.sendQuestion('One question')
    question = backend.jobs.pop()
    owner.refresh()
    read = backend.jobs.pop()
    question()
    read()
    assert not owner.state['session_id'] and not owner.state['conversation']
    assert owner.state['error'] == 'denied' and not backend.jobs
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize('question_first', [True, False])
def test_exact_receipt_reconciles_after_concurrent_refresh_and_notifies_only_once(controller, question_first):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    confirmed = Mock()
    owner.questionConfirmed.connect(confirmed)
    owner.sendQuestion('One deliberate question')
    question = backend.jobs.pop()
    owner.refresh()
    read = backend.jobs.pop()
    for job in [question, read] if question_first else [read, question]:
        job()
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted'
    confirmed.assert_called_once_with(owner.state['conversation'][1]['entry_id'])
    owner.refresh()
    backend.jobs.pop()()
    assert confirmed.call_count == 1
    owner.transport.question.assert_called_once()


def test_accepted_receipt_survives_unavailable_history_until_exact_fresh_read(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.timeline.side_effect = SessionError('offline')
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted_unavailable'
    owner.transport.timeline.side_effect = None
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted'
    owner.transport.question.assert_called_once()


@pytest.mark.parametrize('mutation', ['client', 'turn', 'session', 'partial', 'voice', 'empty'])
def test_fresh_history_cannot_confirm_a_receipt_with_wrong_identity_or_incomplete_text(controller, mutation):
    owner, backend = controller
    page = setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.timeline.side_effect = SessionError('offline')
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    owner.transport.timeline.side_effect = None
    if mutation == 'partial':
        page['entries'] = page['entries'][:1]
    else:
        key, value = {'client': ('client_message_id', 'another-client'), 'turn': ('turn_id', 'another-turn'),
            'session': ('session_id', 'another-session'), 'voice': ('input_type', 'voice'), 'empty': ('text', '  ')}[mutation]
        page['entries'][1][key] = value
    confirmed = Mock()
    owner.questionConfirmed.connect(confirmed)
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted_unavailable'
    confirmed.assert_not_called()
    owner.transport.question.assert_called_once()


def test_confirmed_receipt_is_forgotten_at_original_retention_deadline(controller):
    owner, backend = controller
    page = setup_composer(owner)
    host = clock_fixture(owner)
    for row in page['entries']:
        row['retained_until'] = '2026-10-20T00:00:05Z'
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted'
    host.tick = 6
    owner._expire()
    assert not owner._question_receipt and owner.state['question_status'] == ''
    assert owner.state['conversation'] == []


def test_refetch_cannot_extend_confirmed_receipt_deadline(controller):
    owner, backend = controller
    page = setup_composer(owner)
    host = clock_fixture(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    for row in page['entries']:
        row['retained_until'] = '2026-10-20T00:00:05Z'
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    original_deadline = owner._question_receipt['retained_until']
    for row in page['entries']:
        row['retained_until'] = '2026-10-20T00:00:20Z'
    owner.refresh()
    backend.jobs.pop()()
    assert owner._question_receipt['retained_until'] == original_deadline
    host.tick = 6
    owner._expire()
    assert not owner._question_receipt and owner.state['question_status'] == ''


def test_unknown_delivery_cannot_be_confirmed_by_later_history_without_a_receipt(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    owner.transport.question.side_effect = SessionError('uncertain')
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    confirmed = Mock()
    owner.questionConfirmed.connect(confirmed)
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'uncertain'
    assert not owner._question_receipt
    confirmed.assert_not_called()
    owner.transport.question.assert_called_once()


def anchor_transport(owner, page, *, revision=None, reverse_receipt=False):
    tail = deepcopy(page)
    tail['entries'] = []
    anchor_calls = []
    def read(binding, sid, **kwargs):
        if kwargs.get('window') != 'anchor':
            return deepcopy(tail)
        anchor_calls.append(kwargs['anchor_entry_id'])
        response = deepcopy(page)
        if reverse_receipt and kwargs['anchor_entry_id'] == page['entries'][1]['entry_id']:
            response['entries'] = response['entries'][1:]
        response.update(window='anchor', anchor_entry_id=kwargs['anchor_entry_id'], window_limit=20,
            scanned_order_min=1, scanned_order_max=6, scan_complete=True,
            coverage='bounded_saved_entry_window', next_cursor=None)
        if revision:
            response['revision'] = revision
        return response
    owner.transport.timeline = Mock(side_effect=read)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    return tail, anchor_calls


def test_receipt_outside_tail_is_found_by_exact_anchor_and_revalidated_without_reposting(controller):
    owner, backend = controller
    page = setup_composer(owner)
    _, calls = anchor_transport(owner, page)
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert owner.state['question_status'] == 'accepted'
    assert len(owner.state['conversation']) == 2 and len(calls) == 1
    owner.refresh()
    backend.jobs.pop()()
    assert len(owner.state['conversation']) == 2 and len(calls) == 2
    owner.transport.question.assert_called_once()
    # Withdrawal is authoritative; old anchored prose cannot survive revalidation.
    owner.transport.timeline.side_effect = SessionError('denied')
    owner.refresh()
    backend.jobs.pop()()
    assert not owner.state['session_id'] and not owner.state['conversation']


def test_receipt_array_order_is_not_assumed_to_be_timeline_order(controller):
    owner, backend = controller
    page = setup_composer(owner)
    original = owner.transport.question.side_effect
    def answer(binding, request):
        result = original(binding, request)
        result['conversation']['entry_ids'].reverse()
        return result
    owner.transport.question.side_effect = answer
    _, calls = anchor_transport(owner, page, reverse_receipt=True)
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert calls == [page['entries'][1]['entry_id'], page['entries'][0]['entry_id']]
    assert owner.state['question_status'] == 'accepted'


def test_anchor_and_tail_with_different_revision_are_never_combined_or_confirmed(controller):
    owner, backend = controller
    page = setup_composer(owner)
    _, calls = anchor_transport(owner, page, revision='a-new-revision')
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    assert owner.state['conversation'] == [] and owner.state['question_status'] == 'accepted_unavailable'
    owner.refresh()
    backend.jobs.pop()()
    assert len(calls) == 1  # failed discovery is bounded; tail revalidation remains available


@pytest.mark.parametrize('fault', ['withdrawn', 'missing_limit', 'wrong_anchor', 'bad_scan'])
def test_bad_or_withdrawn_anchor_never_becomes_a_receipt_or_repeating_probe(controller, fault):
    owner, backend = controller
    page = setup_composer(owner)
    _, calls = anchor_transport(owner, page)
    read = owner.transport.timeline.side_effect
    def broken(binding, sid, **kwargs):
        response = read(binding, sid, **kwargs)
        if kwargs.get('window') == 'anchor':
            if fault == 'withdrawn':
                raise SessionError('unavailable')
            if fault == 'missing_limit':
                response.pop('window_limit')
            elif fault == 'wrong_anchor':
                response['anchor_entry_id'] = 'other-id'
            else:
                response['scanned_order_max'] = False
        return response
    owner.transport.timeline.side_effect = broken
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['conversation'] == [] and owner.state['question_status'] == 'accepted_unavailable'
    assert len(calls) == 1
    owner.transport.question.assert_called_once()


def test_active_session_can_open_full_history_from_beginning_without_a_write(controller):
    owner, backend = controller
    setup_composer(owner)
    owner.readCurrentHistory()
    backend.jobs.pop()()
    owner.transport.timeline.assert_called_once_with(owner.transport.binding(), 's1', window=None, cursor='')
    assert owner.state['timeline']['entries'] and owner.state['timeline']['session']['session_id'] == 's1'
    owner.transport.question.assert_not_called()


@pytest.mark.parametrize('collision', [False, True])
def test_only_same_revision_canonical_ordered_rows_are_merged_from_tail_and_anchor(controller, collision):
    owner, backend = controller
    page = setup_composer(owner)
    tail, _ = anchor_transport(owner, page)
    unrelated = deepcopy(page['entries'][0])
    unrelated.update(entry_id='unrelated-newer-entry', order=1 if collision else 10, turn_id='unrelated-turn')
    tail['entries'] = [unrelated]
    owner.sendQuestion('Question')
    backend.jobs.pop()()
    if collision:
        assert not owner.state['conversation'] and owner.state['question_status'] == 'accepted_unavailable'
    else:
        assert [row['order'] for row in owner.state['conversation']] == [1, 2, 10]
        assert owner.state['question_status'] == 'accepted'


@pytest.mark.parametrize('operation', ['question', 'refresh'])
@pytest.mark.parametrize('stage', ['active', 'tail', 'anchor'])
@pytest.mark.parametrize('withdrawal', ['foreground', 'profile', 'end'])
def test_conversation_read_stops_between_requests_when_its_authority_is_withdrawn(controller, stage, withdrawal, operation):
    owner, backend = controller
    page = setup_composer(owner)
    owner.transport.capabilities.return_value = deepcopy(owner._caps)
    if operation == 'refresh':
        owner.sendQuestion('Earlier explicit question')
        backend.jobs.pop()()
        assert owner.state['question_status'] == 'accepted'
    previous_conversation = deepcopy(owner.state["conversation"])
    active_response = deepcopy(owner.transport.active.return_value)
    reads = []

    def withdraw():
        if withdrawal == 'foreground':
            owner.setForeground(False)
        elif withdrawal == 'profile':
            backend.cfg.active_profile_id = 'different-profile'
        else:
            owner.end('s1')

    def active(binding):
        if stage == 'active':
            withdraw()
        return deepcopy(active_response)

    def timeline(binding, sid, **kwargs):
        reads.append(kwargs.get('window', 'tail'))
        result = deepcopy(page)
        if kwargs.get('window') != 'anchor':
            result['entries'] = []
            if stage == 'tail':
                withdraw()
        else:
            result['entries'] = result['entries'][:1]
            result.update(window='anchor', anchor_entry_id=kwargs['anchor_entry_id'],
                window_limit=20, scanned_order_min=1, scanned_order_max=6, scan_complete=True,
                coverage='bounded_saved_entry_window', next_cursor=None)
            if stage == 'anchor':
                withdraw()
        return result

    owner.transport.active.side_effect = active
    owner.transport.timeline.side_effect = timeline
    if operation == 'question':
        owner.sendQuestion('One explicit question')
    else:
        owner.refresh()
    backend.jobs.pop()()
    assert reads == {'active': [], 'tail': ['tail'], 'anchor': ['tail', 'anchor']}[stage]
    if withdrawal == 'end':
        # Existing retained rows remain until End completes; no late read replaces them.
        assert owner.state['conversation'] == previous_conversation
    else:
        assert not owner.state['conversation']
    assert not owner.state['current_reply']
    owner.transport.question.assert_called_once()
