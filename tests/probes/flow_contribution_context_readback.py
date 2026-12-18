"""Long press and swipe on the actual retained Flow component; no live I/O."""
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
engine = QQmlApplicationEngine()
width = int(sys.argv[1])
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
engine.loadData(f"""import QtQuick
import QtQuick.Controls
Window {{
    id: screen
    visible: true; width: {width}; height: 680
    property Item revealedFlowAction: null
    property string phase: ""
    property string prepared: ""
    property string confirmed: ""
    property int explored: 0
    property bool eligible: true
    property bool historical: false
    property bool allowExplore: false
    property bool busy: false
    property bool questionBusy: false
    function tr(key) {{
        return ({{
            "session_content_delete_action": "Bijdrage verwijderen",
            "session_contribution_delete_title": "Wil je deze bijdrage verwijderen?",
            "session_contribution_delete_keeps_session": "De sessie en muziekweergave blijven behouden.",
            "ask_dj_tell_more": "Vertel meer", "cancel": "Annuleren"
        }})[key] || key
    }}
    function confirmContentDelete(lease) {{
        if (lease === 7 && phase === "confirm") confirmed = prepared
    }}
    function cancelContentDelete() {{ phase = ""; prepared = "" }}
    Item {{
        id: backing
        anchors.fill: parent
        SessionRetainedEntry {{
            x: 24; y: 62; width: backing.width - 48
            objectName: "eligibleContribution"
            entry: ({{kind: "dj_moment", session_id: "active-session", entry_id: "exact-contribution",
                     text: "Dit is de DJ-bijdrage die je kunt verwijderen."}})
            translate: screen.tr
            deletionAvailable: screen.eligible && !screen.historical
            flowDeletionScope: screen.historical ? "" : "active-session|exact-contribution"
            flowSurface: backing
            copyScope: flowDeletionScope || "history|exact-contribution"
            copyAllowed: true
            explorationAvailable: screen.allowExplore
            onTellMore: (sessionId, entryId) => {{
                if (sessionId === "active-session" && entryId === "exact-contribution") screen.explored += 1
            }}
            onDeleteEntry: (sessionId, entryId) => {{
                screen.prepared = [sessionId, entryId].join("|")
                screen.phase = "confirm"
                confirmation.contributionConfirmation = true
                confirmation.open()
            }}
        }}
        property alias revealedFlowAction: screen.revealedFlowAction
        Loader {{
            objectName: "selectedContribution"
            active: screen.explored > 0
            width: parent.width - 48
            x: 24; y: 330
            sourceComponent: ContributionSelection {{
                translate: screen.tr
                preview: ({{
                    text: "Selected contribution with sources.",
                    sources: Array.from({{length: 16}}, (_, index) => ({{
                        provider: "Fixture source " + index,
                        links: ["https://example.invalid/source/" + index]
                    }}))
                }})
            }}
        }}
        TapHandler {{
            enabled: !!backing.revealedFlowAction
            onTapped: point => {{
                const action = backing.revealedFlowAction
                if (action && !action.contains(action.mapFromItem(backing, point.position))) action.dismiss()
            }}
        }}
        ContentDeletePanel {{
            id: confirmation
            objectName: "contributionConfirmation"
            owner: screen
            translate: screen.tr
            deferContent: screen.width < 900
            deletion: ({{status: screen.phase, lease: screen.phase === "confirm" ? 7 : 0,
                        unit: "contribution", expires: Date.now() + 10000}})
        }}
    }}
}}""".encode(), QUrl.fromLocalFile(str(folder / "FlowContributionContextFixture.qml")))
window, = engine.rootObjects()
touch = QTest.createTouchDevice()

def visible(name):
    def locate(item):
        if not item.isVisible():
            return None
        if item.objectName() == name:
            return item
        return next((found for child in item.childItems() if (found := locate(child))), None)
    return locate(window.contentItem())

def center(item):
    return item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()

def click(name, button=Qt.LeftButton):
    target = visible(name)
    assert target is not None, name
    QTest.mouseClick(window, button, Qt.NoModifier, center(target))
    QTest.qWait(120)

def drag(dx, dy, start):
    stroke = QTest.touchEvent(window, touch, False)
    stroke.press(0, start, window).commit()
    for i in range(1, 7):
        stroke.move(0, start + QPoint(dx*i//6, dy*i//6), window).commit()
        QTest.qWait(30)
    assert not window.property("prepared")
    stroke.release(0, start + QPoint(dx, dy), window).commit()
    QTest.qWait(100)
    assert not window.property("prepared")

target = "active-session|exact-contribution"
try:
    QTest.qWait(130)
    dialog = window.findChild(QObject, "contributionConfirmation")
    contents = dialog.property("contentItem")
    assert (contents.property("item") is None) == (width < 900)
    start = center(visible("sessionRetainedBody"))
    stroke = QTest.touchEvent(window, touch, False)
    stroke.press(0, start, window).commit()
    QTest.qWait(900)
    stroke.release(0, start, window).commit()
    QTest.qWait(100)
    assert not window.property("prepared") and not window.property("confirmed")
    action = visible("sessionFlowContext-delete")
    assert action is not None and action.property("text") == "Bijdrage verwijderen"
    click("sessionFlowContext-delete")
    assert window.property("prepared") == target and not window.property("confirmed")
    assert visible("sessionContentDeletePrompt").property("text") == "Wil je deze bijdrage verwijderen?"
    assert visible("sessionContentDeletePreserved").property("text") == "De sessie en muziekweergave blijven behouden."
    cancel = visible("sessionContentDeleteClose")
    confirm = visible("sessionContentDeleteConfirm")
    assert cancel.property("text") == "Annuleren"
    assert confirm.property("iconName") == "", "Contribution confirmation already has a named destructive action"
    assert confirm.property("foregroundColor").name() == "#ff453a"
    assert visible("sessionContentDeletePreserved").property("color").name() == "#bec8e6"

    def paint_button(button):
        material = button.property("background")
        assert material.property("radius") == button.height() / 2
        grab = material.grabToImage()
        for _ in range(25):
            if not (image := grab.image()).isNull():
                return image.pixelColor(image.width() // 3, image.height() // 2)
            QTest.qWait(20)
        raise AssertionError("Confirmation pill did not paint")

    assert paint_button(confirm) == paint_button(cancel)
    click("sessionContentDeleteClose")
    assert not window.property("prepared") and not window.property("confirmed")
    assert (contents.property("item") is None) == (width < 900)
    for dx, dy in ((0, 100), (-85, 100), (95, 10)):
        drag(dx, dy, start)
        assert not visible("sessionDeleteRetainedEntry")
    drag(-100, 10, start)
    assert visible("sessionDeleteRetainedEntry") is not None
    drag(80, 5, center(visible("sessionRetainedBody")))
    assert not visible("sessionDeleteRetainedEntry")
    drag(-100, 10, start)
    assert visible("sessionDeleteRetainedEntry") is not None
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(width//2, 550))
    QTest.qWait(100)
    assert not visible("sessionDeleteRetainedEntry")
    drag(-100, 10, start)
    click("sessionDeleteRetainedEntry")
    assert window.property("prepared") == target and not window.property("confirmed")
    click("sessionContentDeleteConfirm")
    assert window.property("confirmed") == target
    click("sessionContentDeleteClose")
    window.setProperty("eligible", False)
    window.setProperty("allowExplore", True)
    window.setProperty("historical", True)
    QTest.qWait(100)
    click("sessionRetainedBody", Qt.RightButton)
    assert visible("sessionFlowContext-explore") is not None
    assert not visible("sessionFlowContext-delete")
    click("sessionFlowContext-explore")
    assert window.property("explored") == 1 and not window.property("prepared")
    selected = visible("selectedContribution")
    def last_source(item):
        if item.objectName() == "sessionAttributionSourceLink" and item.property("text") == "Fixture source 15":
            return item
        return next((found for child in item.childItems() if (found := last_source(child))), None)

    last = last_source(selected)
    assert last is not None
    viewport = last.parentItem()
    while viewport is not None and viewport.property("contentY") is None:
        viewport = viewport.parentItem()
    assert viewport is not None and viewport.property("contentHeight") > viewport.height()
    viewport.setProperty("contentY", viewport.property("contentHeight") - viewport.height())
    QTest.qWait(120)
    assert 0 <= last.mapToItem(viewport, QPointF()).y() <= viewport.height() - 10
finally:
    delete(window)
    delete(engine)
