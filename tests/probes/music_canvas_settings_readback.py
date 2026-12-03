"""Exercise the real Music Canvas sheet on both Pi screen sizes."""

import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QUrl, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
engine = QQmlApplicationEngine()
qml = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
engine.loadData(f"""import QtQuick
Window {{
    id: fixture
    visible: true
    width: {width}; height: {1920 if width == 1200 else 720}
    property string screenId: "first"
    QtObject {{
        id: canvas
        signal changed()
        property bool opened: true
        property string previewSource: ""
        property var state: ({{loaded: true, detail_open: true, can_edit: true, target: {{
            id: fixture.screenId, name: "Fixture TV", status: "ready", adapter: "samsung",
            preview_available: true, artwork_available: true, can_request_artwork: true,
            presentation_available: true, per_screen: true, matte_size_available: true,
            frame_available: true, style: {{composition: "central", cadence: "track", matte: "frame",
                                          matte_size: "medium", frame_finish: "teak", show_track_title: true}}
        }}}})
    }}
    MusicCanvasPanel {{
        controller: canvas
        translate: key => key
        Component.onCompleted: open()
    }}
}}
""".encode(), QUrl.fromLocalFile(str(qml / "MusicCanvasFixture.qml")))
window, = engine.rootObjects()
QTest.qWait(250)


def item_named(name, parent=None):
    parent = window.contentItem() if parent is None else parent
    if parent.objectName() == name:
        return parent
    for child in parent.childItems():
        item = item_named(name, child)
        if item is not None:
            return item
    return None


def click(item, x):
    assert item is not None and item.isVisible() and item.isEnabled()
    point = item.mapToScene(QPointF(x, item.height() / 2)).toPoint()
    assert 0 < point.y() < window.height()
    QTest.mouseClick(window, Qt.LeftButton, pos=point)
    QTest.qWait(120)


settings = item_named("musicCanvasPresentationSettings")
fields = item_named("musicCanvasPresentationFields")
assert settings.isVisible() and not fields.property("active")
assert item_named("musicCanvasPreviewArea").isVisible() and item_named("musicCanvasNewArtwork").isVisible()
click(settings, settings.width() - 12)
assert fields.property("active")
for setting in ("composition", "cadence", "matte", "matte_size", "frame_finish"):
    assert item_named(f"musicCanvasChoice-{setting}").isVisible()
assert item_named("musicCanvasTrackTitle").property("checked")
click(settings, 12)
assert not fields.property("active") and item_named("musicCanvasTrackTitle") is None
click(settings, settings.width() / 2)
composition = item_named("musicCanvasChoice-composition")
click(composition, composition.width() / 2)
popup_open, _ = QQmlExpression(engine.rootContext(), composition, "popup.opened").evaluate()
assert popup_open is True
window.setProperty("screenId", "second")
QTest.qWait(160)
assert not fields.property("active") and item_named("musicCanvasChoice-composition") is None
assert item_named("musicCanvasNewArtwork").isVisible()
click(settings, settings.width() - 12)
assert fields.property("active")
