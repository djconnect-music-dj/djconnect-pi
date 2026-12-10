"""Actual Ask DJ generic exploration is context-only, with one row gesture owner."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QDeadlineTimer, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", paired=True, device_token="fixture", ha_url="https://fixture.invalid",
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



def locate(name):
    deadline = QDeadlineTimer(1700)
    while not deadline.hasExpired():
        item = visible_item(window.contentItem(), name)
        if item is not None:
            return item
        QTest.qWait(30)
    raise AssertionError(f"Missing {name} at {width}")


try:
    QTest.qWait(200)
    request = backend._ask_dj_context_request = object()
    ticket = backend._private_read_context()
    backend._apply_ask_dj_context_rows(ticket, request, ("", [], ""))
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)
    def followup(label, prompt):
        return {"kind": "control", "command": "ask_dj_message", "text": prompt,
                "value": {"text": prompt}, "title": label}

    backend._apply_ask_dj_data({
        "success": True, "history_scope": "profile", "owner_profile_id": "fixture",
        "messages": [{"id": "reply", "role": "assistant", "text": "Een bestaand antwoord.",
                      "playback_actions": [followup("Vertel meer", "Exacte vervolgvraag."),
                                           followup("Meer van deze artiest", "Andere vervolgvraag.")]}],
    })
    body = locate("askDjMessageBody")
    QTest.qWait(220)
    content = window.contentItem()
    assert visible_item(content, "askDjTellMore") is None
    named = locate("askDjFollowupAction")
    assert named.property("text") == "Meer van deze artiest"
    point = body.mapToScene(QPointF(body.width() / 2, body.height() / 2)).toPoint()
    if width == 1200:
        body.forceActiveFocus()
        QTest.keyClick(window, Qt.Key.Key_Menu)
    else:
        view = locate("askDjMessagesView")
        view_local = body.mapToItem(view, QPointF(body.width() / 2, body.height() / 2))
        assert 0 < view_local.y() < view.height()
        QTest.touchEvent(window, touch).press(0, point, window).commit()
        try:
            option = locate("sessionFlowContext-followup-0")
            assert option.property("text") == "Vertel meer"
        finally:
            QTest.touchEvent(window, touch).release(0, point, window).commit()
    option = locate("sessionFlowContext-followup-0")
    assert option.property("text") == "Vertel meer"
    assert visible_item(content, "sessionFlowContext-followup-1") is None
    backend._question_executor.submit.reset_mock()
    click(option)
    QTest.qWait(120)
    assert backend.askDjBusy
    backend._question_executor.submit.assert_called_once()
    assert window.property("askDjPendingQuestion") == "Exacte vervolgvraag."
    print(f"{width}: a real context gesture selected only the exact hidden generic action.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
