"""Drive Back from an archived session with search still open."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def visible_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    return next((match for child in parent.childItems() if (match := visible_item(child, name))), None)


def visible_key(parent, label):
    if parent.isVisible() and parent.property("text") == label and parent.property("down") is not None:
        return parent
    return next((match for child in parent.childItems() if (match := visible_key(child, label))), None)


def click(window, name):
    target = visible_item(window.contentItem(), name)
    assert target is not None and target.isEnabled(), name
    point = target.mapToScene(target.boundingRect().center()).toPoint()
    QTest.mouseMove(window, point)
    QTest.qWait(40)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(40)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(120)


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend.enterDemoMode()
owner = backend.djSession
for mood, label in (("chill", "Sessie met Zilverviool"), ("groove", "Sessie met Blauwvogel")):
    owner._demo_action("start", mood)
    owner._append_demo_entry("dj_moment", label)
    if mood == "chill":
        for index in range(18):
            owner._append_demo_entry("dj_moment", f"Bewaarde bijdrage {index + 1}")
    owner._demo_action("end", None)
# Demo rows do not carry Core's final summary; supply already-admitted archive
# presentation data to verify rendering separately from the retained wire tests.
original_archive = owner._archive_view
def synthetic_archive():
    rows = original_archive()
    if rows:
        rows[0].update(
            created_at="2026-10-18T19:34:00Z",
            started_at="2026-10-18T19:34:00Z",
            ended_at="",
            interrupted_at="2026-10-19T05:41:00Z",
            lifecycle_status="INTERRUPTED",
            summary_metrics=[
                {"label": "session_summary_tracks", "value": 12344, "coverage": "complete"},
                {"label": "session_summary_moments", "value": 7, "coverage": "complete"},
                {"label": "session_summary_mood", "value": "energy", "coverage": "complete"},
            ],
        )
    return rows
owner._archive_view = synthetic_archive
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "more")
window.requestActivate()
splash = window.findChild(QObject, "launchSplash")
assert splash is not None


def expect(name):
    for _ in range(120):
        found = visible_item(window.contentItem(), name)
        if found is not None:
            return found
        QTest.qWait(50)
    raise AssertionError((name, window.property("activeScreen")))


try:
    for _ in range(120):
        if not splash.property("visible"):
            break
        QTest.qWait(50)
    assert not splash.property("visible")
    # More and all archive subviews must use the same persistent page shell.
    backdrop = expect("persistentPageBackdrop")
    assert window.property("usesPageBackdrop") is True
    with patch.object(owner, "_archive_timing", wraps=owner._archive_timing) as timing:
        click(window, "openSessionArchive")
        row = expect("sessionArchiveRow")
        # No formatting pass for a temporary empty header.
        assert timing.called and all(call.args[0] for call in timing.call_args_list)
    title = visible_item(row, "sessionArchiveRowTitle")
    assert "10 uur en 7 minuten" in title.property("text")
    assert title.property("contentWidth") <= title.width() + 1
    assert visible_item(row, "sessionArchiveRowStatus") is not None
    mark = visible_item(row, "sessionArchiveMoodMark")
    assert mark.property("moodKey") == "energy"
    def texts(item):
        text = item.property("text")
        return ([text] if isinstance(text, str) else []) + [
            s for child in item.childItems() for s in texts(child)
        ]
    copy = texts(row)
    assert "Geregistreerde nummers: 12.344" in copy
    assert "Gepubliceerde DJ-bijdragen: 7" in copy
    assert not any(t.startswith("Stemming:") for t in copy)
    backend.setLanguage("en")
    QTest.qWait(100)
    assert "Registered tracks: 12,344" in texts(expect("sessionArchiveRow"))
    backend.setLanguage("nl")
    QTest.qWait(100)
    row = expect("sessionArchiveRow")
    assert "Geregistreerde nummers: 12.344" in texts(row)
    assert backdrop.isVisible() and window.property("usesPageBackdrop") is True
    assert len(owner.state["sessions"]) == 2
    screen = expect("djSessionScreen")
    initial_read = screen.findChild(QObject, "sessionArchiveInitialReadTimer")
    refresh = screen.findChild(QObject, "sessionHistoryRevalidationTimer")
    assert not initial_read.property("running") and refresh.property("running")
    # Only the session being opened needs an animated control.
    assert row.findChild(QObject, "sessionArchiveRowOpening") is None
    assert screen.setProperty("openingArchiveSessionId", row.property("modelData")["session_id"])
    owner._set_running(98, "refresh")
    owner.changed.emit()
    spinner = expect("sessionArchiveRowOpening")
    assert spinner.property("running") and spinner.width() == spinner.height() == 22
    assert visible_item(row, "sessionArchiveRowChevron") is None
    owner._set_running()
    owner.changed.emit()
    QTest.qWait(100)
    assert not isValid(spinner) and visible_item(row, "sessionArchiveRowChevron") is not None
    # Simulate extending the admitted archive without changing the open
    # row. Focus and identity should survive both insertion and removal.
    row.forceActiveFocus()
    first_id = row.property("modelData")["session_id"]
    extra = {**synthetic_archive()[1], "session_id": "extra-session"}
    with patch.object(owner, "_archive_view", side_effect=lambda: [extra, *synthetic_archive()]):
        owner.changed.emit()
        QTest.qWait(100)
        inserted = expect("sessionArchiveRow")
        assert inserted.property("modelData")["session_id"] == "extra-session"
        assert isValid(row) and row.hasActiveFocus() and row.property("modelData")["session_id"] == first_id
        # The first row remains the anchor until its final pixel leaves the viewport.
        flick = expect("sessionHistoryScroll").property("contentItem")
        start = flick.property("contentY")
        edge = start + inserted.mapToItem(flick, QPointF()).y() + inserted.height()
        for delta, expected in ((-1, inserted), (0, row), (1, row)):
            flick.setProperty("contentY", edge + delta)
            screen.rememberArchive()
            anchor = screen.property("archiveReturn").toVariant()
            assert anchor["id"] == expected.property("modelData")["session_id"]
            assert anchor["offset"] == expected.mapToItem(flick, QPointF()).y()
        flick.setProperty("contentY", start)
        screen.setProperty("archiveReturn", None)
    owner.changed.emit()
    QTest.qWait(100)
    assert not isValid(inserted) and expect("sessionArchiveRow") == row and row.hasActiveFocus()
    # The same session can get new metrics. Its old values must disappear.
    def revised_archive():
        revised = synthetic_archive()
        revised[0]["summary_metrics"][0]["value"] = 51
        return revised
    with patch.object(owner, "_archive_view", side_effect=revised_archive):
        owner.changed.emit()
        QTest.qWait(100)
        updated = expect("sessionArchiveRow")
        assert not isValid(row) and "Geregistreerde nummers: 51" in texts(updated)
    owner.changed.emit()
    QTest.qWait(100)
    assert "Geregistreerde nummers: 12.344" in texts(expect("sessionArchiveRow"))
    click(window, "sessionToolbarSearch")
    field = expect("sessionSearchInput")
    assert backdrop.isVisible() and window.property("usesPageBackdrop") is True
    keyboard = expect("searchTouchKeyboard")
    letter = visible_key(keyboard, "q")
    assert letter is not None
    popup_activity = QSignalSpy(screen.popupInputActivity)
    point = letter.mapToScene(letter.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    assert popup_activity.count() == 1 and field.property("text") == "q"
    field.setProperty("text", "Zilverviool")
    QTest.qWait(120)
    click(window, "sessionSearchSubmit")
    expect("sessionArchiveSearchRow")
    # Inject exactly the controller's transient archive-search response. The
    # visible, explicit retry must preserve the query and recover in the archive.
    owner._archive_search = {"query": "Zilverviool", "error": "unavailable"}
    owner.changed.emit()
    archive_error = expect("sessionSearchErrorMessage")
    QTest.qWait(120)  # Let the newly visible Layout row position its Retry button.

    assert archive_error.property("text") == "Zoeken in opgeslagen sessies is tijdelijk niet beschikbaar."
    assert visible_item(window.contentItem(), "sessionArchiveSearchRow") is None
    click(window, "sessionSearchRetry")
    expect("sessionArchiveSearchRow")
    assert visible_item(window.contentItem(), "sessionSearchErrorMessage") is None
    assert field.property("text") == "Zilverviool"
    original_deadline = owner._archive_search_context["deadline"]
    click(window, "sessionArchiveSearchRow")
    expect("sessionSavedStartTime")
    assert backdrop.isVisible() and window.property("usesPageBackdrop") is True
    opened_session = owner.state["timeline"]["session"]
    assert opened_session["session_id"] == next(iter(owner._demo_archives))
    heading = expect("sessionFlowHeading")
    navigation_title = owner.archiveTiming(opened_session)["navigation_title"]
    expected_title = navigation_title
    if backend.demoMode:
        expected_title += " · " + backend.t("demo_mode")
    assert heading.property("text") == expected_title, (heading.property("text"), expected_title)
    access_label = expect("sessionHistoryAccessLabel")
    assert access_label.property("text") == backend.t("session_history_view_readonly")
    original_snapshot = owner._content_delete.snapshot
    with patch.object(owner._content_delete, "snapshot", side_effect=lambda: {**original_snapshot(), "available": True}):
        owner.changed.emit()
        QTest.qWait(120)
        assert access_label.property("text") == backend.t("session_saved_title")
    owner.changed.emit()
    QTest.qWait(120)
    assert access_label.property("text") == backend.t("session_history_view_readonly")
    viewport = expect("sessionHistoryScroll")
    workbar = expect("sessionWorkbar")
    assert viewport.clip()
    viewport_top = viewport.mapToScene(QPointF()).y()
    assert viewport_top >= workbar.mapToScene(QPointF(0, workbar.height())).y()
    flick = viewport.property("contentItem")
    start = flick.property("contentY")
    compact_title = "sessionSavedCompactTitle"
    assert visible_item(workbar, compact_title) is None
    target_y = heading.y() + heading.height() + 8
    available_y = flick.property("originY") + flick.property("contentHeight") + flick.property("bottomMargin") - flick.height()
    assert target_y < available_y
    flick.setProperty("contentY", target_y)
    QTest.qWait(120)
    assert heading.mapToScene(QPointF(0, heading.height())).y() < viewport_top
    assert expect(compact_title).property("text") == navigation_title
    flick.setProperty("contentY", start)
    QTest.qWait(120)
    assert visible_item(workbar, compact_title) is None
    expect("sessionSearchInput")
    click(window, "sessionHistoryBack")
    restored = expect("sessionSearchInput")
    assert restored.property("text") == "Zilverviool"
    assert not owner.state["timeline"].get("session")
    expect("sessionArchiveSearchRow")
    assert owner._archive_search_context["deadline"] == original_deadline, "Back renewed the archive lookup"
    click(window, "sessionSearchSubmit")
    expect("sessionArchiveSearchRow")
    assert owner._archive_search_context["deadline"] > original_deadline, "Refresh must bypass reuse"
    if width == 1200:
        window.resize(1920, 1200)
        QTest.qWait(180)
        for detail_open in (False, True):
            if detail_open:
                click(window, "sessionArchiveSearchRow")
                expect("sessionSavedStartTime")
            viewport = expect("sessionHistoryScroll")
            assert abs(viewport.width() - 1000) <= 1, viewport.width()
            assert abs(viewport.mapToScene(QPointF(viewport.width() / 2, 0)).x() - window.width() / 2) <= 1
    print(f"PASS width {width}: archive Back reuses original lease; explicit refresh renews it")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
