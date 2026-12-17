"""Use the real Flow button to submit an offered track exactly once."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete
from test_session_composer import offer_reply_playback, setup_composer

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding, SessionError

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
outcome = sys.argv[3]
requires_output = outcome == "speaker"
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def find_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if match := find_item(child, name):
            return match
    return None


def visible_items(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        yield parent
    for child in parent.childItems():
        yield from visible_items(child, name)


def assert_row_layout(row, *, title, artist="", icon="play", truncated=False):
    title_item = find_item(row, "sessionReplyPlayTitle")
    artist_item = find_item(row, "sessionReplyPlaySubtitle")
    trailing = find_item(row, "sessionReplyPlayTrailing")
    glyph = find_item(row, "sessionReplyPlayGlyph")
    assert title_item.property("text") == title
    assert glyph.property("iconName") == icon
    assert glyph.mapToItem(row, QPointF()).x() > row.width() / 2
    assert trailing.mapToItem(row, QPointF(trailing.width(), 0)).x() >= row.width() - 16
    for label in (title_item, artist_item) if artist else (title_item,):
        alignment = QQmlExpression(QQmlEngine.contextForObject(label), label, "horizontalAlignment === Text.AlignLeft")
        assert alignment.evaluate() == (True, False)
        assert label.mapToItem(row, QPointF()).x() <= 16
        assert label.mapToItem(row, QPointF(label.width(), 0)).x() + 8 < trailing.mapToItem(row, QPointF()).x()
        if truncated:
            assert label.property("truncated"), (width, label.property("text"), label.width())
    if artist:
        assert artist_item.property("text") == artist


def play_response(binding, session_id, message_id, _result_id, action_id):
    choose_output = requires_output and action_id == "track-1"
    response = {
        "success": True, "owner_profile_id": binding.resolved_profile_id, "client_message_id": message_id,
        "action": "select_output" if choose_output else "play", "selected_action_id": action_id,
        "conversation": {"schema_version": 1, "turn_id": "output-turn", "input_type": "text",
                         "context": {"session_id": session_id}, "entry_ids": []},
    }
    if choose_output:
        output = {"kind": "output", "command": "ask_dj_play_recommendation_on_output",
                  "device_id": "speaker-a", "title": "Speaker A", "result_set_id": "set-2", "action_id": "output-1"}
        response.update(playback_actions=[output], result_set={
            "schema_version": 1, "result_set_id": "set-2", "expires_in": 60, "items": [output],
        })
    return response


def choice_position(choice, scroll):
    center = QPointF(choice.width() / 2, choice.height() / 2)
    point = choice.mapToItem(scroll, center)
    inset = choice.height() / 2
    if not inset <= point.y() <= scroll.height() - inset:
        desired = scroll.property("contentY") + point.y() - scroll.height() / 2
        origin = scroll.property("originY")
        extent = max(0, scroll.property("contentHeight") - scroll.height())
        scroll.setProperty("contentY", min(origin + extent, max(origin, desired)))
        QTest.qWait(120)
        point = choice.mapToItem(scroll, center)
    assert inset <= point.y() <= scroll.height() - inset, (width, point, scroll.height())
    return choice.mapToScene(center).toPoint()


try:
    QTest.qWait(260)
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._running = False
    owner._running_action = ""
    owner._background_refresh = False
    owner.transport.active = Mock()
    setup_composer(owner)
    owner._loaded = True
    owner.changed.emit()
    QTest.qWait(120)
    backend.jobs = []
    backend._question_executor.submit = backend.jobs.append
    translate = backend.tr_key
    show_toast = backend.showToastForContext
    long_title = "An exceptionally long track title from the offered catalogue " * 4
    long_artist = "An exceptionally long artist list from the offered catalogue " * 4
    entry = offer_reply_playback(owner, backend, catalogue=True, extra_choices=({
        "kind": "track", "result_set_id": "set-1", "action_id": "track-2",
        "title": long_title, "artist": long_artist,
    },))
    backend.tr_key = translate
    backend.showToastForContext = show_toast
    assert owner.screenState["reply_playback"]["entry_id"] == entry["entry_id"]
    owner.transport.play_reply_choice.side_effect = SessionError("uncertain") if outcome == "uncertain" else play_response
    backend._session_executor.submit.reset_mock()
    QTest.qWait(170)
    choice, second = visible_items(window.contentItem(), "sessionReplyPlayChoice")
    assert_row_layout(choice, title="Offered track", artist="Pearl Jam")
    assert_row_layout(second, title=long_title.strip(), artist=long_artist.strip(), truncated=True)
    owner._set_running(98, "refresh")
    owner.changed.emit()
    assert not choice.isEnabled()
    owner._set_running(99, "refresh", background=True)
    owner.changed.emit()
    QTest.qWait(230)

    assert choice is not None and choice.isEnabled(), (
        width, choice is None, owner.screenState["reply_playback"], owner.screenState["question_status"],
        owner.screenState["error"], len(owner.flowRows), owner.busy, owner.questionBusy, owner.refreshing,
        bool(owner._reply_playback), bool(owner._retained_conversation_scope()), bool(owner._flow_window),
        owner._question_receipt.get("confirmed"), [row.get("origin_message_id") for row in owner._retained_flow],
    )
    assert "Offered track" in choice.property("text")
    assert owner.refreshing and not owner.busy
    view = find_item(window.contentItem(), "sessionHistoryScroll")
    scroll = view.property("contentItem")
    position = choice_position(choice, scroll)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position)
    assert owner.screenState["reply_playback"]["entry_id"] == entry["entry_id"]
    assert owner.screenState["reply_playback"]["sending"] == "track-1"
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position)
    assert not choice.isEnabled() and not second.isEnabled()
    busy = find_item(choice, "buttonBusyIndicator")
    trailing = find_item(choice, "sessionReplyPlayTrailing")
    assert busy is not None and busy.parentItem().parentItem() == trailing
    worker_calls = backend._session_executor.submit.call_args_list
    assert len(worker_calls) == 1
    worker_calls[0].args[0]()
    owner.transport.play_reply_choice.assert_called_once()
    _, session_id, message_id, result_id, action_id = owner.transport.play_reply_choice.call_args.args
    assert (session_id, result_id, action_id) == ("s1", "set-1", "track-1")
    assert message_id.startswith("pi-play-")
    if requires_output:
        QTest.qWait(150)
        assert owner.screenState["reply_playback"]["output"] and owner.transport.play_reply_choice.call_count == 1
        speaker = find_item(window.contentItem(), "sessionReplyPlayChoice")
        assert speaker is not None and speaker.isEnabled() and speaker.property("text") == "Speaker A"
        assert_row_layout(speaker, title="Speaker A", icon="speaker")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, choice_position(speaker, scroll))
        assert owner.screenState["reply_playback"]["sending"] == "output-1"
        worker_calls = backend._session_executor.submit.call_args_list
        assert len(worker_calls) == 2
        worker_calls[1].args[0]()
        assert owner.transport.play_reply_choice.call_count == 2
        assert owner.transport.play_reply_choice.call_args.args[-2:] == ("set-2", "output-1")
    assert not owner.screenState["reply_playback"]
    if outcome == "direct":
        assert backend.toastText == backend.tr_key("session_playback_sent")
        assert find_item(window.contentItem(), "sessionReplyPlayChoice") is None
        owner.transport.play_reply_choice.assert_called_once()
    if outcome == "uncertain":
        content = window.contentItem()
        assert find_item(content, "askDjHelpAccuracyNotice") is None
        composer = find_item(content, "openSessionComposer")
        assert composer is not None and QMetaObject.invokeMethod(composer, "click")
        QTest.qWait(180)
        toggle = find_item(content, "sessionAskDjHelpToggle")
        assert toggle is not None and QMetaObject.invokeMethod(toggle, "click")
        QTest.qWait(70)
        assert find_item(content, "askDjHelpAccuracyNotice") is None
        more = find_item(content, "askDjHelpMoreExamples")
        assert more is not None and QMetaObject.invokeMethod(more, "click")
        QTest.qWait(70)
        notice = find_item(content, "askDjHelpAccuracyNotice")
        assert notice is not None and notice.property("text") == backend.tr_key("ask_dj_accuracy_notice")
        assert QMetaObject.invokeMethod(toggle, "click")
        QTest.qWait(70)
        assert find_item(content, "sessionAskDjHelpPanel") is None
        assert QMetaObject.invokeMethod(toggle, "click")
        QTest.qWait(70)
        assert find_item(content, "sessionAskDjHelpPanel") is not None
        assert find_item(content, "askDjHelpAccuracyNotice") is None
        assert find_item(content, "askDjHelpMoreExamples") is not None
finally:
    window.close()
    delete(engine)
    backend.shutdown()
    delete(backend)
