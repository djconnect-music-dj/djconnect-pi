"""Client-side validation for a bounded, owner-admitted older Flow window."""

from .session_history_view import presented_history
from .session_projection import history_page, timestamp
from .session_transport import SessionError

FLOW_PAGE_LIMIT = 20


def _supports_window(caps, feature):
    features = caps.get("capabilities", {})
    versions = caps.get("contract_versions", {})
    return (isinstance(features, dict) and isinstance(versions, dict)
            and features.get(feature) is True
            and type(versions.get(feature)) is int
            and versions[feature] == 1)


def supports_flow_before(caps):
    return _supports_window(caps, "session_history_before")


def supports_flow_after(caps):
    return supports_flow_before(caps) and _supports_window(caps, "session_history_after")


def _has_exact_active_window(page, anchor, revision, limit, window):
    return (page["session"].get("lifecycle_status") == "ACTIVE" and page.get("window") == window
            and page.get("coverage") == "bounded_saved_entry_window"
            and page.get("anchor_entry_id") == anchor and page.get("revision") == revision
            and type(page.get("window_limit")) is int and page["window_limit"] == limit
            and type(page.get("scan_complete")) is bool and len(page["entries"]) <= limit)


def _scanned_range(page):
    low, high = page.get("scanned_order_min"), page.get("scanned_order_max")
    if low is None and high is None and not page["entries"] and page["scan_complete"]:
        return None, None
    if type(low) is not int or type(high) is not int or not 1 <= low <= high:
        raise SessionError("invalid")
    if any(not low <= row["order"] <= high for row in page["entries"]):
        raise SessionError("invalid")
    return low, high


def decode_before(response, *, session_id, anchor, revision, cutoff, cursor, now):
    page = history_page(response, session_id=session_id, now=now)
    if not _has_exact_active_window(page, anchor, revision, FLOW_PAGE_LIMIT, "before"):
        raise SessionError("invalid")
    low, high = _scanned_range(page)
    previous = page.get("previous_cursor")
    has_earlier = page.get("has_earlier")
    if (page.get("next_cursor") is not None or type(has_earlier) is not bool or has_earlier == page["scan_complete"]
            or (high is not None and high >= cutoff)
            or (has_earlier and (low is None or not isinstance(previous, str) or not previous
                                or previous == cursor or len(previous) > 4096
                                or any(ord(char) < 32 for char in previous)))
            or (not has_earlier and previous is not None)):
        raise SessionError("invalid")
    return presented_history(page)["entries"], low, previous


def decode_after(response, *, session_id, anchor, revision, cutoff, cursor, now):
    page = history_page(response, session_id=session_id, now=now)
    if not _has_exact_active_window(page, anchor, revision, FLOW_PAGE_LIMIT, "after"):
        raise SessionError("invalid")
    low, high = _scanned_range(page)
    next_cursor = page.get("next_cursor")
    has_later = page.get("has_later")
    if (page.get("previous_cursor") is not None or type(has_later) is not bool
            or has_later == page["scan_complete"] or (low is not None and low <= cutoff)
            or (has_later and (high is None or not isinstance(next_cursor, str) or not next_cursor
                               or next_cursor == cursor or len(next_cursor) > 4096
                               or any(ord(char) < 32 for char in next_cursor)))
            or (not has_later and next_cursor is not None)):
        raise SessionError("invalid")
    return presented_history(page)["entries"], high, next_cursor


def decode_forward_anchor(response, *, session_id, anchor, revision, order, now):
    """The existing forward anchor can revisit newer rows of the same view."""
    page = history_page(response, session_id=session_id, now=now)
    if not _has_exact_active_window(page, anchor, revision, FLOW_PAGE_LIMIT, "anchor"):
        raise SessionError("invalid")
    low, _ = _scanned_range(page)
    if (page.get("next_cursor") is not None or low != order or not page["entries"] or page["entries"][0]["entry_id"] != anchor
            or page["entries"][0]["order"] != order):
        raise SessionError("invalid")
    return presented_history(page)["entries"][1:]


# At most five pages worth of rows are in the live reader. The normal live tail
# remains independent; there is no duplicate persisted archive or cursor stack.
MAX_FLOW_WINDOW_ROWS = 100


class FlowWindow:
    def __init__(self, scope, revision, tail, has_earlier):
        self.scope = scope
        self.revision = revision
        self.rows = tail[-MAX_FLOW_WINDOW_ROWS:]
        self.older = has_earlier
        self.newer = False
        self.activated = False
        self.anchor = None
        self.anchor_deadline = None
        self.cutoff = None
        self.cursor = ""
        self._reset_forward_cursor()

    def edge(self, direction):
        if not self.rows:
            return None
        if direction == "newer" and self.newer:
            if self.forward_anchor is not None:
                return self.forward_anchor, self.forward_cutoff, self.forward_cursor
            row = self.rows[-1]
            return row["entry_id"], row["order"], ""
        if direction == "older" and self.older:
            oldest = self.rows[0]
            return (self.anchor if self.anchor is not None else oldest["entry_id"],
                    self.cutoff if self.cutoff is not None else oldest["order"], self.cursor)
        return None

    def add_older(self, edge, rows, cutoff, cursor):
        self._reject_duplicate_ids(rows)
        if rows:
            self._reset_forward_cursor()
        self.activated = self.activated or bool(rows)
        merged = rows + self.rows
        if len(merged) > MAX_FLOW_WINDOW_ROWS:
            self.newer = True
        if self.anchor is None:
            self.anchor_deadline = timestamp(self.rows[0].get("retained_until"))
        self.rows = merged[:MAX_FLOW_WINDOW_ROWS]
        self.anchor = edge[0]
        self.cutoff = cutoff
        self.cursor = cursor or ""
        self.older = cursor is not None

    def _reset_forward_cursor(self):
        self.forward_anchor = self.forward_anchor_deadline = self.forward_cutoff = None
        self.forward_cursor = ""

    def add_after(self, edge, rows, cutoff, cursor, tail):
        # Keep the original authorized anchor across trimmed windows and empty
        # scans. Only admit rows up to the independently retained same-view tail.
        if not tail:
            raise SessionError("unavailable")
        newest = tail[-1]["order"]
        if cursor is None and (rows[-1] if rows else self.rows[-1])["order"] < newest:
            raise SessionError("invalid")
        if self.forward_anchor is None:
            self.forward_anchor_deadline = timestamp(self.rows[-1].get("retained_until"))
        if rows:
            self.add_newer(rows, tail)
        if self.newer:
            self.forward_anchor, self.forward_cutoff, self.forward_cursor = edge[0], cutoff, cursor
        else:
            self._reset_forward_cursor()

    def add_newer(self, rows, tail):
        self._reject_duplicate_ids(rows)
        merged = self.rows + rows
        newest = tail[-1]["order"]
        if not rows or rows[-1]["order"] > newest:
            raise SessionError("invalid")
        if len(merged) > MAX_FLOW_WINDOW_ROWS:
            self.older = True
        self.rows = merged[-MAX_FLOW_WINDOW_ROWS:]
        self.anchor, self.anchor_deadline, self.cutoff, self.cursor = None, None, None, ""
        self.newer = self.rows[-1]["order"] < newest

    def expired(self, now):
        return ((self.anchor_deadline is not None and self.anchor_deadline <= now)
                or (self.forward_anchor_deadline is not None and self.forward_anchor_deadline <= now)
                or any((timestamp(row.get("retained_until")) or 0) <= now for row in self.rows))

    def _reject_duplicate_ids(self, rows):
        active_ids = {row["entry_id"] for row in self.rows}
        if any(row["entry_id"] in active_ids for row in rows):
            raise SessionError("invalid")
