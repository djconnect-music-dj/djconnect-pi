"""Render compact contribution credits and exercise a real multi-source menu without egress."""
import json
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
engine = QQmlApplicationEngine()
width = int(sys.argv[1])
root = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
rows = [
    {"provider": "Wikipedia", "license": "CC-BY-SA-4.0", "links": ["https://nl.wikipedia.org/w/index.php?oldid=123"],
     "link_titles": {"https://nl.wikipedia.org/w/index.php?oldid=123": "Dave Fortman"}},
    {"provider": "MusicBrainz", "license": "CC0-1.0", "links": ["https://musicbrainz.org/recording/example"],
     "link_titles": {"https://musicbrainz.org/recording/example": "Dave Fortman"}},
    {"provider": "Wikidata", "license": "CC0-1.0", "links": ["https://www.wikidata.org/wiki/Q1", "https://www.wikidata.org/wiki/Q2"]},
]
engine.loadData(f"""import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
ApplicationWindow {{
    visible: true; width: {width}; height: {1920 if width == 1200 else 720}
    ColumnLayout {{
        anchors.fill: parent; anchors.margins: 24
        SessionAttribution {{
            objectName: "compactCredits"; compactCredits: true; individualSourceLinks: true
            Layout.fillWidth: true; sources: {json.dumps(rows)}
        }}
        SessionAttribution {{
            objectName: "otherAttribution"; individualSourceLinks: true
            Layout.fillWidth: true; sources: {json.dumps(rows[:1])}
        }}
        Item {{ Layout.fillHeight: true }}
    }}
}}""".encode(), QUrl.fromLocalFile(str(root / "compact-credits-probe.qml")))
window, = engine.rootObjects()

def visible_descendants(item, name):
    return ([item] if item.isVisible() and item.objectName() == name else []) + [
        found for child in item.childItems() for found in visible_descendants(child, name)
    ]

try:
    QTest.qWait(120)
    compact, = visible_descendants(window.contentItem(), "compactCredits")
    plain, = visible_descendants(window.contentItem(), "otherAttribution")
    links = visible_descendants(compact, "sessionAttributionSourceLink")
    assert [item.property("text") for item in links] == ["Wikipedia · CC-BY-SA-4.0", "MusicBrainz · CC0-1.0"]
    assert [item.property("targetUrl") for item in links] == [row["links"][0] for row in rows[:2]]
    for item in links:
        expression = QQmlExpression(QQmlEngine.contextForObject(item), item, "font.underline")
        assert expression.evaluate() == (False, False)
        assert item.height() < 44
    assert not visible_descendants(compact, "sessionSourceLicense")
    plain_link, = visible_descendants(plain, "sessionAttributionSourceLink")
    assert plain_link.property("text") == "Dave Fortman · Wikipedia"
    assert visible_descendants(plain, "sessionSourceLicense")
    group, = visible_descendants(compact, "sessionAttributionCompactGroup")
    assert group.property("text") == "Wikidata · CC0-1.0"
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                     group.mapToScene(QPointF(group.width()/2, group.height()/2)).toPoint())
    QTest.qWait(100)
    def evaluate(script):
        return QQmlExpression(QQmlEngine.contextForObject(group), group, script).evaluate()
    assert evaluate("destinationMenu.opened && destinationMenu.count === 2") == (True, False)
    assert evaluate("destinationMenu.itemAt(0).Accessible.description + '|' + destinationMenu.itemAt(1).Accessible.description") == ("|".join(rows[2]["links"]), False)
    assert all(QQmlExpression(QQmlEngine.contextForObject(link), link,
                              "destinationMenu === null").evaluate() == (True, False) for link in links)
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(80)
    plain.setProperty("sources", rows[2:])
    QTest.qWait(80)
    assert len(visible_descendants(plain, "sessionAttributionSourceLink")) == 2
    plain.setProperty("individualSourceLinks", False)
    QTest.qWait(80)
    button, = visible_descendants(plain, "sessionAttributionSourceGroup")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                     button.mapToScene(button.boundingRect().center()).toPoint())
    QTest.qWait(100)
    menu = QQmlExpression(QQmlEngine.contextForObject(button), button, "sourceMenu").evaluate()[0]
    assert menu.property("opened") and menu.property("count") == 2
    plain.setProperty("individualSourceLinks", True)
    QTest.qWait(100)
    assert not isValid(button) and not isValid(menu)
    assert len(visible_descendants(plain, "sessionAttributionSourceLink")) == 2
finally:
    delete(window)
    delete(engine)
