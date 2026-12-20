"""Exercise Ask DJ recovery after reconnection and screen wake in the real Pi shell."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPointF, QTimer
from PySide6.QtGui import QFontMetricsF, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend, parse_ask_dj_messages
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    active_profile_id="fixture", screen_timeout_seconds=30,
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


def visible_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        match = visible_item(child, name)
        if match is not None:
            return match
    return None


try:
    QTest.qWait(250)
    assert window.isActive() and not window.property("screenBlanked")
    poll_timer = window.findChild(QObject, "askDjPollTimer")
    assert poll_timer is not None and poll_timer.property("running")
    editor = visible_item(window.contentItem(), "askDjChatInput")
    assert editor is not None
    placeholder_width = QFontMetricsF(editor.property("font")).horizontalAdvance(editor.property("placeholderText"))
    idle_width = editor.width()
    assert 0 < placeholder_width <= idle_width < placeholder_width + 48
    window.setProperty("askDjDraft", "Vraag in voorbereiding")
    bar = visible_item(window.contentItem(), "askDjChatBar")
    assert bar is not None
    for _ in range(30):
        if bar.property("expansion") == 1 and editor.width() > idle_width:
            break
        QTest.qWait(50)
    assert visible_item(window.contentItem(), "askDjChatInput") is editor
    assert bar.property("expansion") == 1 and editor.width() > idle_width
    backend.setReduceMotion(True)
    window.setProperty("askDjDraft", "")
    assert bar.property("expansion") == 0
    window.setProperty("askDjDraft", "Vraag in voorbereiding")
    assert bar.property("expansion") == 1
    backend.setReduceMotion(False)

    backend._set_ask_dj_busy(True)
    backend._set_backend_available(False)
    backend._set_backend_available(True)
    QTest.qWait(80)
    assert not backend._ask_dj_history_loading

    backend._set_ask_dj_busy(False)
    QTest.qWait(100)
    assert backend._ask_dj_history_loading and backend.askDjDestinationLoading
    assert window.property("askDjDraft") == "Vraag in voorbereiding"
    backend._question_executor.submit.assert_not_called()

    queued_reads = backend._executor.submit.call_count
    backend._apply_ask_dj_context_rows(
        backend._private_read_context(), backend._ask_dj_context_request, ("session", [], ""),
    )
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)
    QTest.qWait(100)
    assert backend._executor.submit.call_count == queued_reads

    previous_request = backend._ask_dj_context_request
    window.setProperty("screenBlanked", True)
    QTest.qWait(100)
    assert not poll_timer.property("running")
    assert backend._ask_dj_context_request is None
    assert not backend._ask_dj_history_loading
    window.setProperty("screenBlanked", False)
    QTest.qWait(100)
    assert poll_timer.property("running")
    assert backend._ask_dj_history_loading and backend.askDjDestinationLoading
    assert backend._ask_dj_context_request is not previous_request
    backend._apply_ask_dj_context_rows(
        backend._private_read_context(), previous_request, ("stale-session", [], ""),
    )
    assert backend.askDjDestinationLoading
    assert window.property("askDjDraft") == "Vraag in voorbereiding"
    backend._question_executor.submit.assert_not_called()
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)
    backend.askDjChanged.emit()
    QTest.qWait(120)
    assert visible_item(window.contentItem(), "askDjIntroduction") is not None

    for row, expected in (
        ({"role": "assistant", "is_generated_text": True, "text_source": "generated"}, True),
        ({"role": "assistant", "is_generated_text": True, "text_source": "fallback"}, False),
        ({"role": "assistant", "is_generated_text": "true", "text_source": "generated"}, False),
        ({"role": "assistant", "message_kind": "status", "is_generated_text": True}, False),
        ({"role": "user", "is_generated_text": True}, False),
    ):
        backend._ask_dj_messages = parse_ask_dj_messages({"messages": [dict(row, id="answer", text="Example message")]})
        backend.askDjChanged.emit()
        QTest.qWait(120)
        body = visible_item(window.contentItem(), "askDjMessageBody")
        assert body is not None and body.property("text") == "Example message"
        assert visible_item(window.contentItem(), "askDjIntroduction") is None
        icon = visible_item(window.contentItem(), "askDjGeneratedTextIcon")
        assert (icon is not None) == expected, row

    content = window.contentItem()
    played_at = "2026-12-17T05:21:00Z"
    backend._ask_dj_messages = parse_ask_dj_messages({"messages": [{
        "id": "recent", "role": "assistant", "text": "Recently played",
        "intent": {"intent": "recently_played_history", "action": "recently_played", "item_type": "albums"},
        "items": [{"kind": "album", "title": "Fixture Album", "subtitle": "Fixture Artist", "played_at": played_at}],
    }]})
    backend.askDjChanged.emit()
    QTest.qWait(170)
    timestamp = visible_item(content, "askDjItemPlayedAt")
    assert timestamp and timestamp.property("text") == played_at and not timestamp.property("truncated")
    assert visible_item(content, "askDjInlineMediaAction") is None
    clear_loader = window.findChild(QObject, "askDjClearConfirmLoader")
    assert clear_loader is not None
    assert (clear_loader.property("item") is not None) == (width == 1200)
    clear_button = visible_item(content, "askDjClearButton")
    assert clear_button is not None and QMetaObject.invokeMethod(clear_button, "click")
    QTest.qWait(120)
    cancel_clear = visible_item(content, "askDjClearCancel")
    assert cancel_clear is not None and QMetaObject.invokeMethod(cancel_clear, "click")
    QTest.qWait(100)
    assert not window.property("askDjClearConfirmOpen") and backend.askDjMessages
    assert (clear_loader.property("item") is not None) == (width == 1200)
    assert QMetaObject.invokeMethod(clear_button, "click")
    QTest.qWait(120)
    assert window.property("askDjClearConfirmOpen")
    backend._music_dna_context_revision += 1
    backend.musicDnaChanged.emit()
    QTest.qWait(100)
    assert not window.property("askDjClearConfirmOpen") and backend.askDjMessages
    assert (clear_loader.property("item") is not None) == (width == 1200)

    assert visible_item(content, "askDjHelpAccuracyNotice") is None
    help_toggle = visible_item(content, "askDjHelpToggle")
    assert help_toggle is not None and QMetaObject.invokeMethod(help_toggle, "click")
    QTest.qWait(120)
    assert visible_item(content, "askDjHelpAccuracyNotice") is None
    assert visible_item(content, "askDjHelpExampleInstructions") is None
    more = visible_item(content, "askDjHelpMoreExamples")
    assert more is not None and QMetaObject.invokeMethod(more, "click")
    QTest.qWait(80)
    notice = visible_item(content, "askDjHelpAccuracyNotice")
    assert notice is not None and notice.property("text") == backend.tr_key("ask_dj_accuracy_notice")
    instructions = visible_item(content, "askDjHelpExampleInstructions")
    assert instructions is not None and instructions.property("text") == backend.tr_key("ask_dj_example_instructions")
    prompt = ("Wat kun je vertellen over de achtergrond van dit nummer en over de verschillende uitvoeringen? " * 3).strip()
    request = backend._ask_dj_help_request
    assert request is not None
    backend._apply_ask_dj_help(request, ([{"title": "Voorbeelden", "examples": [{
        "id": "long-example", "text": prompt, "available": False, "placeholder": False,
    }]}], []), None)
    QTest.qWait(170)
    example = visible_item(content, "askDjHelpExample")
    assert example is not None and not example.isEnabled()
    label = next(child for child in example.property("contentItem").childItems() if child.property("text") == example.property("text"))
    label_top = label.mapToItem(example, QPointF()).y()
    assert 0 <= label_top and label_top + label.property("contentHeight") <= example.height() + 1
    assert QMetaObject.invokeMethod(help_toggle, "click")
    QTest.qWait(80)
    assert visible_item(content, "askDjHelpPanel") is None
    assert backend._ask_dj_help_request is None
    assert QMetaObject.invokeMethod(help_toggle, "click")
    QTest.qWait(120)
    assert visible_item(content, "askDjHelpMoreExamples") is not None
    assert backend._ask_dj_help_request is not None

    backend._set_backend_available(False)
    window.setProperty("activeScreen", "session")
    QTest.qWait(100)
    backend._set_backend_available(True)
    QTest.qWait(100)
    assert not poll_timer.property("running")
    assert not backend._ask_dj_history_loading
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
