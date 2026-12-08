"""Exercise a track change while pressing the production Spotify credit."""

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QUrl, Qt, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
engine = QQmlApplicationEngine()
root = Path(__file__).resolve().parents[2]
width = int(sys.argv[1])
original_url = "https://open.spotify.com/track/0000000000000000000001"
replacement_url = "https://open.spotify.com/track/0000000000000000000002"


class LinkRecorder(QObject):
    def __init__(self):
        super().__init__()
        self.received = []

    @Slot(QUrl)
    def capture(self, url):
        self.received.append(url.toString())


links = LinkRecorder()
engine.loadData(f"""import QtQuick
Window {{
    visible: true; width: {width}; height: 360
    SessionAttribution {{
        objectName: "credits"
        width: parent.width
        requiresSpotify: true
        spotifyURL: "{original_url}"
    }}
}}
""".encode(), QUrl.fromLocalFile(str(root / "src/djconnect_pi/qml/AttributionFixture.qml")))
QDesktopServices.setUrlHandler("https", links, "capture")
try:
    window, = engine.rootObjects()
    credits = window.findChild(QQuickItem, "credits")
    QTest.qWait(250)
    assert credits.property("ready")
    logo = credits.property("spotifyFocusTarget")
    point = logo.mapToScene(QPointF(logo.width() / 2, logo.height() / 2)).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    credits.setProperty("spotifyURL", replacement_url)
    QTest.qWait(75)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(100)
    assert not links.received
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(100)
    assert links.received == [replacement_url]

    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    credits.setProperty("spotifyURL", original_url)
    credits.setProperty("spotifyURL", replacement_url)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(100)
    assert links.received == [replacement_url]
finally:
    QDesktopServices.unsetUrlHandler("https")
