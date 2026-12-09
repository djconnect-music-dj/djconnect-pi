"""Native retained artwork size and page-switch lifecycle probe, no network."""

import base64
import json
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QUrl
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
rgba = QImage(1920, 1080, QImage.Format.Format_RGBA8888)
rgba.fill(0xff5442ae)
raw = QByteArray()
b = QBuffer(raw)
b.open(QIODevice.OpenModeFlag.WriteOnly)
assert rgba.save(b, "PNG")
b.close()
del rgba
data = "data:image/png;base64," + base64.b64encode(bytes(raw)).decode()
expected_url = "https://open.spotify.com/track/1Zaz9WHCqUBDV7L8dUBmUy"

def probe(source, width, role, image_name):
    engine = QQmlEngine()
    window = QQuickWindow()
    window.resize(width, 720)
    window.show()
    component = QQmlComponent(engine)
    component.setData(source, QUrl.fromLocalFile(str(folder / "RetainedMemoryFixture.qml")))
    assert component.isReady(), [x.toString() for x in component.errors()]
    edition = {
        "kind": "playback_observed", "role": "system", "session_id": "session", "entry_id": "test",
        "spotify_source_url": expected_url, "historical_playback": {"title": "Test"},
    }
    card = component.createWithInitialProperties({
        "entry": edition, "translate": engine.evaluate("(function(k) { return k; })"),
        "entryArtwork": {"role":role, "source":data, "source_url":expected_url, "width":1920, "height":1080, "alt":"Test cover"},
    })
    assert card is not None, [x.toString() for x in component.errors()]
    page = QQuickItem(window.contentItem())
    card.setParentItem(page)
    card.setWidth(width)
    image = card.findChild(QQuickItem, image_name)
    assert image is not None
    ready = QQmlExpression(engine.rootContext(), image, "Number(status) === 1")
    for _ in range(25):
        if ready.evaluate()[0]:
            break
        QTest.qWait(20)
    assert ready.evaluate()[0], ready.error().toString()
    size = image.property("sourceSize")
    result = {"width": width, "role": role, "source_size": [size.width(), size.height()],
              "implicit":[image.implicitWidth(),image.implicitHeight()]}
    assert max(result["implicit"]) <= 129, result
    assert abs(image.implicitWidth() / image.implicitHeight() - 1920 / 1080) < 0.05, result
    page.setVisible(False)
    QTest.qWait(20)
    assert image.property("source").isEmpty(), "hidden page must release the decoded image"
    page.setVisible(True)
    for _ in range(25):
        if ready.evaluate()[0]:
            break
        QTest.qWait(20)
    assert ready.evaluate()[0], "still-admitted image must return on navigation back"
    edition["state"]="source_withdrawn"
    card.setProperty("entry",edition)
    QTest.qWait(20)
    assert image.property("source").isEmpty(), "withdrawal must remove source"
    print(json.dumps(result), flush=True)
    window.close()
    card.deleteLater()

width = int(sys.argv[1])
source = (folder / "SessionRetainedEntry.qml").read_bytes()
for role, name in (
    ("playback_thumbnail", "sessionRetainedPlaybackCover"),
    ("captured_reply_subject", "sessionRetainedReplyArtwork"),
):
    probe(source, width, role, name)
