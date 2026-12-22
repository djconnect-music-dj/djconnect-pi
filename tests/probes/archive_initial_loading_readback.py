"""Verify first archive loading and temporary recovery in the native reader."""

import json
import sys
from datetime import UTC, datetime, timedelta
from inspect import getclosurevars
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import HISTORY_TEMPORARY_UNAVAILABLE, SessionError

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    active_profile_id="owner", explicit_profile_id="owner", active_profile_type="personal",
    active_profile_privacy_mode="private",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession
owner.transport.capabilities = Mock(return_value={
    "capabilities": {"session_conversation_history": True},
    "contract_versions": {"session_history_entries": 2},
})
tail = json.loads((Path(__file__).resolve().parents[1] /
                   "fixtures/session_core/retention-v2-touch.json").read_text())["tail_window"]
now = datetime.now(UTC)
tail["session"].update(read_only=True, lifecycle_status="ENDED", ended_at=now.isoformat(),
                       started_at=(now - timedelta(hours=1)).isoformat(),
                       created_at=(now - timedelta(hours=1)).isoformat())
for entry in tail["entries"]:
    entry["retained_until"] = (now + timedelta(days=1)).isoformat()
owner.transport.history = Mock(return_value={
    "success": True, "schema_version": 2, "history_contract_version": 2,
    "revision": "history-fixture", "retention_days": 1, "retention_revision": 1, "next_cursor": None,
    "sessions": [tail["session"]],
})
owner.transport.timeline = Mock(return_value=tail)

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "more")
window.requestActivate()


def wait_for(predicate):
    for _ in range(120):
        if result := predicate():
            return result
        QTest.qWait(30)
    raise AssertionError(("Archive did not reach expected state", backend.djSession.state.get("error")))


def visible(name):
    item = window.findChild(QObject, name)
    return item if item and item.property("visible") else None


def complete_read(action):
    for submission in reversed(backend._session_executor.submit.call_args_list):
        worker = submission.args[0]
        if getclosurevars(worker).nonlocals.get("action") == action:
            worker()
            return
    raise AssertionError(f"Missing queued {action} read")


try:
    wait_for(lambda: window.findChild(QObject, "launchSplash") and not visible("launchSplash"))
    button = wait_for(lambda: visible("openSessionArchive"))
    point = button.mapToScene(button.boundingRect().center()).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(40)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    wait_for(lambda: window.property("activeScreen") == "history")
    wait_for(lambda: backend.djSession.busy)
    wait_for(lambda: visible("sessionArchiveInitialLoading"))
    assert not visible("sessionHistoryBusy"), "Initial history read also shows the generic busy indicator"

    complete_read("history")
    wait_for(lambda: owner.archiveRows and not owner.busy)
    owner.openSaved(tail["session"]["session_id"])
    complete_read("timeline")
    start = wait_for(lambda: visible("sessionSavedStartTime"))
    history_rows = wait_for(lambda: visible("sessionHistoryRows"))
    rows = history_rows.property("count")
    assert rows > 1

    owner.transport.timeline.side_effect = SessionError("unavailable", HISTORY_TEMPORARY_UNAVAILABLE)
    owner.refreshSaved("", True)
    complete_read("timeline_refresh")
    retry = wait_for(lambda: visible("sessionArchiveRetry"))
    assert retry.isEnabled() and start.isVisible()
    assert history_rows.property("count") == rows
    assert retry.property("text") == backend.t("session_archive_retry")

    newest = tail["entries"][-1]
    anchor = {**tail, "window": "anchor", "anchor_entry_id": newest["entry_id"],
              "scanned_order_min": newest["order"], "entries": [newest]}
    owner.transport.timeline.side_effect = lambda *args, **kwargs: (
        anchor if kwargs.get("window") == "anchor" else tail)
    assert QMetaObject.invokeMethod(retry, "click")
    wait_for(lambda: owner.busy)
    complete_read("timeline_refresh")
    wait_for(lambda: not visible("sessionArchiveRetry"))
    assert start.isVisible() and history_rows.property("count") == rows
    assert owner.state["timeline"]["window"] == "tail"
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
