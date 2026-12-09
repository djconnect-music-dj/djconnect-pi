"""Native retained artwork size and page-switch lifecycle probe, no network."""

import base64
import json
import sys
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QEvent,
    QIODevice,
    QUrl,
)
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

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

def probe_optional_roles(source, width):
    engine = QQmlEngine()
    window = QQuickWindow()
    window.resize(width, 720)
    window.show()
    component = QQmlComponent(engine)
    component.setData(source, QUrl.fromLocalFile(str(folder / "RetainedMemoryFixture.qml")))
    assert component.isReady(), [x.toString() for x in component.errors()]
    base = {"entry_id": "same-entry", "session_id": "same-session", "kind": "conversation_dj",
            "role": "assistant", "text": "A retained reply with the same exact body."}
    card = component.createWithInitialProperties({
        "entry": base, "translate": engine.evaluate("(function(k) { return k; })"),
        "savedPhotoAvailable": True,
    })
    assert card is not None, [x.toString() for x in component.errors()]
    card.setParentItem(window.contentItem())
    card.setWidth(width)
    names = ("sessionConfirmationAvatar", "musicOriginDetails", "sessionSavedImpressionPhotoAction")
    try:
        QTest.qWait(50)
        ordinary_body = card.findChild(QQuickItem, "sessionRetainedBody")
        assert ordinary_body.isVisible() and ordinary_body.property("text") == base["text"]
        ordinary_height = card.implicitHeight()
        assert all(card.findChild(QQuickItem, name) is None for name in names)
        card.setProperty("entry", {**base, "kind": "dj_moment",
                                    "archive_basis": "runtime_accepted_settings_v1", "mood": "energy"})
        QTest.qWait(50)
        avatar = card.findChild(QQuickItem, names[0])
        assert avatar.isVisible() and avatar.width() == avatar.height() == 52
        assert avatar.property("mood") == "energy"
        assert card.findChild(QQuickItem, "sessionRetainedBody") is ordinary_body

        content = {**base, "kind": "dj_moment", "archive_basis": "public_live_impression_v1",
                   "live_impression_display": {"lead": "An existing event teaser."},
                   "live_impression_photo_ids": ["one-photo"],
                   "music_origin_display": {"relation_key": "music_origin_relation", "subject_title": "Fixture"}}
        card.setProperty("entry", content)
        QTest.qWait(50)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(avatar)
        music_origin, photo = [card.findChild(QQuickItem, name) for name in names[1:]]
        assert music_origin.isVisible() and photo.isVisible() and photo.isEnabled()
        assert photo.property("text") == "live_impression_view_photo"
        assert ordinary_body.property("text") == content["live_impression_display"]["lead"]
        expand = card.findChild(QQuickItem, "sessionRetainedImpressionExpand")
        assert expand.isVisible()
        expand.clicked.emit()
        assert ordinary_body.property("text") == base["text"]

        card.setProperty("entry", {**content, "state": "source_withdrawn"})
        QTest.qWait(50)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(music_origin) and not isValid(photo)
        card.setProperty("entry", base)
        QTest.qWait(50)
        assert card.implicitHeight() == ordinary_height
        assert all(card.findChild(QQuickItem, name) is None for name in names)
        print(f"{width}: optional role transitions preserve body, reflow geometry and discard withdrawn controls.")
    finally:
        window.close()
        delete(card)
        delete(engine)


width = int(sys.argv[1])
source = (folder / "SessionRetainedEntry.qml").read_bytes()
for role, name in (
    ("playback_thumbnail", "sessionRetainedPlaybackCover"),
    ("captured_reply_subject", "sessionRetainedReplyArtwork"),
):
    probe(source, width, role, name)

probe_optional_roles(source, width)
