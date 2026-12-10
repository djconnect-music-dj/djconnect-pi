"""Discover keeps one admitted URL and renders a static rounded visible track crop."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", [720, 1200])
def test_qml_discover_rounds_visible_track_covers(width, tmp_path):
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "discovery.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(width: int, config_path: Path) -> None:
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QMetaObject, QObject, QPointF, QTimer
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete, isValid

    from djconnect_pi.app import DJConnectBackend, parse_music_discovery_feed
    from djconnect_pi.config import Config, save_config

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(config_path, Config(
        paired=True, device_token="fixture", ha_url="https://fixture.invalid",
        device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
        explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
        release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    ))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(config_path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend._set_backend_available(True)

    path = config_path.with_suffix(".png")
    immutable_pixels = QImage(180, 132, QImage.Format.Format_RGB32)
    immutable_pixels.fill(QColor("#27bc47"))
    assert immutable_pixels.save(str(path))
    feed = parse_music_discovery_feed({"sections": [{"id": "fixture", "title": "Tracks",
        "items": [{"kind": "track", "id": "source", "title": "Fixture track", "subtitle": "Fixture subtitle"}]}]})
    # Substitute a local file for the statically produced URL: no provider call.
    track = feed["items"][0]
    backend._set_music_discovery_items([track])

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[1] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    window.resize(width, 720 if width == 720 else 1920)
    window.setProperty("splashVisible", False)
    window.setProperty("activeScreen", "discover")
    window.requestActivate()

    def find(item, name):
        if item is None or not isValid(item):
            return None
        if item.objectName() == name and item.isVisible():
            return item
        return next((result for child in item.childItems() if (result := find(child, name))), None)

    def wait_for(check):
        for _ in range(90):
            result = check()
            if result:
                return result
            QTest.qWait(50)
        raise AssertionError("No visible rounded Discover artwork")

    def pixels(image_item):
        result = image_item.grabToImage()
        assert result is not None
        image = wait_for(lambda: (i if not (i := result.image()).isNull() else None))
        assert image.pixelColor(0, 0).alpha() == 0
        assert image.pixelColor(image.width() - 1, image.height() - 1).alpha() == 0
        assert image.pixelColor(image.width() // 2, image.height() // 2).name() == "#27bc47"

    try:
        card = wait_for(lambda: find(window.contentItem(), "discoveryCardArtwork"))
        assert find(card, "discoveryArtworkFallback") and not find(card, "discoveryRoundedTrackCover")
        backend._set_music_discovery_items([{**track, "imageUrl": path.as_uri()}])
        rounded = wait_for(lambda: find(window.contentItem(), "discoveryRoundedTrackCover"))
        card = wait_for(lambda: find(window.contentItem(), "discoveryCardArtwork"))
        raw = wait_for(lambda: find(card, "discoveryArtworkImage"))
        assert raw.opacity() == 0 and raw.property("source").toLocalFile() == str(path)
        assert rounded.opacity() == 1 and rounded.property("source").scheme() == "data"
        assert not find(card, "discoveryArtworkFallback")
        pixels(rounded)
        assert card.property("scale") == 1
        button = find(window.contentItem(), "discoveryRecommendation")
        assert button is not None
        card_position = card.mapToScene(QPointF(0, 0))
        assert QMetaObject.invokeMethod(button, "clicked")
        popup = window.findChild(QObject, "discoveryDetail")
        assert popup and popup.property("opened")
        pointer = wait_for(lambda: find(window.contentItem(), "discoveryDetailPointer"))
        edge = popup.property("sourceEdge")
        rect = popup.property("sourceRect")
        assert abs(rect.x() - card_position.x()) <= 1 and abs(rect.y() - card_position.y()) <= 1
        assert rect.width() == card.width() and rect.height() == card.height()
        assert edge in {"left", "right", "top", "bottom"}
        assert pointer.rotation() == {"left": 270, "right": 90, "top": 0, "bottom": 180}[edge]
        if edge == "left":
            assert popup.property("x") >= rect.right()
        elif edge == "right":
            assert popup.property("x") + popup.property("width") <= rect.left()
        elif edge == "top":
            assert popup.property("y") >= rect.bottom()
        else:
            assert popup.property("y") + popup.property("height") <= rect.top()
        detail = wait_for(lambda: find(window.contentItem(), "discoveryDetailArtwork"))
        assert detail.width() == (96 if width == 720 else 92) == detail.height()
        subtitle = wait_for(lambda: find(window.contentItem(), "discoveryDetailSubtitle"))
        kind = wait_for(lambda: find(window.contentItem(), "discoveryDetailKind"))
        assert subtitle.property("color") != kind.property("color")
        assert kind.property("font").bold()
        detail_cover = wait_for(lambda: find(detail, "discoveryRoundedTrackCover"))
        assert detail_cover.property("source").scheme() == "data"
        pixels(detail_cover)
        window.setProperty("screenBlanked", True)
        QTest.qWait(170)
        assert raw.property("source").isEmpty() and rounded.property("source").isEmpty()
        assert detail_cover.property("source").isEmpty()
        window.setProperty("screenBlanked", False)
        wait_for(lambda: find(detail, "discoveryRoundedTrackCover"))
        backend.cfg.active_profile_id = "other-owner"
        backend.profileChanged.emit()
        QTest.qWait(170)
        assert not find(window.contentItem(), "discoveryRoundedTrackCover")
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()
        assert app is not None


if __name__ == "__main__":
    exercise(int(sys.argv[1]), Path(sys.argv[2]))
