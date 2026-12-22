"""Released Core public_session/session_retained rule; synthetic owner reads."""
from copy import deepcopy
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from test_session_controller import clock_fixture, enable_search
from test_session_history_view import search_fixture, timeline_fixture

from djconnect_pi.session_projection import history_page
from djconnect_pi.session_transport import HISTORY_TEMPORARY_UNAVAILABLE, SessionError

pytest_plugins = ["test_session_controller"]


def page(now, status="ENDED"):
    stamp = datetime.fromtimestamp(now - 86400 + 5, UTC).isoformat()
    return {"success": True, "schema_version": 2, "history_contract_version": 2,
        "retention_days": 1, "retention_revision": 1, "revision": "owner-r1", "next_cursor": "opaque-next",
        "sessions": [{"session_id": "saved", "revision": "session-r1", "lifecycle_status": status,
            "created_at": stamp, "started_at": stamp, "ended_at": stamp if status == "ENDED" else "",
            "interrupted_at": stamp if status == "INTERRUPTED" else ""}]}


@pytest.mark.parametrize("status", ["ENDED", "INTERRUPTED", "ACTIVE", "OPENING"])
def test_header_deadline_uses_explicit_policy_and_released_lifecycle_rule(status):
    now = 1792454400
    raw = page(now, status); original = deepcopy(raw)
    result = history_page(raw, now=now)
    assert raw == original
    deadline = result["sessions"][0]["_history_deadline"]
    assert deadline == (now + 5 if status in {"ENDED", "INTERRUPTED"} else None)
    if deadline:
        with pytest.raises(SessionError): history_page(raw, now=deadline)


@pytest.mark.parametrize("days", [None, True, 0, 91, "1"])
def test_nonempty_list_does_not_invent_a_retention_policy(days):
    raw = page(1792454400);raw["retention_days"] = days
    with pytest.raises(SessionError): history_page(raw, now=1792454400)


def test_header_rejects_unknown_lifecycle_and_unzoned_retention_stamp():
    for mutation in ["status", "stamp"]:
        raw = page(1792454400)
        if mutation == "status": raw["sessions"][0]["lifecycle_status"] = "unknown"
        else: raw["sessions"][0]["ended_at"] = "2026-10-19T00:00:00"
        with pytest.raises(SessionError): history_page(raw, now=1792454400)


def test_list_and_open_detail_with_longer_entry_expiry_withdraw_atomically(controller):
    owner, backend = controller
    host = clock_fixture(owner);enable_search(owner)
    owner.transport.history = Mock(return_value=page(host.wall))
    owner.loadHistory();backend.jobs.pop()()
    tail = timeline_fixture();tail["session"]["session_id"] = "saved"
    for row in tail["entries"]: row["session_id"] = "saved";row["retained_until"] = "9999-01-01T00:00:00Z"
    owner.transport.timeline = Mock(return_value=tail)
    owner.openSaved("saved");backend.jobs.pop()()
    assert owner.state["timeline"]["entries"]
    assert owner._timeline["_session_deadline"] == host.wall + 5
    owner._search = {"session_id": "saved", "matches": tail["entries"]}
    changed = Mock();owner.changed.connect(changed)
    host.tick = 5
    assert not owner.state["sessions"] and not owner.state["timeline"] and not owner.state["search"]
    assert not owner.state["has_more_sessions"] and owner._history_dirty
    host.wall -= 3600;owner._expire()
    changed.assert_called_once()
    assert not owner.state["sessions"] and not owner.state["timeline"]
    owner.loadHistory();backend.jobs.pop()()
    assert not owner.state["sessions"]  # unchanged old response cannot revive after rollback


def test_list_expiring_on_gui_queue_clears_previous_headers(controller):
    owner, backend = controller
    host = clock_fixture(owner);enable_search(owner)
    owner._sessions = [{"session_id": "old"}]
    owner.transport.history = Mock(return_value=page(host.wall))
    queued = []
    owner._ready.disconnect(owner._apply);owner._ready.connect(queued.append)
    owner.loadHistory();backend.jobs.pop()()
    assert queued[0]["history"]["sessions"]
    host.tick = 5;owner._apply(queued.pop())
    assert owner.state["sessions"] == [] and not owner.state["has_more_sessions"]
    assert owner.state["error"] == "unavailable"


@pytest.fixture
def opened_terminal_timeline(controller):
    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    archive = page(host.wall)
    owner.transport.history = Mock(return_value=archive)
    owner.loadHistory()
    backend.jobs.pop()()
    tail = timeline_fixture()
    tail["session"] = {**archive["sessions"][0], "read_only": True}
    for row in tail["entries"]:
        row.update(session_id="saved", retained_until="9999-01-01T00:00:00Z")
    owner.transport.timeline = Mock(return_value=tail)
    owner.openSaved("saved")
    backend.jobs.pop()()
    return owner, backend, host


@pytest.mark.parametrize("failure", ["offline", "temporary", "withdrawn", "denied", "rejected_cursor", "profile_changed"])
def test_saved_timeline_refresh_keeps_only_authorized_unexpired_entries(opened_terminal_timeline, failure):
    owner, backend, host = opened_terminal_timeline
    selected = owner.state["timeline"]["entries"][0]["entry_id"]
    owner._timeline["selected_entry_id"] = selected
    original = owner.state["timeline"]
    positioned, finished = Mock(), Mock()
    owner.timelineUpdated.connect(positioned)
    owner.savedRefreshFinished.connect(finished)

    if failure == "rejected_cursor":
        owner._timeline["_page_cursor"] = "rejected-cursor"
        owner.transport.timeline.side_effect = [SessionError("conflict"), SessionError("offline")]
    elif failure == "temporary":
        owner.transport.timeline.side_effect = SessionError("unavailable", HISTORY_TEMPORARY_UNAVAILABLE)
    elif failure == "withdrawn":
        owner.transport.timeline.side_effect = SessionError("unavailable", "history_unavailable")
    else:
        owner.transport.timeline.side_effect = SessionError("denied" if failure == "denied" else "offline")
    owner.refreshSaved(selected, True)
    if failure == "profile_changed":
        backend.cfg.explicit_profile_id = backend.cfg.active_profile_id = "another-owner"
        assert not owner.state["timeline"]
    backend.jobs.pop()()

    if failure in {"offline", "temporary"}:
        assert owner.state["timeline"] == original
        assert owner.state["error"] == ("offline" if failure == "offline" else "unavailable")
        assert not owner.state["saved_open_retry"]
        positioned.assert_called_once_with(selected)
        finished.assert_called_once_with(False)
        host.tick = 5
    elif failure == "rejected_cursor":
        assert owner.transport.timeline.call_args_list[-2].kwargs["cursor"] == "rejected-cursor"
        assert owner.transport.timeline.call_args.kwargs == {"window": "anchor", "anchor_entry_id": selected}
        assert not owner.state["saved_open_retry"]
    assert not owner.state["timeline"]


@pytest.mark.parametrize(("manual", "outcome"), [
    (False, "success"), (False, "offline"), (False, "denied"), (False, "expired"), (True, "success"),
])
def test_saved_timeline_auto_retry_keeps_failure_until_recovery(opened_terminal_timeline, manual, outcome):
    owner, backend, host = opened_terminal_timeline
    timeline = owner.state["timeline"]
    owner.transport.timeline.side_effect = SessionError("offline")
    owner.refreshSaved()
    backend.jobs.pop()()
    assert owner.state["error"] == "offline"
    finished = Mock()
    owner.savedRefreshFinished.connect(finished)
    owner.transport.timeline.side_effect = SessionError(outcome) if outcome in {"offline", "denied"} else None
    owner.refreshSaved(manual=manual)
    assert owner.busy is manual
    assert owner.state["timeline"] == timeline
    assert owner.state["error"] == ("" if manual else "offline")
    if outcome == "expired":
        host.tick = 5
        assert not owner.state["timeline"]
    backend.jobs.pop()()
    assert owner.state["error"] == {"success": "", "expired": "unavailable"}.get(outcome, outcome)
    assert owner.state["timeline"] == (timeline if outcome in {"offline", "success"} else {})
    if manual:
        finished.assert_called_once_with(True)
    else:
        finished.assert_not_called()


@pytest.mark.parametrize(("action", "failure"), [
    ("search", SessionError("offline")),
    ("moreSearch", SessionError("offline")),
    ("refreshSearch", SessionError("invalid")),
    ("refreshSearch", SessionError("conflict")),
    ("refreshSearch", SessionError("denied")),
    ("refreshSearch", SessionError("unavailable", "history_unavailable")),
    ("refreshSearch", SessionError("unavailable", "history_contract_upgrade_required")),
])
def test_saved_search_failure_does_not_reuse_prior_results(opened_terminal_timeline, action, failure):
    owner, backend, host = opened_terminal_timeline
    timeline = owner.state["timeline"]

    match_page = search_fixture()
    match_page.update(session_id="saved", complete=False, next_cursor="search-cursor", total_count=None)
    match_page["matches"][0].update(session_id="saved", retained_until="9999-01-01T00:00:00Z")
    query = match_page["query"]
    owner.transport.search = Mock(return_value=match_page)
    if action != "search":
        owner.search("saved", query)
        backend.jobs.pop()()
        assert owner.state["search"]["next_cursor"] == "search-cursor"
    if action == "moreSearch":
        owner.transport.search.side_effect = [match_page, failure]
        owner.moreSearch()
    elif action == "refreshSearch":
        owner.transport.search.side_effect = failure
        owner.refreshSearch()
    else:
        owner.transport.search.side_effect = failure
        owner.search("saved", query)
    backend.jobs.pop()()

    if failure.category not in {"offline", "invalid"}:
        assert not owner.state["timeline"] and not owner.state["search"]
        return
    assert owner.state["timeline"] == timeline
    assert owner.state["search"] == {"session_id": "saved", "query": query, "error": failure.category}
    assert not owner.state["error"]
    owner.refreshSearch()
    owner.moreSearch()
    assert not backend.jobs
    owner.refreshSaved()
    backend.jobs.pop()()
    assert owner.state["search"]["error"] == failure.category
    owner.transport.search.side_effect = None
    owner.search("saved", query)
    backend.jobs.pop()()
    assert owner.transport.search.call_args.kwargs["cursor"] == ""
    assert owner.state["search"]["matches"] and not owner.state["search"].get("error")
    host.tick = 5
    assert not owner.state["timeline"] and not owner.state["search"]


@pytest.mark.parametrize("failure", [SessionError("offline"), SessionError("unavailable", HISTORY_TEMPORARY_UNAVAILABLE)])
def test_temporary_archive_refresh_failure_retains_only_original_headers_until_expiry(controller, failure):
    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    owner.transport.history = Mock(return_value=page(host.wall))
    owner.loadHistory()
    backend.jobs.pop()()
    original_rows = owner.archiveRows
    assert original_rows and owner.state["has_more_sessions"]
    finished = Mock()
    owner.archiveRefreshFinished.connect(finished)
    owner.transport.history.side_effect = failure
    owner.refreshArchive(True)
    backend.jobs.pop()()
    finished.assert_called_once_with(False)
    assert owner.archiveRows == original_rows and owner.state["error"] == failure.category
    assert owner.state["history_loaded"] and not owner.state["timeline"]
    host.tick = 5
    assert not owner.archiveRows and not owner.state["has_more_sessions"]


@pytest.mark.parametrize("change", ["denied", "different_owner", "conflict", "open"])
def test_offline_archive_rows_never_authorize_stale_content_or_cursors(controller, change):
    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    owner.transport.history = Mock(return_value=page(host.wall))
    owner.loadHistory()
    backend.jobs.pop()()
    if change == "different_owner":
        backend.cfg.explicit_profile_id = backend.cfg.active_profile_id = "another-owner"
        assert not owner.archiveRows and not owner.state["has_more_sessions"]
        owner.moreHistory()
        backend.jobs.pop()()
        assert [call.kwargs["cursor"] for call in owner.transport.history.call_args_list] == ["", ""]
        return
    if change == "open":
        owner.transport.history.side_effect = SessionError("offline")
        owner.refreshArchive(True)
        backend.jobs.pop()()
        assert owner.archiveRows
        owner.transport.timeline = Mock(side_effect=SessionError("denied"))
        owner.openSaved("saved")
        backend.jobs.pop()()
        owner.transport.timeline.assert_called_once_with(owner.transport.binding(), "saved")
    else:
        if change == "conflict":
            owner._history_start = "rejected-cursor"
            owner.transport.history.side_effect = [SessionError("conflict"), SessionError("offline")]
        else:
            owner.transport.history.side_effect = SessionError("denied")
        owner.refreshArchive(True)
        backend.jobs.pop()()
        if change == "conflict":
            assert [call.kwargs["cursor"] for call in owner.transport.history.call_args_list] == ["", "rejected-cursor", ""]
    assert not owner.archiveRows and not owner.state["timeline"] and not owner.state["has_more_sessions"]



def test_header_getter_withdrawal_does_not_swallow_selected_context_notification(controller):
    owner, backend = controller
    host = clock_fixture(owner);enable_search(owner)
    owner.transport.history = Mock(return_value=page(host.wall))
    owner.loadHistory();backend.jobs.pop()()
    owner._timeline = {"session": {"session_id": "saved"}, "_session_deadline": host.wall + 5,
        "entries": [{"entry_id": "selected", "retained_until": "9999-01-01T00:00:00Z"}]}
    owner._selection = {"kind": "selected_entry", "session_id": "saved", "entry_id": "selected"}
    notified = Mock();owner.selectionInvalidated.connect(notified)
    host.tick = 5
    assert not owner.state["timeline"] and not owner.state["selection"]
    notified.assert_not_called()
    owner._expire()
    notified.assert_called_once()



@pytest.mark.parametrize("new_context", ["invalidate", "select_moment"])
def test_old_header_notification_cannot_clear_a_new_context(controller, new_context):
    from test_session_composer import setup_composer
    owner, _ = controller
    setup_composer(owner)
    owner._history_selection_dirty = True
    notified = Mock();owner.selectionInvalidated.connect(notified)
    if new_context == "invalidate": owner.invalidate()
    else: assert owner.selectMoment("s1", "m1")
    assert not owner._history_selection_dirty
    owner._expire()
    notified.assert_not_called()
