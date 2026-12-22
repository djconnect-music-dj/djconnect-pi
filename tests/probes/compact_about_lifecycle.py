"""Native compact About lifecycle and AI-cost read admission, with inert I/O."""

import sys
from pathlib import Path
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
)
from PySide6.QtGui import QAccessible, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend, elapsed_time
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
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


def swipe_from_edge(device, *, vertical=False):
    touch = QTest.touchEvent(window, device, False)
    y = window.height() // 2
    touch.press(0, QPoint(5, y), window).commit()
    touch.move(0, QPoint(30 if vertical else 65, y + (70 if vertical else 0)), window).commit()
    touch.release(0, QPoint(42 if vertical else 125, y + (130 if vertical else 0)), window).commit()
    QTest.qWait(120)


def check_connection_anchor(opener):
    heading = named("sessionConnectionHeading") or named("pageToolbarConnectionHeading")
    assert evaluate(heading, "horizontalAlignment === Text.AlignHCenter")
    heading_ax = QAccessible.queryAccessibleInterface(heading)
    assert heading_ax.role() == QAccessible.Role.Heading
    assert heading_ax.text(QAccessible.Text.Name) == backend.t("ha_connection_status")
    message = named("connectionAiBackendMessage")
    status_ax = QAccessible.queryAccessibleInterface(message.parentItem())
    assert status_ax.text(QAccessible.Text.Name) == backend.t("ai_backend_title") + " · " + message.property("text")
    icon = named("connectionAiBackendIcon")
    assert icon is not None and icon.property("iconName") == "sparkles"
    neutral = icon.property("iconColor")
    for status in ("billing", "configuration_required", "unavailable", "configured", "active"):
        backend._apply_ai_backend_status(backend._ai_backend_status_scope(), status, elapsed_time())
        needs_attention = status in ("billing", "configuration_required", "unavailable")
        assert icon.property("iconName") == ("warning" if needs_attention else "sparkles")
        assert (icon.property("iconColor") != neutral) == needs_attention
        assert message.property("text") == backend.t(f"ai_backend_{status}")
    backend._invalidate_ai_backend_status()
    pointer = named("connectionStatusPointer")
    assert pointer is not None
    target = opener.mapToScene(QPointF(opener.width() / 2, opener.height()))
    tip = pointer.mapToScene(QPointF(pointer.width() / 2, 1))
    assert abs(tip.x() - target.x()) <= 2 and abs(tip.y() - target.y()) <= 2
    card = pointer.parentItem()
    assert card.mapToScene(QPointF()).x() >= 12
    assert card.mapToScene(QPointF(card.width(), 0)).x() <= width - 12


def open_from_more():
    button = find(window.contentItem(), lambda item: item.isVisible()
                  and item.property("text") == backend.t("about") and item.property("iconName") == "info")
    scroll = named("moreMenuScroll")
    assert button is not None and scroll is not None, window.property("activeScreen")
    flick = scroll.property("contentItem")
    position = button.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y()
    maximum = max(flick.property("originY"), flick.property("contentHeight") - flick.height())
    flick.setProperty("contentY", min(max(0, position - 20), maximum))
    QTest.qWait(70)
    click(button)
    return button


def evaluate(object_, script):
    expression = QQmlExpression(QQmlEngine.contextForObject(object_), object_, script)
    result, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return result




def close_about(reader):
    click(named("aboutClose"))
    QTest.qWait(120)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not window.property("aboutOpen")
    assert not backend._about_ai_costs_visible
    assert backend.aboutAiCosts == {"state": "unavailable", "rows": []}
    assert isValid(reader) == (width >= 900)


try:
    QTest.qWait(440)
    panel = window.findChild(QObject, "aboutPanel")
    assert panel is not None and not panel.property("visible")
    closed_count = 1 + len(panel.findChildren(QObject))
    assert (closed_count < 700) if width < 900 else closed_count > 650, closed_count
    assert (window.findChild(QObject, "aboutScroll") is None) == (width < 900)
    assert not backend._about_ai_costs_visible and backend._about_ai_costs_ticket is None

    if width < 900:
        click(named("appTab-more"))
    else:
        window.setProperty("activeScreen", "more")
    QTest.qWait(100)
    assert window.property("activeScreen") == "more"
    settings = named("openSettingsMenuItem")
    navigation = named("bottomNavigationOverlay")
    assert settings is not None and navigation is not None
    settings_bottom = settings.mapToScene(QPointF(0, settings.height())).y()
    navigation_top = navigation.mapToScene(QPointF()).y()
    assert settings_bottom + 8 <= navigation_top, (settings_bottom, navigation_top)
    transport = backend.djSession.transport
    transport.ai_costs = Mock(return_value=[{"channel": "ask_dj", "amount": 1.01, "partial": False}])
    open_from_more()
    QTest.qWait(120)
    reader = named("aboutScroll")
    assert reader is not None and reader.width() == window.width() - 48
    title = find(panel, lambda item: item.objectName() == "pageToolbar")
    assert title is not None
    assert reader.mapToScene(QPointF()).y() >= title.mapToScene(QPointF(0, title.height())).y()
    assert panel.property("visible") and backend._about_ai_costs_visible
    assert named("aboutDeviceName").property("text") == backend.deviceName
    assert named("aboutAppVersion").property("text") == backend.version
    assert named("aboutConnectionCard").isVisible()
    opened_count = 1 + len(panel.findChildren(QObject))
    assert opened_count > 650
    assert reader.property("contentItem").property("atYBeginning")
    assert backend.aboutAiCosts["state"] == "loading"
    admitted = backend._executor.submit.call_args.args[0]
    assert callable(admitted)
    admitted()
    QTest.qWait(60)
    assert transport.ai_costs.call_count == 1 and backend.aboutAiCosts["state"] == "ready"
    assert named("aboutAiCostsAmount") is not None

    for name in ("aboutCopyValueAction", "aboutCopyDeviceId", "aboutCopyActiveHaAddress"):
        assert find(reader, lambda item, target=name: item.objectName() == target) is None
    assert find(reader, lambda item: item.isVisible() and item.property("text") == backend.t("about_copy_action")) is None
    assert named("aboutDeviceId").property("text") == backend.deviceId
    close_about(reader)

    window.setProperty("activeScreen", "session")
    QTest.qWait(120)
    session_connection = named("sessionToolbarConnection")
    click(session_connection)
    QTest.qWait(100)
    check_connection_anchor(session_connection)
    status = named("connectionAboutStatus")
    observations = (
        ("http://fixture.local", False, "ha_connected_local"),
        ("https://fixture.example", False, "ha_connected_remote"),
        ("", True, "connected"),
        ("", False, "ha_connection_unconfirmed"),
    )
    for origin, websocket, label in observations:
        backend._apply_about_connection_origin(backend._private_read_context(), origin, elapsed_time(), websocket)
        assert status.property("text") == backend.t(label)
    link = named("connectionAiCostsLink")
    assert QAccessible.queryAccessibleInterface(link).text(QAccessible.Text.Name) == backend.t("ai_costs_title")
    assert link.width() >= 44 and link.height() >= 44
    click(link)
    QTest.qWait(150)
    linked_reader = named("aboutScroll")
    assert linked_reader is not None
    content = linked_reader.property("contentItem")
    expected = evaluate(linked_reader, """insetBounds.clamp(
        aboutAiCostsCard.mapToItem(contentItem.contentItem, 0, 0).y)""")
    actual = content.property("contentY")
    # The stock jump clamps before Qt settles a small final layout adjustment.
    assert abs(actual - expected) <= 16, (actual, expected)
    costs_top = named("aboutAiCosts").mapToScene(QPointF(0, 0)).y()
    viewport_top = linked_reader.mapToScene(QPointF(0, 0)).y()
    assert viewport_top - 16 <= costs_top
    assert costs_top < viewport_top + linked_reader.height() - linked_reader.property("bottomOverlay")
    if width < 900:
        assert actual > 0
    assert window.activeFocusItem().property("text") == backend.t("ai_costs_title")
    outstanding = backend._executor.submit.call_args.args[0]
    close_about(linked_reader)
    assert window.activeFocusItem() is session_connection
    outstanding()
    assert transport.ai_costs.call_count == 1

    # In wide mode the closed overlay must release pages retained behind it,
    # including routes that were inactive when the overlay first opened.
    window.setProperty("activeScreen", "queue")
    QTest.qWait(160)
    queue_connection = named("pageToolbarConnection")
    click(queue_connection)
    QTest.qWait(100)
    check_connection_anchor(queue_connection)
    backend._apply_about_connection_origin(backend._private_read_context(), "http://fixture.local", elapsed_time())
    assert named("connectionAboutStatus").property("text") == backend.t("ha_connected_local")
    click(named("connectionAiCostsLink"))
    QTest.qWait(150)
    assert window.activeFocusItem().property("text") == backend.t("ai_costs_title")
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(120)
    assert not panel.isVisible() and window.activeFocusItem() is queue_connection

    window.setProperty("activeScreen", "more")
    QTest.qWait(120)
    more_opener = open_from_more()
    QTest.qWait(120)
    assert named("aboutScroll").property("contentItem").property("atYBeginning")
    assert named("aboutClose").isVisible() and backend._about_ai_costs_visible
    assert window.property("edgeBackRoute") == "about"
    device = QTest.createTouchDevice()
    swipe_from_edge(device)
    assert not panel.isVisible() and window.property("activeScreen") == "more"
    assert window.activeFocusItem() is more_opener
    for route in ("settings", "legal", "privacy", "playlists", "musicdna", "askdj"):
        window.setProperty("activeScreen", route)
        QTest.qWait(120)
        assert window.property("edgeBackRoute") == route
        arrow = find(window.contentItem(), lambda item: item.isVisible() and item.property("iconName") == "back")
        assert arrow and arrow.isEnabled(), (width, route)
        if route == "privacy":
            swipe_from_edge(device, vertical=True)
            assert window.property("activeScreen") == "privacy"
        swipe_from_edge(device)
        assert window.property("activeScreen") == "more", (width, route)

    window.setProperty("activeScreen", "settings")
    QTest.qWait(120)
    pin_dialog = window.findChild(QObject, "settingsPinDialog")
    assert QMetaObject.invokeMethod(pin_dialog, "open")
    QTest.qWait(120)
    assert pin_dialog.property("visible") and not window.property("edgeBackRoute")
    swipe_from_edge(device)
    assert window.property("activeScreen") == "settings" and pin_dialog.property("visible")
    assert QMetaObject.invokeMethod(pin_dialog, "close")
    QTest.qWait(120)
    click(named("settingsBack"))
    assert window.property("activeScreen") == "more"

    window.setProperty("activeScreen", "feedback")
    QTest.qWait(140)
    assert named("feedbackNotNow") and not window.property("edgeBackRoute")
    swipe_from_edge(device)
    assert window.property("activeScreen") == "feedback"
    click(named("feedbackNotNow"))
    QTest.qWait(180)
    assert window.property("activeScreen") == "more"
    print(f"{width}: About {closed_count} QObjects closed / {opened_count} open; "
          "owner facts without copy links, costs route/read fence, close and reopen work.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
