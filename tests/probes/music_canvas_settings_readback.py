"""Exercise the real Music Canvas sheet on both Pi screen sizes."""

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt, QUrl
from PySide6.QtGui import QAccessible, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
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
    property string screenId: ""
    property bool screenEnabled: false
    property int screenToggles: 0
    property bool loaded: false
    property bool refreshing: false
    property bool navigationAllowed: true
    property bool detailsAvailable: true
    property bool presentationAvailable: true
    property bool setupRequired: false
    property bool capacityFixture: false
    property string submittedOrientation: ""
    property string submittedWidth: ""
    property string submittedHeight: ""
    property string targetStatus: "ready"
    property bool artworkPending: false
    property bool trackTitleEnabled: true
    property string composition: "central"
    property int writes: 0
    property int inputActivity: 0
    property int artworkRequests: 0
    property int forgets: 0
    property bool forgotWithCleanup: false
    property int closes: 0
    QtObject {{
        id: canvas
        signal changed()
        property bool opened: true
        property string previewSource: ""
        property string screenName: "Televisie in de lange familiekamer naast de keuken"
        property var state: ({{loaded: fixture.loaded, detail_open: !!fixture.screenId, detail_target_id: fixture.screenId,
            can_navigate: fixture.navigationAllowed, can_open_screen: true, enabled: fixture.screenEnabled,
            selection_full: fixture.capacityFixture && fixture.screenEnabled,
            selected: fixture.screenEnabled ? ["first"] : [], targets: [{{id: "first", name: screenName,
                status: "ready", show_setup_hint: true}}].concat(fixture.capacityFixture
                    ? [{{id: "extra", name: "Extra", status: "ready"}}] : []),
            can_edit: !fixture.refreshing && fixture.detailsAvailable, busy: fixture.refreshing,
            can_manage: fixture.setupRequired, can_edit_geometry: fixture.setupRequired,
            notice: fixture.detailsAvailable ? "" : "read_failed", target: fixture.detailsAvailable && fixture.screenId ? {{
            id: fixture.screenId, name: screenName, status: fixture.targetStatus, adapter: "samsung",
            screen: fixture.setupRequired ? {{}} : {{width: 1920, height: 540}}, needs_setup: fixture.setupRequired,
            preview_available: true, artwork_available: true, artwork_pending: fixture.artworkPending,
            can_request_artwork: !fixture.artworkPending,
            remote_cleanup: true,
            presentation_available: fixture.presentationAvailable, per_screen: true, matte_size_available: true,
            frame_available: true, style: {{composition: fixture.composition, cadence: "track",
                                          matte: fixture.presentationAvailable ? "frame" : "matching",
                                          matte_size: "medium", frame_finish: "teak", show_track_title: fixture.trackTitleEnabled}}
        }} : {{}}}})
        function select(id) {{ fixture.screenId = id; return true }}
        function toggleTarget(id) {{
            if (id !== "first") return
            fixture.screenToggles++
            fixture.screenEnabled = !fixture.screenEnabled
        }}
        function setChoice(setting, value) {{
            if (setting === "composition") fixture.composition = value
            fixture.writes++
        }}
        function setTrackTitle(value) {{ fixture.trackTitleEnabled = value }}
        function newArtwork() {{ fixture.artworkRequests++ }}
        function setup(width, height, orientation) {{
            fixture.submittedWidth = width
            fixture.submittedHeight = height
            fixture.submittedOrientation = orientation
        }}
        function forget(cleanup) {{ fixture.forgets++; fixture.forgotWithCleanup = cleanup }}
        function open() {{ opened = true; return true }}
        function close() {{ opened = false; fixture.closes++ }}
    }}
    MusicCanvasPanel {{
        controller: canvas
        onActivity: fixture.inputActivity++
        translate: key => ({{canvas_composition: "Compositie", canvas_cadence: "Kunstwerk wisselen",
                            canvas_matte: "Passe-partout", canvas_new_artwork: "Kunstwerk vernieuwen"}})[key] || key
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
    center = QPointF(x, item.height() / 2)
    scroll = item_named("musicCanvasScroll")
    content = scroll.property("contentItem")
    ancestor = item.parentItem()
    while ancestor is not None and ancestor is not content:
        ancestor = ancestor.parentItem()
    if ancestor is content:
        y = item.mapToItem(scroll, center).y()
        if not 0 < y < scroll.height():
            target = scroll.property("contentY") + y - scroll.height() / 2
            origin = scroll.property("originY")
            limit = origin + max(0, scroll.property("contentHeight") - scroll.height())
            scroll.setProperty("contentY", min(limit, max(origin, target)))
            QTest.qWait(120)
    point = item.mapToScene(center).toPoint()
    assert 0 < point.y() < window.height()
    QTest.mouseClick(window, Qt.LeftButton, pos=point)
    QTest.qWait(120)


def spinner_color(item):
    value, undefined = QQmlExpression(QQmlEngine.contextForObject(item), item, "palette.dark").evaluate()
    assert not undefined
    return value


title = item_named("musicCanvasTitle")
title_ax = QAccessible.queryAccessibleInterface(title)
assert title_ax.role() == QAccessible.Role.Heading and title_ax.text(QAccessible.Text.Name) == "canvas_title"
assert abs(title.mapToScene(title.boundingRect().center()).x() - width / 2) <= 1

description = item_named("musicCanvasDescription")
assert description.isVisible() and item_named("musicCanvasScreenToggle") is None
window.setProperty("refreshing", True)
QTest.qWait(120)
initial_progress = item_named("musicCanvasInitialProgress")
list_progress = item_named("musicCanvasListProgress")
assert initial_progress.isVisible() and not list_progress.isVisible()
assert spinner_color(initial_progress).lightnessF() > 0.8
window.setProperty("loaded", True)
QTest.qWait(120)
assert list_progress.isVisible() and not initial_progress.isVisible()
assert spinner_color(list_progress) == spinner_color(initial_progress)
window.setProperty("refreshing", False)
QTest.qWait(120)
toggle = item_named("musicCanvasScreenToggle")
assert toggle.isVisible() and not toggle.property("checked")
assert item_named("musicCanvasScreenSettings").property("selectionFill").alpha() == 0
assert item_named("musicCanvasScreenName").property("text") == "Televisie in de lange familiekamer naast de keuken"
assert item_named("musicCanvasScreenState").property("text") == "canvas_state_ready"
click(toggle, toggle.width() / 2)
assert item_named("musicCanvasScreenToggle").property("checked") and window.property("screenToggles") == 1
assert not window.property("screenId")
screen_settings = item_named("musicCanvasScreenSettings")
assert screen_settings.property("selectionFill").alpha() > 0
window.setProperty("capacityFixture", True)
QTest.qWait(120)
toggle = item_named("musicCanvasScreenToggle")
toggle_rows = [item_named("musicCanvasScreenToggle", row) for row in toggle.parentItem().parentItem().childItems()]
extra_toggle, = [item for item in toggle_rows if item is not None and item != toggle]
assert toggle.isEnabled() and not extra_toggle.isEnabled()
assert item_named("musicCanvasSelectionFull").isVisible()
click(toggle, toggle.width() / 2)
assert extra_toggle.isEnabled() and not item_named("musicCanvasSelectionFull").isVisible()
click(toggle, toggle.width() / 2)
window.setProperty("capacityFixture", False)
window.setProperty("screenToggles", 1)
screen_settings = item_named("musicCanvasScreenSettings")
setup_hint = item_named("musicCanvasScreenSetupHint", screen_settings)
assert setup_hint.isVisible() and setup_hint.property("text") == "canvas_switchbot_ha_setup"
click(setup_hint, setup_hint.width() / 2)
assert window.property("screenId") == "first" and window.property("screenToggles") == 1
assert not description.isVisible()

name = item_named("musicCanvasTargetName")
status = item_named("musicCanvasTargetStatus")
assert name.property("text") == "Televisie in de lange familiekamer naast de keuken"
for label in (name, status):
    alignment = QQmlExpression(QQmlEngine.contextForObject(label), label, "horizontalAlignment === Qt.AlignHCenter")
    assert alignment.evaluate() == (True, False)
assert status.property("text") == "canvas_state_ready"
target_ax = QAccessible.queryAccessibleInterface(name.parentItem())
assert target_ax.text(QAccessible.Text.Name) == name.property("text") + " · " + status.property("text")
back = item_named("musicCanvasBack")
assert back.hasActiveFocus() and QAccessible.queryAccessibleInterface(back).text(QAccessible.Text.Name) == "canvas_back"
assert abs(title.mapToScene(title.boundingRect().center()).x() - width / 2) <= 1
window.setProperty("navigationAllowed", False)
QTest.keyClick(window, Qt.Key.Key_Escape)
assert window.property("screenId") == "first"
window.setProperty("navigationAllowed", True)
QTest.keyClick(window, Qt.Key.Key_Escape)
QTest.qWait(120)
assert not window.property("screenId") and window.property("closes") == 0
assert item_named("musicCanvasScreenSettings").hasActiveFocus()
screen_settings = item_named("musicCanvasScreenSettings")
click(screen_settings, screen_settings.width() / 2)
window.setProperty("targetStatus", "waiting_screen")
QTest.qWait(120)
assert status.property("text") == "canvas_state_waiting_screen"
assert target_ax.text(QAccessible.Text.Name).endswith("canvas_state_waiting_screen")
help_text = item_named("musicCanvasTargetStatusHelp")
assert help_text.isVisible() and help_text.property("text") == "canvas_state_waiting_screen_help"
window.setProperty("targetStatus", "ready")
QTest.qWait(120)
assert not help_text.isVisible()

settings = item_named("musicCanvasPresentationSettings")
fields = item_named("musicCanvasPresentationFields")
assert settings.isVisible() and not fields.property("active")
# Frame and matte sub-capabilities are always set in this fixture. They cannot
# provide settings when the parent presentation grant is absent.
window.setProperty("presentationAvailable", False)
QTest.qWait(120)
assert not settings.isVisible() and not fields.property("active")
assert window.property("screenId") == "first" and window.property("writes") == 0
window.setProperty("presentationAvailable", True)
QTest.qWait(120)
click(settings, settings.width() - 12)
assert fields.property("active")
window.setProperty("presentationAvailable", False)
QTest.qWait(120)
assert not settings.isVisible() and not fields.property("active")
window.setProperty("presentationAvailable", True)
QTest.qWait(120)
assert settings.isVisible() and not fields.property("active")
assert window.property("writes") == 0
new_artwork = item_named("musicCanvasNewArtwork")
assert item_named("musicCanvasPreviewArea").isVisible() and new_artwork.isVisible()
group = item_named("musicCanvasArtworkLabelGroup", new_artwork)
glyph = item_named("musicCanvasArtworkGlyph", new_artwork)
label = item_named("musicCanvasArtworkLabel", new_artwork)
assert group is not None and glyph is not None and label is not None
assert glyph.isVisible() and glyph.property("iconName") == "image"
assert label.isVisible() and label.property("text") == "Kunstwerk vernieuwen"


def local(item, point=None):
    return item.mapToItem(new_artwork, QPointF() if point is None else point)


def geometry():
    return (group.width(), group.height(), local(group), local(glyph), local(label))


assert abs(local(group, group.boundingRect().center()).x() - new_artwork.width() / 2) < 1
assert local(glyph, QPointF(glyph.width(), 0)).x() < local(label).x()
idle_geometry = geometry()
click(new_artwork, new_artwork.width() / 2)
assert window.property("artworkRequests") == 1
window.setProperty("artworkPending", True)
QTest.qWait(120)
assert not new_artwork.isEnabled() and new_artwork.opacity() == 1
progress = item_named("buttonBusyIndicator", new_artwork)
assert progress.isVisible() and progress.property("running")
assert spinner_color(progress) == new_artwork.property("foregroundColor")
assert glyph.isVisible() and label.isVisible() and geometry() == idle_geometry
assert local(progress).x() > local(group, QPointF(group.width(), 0)).x()
assert abs(local(progress, QPointF(progress.width(), 0)).x()
           - (new_artwork.width() - new_artwork.property("rightPadding"))) < 1
QTest.mouseClick(window, Qt.LeftButton, pos=new_artwork.mapToScene(new_artwork.boundingRect().center()).toPoint())
assert window.property("artworkRequests") == 1
window.setProperty("artworkPending", False)
QTest.qWait(120)
assert new_artwork.isEnabled() and item_named("buttonBusyIndicator", new_artwork) is None
assert geometry() == idle_geometry
done = item_named("musicCanvasDone")
assert done.isVisible() and done.property("primary")
assert done.mapToScene(QPointF()).y() > new_artwork.mapToScene(QPointF()).y()
click(settings, settings.width() - 12)
assert fields.property("active")
choice_positions = []
for setting in ("composition", "cadence", "matte", "frame_finish", "matte_size"):
    label = item_named(f"musicCanvasChoiceLabel-{setting}")
    choice_button = item_named(f"musicCanvasChoice-{setting}")
    assert label.isVisible() and choice_button.isVisible()
    if setting in {"composition", "cadence", "matte"}:
        assert label.property("lineCount") == 1, (setting, label.width())
    label_center = label.mapToScene(label.boundingRect().center())
    choice_center = choice_button.mapToScene(choice_button.boundingRect().center())
    assert label_center.x() + label.width() / 2 <= choice_center.x() - choice_button.width() / 2
    assert abs(label_center.y() - choice_center.y()) <= 1
    choice_positions.append(choice_center.y())
assert choice_positions == sorted(choice_positions)
track_title = item_named("musicCanvasTrackTitle")
track_title_label = item_named("musicCanvasTrackTitleLabel")
assert track_title.property("checked")
assert track_title_label and track_title_label.isVisible()
assert track_title_label.mapToScene(QPointF()).x() < track_title.mapToScene(QPointF()).x()
assert track_title.height() >= 44
click(track_title, track_title.width() / 2)
assert not window.property("trackTitleEnabled") and not track_title.property("checked")
click(settings, 12)
assert not fields.property("active") and item_named("musicCanvasTrackTitle") is None
click(settings, settings.width() / 2)
composition = item_named("musicCanvasChoice-composition")
click(composition, composition.width() / 2)
selected = item_named("musicCanvasOption-composition-central")
assert selected.isVisible() and selected.property("iconName") == "checkmark"
window.setProperty("refreshing", True)
QTest.qWait(120)
assert selected.isVisible() and not selected.isEnabled() and not settings.isEnabled()
assert not item_named("musicCanvasListProgress").isVisible()
window.setProperty("refreshing", False)
QTest.qWait(120)
window.setProperty("detailsAvailable", False)
QTest.qWait(120)
assert not fields.property("active") and not settings.isVisible()
assert item_named("musicCanvasBack").isVisible() and item_named("musicCanvasRetry").isVisible()
assert not item_named("musicCanvasPreviewArea").isVisible() and not item_named("musicCanvasNewArtwork").isVisible()
window.setProperty("detailsAvailable", True)
QTest.qWait(120)
assert settings.isVisible() and fields.property("active")
composition = item_named("musicCanvasChoice-composition")
selected = item_named("musicCanvasOption-composition-central")
assert selected is not None and selected.isVisible()
click(selected, selected.width() / 2)
assert window.property("writes") == 0 and item_named("musicCanvasOption-composition-central") is None
cadence = item_named("musicCanvasChoice-cadence")
click(cadence, cadence.width() / 2)
assert item_named("musicCanvasOption-cadence-track").isVisible()
click(composition, composition.width() / 2)
assert item_named("musicCanvasOption-cadence-track") is None
QTest.keyClick(window, Qt.Key.Key_Escape)
QTest.qWait(120)
assert window.property("screenId") == "first" and window.property("writes") == 0
assert item_named("musicCanvasOption-composition-free") is None
click(composition, composition.width() / 2)
choice = item_named("musicCanvasOption-composition-free")
click(choice, choice.width() / 2)
assert window.property("writes") == 1 and window.property("composition") == "free"
assert composition.property("text") == "canvas_composition_free"
click(composition, composition.width() / 2)

# The shared footer must discard a press started on the previous screen.
requests = window.property("artworkRequests")
point = new_artwork.mapToScene(new_artwork.boundingRect().center()).toPoint()
QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
assert new_artwork.property("down")
window.setProperty("screenId", "second")
QTest.qWait(160)
QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
assert window.property("artworkRequests") == requests
assert not fields.property("active") and item_named("musicCanvasChoice-composition") is None
assert item_named("musicCanvasNewArtwork").isVisible()
click(new_artwork, new_artwork.width() / 2)
assert window.property("artworkRequests") == requests + 1
click(settings, settings.width() - 12)
assert fields.property("active")
assert item_named("musicCanvasOption-composition-free") is None
window.setProperty("setupRequired", True)
QTest.qWait(120)
geometry_input = item_named("musicCanvasGeometryInput-width")
geometry_input.setProperty("text", "1920")
geometry_scroll = item_named("musicCanvasScroll")
origin = geometry_scroll.property("originY")
input_y = geometry_input.mapToItem(geometry_scroll, QPointF()).y()
target = geometry_scroll.property("contentY") + input_y - geometry_scroll.height() + geometry_input.height() + 14
limit = origin + max(0, geometry_scroll.property("contentHeight") - geometry_scroll.height())
geometry_scroll.setProperty("contentY", min(limit, max(origin, target)))
QTest.qWait(100)
click(geometry_input, geometry_input.width() / 2)
panel = window.findChild(QObject, "sessionMusicCanvasPanel")
assert panel.property("input") == geometry_input
assert window.property("inputActivity") == 1
input_y = geometry_input.mapToItem(geometry_scroll, QPointF()).y()
assert 0 <= input_y and input_y + geometry_input.height() <= geometry_scroll.height()
QTest.keyClick(window, Qt.Key.Key_Tab)
QTest.qWait(120)
height_input = item_named("musicCanvasGeometryInput-height")
assert panel.property("input") == height_input
height_y = height_input.mapToItem(geometry_scroll, QPointF()).y()
assert 0 <= height_y and height_y + height_input.height() <= geometry_scroll.height()
digit = item_named("musicCanvasKeypad-4")
click(digit, digit.width() / 2)
assert height_input.property("text") == "4" and geometry_input.property("text") == "1920"
assert window.property("inputActivity") == 2
QTest.keyClick(window, Qt.Key.Key_Escape)
QTest.qWait(120)
assert panel.property("input") is None and panel.property("opened")
click(geometry_input, geometry_input.width() / 2)
hide_keypad = item_named("musicCanvasHideKeypad")
click(hide_keypad, hide_keypad.width() / 2)
assert panel.property("input") is None and panel.property("opened")
assert height_input.property("text") == "4" and geometry_input.property("text") == "1920"
click(geometry_input, geometry_input.width() / 2)
QTest.keyClick(window, Qt.Key.Key_Return)
QTest.qWait(120)
assert panel.property("input") is None
for field, value in (("width", "1920"), ("height", "1080")):
    geometry_label = item_named(f"musicCanvasGeometryLabel-{field}")
    geometry_input = item_named(f"musicCanvasGeometryInput-{field}")
    geometry_input.setProperty("text", value)
    assert geometry_label.isVisible() and geometry_label.property("text") == f"canvas_{field}"
    assert geometry_label.mapToScene(QPointF()).x() < geometry_input.mapToScene(QPointF()).x()
orientation = item_named("musicCanvasChoice-orientation")
assert orientation.property("text") == "canvas_portrait"
click(orientation, orientation.width() / 2)
landscape = item_named("musicCanvasOption-orientation-landscape")
click(landscape, landscape.width() / 2)
assert orientation.property("text") == "canvas_landscape"
assert item_named("musicCanvasOption-orientation-landscape") is None
assert not window.property("submittedOrientation") and window.property("writes") == 1
connect = item_named("musicCanvasConnect")
click(connect, connect.width() / 2)
assert window.property("submittedOrientation") == "landscape"
assert (window.property("submittedWidth"), window.property("submittedHeight")) == ("1920", "1080")
cleanup = item_named("musicCanvasCleanupRemote")
click(cleanup, cleanup.width() / 2)
forget = item_named("musicCanvasForget")
click(forget, forget.width() / 2)
confirm = item_named("musicCanvasConfirmForget")
assert confirm.isVisible() and window.property("forgets") == 0
cancel = item_named("musicCanvasCancelForget")
click(cancel, cancel.width() / 2)
assert not confirm.isVisible() and window.property("forgets") == 0
click(forget, forget.width() / 2)
before_escape = window.property("screenId")
QTest.keyClick(window, Qt.Key.Key_Escape)
QTest.qWait(120)
assert window.property("screenId") == before_escape and panel.property("opened")
assert not confirm.isVisible() and window.property("forgets") == 0
click(forget, forget.width() / 2)
click(confirm, confirm.width() / 2)
assert window.property("forgets") == 1 and window.property("forgotWithCleanup")
back = item_named("musicCanvasBack")
click(back, back.width() / 2)
assert not window.property("screenId") and item_named("musicCanvasScreenToggle").property("checked")
toggle = item_named("musicCanvasScreenToggle")
click(toggle, toggle.width() / 2)
assert not item_named("musicCanvasScreenToggle").property("checked") and window.property("screenToggles") == 2
assert done.isVisible()
click(done, done.width() / 2)
assert window.property("closes") == 1
panel.showCanvas()
QTest.qWait(120)
assert panel.property("opened")
QTest.keyClick(window, Qt.Key.Key_Escape)
QTest.qWait(250)
assert window.property("closes") == 2
