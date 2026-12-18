"""Native readback: page backdrop drift follows the route that presents it."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def wait_for(predicate):
    for _ in range(100):
        if predicate():
            return
        QTest.qWait(20)
    raise AssertionError("Page background did not settle")


def main():
    width, path = int(sys.argv[1]), Path(sys.argv[2])
    wide = width == 1200
    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(path, Config(
        paired=False, device_token="fixture", ha_url="https://fixture.invalid",
        release_profile="pi5-arm64" if wide else "pi-zero-2w-arm64",
        log_file=str(path.with_suffix(".log")),
    ))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    engine = QQmlApplicationEngine()
    errors = []
    engine.warnings.connect(lambda warnings: errors.extend(warning.toString() for warning in warnings))
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    try:
        window.resize(width, 1920 if wide else 720)
        window.setProperty("splashVisible", False)

        def background(name):
            panel = window.findChild(QObject, name)
            if panel is None:
                return None
            return next((child for child in panel.children()
                         if child.metaObject().className().startswith("AppBackground")), None)

        # The wide route keeps its children alive when hidden, whereas the compact
        # loader destroys them. Neither can animate a hidden backdrop.
        wait_for(lambda: background("pairingPanel"))
        now = background("pairingPanel")
        animations = [obj for obj in now.findChildren(QObject)
                      if obj.metaObject().className() == "QQuickSequentialAnimation"]
        assert len(animations) == 7
        drift = next(obj.parent() for obj in animations if obj.parent().property("driftX") is not None)
        assert drift.property("driftX") is not None
        before = drift.property("driftX")
        if wide:
            wait_for(lambda: all(obj.property("running") for obj in animations))
            # The software renderer on a busy runner may not deliver a frame
            # within 200 ms. Require actual motion within the bounded Qt loop.
            wait_for(lambda: drift.property("driftX") != before)
            backend.setReduceMotion(True)
            assert not any(obj.property("running") for obj in animations)
            before = drift.property("driftX")
            QTest.qWait(250)
            assert drift.property("driftX") == before
            backend.setReduceMotion(False)
            wait_for(lambda: drift.property("driftX") != before)
        else:
            QTest.qWait(200)
            assert not any(obj.property("running") for obj in animations)
            assert drift.property("driftX") == before
        backend.cfg.paired = True
        backend.pairedChanged.emit()
        window.setProperty("activeScreen", "session")
        if wide:
            wait_for(lambda: not now.property("visible"))
            assert not any(obj.property("running") for obj in animations)
            before = drift.property("driftX")
            QTest.qWait(200)
            assert drift.property("driftX") == before
            backend.cfg.paired = False
            backend.pairedChanged.emit()
            wait_for(lambda: now.property("visible"))
            assert background("pairingPanel") is now
            wait_for(lambda: all(obj.property("running") for obj in animations))
            wait_for(lambda: drift.property("driftX") != before)
        else:
            wait_for(lambda: background("pairingPanel") is None)
        assert not errors, errors
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()
        delete(backend)
        app.processEvents()


if __name__ == "__main__":
    main()
