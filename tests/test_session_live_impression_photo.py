from copy import deepcopy

import pytest

from djconnect_pi.session_live_impression_photo import requested_photo_lease
from djconnect_pi.session_projection import timestamp


@pytest.fixture
def prepared_photo():
    revision = "a" * 64
    source = "https://example.org/original"
    photo = {"photo_id": "photo-a", "revision": revision, "source_url": source,
             "license_url": "https://example.org/license", "alt_text": {"nl": "Een podium"}, "credit": "Maker"}
    media = {"schema_version": 3, "session_id": "session-a", "moment_id": "moment-a", "photo_id": "photo-a",
             "artwork": {"state": "ready", "role": "live_impression", "resolution_basis": "original_bound",
                         "edition_basis": "not_applicable", "source_url": source,
                         "subject": {"provider": "public_research", "type": "event_photo", "uri": "photo-a"},
                         "media_revision": revision, "usage_basis": "licensed_event_image_owner_display",
                         "cache_policy": "no-store", "active_flow_display_allowed": True,
                         "historical_display_allowed": False, "requires_device_auth": True,
                         "crop_allowed": False, "upscale_allowed": False,
                         "url": "/api/djconnect/v1/session/media/image/session-a/asset-a",
                         "captured_at": "2026-11-30T10:00:00Z", "expires_at": "2026-11-30T10:05:00Z",
                         "width": 1024, "height": 768}}
    return {"moment": {"live_impression": {"photos": [photo]}}, "session_media": [media]}


def lease(result, *, card_expiry="2026-11-30T10:02:00Z"):
    return requested_photo_lease(result, "session-a", "moment-a", "nl",
                                 timestamp("2026-11-30T10:01:00Z"), timestamp(card_expiry))


def test_original_photo_lease_never_outlives_the_requested_card(prepared_photo):
    assert lease(prepared_photo) == {
        "session_id": "session-a", "path": "/api/djconnect/v1/session/media/image/session-a/asset-a",
        "deadline": timestamp("2026-11-30T10:02:00Z"), "width": 1024, "height": 768,
        "alt": "Een podium", "credit": "Maker",
    }
    assert lease(prepared_photo, card_expiry="2026-11-30T10:00:00Z") is None
    prepared_photo["session_media"].append(deepcopy(prepared_photo["session_media"][0]))
    assert lease(prepared_photo) is None


@pytest.mark.parametrize(("field", "value"), [
    ("media_revision", "b" * 64),
    ("url", "https://example.org/original"),
    ("url", "/api/djconnect/v1/session/media/image/session-b/asset-a"),
    ("requires_device_auth", False),
    ("active_flow_display_allowed", False),
    ("historical_display_allowed", True),
    ("expires_at", "2026-11-30T10:05:01Z"),
    ("width", 4096),
])
def test_only_the_exact_managed_owner_asset_is_admitted(prepared_photo, field, value):
    prepared_photo["session_media"][0]["artwork"][field] = value
    assert lease(prepared_photo) is None
