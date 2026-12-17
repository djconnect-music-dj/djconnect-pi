from copy import deepcopy
from unittest.mock import Mock

import pytest

from djconnect_pi.session_live_impression_photo import (
    flow_photo_leases,
    original_photo,
    photo_was_withdrawn,
    prepared_photo_lease,
    public_photo,
    requested_photo_leases,
)
from djconnect_pi.session_projection import timestamp
from djconnect_pi.session_transport import (
    SessionBinding,
    SessionError,
    SessionTransport,
)


@pytest.fixture
def prepared_photo():
    revision = "a" * 64
    source = "https://example.org/original"
    photo = {"photo_id": "photo-a", "revision": revision, "source_url": source,
             "license_url": "https://example.org/license", "alt_text": {"nl": "Een podium"}, "credit": "Maker",
             "width": 1024, "height": 768}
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
    leases = requested_photo_leases(result, "session-a", "moment-a", "nl",
                                    timestamp("2026-11-30T10:01:00Z"), timestamp(card_expiry))
    return next(iter(leases), None)


def test_original_photo_lease_never_outlives_the_requested_card(prepared_photo):
    assert lease(prepared_photo) == {
        "session_id": "session-a", "target_id": "moment-a", "path": "/api/djconnect/v1/session/media/image/session-a/asset-a",
        "deadline": timestamp("2026-11-30T10:02:00Z"), "width": 1024, "height": 768,
        "alt": "Een podium", "credit": "Maker", "photo_id": "photo-a", "revision": "a" * 64,
        "source_url": "https://example.org/original", "license_url": "https://example.org/license",
        "caption": "", "license": "",
    }
    assert lease(prepared_photo, card_expiry="2026-11-30T10:00:00Z") is None
    prepared_photo["session_media"].append(deepcopy(prepared_photo["session_media"][0]))
    assert lease(prepared_photo) is None


def test_photo_detail_uses_original_attribution_and_hides_the_managed_path(prepared_photo):
    original = prepared_photo["moment"]["live_impression"]["photos"][0]
    original.update(caption="An evening at the hall", license="CC BY-SA", author="Nora")
    frame = public_photo("pixels", lease(prepared_photo))
    assert frame["caption"] == original["caption"]
    assert frame["source_url"] == original["source_url"]
    assert frame["license"] == original["license"] and frame["license_url"] == original["license_url"]
    assert frame["credit"] == "Maker · Nora"
    assert "path" not in frame and "deadline" not in frame


def test_requested_impression_can_show_a_later_photo_with_its_own_display_grant(prepared_photo):
    photos = prepared_photo["moment"]["live_impression"]["photos"]
    original = photos[0]
    photos.insert(0, {**original, "photo_id": "unlicensed-photo"})
    assert lease(prepared_photo)["photo_id"] == original["photo_id"]
    photos.append(dict(original))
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
    ("width", 900),
    ("height", 700),
])
def test_only_the_exact_managed_owner_asset_is_admitted(prepared_photo, field, value):
    prepared_photo["session_media"][0]["artwork"][field] = value
    assert lease(prepared_photo) is None


def test_original_photo_requires_declared_dimensions(prepared_photo):
    prepared_photo["moment"]["live_impression"]["photos"][0].pop("width")
    assert lease(prepared_photo) is None


def test_flow_photo_matches_the_native_audience_and_presentation_deadline(prepared_photo):
    sid, mid = "session-a", "moment-a"
    now = timestamp("2026-11-30T10:01:00Z")
    impression = prepared_photo["moment"]["live_impression"]
    [original] = impression["photos"]
    impression["photos"].insert(0, {**original, "photo_id": "unlicensed-photo"})
    impression.update(schema_version=1, event={
        "event_id": "event-a", "artist": "Artist", "venue": "Hall", "city": "",
        "date": "2020", "date_precision": "year", "relationship": "same_artist",
    })
    moment = {"moment_id": mid, "session_id": sid, "type": "live_impression",
              "knowledge_intent": {"type": "live_impression"}, "presentation_intent": {"visibility": "owner_only"},
              "title": "A night at the hall", "summary": "Lead", "content": "Story", "actions": []}
    moment["live_impression"] = impression
    deadline = "2026-11-30T10:01:30Z"
    grant = {"moment_id": mid, "qualification": "qualified", "executable_actions": [],
             "current_display_allowed": True, "active_flow_display_allowed": True,
             "source_expires_at": None, "display_expires_at": deadline}
    native = {"schema_version": 1, "session_id": sid, "revocation_scope": "session", "revision": "native-revision",
              "current_moment_id": mid, "admissions": [grant], "active_flow_moment_ids": [mid]}
    session = {"session_id": sid, "runtime_state": "active", "broadcast": {
        "session": {"session_id": sid}, "native_delivery": native, "dj_moments": [moment],
        "session_flow": {"items": [{"item_type": "dj_moment", "moment_id": mid}]},
        "session_media": prepared_photo["session_media"],
    }}
    assert not flow_photo_leases(session, "nl", now)
    artwork = prepared_photo["session_media"][0]["artwork"]
    artwork["current_display_allowed"] = True
    assert flow_photo_leases(session, "nl", now)[0]["deadline"] == timestamp(deadline)
    artwork["active_flow_display_allowed"] = False
    assert not flow_photo_leases(session, "nl", timestamp(deadline))
    artwork["active_flow_display_allowed"] = True
    artwork["current_display_allowed"] = False
    assert flow_photo_leases(session, "nl", timestamp(deadline))[0]["deadline"] == timestamp(artwork["expires_at"])
    native["current_moment_id"] = None
    assert flow_photo_leases(session, "nl", now)[0]["moment_id"] == mid
    grant["active_flow_display_allowed"] = False
    assert not flow_photo_leases(session, "nl", now)


def test_retained_photo_accepts_only_the_exact_entry_and_audience(prepared_photo):
    input_photo = original_photo(prepared_photo["moment"]["live_impression"], "nl")
    media = prepared_photo["session_media"][0]
    media.pop("moment_id")
    media["entry_id"] = "entry-a"
    media["artwork"].update(historical_display_allowed=True, current_display_allowed=False,
                            active_flow_display_allowed=False)
    now, deadline = timestamp("2026-11-30T10:01:00Z"), timestamp("2026-11-30T10:02:00Z")
    rows = prepared_photo["session_media"]
    assert prepared_photo_lease(input_photo, rows, "session-a", ("entry_id", "entry-a"), "historical",
                                now, deadline)["deadline"] == deadline
    assert prepared_photo_lease(input_photo, rows, "session-a", ("entry_id", "entry-b"), "historical",
                                now, deadline) is None
    media["artwork"]["active_flow_display_allowed"] = True
    assert prepared_photo_lease(input_photo, rows, "session-a", ("entry_id", "entry-a"), "historical",
                                now, deadline) is None


def test_only_a_closed_receipt_for_the_original_photo_confirms_withdrawal():
    receipt = {"schema_version": 3, "session_id": "session-a", "entry_id": "entry-a", "photo_id": "photo-a",
               "artwork": {"state": "withdrawn", "reason": "source_withdrawn", "current_display_allowed": False,
                           "active_flow_display_allowed": False, "historical_display_allowed": False}}
    assert photo_was_withdrawn(receipt, "session-a", "entry-a", "photo-a")
    assert not photo_was_withdrawn(receipt, "session-a", "entry-a", "other-photo")
    assert not photo_was_withdrawn({**receipt, "moment_id": "moment-a"}, "session-a", "entry-a", "photo-a")
    assert not photo_was_withdrawn({**receipt, "artwork": {**receipt["artwork"], "state": "unavailable"}},
                                   "session-a", "entry-a", "photo-a")
    receipt["artwork"]["historical_display_allowed"] = True
    assert not photo_was_withdrawn(receipt, "session-a", "entry-a", "photo-a")


def test_saved_photo_prepare_requires_an_authorized_profile_and_closed_target():
    transport = SessionTransport(lambda: None)
    transport._request = Mock()
    binding = SessionBinding("https://fixture.invalid", "device", "test-token", "profile", "profile", False,
                             "personal", "private", "nl")
    transport.prepare_saved_impression_photo(binding, "session-a", "entry-a", "photo-a")
    transport._request.assert_called_once_with(binding, "POST", "session/media/prepare", {
        "contract_version": 3, "session_id": "session-a", "targets": [{"entry_id": "entry-a", "photo_id": "photo-a"}],
    }, isolated=True, timeout=(5, 22))
    transport._request.reset_mock()
    unauthorized = SessionBinding("https://fixture.invalid", "device", "test-token", "profile", "other-profile", False,
                                  "personal", "private", "nl")
    with pytest.raises(SessionError):
        transport.prepare_saved_impression_photo(unauthorized, "session-a", "entry-a", "photo-a")
    with pytest.raises(SessionError):
        transport.prepare_saved_impression_photo(binding, "session-a", "../entry-a", "photo-a")
    transport._request.assert_not_called()
