"""Verify Moments from the idle avatar after Flow already has contributions."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.requested_moments import ACTION_OPERATIONS, READ_OPERATIONS
from djconnect_pi.session_transport import SessionBinding


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def find_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if match := find_item(child, name):
            return match
    return None


try:
    QTest.qWait(1200)
    sid = "fixture-idle"
    owner._session = {
        "session_id": sid, "runtime_state": "active", "selected_mood": "groove",
        "broadcast": {
            "session": {"session_id": sid, "runtime_state": "active"},
            "native_delivery": {"schema_version": 1, "session_id": sid, "revision": "fixture",
                "revocation_scope": "session", "current_moment_id": None, "current_silence_moment_id": None},
        },
    }
    owner._caps = {"ask_dj_moments": {"available": True, "contract_version": 1,
                                     "owner_only": True, "client_types": ["raspberry_pi"]}}
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._loaded = True
    owner._retained_flow = [{
        "kind": "dj_moment", "entry_id": "retained-fixture", "session_id": sid, "order": 1,
        "text": "Bewaarde bijdrage", "title": "Bewaarde bijdrage",
        "occurred_at": "2026-12-07T18:00:00Z", "retained_until": "9999-01-01T00:00:00Z",
    }]
    owner.changed.emit()
    QTest.qWait(200)
    assert owner.state["current_moment_idle"] and not owner.state["playback"].get("item_id")
    assert owner.state["retained_flow"] and owner.requestedMoments.available
    avatar = find_item(window.contentItem(), "sessionWaitingAvatar")
    assert avatar is not None and avatar.property("momentsAvailable"), "Idle avatar missing with retained Flow"
    owner.transport.moments_context = Mock(return_value={
        "success": True, "ask_dj_moments": owner._caps["ask_dj_moments"], "operation_epoch": "fixture-epoch",
        "read_operations": sorted(READ_OPERATIONS), "http_operations": sorted(ACTION_OPERATIONS),
    })
    owner.transport.moments_read = Mock(return_value={
        "success": True, "contract_version": 1, "session_id": sid,
        "types": [{"type_id": "session", "moment_type": "session", "order": 0, "available": True,
                   "label": {lang: "Over de sessie" for lang in ("nl", "de", "en", "es", "fr")},
                   "subject": {"subject_ref": "fixture-session", "title": "Sessie"}}],
    })
    backend._session_executor.submit.reset_mock()
    point = avatar.mapToScene(QPointF(avatar.width() / 2, avatar.height() / 2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(400)
    backend._session_executor.submit.assert_called_once()
    backend._session_executor.submit.call_args.args[0]()
    QTest.qWait(170)
    offered = find_item(window.contentItem(), "sessionRequestedMoment-session")
    assert offered is not None and offered.isEnabled()
    owner._caps = {}
    owner.changed.emit()
    QTest.qWait(170)
    assert find_item(window.contentItem(), "sessionWaitingAvatar") is None
    assert find_item(window.contentItem(), "sessionRequestedMoment-session") is None
    print(f"PASS width {width}: idle avatar opens the offered Moments and withdraws with admission")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
