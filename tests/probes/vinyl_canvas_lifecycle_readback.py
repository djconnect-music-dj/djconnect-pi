"""Render the production vinyl tonearm before, during and after a parent hides."""
import sys
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from shiboken6 import isValid

app = QGuiApplication([])
engine = QQmlApplicationEngine()
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
size = int(sys.argv[1])
engine.loadData(f"""import QtQuick
Window {{
    visible: true
    width: {size}; height: {size}
    color: "#101010"
    Item {{
        objectName: "vinylHost"
        anchors.fill: parent
        VinylPlaceholder {{ anchors.fill: parent }}
    }}
}}
""".encode(), QUrl.fromLocalFile(str(folder / "VinylSurfaceFixture.qml")))
window, = engine.rootObjects()
assert isinstance(window, QQuickWindow)
host = window.findChild(QObject, "vinylHost")
QTest.qWait(120)


def capture():
    image = window.grabWindow()
    assert image.width() == size and image.height() == size, image.size()
    return image


original = capture()
for _ in range(3):
    previous = host.findChild(QObject, "vinylTonearmCanvas")
    assert previous is not None and previous.property("available")
    assert previous.property("canvasSize").width() == size
    assert previous.property("canvasSize").height() == size
    host.setProperty("visible", False)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert host.findChild(QObject, "vinylTonearmCanvas") is None
    assert not isValid(previous)
    host.setProperty("visible", True)
    QTest.qWait(120)
    assert host.findChild(QObject, "vinylTonearmCanvas") is not None
    reopened = capture()
    assert reopened == original, "The vinyl fallback changed visually after re-entry."
    shade = reopened.pixelColor(round(size * 0.79), round(size * 0.25))
    assert shade.red() > 25 and shade.green() > 25, "The tonearm did not draw."
print(f"{size}x{size}: three tonearm canvases destroyed and rebuilt; pixel-identical fallback, frame={sha256(original.constBits()).hexdigest()}")
