"""Read back the actual Queue/Playlists artwork from the native Qt scene."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_media_list_artwork_rounds_visible_tiles_only(tmp_path, width):
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, path):
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QMetaObject, Qt, QTimer, QUrl, Slot
    from PySide6.QtGui import QAccessible, QColor, QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete, isValid

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(path, Config(paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
                             release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
                             active_profile_id="original-owner", active_profile_type="personal"))
    play_item = Mock()

    class MediaFixtureBackend(DJConnectBackend):
        @Slot(str, str, bool)
        def playMediaItem(self, command, payload, from_list=False):
            play_item(command, payload, from_list)

    with patch.object(QTimer, "singleShot"):
        backend = MediaFixtureBackend(path)
    backend._set_backend_available(True)
    backend.cfg.music_backend_available = True
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()

    device = QTest.createTouchDevice()

    def asset(name, color):
        image = QImage(120, 120, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        target = path.with_name(name)
        assert image.save(str(target))
        return target.as_uri()

    green = asset("green.png", "#26bd48")
    blue = asset("blue.png", "#2780cf")

    def publish(route, url):
        kind = "track" if route == "queue" else "playlist"
        rows = [{"title": f"Fixture {index}", "uri": f"spotify:{kind}:{index:022}",
                 "artist": "Fixture Artist" if kind == "track" and index == 0 else "",
                 "imageUrl": url if index == 0 else "", "index": index} for index in range(32)]
        rows[-2]["title"] = "ﬃ"
        rows[-1]["title"] = "Straße"
        backend._mediaListReady.emit(route, rows, backend._private_read_context())

    publish("queue", green)
    publish("playlists", green)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[1] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    window.resize(width, 720 if width == 720 else 1920)
    window.requestActivate()
    window.setProperty("splashVisible", False)

    def find(parent, name):
        if parent.isVisible() and parent.objectName() == name:
            return parent
        return next((child for item in parent.childItems() if (child := find(item, name))), None)

    def wait_for(check):
        for _ in range(90):
            if found := check():
                return found
            QTest.qWait(20)
        raise AssertionError("Native media artwork did not reach expected state")

    def first_tile():
        row = find(window.contentItem(), "mediaItemRow-0")
        return find(row, "mediaArtworkTile") if row is not None else None

    def tile_for_url(url):
        tile = first_tile()
        return tile if tile is not None and tile.property("artworkSource") == QUrl(url) else None

    def pixels(tile, center):
        tile = wait_for(lambda: tile if isValid(tile) and tile.property("roundedSource").toString() else None)
        cover = wait_for(lambda: find(tile, "mediaArtworkRounded"))
        grab = cover.grabToImage()
        image = wait_for(lambda: current if not (current := grab.image()).isNull() else None)
        edge = image.pixelColor(0, 0)
        assert image.width() == (60 if width == 720 else 74)
        assert edge.alpha() == 0
        assert image.pixelColor(image.width() // 2, image.height() // 2).name() == center

    try:
        wait_for(lambda: window.isActive() and find(window.contentItem(), "launchSplash") is None)
        for route in ("queue", "playlists"):
            window.setProperty("activeScreen", route)
            tile = wait_for(first_tile)
            pixels(tile, "#26bd48")
            row = find(window.contentItem(), "mediaItemRow-0")
            toolbar = find(window.contentItem(), "pageToolbar")
            indicator = find(row, "mediaPlayIndicator")
            row_top = row.mapToScene(row.boundingRect().topLeft()).y()
            toolbar_bottom = toolbar.mapToScene(toolbar.boundingRect().bottomLeft()).y()
            assert row_top >= toolbar_bottom and row.height() >= 44
            row_center = row.mapToScene(row.boundingRect().center()).x()
            assert abs(row_center - width / 2) <= 1
            expected_width = 1000 if width == 1200 else width - 32
            assert abs(row.width() - expected_width) <= 1, (route, width, row.width())
            accessible_name = "Fixture 0 - Fixture Artist" if route == "queue" else "Fixture 0"
            assert QAccessible.queryAccessibleInterface(row).text(QAccessible.Text.Name) == accessible_name
            second = find(window.contentItem(), "mediaItemRow-1")
            assert QAccessible.queryAccessibleInterface(second).text(QAccessible.Text.Name) == "Fixture 1"
            point = indicator.mapToScene(indicator.boundingRect().center()).toPoint()
            touch = QTest.touchEvent(window, device, False)
            touch.press(0, point, window).commit()
            touch.release(0, point, window).commit()
            wait_for(lambda: play_item.called)
            command, payload, from_list = play_item.call_args.args
            assert command == ("play_context_at" if route == "queue" else "start_playlist")
            assert payload and from_list
            play_item.reset_mock()
            view = wait_for(lambda: find(window.contentItem(), "mediaRows"))
            old_y = view.property("contentY")
            model_changed = Mock()
            view.modelChanged.connect(model_changed)
            for _ in range(3):
                publish(route, green)
                QTest.qWait(40)
            model_changed.assert_not_called()
            assert first_tile() is tile and view.property("contentY") == old_y
            old_pixels = tile.property("roundedSource")
            tile.setProperty("attemptedGeneration", -1)
            assert QMetaObject.invokeMethod(tile, "cropVisibleThumbnail", Qt.ConnectionType.DirectConnection)
            assert tile.property("cropPending")
            publish(route, blue)
            assert isValid(tile) and first_tile() is tile
            model_changed.assert_not_called()
            tile = wait_for(lambda: tile_for_url(blue))
            assert tile.property("roundedSource") != old_pixels
            pixels(tile, "#2780cf")
            view = wait_for(lambda: find(window.contentItem(), "mediaRows"))
            old_y = view.property("contentY")
            view.setProperty("contentY", min(view.property("contentHeight") - view.height(), old_y + 480))
            wait_for(lambda tile=tile: not isValid(tile) or not tile.property("cropAllowed"))
            if isValid(tile):
                assert not tile.property("roundedSource").toString()
            view.setProperty("contentY", old_y)
            tile = wait_for(first_tile)
            pixels(tile, "#2780cf")
            publish(route, "")
            tile = wait_for(lambda: tile_for_url(""))
            assert not tile.property("roundedSource").toString()
            assert wait_for(lambda tile=tile: find(tile, "mediaArtworkFallback"))
            assert not find(tile, "mediaArtworkRounded")
            search = find(window.contentItem(), "mediaSearchOpen")
            point = search.mapToScene(search.boundingRect().center()).toPoint()
            connection = find(window.contentItem(), "pageToolbarConnection")
            connection_point = connection.mapToScene(connection.boundingRect().center()).toPoint()
            assert point.x() < connection_point.x()
            back = find(window.contentItem(), "mediaListBack")
            if route == "playlists":
                assert back.mapToScene(back.boundingRect().center()).x() < point.x()
            else:
                assert back is None
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
            field = wait_for(lambda: find(window.contentItem(), "mediaSearchInput"))
            field.setProperty("text", "\u0301")
            count = wait_for(lambda: find(window.contentItem(), "mediaSearchMatchCount"))
            assert count.property("text") == "0"
            field.setProperty("text", "Fíxture 1")
            assert count.property("text") == "1 / 11"
            field.setProperty("text", "STRASSE")
            assert count.property("text") == "1 / 1"
            field.setProperty("text", "FF")
            assert count.property("text") == "0"
            field.setProperty("text", "FFI")
            assert count.property("text") == "1 / 1"
        assert app is not None
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]))
