"""Verify first Track Insight request, timeout and retry through the native page."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_track_insight_pending_stays_readable_with_full_hero(tmp_path, width):
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, path):
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config
    from djconnect_pi.ha import Playback

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(path, Config(language="nl", paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
                             release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
                             active_profile_id="original-owner", active_profile_type="personal",
                             music_backend="spotify_direct", music_backend_available=True))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend._set_backend_available(True)
    backend.playback = Playback(title="Fixture song", artist="Fixture artist", album="Fixture album",
                                uri="spotify:track:0000000000000000000001", has_playback=True,
                                is_playing=True, duration_ms=280000)
    backend._track_insight_recovery_after = None
    backend._run = Mock()
    # The fixture has already resolved its read capability. Do not query HA.
    backend._needs_track_insight_capabilities = Mock(return_value=False)
    backend._uses_current_track_insight = Mock(return_value=False)
    backend.client.track_insight = Mock(return_value={
        "track": {"title": "Fixture song", "artist": "Fixture artist"},
        "analysis": {"summary": "Track Insight fixture analysis", "genre": "alternative metal"},
    })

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
        return next((child for control in parent.childItems() if (child := find(control, name))), None)

    def shown(name):
        return find(window.contentItem(), name)

    def wait_for(check):
        for _ in range(90):
            if found := check():
                return found
            QTest.qWait(20)
        raise AssertionError("Native Track Insight pending layout did not settle")

    def y(item, bottom=False):
        return item.mapToScene(QPointF(0, item.height() if bottom else 0)).y()

    try:
        wait_for(lambda: window.isActive() and shown("launchSplash") is None)
        wait_for(lambda: backend.trackInsightLoading)
        hero = wait_for(lambda: shown("trackInsightSubjectHero"))
        motion = wait_for(lambda: shown("trackInsightHeroMotionArea"))
        nav = wait_for(lambda: shown("bottomNavigationOverlay"))
        refresh = wait_for(lambda: shown("trackInsightRefresh"))
        assert refresh.property("loading") and not refresh.isEnabled()
        assert hero.property("motionActive")
        if width == 720:
            pending = wait_for(lambda: shown("trackInsightHeroPending"))
            wait_for(lambda: pending.height() > 0 and y(hero) < y(pending) < y(pending, True) < y(nav))
            assert hero.height() >= 490 and motion.height() >= 108
            assert shown("trackInsightAnalyze") is None
        else:
            assert shown("trackInsightHeroPending") is None
            pending = wait_for(lambda: shown("trackInsightAnalyze"))
            wait_for(lambda: pending.height() > 0 and y(pending, True) < y(nav))
            assert pending.property("busy")
        print(f"{width}: hero {hero.height():.0f}px, motion {motion.height():.0f}px, "
              f"pending bottom y={y(pending, True):.0f}, navigation starts y={y(nav):.0f}")
        if directory := os.getenv("DJCONNECT_PI_TRACK_PENDING_SNAPSHOTS"):
            assert window.grabWindow().save(str(Path(directory) / f"track-pending-{width}.png"))

        # Fail the held request through the real request-lifecycle path.
        first = backend._track_insight_request
        backend._fail_pending_track_insight(first)
        retry = wait_for(lambda: shown("trackInsightRetry"))
        assert retry.isEnabled() and not backend.trackInsightLoading
        assert shown("trackInsightHeroPending") is None
        wait_for(lambda: retry.height() > 0 and 0 < y(retry) < y(retry, True) < y(nav))
        QTest.mouseClick(window, Qt.LeftButton,
                         pos=retry.mapToScene(retry.boundingRect().center()).toPoint())
        wait_for(lambda: backend.trackInsightLoading)
        assert backend._track_insight_request is not first
        queued = backend._run.call_args
        queued.args[1]()
        queued.kwargs["done"]()
        backend.client.track_insight.assert_called_once_with(backend.playback, force_refresh=True)
        analysis = wait_for(lambda: shown("trackInsightAnalysisText"))
        assert analysis.property("text") == "Track Insight fixture analysis"
        assert not backend.trackInsightLoading and shown("trackInsightHeroPending") is None
        assert shown("trackInsightRetry") is None
        assert app is not None
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]))
