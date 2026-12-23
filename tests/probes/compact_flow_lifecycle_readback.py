"""Use native Flow/Horizon tabs and count destruction of the actual Flow delegates."""
import resource
import sys
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import Mock, patch

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QMetaObject,
    QObject,
    QPoint,
    QPointF,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi import session_controller
from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
compact = width < 900
viewport_test = sys.argv[3] if len(sys.argv) > 3 else ""
fixture_count = int(sys.argv[4]) if viewport_test and len(sys.argv) > 4 else 72 if viewport_test else 24
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi-zero-2w-arm64" if compact else "pi5-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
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
owner._session = {"session_id": "test-flow", "runtime_state": "active"}
owner._caps = {"capabilities": {"session_forecast": True}, "contract_versions": {"session_forecast": 1}}
# An admitted presentation fixture with enough text to scroll even on Pi 10.
# Focus this probe on the Qt reader and use the existing independent contract tests for admission.
owner._forecast.snapshot = Mock(return_value={
    "state": "ready", "sections": [
        {"id": "guidance", "claim_type": "intention", "title": "Richting", "text": "Volgende nummers.\n" * 100},
        {"id": "aim", "claim_type": "conditional_target", "title": "Doel", "text": "Terug naar de rust.\n" * 100},
    ],
})
fixture_rows = [
    {"session_id": "test-flow", "entry_id": f"entry-{i}", "turn_id": f"turn-{i}",
     "kind": "conversation_dj", "role": "assistant", "input_type": "text",
     "occurred_at": f"2026-01-02T{10 + i // 60:02}:{i % 60:02}:00Z", "retained_until": "2099-01-01T00:00:00Z",
     "text": f"Reply {i}: " + "A fixture reply that occupies several lines. " * 9}
    for i in range(fixture_count)
]
owner._retained_flow = list(fixture_rows[:15] if compact and not viewport_test else fixture_rows)

for i in (0, 1):
    owner._retained_flow[i].update(
        kind="dj_moment", moment_type="live_impression", archive_basis="public_live_impression_v1",
        live_impression_display={"lead": f"Collapsed teaser {i}"},
    )
owner._retained_flow[-1].update(
    kind="playback_observed",
    historical_playback={"title": "Retained track", "artist": "Fixture", "album": "Original album"},
)
newest_entry_id = owner._retained_flow[-1]["entry_id"]

engine = QQmlEngine()
window = QQuickWindow()
height = 720 if compact else 1920
window.resize(width, height)
component = QQmlComponent(engine, QUrl.fromLocalFile(str(folder / "SessionScreen.qml")))
assert not component.isError(), [error.toString() for error in component.errors()]
screen = component.createWithInitialProperties({"backend": backend, "width": width, "height": height})
assert screen is not None, [error.toString() for error in component.errors()]
screen.setParentItem(window.contentItem())
window.show()


def evaluate(script, target=screen):
    expression = QQmlExpression(engine.rootContext(), target, script)
    value, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value


def click(name):
    control = screen.findChild(QObject, name)
    assert control is not None and control.isVisible() and control.isEnabled()
    center = QPointF(control.width() / 2, control.height() / 2)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     control.mapToScene(center).toPoint())


def scroll_selector_away(view):
    selector = screen.findChild(QObject, "sessionModeStrip")
    flickable = view.property("contentItem")
    initial = flickable.property("contentY")
    start = selector.mapToScene(QPointF(selector.width() / 2, selector.height() / 2)).toPoint()
    start.setY(min(window.height() - 150, start.y() + 260))
    assert view.mapFromScene(QPointF(start)).y() < view.height()
    device = QTest.createTouchDevice()
    sequence = QTest.touchEvent(window, device, False)
    sequence.press(0, start, window).commit()
    for step in range(1, 7):
        sequence.move(0, QPoint(start.x(), start.y() - 31 * step), window).commit()
        QTest.qWait(30)
    QTest.qWait(120)
    sequence.release(0, QPoint(start.x(), start.y() - 186), window).commit()
    QTest.qWait(180)
    assert flickable.property("contentY") > initial + 70, (width, view.objectName(), flickable.property("contentY"))
    bottom = selector.mapToScene(QPointF(0, selector.height())).y()
    workbar = screen.findChild(QObject, "sessionWorkbar")
    assert bottom < workbar.mapToScene(QPointF(0, workbar.height())).y(), (width, view.objectName(), bottom)
    starting_y = flickable.property("contentY")
    flickable.setProperty("contentY", starting_y + workbar.height() + 40)
    QTest.qWait(120)
    assert selector.mapToScene(QPointF(0, selector.height())).y() < view.mapToScene(QPointF()).y()
    return flickable


def check_artwork_targets(view, sid, repeater, flick):
    # Independent reference: map each actual card, including a one-pixel
    # intersection on either side of the viewport.
    suffix = ".item" if view == "flow" else ""
    cards = [evaluate(f"itemAt({i}){suffix}", repeater) for i in range(repeater.property("count"))]
    assert len(cards) == (15 if compact and view == "flow" else 24)
    # Session actions block both views. Standalone Ask DJ blocks only the archive.
    def check_busy(expected):
        assert all(card.property("selectionBusy") == expected for card in cards)

    check_busy(False)
    with patch.object(owner, "_question_running", 98):
        owner.changed.emit()
        check_busy(True)
    owner.changed.emit()
    check_busy(False)
    with patch.object(backend, "_ask_dj_busy", True):
        backend.askDjChanged.emit()
        check_busy(view == "timeline")
    backend.askDjChanged.emit()
    check_busy(False)
    # A single media change must not invalidate every other card. Reusing an
    # entry ID in a different session or view must still clear both assets.
    updates = []
    for i, card in enumerate(cards):
        card.entryArtworkChanged.connect(lambda index=i: updates.append(("art", index)))
        card.savedPhotoChanged.connect(lambda index=i: updates.append(("photo", index)))
    target = cards[0].property("entry")["entry_id"]
    media = {"view": view, "session_id": sid, "entry_id": target, "status": "loading"}
    with patch.object(owner._retained_entry_artwork, "snapshot") as artwork, \
            patch.object(owner._saved_impression_images, "state") as photo:
        for record in (media, dict(media, session_id="other"), media, dict(media, view="other")):
            artwork.return_value = {target: dict(record, explicit=True)}
            photo.return_value = record
            updates.clear()
            owner.retainedEntryArtworkChanged.emit()
            owner.savedImpressionPhotoChanged.emit()
            assert sorted(updates) == [("art", 0), ("photo", 0)]
            for prop in ("entryArtwork", "savedPhoto"):
                assert evaluate(f"{prop}.status || ''", cards[0]) == ("loading" if record is media else "")
    owner.retainedEntryArtworkChanged.emit()
    owner.savedImpressionPhotoChanged.emit()
    anchor = cards[len(cards) // 2]
    top = anchor.mapToItem(flick, QPointF()).y() + flick.property("contentY")
    for edge in (top - flick.height(), top + anchor.height()):
        for offset in (-1, 0, 1):
            flick.setProperty("contentY", edge + offset)
            QTest.qWait(100)
            expected = []
            anchors = []
            for card in cards:
                entry = card.property("entry")
                y = card.mapToItem(flick, QPointF()).y()
                if card.isVisible() and -card.height() < y < flick.height():
                    anchors.append((y, entry["entry_id"]))
                    if entry["kind"] in {"conversation_dj", "playback_observed"}:
                        expected.append((view, sid, entry["entry_id"]))
            if view == "flow":
                evaluate("rememberFlow(); true")
                assert (evaluate("flowReturn.offset"), evaluate("flowReturn.id")) == min(anchors)
                evaluate("clearFlowReturn(); true")
            else:
                first = next(c for c in cards if c.mapToItem(flick, QPointF()).y() + c.height() > 0)
                assert evaluate("readingAnchor()") == first.property("entry")["entry_id"]
                assert screen.property("readingOffset") == first.mapToItem(flick, QPointF()).y()
            assert expected and owner._retained_entry_artwork.targets == expected[:12], (view, offset, expected)


def check_viewport():
    rows = screen.findChild(QObject, "sessionConversationRows")
    scroll = screen.findChild(QObject, "sessionHistoryScroll")
    flick = scroll.property("contentItem")
    QTest.qWait(900)
    assert rows.property("count") == fixture_count

    def loaded():
        return int(evaluate(
            "Array.from({ length: count }, (_, i) => itemAt(i).item).filter(Boolean).length", rows))

    start_count = loaded()
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(f"Flow top: {start_count} of {fixture_count} cards; peak RSS "
          f"{peak_rss / (1024 ** (2 if sys.platform == 'darwin' else 1)):.1f} MiB",
          flush=True)
    if viewport_test == "baseline":
        return
    assert 0 < start_count < 16, start_count
    assert evaluate("itemAt(0).item.entry.entry_id", rows) == newest_entry_id
    initial = evaluate("itemAt(0).item", rows)
    middle_index = fixture_count // 2
    top = evaluate(f"itemAt({middle_index}).y", rows)
    flick.setProperty("contentY", top)
    QTest.qWait(400)
    middle_count = loaded()
    assert 0 < middle_count < 16, middle_count
    assert not isValid(initial)
    assert evaluate(f"itemAt({middle_index}).item.entry.entry_id", rows) == f"entry-{fixture_count - middle_index - 1}"
    middle = evaluate(f"itemAt({middle_index}).item", rows)
    assert middle.mapToItem(flick, QPointF()).y() < flick.height()
    visible_ids = []
    for index in range(fixture_count):
        slot = evaluate(f"itemAt({index})", rows)
        y = slot.mapToItem(flick, QPointF()).y()
        if y >= flick.height() or y + slot.height() <= 0:
            continue
        card = slot.property("item")
        assert card is not None, f"Visible row {index} was unloaded"
        entry = card.property("entry")
        if entry["kind"] in {"conversation_dj", "playback_observed"}:
            visible_ids.append(("flow", "test-flow", entry["entry_id"]))
    assert visible_ids and owner._retained_entry_artwork.targets == visible_ids[:12]
    evaluate("rememberFlow(); true")
    anchor_id = evaluate("flowReturn.id")
    anchor_offset = evaluate("flowReturn.offset")
    assert anchor_id
    selector = screen.findChild(QObject, "sessionModeStrip")
    assert QMetaObject.invokeMethod(selector, "forecastRequested")
    QTest.qWait(120)
    assert rows.property("count") == 0
    click("sessionFlowMode")
    QTest.qWait(600)
    evaluate("rememberFlow(); true")
    assert evaluate("flowReturn.id") == anchor_id
    assert abs(evaluate("flowReturn.offset") - anchor_offset) <= 1
    assert 0 < loaded() < 16
    # A search result can target an evicted card directly, without a scroll
    # through all the intervening cards.
    evaluate("""
        restoreFlowPosition({context: composerContext, offset: 0,
            anchor: {session: state.session_id, profile: scopeProfileId,
                     id: "entry-0", kind: "conversation", offset: 140}});
        true
    """)
    QTest.qWait(550)
    oldest = evaluate(f"itemAt({fixture_count - 1}).item", rows)
    assert oldest and oldest.property("entry")["entry_id"] == "entry-0"
    oldest_y = oldest.mapToItem(flick, QPointF()).y()
    assert oldest_y < flick.height() and oldest_y + oldest.height() > 0
    assert 0 < loaded() < 16
    expand = oldest.findChild(QObject, "sessionRetainedImpressionExpand")
    assert expand is not None and expand.isEnabled()
    expand.clicked.emit()
    assert oldest.property("impressionExpanded")
    evaluate("clearFlowReturn(); true")
    flick.setProperty("contentY", evaluate("insetBounds.start", scroll))
    QTest.qWait(120)
    assert isValid(oldest)
    click("sessionForecastMode")
    QTest.qWait(150)
    assert rows.property("count") == 0 and not isValid(oldest)
    click("sessionFlowMode")
    QTest.qWait(450)
    oldest = evaluate(f"itemAt({fixture_count - 1}).item", rows)
    assert oldest and oldest.property("impressionExpanded")
    assert 0 < loaded() < 16
    expand = oldest.findChild(QObject, "sessionRetainedImpressionExpand")
    expand.clicked.emit()
    evaluate("forceActiveFocus(); true", expand)
    slot = evaluate(f"itemAt({fixture_count - 1})", rows)
    assert expand.hasActiveFocus() and slot.hasActiveFocus()
    evaluate("clearFlowReturn(); true")
    flick.setProperty("contentY", evaluate("insetBounds.start", scroll))
    QTest.qWait(170)
    assert isValid(oldest) and expand.hasActiveFocus()
    assert not oldest.property("impressionExpanded")
    evaluate("forceActiveFocus(); true", screen)
    QTest.qWait(170)
    assert not isValid(oldest) and slot.property("item") is None
    # Returning toward the top can reuse cards reached during the flick,
    # but must still release any card beyond the wider window.
    evaluate("flick(0, -1600); true", flick)
    QTest.qWait(900)
    evaluate("flick(0, 1600); true", flick)
    QTest.qWait(900)
    flick_top = flick.property("contentY")
    nearby = [
        evaluate(f"itemAt({index})", rows) for index in range(fixture_count)
    ]
    loaded_slots = [wrapper for wrapper in nearby if wrapper.property("item") is not None]
    assert 0 < len(loaded_slots) < 16
    assert any(wrapper.y() > flick_top + flick.height() * 1.25 for wrapper in loaded_slots)
    assert all(wrapper.y() <= flick_top + flick.height() * 2 for wrapper in loaded_slots)
    print(f"Compact Flow loaded {start_count} cards at the top and {middle_count} after scrolling, "
          f"from {fixture_count} rows.")


try:
    if viewport_test:
        check_viewport()
        sys.exit(0)
    QTest.qWait(250)
    waiting_artwork = screen.findChild(QObject, "sessionWaitingVinyl")
    assert waiting_artwork.isVisible(), "Flow lost the idle artwork tile when the session already had entries"
    assert ("flow", "test-flow", newest_entry_id) in owner._retained_entry_artwork.targets
    assert (screen.findChild(QObject, "liveImpressionPhotoViewer") is None) == compact
    assert (screen.findChild(QObject, "sessionMusicCanvasPanel") is None) == compact
    assert (screen.findChild(QObject, "sessionIntroduction") is None) == compact
    assert (screen.findChild(QObject, "sessionStartCard") is None) == compact
    assert (screen.findChild(QObject, "sessionMomentInsight") is None) == compact
    assert (screen.findChild(QObject, "sessionEndConfirmation") is None) == compact
    scroll = screen.findChild(QObject, "sessionHistoryScroll")
    flick = scroll.property("contentItem")
    flick.setProperty("contentY", evaluate("insetBounds.end", scroll))
    QTest.qWait(100)
    click("sessionJumpCurrent")
    QTest.qWait(200)
    assert abs(flick.property("contentY") - evaluate("insetBounds.start", scroll)) <= 1
    rows = screen.findChild(QObject, "sessionConversationRows")
    count = rows.property("count")
    assert count == len(owner.flowRows) == (15 if compact else 24)
    # Both the first label and its cache hit must follow language changes.
    cards = [evaluate(f"findFlowCard('entry_id', 'entry-{i}', row => true)") for i in (0, 1)]
    expanders = [card.findChild(QObject, "sessionRetainedImpressionExpand") for card in cards]
    for language, label in (("en", "Read more"), ("nl", "Lees verder")):
        with patch.object(backend, "tr_key", wraps=backend.tr_key) as translated:
            backend.cfg.language = language
            owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
            backend._notify_language_changed()
            QTest.qWait(50)
            assert all(button.property("text") == label for button in expanders)
            assert sum(call.args == ("live_impression_read_more",) for call in translated.call_args_list) == 1
    # Refreshes should only update the reply that owns a playback offer.
    replies = [evaluate(f"findFlowCard('entry_id', 'entry-{i}', row => true)") for i in (2, 3)]
    choice_updates = []
    for i, reply in enumerate(replies):
        reply.playbackChoicesChanged.connect(lambda index=i: choice_updates.append(index))
    with patch.object(owner, "_reply_playback_view", return_value={}) as offer:
        owner.changed.emit()
        assert not choice_updates
        for index in (0, 1):
            offer.return_value = {"entry_id": f"entry-{index + 2}", "choices": [{"id": "test", "title": "Track"}]}
            owner.changed.emit()
            assert evaluate("firstPlaybackChoice().text", replies[index]) == "Track"
            assert not evaluate("firstPlaybackChoice()", replies[1 - index])
            choice_updates.clear()
            owner.changed.emit()
            assert set(choice_updates) <= {index}
    owner.changed.emit()
    assert all(not evaluate("firstPlaybackChoice()", reply) for reply in replies)
    QTest.qWait(100)
    initial_y = flick.property("contentY")
    check_artwork_targets("flow", "test-flow", rows, flick)
    flick.setProperty("contentY", initial_y)
    QTest.qWait(100)
    if compact:
        for i in (0, 1):
            card = evaluate(f"findFlowCard('entry_id', 'entry-{i}', row => true)")
            button = card.findChild(QObject, "sessionRetainedImpressionExpand")
            assert button is not None and button.isVisible() and button.isEnabled()
            button.clicked.emit()
            assert card.property("impressionExpanded") is True
    # Newest first. A live insert and its withdrawal should leave all other
    # wrappers, cards and local expansion state in place.
    original = owner._retained_flow
    newest = dict(original[-1], entry_id="new", turn_id="new", occurred_at="2026-01-02T11:00:00Z")
    first = evaluate("itemAt(0)", rows)
    first_card = first.property("item")
    added, discarded, durations = [], [], []
    def record_add(index, _):
        added.append(index)
    def record_remove(index, _):
        discarded.append(index)
    rows.itemAdded.connect(record_add)
    rows.itemRemoved.connect(record_remove)
    for step in range(12):
        inserted = step % 2 == 0
        owner._retained_flow = [*original, newest] if inserted else original
        started = perf_counter()
        owner._notify_flow_rows()
        durations.append((perf_counter() - started) * 1000)
        QTest.qWait(50)
        assert rows.property("count") == count + int(inserted)
        assert evaluate(f"itemAt({int(inserted)})", rows) == first
        assert first.property("item") == first_card
        assert first_card.property("entry")["entry_id"] == newest_entry_id
        if inserted:
            assert evaluate("itemAt(0).item.entry.entry_id", rows) == "new"
    assert added == discarded == [0] * 6
    # Roll a full window in both directions. The oldest row leaves the
    # window, so keep the second oldest expanded as the continuity check.
    for entries, position in (([*original[1:], newest], 1), (original, 0)):
        owner._retained_flow = entries
        owner._notify_flow_rows()
        QTest.qWait(50)
        assert evaluate(f"itemAt({position})", rows) == first
        assert first.property("item") == first_card
        assert [evaluate(f"itemAt({i}).item.entry.entry_id", rows) for i in range(count)] == [
            entry["entry_id"] for entry in reversed(entries)]
    rows.itemAdded.disconnect(record_add)
    rows.itemRemoved.disconnect(record_remove)
    assert added[6:] == [0, count - 1] and discarded[6:] == [count - 1, 0]
    if compact:
        assert evaluate("findFlowCard('entry_id', 'entry-1', row => true).impressionExpanded") is True
        restored = evaluate("findFlowCard('entry_id', 'entry-0', row => true)")
        if not restored.property("impressionExpanded"):
            restored.findChild(QObject, "sessionRetainedImpressionExpand").clicked.emit()
    print(f"{width}: {len(added)} inserts and {len(discarded)} removals, "
          f"median synchronous notification {median(durations):.2f} ms.")
    selector = screen.findChild(QObject, "sessionModeStrip")
    flow_mode = screen.findChild(QObject, "sessionFlowMode")
    horizon_mode = screen.findChild(QObject, "sessionForecastMode")
    assert flow_mode.property("checked") and not horizon_mode.property("checked")
    scroll_selector_away(scroll)
    assert flow_mode.property("checked") and not screen.property("showForecast")
    flick.setProperty("contentY", flick.property("originY") + 1200)
    QTest.qWait(120)
    evaluate("rememberFlow(); true")
    anchor_id = evaluate("flowReturn.id")
    assert anchor_id.startswith("entry-"), anchor_id
    before_y = flick.property("contentY")
    removed = []
    removed_delegates = []
    def on_removed(index, delegate):
        removed.append(index)
        removed_delegates.append(delegate)
    rows.itemRemoved.connect(on_removed)
    # Preserve the deep-anchor scenario independently from the new hit geometry.
    # Users reach the selector by scrolling up; this intentionally exercises a
    # programmatic switch at a deep position to test the restore contract.
    assert QMetaObject.invokeMethod(selector, "forecastRequested")
    QTest.qWait(200)
    assert screen.property("showForecast") is True
    notice = screen.findChild(QObject, "sessionForecastNotice")
    assert notice is not None and notice.isVisible()
    assert notice.property("text") == "Een richting voor de komende minuten"
    assert len(removed) == (count if compact else 0), removed
    assert rows.property("count") == (0 if compact else count)
    assert all(not isValid(delegate) for delegate in removed_delegates)
    assert evaluate("projectedFlow.length") == (0 if compact else count), "hidden compact Horizon retained projected payload"
    assert evaluate("displayedFlow.length") == (0 if compact else count)
    assert len(owner.flowRows) == count
    assert evaluate("flowBeforeForecast.anchor.id") == anchor_id
    assert screen.findChild(QObject, "sessionModeStrip") is selector
    assert horizon_mode.property("checked") and not flow_mode.property("checked")
    forecast_view = screen.findChild(QObject, "sessionForecastScroll")
    horizon_flick = scroll_selector_away(forecast_view)
    assert screen.property("showForecast") and horizon_mode.property("checked")
    horizon_flick.setProperty("contentY", horizon_flick.property("originY") - horizon_flick.property("topMargin"))
    QTest.qWait(120)


    if compact:
        # Same identity with a new narrative must not inherit the expanded preference.
        owner._retained_flow = [dict(row, text=row["text"] + " New revision.") if row["entry_id"] == "entry-1"
                                else row for row in owner._retained_flow]
        with patch.object(session_controller, "flow_contributions", wraps=session_controller.flow_contributions) as project:
            owner._notify_flow_rows()
            owner.changed.emit()
            QTest.qWait(20)
            assert project.call_count == 0, "hidden Horizon marshalled changed retained Flow rows"
        print(f"{width}: {count} hidden projection rows gone.")

    # Disturb the hidden Flickable to prove restoration is not a no-op.
    flick.setProperty("contentY", flick.property("originY") - flick.property("topMargin"))
    click("sessionFlowMode")
    QTest.qWait(500)
    assert screen.property("showForecast") is False
    assert rows.property("count") == count
    if compact:
        assert evaluate("findFlowCard('entry_id', 'entry-0', row => true).impressionExpanded") is True
        assert evaluate("findFlowCard('entry_id', 'entry-1', row => true).impressionExpanded") is False
        assert evaluate("flowImpressionsBeforeForecast === null") is True
    assert abs(flick.property("contentY") - before_y) <= 1, (flick.property("contentY"), before_y)
    evaluate("rememberFlow(); true")
    assert evaluate("flowReturn.id") == anchor_id
    print(f"{width}: {count} initial/restored delegates, {len(removed)} removed, "
          f"same anchor and offset {flick.property('contentY'):.1f}")
    flick.setProperty("contentY", flick.property("originY") - flick.property("topMargin"))
    QTest.qWait(120)
    click("sessionForecastMode")
    QTest.qWait(120)
    assert screen.property("showForecast") is True
    assert horizon_mode.property("checked")
    click("sessionFlowMode")
    QTest.qWait(120)
    assert not screen.property("showForecast") and flow_mode.property("checked")
    print(f"{width}×{height}: real touch scroll clips selector on both readers; top-position switches restore selection.")
    if compact:
        click("sessionForecastMode")
        QTest.qWait(120)
        assert screen.property("showForecast") is True
        owner._owner_epoch += 1
        owner.changed.emit()
        QTest.qWait(200)
        assert screen.property("showForecast") is False
        assert evaluate("flowImpressionsBeforeForecast === null") is True
        assert evaluate("findFlowCard('entry_id', 'entry-0', row => true).impressionExpanded") is False
        print("Unchanged entry restored its preference, changed narrative and switched owner epoch did not.")
    # The real route keeps the Session shell, but hides its parent. Isolate that
    # lifetime from the normal visibility-driven polling in this offline fixture.
    screen.setProperty("pollingAllowed", False)
    screen.setProperty("forecastMode", True)
    loader = screen.findChild(QObject, "sessionForecastContentLoader")
    QTest.qWait(20)
    assert loader is not None and loader.property("item") is not None
    original_rows = owner.flowRows
    submissions = [pool.submit.call_count for pool in
                   (backend._session_executor, backend._question_executor)]
    subtree_objects = 1 + len(loader.property("item").findChildren(QObject))
    reload_times = []
    for _ in range(20):
        forecast_content = loader.property("item")
        assert forecast_content is not None
        screen.setVisible(False)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not loader.property("active") and loader.property("item") is None
        assert not isValid(forecast_content)
        assert rows.property("count") == 0
        assert owner.flowRows == original_rows and owner.active_session_id() == "test-flow"
        started = perf_counter()
        screen.setVisible(True)
        assert loader.property("active") and loader.property("item") is not None
        reload_times.append((perf_counter() - started) * 1000)
    assert submissions == [pool.submit.call_count for pool in
                           (backend._session_executor, backend._question_executor)]
    print(f"{width}: 20 detached Horizon trees destroyed ({subtree_objects} QObjects each in the fixture); "
          f"Session state retained, no extra reads, median synchronous rebuild {median(reload_times):.1f} ms.")
    screen.setProperty("forecastMode", False)
    screen.setProperty("pollingAllowed", True)
    screen.setProperty("historical", True)
    owner._timeline = {
        "session": {"session_id": "archive", "read_only": True, "lifecycle_status": "ENDED"},
        "entries": [dict(row, session_id="archive") for row in fixture_rows],
    }
    owner.changed.emit()
    QTest.qWait(250)
    with patch.object(session_controller, "timestamp", wraps=session_controller.timestamp) as parse:
        assert evaluate("displayDate(undefined)") == ""
        assert evaluate("displayDate('')") == ""
        parse.assert_not_called()
        assert evaluate("displayDate('2026-01-02T10:00:00Z')")
        assert parse.called
    timeline = screen.findChild(QObject, "sessionHistoryRows")
    owner._timeline = {**owner._timeline, "window": "tail", "scan_complete": False}
    owner.changed.emit()
    QTest.qWait(50)
    assert evaluate("itemAt(0).entry.entry_id", timeline) == owner._timeline["entries"][-1]["entry_id"]
    assert evaluate("itemAt(count - 1).entry.entry_id", timeline) == owner._timeline["entries"][0]["entry_id"]
    scroll = screen.findChild(QObject, "sessionHistoryScroll")
    with patch.object(owner, "_error", ""), patch.object(owner, "_launch") as launch:
        owner.changed.emit()
        assert not scroll.property("recentTimelineAutoPageAllowed")
        QTest.qWait(150)
        launch.assert_not_called()
        flick.setProperty("contentY", evaluate("insetBounds.end", scroll))
        QTest.qWait(250)
        footer = screen.findChild(QObject, "sessionSavedRecentMore")
        assert scroll.property("recentTimelineAutoPageAllowed"), (
            footer.isVisible(), footer.isEnabled(), footer.y(), footer.height(),
            flick.property("contentY"), flick.height(), scroll.property("bottomOverlay"),
            screen.property("historyNavigationBlocked"), owner.state["error"],
        )
        launch.assert_called_once()
        action, arguments = launch.call_args.args
        assert action == "timeline_extend" and arguments["saved_recent"]
        assert arguments["reading"]["entry_id"] in {f"entry-{i}" for i in range(12)}
    flick.setProperty("contentY", evaluate("insetBounds.start", scroll))
    owner._timeline = {**owner._timeline, "window": None}
    owner.changed.emit()
    QTest.qWait(50)
    assert evaluate("itemAt(0).entry.entry_id", timeline) == owner._timeline["entries"][0]["entry_id"]
    check_artwork_targets("timeline", "archive", timeline, flick)
    # Selection is independent from entry data. Editing one archived reply
    # should not destroy the other cards or bind them to a shifted index.
    original_entries = owner._timeline["entries"]
    stable = evaluate("itemAt(12)", timeline)
    revised = evaluate("itemAt(11)", timeline)
    owner._timeline = {**owner._timeline, "selected_entry_id": "entry-12"}
    owner.changed.emit()
    assert stable.property("selected") and evaluate("itemAt(11)", timeline) == revised
    entries = list(original_entries)
    entries[11] = {**entries[11], "text": "Updated saved reply"}
    owner._timeline = {**owner._timeline, "entries": entries}
    owner.changed.emit()
    QTest.qWait(50)
    assert not isValid(revised) and evaluate("itemAt(11).entry.text", timeline) == "Updated saved reply"
    assert evaluate("itemAt(12)", timeline) == stable
    # Simultaneous changes on either side leave the selected card intact.
    entries = [dict(row, text=f"Edited {i}") if i in (0, 1, 11, 13, 23) else row
               for i, row in enumerate(entries)]
    owner._timeline = {**owner._timeline, "entries": entries}
    owner.changed.emit()
    QTest.qWait(50)
    assert evaluate("itemAt(12)", timeline) == stable and stable.property("selected")
    for i, row in enumerate(entries):
        assert evaluate(f"itemAt({i}).entry.text", timeline) == row["text"]
    owner._timeline = {**owner._timeline, "entries": entries[1:], "selected_entry_id": "entry-13"}
    owner.changed.emit()
    QTest.qWait(50)
    assert evaluate("itemAt(11)", timeline) == stable and not stable.property("selected")
    assert stable.property("entry")["entry_id"] == "entry-12" and evaluate("itemAt(12).selected", timeline)
    # A withdrawn selected entry must lose both its text and its selection.
    withdrawn = evaluate("itemAt(12)", timeline)
    entries[13] = {**entries[13], "state": "source_withdrawn"}
    owner._timeline = {**owner._timeline, "entries": [dict(entries[0], kind="dj_publication"), *entries[1:]]}
    owner.changed.emit()
    QTest.qWait(50)
    assert timeline.property("count") == 23 and not isValid(withdrawn)
    assert evaluate("itemAt(12).bodyItem.text", timeline) == "" and not evaluate("itemAt(12).selected", timeline)
    assert evaluate("itemAt(11)", timeline) == stable
    screen.setVisible(False)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert timeline.property("count") == 0 and not isValid(stable)
finally:
    window.hide()
    delete(component)
    delete(screen)
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
