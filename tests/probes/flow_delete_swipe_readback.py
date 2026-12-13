"""Exercise the production swipe handler with synthetic touch points."""
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import isValid

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
engine = QQmlApplicationEngine()
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
engine.loadData(
    f"""import QtQuick
Window {{
    id: window
    visible: true
    width: {int(sys.argv[1])}; height: 360
    property string capturedDraft: ""
    property string capturedFeedback: ""
    GlassCard {{
        id: contribution
        objectName: "contribution"
        x: 20; y: 20; width: parent.width - 40; height: 240
        trailingRevealWidth: action.revealWidth
        SessionFlowDelete {{
            id: action
            objectName: "deleteAction"
            card: contribution
            allowed: true
            actionLabel: "Delete contribution"
            scope: "session|original-contribution"
        }}
    }}
    SessionRetainedEntry {{
        objectName: "conversation"
        visible: false
        x: 20; y: 20; width: parent.width - 40
        entry: ({{kind: "conversation_dj", role: "assistant", input_type: "text",
            session_id: "session", entry_id: "answer", turn_id: "turn", text: "An earlier reply"}})
        translate: key => key
        flowDeletionScope: "session|answer"
        copyScope: flowDeletionScope
        copyAllowed: true
        draftAvailable: true
        draftEnabled: true
        feedbackAvailable: true
        onDraftRequested: (sessionId, entryId, turnId, displayedText) => window.capturedDraft = displayedText
        onFeedbackRequested: (sessionId, entryId) => window.capturedFeedback = entryId
    }}
}}
""".encode(),
    QUrl.fromLocalFile(str(folder / "SwipeFixture.qml")),
)
assert engine.rootObjects()
window = engine.rootObjects()[0]
card = window.findChild(QQuickItem, "contribution")
action = window.findChild(QQuickItem, "deleteAction")
assert card is not None and action is not None
touch = QTest.createTouchDevice()
QTest.qWait(150)


def swipe(dx, dy, *, was_revealed, should_reveal, replacement_scope=""):
    start = card.mapToScene(card.boundingRect().center()).toPoint()
    stroke = QTest.touchEvent(window, touch, False)
    stroke.press(0, start, window).commit()
    for step in range(1, 5):
        stroke.move(0, start + QPoint(dx * step // 4, dy * step // 4), window).commit()
        QTest.qWait(25)
    assert action.property("revealed") == was_revealed
    if replacement_scope:
        action.setProperty("scope", replacement_scope)
    stroke.release(0, start + QPoint(dx, dy), window).commit()
    QTest.qWait(80)
    assert action.property("revealed") == should_reveal, (dx, dy)


assert not action.childItems(), "Idle swipes must not build the delete button"
swipe(-58, 0, was_revealed=False, should_reveal=False)
swipe(-96, 76, was_revealed=False, should_reveal=False)
swipe(0, 100, was_revealed=False, should_reveal=False)
swipe(-96, 32, was_revealed=False, should_reveal=True)
button = action.property("item")
assert button and button.isVisible() and button.width() >= 44 and button.height() >= 44
assert action.property("revealWidth") == button.width() + 8
assert QQmlExpression(QQmlEngine.contextForObject(button), button, "Accessible.name").evaluate()[0] == "Delete contribution"
swipe(40, 0, was_revealed=True, should_reveal=False)
assert not isValid(button) and not action.childItems()
swipe(-96, 32, was_revealed=False, should_reveal=False,
      replacement_scope="session|replacement-after-swipe")


def current_menu():
    return window.findChild(QObject, "sessionFlowContextMenu")


assert current_menu() is None, "Idle cards must not allocate a context menu"
point = card.mapToScene(card.boundingRect().center()).toPoint()
QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=point)
QTest.qWait(120)
action.setProperty("scope", "session|replacement-after-press")
QTest.qWait(900)
QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=point)
assert current_menu() is None, "Long press cannot open a replacement contribution's actions"
QTest.mouseClick(window, Qt.MouseButton.RightButton, pos=point)
QTest.qWait(120)
menu = current_menu()
assert menu is not None and menu.property("opened") and not action.property("revealed")
assert menu.property("width") >= 300
assert menu.property("background").metaObject().indexOfProperty("glassEnabled") >= 0
QTest.keyClick(window, Qt.Key.Key_Escape)
QTest.qWait(120)
assert not isValid(menu) and current_menu() is None
QTest.mouseClick(window, Qt.MouseButton.RightButton, pos=point)
QTest.qWait(120)
menu = current_menu()
assert menu is not None and menu.property("opened")
action.setProperty("scope", "session|replacement-while-open")
QTest.qWait(120)
assert not isValid(menu) and current_menu() is None
QTest.mouseClick(window, Qt.MouseButton.RightButton, pos=point)
QTest.qWait(120)
menu = current_menu()
assert menu is not None and menu.property("opened")
action.setProperty("allowed", False)
QTest.qWait(120)
assert not isValid(menu) and current_menu() is None
QTest.mouseClick(window, Qt.MouseButton.RightButton, pos=point)
QTest.qWait(120)
assert not isValid(menu) and current_menu() is None


def visible_item(parent, name):
    if not parent.isVisible():
        return None
    if parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if match := visible_item(child, name):
            return match
    return None


# The archive supplies an inline action with no reveal gesture.
action.setProperty("gesturesOnly", False)
action.setProperty("allowed", True)
QTest.qWait(100)
inline = action.property("item")
assert inline and inline.isVisible() and not action.property("revealWidth")
deletions = []
action.deleteRequested.connect(lambda: deletions.append(True))
inline.forceActiveFocus()
QTest.keyClick(window, Qt.Key_Space)
assert deletions == [True]
action.setProperty("allowed", False)
QTest.qWait(100)
assert not isValid(inline)
card.setVisible(False)
conversation = window.findChild(QQuickItem, "conversation")
conversation.setVisible(True)
QTest.qWait(120)
body = visible_item(conversation, "sessionRetainedBody")
point = body.mapToScene(body.boundingRect().center()).toPoint()
QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=point)
QTest.qWait(120)
conversation.setProperty("flowDeletionScope", "session|replacement-answer")
QTest.qWait(900)
QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=point)
assert visible_item(window.contentItem(), "sessionFlowContext-copy") is None
for name in ("copy", "draft", "feedback"):
    if name == "copy":
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=point)
        QTest.qWait(900)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=point)
    else:
        QTest.mouseClick(window, Qt.MouseButton.RightButton, pos=point)
    QTest.qWait(120)
    item = visible_item(window.contentItem(), "sessionFlowContext-" + name)
    assert item is not None, name
    assert item.height() >= 54 and item.property("font").pixelSize() >= 20
    palette = item.property("background")
    assert palette is not None and palette.metaObject().indexOfProperty("glassEnabled") >= 0
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(120)
    assert current_menu() is None
assert QGuiApplication.clipboard().text() == "An earlier reply"
assert window.property("capturedDraft") == "An earlier reply"
assert window.property("capturedFeedback") == "answer"
