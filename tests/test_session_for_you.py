from unittest.mock import Mock

import pytest

from djconnect_pi.config import Config
from djconnect_pi.paired_websocket import PairedDenied, PairedReply
from djconnect_pi.session_for_you import (
    ForYouCard,
    decode_for_you,
    for_you_manual_supported,
    for_you_supported,
)
from djconnect_pi.session_transport import SessionError, SessionTransport


@pytest.fixture
def offer():
    options = [
        {"option_id": f"option-{index}", "action_id": f"mix-{index}", "label": genre, "genre": genre,
         "visual_recipe": {"schema_version": 1, "revision": 1, "variation_id": str(index),
                           "genre": genre, "mood": "groove", "persona": "home_dj",
                           "artistic_direction": direction, "illustrative_not_audio_analysis": True}}
        for index, (genre, direction) in enumerate((
            ("Jazz", "layered_dunes"), ("Soul", "misty_valley"), ("Disco", "mountain_horizon")))
    ]
    return {"schema_version": 1, "session_id": "session", "offer_id": "genre-offer", "mood_revision": 5,
            "visible": True, "state": "available", "title": "Voor jou", "intro": "Kies een mix.",
            "options": options, "automatic_playback": False, "actions_available": True, "expires_in": 20,
            "queue_effect": "replace_on_explicit_selection",
            "conversation_context": {"session_id": "session", "thread_id": "for-you-session"},
            "refresh_request": {"prompt": "Ververs mijn mixen", "automatic": False},
            "result_set": {"schema_version": 1, "result_set_id": "genre-offer", "expires_in": 19,
                           "items": [{"kind": "track_mix", "result_set_id": "genre-offer",
                                      "action_id": option["action_id"], "uris": ["spotify:fixture"]}
                                     for option in options]}}


def output_offer(offer):
    speaker = {"kind": "output", "command": "set_output", "result_set_id": "original-speakers",
               "action_id": "speaker-one", "title": "First speaker", "device_id": "original-speaker"}
    return {**offer, "state": "awaiting_output", "actions_available": False, "continuation": {
        "conversation_context": offer["conversation_context"], "mood_revision": 5, "expires_in": 12,
        "first_play": {"schema_version": 2, "genre_basis": "music_dna", "state": "output",
                       "selection_effect": "genre_starts_exact_mix", "expires_in": 14},
        "result_set": {"schema_version": 1, "result_set_id": "original-speakers", "expires_in": 13,
                       "items": [speaker]}, "playback_actions": [speaker],
    }}


def test_only_the_released_for_you_contract_enables_the_card():
    capabilities = {"capabilities": {"session_start_actions": True, "session_first_play_surprise_mix": True},
                    "contract_versions": {"session_start_actions": 2, "session_first_play_surprise_mix": 3}}
    assert for_you_supported(capabilities)
    assert not for_you_supported({**capabilities, "contract_versions": {**capabilities["contract_versions"],
                                                                       "session_start_actions": 1}})


def test_for_you_reads_the_original_action_without_exposing_provider_data(offer):
    decoded = decode_for_you(offer, "session", 5)
    assert decoded["can_choose"] and decoded["remaining"] == 19
    assert "spotify:fixture" not in repr(decoded)
    assert not decode_for_you(offer, "new-session", 5)
    assert not decode_for_you(offer, "session", 6)
    assert not decode_for_you({**offer, "automatic_playback": True}, "session", 5)
    offer["result_set"]["items"][0]["action_id"] = "replacement-id"
    assert not decode_for_you(offer, "session", 5)["can_choose"]


def test_same_offer_deadline_cannot_renew_and_terminal_state_cannot_reopen(offer):
    card = ForYouCard()
    decoded = decode_for_you(offer, "session", 5)
    card.observe("scope", decoded, 100)
    card.observe("scope", decoded, 108)
    assert card.state("scope", 118, available=True)["can_choose"]
    assert not card.state("scope", 119, available=True)["can_choose"]
    assert not card.state("different-owner", 110, available=True)
    terminal = {**offer, "visible": False, "state": "confirmed", "options": [], "actions_available": False}
    card.observe("scope", decode_for_you(terminal, "session", 5), 120)
    card.observe("scope", decoded, 121)
    assert not card.state("scope", 121, available=True)


def test_only_original_speaker_can_continue_the_consumed_choice(offer):
    card = ForYouCard()
    card.observe("scope", decode_for_you(offer, "session", 5), 100)
    request = card.begin("scope", 101, "genre-offer", "select", "mix-0", available=True)
    assert request and card.finish(request)
    assert not card.begin("scope", 102, "genre-offer", "select", "mix-1", available=True)
    assert not card.begin("scope", 102, "genre-offer", "refresh", available=True)

    continuation = output_offer(offer)
    decoded = decode_for_you(continuation, "session", 5)
    assert decoded["outputs"] == [{"action_id": "speaker-one", "label": "First speaker"}]
    assert decoded["output_remaining"] == 12
    card.observe("scope", decoded, 104)
    assert not card.begin("scope", 105, "genre-offer", "select", "unoffered-speaker", available=True)
    request = card.begin("scope", 105, "genre-offer", "select", "speaker-one", available=True)
    assert request["result_id"] == "original-speakers"
    assert not card.current("different-scope", request, 106)
    assert card.finish(request)
    assert not card.begin("scope", 107, "genre-offer", "select", "speaker-one", available=True)

    continuation["continuation"]["conversation_context"] = {"session_id": "session", "thread_id": "other-thread"}
    assert not decode_for_you(continuation, "session", 5)["outputs"]


@pytest.mark.parametrize("transition", ["unexecuted", "speaker_selected", "uncertain", "other_thread", "missing_expiry", "speaker_only"])
def test_only_confirmed_unexecuted_speaker_expiry_allows_a_new_proposal(offer, transition):
    card = ForYouCard()
    card.observe("scope", decode_for_you(offer, "session", 5), 100)
    if transition != "speaker_only":
        request = card.begin("scope", 102, "genre-offer", "select", "mix-0", available=True)
        assert request and card.finish(request)
    output = output_offer(offer)
    card.observe("scope", decode_for_you(output, "session", 5), 104)
    if transition in ("speaker_selected", "speaker_only"):
        request = card.begin("scope", 105, "genre-offer", "select", "speaker-one", available=True)
        assert request and card.finish(request)
    elif transition == "uncertain":
        card.observe("scope", decode_for_you({**offer, "state": "uncertain"}, "session", 5), 106)

    expired = {**offer, "state": "unavailable", "reason": "choice_expired_or_changed",
               "actions_available": False, "expires_in": 0}
    if transition == "other_thread":
        expired["conversation_context"] = {"session_id": "session", "thread_id": "different-thread"}
    if transition == "missing_expiry":
        expired.pop("expires_in")
    card.observe("scope", decode_for_you(expired, "session", 5), 121)

    assert not card.state("scope", 121, available=True)["can_choose"]
    can_refresh = transition == "unexecuted"
    assert card.state("scope", 121, available=True)["can_refresh"] == can_refresh
    request = card.begin("scope", 121, "genre-offer", "refresh", available=True)
    assert bool(request) == can_refresh
    if request:
        assert card.finish(request)
        assert not card.begin("scope", 122, "genre-offer", "refresh", available=True)


@pytest.mark.parametrize("operation", ["select", "refresh", "dismiss"])
def test_for_you_action_uses_original_conversation_and_never_uses_audio(offer, operation):
    cfg = Config(ha_url="https://fixture.invalid", paired=True, device_token="fixture",
                 active_profile_id="original", explicit_profile_id="original", active_profile_type="personal",
                 active_profile_privacy_mode="private")
    websocket = Mock()
    transport = SessionTransport(lambda: cfg, paired_websocket=websocket)
    websocket.request.return_value = PairedReply(200, {"success": True})
    scope_current = Mock(return_value=True)
    assert transport.for_you_action(transport.binding(), context=offer["conversation_context"], operation=operation,
                                    result_id="genre-offer", action_id="mix-0", text="Jazz",
                                    message_id="pi-fixture", scope_current=scope_current)["success"]
    args, kwargs = websocket.request.call_args
    route, payload = args
    assert route == "ask_dj/message" and kwargs["write"] and kwargs["current"]()
    assert payload["conversation_context"] == offer["conversation_context"]
    assert payload["audio_response"] == "never" and payload["profile_id"] == "original"
    if operation == "dismiss":
        assert "text" not in payload and "client_message_id" not in payload
        assert payload["choice_action"] == {"operation": "dismiss", "result_set_id": "genre-offer", "action_id": ""}
    elif operation == "select":
        assert payload["choice_action"] == {"operation": "select", "result_set_id": "genre-offer", "action_id": "mix-0"}
        assert payload["client_message_id"] == "pi-fixture"
    else:
        assert payload["text"] == "Jazz" and "choice_action" not in payload

    def handoff(*_args, current, **_kwargs):
        scope_current.return_value = False
        assert not current()
        raise PairedDenied("profile_changed")

    websocket.request.side_effect = handoff
    with pytest.raises(SessionError):
        transport.for_you_action(transport.binding(), context=offer["conversation_context"], operation=operation,
                                 result_id="genre-offer", action_id="mix-0", text="Jazz",
                                 message_id="pi-fixture-2", scope_current=scope_current)



def test_manual_open_uses_only_the_paired_session_context(offer):
    cfg = Config(ha_url="https://fixture.invalid", paired=True, device_token="fixture",
                 active_profile_id="original", explicit_profile_id="original", active_profile_type="personal",
                 active_profile_privacy_mode="private")
    websocket = Mock()
    transport = SessionTransport(lambda: cfg, paired_websocket=websocket)
    websocket.request.return_value = PairedReply(200, {"success": True, "for_you": offer})
    snapshot = {"capabilities": {"session_for_you_manual_open": True},
                "contract_versions": {"session_for_you_manual_open": 1}}
    assert for_you_manual_supported(snapshot)
    assert not for_you_manual_supported({"capabilities": snapshot["capabilities"]})
    response = transport.open_for_you(transport.binding(), "session", "pi-fixture", scope_current=lambda: True)
    assert response["for_you"] == offer
    args, kwargs = websocket.request.call_args
    route, payload = args
    assert route == "ask_dj/message" and kwargs["write"] and kwargs["current"]()
    assert payload["for_you_action"] == "open" and payload["text"] == ""
    assert payload["conversation_context"] == {"session_id": "session"}
    assert payload["audio_response"] == "never" and payload["client_message_id"] == "pi-fixture"
    assert payload["profile_id"] == "original" and "choice_action" not in payload


def test_session_start_opts_out_of_automatic_for_you():
    cfg = Config(ha_url="https://fixture.invalid", paired=True, device_token="fixture")
    transport = SessionTransport(lambda: cfg)
    transport._request = Mock(return_value={"success": True})
    binding = transport.binding()

    transport.start(binding, "groove")

    args, _ = transport._request.call_args
    assert args[:3] == (binding, "POST", "session/start")
    assert args[3]["mood"] == "groove" and args[3]["for_you_manual"] is True



@pytest.mark.parametrize("submitted_here", [False, True])
def test_confirmation_message_expires_without_allowing_a_replay(offer, submitted_here):
    card = ForYouCard()
    card.observe("scope", decode_for_you(offer, "session", 5), 100)
    if submitted_here:
        request = card.begin("scope", 102, "genre-offer", "select", "mix-0", available=True)
        assert request and card.finish(request)
    uncertain = {**offer, "state": "uncertain", "actions_available": False}
    card.observe("scope", decode_for_you(uncertain, "session", 5), 105)

    assert card.state("scope", 106, available=True)["waiting_for_confirmation"]
    expired = card.state("scope", 121, available=True)
    assert expired["expired"] and expired["awaiting_confirmation"] and not expired["waiting_for_confirmation"]
    assert not card.begin("scope", 121, "genre-offer", "select", "mix-0", available=True)
    assert not card.begin("scope", 121, "genre-offer", "refresh", available=True)



@pytest.mark.parametrize("reason", ["dismissed", "music_dna_unavailable", "session_or_source_unavailable", "session_settings_changed"])
def test_only_a_distinct_offer_can_replace_a_closed_or_withdrawn_offer(offer, reason):
    card = ForYouCard()
    original = decode_for_you(offer, "session", 5)
    card.observe("scope", original, 100)
    if reason == "dismissed":
        update = {**offer, "state": "dismissed", "visible": False, "options": [], "actions_available": False}
    else:
        update = {**offer, "state": "available" if reason == "session_settings_changed" else "unavailable",
                  "reason": reason, "actions_available": False}
    card.observe("scope", decode_for_you(update, "session", 5), 102)
    card.observe("scope", original, 103)
    assert not card.state("scope", 104, available=True).get("can_choose")

    new_result = {**offer["result_set"], "result_set_id": "successor",
                  "items": [{**item, "result_set_id": "successor"} for item in offer["result_set"]["items"]]}
    successor = {**offer, "offer_id": "successor", "result_set": new_result}
    card.observe("scope", decode_for_you(successor, "session", 5), 105)
    assert card.state("scope", 106, available=True)["can_choose"]
    assert card.begin("scope", 107, "successor", "select", "mix-0", available=True)["result_id"] == "successor"
