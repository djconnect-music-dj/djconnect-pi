"""Real Main.qml navigation glyphs on both Pi display profiles."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", [720, 1200])
def test_session_tab_avatar_follows_selected_label(width, tmp_path):
    result = subprocess.run(
        [sys.executable, __file__, str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=12, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def probe(width, path):
    from unittest.mock import Mock, patch

    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtGui import QAccessible, QColor, QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    from PySide6.QtTest import QTest
    from shiboken6 import delete

    from djconnect_pi.app import DJConnectBackend
    from djconnect_pi.config import Config, save_config

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication([])
    save_config(path, Config(
        paired=True, device_token="fixture", ha_url="https://fixture.invalid",
        device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
        explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
        release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    ))
    with patch.object(QTimer, "singleShot"):
        backend = DJConnectBackend(path)
    for timer in backend.findChildren(QTimer):
        timer.stop()
    for pool in (backend._executor, backend._session_executor, backend._question_executor):
        pool.submit = Mock()
    backend._set_backend_available(True)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("djconnect", backend)
    engine.rootContext().setContextProperty("startWindowed", True)
    engine.load(str(Path(__file__).resolve().parents[1] / "src/djconnect_pi/qml/Main.qml"))
    window, = engine.rootObjects()
    window.resize(width, 720 if width == 720 else 1920)
    window.setProperty("splashVisible", False)
    window.setProperty("activeScreen", "more")
    window.requestActivate()

    def find(item, name):
        if item.objectName() == name:
            return item
        return next((result for child in item.childItems() if (result := find(child, name))), None)

    def click(item):
        center = QPointF(item.width() / 2, item.height() / 2)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(center).toPoint())
        QTest.qWait(180)

    def label_color(item):
        content = item.property("contentItem")
        return next(child.property("color") for child in content.childItems() if child.property("text") == item.property("text"))

    def assert_painted(icon, expected):
        grab = icon.grabToImage()
        assert grab is not None
        QTest.qWait(180)
        image = grab.image()
        assert not image.isNull()
        pixels = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]
        assert any(pixel.alpha() > 215 and all(abs(getattr(pixel, v)() - getattr(expected, v)()) <= 3
                                              for v in ("red", "green", "blue")) for pixel in pixels), expected.name()

    try:
        QTest.qWait(460)
        session = find(window.contentItem(), "appTab-session")
        more = find(window.contentItem(), "appTab-more")
        for route in ("session", "queue", "trackinsight", "discover", "more"):
            button = find(window.contentItem(), "appTab-" + route)
            interface = QAccessible.queryAccessibleInterface(button)
            assert interface.text(QAccessible.Text.Name) == button.property("text"), route
            assert interface.state().checked == (route == "more"), route
        icon = find(session, "navIcon-session")
        other = find(more, "navIcon-more")
        assert not session.property("currentTab") and more.property("currentTab")
        accent = label_color(more)
        assert accent == other.property("iconColor") and accent != QColor("white")
        assert icon.property("iconColor") == QColor("white")
        assert_painted(icon, QColor("white"))

        click(session)
        assert session.property("currentTab") and not more.property("currentTab")
        assert icon.property("iconColor") == label_color(session) == accent
        assert_painted(icon, accent)

        click(more)
        assert more.property("currentTab") and not session.property("currentTab")
        assert icon.property("iconColor") == QColor("white")
        assert_painted(icon, QColor("white"))
    finally:
        delete(window)
        delete(engine)
        backend.shutdown()
        assert app is not None


if __name__ == "__main__":
    probe(int(sys.argv[1]), Path(sys.argv[2]))
