"""Exercise Ask DJ recovery after reconnection and screen wake in the real Pi shell."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    active_profile_id="fixture", screen_timeout_seconds=30,
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)

engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "askdj")
window.requestActivate()

try:
    QTest.qWait(250)
    assert window.isActive() and not window.property("screenBlanked")
    window.setProperty("askDjDraft", "Vraag in voorbereiding")

    backend._set_ask_dj_busy(True)
    backend._set_backend_available(False)
    backend._set_backend_available(True)
    QTest.qWait(80)
    assert not backend._ask_dj_history_loading

    backend._set_ask_dj_busy(False)
    QTest.qWait(100)
    assert backend._ask_dj_history_loading and backend.askDjDestinationLoading
    assert window.property("askDjDraft") == "Vraag in voorbereiding"
    backend._question_executor.submit.assert_not_called()

    queued_reads = backend._executor.submit.call_count
    backend._apply_ask_dj_context_rows(
        backend._private_read_context(), backend._ask_dj_context_request, ("session", [], ""),
    )
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)
    QTest.qWait(100)
    assert backend._executor.submit.call_count == queued_reads

    previous_request = backend._ask_dj_context_request
    window.setProperty("screenBlanked", True)
    QTest.qWait(100)
    assert backend._ask_dj_context_request is None
    assert not backend._ask_dj_history_loading
    window.setProperty("screenBlanked", False)
    QTest.qWait(100)
    assert backend._ask_dj_history_loading and backend.askDjDestinationLoading
    assert backend._ask_dj_context_request is not previous_request
    backend._apply_ask_dj_context_rows(
        backend._private_read_context(), previous_request, ("stale-session", [], ""),
    )
    assert backend.askDjDestinationLoading
    assert window.property("askDjDraft") == "Vraag in voorbereiding"
    backend._question_executor.submit.assert_not_called()
    backend._ask_dj_history_loading = False
    backend._set_ask_dj_busy(False)

    backend._set_backend_available(False)
    window.setProperty("activeScreen", "session")
    QTest.qWait(100)
    backend._set_backend_available(True)
    QTest.qWait(100)
    assert not backend._ask_dj_history_loading
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
