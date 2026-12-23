"""Measure redundant Flow-row projection on normal playing Session updates."""

import os
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from time import process_time
from unittest.mock import Mock, patch

from PySide6.QtCore import (
    QCoreApplication,
    QDeadlineTimer,
    QEvent,
    QMetaObject,
    QObject,
    QPointF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi import session_controller
from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.ha import Playback

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    session_refresh_seconds=60, release_profile="pi-zero-2w-arm64" if width < 900 else "pi5-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()
uri = "spotify:track:0000000000000000000001"
sid = "performance-fixture"
owner._session = {
    "session_id": sid, "runtime_state": "active",
    "broadcast": {"session": {"session_id": sid}, "playback": {
        "state": "playing", "item_id": sha256(uri.encode()).hexdigest()[:24],
        "title": "Mock track", "artist": "Mock artist", "target_name": "Fixture speaker",
        "duration_ms": 240000, "position_ms": 50000,
        "updated_at": "2026-12-09T08:30:00Z",
    }},
}
backend.playback = Playback(uri=uri, output_device="Fixture speaker", output_device_id="fixture-out",
                            output_device_active=True, is_playing=True)
owner._loaded = True
owner._moments = [
    {"moment_id": f"moment-{i}", "current": i == 0, "flow_bulletin": i == 3,
     "title": f"Moment {i}", "body": "A grounded local test story with some realistic length. " * 5,
     "moment_type": "artist", "occurred_at": f"2026-01-02T10:{i:02}:00Z",
     "display_expires_at": "2099-01-01T00:00:00Z",
     "requires_spotify_attribution": False}
    for i in range(4)
]
owner._retained_flow = [
    {"session_id": sid, "entry_id": f"entry-{i}", "turn_id": f"turn-{i}",
     "kind": "conversation_dj", "role": "assistant", "input_type": "text",
     "occurred_at": f"2026-01-02T10:{i:02}:00Z", "retained_until": "2099-01-01T00:00:00Z",
     "text": f"Reply {i}: " + "A fixture reply that occupies several lines. " * 9}
    for i in range(24)
]
owner._set_running()
owner.changed.emit()


def moment_at(rows, index):
    expression = QQmlExpression(engine.rootContext(), rows, f"itemAt({index})")
    result, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return result


def find_visual(parent, name):
    if parent.objectName() == name:
        return parent
    return next((found for child in parent.childItems() if (found := find_visual(child, name))), None)


def click_tab(page):
    tab = find_visual(window.contentItem(), "appTab-" + page)
    assert tab and tab.isVisible() and tab.isEnabled(), (page, tab, window.property("splashVisible"))
    center = QPointF(tab.width() / 2, tab.height() / 2)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     tab.mapToScene(center).toPoint())
    QTest.qWait(180)
    assert window.property("activeScreen") == page


try:
    QTest.qWait(240)
    rows = window.findChild(QObject, "sessionLiveMomentRows")
    assert rows and rows.property("count") == 3
    assert window.findChild(QObject, "sessionConversationRows").property("count") >= 24
    assert window.findChild(QObject, "sessionRetainedFlowLabel") is None
    screen = window.findChild(QObject, "djSessionScreen")
    flow_rows = window.findChild(QObject, "sessionConversationRows")
    initial_delegates = [moment_at(flow_rows, i) for i in range(flow_rows.property("count"))]
    def evaluate(script):
        expression = QQmlExpression(engine.rootContext(), screen, script)
        result, _ = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return result

    assert evaluate("typeof displayedFlowKey === 'undefined'"), "foreground kept a second serialized Flow payload"
    # A single remaining pixel of the last live Moment still takes
    # precedence over retained rows in the same viewport.
    flick = screen.findChild(QObject, "sessionHistoryScroll").property("contentItem")
    initial_y = flick.property("contentY")

    def reveal_card(slot):
        if slot.property("item") is None:
            y = flick.property("contentY") + slot.mapToItem(flick, QPointF()).y()
            flick.setProperty("contentY", min(y - 90, flick.property("contentHeight") - flick.height()))
            deadline = QDeadlineTimer(1000)
            while slot.property("item") is None and not deadline.hasExpired():
                QTest.qWait(20)
        card = slot.property("item")
        assert card is not None
        return card

    last_live = moment_at(rows, rows.property("count") - 1)
    live_bottom = initial_y + last_live.mapToItem(flick, QPointF()).y() + last_live.height()
    flick.setProperty("contentY", live_bottom - 1)
    evaluate("rememberFlow(); true")
    assert evaluate("flowReturn.id") == last_live.property("modelData")["moment_id"]
    assert evaluate("flowReturn.offset") == 1 - last_live.height()
    flick.setProperty("contentY", live_bottom)
    evaluate("rememberFlow(); true")
    loaded_cards = [
        card for delegate in initial_delegates if (card := delegate.property("item")) is not None
    ]
    assert loaded_cards
    if width == 720:
        assert len(loaded_cards) < len(initial_delegates)
    else:
        assert len(loaded_cards) == len(initial_delegates)
    assert evaluate("flowReturn.id") == moment_at(flow_rows, 0).property("item").property("modelData")["entry_id"]
    evaluate("clearFlowReturn(); true")
    # A withdrawn reading anchor falls back to the first unobscured Flow row.
    evaluate('flowReturn = {session: state.session_id, profile: scopeProfileId, kind: "entry", id: "withdrawn"}; true')
    restore = screen.findChild(QObject, "sessionArtworkReadingRestore")
    assert QMetaObject.invokeMethod(restore, "restart")
    deadline = QDeadlineTimer(4000)
    while evaluate("!!flowReturn") and not deadline.hasExpired():
        QTest.qWait(25)
    assert not evaluate("!!flowReturn")
    start = flick.property("originY") - flick.property("topMargin")
    assert abs(flick.property("contentY") - start) <= 1
    flick.setProperty("contentY", initial_y)
    compatibility_before = moment_at(flow_rows, 0)
    # A new current-only Moment revision invalidates the controller source,
    # but changes none of the retained or Bulletin rows.
    owner._moments = [{**card, "body": "Unrelated current-only revision."} if card["current"] else card
                      for card in owner._moments]
    owner.changed.emit()
    QTest.qWait(70)
    assert isValid(compatibility_before) and moment_at(flow_rows, 0) == compatibility_before
    assert evaluate('sameFlowValue({x: [1, null], y: false}, {y: false, x: [1, null]}, 0)')
    assert not evaluate('sameFlowValue({x: [1, null]}, {x: [null, 1]}, 0)')
    assert not evaluate('sameFlowValue({x: ""}, {}, 0)')
    assert not evaluate('sameFlowValue({x: "1"}, {x: 1}, 0)')
    assert not evaluate('sameFlowValue({x: [1]}, {x: {"0": 1}}, 0)')
    assert not evaluate('sameFlowValue(new Date(0), new Date(1), 0)')
    assert not evaluate('sameFlowValue(new Array(2), new Array(3), 0)')
    assert not evaluate('(() => { let a = {}, b = {}; a.a = a; b.a = b; return sameFlowValue(a, b, 0) })()')
    if os.environ.get("DJC_MEASURE_FLOW_COMPARATOR") == "1":
        fixtures = evaluate("""(() => {
            const base = JSON.stringify(displayedFlow), equal = JSON.parse(base), changed = JSON.parse(base)
            changed[changed.length - 1].contribution.entry_id += "-changed"
            const compare = (active, incoming, priorKey, structural, expected) => {
                let hits = 0
                const start = Date.now()
                for (let i = 0; i < 250; ++i)
                    if (structural ? sameFlowValue(active, incoming, 0) : priorKey === JSON.stringify(incoming)) ++hits
                if (hits !== expected) throw new Error("unexpected comparison result")
                return Date.now() - start
            }
            return JSON.stringify({rows: equal.length, oldIdentityCodeUnits: base.length,
                equivalentMs250: [compare(equal, JSON.parse(base), base, false, 250),
                                  compare(equal, JSON.parse(base), base, true, 250)],
                changedLastMs250: [compare(equal, changed, base, false, 0),
                                   compare(equal, changed, base, true, 0)]})
        })()""")
        print(f"{width} {fixtures}", flush=True)
    first = moment_at(rows, 0)
    added, removed = [], []
    rows.itemAdded.connect(lambda index, _: added.append(index))
    rows.itemRemoved.connect(lambda index, _: removed.append(index))

    elapsed = {}
    counts = {}
    copying = {}
    flow_copies = []

    def counted_copy(value):
        if value is owner._retained_flow:
            flow_copies.append(len(value))
        return deepcopy(value)

    for page in ("session", "more"):
        click_tab(page)
        if page == "more":
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert isValid(screen) and not screen.isVisible()
            assert not isValid(first)
            assert flow_rows.property("count") == 0
            assert all(not isValid(delegate) for delegate in initial_delegates)
            assert all(not isValid(card) for card in loaded_cards)
            for name in ("projectedFlow", "displayedFlow"):
                assert QQmlExpression(engine.rootContext(), screen, name + ".length").evaluate()[0] == 0
            assert len(owner._retained_flow) == 24
            print(f"{width}: native Meer destroyed {len(initial_delegates)} retained slots and {len(loaded_cards)} loaded cards,"
                  " drained projected rows, preserved Session shell/controller data.", flush=True)
        added.clear()
        removed.clear()
        flow_copies.clear()
        submitted = backend._session_executor.submit.call_count
        start = process_time()
        with patch.object(session_controller, "deepcopy", counted_copy):
            for _ in range(16):
                # Same cards, new playback update, actual signal/model; no I/O.
                owner._moments = deepcopy(owner._moments)
                owner._session["broadcast"]["playback"]["position_ms"] += 250
                owner.changed.emit()
                QTest.qWait(16)
        elapsed[page] = round((process_time() - start) * 1000)
        assert backend._session_executor.submit.call_count == submitted
        counts[page] = (len(added), len(removed))
        copying[page] = (len(flow_copies), sum(flow_copies))
        assert rows.property("count") == (3 if page == "session" else 0)
        if page == "session":
            first_retained = isValid(first) and moment_at(rows, 0) == first
    print(f"{width} {counts=} {copying=} {elapsed=}", flush=True)
    assert counts == {"session": (0, 0), "more": (0, 0)} and first_retained
    assert copying == {"session": (0, 0), "more": (0, 0)}

    if width == 720:
        window.setProperty("activeScreen", "session")
        restored_slots = flow_rows.property("count")
        assert restored_slots == len(initial_delegates)
        assert moment_at(flow_rows, restored_slots - 1).property("item") is None
        window.setProperty("activeScreen", "more")
        assert flow_rows.property("count") == 0

    click_tab("session")
    reveal_card(moment_at(flow_rows, 0))
    assert isValid(screen) and screen.isVisible()
    assert window.findChild(QObject, "djSessionScreen") is screen
    assert flow_rows.property("count") == len(initial_delegates)
    assert rows.property("count") == 3
    revised = {"body": "Revised source-authoritative moment body."}
    owner._moments = [{**card, **revised} if card["current"] else card for card in owner._moments]
    owner.changed.emit()
    QTest.qWait(60)
    model = moment_at(rows, 0).property("modelData")
    assert model["body"] == revised["body"]
    owner._moments = []
    owner.changed.emit()
    QTest.qWait(60)
    assert rows.property("count") == 0
    assert not owner._moments and len(owner._retained_flow) == 24
    # Compare real QVariant payloads: same row identity, different nested
    # data must invalidate; a fresh equal copy must leave actual cards in place.
    current_row = owner._retained_flow[-1]
    row_id = current_row["entry_id"]
    owner._retained_flow = [*owner._retained_flow[:-1], {**current_row, "metadata": {"order": ["x", "y"]}}]
    owner.changed.emit()
    QTest.qWait(70)
    index = evaluate(f'displayedFlow.findIndex(row => row.contribution.entry_id === "{row_id}")')
    assert index >= 0
    before_nested = moment_at(flow_rows, index)
    owner._retained_flow = deepcopy(owner._retained_flow)
    owner.flowRowsChanged.emit()
    QTest.qWait(70)
    assert isValid(before_nested) and moment_at(flow_rows, index) == before_nested
    current_row = owner._retained_flow[-1]
    owner._retained_flow = [*owner._retained_flow[:-1], {**current_row, "metadata": {"order": ["y", "x"]}}]
    owner.changed.emit()
    QTest.qWait(70)
    assert evaluate(f"displayedFlow[{index}].contribution.metadata.order.join(',')") == "y,x"
    updated = reveal_card(moment_at(flow_rows, index))
    assert updated.property("entry")["metadata"]["order"] == ["y", "x"]
    anchor_index = evaluate("displayedFlow.findIndex(row => row.contribution.entry_id === 'entry-8')")
    slot = moment_at(flow_rows, anchor_index)
    # Finish any asynchronous restoration from the metadata update before
    # simulating a new user scroll to the reading anchor.
    deadline = QDeadlineTimer(1000)
    while restore.property("running") and not deadline.hasExpired():
        QTest.qWait(20)
    assert not restore.property("running")
    reveal_card(slot)
    QTest.qWait(120)
    anchor = slot.property("item")
    assert anchor is not None
    flick.setProperty("contentY", flick.property("contentY") + anchor.mapToItem(flick, QPointF()).y() - 90)
    QTest.qWait(120)
    anchor = slot.property("item")
    assert anchor is not None
    offset = anchor.mapToItem(flick, QPointF()).y()
    assert abs(offset - 90) <= 1, offset
    latest = {**current_row, "entry_id": "entry-24", "turn_id": "turn-24",
              "occurred_at": "2026-01-02T10:24:00Z", "text": "New fixture reply"}
    owner._retained_flow = [*owner._retained_flow[1:], latest]
    owner.changed.emit()
    QTest.qWait(300)
    assert evaluate("displayedFlow.some(row => row.contribution.entry_id === 'entry-24')")
    assert isValid(anchor) and abs(anchor.mapToItem(flick, QPointF()).y() - offset) <= 1
    print(f"{width}: same source rows preserved actual delegate; nested changed order committed with no serialized identity.")

    opening = {"moment_id": "welcome", "current": False, "session_opening": True,
               "moment_type": "session", "title": "Welcome", "body": "Welcome to the session",
               "occurred_at": "2026-01-02T09:00:00Z"}
    owner._moments = [opening]
    owner.changed.emit()
    QTest.qWait(70)
    assert rows.property("count") == 1
    welcome = {"entry_id": "welcome-entry", "moment_id": "welcome", "session_id": sid,
               "kind": "dj_moment", "moment_type": "session", "text": opening["body"],
               "occurred_at": opening["occurred_at"], "retained_until": "2099-01-01T00:00:00Z"}
    owner._retained_flow = [welcome, *owner._retained_flow]
    owner.changed.emit()
    QTest.qWait(160)
    assert rows.property("count") == 0
    assert evaluate("displayedFlow[displayedFlow.length - 1].retained_opening")
    assert evaluate("displayedFlow[displayedFlow.length - 1].contribution.entry_id") == "welcome-entry"
    owner._moments = [{**opening, "current": True}]
    owner.changed.emit()
    QTest.qWait(70)
    assert rows.property("count") == 1
    assert not evaluate("displayedFlow.some(row => row.contribution.entry_id === 'welcome-entry')")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
