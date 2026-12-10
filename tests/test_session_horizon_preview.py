import base64
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from djconnect_pi.session_horizon_preview import HorizonPreview, HorizonPreviewArtwork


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


def test_horizon_artwork_fetch_returns_only_the_rounded_bounded_preview(observation):
    session, playback = observation
    preview = session["broadcast"]["horizon_moment"]
    path = "/api/djconnect/v1/image_proxy/" + "X" * 24
    preview["track"]["artwork_url"] = path
    horizon = HorizonPreview()
    scope = ("owner",)
    horizon.receive(session, scope, playback, 100)
    lease = horizon.artwork(scope, 100)
    binding = SimpleNamespace(ha_url="https://owner-ha.invalid")
    image = QImage(450, 450, QImage.Format.Format_RGB32)
    image.fill(QColor("#166c9c"))

    class FixtureResponse:
        status_code = 200

        def __enter__(self):
            data = QBuffer()
            assert data.open(QIODevice.OpenModeFlag.WriteOnly) and image.save(data, "PNG")
            self.body = bytes(data.data())
            self.headers = {"Content-Type": "image/png", "Content-Length": str(len(self.body))}
            return self

        def __exit__(self, *exc):
            return False

        def iter_content(self, size):
            yield self.body

    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.get.return_value = FixtureResponse()
    owner = SimpleNamespace()
    with patch("djconnect_pi.session_forecast_image.requests.Session", return_value=client):
        pixels = HorizonPreviewArtwork.fetch(owner, binding, lease, lambda: True)
        assert not HorizonPreviewArtwork.fetch(owner, binding, lease, lambda: False)
        assert not HorizonPreviewArtwork.fetch(owner, binding, {
            **lease, "path": preview["track"]["source_url"],
        }, lambda: True)
    client.get.assert_called_once()
    assert client.get.call_args.args == (binding.ha_url + path,)
    assert client.get.call_args.kwargs["allow_redirects"] is False
    assert client.get.call_args.kwargs["headers"] == {
        "Accept": "image/png,image/jpeg", "Cache-Control": "no-store",
    }
    mapped = HorizonPreviewArtwork.public_pixels(SimpleNamespace(desired=lease), pixels)
    assert mapped["preview_id"] == preview["preview_id"] and mapped["source_url"] == preview["track"]["source_url"]
    assert isinstance(mapped["source"], str) and mapped["source"].startswith("data:image/png;base64,")
    rounded = QImage.fromData(base64.b64decode(mapped["source"].partition(",")[2]))
    assert rounded.width() == rounded.height() == 128
    assert rounded.pixelColor(0, 0).alpha() == 0
    assert rounded.pixelColor(64, 64).name() == "#166c9c"
