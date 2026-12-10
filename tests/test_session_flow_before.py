"""Private older Flow response/continuation checks without any live server."""

import pytest

from djconnect_pi.session_flow_before import (
    FLOW_PAGE_LIMIT,
    MAX_FLOW_WINDOW_ROWS,
    FlowWindow,
    decode_before,
    decode_forward_anchor,
    supports_flow_before,
)
from djconnect_pi.session_transport import SessionError

NOW = 1770000000


def row(order):
    return {"entry_id": str(order), "order": order, "session_id": "fixture",
            "kind": "dj_silence", "text": None, "speech_available": False,
            "historical_view_only": True, "current_display_allowed": False,
            "occurred_at": "2026-01-02T10:00:00Z", "retained_until": "2099-01-01T00:00:00Z"}


def response(low=72, high=91, **changes):
    return {"success": True, "schema_version": 2, "history_contract_version": 2,
            "session": {"session_id": "fixture", "lifecycle_status": "ACTIVE"},
            "window": "before", "anchor_entry_id": "92", "revision": "rev", "window_limit": FLOW_PAGE_LIMIT,
            "coverage": "bounded_saved_entry_window", "next_cursor": None, "previous_cursor": "older",
            "scan_complete": False, "has_earlier": True,
            "scanned_order_min": low, "scanned_order_max": high,
            "entries": [row(order) for order in range(low, high+1)], **changes}


def older(data, *, cutoff=92, cursor=""):
    return decode_before(data, session_id="fixture", anchor="92", revision="rev", cutoff=cutoff,
                         cursor=cursor, now=NOW)


@pytest.mark.parametrize("change", [
    {"window": "tail"}, {"anchor_entry_id": "93"}, {"revision": "different"}, {"window_limit": True},
    {"has_earlier": False}, {"scan_complete": True}, {"previous_cursor": ""},
    {"schema_version": 1}, {"history_contract_version": 1}, {"next_cursor": "forward"},
    {"session": {"session_id": "other", "lifecycle_status": "ACTIVE"}},
    {"session": {"session_id": "fixture", "lifecycle_status": "ENDED"}},
    {"scanned_order_max": 92}, {"scanned_order_min": 73},
    {"entries": [row(80), row(80)]}, {"entries": [row(91), row(80)]},
    {"entries": [{**row(80), "retained_until": "2020-01-01T00:00:00Z"}]},
])
def test_bad_before_response_cannot_publish(change):
    with pytest.raises(SessionError):
        older(response(**change))


def test_empty_scanning_advances_continuation_without_loss_and_detects_replay():
    accepted, cutoff, key = older(response(entries=[]))
    assert accepted == [] and cutoff == 72 and key == "older"
    with pytest.raises(SessionError):
        older(response(entries=[]), cursor=key)
    with pytest.raises(SessionError):
        older(response(entries=[], previous_cursor="new"), cutoff=cutoff)
    assert older(response(entries=[], scanned_order_min=None, scanned_order_max=None,
                          scan_complete=True, has_earlier=False, previous_cursor=None)) == ([], None, None)


def test_backward_and_forward_windows_remain_contiguous_and_bounded_after_420():
    tail = [row(i) for i in range(401, 421)]
    view = FlowWindow(("binding", "fixture"), "rev", tail, True)
    for lower in range(381, 0, -20):
        edge = view.edge("older")
        upper = lower + 20
        assert edge[0] == "401" and edge[1] == upper
        view.add_older(edge, [row(i) for i in range(lower, upper)], lower, str(lower) if lower != 1 else None)
        assert len(view.rows) <= MAX_FLOW_WINDOW_ROWS
        assert [r["order"] for r in view.rows] == list(range(lower, min(421, lower + MAX_FLOW_WINDOW_ROWS)))
    assert not view.older and view.newer
    while edge := view.edge("newer"):
        low = edge[1] + 1
        view.add_newer([row(i) for i in range(low, min(421, low + 19))], tail)
    assert view.rows[-1]["order"] == 420 and view.older
    assert len(view.rows) == MAX_FLOW_WINDOW_ROWS
    assert view.edge("older") == (view.rows[0]["entry_id"], view.rows[0]["order"], "")


def test_forward_revisit_includes_only_later_rows_and_requires_exact_anchor():
    data = response(92, 111, window="anchor", has_earlier=None, previous_cursor=None)
    kwargs = {"session_id": "fixture", "anchor": "92", "revision": "rev", "now": NOW, "order": 92}
    assert [row["order"] for row in decode_forward_anchor(data, **kwargs)] == list(range(93, 112))
    with pytest.raises(SessionError):
        decode_forward_anchor({**data, "entries": data["entries"][1:]}, **kwargs)


@pytest.mark.parametrize("capability, version, supported", [(True, 1, True), (1, 1, False), (True, True, False),
                                                           (True, 2, False), (False, 1, False)])
def test_only_literal_capability_and_version_negotiated(capability, version, supported):
    assert supports_flow_before({"capabilities": {"session_history_before": capability},
                                "contract_versions": {"session_history_before": version}}) is supported


def test_expired_original_anchor_is_lost_even_after_sliding_out_of_rendered_window():
    tail = [row(i) for i in range(401, 421)]
    tail[0]["retained_until"] = "2026-02-02T03:00:00Z"
    view = FlowWindow(("binding", "fixture"), "rev", tail, True)
    for lower in range(381, 260, -20):
        edge = view.edge("older")
        view.add_older(edge, [row(i) for i in range(lower, lower+20)], lower, str(lower))
    assert view.anchor == "401" and not any(entry["entry_id"] == "401" for entry in view.rows)
    assert view.expired(1771000000)


def test_backward_transport_uses_existing_detail_route_and_exact_params():
    from unittest.mock import Mock

    from djconnect_pi.config import Config
    from djconnect_pi.session_transport import SessionTransport

    transport = SessionTransport(lambda: Config())
    request = Mock(return_value={"success": True})
    transport._request = request
    authority = Mock(return_value=True)
    transport.timeline_before("binding", "fixture", anchor_entry_id="entry 92", revision="rev",
                              cursor="signed", scope_current=authority)
    request.assert_called_once_with("binding", "GET", "session/history/fixture",
                                    {"window": "before", "anchor_entry_id": "entry 92", "revision": "rev",
                                     "history_contract_version": 2, "cursor": "signed", "limit": 20},
                                    scope_current=authority)
    for bad in ({"revision": ""}, {"anchor_entry_id": "x"*257}, {"cursor": "x"*4097}):
        with pytest.raises(SessionError):
            transport.timeline_before("binding", "fixture", **({"anchor_entry_id": "entry", "revision": "rev"} | bad))
    request.assert_called_once()
