"""Read back the standalone mood popout through native Qt pointer events."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_track_insight_mood_popout_points_to_its_toolbar_button(tmp_path, width):
    screen = tmp_path / "qt-mood-anchor-screen.json"
    screen.write_text(json.dumps({"screens": [{
        "name": "Pi test screen", "width": 1280, "height": 2048,
        "logicalDpi": 96, "logicalBaseDpi": 96,
    }]}))
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={screen}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, config_path):
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(config_path, Config(language="nl", glass_enabled=True,
                                   release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64"))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(config_path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend.enterDemoMode()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[1] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    window.resize(width, 720 if width == 720 else 1920)
    window.requestActivate()
    window.setProperty("splashVisible", False)
    window.setProperty("activeScreen", "trackinsight")

    def find(parent, name):
        if parent.isVisible() and parent.objectName() == name:
            return parent
        return next((found for child in parent.childItems() if (found := find(child, name))), None)

    def shown(name):
        return find(window.contentItem(), name)

    def wait_for(check):
        for _ in range(90):
            if found := check():
                return found
            QTest.qWait(20)
        raise AssertionError("Native Track Insight popout did not settle")

    def tap(item):
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         item.mapToScene(item.boundingRect().center()).toPoint())

    try:
        wait_for(lambda: window.isActive() and shown("launchSplash") is None)
        control = wait_for(lambda: shown("trackInsightVisualMoodToggle"))
        assert control.isEnabled() and window.property("trackInsightVisualMood") == "groove"
        tap(control)
        option = wait_for(lambda: shown("trackInsightVisualMood-chill"))
        QTest.qWait(230)
        if directory := os.getenv("DJCONNECT_PI_MOOD_ANCHOR_SNAPSHOT_DIR"):
            assert window.grabWindow().save(str(Path(directory) / f"track-insight-mood-{width}.png"))
        pointer = shown("trackInsightVisualMoodPointer")
        assert pointer is not None, "Track Insight mood popout has no pointing treatment"
        assert pointer.property("edge") == "top"
        tip = pointer.mapToScene(QPointF(pointer.width() / 2, 1))
        anchor = control.mapToScene(QPointF(control.width() / 2, control.height()))
        assert abs(tip.x() - anchor.x()) <= 2, (width, tip, anchor)
        assert abs(tip.y() - anchor.y()) <= 4, (width, tip, anchor)
        tap(option)
        wait_for(lambda: shown("trackInsightVisualMood-chill") is None)
        assert window.property("trackInsightVisualMood") == "chill"
        tap(control)
        wait_for(lambda: shown("trackInsightVisualMoodPointer"))
        QTest.keyClick(window, Qt.Key_Escape)
        wait_for(lambda: shown("trackInsightVisualMoodPointer") is None)
        assert window.property("trackInsightVisualMood") == "chill"
        assert app is not None
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]))
