"""Offline native Horizon playback, viewport motion and operator-scope readback."""

import json
import socket
import sys
from copy import deepcopy
from pathlib import Path
from time import process_time
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.expiry_clock import ExpiryClock
from djconnect_pi.session_projection import timestamp
from djconnect_pi.session_transport import SessionBinding


def wait_for(predicate):
    for _ in range(90):
        if result := predicate():
            return result
        QTest.qWait(20)
    raise AssertionError("Native Horizon state did not settle")


def main():
    width, path = int(sys.argv[1]), Path(sys.argv[2])
    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(path, Config(
        language="nl", glass_enabled=True, paired=True, device_token="fixture", ha_url="https://fixture.invalid",
        device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
        explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
        music_backend="spotify_direct", music_backend_available=True, session_refresh_seconds=60,
        release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
        log_file=str(path.with_suffix(".log")),
    ))

    def no_network(*_args, **_kwargs):
        raise AssertionError("No egress in Horizon viewport fixture")

    socket.socket.connect = no_network
    socket.socket.connect_ex = no_network
    socket.create_connection = no_network
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend._set_backend_available(True)
    owner = backend.djSession
    owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
    owner._bootstrap_owner = "owner"
    owner._bootstrap_private = True
    owner._loaded = True
    fixture_file = Path(__file__).resolve().parents[1] / "fixtures/session_core/forecast-transport-v1.json"
    frame = json.loads(fixture_file.read_text())[0]
    snapshot = deepcopy(frame["reconnect"]["snapshot"])
    forecast = deepcopy(frame["owner_read"]["forecast"])
    # Bounded contract-valid longer prose to make the wide route scrollable, too.
    for section in forecast["sections"]:
        if section["id"] != "current":
            section["text"] = ("De volgende muzikale richting blijft afhankelijk van beschikbare context. " * 52).strip()
    snapshot["session_forecast"] = forecast
    owner._session = {**snapshot["session"], "broadcast": snapshot, "dj_persona": frame["persona"],
                      "persona_revision": 0, "session_direction": snapshot["planner"]["session_direction"]}
    owner._caps = {"capabilities": {"session_forecast": True}, "contract_versions": {"session_forecast": 1}}
    clock = [timestamp(forecast["issued_at"]) + 0.001]
    owner._clock = ExpiryClock(lambda: clock[0], lambda: 0)

    def publish():
        owner._forecast.receive(owner._session, owner._caps, clock[0], owner_scope=owner._forecast_owner_scope(),
                                preserve_transport=True)
        owner.changed.emit()

    publish()
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda incoming: warnings.extend(error.toString() for error in incoming))
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    try:
        window.resize(width, 720 if width == 720 else 1920)
        window.setProperty("splashVisible", False)
        window.setProperty("activeScreen", "session")
        window.requestActivate()

        def find(parent, name):
            if parent.isVisible() and parent.objectName() == name:
                return parent
            return next((found for child in parent.childItems() if (found := find(child, name))), None)

        def item(name):
            return find(window.contentItem(), name)

        def tap(name):
            # The compact mode strip remounts when switching back to Flow.
            # Wait for the new layout before mapping the tap into the window.
            frames = QSignalSpy(window.frameSwapped)
            window.update()
            wait_for(lambda: frames.count() > 0)
            control = wait_for(lambda: item(name))
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, control.mapToScene(control.boundingRect().center()).toPoint())

        wait_for(lambda: window.isActive() and item("launchSplash") is None)
        tap("sessionForecastMode")
        banner = wait_for(lambda: item("sessionHorizonBanner"))
        notice = wait_for(lambda: item("sessionForecastNotice"))
        assert notice.property("text") == "Een richting voor de komende minuten"
        current = wait_for(lambda: item("sessionForecastSection-current"))
        guidance = wait_for(lambda: item("sessionForecastSection-guidance"))
        target = wait_for(lambda: item("sessionForecastSection-aim"))
        view = item("sessionForecastScroll").property("contentItem")
        wait_for(lambda: view.height() > 0 and view.property("contentHeight") > view.height() + 400)
        banner_phase = banner.parentItem()
        count = [0]

        def updated():
            count[0] += 1

        banner_phase.phaseChanged.connect(updated)

        def position_sample():
            count[0] = 0
            start = process_time()
            for _ in range(4):
                snapshot["playback"]["position_ms"] += 1_000
                publish()
                QTest.qWait(120)
            assert all(item(name) is original for name, original in (
                ("sessionForecastSection-current", current), ("sessionForecastSection-guidance", guidance),
                ("sessionForecastSection-aim", target)))
            return count[0], round(1000 * (process_time() - start), 1)

        visible = position_sample()
        assert visible[0] > 4
        initial_y = view.property("contentY")
        visible_bottom = banner.mapToItem(view, QPointF(0, banner.height())).y()
        view.setProperty("contentY", initial_y + visible_bottom - banner.height() / 2)
        assert banner.mapToItem(view, QPointF()).y() < 0
        assert banner.mapToItem(view, QPointF(0, banner.height())).y() > 0
        assert position_sample()[0] > 4
        view.setProperty("contentY", initial_y + 420)
        wait_for(lambda: banner.mapToItem(view, QPointF(0, banner.height())).y() <= 0)
        phase = banner_phase.property("phase")
        hidden = position_sample()
        print(f"{width}: visible {visible}, clipped {hidden}, no cards remounted", flush=True)
        assert hidden[0] == 0 and banner_phase.property("phase") == phase
        view.setProperty("contentY", initial_y)
        wait_for(lambda: banner_phase.property("phase") != phase)
        assert position_sample()[0] > 4

        tap("sessionFlowMode")
        wait_for(lambda: not isValid(banner))
        assert not owner._forecast_visible
        current_sections = owner.screenState["forecast"]["sections"]
        assert len(current_sections) == 3  # UI release never destroys the admitted forecast.
        tap("sessionForecastMode")
        reopened = wait_for(lambda: item("sessionHorizonBanner"))
        assert owner._forecast_visible and reopened is not banner
        assert wait_for(lambda: abs(reopened.property("motionOffset")) > 0)
        clock[0] = timestamp(forecast["valid_until"]) + 0.001
        publish()
        wait_for(lambda: item("sessionForecastSection-current") is None)
        assert not owner.screenState["forecast"]["sections"]
        assert item("sessionHorizonBanner") is reopened
        assert not warnings, warnings

    finally:
        delete(window)
        delete(engine)
        backend.shutdown()
        delete(backend)
        app.processEvents()


if __name__ == "__main__":
    main()
