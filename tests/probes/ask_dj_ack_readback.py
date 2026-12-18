"""Real Qt Ask DJ receipt expires without modifying submission or recovery state."""

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAccessible, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionError

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", paired=True, device_token="fixture", ha_url="http://127.0.0.1:1",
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
session_only = "--session" in sys.argv
owner = backend.djSession
if session_only:
    backend.enterDemoMode()
    owner._demo_action("start", "chill")

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session" if session_only else "askdj")
window.requestActivate()


def visible_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        match = visible_item(child, name)
        if match is not None:
            return match
    return None

ACK = "session_question_accepted"
UNCERTAIN = "session_question_uncertain"


def status():
    name = "sessionComposerStatus" if session_only else "askDjDeliveryStatus"
    item = visible_item(window.contentItem(), name)
    return item.property("text") if item is not None else ""


def visible_names(node):
    yield node.text(QAccessible.Text.Name)
    for index in range(node.childCount()):
        child = node.child(index)
        if child and child.isValid() and not child.state().invisible:
            yield from visible_names(child)


try:
    QTest.qWait(220)
    if session_only:
        def update(value):
            owner._question_status = value
            owner.changed.emit()
            QTest.qWait(80)

        dock = visible_item(window.contentItem(), "sessionComposerDock")
        assert dock and status() == ""
        height = dock.height()
        owner._question_receipt = {"session_id": owner._session["session_id"], "client_message_id": "first"}
        update("accepted")
        assert status() == "Vraag verstuurd" and dock.height() > height
        QTest.qWait(1400)
        owner.changed.emit()  # A passive read repeats the exact receipt.
        QTest.qWait(1300)
        assert not status(), "Session composer receipt outlived its short display window"
        assert owner.screenState["question_status"] == "accepted"
        assert owner._question_receipt["client_message_id"] == "first"
        assert dock.height() == height

        window.setProperty("activeScreen", "more")
        QTest.qWait(180)
        window.setProperty("activeScreen", "session")
        QTest.qWait(220)
        assert status() != "Vraag verstuurd", "Reopening Session revived an old receipt"

        update("sending")
        owner._question_receipt["client_message_id"] = "second"
        update("accepted")
        assert status() == "Vraag verstuurd"
        update("uncertain")
        QTest.qWait(2700)
        assert "niet bevestigd" in status()
        assert owner.screenState["question_status"] == "uncertain"
        backend._question_executor.submit.assert_not_called()
        print(f"{width}: Session ACK expiry, no replay, next receipt and persistent recovery verified.")
        sys.exit(0)
    request = backend._ask_dj_context_request = object()
    ticket = backend._private_read_context()
    backend._apply_ask_dj_context_rows(ticket, request, ("", [], ""))
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)
    transport = backend.djSession.transport
    transport.private_scope_owner = Mock(return_value="fixture")
    transport.standalone_question = Mock(side_effect=SessionError("uncertain"))
    transport.standalone_history = Mock()
    content = window.contentItem()

    def current_names():
        return set(visible_names(QAccessible.queryAccessibleInterface(window)))

    backend._apply_ask_dj_delivery(ticket, ACK, "receipt-one")
    QTest.qWait(150)
    assert status() == "Vraag verstuurd" and status() in current_names()
    QTest.qWait(1500)
    backend._apply_ask_dj_delivery(ticket, ACK, "receipt-one")
    QTest.qWait(1350)
    assert status() == "", "accepted status outlived its short display window"
    assert backend._ask_dj_delivery_message_id == "receipt-one", "timeout must not clear the request anchor"
    backend._question_executor.submit.assert_not_called()

    backend._apply_ask_dj_delivery(ticket, ACK, "receipt-two")
    QTest.qWait(60)
    assert status() == "Vraag verstuurd"
    assert visible_item(content, "askDjDeliveryRefresh") is None
    backend._apply_ask_dj_data({"success": True, "history_scope": "profile", "owner_profile_id": "fixture",
        "messages": [{"id": "unrelated-reply", "role": "assistant", "client_message_id": "other", "text": "Ander antwoord."}]})
    QTest.qWait(60)
    assert status() == "Vraag verstuurd"
    backend._apply_ask_dj_data({"success": True, "history_scope": "profile", "owner_profile_id": "fixture",
        "messages": [{"id": "answer", "role": "assistant", "client_message_id": "receipt-two", "text": "Het antwoord."}]})
    QTest.qWait(90)
    assert status() == ""
    backend._apply_ask_dj_delivery(ticket, ACK, "receipt-two")
    QTest.qWait(50)
    assert status() == ""

    assert "Het antwoord." in current_names() and "Vraag verstuurd" not in current_names()
    window.hide()
    QTest.qWait(100)
    window.show()
    window.requestActivate()
    QTest.qWait(150)
    assert window.isActive() and "Het antwoord." in current_names() and not status()
    if backend.askDjDestinationLoading:
        # A platform activation can schedule a fresh history and destination
        # read. Complete both mocked callbacks before starting the next turn.
        assert not backend.sendAskDjQuestion("Een nieuwe vraag")
        current_request = backend._ask_dj_context_request
        assert current_request is not None and current_request is not request
        backend._apply_ask_dj_context_rows(ticket, current_request, ("", [], ""))
        backend._ask_dj_history_loading = False
        backend._set_ask_dj_busy(False)
    backend._apply_ask_dj_delivery(ticket, ACK, "older-receipt")
    assert backend.sendAskDjQuestion("Een nieuwe vraag")
    window.setProperty("askDjPendingQuestion", "Een nieuwe vraag")
    QTest.qWait(150)
    assert backend.askDjBusy and status() == ""
    QTest.qWait(2550)
    assert backend.askDjBusy and window.property("askDjPendingQuestion") == "Een nieuwe vraag"
    backend._question_executor.submit.assert_called_once()
    backend._question_executor.submit.call_args.args[0]()
    transport.standalone_question.assert_called_once()
    assert backend.askDjDeliveryKey == UNCERTAIN and backend.askDjUnconfirmedQuestion == "Een nieuwe vraag"
    QTest.qWait(2700)
    assert backend.askDjDeliveryKey == UNCERTAIN and "niet bevestigd" in status()
    assert visible_item(content, "askDjDeliveryRefresh").isEnabled()
    backend._question_executor.submit.assert_called_once()
    transport.standalone_history.assert_not_called()
    fixture = Path(__file__).resolve().parents[1] / "fixtures/djconnect_contracts/ask_dj.recently_played_history.json"
    recent = json.loads(fixture.read_text())
    recent.update(id="recent", role="assistant")
    backend._apply_ask_dj_data({"success": True, "history_scope": "profile",
                                "owner_profile_id": "fixture", "messages": [recent]})
    QTest.qWait(120)
    assert "Bella · Finnebassen · 11:50" in current_names()
    assert visible_item(content, "askDjInlineMediaAction") is None
    fallback = visible_item(content, "askDjItemArtworkFallback")
    assert fallback is not None
    artwork = next(item for item in fallback.parentItem().childItems() if item.objectName() == "askDjItemArtwork")
    assert artwork.property("source").toString() == "http://127.0.0.1:1/api/djconnect/v1/image_proxy/example"

    messages = [{"id": str(index), "role": "assistant", "text": f"Antwoord {index}. " * 12}
                for index in range(40)]
    backend._apply_ask_dj_data({"success": True, "history_scope": "profile",
                                "owner_profile_id": "fixture", "messages": messages})
    QTest.qWait(250)
    view = visible_item(content, "askDjMessagesView")
    assert view.property("count") >= len(messages)
    view.setProperty("contentY", view.property("originY") + 1200)
    QTest.qWait(120)
    jump = visible_item(content, "askDjJumpTop")
    point = jump.mapToScene(jump.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(120)
    assert abs(view.property("contentY") - (view.property("originY") - view.property("topMargin"))) <= 2
    assert visible_item(content, "askDjJumpTop") is None
    print(f"{width}: bounded ACK; matching reply, held request, and persistent uncertain recovery all verified.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
