"""Verify that VibeCast lookup feedback and code follow the open form."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def visible_item(parent, name):
    if parent.objectName() == name and parent.isVisible():
        return parent
    for child in parent.childItems():
        match = visible_item(child, name)
        if match is not None:
            return match
    return None


width, config_path = int(sys.argv[1]), Path(sys.argv[2])
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
save_config(config_path, Config(
    language="nl", paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-fixture", screen_timeout_seconds=0,
    release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    log_file=str(config_path.with_suffix(".log")), active_profile_id="owner", explicit_profile_id="owner",
    active_profile_type="personal", active_profile_privacy_mode="private",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._backend_available = True
owner = backend.djSession
owner._loaded = True
owner._session = {"session_id": "fixture", "runtime_state": "active", "selected_mood": "groove"}
sender = {
    "available": True, "open": False, "busy": False, "status": "ready", "has_display": False,
    "has_share": False, "share_remaining": "", "display_active": False, "can_select_screen": True,
    "can_stop_screen": False, "can_disconnect_display": False,
}


def publish(**changes):
    sender.update(changes)
    owner.changed.emit()


def open_dialog():
    publish(open=True)
    return True


def resolve(action, code):
    assert action == "resolve" and len(code) == 6
    publish(status="loading", busy=True)
    return True


owner._vibecast.snapshot = sender.copy
owner._vibecast.open = open_dialog
owner._vibecast.action = resolve
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()
QTest.qWait(250)


def item(name):
    result = visible_item(window.contentItem(), name)
    assert result is not None, (width, name)
    return result


def click(name):
    button = item(name)
    assert button.isEnabled(), (width, name)
    assert QMetaObject.invokeMethod(button, "clicked", Qt.DirectConnection)
    QTest.qWait(120)


try:
    click("sessionToolbarVibeCast")
    code = item("sessionVibeCastCode")
    status = item("sessionVibeCastStatus")
    code.setProperty("text", "123456")
    click("sessionVibeCastResolve")
    progress = item("sessionVibeCastProgress")
    assert progress.property("running")
    assert code.isVisible() and code.property("text") == "123456" and not code.isEnabled()
    assert not item("sessionVibeCastResolve").isEnabled()
    publish(status="lookup_failed", busy=False)
    assert not progress.isVisible() and not progress.property("running")
    assert code.isEnabled()
    assert status.property("text") == backend.t("vibecast_lookup_failed")
    code.setProperty("text", "123457")
    assert status.property("text") == backend.t("vibecast_ready")
    click("sessionVibeCastResolve")
    publish(status="lookup_failed", busy=False)
    assert status.property("text") == backend.t("vibecast_lookup_failed")
    publish(can_select_screen=False, display_active=True, has_share=True)
    assert status.property("text") == backend.t("vibecast_display_active")
    assert item("sessionVibeCastTitle").property("text") == "VibeCast"
    assert not code.isVisible() and code.property("text") == ""
    publish(can_select_screen=True, display_active=False, has_share=False, status="ready")
    assert code.isVisible() and not item("sessionVibeCastResolve").isEnabled()
    publish(status="confirm", has_share=True)
    assert status.property("text") == backend.t("vibecast_confirm_existing")
    assert item("sessionVibeCastApprove").property("text") == "Dit scherm toestaan"
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
