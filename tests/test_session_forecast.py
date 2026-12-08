"""Pinned pure producer projection and closed text-only Pi consumption."""
import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest

from djconnect_pi.session_current_reply import (
    current_forecast_reply,
    forecast_queue_notice,
    observed_queue_offer,
    reply_valid,
)
from djconnect_pi.session_forecast import ForecastReceiver, projection
from djconnect_pi.session_projection import session_playback, timestamp

ROOT = Path(__file__).parent / 'fixtures/session_core'
RAW = (ROOT / 'forecast-v1.json').read_bytes()
FRAMES = json.loads(RAW)
CAPS = {'capabilities': {'session_forecast': True}, 'contract_versions': {'session_forecast': 1}}


def session(frame):
    value = frame['projection']
    return {'session_id': value['session_id'], 'runtime_state': 'active',
        'selected_mood': 'groove', 'mood_revision': 0, 'selected_presence': 'balanced', 'presence_revision': 0,
        'dj_persona': frame['persona'], 'persona_revision': 0, 'locale': frame['locale'], 'broadcast': {
        'session': {'session_id': value['session_id']}, 'session_forecast': deepcopy(value),
        'playback': {'state': 'playing', 'item_id': value['current_anchor']['item_id'],
                     'title': 'Observed track', 'source_url': value['current_anchor']['source_url'],
                     'updated_at': value['issued_at']}}}


def test_producer_fixture_provenance():
    assert hashlib.sha256(RAW).hexdigest() == json.loads((ROOT / 'forecast-provenance.json').read_text())['sha256']
    assert len(FRAMES) == 20


def test_current_ask_dj_forecast_reply_uses_the_active_projection_until_it_changes():
    frame = FRAMES[0]
    current = session(frame)
    now = frame["now"]
    response = {
        "history_persisted": False, "text_source": "qualified_private_projection",
        "action": "none", "is_generated_text": False, "intent": {"intent": "session_forecast_information"},
        "text": "Forecast plus the current queue",
        "session_forecast": deepcopy(current["broadcast"]["session_forecast"]),
    }
    receipt = {"history_scope": "private_ephemeral", "entry_ids": [], "turn_id": "forecast-reply"}
    request = {"session_id": current["session_id"], "text": "Show the forecast", "client_message_id": "forecast-turn"}

    reply = current_forecast_reply(response, receipt, request, current, CAPS, now=now, language="en")

    assert reply["text"] == frame["projection"]["summary"]
    assert reply_valid(reply, current, now=now, caps=CAPS)
    current["broadcast"]["session_forecast"]["revision"] += 1
    assert not reply_valid(reply, current, now=now, caps=CAPS)
    assert not current_forecast_reply(response, receipt, request, current, CAPS, now=now, language="en")


@pytest.mark.parametrize("state", ["empty", "expired", "withdrawn"])
def test_current_ask_dj_forecast_exports_no_unadmitted_queue_or_withdrawn_content(state):
    frame = FRAMES[0]
    current = session(frame)
    wire = current["broadcast"]["session_forecast"]
    wire["state"] = state
    response = {
        "history_persisted": False, "text_source": "qualified_private_projection",
        "action": "none", "is_generated_text": False, "intent": {"intent": "session_forecast_information"},
        "text": "No forecast followed by queue prose", "session_forecast": deepcopy(wire),
    }
    receipt = {"history_scope": "private_ephemeral", "entry_ids": [], "turn_id": "forecast-reply"}
    request = {"session_id": current["session_id"], "text": "Show the forecast", "client_message_id": "forecast-turn"}

    reply = current_forecast_reply(response, receipt, request, current, CAPS, now=frame["now"], language="nl")

    if state == "withdrawn":
        assert not reply
    else:
        assert reply["text"] == "Er is geen actuele Horizon voor deze sessie."
        assert not reply["requires_spotify_attribution"]
        wire["revision"] += 1
        assert not reply_valid(reply, current, now=frame["now"], caps=CAPS)


def test_current_ask_dj_forecast_requires_confirmed_absence_outside_a_session():
    response = {
        "history_persisted": False, "text_source": "qualified_private_projection",
        "action": "none", "is_generated_text": False, "intent": {"intent": "session_forecast_information"},
        "text": "No current session followed by queue prose", "session_forecast": None,
    }
    receipt = {"history_scope": "private_ephemeral", "entry_ids": [], "turn_id": "forecast-reply"}
    request = {"session_id": "", "text": "Show the forecast", "client_message_id": "forecast-turn"}
    frame = FRAMES[0]
    now = frame["now"]

    reply = current_forecast_reply(response, receipt, request, {}, CAPS, now=now, language="nl")

    assert reply["text"] == "Er is geen actieve DJ-sessie met een Horizon."
    assert reply_valid(reply, {}, now=now, caps=CAPS)
    assert not reply_valid(reply, session(frame), now=now, caps=CAPS)
    assert not current_forecast_reply(response, receipt, request, session(frame), CAPS, now=now, language="nl")
    response.pop("session_forecast")
    assert not current_forecast_reply(response, receipt, request, {}, CAPS, now=now, language="nl")


def test_forecast_queue_choices_use_only_the_owned_observation_through_its_deadline():
    now = datetime(2026, 12, 3, 18, tzinfo=UTC).timestamp()
    uri = "spotify:track:0000000000000000000001"
    actions = [{"id": f"queue:{position}:{uri}", "kind": "track", "uri": uri, "title": "Repeat",
                "queue_position": position, "result_set_id": "queue-offer", "action_id": f"occurrence-{position}"}
               for position in (1, 3)]
    response = {
        "result_set": {"schema_version": 1, "result_set_id": "queue-offer", "expires_in": 60, "items": actions},
        "items": actions, "playback_actions": actions,
        "queue_observation": {"schema_version": 1, "state": "partial", "owner_profile_id": "owner",
                              "coverage": "bounded_provider_snapshot", "as_of": "2026-12-03T18:00:00Z",
                              "valid_until": "2026-12-03T18:00:20Z"},
    }
    reply = {"reply_id": "forecast-reply", "forecast_reference": {}}

    offer = observed_queue_offer(response, reply, "owner", now=now)

    assert offer["deadline"] == now + 20
    assert list(offer["choices"]) == ["occurrence-1", "occurrence-3"]
    assert not observed_queue_offer(response, reply, "other-owner", now=now)
    assert not observed_queue_offer(response, reply, "owner", now=now + 20)
    response["result_set"]["items"] = actions[:1]
    assert not observed_queue_offer(response, reply, "owner", now=now)


@pytest.mark.parametrize(("state", "key"), [
    ("known_empty", "session_forecast_queue_empty"), ("unavailable", "session_forecast_queue_unavailable"),
    ("unsupported", "session_forecast_queue_unsupported"), ("stale", None), ("withdrawn", None),
])
def test_forecast_queue_notice_distinguishes_fresh_empty_from_an_unavailable_queue(state, key):
    observed = "2026-12-03T18:00:00Z"
    now = timestamp(observed)
    response = {"items": [], "playback_actions": [],
                "queue_observation": {"schema_version": 1, "state": state, "owner_profile_id": "owner",
                                      "coverage": "bounded_provider_snapshot", "as_of": observed,
                                      "valid_until": "2026-12-03T18:00:20Z"}}
    reply = {"reply_id": "forecast-reply", "forecast_reference": {}}
    assert forecast_queue_notice(response, reply, "owner", now=now) == (
        {"key": key, "deadline": now + 20} if key else {}
    )
    assert not forecast_queue_notice(response, reply, "other-owner", now=now)
    assert not forecast_queue_notice(response, reply, "owner", now=now + 20)
    response["items"] = [{"kind": "track"}]
    assert not forecast_queue_notice(response, reply, "owner", now=now)


@pytest.mark.parametrize('frame', FRAMES)
def test_exact_server_text_roles_and_links_survive_without_media(frame):
    value = projection(session(frame), CAPS, frame['now'])
    assert value['summary'] == frame['projection']['summary']
    assert [(row['title'], row['text'], row['claim_type']) for row in value['sections']] == [(row['title'], row['text'], row['claim_type']) for row in frame['projection']['sections']]
    assert value['source_url'] == frame['projection']['current_anchor']['source_url']
    assert 'imagery' not in value


def test_current_horizon_metadata_requires_the_admitted_playing_item_and_source():
    frame = FRAMES[0]
    current = session(frame)
    playback = current["broadcast"]["playback"]
    playback["artist"] = "Confirmed artist"
    receiver = ForecastReceiver()
    receiver.receive(current, CAPS, frame["now"])

    def snapshot():
        return receiver.snapshot(session_id=current["session_id"], playback=session_playback(current))

    assert snapshot()["now_playing"] == {"title": "Observed track", "artist": "Confirmed artist"}
    for changed in (
        {"state": "paused"}, {"artist": " "}, {"title": ""}, {"item_id": "other-item"}, {"source_url": ""},
        {"source_url": "https://open.spotify.com/track/" + "a" * 22},
    ):
        observed = session_playback(current)
        scope = {"session_id": current["session_id"], "playback": {**observed, **changed}}
        assert "now_playing" not in receiver.snapshot(**scope)
    assert "now_playing" not in receiver.snapshot(session_id="other-session", playback=session_playback(current))

    playback["title"] = "Confirmed title correction"
    receiver.receive(current, CAPS, frame["now"])
    assert snapshot()["now_playing"]["title"] == "Confirmed title correction"
    assert snapshot()["sections"] == receiver.snapshot()["sections"]
    assert receiver.expire(receiver.deadline)
    assert "now_playing" not in snapshot()


def test_horizon_hides_the_track_bound_forecast_while_paused_and_restores_its_original_lease():
    frame = FRAMES[0]
    current = session(frame)
    now = frame['now']
    receiver = ForecastReceiver()

    def observe(state, observed_at):
        current['broadcast']['playback']['state'] = state
        receiver.receive(current, CAPS, observed_at)
        return receiver.snapshot(session_id=current['session_id'], playback=session_playback(current))

    original = observe('playing', now)
    assert original['sections'] and original['source_url']
    assert observe('paused', now + 1) == {'state': 'empty', 'sections': []}
    assert observe('playing', now + 2) == original

    unanchored = current['broadcast']['session_forecast']
    unanchored.pop('current_anchor')
    unanchored['sections'] = [row for row in unanchored['sections'] if row['id'] != 'current']
    unanchored['revision'] += 1
    assert observe('paused', now + 3)['sections']


def test_horizon_track_handoff_only_keeps_direction_until_its_original_deadline():
    frame = FRAMES[0]
    now = frame["now"]
    before = session(frame)
    forecast = before["broadcast"]["session_forecast"]
    receiver = ForecastReceiver()
    owner = ("owner",)
    receiver.receive(before, CAPS, now, owner_scope=owner)
    deadline = receiver.deadline
    change_time = deadline - 3
    after = deepcopy(before)
    after["broadcast"]["playback"]["item_id"] = "next-item"
    del after["broadcast"]["session_forecast"]
    receiver.receive(after, CAPS, change_time, owner_scope=owner)

    def snapshot(at, scope=owner):
        return receiver.snapshot(session_id=before["session_id"], owner_scope=scope, now=at)

    held = snapshot(change_time)
    assert held["handoff_pending"] and not held["sections"] and "source_url" not in held
    assert [row["id"] for row in held["previous_direction"]] == ["guidance", "aim"]
    assert not snapshot(change_time, ("another-owner",)).get("handoff_pending")
    receiver.receive(after, CAPS, deadline - 1, owner_scope=owner)
    assert receiver.expire_handoff(owner, deadline)
    assert snapshot(deadline)["handoff_pending"] and not snapshot(deadline).get("previous_direction")
    assert not snapshot(change_time + 15).get("handoff_pending")

    fresh = deepcopy(forecast)
    fresh["revision"] += 1
    fresh["current_anchor"]["item_id"] = "next-item"
    fresh["issued_at"] = datetime.fromtimestamp(change_time, UTC).isoformat()
    fresh["valid_until"] = datetime.fromtimestamp(deadline + 15, UTC).isoformat()
    after["broadcast"]["session_forecast"] = fresh
    receiver.receive(after, CAPS, deadline + 1, owner_scope=owner)
    assert snapshot(deadline + 1)["sections"] and not snapshot(deadline + 1).get("handoff_pending")


@pytest.mark.parametrize("reason", ["owner", "paused", "capability", "style", "explicit"])
def test_horizon_track_handoff_requires_the_same_scope_and_an_omitted_forecast(reason):
    frame = FRAMES[0]
    before = session(frame)
    owner = ("owner",)
    receiver = ForecastReceiver()
    receiver.receive(before, CAPS, frame["now"], owner_scope=owner)
    after = deepcopy(before)
    after["broadcast"]["playback"]["item_id"] = "next-item"
    previous = after["broadcast"].pop("session_forecast")
    caps = CAPS
    if reason == "owner":
        owner = ("new-owner",)
    elif reason == "paused":
        after["broadcast"]["playback"]["state"] = "paused"
    elif reason == "capability":
        caps = {}
    elif reason == "style":
        after.update(dj_persona="club_dj", persona_revision=1)
    else:
        after["broadcast"]["session_forecast"] = {**previous, "state": "withdrawn"}
    receiver.receive(after, caps, frame["now"] + 1, owner_scope=owner)
    result = receiver.snapshot(session_id=before["session_id"], owner_scope=owner, now=frame["now"] + 1)
    assert not result.get("handoff_pending") and not result.get("previous_direction")


def test_expired_same_revision_cannot_be_revived_or_renewed():
    frame = FRAMES[0]; current = session(frame); now = frame['now']; owner = ForecastReceiver()
    owner.receive(current, CAPS, now)
    assert owner.expire(now + 120)
    owner.receive(current, CAPS, now)  # deliberately rolled-back caller clock
    assert not owner.snapshot()['sections']
    fresh = deepcopy(current); fresh['broadcast']['session_forecast']['revision'] += 1
    owner.receive(fresh, CAPS, now)
    assert owner.snapshot()['sections']
    owner.receive(current, CAPS, now)
    assert not owner.snapshot()['sections']  # revision rollback is not a new grant


def test_same_revision_deadline_is_not_extended():
    frame = FRAMES[0]; current = session(frame); now = frame['now']; owner = ForecastReceiver()
    owner.receive(current, CAPS, now)
    extended = deepcopy(current); p = extended['broadcast']['session_forecast']
    p['issued_at'] = '2026-10-20T02:46:00+00:00'; p['valid_until'] = '2026-10-20T02:48:00+00:00'
    owner.receive(extended, CAPS, now + 60)
    assert owner.expire(now + 120)
    assert not owner.snapshot()['sections']


@pytest.mark.parametrize('withdrawal', ['capability', 'session', 'anchor', 'roles', 'withdrawn', 'deadline', 'subscription'])
def test_withdrawal_and_malformed_projection_never_keep_text(withdrawal):
    frame = FRAMES[0]; current = session(frame); caps = deepcopy(CAPS); owner = ForecastReceiver()
    owner.receive(current, caps, frame['now'])
    p = current['broadcast']['session_forecast']
    if withdrawal == 'capability': caps['capabilities']['session_forecast'] = False
    if withdrawal == 'session': p['session_id'] = 'other'
    if withdrawal == 'anchor': current['broadcast']['playback']['item_id'] = 'other'
    if withdrawal == 'roles': p['sections'][1]['claim_type'] = 'current'
    if withdrawal == 'withdrawn': p['state'] = 'withdrawn'
    if withdrawal == 'subscription': current['broadcast']['broadcast'] = {'subscription_state': 'revoked'}
    if withdrawal == 'deadline': p['valid_until'] = '2026-10-20T03:00:00+00:00'
    owner.receive(current, caps, frame['now'])
    assert not owner.snapshot()['sections']


@pytest.mark.parametrize('change', ['mood','presence','persona','playback','locale','direction'])
def test_equal_forecast_revision_cannot_rebind_to_another_runtime_scope(change):
    frame=FRAMES[0];current=session(frame);owner=ForecastReceiver();now=frame['now']
    owner.receive(current,CAPS,now)
    assert owner.snapshot()['sections']
    changed=deepcopy(current)
    if change=='mood': changed.update(selected_mood='party',mood_revision=1)
    if change=='presence': changed.update(selected_presence='talkative',presence_revision=1)
    if change=='persona': changed.update(dj_persona='club_dj',persona_revision=1)
    if change=='locale': changed['locale']='nl' if current['locale']!='nl' else 'en'
    if change=='direction': changed['session_direction']={'direction':'synthetic-changed-direction'}
    if change=='playback':
        changed['broadcast']['playback']['item_id']='other-qualified-item'
        changed['broadcast']['session_forecast']['current_anchor']['item_id']='other-qualified-item'
    owner.receive(changed,CAPS,now)
    assert not owner.snapshot()['sections']
    # Restoring the old scope cannot revive a withdrawn same-revision frame either.
    owner.receive(current,CAPS,now)
    assert not owner.snapshot()['sections']
    changed['broadcast']['session_forecast']['revision']+=1
    owner.receive(changed,CAPS,now)
    assert owner.snapshot()['sections']


@pytest.mark.parametrize('field',['summary','body','title','order','state'])
def test_equal_revision_cannot_replace_immutable_forecast_content(field):
    frame=FRAMES[0];current=session(frame);owner=ForecastReceiver();now=frame['now']
    owner.receive(current,CAPS,now)
    p=current['broadcast']['session_forecast']
    if field=='summary': p['summary']='Different summary'
    if field=='body': p['sections'][0]['text']='Different body'
    if field=='title': p['sections'][0]['title']='Different title'
    if field=='order': p['sections'].reverse()
    if field=='state': p['state']='limited'
    owner.receive(current,CAPS,now)
    assert not owner.snapshot()['sections']


def test_old_forecast_with_new_scope_cannot_seed_equal_revision_recovery():
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    current['broadcast']['session_forecast']['revision']=2
    owner.receive(current,CAPS,now)
    changed=deepcopy(current);changed.update(dj_persona='club_dj',persona_revision=1)
    changed['broadcast']['session_forecast']['revision']=1
    owner.receive(changed,CAPS,now)
    changed['broadcast']['session_forecast']['revision']=2
    owner.receive(changed,CAPS,now)
    assert not owner.snapshot()['sections']
    changed['broadcast']['session_forecast']['revision']=3
    owner.receive(changed,CAPS,now)
    assert owner.snapshot()['sections']


def test_persona_revision_floor_is_observed_even_when_another_style_value_is_unknown():
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    owner.receive(current,CAPS,now)
    uncertain=deepcopy(current);uncertain.update(selected_mood=None,dj_persona=None,persona_revision=5)
    owner.receive(uncertain,CAPS,now)
    current['broadcast']['session_forecast']['revision']=8
    owner.receive(current,CAPS,now)  # Old Persona revision cannot bypass the independently observed floor.
    assert not owner.snapshot()['sections']
    current.update(dj_persona='club_dj',persona_revision=5)
    current['broadcast']['session_forecast']['revision']=9
    owner.receive(current,CAPS,now)
    assert owner.snapshot()['sections']


@pytest.mark.parametrize('field,counter,value',[('selected_mood','mood_revision','party'),('selected_presence','presence_revision','talkative'),('dj_persona','persona_revision','club_dj')])
def test_known_style_value_cannot_change_under_same_runtime_counter(field,counter,value):
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    owner.receive(current,CAPS,now)
    current[field]=value;current['broadcast']['session_forecast']['revision']=10
    owner.receive(current,CAPS,now)
    assert not owner.snapshot()['sections']
    current[counter]=1;current['broadcast']['session_forecast']['revision']=11
    owner.receive(current,CAPS,now)
    assert owner.snapshot()['sections']


def test_playback_progress_and_observation_ticks_do_not_rebind_forecast():
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    owner.receive(current,CAPS,now);before=owner.snapshot()
    current['broadcast']['playback'].update(position_ms=999,duration_ms=10000,
        updated_at='2026-10-20T02:45:01+00:00',state='paused')
    owner.receive(current,CAPS,now+1)
    assert owner.snapshot()==before


def test_unknown_scope_records_observed_forecast_floor_without_admitting_its_content():
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    owner.receive(current,CAPS,now)
    unknown=deepcopy(current);unknown['dj_persona']=None
    unknown['broadcast']['session_forecast']['revision']=5
    owner.receive(unknown,CAPS,now)
    for revision in (4,5):
        current['broadcast']['session_forecast']['revision']=revision
        owner.receive(current,CAPS,now)
        assert not owner.snapshot()['sections']
    current['broadcast']['session_forecast']['revision']=6
    owner.receive(current,CAPS,now)
    assert owner.snapshot()['sections']


@pytest.mark.parametrize('withdrawal',['expiry','capability','revision'])
def test_withdrawn_forecast_does_not_leave_old_prose_in_an_immutable_comparison_cache(withdrawal):
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    owner.receive(current,CAPS,now)
    body=frame['projection']['sections'][0]['text']
    assert body in json.dumps(vars(owner),ensure_ascii=False)
    if withdrawal=='expiry': owner.expire(now+120)
    elif withdrawal=='capability': owner.receive(current,{},now)
    else:
        current['broadcast']['session_forecast']['revision']=0
        owner.receive(current,CAPS,now)
    assert not owner.snapshot()['sections']
    assert body not in json.dumps(vars(owner),ensure_ascii=False)


@pytest.mark.parametrize('state',['expired','withdrawn','empty'])
def test_explicit_terminal_reads_keep_original_revision_and_state_without_renewing_text(state):
    frame=FRAMES[0];current=session(frame);now=frame['now'];owner=ForecastReceiver()
    owner.receive(current,CAPS,now)
    terminal=deepcopy(current);terminal['broadcast']['session_forecast']['state']=state
    for _ in range(2):
        owner.receive(terminal,CAPS,now)
        assert owner.snapshot()['state']==state
        assert not owner.snapshot()['sections']
        assert not owner.content_signature
    owner.receive(current,CAPS,now)
    assert not owner.snapshot()['sections']
    current['broadcast']['session_forecast']['revision']+=1
    owner.receive(current,CAPS,now)
    assert owner.snapshot()['sections']
