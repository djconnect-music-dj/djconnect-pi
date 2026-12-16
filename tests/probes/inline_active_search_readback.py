"""Real SessionScreen embeds uncertain Ask DJ recovery next to its original question."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding, SessionError

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
height = 1920 if width == 1200 else 720
folder = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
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
owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
owner._bootstrap_owner = "owner"
owner._bootstrap_private = True
owner._loaded = True
owner._session = {"session_id": "test-flow", "runtime_state": "active"}
owner._caps = {"capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
               "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1}}
engine = QQmlEngine()
window = QQuickWindow()
window.resize(width,height)
component = QQmlComponent(engine, QUrl.fromLocalFile(str(folder / "SessionScreen.qml")))
assert not component.isError(), [error.toString() for error in component.errors()]
screen = component.createWithInitialProperties({"backend":backend,"width":width,"height":height})
assert screen is not None, [error.toString() for error in component.errors()]
screen.setParentItem(window.contentItem())
window.show()


owner._caps["capabilities"]["session_flow_text_search"] = True
owner._caps["contract_versions"]["session_flow_text_search"] = 1
owner._retained_flow = [
    {"session_id":"test-flow","entry_id":f"flow-{i}","kind":"conversation_dj","role":"assistant",
     "text":f"Synthetic original contribution number {i}. " * 12,
     "occurred_at":f"2026-01-02T10:{i:02d}:00Z","retained_until":"2099-01-01T00:00:00Z"}
    for i in range(16)]
owner._notify_flow_rows()
owner.changed.emit()

def item(name):
    def visual(root):
        if root.objectName() == name:
            return root
        return next((match for child in root.childItems() if (match := visual(child))), None)
    return screen.findChild(QObject, name) or visual(screen)

def evaluate(source):
    query = QQmlExpression(engine.rootContext(), screen, source)
    value, _ = query.evaluate()
    assert not query.hasError(), query.error().toString()
    return value

touch_device = QTest.createTouchDevice()


def click(control, touch=False):
    assert control is not None and control.isVisible() and control.isEnabled(), control
    point = control.mapToScene(QPointF(control.width()/2,control.height()/2)).toPoint()
    if touch:
        sequence = QTest.touchEvent(window, touch_device, False)
        sequence.press(0, point, window).commit()
        QTest.qWait(30)
        sequence.release(0, point, window).commit()
    else:
        QTest.mouseClick(window,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,point)
    QTest.qWait(140)

try:
    QTest.qWait(250)
    if not owner._view_active: owner.setViewActive(True)
    host=item("activeSessionInlineSearch")
    assert host is not None and not host.isVisible()
    scroll=item("sessionHistoryScroll")
    flick=scroll.property("contentItem")
    flick.setProperty("contentY",380)
    QTest.qWait(120)
    original=flick.property("contentY")
    assert original > 0
    search_button = item("sessionToolbarSearch")
    if search_button.isVisible():
        click(search_button, touch=True)
    else:
        click(item("sessionToolbarMore"), touch=True)
        click(item("sessionMoreSearch"), touch=True)
    QTest.qWait(120)
    assert host.isVisible() and scroll.isVisible()
    field=item("sessionSearchInput")
    assert field.hasActiveFocus()
    assert scroll.mapToScene(QPointF()).y() <= field.mapToScene(QPointF()).y()
    content_start = scroll.mapToScene(QPointF(0, flick.property("topMargin"))).y()
    assert content_start >= field.mapToScene(QPointF(0, field.height())).y()
    assert host.z() > scroll.z()
    assert not item("sessionSearchPanel").property("visible") and not screen.property("historical")
    keyboard = item("searchTouchKeyboard")
    assert keyboard.isVisible() and keyboard.mapToScene(QPointF()).y() > field.mapToScene(QPointF()).y()
    assert keyboard.mapToScene(QPointF()).y() + keyboard.height() <= height
    held=[]
    backend._session_executor.submit.side_effect=lambda job: held.append(job)
    owner.transport.search=Mock(side_effect=SessionError("offline"))
    for key in (Qt.Key_S, Qt.Key_Y, Qt.Key_N): QTest.keyClick(window,key)
    QTest.qWait(375)
    assert len(held)==1
    held.pop()()
    QTest.qWait(130)
    assert item("sessionSearchErrorMessage").isVisible()
    assert not owner.screenState["connection_offline"] and not owner.screenState["error"]
    assert owner.screenState["session_id"]=="test-flow"
    hit={"session_id":"test-flow","entry_id":"outside-loaded-window","kind":"conversation_dj",
         "summary":"Synthetic result","highlighted_text":"<b>syn</b>thetic result",
         "occurred_at":"2026-01-02T10:03:00Z","retained_until":"2099-01-01T00:00:00Z"}
    # Insert the filtered presentation at the ordinary receiver boundary on retry.
    owner._read_search=Mock(return_value={"session_id":"test-flow","query":"syn","matches":[hit],
                                        "complete":True,"_pages":1})
    click(item("sessionSearchRetry"))
    assert len(held)==1
    held.pop()()
    QTest.qWait(140)
    assert item("sessionSearchRows").property("count")==1
    # The previously visible anchor is now the only result, so the search
    # viewport has no room to preserve its former offset.
    result_view = item("sessionSearchScroll").property("contentItem")
    assert result_view.property("contentHeight") < result_view.height()
    evaluate('searchReturn = {id: "outside-loaded-window", offset: 96, selectedId: "outside-loaded-window"}; true')
    owner.searchUpdated.emit()
    QTest.qWait(170)
    position = result_view.property("contentY")
    origin = result_view.property("originY")
    assert abs(position - origin) <= 1, (width, position, origin)
    assert not scroll.isVisible() and not item("sessionSearchErrorMessage").isVisible()
    assert item("sessionSearchOpenEntry").property("text") == "Selecteer resultaat"
    click(item("sessionSearchOpenEntry"), touch=True)
    assert host.isVisible() and not screen.property("historical") and not held
    click(item("sessionSearchClose"), touch=True)
    QTest.qWait(200)
    assert not host.isVisible() and scroll.isVisible()
    assert abs(flick.property("contentY")-original)<2
    evaluate("showSearch(false);true")
    QTest.qWait(100)
    hit["entry_id"] = "flow-3"
    for key in (Qt.Key_S, Qt.Key_Y, Qt.Key_N): QTest.keyClick(window,key)
    QTest.qWait(370)
    assert len(held)==1
    held.pop()()
    QTest.qWait(140)
    assert item("sessionSearchOpenEntry").property("text") == "Open bijdrage"
    click(item("sessionSearchOpenEntry"), touch=True)
    assert not host.isVisible() and not screen.property("historical") and not held
    evaluate("showSearch(false);true")
    QTest.qWait(100)
    for key in (Qt.Key_L, Qt.Key_A, Qt.Key_T, Qt.Key_E): QTest.keyClick(window,key)
    QTest.qWait(380)
    assert len(held)==1
    click(item("sessionSearchClose"))
    held.pop()()
    QTest.qWait(110)
    assert not host.isVisible() and not owner.screenState["search"]
    owner._caps["capabilities"]["session_flow_text_search"]=False
    owner.changed.emit()
    evaluate("showSearch(false);true")
    QTest.qWait(100)
    assert not host.isVisible()
    print(f"{width}x{height}: inline type/retry/match/close, exact anchor, scope-late read discarded; no live calls")
finally:
    window.hide()
    delete(component)
    delete(screen)
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
