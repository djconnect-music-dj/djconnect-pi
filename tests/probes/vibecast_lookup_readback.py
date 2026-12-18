"""Verify that VibeCast lookup feedback and code follow the open form."""

import os
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import Mock, patch

from PySide6.QtCore import (
    QDeadlineTimer,
    QMetaObject,
    QObject,
    QPoint,
    QPointF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def visible_item(parent, name):
    if parent.objectName() == name and parent.isVisible():
        return parent
    for child in parent.childItems():
        match = visible_item(child, name)
        if match is not None:
            return match
    return None


width, config_path = int(sys.argv[1]), Path(sys.argv[2])
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
save_config(config_path, Config(
    language="nl", paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-fixture", screen_timeout_seconds=0,
    release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    log_file=str(config_path.with_suffix(".log")), active_profile_id="owner", explicit_profile_id="owner",
    active_profile_type="personal", active_profile_privacy_mode="private",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._backend_available = True
owner = backend.djSession
owner._loaded = True
owner._session = {"session_id": "fixture", "runtime_state": "active", "selected_mood": "groove"}
sender = {
    "available": True, "open": False, "busy": False, "status": "ready", "has_display": False,
    "has_share": False, "share_remaining": "", "display_active": False, "can_select_screen": True,
    "can_enter_code": True, "can_stop_screen": False, "can_disconnect_display": False,
}


def publish(**changes):
    sender.update(changes)
    owner.changed.emit()


def open_dialog():
    publish(open=True)
    return True


def resolve(action, code):
    assert action == "resolve" and len(code) == 6
    publish(status="loading", busy=True)
    return True


owner._vibecast.snapshot = sender.copy
owner._vibecast.open = open_dialog
owner._vibecast.hide = Mock(side_effect=lambda: sender.update(open=False))
owner._vibecast.action = resolve
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.setX(0)
window.setY(0)
window.requestActivate()
QTest.qWait(550)


def item(name):
    result = visible_item(window.contentItem(), name)
    assert result is not None, (width, name)
    return result


def click(name):
    button = item(name)
    assert button.isEnabled(), (width, name)
    assert QMetaObject.invokeMethod(button, "clicked", Qt.DirectConnection)
    QTest.qWait(120)


def tap(name, width_fraction=0.5):
    control = item(name)
    assert control.isEnabled(), (width, name)
    point_in_control = QPointF(control.width() * width_fraction, control.height() / 2)
    if view := visible_item(window.contentItem(), "sessionVibeCastFormScroll"):
        flick = view.property("contentItem")
        local = control.mapToItem(flick, point_in_control)
        if not 0 < local.y() < flick.height():
            limit = max(0, flick.property("contentHeight") - flick.height())
            flick.setProperty("contentY", max(0, min(limit, flick.property("contentY") + local.y() - flick.height() / 2)))
            QTest.qWait(120)
            assert 0 < control.mapToItem(flick, point_in_control).y() < flick.height()
    point = control.mapToScene(point_in_control).toPoint()
    assert 0 < point.y() < window.height(), (width, name, point)
    QTest.mouseClick(window, Qt.LeftButton, pos=point)
    QTest.qWait(120)
    return control


try:
    panel = window.findChild(QObject, "sessionVibeCastPanel")
    assert panel is not None
    eager = width >= 900 or "--baseline" in sys.argv
    idle_count = 1 + len(panel.findChildren(QObject))
    assert idle_count > 700 if eager else idle_count < 75, (width, idle_count)
    launcher = item("sessionToolbarVibeCast")
    point = launcher.mapToScene(QPointF(launcher.width() / 2, launcher.height() / 2)).toPoint()
    start = perf_counter()
    if width == 720:
        QTest.mouseClick(window, Qt.LeftButton, pos=point)
    else:
        assert QMetaObject.invokeMethod(launcher, "clicked", Qt.DirectConnection)
    input_ms = (perf_counter() - start) * 1000
    code = item("sessionVibeCastCode")
    QTest.qWait(120)
    shown_count = 1 + len(panel.findChildren(QObject))
    assert shown_count > 700, (width, idle_count, shown_count)
    geometry = (round(panel.property("width")), round(panel.property("height")),
                round(code.width()), round(code.height()))
    backend.cfg.screen_timeout_seconds = 2
    backend.screenTimeoutChanged.emit()
    assert QMetaObject.invokeMethod(window, "restartIdleTimer")
    for count in range(1, 5):
        tap("sessionVibeCastDigit-2")
        QTest.qWait(640)
        assert not window.property("screenBlanked")
        assert code.property("text") == "2" * count
    backend.cfg.screen_timeout_seconds = 0
    backend.screenTimeoutChanged.emit()
    code.setProperty("text", "123456")
    tap("sessionVibeCastCode", 0.25)
    assert code.property("cursorPosition") == 1 and code.hasActiveFocus()
    tap("sessionVibeCastDigit-9")
    assert code.property("text") == "193456"
    QTest.keyClick(window, Qt.Key.Key_8)
    assert code.property("text") == "198456"
    paste = QKeySequence(QKeySequence.StandardKey.Paste)
    tap("sessionVibeCastCode", 0.25)
    app.clipboard().setText(" 7-6 ")
    QTest.keySequence(window, paste)
    QTest.qWait(120)
    assert code.property("text") == "176456"
    tap("sessionVibeCastCode", 0.25)
    app.clipboard().setText("Code 654-321")
    QTest.keySequence(window, paste)
    QTest.qWait(120)
    assert code.property("text") == "654321"
    assert sender["status"] == "ready" and not sender["busy"]

    # Loss of the three-second network lease is not a change of editor mode.
    # Enter continues to hit the fresh-authority gate even with six local digits.
    tap("sessionVibeCastCode", 0.25)
    cursor = code.property("cursorPosition")
    ready_label = item("sessionVibeCastStatus").property("text")
    mock_resolve = Mock(side_effect=resolve)
    owner._vibecast.action = mock_resolve
    for _ in range(3):
        publish(can_select_screen=False, screen_status_unknown=True)
        QTest.qWait(120)
        assert item("sessionVibeCastCode") is code and code.hasActiveFocus()
        assert code.property("text") == "654321" and code.property("cursorPosition") == cursor
        assert item("sessionVibeCastStatus").property("text") == ready_label
        assert item("sessionVibeCastDigit-9").isEnabled()
        assert not item("sessionVibeCastResolve").isEnabled()
        QTest.keyClick(window, Qt.Key.Key_Return)
        mock_resolve.assert_not_called()
        publish(can_select_screen=True, screen_status_unknown=False)
        assert code.hasActiveFocus() and item("sessionVibeCastResolve").isEnabled()
    publish(can_select_screen=False, screen_status_unknown=True)
    QTest.keyClick(window, Qt.Key.Key_9)
    assert code.property("text") == "694321" and code.hasActiveFocus()
    mock_resolve.assert_not_called()
    publish(can_select_screen=True, screen_status_unknown=False)
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.qWait(120)
    assert not code.isVisible() if eager else not isValid(code)
    assert (1 + len(panel.findChildren(QObject)) > 700) if eager else (1 + len(panel.findChildren(QObject)) < 75)
    owner._vibecast.hide.assert_called_once()
    click("sessionToolbarVibeCast")
    code = item("sessionVibeCastCode")
    assert code.property("text") == ""
    status = item("sessionVibeCastStatus")
    code.setProperty("text", "123456")
    click("sessionVibeCastResolve")
    progress = item("sessionVibeCastProgress")
    assert progress.property("running")
    assert code.isVisible() and code.property("text") == "123456" and not code.isEnabled()
    assert not item("sessionVibeCastResolve").isEnabled()
    publish(status="lookup_failed", busy=False)
    assert not progress.isVisible() and not progress.property("running")
    assert code.isEnabled() and not code.property("text")
    assert status.property("text") == backend.t("vibecast_lookup_failed")
    code.setProperty("text", "123457")
    assert status.property("text") == backend.t("vibecast_ready")
    click("sessionVibeCastResolve")
    publish(status="lookup_failed", busy=False)
    assert status.property("text") == backend.t("vibecast_lookup_failed")
    publish(can_select_screen=False, can_enter_code=False, display_active=True, has_share=True)
    assert status.property("text") == backend.t("vibecast_display_active")
    assert item("sessionVibeCastTitle").property("text") == "VibeCast"
    assert not code.isVisible() and code.property("text") == ""
    publish(screen_status_unknown=True, display_active=False, status="active")
    assert status.property("text") == backend.t("vibecast_screen_status_unknown") and not code.isVisible()
    publish(screen_status_unknown=False)
    assert status.property("text") == backend.t("vibecast_screen_unavailable")
    publish(can_select_screen=True, can_enter_code=True, display_active=False, has_share=False, status="ready")
    assert code.isVisible() and not item("sessionVibeCastResolve").isEnabled()
    code.setProperty("text", "234567")
    publish(status="expired")
    assert code.isVisible() and not code.property("text") and not item("sessionVibeCastResolve").isEnabled()
    publish(status="active", has_share=True)
    code.setProperty("text", "234567")
    publish(status="stopped", has_share=False)
    assert code.isVisible() and not code.property("text") and not item("sessionVibeCastResolve").isEnabled()
    approvals = []
    owner._vibecast.action = lambda action, value: approvals.append((action, value)) or True
    publish(status="confirm")
    assert item("sessionVibeCastStartPartyOff").property("checked")
    click("sessionVibeCastApprove")
    assert approvals == [("approve", False)]
    tap("sessionVibeCastStartPartyOn")
    assert item("sessionVibeCastStartPartyOn").property("checked") and len(approvals) == 1
    publish(status="ready")
    publish(status="confirm")
    assert item("sessionVibeCastStartPartyOff").property("checked")
    tap("sessionVibeCastStartPartyOn")
    click("sessionVibeCastApprove")
    assert approvals == [("approve", False), ("approve", True)]
    publish(status="confirm", has_share=True)
    assert status.property("text") == backend.t("vibecast_confirm_existing")
    assert item("sessionVibeCastApprove").property("text") == "Dit scherm toestaan"
    assert visible_item(window.contentItem(), "sessionVibeCastStartPartyOn") is None

    commands = []

    def remote_action(action, value):
        commands.append((action, value))
        publish(busy=True, can_edit_remote=False)
        return True

    owner._vibecast.action = remote_action
    remote = {"party": False, "mode": "flow", "dynamics": 0.4}
    publish(status="active", remote=remote, can_edit_remote=True, has_share=True, share_remaining="00:08")
    assert code.isVisible() and visible_item(window.contentItem(), "sessionVibeCastRemoteOpen") is None
    assert item("sessionVibeCastShareRemaining").isVisible()
    assert item("sessionVibeCastStatus").isVisible()
    form = item("sessionVibeCastFormScroll").property("contentItem")
    stop = item("sessionVibeCastStop")
    mode = item("sessionVibeCastRemoteVibeScape")
    # Sender publication can expose both controls before Qt polishes the
    # newly visible rows. Sample the laid-out form independently of optional screenshots.
    deadline = QDeadlineTimer(1500)
    while True:
        mode_bottom = mode.mapToItem(form, QPointF(0, mode.height())).y()
        stop_top = stop.mapToItem(form, QPointF()).y()
        if mode.height() > 0 and stop.height() > 0 and stop_top > mode_bottom:
            break
        if deadline.hasExpired():
            raise AssertionError((width, "unsettled inline form order", mode_bottom, stop_top))
        QTest.qWait(20)
    assert panel.property("height") <= window.height() - 31
    if directory := os.getenv("DJCONNECT_PI_VIBECAST_INLINE_SNAPSHOTS"):
        assert window.grabWindow().save(str(Path(directory) / f"vibecast-inline-{width}.png"))
    party_off = tap("sessionVibeCastPartyOff")
    assert party_off.property("checked") and not commands
    party = tap("sessionVibeCastPartyOn")
    assert commands[-1] == ("remote_party", True) and not party.property("checked")
    remote["party"] = True
    publish(busy=False, can_edit_remote=True, remote=remote.copy())
    assert party.property("checked") and not party_off.property("checked")
    tap("sessionVibeCastPartyOff")
    assert commands[-1] == ("remote_party", False) and party.property("checked")
    remote["party"] = False
    publish(busy=False, can_edit_remote=True, remote=remote.copy())
    assert not party.property("checked") and party_off.property("checked")
    mode = tap("sessionVibeCastRemoteVibeScape")
    assert commands[-1] == ("remote_mode", "vibescape") and not mode.property("checked")
    remote["mode"] = "vibescape"
    publish(busy=False, can_edit_remote=True, remote=remote.copy())
    assert mode.property("checked")
    slider = tap("sessionVibeCastRemoteDynamics", 0.76)
    action, value = commands[-1]
    assert action == "remote_dynamics" and 0.65 < value < 0.85
    assert abs(slider.property("value") - 0.4) < 0.001
    publish(busy=False, can_edit_remote=True, remote={**remote, "dynamics": value})
    assert abs(slider.property("value") - value) < 0.001
    before_drag = len(commands)
    screen_blanking = QSignalSpy(window.screenBlankedChanged)
    backend.cfg.screen_timeout_seconds = 1
    backend.screenTimeoutChanged.emit()
    assert QMetaObject.invokeMethod(window, "restartIdleTimer")
    QTest.qWait(430)
    start = slider.mapToScene(QPointF(slider.width() * 0.7, slider.height() / 2)).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    assert slider.property("pressed")
    for offset in (0.06, 0.12, 0.18):
        QTest.qWait(260)
        end = start - QPoint(round(slider.width() * offset), 0)
        QTest.mouseMove(window, end)
    assert screen_blanking.count() == 0 and len(commands) == before_drag
    backend.cfg.screen_timeout_seconds = 0
    backend.screenTimeoutChanged.emit()
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
    assert len(commands) == before_drag + 1 and commands[-1][0] == "remote_dynamics"
    publish(busy=False, can_edit_remote=True, remote={**remote, "dynamics": commands[-1][1]})
    stop = item("sessionVibeCastStop")
    assert stop.isEnabled()
    if width == 720:
        form.setProperty("contentY", 0)
        QTest.qWait(120)
        touch = QTest.createTouchDevice()
        start = form.mapToScene(QPointF(8, form.height() * 0.77)).toPoint()
        sequence = QTest.touchEvent(window, touch, False)
        sequence.press(0, start, window).commit()
        for step in range(1, 7):
            sequence.move(0, start + QPoint(0, -30 * step), window).commit()
            QTest.qWait(22)
        sequence.release(0, start + QPoint(0, -180), window).commit()
        QTest.qWait(300)
        assert form.property("contentY") > 40
        form.setProperty("contentY", form.property("contentHeight") - form.height())
        QTest.qWait(120)
        stop_center = stop.mapToItem(form, QPointF(stop.width() / 2, stop.height() / 2))
        assert form.property("atYEnd") and 0 < stop_center.y() < form.height()
    assert visible_item(window.contentItem(), "sessionVibeCastRemoteBack") is None and code.isVisible()
    assert not any(action in ("disconnect", "stop") for action, _ in commands)
    # Existing owner scope loss must close the UI without an additional command.
    command_count = len(commands)
    publish(open=False)
    QTest.qWait(120)
    assert not panel.property("visible") and (eager or not isValid(code))
    assert owner._vibecast.hide.call_count == 2 and len(commands) == command_count
    assert (1 + len(panel.findChildren(QObject)) > 700) if eager else (1 + len(panel.findChildren(QObject)) < 75)
    print(f"{width}: VibeCast {idle_count} idle / {shown_count} shown, geometry {geometry}, "
          f"synchronous first dispatch {input_ms:.1f} ms; code/focus/reopen/scope verified.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
