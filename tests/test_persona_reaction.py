from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from djconnect_pi.persona_reaction import ReactionScope


@pytest.fixture
def reaction(monkeypatch):
    monkeypatch.setattr("djconnect_pi.persona_reaction.monotonic", lambda: 10)
    monkeypatch.setattr("djconnect_pi.persona_reaction.time", lambda: 1000)
    scope = ReactionScope("session", "generation", 1, "club_dj", 2, "groove", 3, "nl", "text_only")
    expiry = datetime.fromtimestamp(1020, timezone.utc).isoformat()
    result = {
        "persona_reaction": {
            "schema_version": 1, "reaction_id": "original", "kind": "playful",
            "session": {"session_id": "session", "generation": "generation", "revision": 1},
            "text": "Laat die plaat maar draaien.", "locale": "nl",
            "persona": "club_dj", "persona_revision": 2, "mood": "groove", "mood_revision": 3,
            "expires_at": expiry, "content_basis": "core_owned_curated_reaction_v1",
            "history_publication": False, "cache_policy": "private,no-store",
            "speech": {"state": "unavailable", "reason": "announcement_text_only",
                       "segments": [], "processors": []},
        },
        "delivery": {"local": "not_requested", "ha_speaker": "not_requested", "audible": "not_proven"},
    }
    return scope, result, {"expires_at": expiry}


def test_reaction_deadline_is_bounded_by_original_dispatch_and_observer(reaction):
    scope, result, observer = reaction
    assert scope.admit("original", "playful", result, observer, 4) == ("Laat die plaat maar draaien.", 30)
    assert scope.admit("original", "playful", result, observer, -3) == ("Laat die plaat maar draaien.", 27)
    assert scope.admit("original", "playful", result, observer, -20) is None
    assert scope.admit("original", "playful", result, {"expires_at": ""}, 4) is None


def test_speaker_mode_accepts_only_cores_text_fallback(reaction):
    scope, result, observer = reaction
    speaker_scope = replace(scope, announcement_output="ha_speaker")
    assert speaker_scope.admit("original", "playful", result, observer, 4) is None
    result["persona_reaction"]["speech"]["reason"] = "persona_reaction_speaker_not_qualified"
    result["delivery"]["ha_speaker"] = "not_qualified"
    assert scope.admit("original", "playful", result, observer, 4) is None
    assert speaker_scope.admit("original", "playful", result, observer, 4) == ("Laat die plaat maar draaien.", 30)
    result["delivery"]["ha_speaker"] = "requested"
    assert speaker_scope.admit("original", "playful", result, observer, 4) is None


@pytest.mark.parametrize("output", ["client_device", "both"])
def test_device_output_accepts_curated_text_without_an_audio_asset(reaction, output):
    scope, result, observer = reaction
    device_scope = replace(scope, announcement_output=output)
    assert device_scope.admit("original", "playful", result, observer, 4) is None

    speech = {
        "schema_version": 1, "source_kind": "core_owned_persona_reaction",
        "state": "available", "processor": "local_on_device", "audio_state": "renderer_pending",
        "reference": {"reaction_id": "original", "session_id": "session"},
        "cache_policy": "private,no-store", "effective_voice": None,
    }
    result["persona_reaction"]["speech"] = speech
    result["delivery"]["local"] = "renderer_pending"
    if output == "both":
        result["delivery"]["ha_speaker"] = "not_qualified"
    assert device_scope.admit("original", "playful", result, observer, 4) == ("Laat die plaat maar draaien.", 30)
    speech["audio_reference"] = {"asset_id": "unexpected"}
    assert device_scope.admit("original", "playful", result, observer, 4) is None


@pytest.mark.parametrize(("field", "replacement"), [
    ("schema_version", True),
    ("session", {"session_id": "session", "generation": "generation", "revision": True}),
    ("reaction_id", "another"),
    ("kind", "easter_egg"),
    ("locale", "en"),
    ("persona_revision", 3),
    ("mood_revision", 4),
    ("history_publication", 0),
    ("speech", {"state": "available"}),
    ("text", " "),
])
def test_reaction_rejects_replaced_scope_or_non_text_delivery(reaction, field, replacement):
    scope, result, observer = reaction
    changed = deepcopy(result)
    changed["persona_reaction"][field] = replacement
    assert scope.admit("original", "playful", changed, observer, 4) is None
    result["delivery"]["local"] = "requested"
    assert scope.admit("original", "playful", result, observer, 4) is None
