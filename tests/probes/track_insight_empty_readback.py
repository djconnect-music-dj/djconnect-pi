"""Native Track Insight fallback/loading/error with no live backend calls."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.ha import Playback

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", paired=True, device_token="synthetic", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-fixture", release_profile="pi-zero-2w-arm64" if width == 720 else "pi5-arm64",
    log_file=str(config_path.with_suffix(".log")), screen_timeout_seconds=0,
    active_profile_id="owner", explicit_profile_id="owner", active_profile_type="personal",
    active_profile_privacy_mode="private", music_backend="spotify_direct", music_backend_available=True,
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._backend_available = True
owner = backend.djSession
owner._loaded = True
owner.transport.playback_command = Mock(side_effect=AssertionError("No playback command may run"))
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "trackinsight")
window.requestActivate()

def visible_item(parent, name):
    if not parent.isVisible():
        return None
    if parent.objectName() == name:
        return parent if parent.width() > 0 and parent.height() > 0 else None
    return next((found for child in parent.childItems() if (found := visible_item(child, name))), None)

def visible(name):
    for _ in range(50):
        if item := visible_item(window.contentItem(), name):
            return item
        QTest.qWait(40)
    raise AssertionError(name)


def wait_for_frame():
    frames = QSignalSpy(window.frameSwapped)
    window.update()
    for _ in range(50):
        if frames.count():
            return
        QTest.qWait(20)
    raise AssertionError("Track Insight fixture did not render a frame")


try:
    hero = visible("trackInsightEmptyHero")
    button = visible("trackInsightEmptyAnalyze")
    playback_hint = visible("trackInsightPlaybackRequired")
    # Visibility can change before ColumnLayout polishes the item geometry.
    wait_for_frame()
    assert hero.property("message") == backend.t("track_insight_introduction")
    assert playback_hint.property("text") == backend.t("track_insight_empty")
    assert playback_hint.mapToScene(QPointF()).y() >= button.mapToScene(QPointF(0, button.height())).y()
    assert not button.isEnabled() and not button.property("busy")
    backend.playback.is_playing = True
    backend.playingChanged.emit()
    assert hero.isVisible() and not playback_hint.isVisible()
    backend.playback.is_playing = False
    backend.playingChanged.emit()
    assert playback_hint.isVisible()
    backend._track_insight_request = {}
    backend.trackInsightLoadingChanged.emit()
    QTest.qWait(150)
    assert visible("trackInsightEmptyHero") is hero
    assert visible("trackInsightEmptyAnalyze") is button and button.property("busy") and not button.isEnabled()
    backend._track_insight_request = None
    backend._track_insight_error = "Synthetic terminal error"
    backend.trackInsightLoadingChanged.emit()
    backend.trackInsightChanged.emit()
    QTest.qWait(120)
    assert not hero.isVisible()
    backend._track_insight_error = ""
    backend.trackInsightChanged.emit()
    assert visible("trackInsightEmptyHero") is hero
    assert not button.property("busy") and not button.isEnabled()

    backend._apply_playback(Playback(
        title="Een lange titel voor een nummer uit een film met meerdere artiesten",
        artist="Eerste artiest, tweede artiest, derde artiest en vierde artiest",
        album="De volledige soundtrack van de film met extra liedjes",
        position_seconds=14, duration_seconds=45, has_playback=True,
    ))
    analyze = visible("trackInsightAnalyze")
    navigation = visible("bottomNavigationOverlay")
    wait_for_frame()
    button_bottom = analyze.mapToScene(QPointF(0, analyze.height())).y()
    navigation_top = navigation.mapToScene(QPointF()).y()
    assert button_bottom <= navigation_top, (button_bottom, navigation_top)
    owner.transport.playback_command.assert_not_called()
    print(f"{width}: real Track Insight empty → loading → error → empty; disabled action and proper body state")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
