"""Native readback of rounded artwork across live Discover detail changes."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("kind", ("track", "artist", "album"))
@pytest.mark.parametrize("width", (720, 1200))
def test_discovery_popout_keeps_rounded_artwork_on_metadata_only_changes(tmp_path, width, kind):
    screen = tmp_path / "qt-discover-screen.json"
    screen.write_text(json.dumps({"screens": [{
        "name": "Pi test screen", "width": 1280, "height": 2048,
        "logicalDpi": 96, "logicalBaseDpi": 96,
    }]}))
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "fixture.json"), kind],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={screen}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, path, kind):
    from time import time
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QMetaObject, Qt, QTimer, QUrl
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    from PySide6.QtQml import QJSValue, QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(path, Config(paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
                             release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
                             active_profile_id="original-owner", active_profile_type="personal"))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend._music_dna_enabled = True
    backend._music_dna_consent_known = True
    backend._music_discovery_loaded = True

    def album_art(filename, color):
        image = QImage(120, 120, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        target = path.with_name(filename)
        assert image.save(str(target))
        return target.as_uri()

    green = album_art("green.png", "#26bd48")
    blue = album_art("blue.png", "#2780cf")
    expires_at = int(time() * 1000) + 60_000
    base = {
        "sectionId": "s1", "sectionTitle": "Your Tracks", "discoveryItemId": "i1", "title": "Fixture song",
        "kind": kind, "id": "artwork-1", "_media_key": "fixture-key", "imageUrl": green, "playable": False,
        "imageExpiresAt": expires_at, "subtitle": "Fixture artist", "reason": "Fixture reason", "source": "fixture",
    }

    def publish(**changes):
        backend._music_discovery_items = [{**base, **changes}]
        backend.musicDiscoveryItemsChanged.emit()

    publish()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[1] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    window.resize(width, 720 if width == 720 else 1920)
    window.requestActivate()
    window.setProperty("splashVisible", False)
    window.setProperty("activeScreen", "discover")

    def find(root, name):
        if root.isVisible() and root.objectName() == name:
            return root
        return next((child for item in root.childItems() if (child := find(item, name))), None)

    def item(name):
        return find(window.contentItem(), name)

    def wait_for(check):
        for _ in range(90):
            if found := check():
                return found
            QTest.qWait(20)
        raise AssertionError("Discover artwork did not reach expected state")

    def open_detail(use_pointer=True):
        target = wait_for(lambda: button if (button := item("discoveryRecommendation")) is not None
                          and button.isEnabled() else None)
        if use_pointer:
            QTest.mouseClick(window, Qt.LeftButton,
                             pos=target.mapToScene(target.boundingRect().center()).toPoint())
        else:
            assert QMetaObject.invokeMethod(target, "clicked", Qt.DirectConnection)
        detail = wait_for(lambda: item("discoveryDetailArtwork"))
        url = wait_for(lambda: detail.property("roundedSource").toString())
        return detail, url

    def pixels(cover, expected):
        wait_for(cover.isVisible)
        grab = cover.grabToImage()
        image = wait_for(lambda: current if not (current := grab.image()).isNull() else None)
        assert image.pixelColor(0, 0).alpha() == 0
        assert image.pixelColor(image.width() // 2, image.height() // 2).name() == expected

    try:
        wait_for(lambda: window.isActive() and item("launchSplash") is None)
        detail, url = open_detail()
        generation = detail.property("roundedGeneration")
        shelf_artwork = wait_for(lambda: item("discoveryCardArtwork"))
        shelf_artwork_url = wait_for(lambda: shelf_artwork.property("roundedSource").toString()) if kind == "track" else ""
        shelf_artwork_generation = shelf_artwork.property("roundedGeneration")

        for score in (71, 72, 73):
            publish(qualityScore=score, reasonSources=["spotify_top_artists"], reason=f"Updated reason {score}")
            assert item("discoveryDetailArtwork") is detail
            assert detail.property("roundedSource").toString() == url
            assert detail.property("roundedGeneration") == generation
            assert detail.property("expiresAt") == expires_at
            QTest.qWait(40)
            assert detail.property("roundedSource").toString() == url
            assert item("discoveryCardArtwork") is shelf_artwork, "Metadata-only read recreated the visible shelf tile"
            assert shelf_artwork.property("recommendation")["reason"] == f"Updated reason {score}"
            if kind == "track":
                assert shelf_artwork.property("roundedSource").toString() == shelf_artwork_url
                assert shelf_artwork.property("roundedGeneration") == shelf_artwork_generation
        round_cover = detail.property("imageItem")
        pixels(round_cover, "#26bd48")

        publish(imageUrl=blue)
        assert item("discoveryCardArtwork") is shelf_artwork
        assert shelf_artwork.property("roundedGeneration") > shelf_artwork_generation
        assert not shelf_artwork.property("roundedSource").toString()
        assert detail.property("roundedGeneration") > generation
        assert not detail.property("roundedSource").toString()
        wait_for(lambda: detail.property("roundedSource").toString()
                 and detail.property("roundedSource").toString() != url and round_cover.isVisible())
        assert detail.findChild(type(round_cover), "discoveryArtworkImage").property("source") == QUrl(blue)
        pixels(round_cover, "#2780cf")
        if kind == "track":
            pixels(shelf_artwork.property("imageItem"), "#2780cf")

        publish(imageUrl="", imageExpiresAt=expires_at)
        assert not shelf_artwork.property("roundedSource").toString()
        assert not detail.property("roundedSource").toString()
        publish(imageUrl=blue)
        wait_for(lambda: detail.property("roundedSource").toString())
        publish(imageUrl=blue, imageExpiresAt=int(time() * 1000) - 20)
        assert detail.property("expired") and not detail.property("roundedSource").toString()

        publish()
        wait_for(lambda: detail.property("roundedSource").toString())
        def start_rounding():
            detail.setProperty("attemptedRound", -1)
            assert QMetaObject.invokeMethod(detail, "tryRounding", Qt.DirectConnection)
            return detail.property("rounding")

        wait_for(start_rounding)
        publish(discoveryItemId="replacement")
        assert not detail.property("roundedSource").toString()
        assert item("discoveryCardArtwork") is shelf_artwork
        withdrawn = shelf_artwork.property("recommendation")
        if isinstance(withdrawn, QJSValue):
            withdrawn = withdrawn.toVariant()
        assert not withdrawn.get("discoveryItemId")
        wait_for(lambda: item("discoveryDetailArtwork") is None)
        wait_for(lambda: (artwork := item("discoveryCardArtwork")) is not None
                 and artwork is not shelf_artwork and artwork.property("recommendation")["discoveryItemId"] == "replacement")

        publish()
        detail, _ = open_detail(use_pointer=False)
        backend._apply_profile_context({"profile_id": "different-owner", "profile_type": "personal"})
        assert backend.activeProfileId == "different-owner" and not detail.property("roundedSource").toString()
        wait_for(lambda: item("discoveryDetailArtwork") is None)
        assert app is not None
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
