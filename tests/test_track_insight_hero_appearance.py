"""Actual Pi Main.qml hero: visual playback scene without invented analysis."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", [720, 1200])
def test_qml_unmeasured_track_insight_hero_motion_and_artwork(width, tmp_path):
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, config_path):
    from hashlib import sha256
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QPointF, QTimer
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QSignalSpy, QTest
    from shiboken6 import delete, isValid

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config
    from djconnect_pi.ha import Playback

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(config_path, Config(
        language="nl", paired=True, device_token="fixture", ha_url="https://fixture.invalid",
        device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
        explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
        release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
        music_backend="spotify_direct", music_backend_available=True,
    ))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(config_path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend._set_backend_available(True)

    image_path = config_path.with_suffix(".png")
    image = QImage(256, 256, QImage.Format.Format_RGB32)
    image.fill(QColor("#27bc47"))
    assert image.save(str(image_path))
    backend.playback = Playback(title="Fixture track", artist="Fixture artist", album="Fixture album",
                                uri="spotify:track:0000000000000000000001", has_playback=True,
                                is_playing=True, progress_ms=70_000, duration_ms=280_000)
    backend._track_insight_recovery_after = None
    payload = {"track": {"title": "Fixture track", "artist": "Fixture artist", "album": "Fixture album"},
               "analysis": {"basis": "qualified_credit_and_interpretation_v1",
                            "measured_audio": False, "summary": "No audio measurement.",
                            **{section: [f"{i + 1}. " + "Fixture detail for this section. " * 46
                                         for i in range(8)]
                               for section in ("production_notes", "instrumentation", "arrangement_notes", "listening_cues")}}}
    backend._apply_track_insight_data(payload)
    assert backend.trackInsightAudioNotice and backend.trackInsightVisualizer == {}
    assert backend.trackInsightPlaybackAvailable and backend.trackInsightMatchesPlayback

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[1] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    window.resize(width, 720 if width == 720 else 1920)
    window.setProperty("splashVisible", False)
    window.setProperty("activeScreen", "trackinsight")
    window.requestActivate()

    def find(name):
        def visit(parent):
            if parent.objectName() == name and parent.isVisible():
                return parent
            return next((item for child in parent.childItems() if (item := visit(child))), None)
        return visit(window.contentItem())

    def wait_for(check):
        for _ in range(65):
            if result := check():
                return result
            QTest.qWait(30)
        raise AssertionError("Native hero did not reach expected state")

    def image_of(item):
        wait_for(lambda: item.width() > 0 and item.height() > 0)
        grab = item.grabToImage()
        assert grab is not None
        return wait_for(lambda: i if not (i := grab.image()).isNull() else None)

    def visual_hash(item):
        image = image_of(item)
        # Skip any unspecified RGB bytes behind fully transparent pixels.
        pixels = bytearray()
        for y in range(0, image.height(), 3):
            for x in range(0, image.width(), 3):
                red, green, blue, alpha = image.pixelColor(x, y).getRgb()
                pixels.extend((red, green, blue, alpha) if alpha else (0, 0, 0, 0))
        return sha256(pixels).digest()

    try:
        hero = wait_for(lambda: find("trackInsightSubjectHero"))
        assert find("trackInsightSubjectAlbum").property("text") == "Fixture album"
        ambient = wait_for(lambda: find("trackInsightAmbient"))
        assert find("trackInsightArtworkPlaceholder") and not find("trackInsightRoundedArtwork")
        bars = wait_for(lambda: find("trackInsightVisualizer"))
        assert not find("trackInsightPlaybackTime")
        assert backend.trackInsightVisualizer == {}
        assert bars.property("paintData").property("heights").property("length").toInt() == (36 if width == 720 else 52)
        assert not find("trackInsightPlaybackTimeLabel")
        progress = wait_for(lambda: find("trackInsightProgress"))
        fill = wait_for(lambda: find("trackInsightProgressFill"))
        assert abs(fill.width() / progress.width() - 0.25) < 0.002

        raster = find("trackInsightAmbientRibbon")
        assert raster.width() <= 768
        before = visual_hash(ambient)
        bars_before = visual_hash(bars)
        at = ambient.property("travel")
        QTest.qWait(500)
        assert ambient.property("travel") != at and visual_hash(ambient) != before
        assert visual_hash(bars) != bars_before

        backend.playback.is_playing = False
        backend.playingChanged.emit()
        assert not hero.property("motionActive")
        QTest.qWait(100)
        frozen = ambient.property("travel")
        frozen_phase = bars.property("phase")
        bars_before = visual_hash(bars)
        before = visual_hash(ambient)
        QTest.qWait(250)
        assert ambient.property("travel") == frozen
        assert visual_hash(ambient) == before
        assert bars.property("phase") == frozen_phase and visual_hash(bars) == bars_before

        backend.playback.image_url = image_path.as_uri()
        backend.imageUrlChanged.emit()
        backend._track_insight_image_url = image_path.as_uri()
        backend.trackInsightChanged.emit()
        art = wait_for(lambda: find("trackInsightRoundedArtwork"))
        def assert_fixture_pixels(item):
            rounded = image_of(item)
            assert rounded.pixelColor(0, 0).alpha() == 0
            assert rounded.pixelColor(rounded.width() - 1, rounded.height() - 1).alpha() == 0
            assert rounded.pixelColor(rounded.width() // 2, rounded.height() // 2).name() == "#27bc47"

        assert_fixture_pixels(art)
        assert not find("trackInsightArtworkPlaceholder")
        assert find("trackInsightArtworkImage").opacity() == 0

        window.setProperty("trackInsightVisualMood", "chill")
        QTest.qWait(120)
        assert ambient.property("tint") == QColor("#7b61ff")
        assert image_of(hero).save(str(config_path.with_name("track-insight-hero.png")))
        owner = backend.djSession
        owner._session = {"session_id": "fixture-session", "runtime_state": "active", "selected_mood": "party"}
        owner.changed.emit()
        QTest.qWait(120)
        assert window.property("appearanceMood") == "party" and ambient.property("tint") != QColor("#7b61ff")
        party_tint = ambient.property("tint")
        window.setProperty("trackInsightVisualMood", "groove")
        QTest.qWait(120)
        assert window.property("appearanceMood") == "party" and ambient.property("tint") == party_tint, (
            window.property("appearanceMood"), ambient.property("tint"), party_tint)
        art = wait_for(lambda: find("trackInsightRoundedArtwork"))
        assert_fixture_pixels(art)
        owner._session["selected_mood"] = "chill"
        owner.changed.emit()
        QTest.qWait(120)
        assert ambient.property("tint") == QColor("#7b61ff")
        art = wait_for(lambda: find("trackInsightRoundedArtwork"))
        assert_fixture_pixels(art)
        owner._session = {}
        owner.changed.emit()
        QTest.qWait(120)
        assert ambient.property("tint") == QColor("#169bc8")
        art = wait_for(lambda: find("trackInsightRoundedArtwork"))
        assert_fixture_pixels(art)

        backend.playback.is_playing = True
        backend.playingChanged.emit()
        assert hero.property("motionActive")
        backend._track_insight_recovery_after = 1.0
        backend.trackInsightPlaybackAvailableChanged.emit()
        assert not hero.property("motionActive") and not find("trackInsightProgress")
        backend._track_insight_recovery_after = None
        backend.trackInsightPlaybackAvailableChanged.emit()
        assert hero.property("motionActive")
        # Session/mood changes intentionally invalidate the prior analysis scope.
        # The compact hero changes height when the Analyze button disappears.
        # Wait for the new layout to render before measuring the scroll target.
        frames = QSignalSpy(window.frameSwapped)
        backend._apply_track_insight_data(payload)
        window.update()
        wait_for(lambda: frames.count() and find("trackInsightSection-0"))
        if width == 720:
            wait_for(lambda: hero.height() >= hero.property("compactUsableHeight"))
        viewport = find("trackInsightScroll").property("contentItem")
        start = viewport.property("contentY")
        tile_bottom = hero.mapToItem(viewport, QPointF(0, hero.height())).y()
        assert tile_bottom > 0
        target = start + tile_bottom + 40
        wait_for(lambda: viewport.property("originY") + viewport.property("contentHeight")
                 + viewport.property("bottomMargin") - viewport.height() >= target)
        viewport.setProperty("contentY", target)
        wait_for(lambda: hero.mapToItem(viewport, QPointF(0, hero.height())).y() < 0
                 and not find("trackInsightAmbient") and not find("trackInsightRoundedArtwork"))
        viewport.setProperty("contentY", start)
        ambient = wait_for(lambda: find("trackInsightAmbient"))
        expression = QQmlExpression(QQmlEngine.contextForObject(ambient), ambient, "GlassStyle.reduceMotion = true")
        assert expression.evaluate() == (True, False)
        assert not hero.property("motionActive") and not bars.property("motionActive")
        expression.setExpression("GlassStyle.reduceMotion = false")
        assert expression.evaluate() == (False, False)
        assert hero.property("motionActive")
        window.setProperty("screenBlanked", True)
        QTest.qWait(150)
        assert not find("trackInsightAmbient") and not find("trackInsightRoundedArtwork")
        window.setProperty("screenBlanked", False)
        wait_for(lambda: find("trackInsightAmbient"))
        window.setProperty("activeScreen", "more")
        QTest.qWait(150)
        assert not find("trackInsightAmbient") and not find("trackInsightRoundedArtwork")
        assert not isValid(ambient)
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()
        assert app is not None


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]))
