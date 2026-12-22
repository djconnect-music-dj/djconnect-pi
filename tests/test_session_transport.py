import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid7

import pytest
import requests

from djconnect_pi.config import PROTOCOL_VERSION
from djconnect_pi.paired_websocket import PairedReply
from djconnect_pi.session_transport import (
    HISTORY_TEMPORARY_UNAVAILABLE,
    SessionError,
    SessionTransport,
)


@pytest.fixture
def transport(monkeypatch):
    cfg = SimpleNamespace(paired=True, device_token="synthetic-token", ha_url="http://fixture.invalid",
        device_id="djconnect-raspberry-pi-fixture", explicit_profile_id="explicit-profile",
        active_profile_id="resolved-profile", active_profile_type="personal", active_profile_privacy_mode="private", private_session=False, language="nl")
    response = Mock(status_code=200, headers={})
    response.json.return_value = {"success": True, "session": None}
    def chunks(*, chunk_size):
        value = b"not JSON" if response.json.side_effect else json.dumps(response.json.return_value).encode()
        return iter(value[i:i + chunk_size] for i in range(0, len(value), chunk_size))
    response.iter_content.side_effect = chunks
    request = Mock(return_value=response)
    monkeypatch.setattr(requests, "request", request)
    class IsolatedSession:
        trust_env = True
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def request(self, *args, **kwargs):
            assert self.trust_env is False
            return request(*args, **kwargs)
    monkeypatch.setattr(requests, "Session", IsolatedSession)
    return SessionTransport(lambda: cfg), cfg, request, response


def test_read_is_pure_and_bound_to_device_and_explicit_profile(transport):
    client, cfg, request, _ = transport
    assert client.active(client.binding())["session"] is None
    args, kwargs = request.call_args
    assert args == ("GET", "http://fixture.invalid/api/djconnect/v1/session/active")
    assert kwargs["params"] == {"device_id": cfg.device_id, "client_type": "raspberry_pi", "profile_id": "explicit-profile"}
    assert kwargs["headers"]["Cache-Control"] == "no-store"
    assert "json" not in kwargs


@pytest.mark.parametrize(("http_status", "error", "category", "code"), [
    (503, "history_unavailable", "unavailable", HISTORY_TEMPORARY_UNAVAILABLE),
    (503, "unexpected_error", "unavailable", ""),
    (404, "history_unavailable", "unavailable", "history_unavailable"),
    (403, "history_unavailable", "denied", ""),
])
@pytest.mark.parametrize("detail", (False, True))
def test_history_reads_distinguish_temporary_core_error(transport, http_status, error, category, code, detail):
    client, _, _, response = transport
    response.status_code = http_status
    response.json.return_value = {"success": False, "error": error, "message": "private"}
    binding = client.binding()
    with pytest.raises(SessionError, match=category) as result:
        if detail:
            client.timeline(binding, "saved")
        else:
            client.history(binding)
    assert result.value.category == category and result.value.code == code


def test_ai_costs_are_read_only_and_require_the_same_profile(transport):
    client, cfg, request, response = transport
    with pytest.raises(SessionError, match="denied"):
        client.ai_costs(client.binding())
    request.assert_not_called()

    cfg.explicit_profile_id = cfg.active_profile_id
    binding = client.binding()
    payload = {"profile_id": binding.profile_id, "currency": "EUR", "window_days": 30, "channels": [
        {"id": "ask_dj", "estimated_cost_eur": 0.012, "partial": True},
        {"id": "tts", "estimated_cost_eur": None, "partial": True},
    ]}
    response.json.return_value = payload
    assert client.ai_costs(binding) == [
        {"channel": "ask_dj", "amount": 0.012, "partial": True},
        {"channel": "tts", "amount": None, "partial": True},
    ]
    assert request.call_args.args == ("GET", "http://fixture.invalid/api/djconnect/v1/ai/usage/costs")
    sent = request.call_args.kwargs
    assert sent["params"] == {} and "json" not in sent and sent["allow_redirects"] is False
    assert sent["headers"]["X-DJConnect-Profile-ID"] == binding.profile_id
    assert sent["headers"]["Cache-Control"] == "no-store"
    response.json.return_value = {**payload, "profile_id": "different-owner"}
    with pytest.raises(SessionError, match="invalid"):
        client.ai_costs(binding)
    cfg.active_profile_id = "different-owner"
    with pytest.raises(SessionError, match="context_changed"):
        client.ai_costs(binding)


def test_horizon_http_fallback_keeps_the_closed_forecast_query_and_session(transport):
    client, cfg, request, response = transport
    cfg.explicit_profile_id = cfg.active_profile_id
    cfg.ha_url = "https://fixture.invalid"
    client.paired_websocket = Mock()
    client.paired_websocket.request.return_value = None
    binding = client.binding()
    forecast = {"session_id": "one", "revision": 1}
    response.json.return_value = {"success": True, "contract_version": 1, "session_id": "one", "forecast": forecast}
    assert client.forecast(binding, "one") == forecast
    assert request.call_args.args == ("GET", "https://fixture.invalid/api/djconnect/v1/session/forecast/one")
    assert request.call_args.kwargs["params"] == {"device_id": cfg.device_id, "client_type": "raspberry_pi",
                                                  "contract_version": 1}
    assert request.call_args.kwargs["allow_redirects"] is False
    response.json.return_value["forecast"] = {**forecast, "session_id": "two"}
    with pytest.raises(SessionError, match="invalid"):
        client.forecast(binding, "one")


@pytest.mark.parametrize("direction", ("before", "after"))
@pytest.mark.parametrize("status", (200, 413, 403, None))
def test_timeline_direction_preserves_the_request_on_paired_read_and_fallback(transport, direction, status):
    client, cfg, request, response = transport
    cfg.ha_url = "https://fixture.invalid"
    cfg.explicit_profile_id = cfg.active_profile_id
    client.paired_websocket = Mock()
    page = {"success": True, "entries": [], "revision": "rev"}
    response.json.return_value = page
    client.paired_websocket.request.return_value = {
        200: PairedReply(200, page),
        413: PairedReply(413, {"success": False, "error": "projection_too_large"}),
        403: PairedReply(403, {"success": False, "error": "history_not_allowed"}),
        None: None,
    }[status]
    load = getattr(client, f"timeline_{direction}")
    args = (client.binding(), "session %1")
    kwargs = {"anchor_entry_id": "entry 92", "revision": "rev", "limit": 17, "cursor": "opaque"}
    if status == 403:
        with pytest.raises(SessionError, match="denied"):
            load(*args, **kwargs)
    else:
        assert load(*args, **kwargs) == page

    expected = {**kwargs, "window": direction, "history_contract_version": 2,
                "profile_id": cfg.explicit_profile_id}
    operation, payload = client.paired_websocket.request.call_args.args
    assert operation == "session/history"
    assert payload == {**expected, "session_id": "session %1"}
    assert client.paired_websocket.request.call_args.kwargs["write"] is False
    if status in (None, 413):
        assert request.call_args.args == ("GET", "https://fixture.invalid/api/djconnect/v1/session/history/session%20%251")
        assert request.call_args.kwargs["params"] == {**expected, "device_id": cfg.device_id,
                                                      "client_type": "raspberry_pi"}
    else:
        request.assert_not_called()


def test_standalone_history_keeps_profile_fence_on_paired_read(transport):
    client, cfg, request, _ = transport
    cfg.ha_url = "https://fixture.invalid"
    owner = cfg.explicit_profile_id = cfg.active_profile_id
    client.paired_websocket = Mock()
    page = {"success": True, "owner_profile_id": owner, "history_scope": "profile",
            "history_revision": 12, "clear_revision": 11, "ask_dj_clear_required": True, "messages": []}
    client.paired_websocket.request.return_value = PairedReply(200, page)

    assert client.standalone_history(client.binding(), owner) == page
    assert client.paired_websocket.request.call_args.args == (
        "ask_dj/history", {"conversation_scope": "profile", "profile_id": owner},
    )
    page["owner_profile_id"] = "different-profile"
    with pytest.raises(SessionError, match="context_changed"):
        client.standalone_history(client.binding(), owner)
    request.assert_not_called()


def test_track_insight_capability_probe_distinguishes_missing_route_from_failure(transport):
    client, _, request, response = transport
    binding = client.binding()
    response.status_code = 404
    assert client.track_insight_capabilities(binding) == {}
    assert request.call_args.args[1].endswith("/capabilities")
    assert request.call_args.kwargs["allow_redirects"] is False
    response.iter_content.assert_not_called()

    for status, category in ((403, "denied"), (503, "unavailable")):
        response.status_code = status
        with pytest.raises(SessionError, match=category):
            client.track_insight_capabilities(binding)


def test_moments_hybrid_envelope_uses_only_paired_identity_and_original_subject(transport):
    client, cfg, request, response = transport
    with pytest.raises(SessionError, match="https_required"):
        client.moments_context(client.binding())
    request.assert_not_called()

    cfg.ha_url = "https://fixture.invalid"
    binding = client.binding()
    operation_id = str(uuid7())
    client.moments_action(binding, "session-a", "epoch-a", operation_id,
                          selection={"type_id": "artist_story", "subject_ref": "original-subject"})
    assert request.call_args.args == ("POST", "https://fixture.invalid/api/djconnect/v1/transport/operation")
    sent = request.call_args.kwargs
    assert sent["allow_redirects"] is False
    assert "X-DJConnect-Profile-ID" not in sent["headers"]
    assert sent["json"] == {
        "identity": {"device_id": cfg.device_id, "client_type": "raspberry_pi"},
        "contract_version": 1, "operation": "ask_dj/moments/request",
        "operation_id": operation_id, "operation_epoch": "epoch-a",
        "payload": {"contract_version": 1, "session_id": "session-a",
                    "type_id": "artist_story", "subject_ref": "original-subject"},
    }
    response.status_code = 426
    with pytest.raises(SessionError, match="https_required"):
        client.moments_context(binding)
    assert request.call_args.kwargs["json"] == {
        "identity": {"device_id": cfg.device_id, "client_type": "raspberry_pi"}, "contract_version": 1,
    }


def test_moments_expired_choice_only_applies_to_the_original_request_conflict(transport):
    client, cfg, _, response = transport
    cfg.ha_url = "https://fixture.invalid"
    binding = client.binding()
    operation = str(uuid7())
    choice = {"type_id": "artist_story", "subject_ref": "original-subject"}
    response.status_code = 409
    response.json.return_value = {"success": False, "error": "moment_request_subject_expired"}
    with pytest.raises(SessionError, match="^choice_expired$"):
        client.moments_action(binding, "session-a", "epoch-a", operation, selection=choice)
    with pytest.raises(SessionError, match="^unavailable$"):
        client.moments_read(binding, "session-a", operation)
    with pytest.raises(SessionError, match="^unavailable$"):
        client.moments_action(binding, "session-a", "epoch-a", str(uuid7()), cancel_id=operation)
    response.json.return_value["error"] = "operation_unknown"
    with pytest.raises(SessionError, match="^unavailable$"):
        client.moments_action(binding, "session-a", "epoch-a", operation, selection=choice)


@pytest.mark.parametrize(("overrides", "status", "error"), [
    ({}, 200, ""),
    ({"mode": "current"}, 200, "invalid"),
    ({"media_identity": "lookalike"}, 200, "invalid"),
    ({"media_identity": "spotify:track:" + "b" * 22}, 200, "invalid"),
    ({"expires_in": True}, 200, "invalid"),
    ({"expires_in": 601}, 200, "invalid"),
    ({"reference": {"schema_version": 1, "session_id": "foreign", "moment_id": "m1",
                    "action_id": "insight-m1"}}, 200, "invalid"),
    ({}, 403, "denied"),
    ({}, 410, "expired"),
    ({}, 429, "rate_limited"),
])
def test_moment_track_insight_is_bound_to_the_explicit_reference(transport, overrides, status, error):
    client, cfg, request, response = transport
    cfg.explicit_profile_id = cfg.active_profile_id
    binding = client.binding()
    reference = {"schema_version": 1, "session_id": "s1", "moment_id": "m1", "action_id": "insight-m1"}
    response.status_code = status
    media = "spotify:track:" + "a" * 22
    response.json.return_value = {
        "subject": {"mode": "explicit", "reference": reference, "media_identity": media,
                    "expires_in": 424, **overrides},
        "track": {"title": "Same title", "media_identity": media, "uri": media},
    }

    if error:
        with pytest.raises(SessionError, match=error):
            client.moment_track_insight(binding, reference)
    else:
        assert client.moment_track_insight(binding, reference) == response.json.return_value

    assert request.call_count == 1
    assert request.call_args.args == ("POST", "http://fixture.invalid/api/djconnect/v1/track_insight")
    assert request.call_args.kwargs["json"] == {
        **binding.identity(), "track_insight_target": reference, "locale": "nl-NL", "include_visual_profile": True,
    }
    assert request.call_args.kwargs["allow_redirects"] is False


def test_moment_track_insight_cannot_use_a_rejected_document(transport):
    client, cfg, request, response = transport
    cfg.explicit_profile_id = cfg.active_profile_id
    response.json.return_value = {"success": False}
    reference = {"schema_version": 1, "session_id": "s1", "moment_id": "m1", "action_id": "insight-m1"}
    with pytest.raises(SessionError, match="uncertain"):
        client.moment_track_insight(client.binding(), reference)
    request.assert_called_once()


@pytest.mark.parametrize(("mood", "field"), [
    ("chill", {"mood": 0}), ("groove", {"mood": 35}), ("energy", {"mood": 70}),
    ("party", {"mood": 100}), (None, {}), ("unknown", {}), (True, {}),
])
def test_moment_track_insight_only_sends_supported_mood_values(transport, mood, field):
    client, cfg, request, response = transport
    cfg.explicit_profile_id = cfg.active_profile_id
    binding = client.binding()
    reference = {"schema_version": 1, "session_id": "s1", "moment_id": "m1", "action_id": "insight-m1"}
    media = "spotify:track:" + "a" * 22
    response.json.return_value = {
        "subject": {"mode": "explicit", "reference": reference, "media_identity": media, "expires_in": 60},
        "track": {"media_identity": media, "uri": media},
    }

    client.moment_track_insight(binding, reference, mood=mood)

    assert request.call_args.kwargs["json"] == {
        **binding.identity(), "track_insight_target": reference, "locale": "nl-NL",
        "include_visual_profile": True, **field,
    }


def test_ask_dj_help_uses_closed_paired_get_without_profile_or_identity_query(transport):
    client, cfg, request, response = transport
    def wire(method, url, **options):
        assert method == "GET" and url.endswith("/ask_dj/help-context")
        assert options["allow_redirects"] is False and "json" not in options
        headers = options["headers"]
        assert headers["Cache-Control"] == "no-store" and headers["X-DJConnect-Device-ID"] == cfg.device_id
        assert "X-DJConnect-Profile-ID" not in headers
        query = options["params"]
        assert set(query) == {"schema_version", "request_id", "surface", "language", "catalogue_id",
                              "catalogue_revision", "catalogue_sha256", "session_id"}
        assert query["session_id"] == "existing+session" and query["language"] == "nl"
        receipt = {
            "schema_version": 1, "request_id": query["request_id"], "surface": query["surface"],
            "session_id": query["session_id"], "language": query["language"], "available": True,
            "observation_id": "8d137231-cbb1-4e66-9d96-4936666e14c0", "track_id": "media+id",
            "eligible_entry_ids": ["discover.recent", "listen.current"],
            "catalogue": {"schema_version": 1, "catalogue_id": query["catalogue_id"],
                          "revision": query["catalogue_revision"], "sha256": query["catalogue_sha256"],
                          "qualified": True},
        }
        response.json.return_value = receipt
        return response

    request.side_effect = wire
    result = client.ask_dj_help(client.binding(), "active_session", "existing+session")
    assert result.available and result.track_id == "media+id"
    assert result.eligible_ids == ("discover.recent", "listen.current")
    response.close.assert_called_once()


@pytest.mark.parametrize("update", [
    {"schema_version": True}, {"schema_version": 1.0}, {"language": "en"},
    {"session_id": "another-session"}, {"eligible_entry_ids": ["unknown"]},
    {"eligible_entry_ids": ["discover.recent", "discover.recent"]},
    {"eligible_entry_ids": ["listen.outputs", "discover.recent"]},
    {"eligible_entry_ids": ["listen.current"]}, {"track_id": "foreign-track"},
    {"observation_id": None}, {"extra": None}, {"available": False},
])
def test_ask_dj_help_rejects_unbound_or_malformed_observations(transport, update):
    client, _, request, response = transport
    def wire(*args, **options):
        query = options["params"]
        assert "session_id" not in query
        response.json.return_value = {
            "schema_version": 1, "request_id": query["request_id"], "surface": "ask_dj",
            "session_id": None, "language": "nl", "available": True, "track_id": None,
            "observation_id": "8d137231-cbb1-4e66-9d96-4936666e14c0",
            "eligible_entry_ids": ["discover.recent"],
            "catalogue": {"schema_version": 1, "catalogue_id": query["catalogue_id"],
                          "revision": query["catalogue_revision"], "sha256": query["catalogue_sha256"],
                          "qualified": True},
            **update,
        }
        return response

    request.side_effect = wire
    with pytest.raises(SessionError, match="^invalid$"):
        client.ask_dj_help(client.binding(), "ask_dj")


def test_ask_dj_help_rejects_duplicate_keys_or_oversized_response(transport):
    client, _, request, response = transport
    response.iter_content.side_effect = lambda **_: iter([b'{"schema_version":1,"schema_version":1}'])
    with pytest.raises(SessionError, match="^invalid$"):
        client.ask_dj_help(client.binding(), "ask_dj")
    response.iter_content.reset_mock()
    response.headers["Content-Length"] = "16385"
    with pytest.raises(SessionError, match="^invalid$"):
        client.ask_dj_help(client.binding(), "ask_dj")
    response.iter_content.assert_not_called()
    request.reset_mock()
    with pytest.raises(SessionError, match="^invalid$"):
        client.ask_dj_help(client.binding(), "active_session")
    request.assert_not_called()


def test_successor_profile_discards_delayed_response(transport):
    client, cfg, request, response = transport
    def delayed(*args, **kwargs):
        cfg.active_profile_id = "successor"
        return response
    request.side_effect = delayed
    with pytest.raises(SessionError, match="context_changed"):
        client.active(client.binding())


@pytest.mark.parametrize("method", ["start", "end"])
def test_write_timeout_is_uncertain_and_never_replayed(transport, method):
    client, _, request, _ = transport
    request.side_effect = requests.Timeout()
    with pytest.raises(SessionError, match="uncertain"):
        getattr(client, method)(client.binding(), "groove" if method == "start" else "exact-session")
    assert request.call_count == 1


def test_history_uses_negotiated_representation_and_safe_path_component(transport):
    client, _, request, _ = transport
    client.timeline(client.binding(), "session/foreign", window="anchor", anchor_entry_id="entry-1")
    assert request.call_args.args[1].endswith("session%2Fforeign")
    assert request.call_args.kwargs["params"]["history_contract_version"] == 2
    assert request.call_args.kwargs["params"]["anchor_entry_id"] == "entry-1"


def test_unauthorized_read_never_exposes_private_error_or_resets_pairing(transport):
    client, cfg, _, response = transport
    response.status_code = 403
    response.json.return_value = {"error": "private-server-body", "profile_id": "secret"}
    with pytest.raises(SessionError, match="^denied$"):
        client.active(client.binding())
    assert cfg.paired and cfg.device_token == "synthetic-token"


def test_no_request_with_old_binding_or_invalid_mood(transport):
    client, cfg, request, _ = transport
    binding = client.binding()
    cfg.device_token = "replacement"
    with pytest.raises(SessionError, match="context_changed"):
        client.active(binding)
    with pytest.raises(SessionError, match="invalid"):
        client.start(client.binding(), "continue")
    request.assert_not_called()


def test_question_is_single_profile_bound_text_only_request_with_exact_context(transport):
    client, cfg, request, _ = transport
    value = {'text': '  Tell me about this  ', 'client_message_id': 'pi-turn-fixture', 'session_id': 'active',
        'selected': {'kind': 'selected_entry', 'session_id': 'earlier', 'entry_id': 'entry-1'}}
    client.question(client.binding(), value)
    body = request.call_args.kwargs['json']
    assert body['client_type'] == 'raspberry_pi' and body['profile_id'] == cfg.explicit_profile_id
    assert body['text'] == 'Tell me about this' and body['audio_response'] == 'never'
    assert body['conversation_context'] == {'session_id': 'active', 'selected_entry': {'session_id': 'earlier', 'entry_id': 'entry-1'}}
    assert request.call_args.kwargs['timeout'] == (8, 120)
    request.assert_called_once()


def test_standalone_question_checks_receipt_and_sends_text_once(transport):
    client, _, request, response = transport
    response.json.return_value = {"success": True, "owner_profile_id": "owner", "client_message_id": "turn"}
    client.standalone_question(client.binding(), "  Tell me about this artist  ", "turn", "owner")
    assert request.call_args.args[0] == "POST"
    assert request.call_args.args[1].endswith("/ask_dj/message")
    payload = request.call_args.kwargs["json"]
    assert payload["text"] == "Tell me about this artist"
    assert payload["conversation_context"] == {}
    assert payload["profile_id"] == "owner"
    assert payload["audio_response"] == "never"
    request.assert_called_once()

    request.reset_mock()
    with pytest.raises(SessionError, match="uncertain"):
        client.standalone_question(client.binding(), "Question", "another-turn", "owner")
    request.assert_called_once()


@pytest.mark.parametrize(("receipt_context", "accepted"), [
    ({"session_id": None, "selected_entry": {"session_id": "earlier", "entry_id": "entry-1"}}, True),
    ({"session_id": None}, True),
    ({"session_id": None, "selected_entry": {"session_id": "earlier", "entry_id": "another-entry"}}, False),
    ({"session_id": "some-active-session"}, False),
    ({}, False),
])
def test_standalone_follow_up_accepts_only_the_selected_entry_or_detached_topic(transport, receipt_context, accepted):
    client, _, request, response = transport
    selected = {"session_id": "earlier", "entry_id": "entry-1"}
    context = {"session_id": None, "selected_entry": selected}
    response.json.return_value = {
        "success": True, "owner_profile_id": "owner", "client_message_id": "turn",
        "conversation": {"schema_version": 1, "input_type": "text", "history_scope": "profile",
                         "context": receipt_context, "turn_id": "confirmed-turn", "entry_ids": []},
    }

    if accepted:
        client.standalone_question(client.binding(), "Tell me more", "turn", "owner", selected_entry=selected)
    else:
        with pytest.raises(SessionError, match="^uncertain$"):
            client.standalone_question(client.binding(), "Tell me more", "turn", "owner", selected_entry=selected)

    request.assert_called_once()
    body = request.call_args.kwargs["json"]
    assert body["conversation_context"] == context
    assert body["conversation_scope"] == "profile" and body["profile_id"] == "owner"


@pytest.mark.parametrize("entry_id", ["", " entry", "a" * 129, True])
def test_standalone_follow_up_rejects_malformed_references_before_sending(transport, entry_id):
    client, _, request, _ = transport
    with pytest.raises(SessionError, match="^invalid$"):
        client.standalone_question(client.binding(), "Tell me more", "turn", "owner",
                                   selected_entry={"session_id": "earlier", "entry_id": entry_id})
    request.assert_not_called()


@pytest.mark.parametrize(("session_id", "entries", "accepted"), [
    ("session-at-send", ["question", "answer"], True),
    ("successor-session", ["question", "answer"], False),
    (None, [], False),
    ("session-at-send", [], False),
    ("session-at-send", ["answer", "answer"], False),
])
def test_profile_question_requires_its_confirmed_active_session_and_saved_entries(transport, session_id, entries, accepted):
    client, _, request, response = transport
    response.json.return_value = {
        "success": True, "owner_profile_id": "owner", "client_message_id": "turn",
        "conversation": {"schema_version": 1, "input_type": "text", "history_scope": "profile",
                         "context": {"session_id": session_id}, "turn_id": "confirmed-turn", "entry_ids": entries},
    }
    if accepted:
        client.standalone_question(client.binding(), "Question", "turn", "owner", active_session_id="session-at-send")
    else:
        with pytest.raises(SessionError, match="^uncertain$"):
            client.standalone_question(client.binding(), "Question", "turn", "owner", active_session_id="session-at-send")
    request.assert_called_once()
    assert request.call_args.kwargs["json"]["conversation_context"] == {"session_id": "session-at-send"}


@pytest.mark.parametrize("changes", [
    None, {"history_revision": 1}, {"history_persisted": True},
    {"context": {"session_id": "successor-session"}}, {"entry_ids": ["unexpected"]},
])
def test_standalone_question_validates_private_current_receipt(transport, changes):
    client, _, request, response = transport
    result = {
        "success": True, "owner_profile_id": "owner", "client_message_id": "turn", "history_persisted": False,
        "conversation": {"schema_version": 1, "input_type": "text", "history_scope": "private_ephemeral",
                         "context": {"session_id": "session-at-send"}, "turn_id": "confirmed-turn", "entry_ids": []},
    }
    if changes:
        target = result["conversation"] if any(key in result["conversation"] for key in changes) else result
        target.update(changes)
    response.json.return_value = result
    if changes is None:
        assert client.standalone_question(client.binding(), "Question", "turn", "owner",
                                          active_session_id="session-at-send") == result
    else:
        with pytest.raises(SessionError, match="^uncertain$"):
            client.standalone_question(client.binding(), "Question", "turn", "owner", active_session_id="session-at-send")
    request.assert_called_once()


@pytest.mark.parametrize(("status", "code", "active_session_id", "category"), [
    (404, "history_unavailable", None, "reference_unavailable"),
    (409, "source_withdrawn", None, "reference_unavailable"),
    (409, "conversation_source_withdrawn", None, "reference_unavailable"),
    (409, "session_context_changed", None, "conflict"),
    (409, "session_context_changed", "current-session", "session_changed"),
    (409, "conversation_busy", "current-session", "conversation_busy"),
    (404, "route_missing", None, "unavailable"),
])
def test_profile_follow_up_distinguishes_context_changes_from_other_errors(
        transport, status, code, active_session_id, category):
    client, _, request, response = transport
    response.status_code = status
    response.json.return_value = {"success": False, "error": code}
    with pytest.raises(SessionError, match=f"^{category}$"):
        client.standalone_question(client.binding(), "Tell me more", "turn", "owner",
                                   selected_entry={"session_id": "earlier", "entry_id": "saved"},
                                   active_session_id=active_session_id)
    request.assert_called_once()


def test_question_timeout_is_uncertain_with_no_write_replay(transport):
    client, _, request, _ = transport
    request.side_effect = requests.Timeout()
    with pytest.raises(SessionError, match='uncertain'):
        client.question(client.binding(), {'text': 'A question', 'client_message_id': 'new-turn', 'session_id': 'active'})
    request.assert_called_once()


@pytest.mark.parametrize("session_id", ["active", None])
def test_reply_playback_timeout_sends_one_exact_paired_choice_without_replay(transport, session_id):
    client, cfg, request, _ = transport
    request.side_effect = requests.Timeout()
    with pytest.raises(SessionError, match="^uncertain$"):
        client.play_reply_choice(client.binding(), session_id, "pi-play-fixture", "offered-set", "chosen-item")
    request.assert_called_once()
    assert request.call_args.args == ("POST", "http://fixture.invalid/api/djconnect/v1/ask_dj/message")
    sent = request.call_args.kwargs
    assert sent["allow_redirects"] is False
    assert sent["json"] == {
        "device_id": cfg.device_id, "client_type": "raspberry_pi", "profile_id": cfg.explicit_profile_id,
        "text": "Play", "client_message_id": "pi-play-fixture",
        "conversation_context": {"session_id": session_id} if session_id else {},
        "conversation_scope": "profile", "language": "nl-NL", "audio_response": "never",
        "choice_action": {"result_set_id": "offered-set", "action_id": "chosen-item", "operation": "play"},
    }


@pytest.mark.parametrize("websocket", [False, True])
@pytest.mark.parametrize(("state", "action_id", "expected"), [
    ("rejected", "chosen-item", "rejected"),
    ("uncertain", "chosen-item", "uncertain"),
    ("rejected", "unrelated-item", "uncertain"),
])
def test_reply_playback_preserves_the_matched_core_outcome(transport, websocket, state, action_id, expected):
    client, _, request, response = transport
    binding = client.binding()
    payload = {
        "success": False, "error": "output_unavailable", "owner_profile_id": binding.resolved_profile_id,
        "client_message_id": "pi-play-fixture", "selected_action_id": action_id,
        "action_outcome": {"state": state, "retry_automatically": False},
    }
    response.json.return_value = payload
    if websocket:
        client.paired_websocket = Mock()
        client.paired_websocket.request.return_value = SimpleNamespace(status=200, body=payload)

    with pytest.raises(SessionError, match=f"^{expected}$"):
        client.play_reply_choice(binding, "active", "pi-play-fixture", "offered-set", "chosen-item")
    if websocket:
        client.paired_websocket.request.assert_called_once()
        request.assert_not_called()
    else:
        request.assert_called_once()


@pytest.mark.parametrize("websocket", [False, True])
@pytest.mark.parametrize("code", ["choice_expired", "choice_changed"])
def test_reply_playback_preserves_confirmed_offer_expiration(transport, websocket, code):
    client, _, request, response = transport
    data = {"success": False, "error": code}
    response.status_code = 409
    response.json.return_value = data
    if websocket:
        client.paired_websocket = Mock()
        client.paired_websocket.request.return_value = SimpleNamespace(status=409, body=data)

    with pytest.raises(SessionError, match="^reply_choice_unavailable$"):
        client.play_reply_choice(client.binding(), "active", "pi-play-fixture", "offered-set", "chosen-item")
    if websocket:
        client.paired_websocket.request.assert_called_once()
        request.assert_not_called()
    else:
        request.assert_called_once()


def test_malformed_success_body_after_question_is_an_uncertain_mutation(transport):
    client, _, request, response = transport
    response.json.return_value = []
    with pytest.raises(SessionError, match='uncertain'):
        client.question(client.binding(), {'text':'Question','client_message_id':'turn','session_id':'active'})
    request.assert_called_once()


@pytest.mark.parametrize("websocket", [False, True])
@pytest.mark.parametrize("echo", ["set_volume", "pause"])
def test_scoped_volume_rejection_is_preserved_in_both_transports(transport, websocket, echo):
    client, _, request, response = transport
    payload = {"success": False, "error": "unsupported_backend_capability",
               "command": echo, "error_scope": "command", "capability": "supports_volume",
               "retry_automatically": False, "backend_available": True, "backend": "music_assistant"}
    response.json.return_value = payload
    if websocket:
        client.active_session_id = lambda: "active"
        client.paired_websocket = Mock()
        client.paired_websocket.request.return_value = SimpleNamespace(status=200, body=payload)
    with pytest.raises(SessionError, match="^volume_unsupported$" if echo == "set_volume" else "^uncertain$"):
        client.playback_volume(client.binding(), 35, "music_assistant")
    if websocket:
        client.paired_websocket.request.assert_called_once()
        body = client.paired_websocket.request.call_args.args[1]
        assert body["session_id"] == "active" and body["value"] == 0.35
        request.assert_not_called()
    else:
        request.assert_called_once()
        assert request.call_args.kwargs["json"]["value"] == 0.35


@pytest.mark.parametrize("command", ["play", "pause", "previous", "next", "save_current_track"])
def test_playback_command_is_one_paired_profile_http_attempt_without_invented_wire_fences(transport, command):
    client, cfg, request, _ = transport
    client.playback_command(client.binding(), command)
    request.assert_called_once()
    args, kwargs = request.call_args
    assert args == ("POST", "http://fixture.invalid/api/djconnect/v1/command")
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["Authorization"] == "Bearer synthetic-token"
    assert kwargs["json"] == {"device_id": cfg.device_id, "client_type": "raspberry_pi", "profile_id": cfg.explicit_profile_id,
        "command": command, "request_source": "device_command", "app_version": PROTOCOL_VERSION}


@pytest.mark.parametrize(("command", "value"), [
    ("seek_relative", -15000), ("seek_relative", 15000), ("set_shuffle", True), ("set_repeat", "track"),
])
def test_overlay_adjustment_uses_one_existing_device_command(transport, command, value):
    client, _, request, _ = transport
    client.playback_adjustment(client.binding(), command, value)
    request.assert_called_once()
    assert request.call_args.args == ("POST", "http://fixture.invalid/api/djconnect/v1/command")
    payload = request.call_args.kwargs["json"]
    assert payload["command"] == command and payload["value"] == value
    assert type(payload["value"]) is type(value)
    assert payload["request_source"] == "device_command"


def test_playback_timeout_is_uncertain_and_never_replayed(transport):
    client, _, request, _ = transport
    request.side_effect = requests.Timeout()
    with pytest.raises(SessionError, match="uncertain"):
        client.playback_command(client.binding(), "next")
    request.assert_called_once()



def test_playback_owner_preflight_can_isolate_ambient_auth_without_changing_identity(transport):
    client, cfg, request, _ = transport
    client.active(client.binding(), isolated=True)
    request.assert_called_once()
    assert request.call_args.kwargs["params"]["profile_id"] == cfg.explicit_profile_id
    assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer synthetic-token"



@pytest.mark.parametrize("url", ["http://synthetic-user:synthetic-password@fixture.invalid", "ftp://fixture.invalid", "http://fixture.invalid?synthetic=1", "http://fixture.invalid#fragment", "http://fixture.invalid:70000", "http://fixture.invalid\n"])
@pytest.mark.parametrize("route", ["owner", "status", "write"])
def test_playback_rejects_credential_or_noncanonical_base_before_dispatch(transport, url, route):
    client, cfg, request, _ = transport
    cfg.ha_url = url
    binding = client.binding()
    with pytest.raises(SessionError, match="^invalid$"):
        if route == "owner": client.active(binding, isolated=True)
        elif route == "status": client.playback_status(binding)
        else: client.playback_command(binding, "next")
    request.assert_not_called()
    assert cfg.paired and cfg.device_token == "synthetic-token"


def test_playback_preserves_valid_configured_reverse_proxy_base_path(transport):
    client, cfg, request, _ = transport
    cfg.ha_url = "https://fixture.invalid/ha"
    client.playback_status(client.binding())
    request.assert_called_once()
    assert request.call_args.args == ("POST", "https://fixture.invalid/ha/api/djconnect/v1/command")


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("isolated", [False, True])
@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("body", ["empty", "malformed", "non_object"])
def test_http_denial_precedes_any_body_decode_and_keeps_pairing(transport, method, isolated, status, body):
    client, cfg, request, response = transport
    response.status_code = status
    if body == "non_object": response.json.return_value = []
    else: response.json.side_effect = ValueError(body)
    with pytest.raises(SessionError, match="^denied$"):
        client._request(client.binding(), method, "session/active", isolated=isolated)
    response.json.assert_not_called()
    request.assert_called_once()
    assert cfg.paired and cfg.device_token == "synthetic-token"


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("status", [401, 403])
def test_superseded_binding_precedes_denial_without_decoding_old_body(transport, method, status):
    client, cfg, request, response = transport
    response.status_code = status
    def delayed(*args, **kwargs):
        cfg.active_profile_id = "successor-profile"
        return response
    request.side_effect = delayed
    with pytest.raises(SessionError, match="^context_changed$"):
        client._request(client.binding(), method, "session/active", isolated=True)
    response.json.assert_not_called()
    request.assert_called_once()
    assert cfg.paired and cfg.device_token == "synthetic-token"


@pytest.mark.parametrize("method,expected", [("GET", "unavailable"), ("POST", "uncertain")])
def test_server_failure_remains_unavailable_or_uncertain_without_replay(transport, method, expected):
    client, cfg, request, response = transport
    response.status_code = 503
    response.json.side_effect = ValueError("malformed failure")
    with pytest.raises(SessionError, match="^" + expected + "$"):
        client._request(client.binding(), method, "session/active", isolated=True)
    response.json.assert_not_called()
    request.assert_called_once()
    assert cfg.paired and cfg.device_token == "synthetic-token"


@pytest.mark.parametrize("body,code", [
    (None, ""),
    ({"success": False, "error": "active_session_not_found"}, "active_session_not_found"),
])
def test_current_read_distinguishes_proxy_404_from_explicit_session_absence(transport, body, code):
    client, _, request, response = transport
    response.status_code = 404
    if body is None:
        response.iter_content.return_value = [b"404: Not Found"]
        response.iter_content.side_effect = None
    else:
        response.json.return_value = body
    with pytest.raises(SessionError, match="^unavailable$") as failure:
        client.active(client.binding())
    assert failure.value.code == code
    request.assert_called_once()


@pytest.mark.parametrize("code", ["device_not_mapped", "profile_required", "invalid_profile", "profile_access_denied"])
def test_profile_rejection_is_distinct_from_transport_outage_and_never_replayed(transport, code):
    client, cfg, request, response = transport
    response.status_code = 409
    response.json.return_value = {"success": False, "error": code, "message": "private server context"}
    with pytest.raises(SessionError, match="profile_unavailable"):
        client.active(client.binding())
    assert request.call_count == 1
    assert cfg.paired is True
    assert cfg.explicit_profile_id == "explicit-profile"



def _profile_scope_response(response, owner="resolved-profile"):
    response.json.return_value = {"success": True, "owner_profile_id": owner,
        "history_scope": "profile", "user_id": None, "messages": []}


def test_profile_scope_read_is_isolated_closed_and_discards_bodies(transport):
    client, cfg, request, response = transport
    cfg.explicit_profile_id = ""
    _profile_scope_response(response)
    response.json.return_value["messages"] = [{"text": "not imported"}]
    assert client.private_scope_owner(client.binding()) == "resolved-profile"
    args, kw = request.call_args
    assert args == ("GET", "http://fixture.invalid/api/djconnect/v1/ask_dj/history")
    assert kw["params"]["conversation_scope"] == "profile" and kw["params"]["history_contract_version"] == 2
    assert kw["allow_redirects"] is False and kw["stream"] is True
    assert request.call_count == 1


@pytest.mark.parametrize("status,category", [(401, "denied"), (403, None)])
def test_profile_scope_denial_precedes_body_without_replay(transport, status, category):
    client, _, request, response = transport
    response.status_code = status
    response.iter_content.side_effect = AssertionError("denial must not decode body")
    if category:
        with pytest.raises(SessionError, match=category):
            client.private_scope_owner(client.binding())
    else:
        assert client.private_scope_owner(client.binding()) is None
    response.iter_content.assert_not_called()
    assert request.call_count == 1


@pytest.mark.parametrize("changes", [{"history_scope": "user"}, {"owner_profile_id": "other-owner"}, {"owner_profile_id": " owner "}, {"owner_profile_id": None}, {"user_id": "ha-user"}, {"messages": None}, {"messages": ["body"]}])
def test_malformed_profile_scope_cannot_admit_owner(transport, changes):
    client, cfg, _, response = transport
    cfg.explicit_profile_id = ""
    _profile_scope_response(response); response.json.return_value.update(changes)
    with pytest.raises(SessionError, match="invalid"):
        client.private_scope_owner(client.binding())


def test_scope_denial_handling_cannot_be_selected_for_other_routes(transport):
    client, _, request, _ = transport
    with pytest.raises(SessionError, match="invalid"):
        client._request(client.binding(), "POST", "command", {"command": "play"}, private_probe=True)
    request.assert_not_called()


def test_owner_witness_changes_binding_without_config_type_or_selection(transport):
    client, cfg, _, _ = transport
    cfg.explicit_profile_id = cfg.active_profile_id = ""
    client.owner_scope = lambda: ("server-owner", True, 1)
    before = vars(cfg).copy()
    binding = client.binding()
    assert binding.profile_id == binding.resolved_profile_id == "server-owner"
    assert binding.private_authorized and binding.profile_type == binding.privacy_mode == ""
    assert vars(cfg) == before
    client.owner_scope = lambda: ("server-owner", False, 2)
    assert binding != client.binding()


def test_owner_witness_cannot_override_existing_local_choice(transport):
    client, cfg, _, _ = transport
    client.owner_scope = lambda: ("injected", True, 1)
    assert client.binding().profile_id == cfg.explicit_profile_id
    assert not client.binding().private_authorized


def test_display_owner_rejects_local_http_without_sending_bearer(transport):
    client, _, request, _ = transport
    with pytest.raises(SessionError, match="https_required"):
        client.display_owner(client.binding(), "context", {"session_id": "session"})
    request.assert_not_called()


def test_display_owner_uses_closed_device_identity_and_never_retries(transport):
    client, cfg, request, response = transport
    cfg.ha_url = "https://fixture.invalid"
    response.json.return_value = {"success": True, "contract_version": 1}
    client.display_owner(client.binding(), "resolve", {"code": "012345"})
    args, kwargs = request.call_args
    assert args == ("POST", "https://fixture.invalid/api/djconnect/v1/display/owner/resolve")
    assert kwargs["json"] == {
        "contract_version": 1,
        "identity": {"device_id": cfg.device_id, "client_type": "raspberry_pi"},
        "code": "012345",
    }
    assert "X-DJConnect-Profile-ID" not in kwargs["headers"]
    assert not kwargs["allow_redirects"]

    request.reset_mock(side_effect=True)
    request.side_effect = requests.Timeout()
    with pytest.raises(SessionError, match="uncertain"):
        client.display_owner(client.binding(), "revoke", {"session_id": "session", "share_id": "share"})
    with pytest.raises(SessionError, match="invalid"):
        client.display_owner(client.binding(), "resolve", {"code": "012345", "profile_id": "foreign"})
    request.assert_called_once()


@pytest.mark.parametrize("action,change", [
    ("context", {}),
    ("configure", {"policy": {"information": True, "requests": "auto_queue", "max_pending": 3, "screen_focus": False}}),
    ("presentation", {"mode": "vibescape", "dynamics": 0.4}),
])
def test_vibecast_remote_uses_the_paired_owner_identity(transport, action, change):
    client, cfg, request, response = transport
    cfg.ha_url = "https://fixture.invalid"
    response.json.return_value = {"success": True, "contract_version": 1}
    client.vibecast_owner(client.binding(), action, "session", "s" * 43, **change)
    request.assert_called_once()
    args, kwargs = request.call_args
    assert args == ("POST", "https://fixture.invalid/api/djconnect/v1/participation/owner/" + action)
    assert kwargs["json"] == {
        "contract_version": 1, "identity": {"device_id": cfg.device_id, "client_type": "raspberry_pi"},
        "session_id": "session", "share_id": "s" * 43, **change,
    }
    assert not kwargs["allow_redirects"] and "X-DJConnect-Profile-ID" not in kwargs["headers"]


def test_vibecast_remote_rejects_bad_dynamics_on_the_https_owner_route(transport):
    client, cfg, request, _ = transport
    cfg.ha_url = "https://fixture.invalid"
    with pytest.raises(SessionError, match="invalid"):
        client.vibecast_owner(client.binding(), "presentation", "session", "s" * 43,
                              mode="vibescape", dynamics=True)
    request.assert_not_called()


@pytest.mark.parametrize("target", [
    {},
    {"display_id": "d" * 43},
    {"display_id": "d" * 43, "issuer_epoch": "e" * 43, "connection_generation": 0},
    {"display_id": "d" * 43, "issuer_epoch": "e" * 43, "connection_generation": 7},
])
def test_display_transport_serializes_only_the_supported_revoke_shapes(transport, target):
    client, cfg, request, response = transport
    cfg.ha_url = "https://fixture.invalid"
    response.json.return_value = {"success": True, "contract_version": 1, "observation_revision": 8}
    payload = {"session_id": "session", "share_id": "s" * 43, **target}
    assert client.display_owner(client.binding(), "revoke", payload)["observation_revision"] == 8
    request.assert_called_once()
    args, kwargs = request.call_args
    assert args == ("POST", "https://fixture.invalid/api/djconnect/v1/display/owner/revoke")
    assert kwargs["json"] == {
        "contract_version": 1, "identity": {"device_id": cfg.device_id, "client_type": "raspberry_pi"}, **payload,
    }
    assert kwargs["allow_redirects"] is False and "X-DJConnect-Profile-ID" not in kwargs["headers"]


@pytest.mark.parametrize("payload", [
    {"display_id": "d" * 43, "connection_generation": 7},
    {"display_id": "d" * 43, "issuer_epoch": "e" * 43},
    {"issuer_epoch": "e" * 43, "connection_generation": 7},
    {"display_id": "d" * 43, "issuer_epoch": "e" * 43, "connection_generation": True},
    {"display_id": "d" * 43, "issuer_epoch": "e" * 43, "connection_generation": -1},
    {"display_id": "d" * 43, "issuer_epoch": "broken", "connection_generation": 7},
    {"display_id": "d" * 43, "profile_id": "foreign"},
])
def test_display_transport_rejects_partial_or_invalid_target_fences(transport, payload):
    client, cfg, request, _ = transport
    cfg.ha_url = "https://fixture.invalid"
    with pytest.raises(SessionError, match="invalid"):
        client.display_owner(client.binding(), "revoke", {"session_id": "session", "share_id": "s" * 43, **payload})
    request.assert_not_called()
