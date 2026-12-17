"""Render the production composer perimeter with only in-memory demo mood changes."""

import math
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def wait_for(predicate):
    for _ in range(90):
        if predicate():
            return
        QTest.qWait(40)
    raise AssertionError("Composer did not reach expected visual state")


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", glass_enabled=True,
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock(side_effect=AssertionError("Offline composer probe must not use a worker"))
backend.enterDemoMode()
owner = backend.djSession
owner._demo_action("start", "chill")
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()

try:
    mark = window.findChild(QQuickItem, "sessionComposerMoodOutline")
    field = window.findChild(QQuickItem, "openSessionComposer")
    dock = window.findChild(QQuickItem, "sessionComposerDock")
    wait_for(lambda: mark.isVisible() and mark.property("available"))
    screen = dock.parentItem()
    idle_width = dock.width()
    expanded_width = dock.property("expandedWidth")
    assert 0 < idle_width < expanded_width
    loader = window.findChild(QObject, "sessionComposerLoader")
    assert loader is not None and (loader.property("item") is not None) == (width == 1200)
    draft = "A draft that remains editable"
    screen.setProperty("draft", draft)
    wait_for(lambda: dock.width() == expanded_width)
    assert field.property("contentItem").property("text") == screen.property("draft")
    assert QMetaObject.invokeMethod(field, "click")
    panel = window.findChild(QObject, "sessionComposerPanel")
    editor = window.findChild(QQuickItem, "sessionComposerInput")
    wait_for(lambda: panel.property("opened") and editor.property("activeFocus"))
    assert editor.property("text") == screen.property("draft") and dock.width() == expanded_width
    assert QMetaObject.invokeMethod(panel, "close")
    wait_for(lambda: not loader.property("panelVisible"))
    wait_for(lambda: (loader.property("item") is not None) == (width == 1200))
    assert field.property("contentItem").property("text") == screen.property("draft")
    screen.forceActiveFocus()
    send = next(control for control in field.parentItem().childItems() if control != field)
    assert send.isEnabled() and QMetaObject.invokeMethod(send, "click")
    wait_for(lambda: not screen.property("draft"))
    assert any(entry["text"] == draft for entry in owner._demo_flow)
    wait_for(lambda: dock.width() == idle_width)
    assert window.findChild(QQuickItem, "openSessionComposer") == field
    QTest.qWait(120)  # Let the row resize after the dock returns to its idle width.
    assert not mark.isEnabled()
    original_field = (field.isEnabled(), field.width(), field.height())
    original_send = (send.isEnabled(), send.width(), send.height())
    field_content = field.property("contentItem")
    original_hint = (field_content.property("text"), field_content.property("color"))

    def render(prefix):
        QTest.qWait(250)
        image = window.grabWindow()
        assert not image.isNull()
        if len(sys.argv) > 3:
            assert image.save(str(Path(sys.argv[3]) / f"composer-{prefix}-{width}.png"))
        p = mark.mapToScene(mark.boundingRect().topLeft())
        return [
            image.pixelColor(round((p.x() + mark.width() * x) * image.devicePixelRatio()),
                             math.floor(p.y() * image.devicePixelRatio()))
            for x in (0.25, 0.75)
        ]

    assert [mark.property(name).name() for name in ("leadingColor", "midColor", "trailingColor")] == [
        "#4da3ff", "#7b61ff", "#d184ff",
    ]
    chill = render("chill")
    assert chill[0] != chill[1]

    # The same composer reacts to the next published confirmed Session value
    # without recreating the view or changing its text/control geometry.
    owner._session["selected_mood"] = "energy"
    owner.changed.emit()
    wait_for(lambda: dock.property("confirmedMood") == "energy")
    assert [mark.property(name).name() for name in ("leadingColor", "midColor", "trailingColor")] == [
        "#ddff00", "#00b8ff", "#39ff78",
    ]
    energy = render("energy")
    assert energy[0] != energy[1] and energy[0] != chill[0] and energy[1] != chill[1]
    for mood, colors in (
        ("groove", ["#06c7ad", "#169bc8", "#10b981"]),
        ("party", ["#ff287f", "#aa38f5", "#f43dce"]),
    ):
        owner._session["selected_mood"] = mood
        owner.changed.emit()
        wait_for(lambda mood=mood: dock.property("confirmedMood") == mood)
        assert [mark.property(name).name() for name in ("leadingColor", "midColor", "trailingColor")] == colors
        left, right = render(mood)
        assert left != right
    assert (field.isEnabled(), field.width(), field.height()) == original_field, (field.width(), original_field)
    assert (send.isEnabled(), send.width(), send.height()) == original_send
    assert (field_content.property("text"), field_content.property("color")) == original_hint

    backend.cfg.glass_enabled = False
    backend.glassChanged.emit()
    wait_for(lambda: not mark.isVisible())
    neutral = render("opaque")
    assert neutral[0] != energy[0] and neutral[1] != energy[1]

    backend.cfg.glass_enabled = True
    backend.glassChanged.emit()
    window.setProperty("activeScreen", "askdj")
    wait_for(lambda: not mark.isVisible())
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
