"""Native active-Flow scroll-only history readback with no network."""
import json
import os
import socket
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import (
    Q_ARG,
    QCoreApplication,
    QEvent,
    QMetaObject,
    QPoint,
    QPointF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.expiry_clock import ExpiryClock
from djconnect_pi.session_transport import SessionBinding, SessionError


def wait_for(predicate):
    for _ in range(90):
        if predicate():
            return
        QTest.qWait(20)
    raise AssertionError("Overlay view did not settle")


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, path = int(sys.argv[1]), Path(sys.argv[2])
height = 1920 if width == 1200 else 720
save_config(path, Config(language="nl", glass_enabled=True, paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                         device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
                         explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
                         music_backend="spotify_direct", music_backend_available=True, session_refresh_seconds=60,
                         release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
                         log_file=str(path.with_suffix(".log"))))
def no_network(*_a, **_kw):
    raise AssertionError("Native fixture must never reach a socket")
socket.socket.connect = no_network
socket.socket.connect_ex = no_network
socket.create_connection = no_network

with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession
owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
owner._bootstrap_owner = "owner"
owner._bootstrap_private = True
owner._loaded = True
sid = "paired-active-history-fixture"
owner._session = {"session_id": sid, "runtime_state": "active", "selected_mood": "chill",
                  "broadcast": {"session": {"session_id": sid, "runtime_state": "active"}}}
owner._caps = {"capabilities": {"session_conversation_history": True, "session_history_before": True},
               "contract_versions": {"session_history_entries": 2, "session_history_before": 1}}
if oracle_file := os.getenv("DJCONNECT_PI_BEFORE_ORACLE"):
    for group, advertised in json.loads(Path(oracle_file).read_bytes())["capability"].items():
        owner._caps[group].update(advertised)
jobs = []
def queued(fn):
    if fn.__qualname__.endswith("readFlowPage.<locals>.fetch"):
        jobs.append(fn)
backend._session_executor.submit.side_effect = queued

engine = QQmlApplicationEngine()
qml_warnings = []
engine.warnings.connect(lambda warnings: qml_warnings.extend(warning.toString() for warning in warnings))
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, height)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def item(name):
    selected = next((o for o in walk(window.contentItem())
                     if o.objectName() == name and o.isVisible()), None)
    if not selected:
        wait_for(lambda: any(o.objectName() == name and o.isVisible() for o in walk(window.contentItem())))
        return item(name)
    return selected


def y(item):
    return item.mapToScene(QPointF()).y()


def tap(target):
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                     target.mapToScene(target.boundingRect().center()).toPoint())


def overlay(scroll, top, bottom):
    # A compact loader can expose a visible ScrollView before its layout
    # and internally owned Flickable are ready. Keep the geometry assertions
    # below; only wait for the real viewport to exist before inspecting it.
    wait_for(lambda: scroll.height() > 0 and scroll.property("contentItem") is not None)
    flick = scroll.property("contentItem")
    assert scroll.height() > 0
    assert y(scroll) <= y(top) + 2
    assert y(scroll) + scroll.height() >= y(bottom) + bottom.height() - 3
    assert flick.property("topMargin") >= top.height()
    assert flick.property("bottomMargin") >= bottom.height()
    return flick


try:
    wait_for(lambda: not any(o.objectName() == "launchSplash" and o.isVisible()
                             for o in walk(window.contentItem())))
    wait_for(owner._active_conversation_scope)
    scope = owner._active_conversation_scope()
    assert scope
    admission_time = datetime(2026, 1, 2, tzinfo=UTC)
    def row(n):
        return {"session_id": sid, "entry_id": str(n), "turn_id": f"turn-{n}",
                "order": n, "kind": "conversation_dj", "role": "assistant", "input_type": "text",
                "occurred_at": (admission_time + timedelta(seconds=n)).isoformat(),
                "retained_until": "2099-01-01T00:00:00Z", "historical_view_only": True, "current_display_allowed": False,
                "text": f"Retained answer {n} " * 7}
    def response(name, anchor, low, high, cursor):
        return {"success": True, "schema_version": 2, "history_contract_version": 2,
                "session": {"session_id": sid, "lifecycle_status": "ACTIVE"}, "revision": "rev",
                "window": name, "coverage": "bounded_saved_entry_window", "anchor_entry_id": anchor,
                "window_limit": 20, "next_cursor": None, "scan_complete": cursor is None,
                "has_earlier": cursor is not None, "previous_cursor": cursor,
                "scanned_order_min": low, "scanned_order_max": high,
                "entries": [row(i) for i in range(low, high+1)]}
    def older(binding, session, *, anchor_entry_id, revision, limit, cursor, scope_current):
        assert (binding, session) == scope and revision == "rev" and limit == 20 and scope_current()
        upper = int(cursor or anchor_entry_id)
        return response("before", anchor_entry_id, max(1,upper-20), upper-1, str(upper-20) if upper>21 else None)
    def newer(binding, session, *, window, anchor_entry_id, scope_current):
        assert (binding, session) == scope and window == "anchor" and scope_current()
        low = int(anchor_entry_id)
        return response(window, anchor_entry_id, low, min(420, low+19), None)
    owner.transport.timeline_before = Mock(side_effect=older)
    owner.transport.timeline = Mock(side_effect=newer)
    owner._flow_window = (*scope, 50)
    owner._flow_revision = "rev"
    owner._flow_tail_bounds = (391, 420)
    owner._incomplete_flow_limit = 50
    owner._retained_flow = [row(n) for n in range(391,421)]
    owner._set_running()
    owner.changed.emit()

    flow = item("sessionHistoryScroll")
    cards = item("sessionConversationRows")
    flick = flow.property("contentItem")
    def optional(name):
        return next((o for o in walk(window.contentItem()) if o.objectName() == name and o.isVisible()), None)
    def all_orders():
        return sorted(int(w["contribution"]["entry_id"]) for w in owner.flowRows if not w["bulletin"])
    def gesture(direction, touch=False):
        flick.cancelFlick()
        wait_for(lambda: flick.property("contentHeight") > 2300
                 and cards.property("count") == len(all_orders()))
        QTest.qWait(120)  # let the real reading-anchor restore finish before the next gesture
        def position_before_edge():
            origin = flick.property("originY")
            start = origin - flick.property("topMargin")
            end = origin + flick.property("contentHeight") - flick.height() + flick.property("bottomMargin")
            target = end - 105 if direction == "older" else start + 105
            if abs(flick.property("contentY") - target) <= 1:
                return True
            flick.setProperty("contentY", target)
            return False

        # The fixture teleports near the edge. Wait for the newly visible
        # virtual rows to replace their estimated heights before flicking.
        wait_for(position_before_edge)
        if touch:
            start_point = flick.mapToScene(QPointF(40, flick.height() * 0.63)).toPoint()
            device = QTest.createTouchDevice()
            sequence = QTest.touchEvent(window, device, False)
            sequence.press(0, start_point, window).commit()
            sign = -1 if direction == "older" else 1
            for step in range(1, 7):
                sequence.move(0, start_point + QPoint(0, sign * step * 30), window).commit()
                QTest.qWait(20)
            sequence.release(0, start_point + QPoint(0, sign * 180), window).commit()
        else:
            velocity = -1600. if direction == "older" else 1600.
            assert QMetaObject.invokeMethod(flick, "flick", Qt.DirectConnection, Q_ARG(float, 0), Q_ARG(float, velocity))
        wait_for(lambda: bool(jobs))
        assert window.property("activeScreen") == "session"

    wait_for(lambda: flick.height() > 0 and cards.property("count") == 30)
    assert owner._flow_reader_visible and owner.screenState["flow_reader_enabled"]
    for hidden in ("sessionReadCurrentHistory", "sessionFlowContinueHistory", "sessionFlowLoadOlder"):
        assert not optional(hidden), hidden
    def first_visible_card():
        candidates = []
        for card in walk(window.contentItem()):
            if card.objectName() != "sessionConversationCard" or not card.isVisible():
                continue
            top = card.mapToItem(flick, QPointF()).y()
            if top + card.height() > 0 and top < flick.height():
                candidates.append((top, card))
        return min(candidates, key=lambda pair: pair[0]) if candidates else None

    for page in range(20):
        base = all_orders()
        gesture("older", touch=(page == 0))
        assert len(jobs) == 1
        if page == 0:
            focus_before = window.activeFocusItem()
            anchor_y, anchor = first_visible_card()
            anchor_id = anchor.property("modelData")["entry_id"]
            QTest.qWait(240)
            assert all_orders() == base
        jobs.pop()()
        wait_for(lambda low=base[0]: all_orders()[0] < low)
        if page == 0:
            wait_for(lambda anchor_id=anchor_id, anchor_y=anchor_y: (current := first_visible_card()) and
                     current[1].property("modelData")["entry_id"] == anchor_id and abs(current[0] - anchor_y) <= 8)
            assert window.activeFocusItem() is focus_before
        assert all_orders() == list(range(all_orders()[0], all_orders()[-1]+1))
        assert len(all_orders()) <= 100
    assert all_orders()[0] == 1
    with patch.object(owner, "_flow_read_scope", wraps=owner._flow_read_scope) as read_scope:
        state = owner.screenState
        assert state["flow_reader_enabled"] and not state["flow_reader_older"] and state["flow_reader_newer"]
        read_scope.assert_called_once_with()
        assert owner.screenState["flow_reader_newer"] and read_scope.call_count == 2
    for page in range(20):
        if not owner.screenState["flow_reader_newer"]:
            break
        base = all_orders()
        gesture("newer", touch=(page == 0))
        jobs.pop()()
        wait_for(lambda high=base[-1]: all_orders()[-1] > high)
    assert all_orders()[-1] == 420 and not owner.screenState["flow_reader_newer"]
    assert not owner.screenState["timeline"]
    gesture("older")
    held = jobs.pop()
    _, prior_row = first_visible_card()
    tap(item("appTab-more"))
    wait_for(lambda: window.property("activeScreen") == "more" and not owner._flow_reader
             and cards.property("count") == 0)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(prior_row)
    called = owner.transport.timeline_before.call_count
    held()
    assert owner.transport.timeline_before.call_count == called
    tap(item("appTab-session"))
    wait_for(lambda: window.property("activeScreen") == "session" and cards.property("count") == 30)
    assert owner._flow_reader is None and all_orders() == list(range(391,421))
    # The compact reader must paint a usable viewport after reopening while
    # keeping cards outside the viewport unloaded.
    wait_for(lambda: first_visible_card() is not None)
    if width == 720:
        loaded = sum(card.objectName() == "sessionConversationCard" for card in walk(window.contentItem()))
        assert 0 < loaded < len(all_orders())
    else:
        wait_for(lambda: sum(card.objectName() == "sessionConversationCard" and card.isVisible() and card.height() > 0
                             for card in walk(window.contentItem())) == len(all_orders()))
    fixture_now = [datetime(2026, 12, 10, tzinfo=UTC).timestamp()]
    owner._clock = ExpiryClock(lambda: fixture_now[0], lambda: 0)
    def one_expiry(*args, **kwargs):
        data = older(*args, **kwargs)
        data["entries"][0]["retained_until"] = datetime.fromtimestamp(fixture_now[0] + 1, UTC).isoformat()
        return data
    owner.transport.timeline_before.side_effect = one_expiry
    gesture("older")
    owner.readFlowPage("older")
    assert len(jobs) == 1
    jobs.pop()()
    wait_for(lambda: len(all_orders()) == 50)
    fixture_now[0] += 2
    owner._expire()
    wait_for(lambda: cards.property("count") == 30 and owner._flow_reader is None)
    assert all_orders() == list(range(391,421))
    assert window.property("activeScreen") == "session"

    owner._caps["capabilities"]["session_history_before"] = False
    owner.changed.emit()
    wait_for(lambda: not owner.screenState["flow_reader_enabled"])
    for hidden in ("sessionReadCurrentHistory", "sessionFlowContinueHistory", "sessionFlowLoadOlder"):
        assert optional(hidden) is None
    assert all_orders() == list(range(391,421))  # No loss on older Core.
    assert window.property("activeScreen") == "session"
    owner._caps["capabilities"]["session_history_before"] = True
    owner.changed.emit()
    wait_for(lambda: optional("sessionReadCurrentHistory") is None)
    owner.transport.timeline_before.side_effect = SessionError("denied")
    gesture("older")
    jobs.pop()()
    wait_for(lambda: not all_orders() and owner._flow_reader is None)
    assert not owner.screenState["session_id"] and window.property("activeScreen") == "session"
    print(f"{width}: both directions in same Flow through 420, max 100 resident plus live tail; hide/reentry, duplicate, expiry, authorization withdrawal and scroll-only legacy fallback verified", flush=True)

finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
