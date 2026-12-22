"""Verify first Track Insight request, timeout and retry through the native page."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_track_insight_pending_stays_readable_with_full_hero(tmp_path, width):
    display = tmp_path / "offscreen.json"
    display.write_text(json.dumps({"screens": [{"width": 1200, "height": 1920}]}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={display}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, path):
    from dataclasses import replace
    from time import monotonic
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config
    from djconnect_pi.expiry_clock import ExpiryClock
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
    backend._uses_current_track_insight = Mock(return_value=True)
    wall_clock = [1000.0]
    backend.djSession._clock = ExpiryClock(lambda: wall_clock[0], lambda: 0)

    def insight_for(playback, observation, summary, *, expiry):
        return {
            "success": True,
            "subject": {"schema_version": 1, "mode": "current", "media_identity": playback.uri,
                        "observation_id": observation, "expires_in": 20, "expires_at": expiry},
            "track": {"title": playback.title, "artist": playback.artist},
            "analysis": {"summary": summary, "genre": "alternative metal"},
        }

    analysis_body = " A descriptive sentence about the current track." * 25
    initial_summary = "Track Insight fixture analysis." + analysis_body
    replacement_summary = "Replacement fixture analysis." + analysis_body
    backend.client.current_track_insight = Mock(return_value=insight_for(
        backend.playback, "first", initial_summary, expiry=1020,
    ))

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
        assert shown("trackInsightSubjectAlbum") is None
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
        backend.client.current_track_insight.assert_called_once_with(force_refresh=True)
        analysis = wait_for(lambda: shown("trackInsightAnalysisText"))
        assert analysis.property("text") == initial_summary
        assert shown("trackInsightSubjectAlbum") is None
        assert not backend.trackInsightLoading and shown("trackInsightHeroPending") is None
        assert shown("trackInsightRetry") is None
        assert wait_for(lambda: refresh.isEnabled() and not refresh.property("loading"))
        share = wait_for(lambda: shown("trackInsightShareOpen"))
        assert share.isEnabled()

        viewport = shown("trackInsightScroll").property("contentItem")
        reading_y = None
        if width == 720:
            wait_for(lambda: viewport.property("contentHeight") > viewport.property("height") + 240)
            viewport.setProperty("contentY", 240)
            reading_y = y(analysis)
            assert 0 < reading_y < y(nav)

        wall_clock[0] = 1021.0
        backend._expire_track_insight()
        assert not backend.trackInsightText
        wait_for(lambda: backend.trackInsightLoading)
        stale = backend._run.call_args
        replacement = Playback(title="Replacement song", artist="Replacement artist",
                               uri="spotify:track:0000000000000000000002", has_playback=True,
                               is_playing=True, duration_ms=240000)
        backend.client.current_track_insight.return_value = insight_for(
            replacement, "second", replacement_summary, expiry=1040,
        )
        backend._apply_playback(replacement)
        wait_for(lambda: backend.trackInsightLoading and backend._run.call_args is not stale)
        next_request = backend._run.call_args
        stale.args[1]()
        stale.kwargs["done"]()
        assert backend.trackInsightLoading and not backend.trackInsightText
        backend.client.current_track_insight.assert_called_once_with(force_refresh=True)
        next_request.args[1]()
        next_request.kwargs["done"]()
        analysis = wait_for(lambda: shown("trackInsightAnalysisText"))
        assert analysis.property("text") == replacement_summary
        assert not backend.trackInsightLoading and backend.client.current_track_insight.call_count == 2
        assert shown("trackInsightHeroPending") is None and shown("trackInsightRetry") is None
        if reading_y is not None:
            wait_for(lambda: abs(y(analysis) - reading_y) < 3)
            viewport.setProperty("contentY", viewport.property("originY"))
        else:
            assert viewport.property("atYBeginning")

        ambient = wait_for(lambda: shown("trackInsightAmbient"))
        assert ambient.height() >= hero.height() * 0.8, (width, ambient.height(), hero.height())
        artwork = shown("trackInsightArtworkFrame")
        assert y(ambient) <= y(artwork) < y(artwork, True) < y(ambient, True)
        assert y(ambient) < y(motion) and y(motion, True) <= y(ambient, True) + 2
        assert shown("trackInsightAmbientRibbon").height() <= 288
        grab = ambient.grabToImage()
        pixels = wait_for(lambda: image if not (image := grab.image()).isNull() else None)
        assert pixels.pixelColor(pixels.width() // 3, pixels.height() // 4).alpha() > 0
        assert refresh.isEnabled() and shown("trackInsightShareOpen").isEnabled()
        more = shown("appTab-more")
        QTest.mouseClick(window, Qt.LeftButton,
                         pos=more.mapToScene(more.boundingRect().center()).toPoint())
        wait_for(lambda: window.property("activeScreen") == "more" and not shown("trackInsightAmbient"))
        if width == 720:
            # A request queued in Insight can legitimately complete after leaving
            # that page. It must not stop independently qualified playback ticks.
            playing = replace(replacement, progress_ms=12_250, output_device_id="fixture-speaker",
                              output_device_active=True)
            backend._apply_playback(playing)
            def assert_progress_survives(route, slider_name):
                window.setProperty("activeScreen", "trackinsight")
                backend.refreshTrackInsight()
                wait_for(lambda: backend.trackInsightLoading)
                held = backend._run.call_args
                assert held.kwargs["executor"] is backend._track_insight_executor
                window.setProperty("activeScreen", route)
                slider = wait_for(lambda: shown(slider_name))
                backend._compactProgressReady.emit(playing, backend._about_music_scope(), monotonic())
                wait_for(lambda: slider.property("value") > playing.progress_ms)
                held.args[1]()
                held.kwargs["done"]()
                assert backend.trackInsightText == replacement_summary
                assert not backend.trackInsightLoading and backend._track_insight_expiry_timer.isActive()
                last = slider.property("value")
                assert backend._compact_progress_timer.isActive(), f"{route} ticker stopped after Insight success"
                wait_for(lambda: slider.property("value") > last)
                assert backend.positionMilliseconds == playing.progress_ms
                before_expiry = slider.property("value")
                backend._expire_track_insight()  # Early wake reschedules without stopping the progress ticker.
                wait_for(lambda: slider.property("value") > before_expiry)
                assert backend._track_insight_expiry_timer.isActive()

                return slider

            assert_progress_survives("now", "nowPlaybackProgress")
            slider = assert_progress_survives("control", "controlPlaybackProgress")

            wall_clock[0] = 1041.0
            before_expiry = slider.property("value")
            backend._expire_track_insight()
            assert not backend.trackInsightText and not backend._track_insight_expiry_timer.isActive()
            wait_for(lambda: slider.property("value") > before_expiry)
        assert app is not None
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]))
