"""Drive the released avatar component with Qt touchscreen input at both sizes."""
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QPointF, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

app = QGuiApplication([])
width = int(sys.argv[1])
app.styleHints().setMouseDoubleClickInterval(480)
engine = QQmlApplicationEngine()
qml = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
engine.loadData(QByteArray(b"""
import QtQuick
Window {
    visible: true
    height: 720
    width: 720
    property string inputs: ""
    Flickable {
        anchors.fill: parent
        contentHeight: 900
        SessionConfirmationAvatar {
            id: avatar
            objectName: "avatarUnderTest"
            x: 24
            y: 180
            width: Window.window.width == 720 ? 52 : 76
            height: width
            mood: "groove"
            momentsAvailable: true
            reactionAvailable: true
            onMomentsRequested: Window.window.inputs += "moments;"
            onReactionRequested: kind => Window.window.inputs += kind + ";"
        }
    }
}
"""), QUrl.fromLocalFile(str(qml / "AvatarTouchProbe.qml")))
window, = engine.rootObjects()
window.setWidth(width)
window.requestActivate()
QTest.qWait(120)
avatar = window.findChild(QQuickItem, "avatarUnderTest")
point = avatar.mapToScene(QPointF(avatar.width() / 2, avatar.height() / 2)).toPoint()
assert avatar.property("reactionTapInterval") == 480
device = QTest.createTouchDevice()

for taps, expected in [(1, "moments;"), (2, "playful;"), (3, "easter_egg;")]:
    window.setProperty("inputs", "")
    sequence = QTest.touchEvent(window, device, False)
    for index in range(taps):
        sequence.press(0, point, window).commit()
        QTest.qWait(30)
        sequence.release(0, point, window).commit()
        if index < taps - 1:
            QTest.qWait(330)
            assert window.property("inputs") == ""
    QTest.qWait(600)
    assert window.property("inputs") == expected, (width, taps, window.property("inputs"))

# A generation change must discard pending old input instead of activating
# the new pair/session or falling back to Moments.
window.setProperty("inputs", "")
sequence = QTest.touchEvent(window, device, False)
sequence.press(0, point, window).commit()
QTest.qWait(30)
sequence.release(0, point, window).commit()
assert avatar.property("tapCount") == 1
avatar.setProperty("reactionScopeGeneration", 8)
QTest.qWait(600)
assert window.property("inputs") == ""
