"""Native compact Logs window lifecycle and guarded controls, no network."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
log = config_path.with_name("synthetic.log")
data = "First fixture line 🎧 Straße & Café. ﬃ\nLatest fixture track.\n"
log.write_text(data)
save_config(config_path, Config(
    log_level="INFO", log_file=str(log),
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
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("activeScreen", "session")
window.setProperty("splashVisible", False)
window.setX(0)
window.setY(0)
window.requestActivate()


def find(parent, check):
    if check(parent):
        return parent
    return next((found for child in parent.childItems() if (found := find(child, check))), None)


def named(name):
    return find(window.contentItem(), lambda item: item.isVisible() and item.objectName() == name)


def click(item, button=Qt.MouseButton.LeftButton):
    assert item is not None, "control absent"
    center = QPointF(item.width() / 2, item.height() / 2)
    point = item.mapToScene(center).toPoint()
    QTest.mouseMove(window, point)
    QTest.qWait(40)
    QTest.mousePress(window, button, Qt.KeyboardModifier.NoModifier, point)
    QTest.qWait(40)
    QTest.mouseRelease(window, button, Qt.KeyboardModifier.NoModifier, point)


def open_logs_from_more():
    button = named("openLogsMenuItem")
    scroll = named("moreMenuScroll")
    assert button is not None and scroll is not None, (window.property("activeScreen"), backend.logLevel)
    flick = scroll.property("contentItem")
    position = button.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y()
    maximum = max(flick.property("originY"), flick.property("contentHeight") - flick.height())
    flick.setProperty("contentY", min(max(0, position - 20), maximum))
    QTest.qWait(70)
    click(button)


def evaluate(object_, script):
    expression = QQmlExpression(QQmlEngine.contextForObject(object_), object_, script)
    result, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return result


try:
    for _ in range(120):
        if window.isActive() and named("launchSplash") is None:
            break
        QTest.qWait(30)
    else:
        raise AssertionError("Logs test window did not become ready")
    panel = evaluate(window, "logsPanel")
    assert panel is not None and not panel.property("visible")
    closed_count = len(panel.findChildren(QObject))
    assert (closed_count < 75) if width < 900 else closed_count > 900
    assert (window.findChild(QObject, "logsView") is None) == (width < 900)

    click(named("appTab-more"))
    QTest.qWait(100)
    assert window.property("activeScreen") == "more"
    open_logs_from_more()
    QTest.qWait(140)
    view = named("logsView")
    rows = named("logRows")
    assert backend.logsVisible and "Latest fixture track" in backend.logsText, (backend.logsVisible, repr(backend.logsText))
    assert (view.width(), view.height()) == (window.width(), window.height())
    opened_count = len(panel.findChildren(QObject))
    assert opened_count > 900
    assert rows.property("count") == 2 and rows.property("atYBeginning")
    assert named("logsSearchOpen").isEnabled()

    click(named("logsSearchOpen"))
    QTest.qWait(80)
    search = named("logsSearchInput")
    assert search is not None
    search.setProperty("text", "track")
    QTest.qWait(60)
    assert evaluate(view, "matches.length") == 1
    assert named("logsSearchMatchCount").isVisible()
    search.setProperty("text", "STRASSE")
    assert evaluate(view, "matches.length") == 1
    highlighted = evaluate(view, "lineText(1, lines[1])")
    assert "🎧 <b><font" in highlighted and ">Straße</font></b> &amp; Café." in highlighted
    search.setProperty("text", "cafe")
    assert evaluate(view, "matches.length") == 1
    assert ">Café</font></b>." in evaluate(view, "lineText(1, lines[1])")
    search.setProperty("text", "FF")
    assert evaluate(view, "matches.length") == 0
    search.setProperty("text", "FFI")
    assert evaluate(view, "matches.length") == 1
    click(named("logsSearchClose"))
    QTest.qWait(80)
    assert not view.property("searching")

    click(named("logLine-0"), Qt.MouseButton.RightButton)
    QTest.qWait(240)
    selection = named("logsLineSelectionText")
    assert selection.property("selectedText") == "Latest fixture track."
    assert named("logsLineSelectionScrollBar") is None
    click(named("logsLineSelectionCopy"))
    assert app.clipboard().text() == "Latest fixture track."

    long_line = "Fixture diagnostics with several wrapped lines. " * 150
    log.write_text(f"{data}{long_line}\n")
    backend.refreshLogs()
    QTest.qWait(120)
    long_row = named("logLine-0")
    visible_point = long_row.mapToScene(QPointF(long_row.width() / 2, 24)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, visible_point)
    QTest.qWait(240)
    selection = named("logsLineSelectionText")
    original = selection.property("selectedText")
    assert original.startswith("Fixture diagnostics") and len(original) > 4000
    scroll_bar = named("logsLineSelectionScrollBar")
    assert scroll_bar is not None and abs(scroll_bar.property("position")) <= 0.01
    start = scroll_bar.mapToScene(QPointF(scroll_bar.width() / 2, 20)).toPoint()
    end = scroll_bar.mapToScene(QPointF(scroll_bar.width() / 2, 120)).toPoint()
    gesture = QTest.touchEvent(window, QTest.createTouchDevice(), False)
    gesture.press(0, start, window).commit()
    gesture.move(0, end, window).commit()
    gesture.release(0, end, window).commit()
    QTest.qWait(80)
    assert scroll_bar.property("position") >= 0.1
    assert selection.property("selectedText") == original
    log.write_text(data)
    backend.refreshLogs()
    QTest.qWait(140)

    clear_loader = window.findChild(QObject, "clearLogsConfirmLoader")
    assert clear_loader is not None
    assert (clear_loader.property("item") is not None) == (width >= 900)
    click(named("logsClear"))
    QTest.qWait(100)
    assert window.property("clearLogsConfirmOpen")
    cancel = find(window.contentItem(), lambda item: item.isVisible()
                  and item.property("text") == backend.t("cancel")
                  and hasattr(item, "clicked"))
    click(cancel)
    QTest.qWait(90)
    assert not window.property("clearLogsConfirmOpen")
    assert log.read_text() == data
    assert (clear_loader.property("item") is not None) == (width >= 900)

    back = find(view, lambda item: item.isVisible() and item.property("iconName") == "back")
    click(back)
    QTest.qWait(100)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not backend.logsVisible and backend.logsText == ""
    assert isValid(view) == (width >= 900)
    assert len(panel.findChildren(QObject)) < 75 if width < 900 else isValid(view)

    open_logs_from_more()
    QTest.qWait(140)
    reopened = named("logsView")
    restored_rows = named("logRows")
    assert not reopened.property("searching") and backend.logsVisible
    assert restored_rows.property("count") == 2 and restored_rows.property("atYBeginning")
    print(f"{width}: log panel held {closed_count} descendants closed / {opened_count} open; "
          "native More entry, search, protected clear/cancel, close and reopen work.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
