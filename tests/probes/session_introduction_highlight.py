"""Verify that the guide highlights a control after opening and relayout."""

import sys
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, QRectF, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

width = int(sys.argv[1])
height = 1920 if width == 1200 else 720
qml = (Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml").as_uri()
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
engine = QQmlApplicationEngine()
engine.loadData(f"""import QtQuick
import QtQuick.Controls
import "{qml}" as Pi
ApplicationWindow {{
    visible: true; color: "white"; width: {width}; height: {height}
    Item {{
        objectName: "targetParent"
        x: 90; y: 120; width: 350; height: 340
        Rectangle {{ id: target; x: 20; y: 40; width: 140; height: 55; color: "white" }}
    }}
    Pi.SessionIntroduction {{
        parent: Overlay.overlay
        activeSessionId: "fixture"; startedSessionId: "fixture"
        translate: key => key
        targets: [target, target, target, target]
    }}
}}""".encode(), QUrl("file:///guide-probe.qml"))
window, = engine.rootObjects()
guide = window.findChild(QObject, "sessionIntroduction")
assert QMetaObject.invokeMethod(guide, "open")
QTest.qWait(170)
assert guide.property("opened")
assert guide.property("highlight") == QRectF(104, 154, 152, 67)
window.findChild(QObject, "targetParent").setProperty("y", 245)
QTest.qWait(170)
assert guide.property("highlight") == QRectF(104, 279, 152, 67)
image = window.grabWindow()
assert image.pixelColor(165, 312).red() > 225
assert image.pixelColor(106, 281).red() < 175
