"""Native compact More menu lifecycle, without network or link opens."""

import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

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


def click(item):
    assert item is not None, "control absent"
    center = QPointF(item.width() / 2, item.height() / 2)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     item.mapToScene(center).toPoint())


def open_from_more(name):
    button = named(name)
    scroll = named("moreMenuScroll")
    assert button is not None and scroll is not None, (name, window.property("activeScreen"))
    flick = scroll.property("contentItem")
    position = button.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y()
    safe_top = scroll.property("topOverlay")
    low = flick.property("originY") - flick.property("topMargin")
    high = max(low, flick.property("originY") + flick.property("contentHeight")
               + flick.property("bottomMargin") - flick.height())
    flick.setProperty("contentY", max(low, min(position - safe_top - 20, high)))
    QTest.qWait(70)
    click(button)


def tab_to(control):
    assert control is not None
    for _ in range(64):
        if window.activeFocusItem() == control:
            return
        QTest.keyClick(window, Qt.Key.Key_Tab)
    focused = window.activeFocusItem()
    raise AssertionError((control.objectName(), focused.objectName() if focused else None))


def evaluate(object_, script):
    expression = QQmlExpression(QQmlEngine.contextForObject(object_), object_, script)
    result, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return result



try:
    QTest.qWait(440)
    layer = evaluate(window, "morePanel")
    baseline = "--baseline" in sys.argv
    closed_count = 1 + len(layer.findChildren(QObject))
    eager = baseline or width >= 900
    assert (closed_count > 800) == eager
    assert (window.findChild(QObject, "moreMenuScroll") is not None) == eager

    opened_at = perf_counter()
    if width < 900:
        click(named("appTab-more"))
    else:
        window.setProperty("activeScreen", "more")
    input_ms = (perf_counter() - opened_at) * 1000
    assert window.property("activeScreen") == "more"
    scroll = named("moreMenuScroll")
    assert scroll is not None, "more menu must be created synchronously on first entry"
    QTest.qWait(100)
    shown_count = 1 + len(layer.findChildren(QObject))
    assert shown_count > 800
    assert abs(scroll.width() - (width - 48)) < 1
    flick = scroll.property("contentItem")
    assert flick.property("atYBeginning")
    toolbar_bottom = evaluate(scroll, "moreToolbar.mapToItem(null, 0, moreToolbar.height).y")
    assert flick.mapToScene(QPointF()).y() >= toolbar_bottom, "More rows must be clipped below the fixed title"

    open_from_more("openLegal")
    QTest.qWait(90)
    assert window.property("activeScreen") == "legal"
    offset = flick.property("contentY")
    if width < 900:
        assert offset - (flick.property("originY") - flick.property("topMargin")) > 300
    click(named("informationBack"))
    QTest.qWait(90)
    assert window.property("activeScreen") == "more"
    assert named("moreMenuScroll") == scroll and flick.property("contentY") == offset

    # Qt platform styles differ in which control gets focus after a
    # pointer tap. Verify the retained menu is reachable with native Tab and
    # Space after pointer Back, and return using the keyboard as well.
    legal = named("openLegal")
    QTest.keyClick(window, Qt.Key.Key_Tab)
    tab_to(legal)
    QTest.keyClick(window, Qt.Key.Key_Space)
    QTest.qWait(90)
    assert window.property("activeScreen") == "legal"
    tab_to(named("informationBack"))
    QTest.keyClick(window, Qt.Key.Key_Space)
    QTest.qWait(90)
    assert window.property("activeScreen") == "more"
    assert named("openLegal") == legal and flick.property("contentY") == offset
    tab_to(legal)
    assert legal.property("activeFocus")

    if width < 900:
        if not baseline:
            assert layer.property("scrollOffset") == offset - flick.property("originY") + flick.property("topMargin")
        click(named("appTab-session"))
        assert window.property("activeScreen") == "session"
        assert named("moreMenuScroll") is None
        if not baseline:
            QTest.qWait(90)
            assert window.findChild(QObject, "moreMenuScroll") is None
            assert 1 + len(layer.findChildren(QObject)) == closed_count
            assert layer.property("scrollOffset") > 0
        click(named("appTab-more"))
        assert window.property("activeScreen") == "more"
        scroll = named("moreMenuScroll")
        assert scroll is not None
        QTest.qWait(90)
        restored_offset = scroll.property("contentItem").property("contentY")
        assert restored_offset == offset, (restored_offset, offset, layer.property("scrollOffset"))
        tab_to(named("openLegal"))
    counts = tuple(pool.submit.call_count for pool in (
        backend._executor, backend._session_executor, backend._question_executor))
    # The initial Session read can finish scheduling after a wide fixture has
    # already opened More. More must not schedule an additional read of its own.
    assert counts[0] == counts[2] == 0, counts
    assert counts[1] in ((2,) if width < 900 else (0, 1)), counts
    print(f"{width}: More menu {closed_count} QObjects initially closed / {shown_count} open; "
          f"synchronous entry ({input_ms:.1f} ms host input dispatch), Legal back, offset {offset}, "
          f"keyboard focus and unchanged mocked scheduling {counts}.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
