from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from djconnect_pi.session_horizon_preview import HorizonPreview


def expiry(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


@pytest.fixture
def observation():
    source_id = "S" * 22
    track = {"item_id": sha256(f"spotify:track:{source_id}".encode()).hexdigest()[:24],
             "title": "Original next track", "artist": "Original artist",
             "source_url": f"https://open.spotify.com/track/{source_id}"}
    preview = {"contract_version": 1, "type": "horizon", "session_id": "session", "preview_id": "a" * 64,
               "current_item_id": "playing-track", "text": "DJ preview", "expires_at": expiry(120), "track": track}
    session = {"session_id": "session", "broadcast": {
        "session": {"session_id": "session", "runtime_state": "active"}, "horizon_moment": preview,
    }}
    return session, {"state": "playing", "item_id": "playing-track", "duration_ms": 180_000, "position_ms": 150_000}


def test_horizon_preview_keeps_the_earliest_deadline_and_owner_scope(observation):
    session, playback = observation
    horizon = HorizonPreview()
    scope = ("owner", "session", "playing-track")
    horizon.receive(session, scope, playback, 100)
    assert horizon.snapshot(scope, 100)["title"] == "Original next track"
    assert not horizon.snapshot(("different-owner", *scope[1:]), 100)
    changed = deepcopy(session)
    changed["broadcast"]["horizon_moment"]["expires_at"] = expiry(140)
    horizon.receive(changed, scope, playback, 115)
    assert horizon.snapshot(scope, 119)
    assert horizon.expire(scope, 120)
    horizon.receive(changed, scope, playback, 121)
    assert not horizon.snapshot(scope, 121)


@pytest.mark.parametrize("path,allowed", [
    ("/api/djconnect/v1/image_proxy/" + "X" * 24, True),
    ("https://fixture.invalid/api/djconnect/v1/image_proxy/" + "X" * 24, False),
    ("/api/djconnect/v1/image_proxy/" + "X" * 24 + "?other=1", False),
    ("/api/djconnect/v1/image_proxy/invalid", False),
])
def test_horizon_artwork_requires_the_confirmed_relative_proxy_path_and_preview_lease(observation, path, allowed):
    session, playback = observation
    preview = session["broadcast"]["horizon_moment"]
    preview["track"]["artwork_url"] = path
    scope = ("owner",)
    horizon = HorizonPreview()
    horizon.receive(session, scope, playback, 100)
    assert horizon.snapshot(scope, 100)["preview_id"] == preview["preview_id"]
    lease = horizon.artwork(scope, 100)
    if allowed:
        assert lease == {"session_id": "session", "preview_id": preview["preview_id"],
                         "item_id": preview["track"]["item_id"], "source_url": preview["track"]["source_url"],
                         "path": path, "deadline": 120}
        assert not horizon.artwork(scope, 120)
        assert not horizon.artwork(("other-owner",), 100)
    else:
        assert lease is None


@pytest.mark.parametrize("change", ["wrong_item", "wrong_hash", "wrong_source", "wide_window", "shared", "expired", "paused"])
def test_horizon_preview_withdraws_when_the_original_qualification_changes(observation, change):
    session, playback = observation
    horizon = HorizonPreview()
    scope = ("owner", "session", "playing-track")
    horizon.receive(session, scope, playback, 100)
    assert horizon.snapshot(scope, 100)
    preview = session["broadcast"]["horizon_moment"]
    if change == "wrong_item":
        playback["item_id"] = "other"
    elif change == "wrong_hash":
        preview["track"]["item_id"] = "other"
    elif change == "wrong_source":
        preview["track"]["source_url"] += "?tracking=true"
    elif change == "wide_window":
        playback["position_ms"] = 100_000
    elif change == "shared":
        scope = None
    elif change == "paused":
        playback["state"] = "paused"
    else:
        preview["expires_at"] = expiry(100)
    horizon.receive(session, scope, playback, 101)
    assert not horizon.snapshot(scope, 101)
