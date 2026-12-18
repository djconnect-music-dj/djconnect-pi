"""Verify that asking about a saved entry opens the active session composer."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def visible_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    return next((match for child in parent.childItems() if (match := visible_item(child, name))), None)


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend.enterDemoMode()
owner = backend.djSession
owner._demo_action("start", "chill")
owner._append_demo_entry("dj_moment", "An archived contribution")
owner._demo_action("end", None)
owner._demo_action("start", "energy")
archive_id, = owner._demo_archives
for entry in owner._demo_archives[archive_id]["entries"]:
    entry["retained_until"] = "2099-01-01T00:00:00Z"

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "more")
window.requestActivate()
splash = window.findChild(QObject, "launchSplash")
assert splash is not None


def expect(name):
    for _ in range(120):
        found = visible_item(window.contentItem(), name)
        if found is not None:
            return found
        QTest.qWait(50)
    raise AssertionError((name, window.property("activeScreen")))


try:
    for _ in range(120):
        if not splash.property("visible"):
            break
        QTest.qWait(50)
    assert not splash.property("visible")
    window.setProperty("activeScreen", "history")
    expect("djSessionScreen")
    owner._demo_action("timeline", archive_id)
    expect("sessionSavedStartTime")
    ask = expect("sessionRetainedAskAbout")
    card = ask.parentItem()
    while card is not None and not card.property("entry"):
        card = card.parentItem()
    row = card.property("entry")
    assert row["session_id"] != owner.active_session_id()
    assert card.property("canAsk") and not card.property("selectionBusy")
    assert QMetaObject.invokeMethod(card, "askAboutEntry")
    QTest.qWait(250)
    loader = window.findChild(QObject, "sessionComposerLoader")
    panel = loader.property("item")
    print(width, "route", window.property("activeScreen"), "popup", loader.property("panelVisible"),
          "selection", bool(owner.state["selection"]), flush=True)
    assert window.property("activeScreen") == "session"
    assert panel is not None and panel.property("opened")
    assert owner.state["selection"]["entry_id"] == row["entry_id"]
    assert owner.state["selection"]["session_id"] == row["session_id"]
    assert not owner.questionBusy
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
