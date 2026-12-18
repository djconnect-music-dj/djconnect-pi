"""Exercise Ask DJ exchange deletion through a real swipe and confirmation."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QDeadlineTimer, QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete
from test_session_content_delete import CAPS, preview
from test_session_history_delete import NOW, OP

from djconnect_pi import session_content_delete
from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionError

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    active_profile_id="fixture", explicit_profile_id="fixture", active_profile_type="personal",
    active_profile_privacy_mode="private", screen_timeout_seconds=30,
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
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
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "askdj")
window.requestActivate()
touch = QTest.createTouchDevice()


def visible_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        match = visible_item(child, name)
        if match is not None:
            return match
    return None





def click(item):
    assert item is not None and item.isVisible() and item.isEnabled()
    position = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, position)


def open_deletion(content):
    body = visible_item(content, "askDjMessageBody")
    assert body is not None
    start = body.mapToScene(QPointF(body.width() / 2, body.height() / 2)).toPoint()
    QTest.mouseMove(window, start)
    QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for step in range(1, 7):
        QTest.mouseMove(window, start + QPoint(-17 * step, 0), 30)
    QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(-102, 0))
    QTest.qWait(90)
    click(visible_item(content, "askDjDeleteMessage"))
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(130)


def open_message_menu(content, *, right_click=False):
    # A cached delegate can be visible while the fading launch overlay still
    # consumes input. Require both the native pointer surface and the viewport.
    deadline = QDeadlineTimer(1500)
    previous = None
    while not deadline.hasExpired():
        if not window.isActive() or visible_item(content, "launchSplash") is not None:
            previous = None
            QTest.qWait(30)
            continue
        body = visible_item(content, "askDjMessageBody")
        view = visible_item(content, "askDjMessagesView")
        if body is not None and view is not None and not view.property("moving"):
            local = body.mapToItem(view, QPointF(body.width() / 2, body.height() / 2))
            if 0 < local.x() < view.width() and 0 < local.y() < view.height():
                hold = view.mapToScene(local).toPoint()
                if previous == hold:
                    break
                previous = hold
            else:
                previous = None
        else:
            previous = None
        QTest.qWait(30)
    else:
        raise AssertionError(f"Ask DJ message did not settle inside the {width}px viewport")
    if right_click:
        QTest.mouseClick(window, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, hold)
    else:
        screen_geometry = window.screen().geometry()
        global_hold = window.mapToGlobal(hold)
        assert screen_geometry.contains(global_hold), (width, global_hold, screen_geometry)
        QTest.touchEvent(window, touch).press(0, hold, window).commit()
        try:
            # The physical gesture still has to open the menu before release.
            # Use Qt's actual long-press interval plus bounded event-loop budget.
            hold_interval = app.styleHints().mousePressAndHoldInterval()
            deadline = QDeadlineTimer(max(3000, 3 * hold_interval))
            while visible_item(content, "sessionFlowContext-draft") is None and not deadline.hasExpired():
                QTest.qWait(25)
            assert visible_item(content, "sessionFlowContext-draft") is not None, (width, hold, hold_interval)
        finally:
            QTest.touchEvent(window, touch).release(0, hold, window).commit()
    QTest.qWait(100)


def swipe_back_from_edge():
    QTest.touchEvent(window, touch).press(0, QPoint(6, 220), window).commit()
    QTest.touchEvent(window, touch).move(0, QPoint(65, 220), window).commit()
    QTest.touchEvent(window, touch).move(0, QPoint(112, 220), window).commit()
    QTest.touchEvent(window, touch).release(0, QPoint(132, 220), window).commit()
    QTest.qWait(150)


try:
    QTest.qWait(240)
    owner = backend.djSession
    request = backend._ask_dj_context_request = object()
    ticket = backend._private_read_context()
    backend._apply_ask_dj_context_rows(ticket, request, ("", [], ""))
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)
    backend._apply_ask_dj_delete_capabilities(ticket, request, CAPS)
    owner._clock.now = Mock(return_value=NOW)
    owner._session = {"session_id": "unrelated-active-session"}
    session_content_delete.operation_id = lambda: OP
    transport = owner.transport
    transport.capabilities = Mock(return_value=CAPS)
    target = {"kind": "message", "session_id": "", "target_id": "question"}
    transport.prepare_content_delete = Mock(return_value=preview(
        transport.binding(), target=target, unit={"kind": "exchange", "session_id": "", "target_id": "original"},
        affected_entries=[], removed_message_ids=["question"], unavailable_message_ids=[],
    ))
    transport.delete_content = Mock()
    backend._apply_ask_dj_data({
        "success": True, "history_scope": "profile", "owner_profile_id": "fixture",
        "messages": [{"id": "question", "role": "user", "text": "Een eerdere vraag", "session_turn": {"context": {}}}],
    })
    QTest.qWait(170)
    content = window.contentItem()
    assert owner.screenState["content_delete"]["available"]

    backend._apply_ask_dj_delete_capabilities(ticket, request, {})
    QTest.qWait(120)
    assert not owner.screenState["content_delete"]["available"]
    open_message_menu(content)
    assert visible_item(content, "sessionFlowContext-feedback") is None
    click(visible_item(content, "sessionFlowContext-draft"))
    QTest.qWait(130)
    assert window.property("askDjDraft") == "Een eerdere vraag"
    transport.prepare_content_delete.assert_not_called()
    visible_item(content, "askDjPanel").setProperty("chatKeyboardOpen", False)
    window.setProperty("askDjDraft", "")
    backend._apply_ask_dj_delete_capabilities(ticket, request, CAPS)
    QTest.qWait(150)

    open_deletion(content)
    assert visible_item(content, "sessionContentDeleteConfirm") is not None
    transport.delete_content.assert_not_called()
    click(visible_item(content, "sessionContentDeleteClose"))
    QTest.qWait(150)
    assert owner.screenState["content_delete"]["lease"] == 0
    assert [row["id"] for row in backend.askDjMessages] == ["question"]

    open_deletion(content)
    transport.prepare_content_delete.assert_called_with(transport.binding(), target)
    assert transport.prepare_content_delete.call_count == 2
    transport.delete_content.assert_not_called()
    transport.delete_content.side_effect = SessionError("uncertain")
    def completed_after_history_reopened(*_args):
        backend._ask_dj_context_request = object()
        return "completed"

    transport.content_delete_status = Mock(side_effect=completed_after_history_reopened)
    click(visible_item(content, "sessionContentDeleteConfirm"))
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(140)
    transport.delete_content.assert_called_once()
    assert [row["id"] for row in backend.askDjMessages] == ["question"]
    click(visible_item(content, "sessionContentDeleteClose"))
    QTest.qWait(150)
    status_check = visible_item(content, "askDjContentDeleteStatus")
    assert status_check is not None and status_check.isEnabled()
    status_text = visible_item(content, "askDjContentDeleteNotice")
    assert status_text.property("text") == backend.tr_key("session_content_delete_uncertain")
    backend._apply_ask_dj_delivery(ticket, "session_question_uncertain", "status-blocker", ("Even wachten", ""))
    QTest.qWait(140)
    assert not status_check.isEnabled()
    transport.content_delete_status.assert_not_called()
    backend._apply_ask_dj_delivery(ticket, "")
    QTest.qWait(140)
    click(status_check)
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(140)
    transport.content_delete_status.assert_called_once()
    assert [row["id"] for row in backend.askDjMessages] == ["question"]
    assert owner.screenState["content_delete"]["status"] == "readback"
    click(visible_item(content, "sessionContentDeleteClose"))
    QTest.qWait(150)
    assert status_text.property("text") == backend.tr_key("session_content_delete_readback")
    click(status_check)
    QTest.qWait(140)
    transport.content_delete_status.assert_called_once()
    assert not backend.askDjMessages
    assert owner.screenState["content_delete"]["status"] == "deleted"

    click(visible_item(content, "sessionContentDeleteClose"))
    transport.delete_content.side_effect = None
    transport.private_scope_owner = Mock(return_value="fixture")
    transport.standalone_question = Mock(side_effect=SessionError("uncertain"))
    window.setProperty("askDjDraft", "Onbevestigde vraag")
    QTest.qWait(120)
    click(visible_item(content, "askDjSend"))
    backend._question_executor.submit.call_args.args[0]()
    QTest.qWait(130)
    reason = visible_item(content, "askDjDeleteBlockedReason")
    assert reason is not None and reason.property("text") == backend.tr_key("session_content_delete_blocked_request")
    request_id = transport.standalone_question.call_args.args[2]
    request_target = {"kind": "request", "session_id": "", "target_id": request_id}
    transport.prepare_content_delete.return_value = preview(
        transport.binding(), target=request_target, unit={"kind": "attempt", "session_id": "", "target_id": "fenced"},
        affected_entries=[], removed_message_ids=[], unavailable_message_ids=[],
    )
    click(visible_item(content, "askDjDeleteUnconfirmedQuestion"))
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(130)
    transport.prepare_content_delete.assert_called_with(transport.binding(), request_target)
    transport.delete_content.assert_called_once()
    click(visible_item(content, "sessionContentDeleteConfirm"))
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(140)
    assert transport.delete_content.call_count == 2
    transport.standalone_question.assert_called_once()
    assert not backend.askDjUnconfirmedDeleteTarget
    assert owner.screenState["content_delete"]["status"] == "deleted"

    click(visible_item(content, "sessionContentDeleteClose"))
    backend._apply_ask_dj_data({
        "success": True, "history_scope": "profile", "owner_profile_id": "fixture",
        "messages": [{"id": "answer", "role": "assistant", "text": "Een antwoord voor feedback",
                      "session_turn": {"context": {}}}],
    })
    QTest.qWait(170)
    feedback_loader = window.findChild(QObject, "askDjFeedbackLoader")
    assert feedback_loader is not None
    assert (feedback_loader.property("item") is not None) == (width == 1200)
    open_message_menu(content, right_click=True)
    click(visible_item(content, "sessionFlowContext-feedback"))
    QTest.qWait(150)
    assert visible_item(content, "askDjFeedbackAnswer").property("text") == "Een antwoord voor feedback"
    swipe_back_from_edge()
    assert window.property("activeScreen") == "askdj"
    close_feedback = visible_item(content, "askDjFeedbackClose")
    if close_feedback is not None:
        click(close_feedback)
        QTest.qWait(150)
    assert not feedback_loader.property("popupVisible")
    assert (feedback_loader.property("item") is not None) == (width == 1200)
    open_message_menu(content, right_click=True)
    click(visible_item(content, "sessionFlowContext-feedback"))
    QTest.qWait(150)
    assert feedback_loader.property("popupVisible")
    backend._set_backend_available(False)
    QTest.qWait(150)
    assert not feedback_loader.property("popupVisible")
    assert (feedback_loader.property("item") is not None) == (width == 1200)
    swipe_back_from_edge()
    assert window.property("activeScreen") == "more"
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
