"""Client-side validation for a bounded, owner-admitted older Flow window."""

from .session_history_view import presented_history
from .session_projection import history_page, timestamp
from .session_transport import SessionError

FLOW_PAGE_LIMIT = 20


def supports_flow_before(caps):
    features = caps.get("capabilities", {})
    versions = caps.get("contract_versions", {})
    return (isinstance(features, dict) and isinstance(versions, dict)
            and features.get("session_history_before") is True
            and type(versions.get("session_history_before")) is int
            and versions["session_history_before"] == 1)


def _has_exact_active_window(page, anchor, revision, limit, window):
    return (page["session"].get("lifecycle_status") == "ACTIVE" and page.get("window") == window
            and page.get("coverage") == "bounded_saved_entry_window" and page.get("next_cursor") is None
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
    if (type(has_earlier) is not bool or has_earlier == page["scan_complete"]
            or (high is not None and high >= cutoff)
            or (has_earlier and (low is None or not isinstance(previous, str) or not previous
                                or previous == cursor or len(previous) > 4096
                                or any(ord(char) < 32 for char in previous)))
            or (not has_earlier and previous is not None)):
        raise SessionError("invalid")
    return presented_history(page)["entries"], low, previous


def decode_forward_anchor(response, *, session_id, anchor, revision, order, now):
    """The existing forward anchor can revisit newer rows of the same view."""
    page = history_page(response, session_id=session_id, now=now)
    if not _has_exact_active_window(page, anchor, revision, FLOW_PAGE_LIMIT, "anchor"):
        raise SessionError("invalid")
    low, _ = _scanned_range(page)
    if (low != order or not page["entries"] or page["entries"][0]["entry_id"] != anchor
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

    def edge(self, direction):
        if not self.rows:
            return None
        if direction == "newer" and self.newer:
            row = self.rows[-1]
            return row["entry_id"], row["order"], ""
        if direction == "older" and self.older:
            oldest = self.rows[0]
            return (self.anchor if self.anchor is not None else oldest["entry_id"],
                    self.cutoff if self.cutoff is not None else oldest["order"], self.cursor)
        return None

    def add_older(self, edge, rows, cutoff, cursor):
        self._reject_duplicate_ids(rows)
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
                or any((timestamp(row.get("retained_until")) or 0) <= now for row in self.rows))

    def _reject_duplicate_ids(self, rows):
        active_ids = {row["entry_id"] for row in self.rows}
        if any(row["entry_id"] in active_ids for row in rows):
            raise SessionError("invalid")
