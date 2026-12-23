"""Render independently supplied genre and legitimately available analysis cards."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QJSValue, QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.ha import Playback

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, path = int(sys.argv[1]), Path(sys.argv[2])
save_config(path, Config(language="nl", release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
                         paired=True, device_token="fixture", ha_url="https://fixture.invalid",
                         music_backend="spotify_direct", music_backend_available=True,
                         log_file=str(path.with_suffix(".log"))))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
backend._track_insight_recovery_after = None
backend.playback = Playback(
    title="My Immortal", artist="Evanescence", album="Fallen",
    uri="spotify:track:0000000000000000000001", has_playback=True,
)
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "trackinsight")
window.requestActivate()

def visible_item(parent, name):
    if parent.isVisible() and parent.objectName() == name:
        return parent
    return next((found for child in parent.childItems() if (found := visible_item(child, name))), None)

def visible(name):
    return visible_item(window.contentItem(), name)

def texts(parent):
    text = parent.property("text")
    return ([text] if isinstance(text, str) else []) + [s for child in parent.childItems() for s in texts(child)]

try:
    track = {"title": "My Immortal", "artist": "Evanescence", "album": "Fallen", "genres": ["alternative metal"]}
    backend._apply_track_insight_data({"track": track, "analysis": {
        "summary": "Voor dit nummer zijn geen audiometingen beschikbaar.",
        "basis": "unmeasured_metadata_only_v1", "measured_audio": False,
        "energy": 0.6, "mood": "not measured",
    }})
    QTest.qWait(180)
    assert visible("trackInsightAnalysisCard") is not None
    genre = visible("trackInsightDescriptor-genre")
    assert genre is not None and {"Genre", "alternative metal"} <= set(texts(genre))
    assert visible("trackInsightMetric-0") is None and visible("trackInsightDescriptor-mood") is None

    backend.playback.is_playing = True
    backend.playingChanged.emit()
    backend._track_insight_visualizer = {
        "available": True, "bars": [0.01, 0.6, 1.4] + [0.5] * 46, "colors": ["#112233", "#334455"],
    }
    backend.trackInsightChanged.emit()
    QTest.qWait(120)
    visualizer = visible("trackInsightVisualizer")
    paint_data = visualizer.property("paintData")
    assert isinstance(paint_data, QJSValue)
    assert paint_data.property("start").toString() == "#112233"
    assert paint_data.property("middle").toString() == "#334455"
    assert paint_data.property("end").toString()
    assert paint_data.property("heights").toVariant() == [0.08, 0.6, 1.0] + [0.5] * 45
    scroll = visible("trackInsightScroll").property("contentItem")
    resting_y = scroll.property("contentY")
    top = visualizer.mapToItem(scroll.property("contentItem"), 0, 0).y()

    def observe_motion(expected):
        phase = visualizer.property("phase")
        QTest.qWait(450)
        assert (visualizer.property("phase") != phase) == expected

    scroll.setProperty("contentY", top)
    ambient = visible("trackInsightAmbient")
    assert ambient and ambient.property("sampleMotion") == (width == 720)
    updates = []
    ambient.displayTravelChanged.connect(lambda: updates.append(ambient.property("displayTravel")))
    observe_motion(True)
    assert updates
    if width == 720:
        assert len(updates) <= 8
    assert paint_data.strictlyEquals(visualizer.property("paintData"))
    scroll.setProperty("contentY", top + visualizer.height() + 1)
    observe_motion(False)
    scroll.setProperty("contentY", top - scroll.height() - 1)
    observe_motion(False)
    scroll.setProperty("contentY", top)
    observe_motion(True)
    scroll.setProperty("contentY", resting_y)
    backend.playback.is_playing = False
    backend.playingChanged.emit()

    backend._apply_track_insight_data({"track": track, "analysis": {
        "summary": "Gekwalificeerde beschrijving", "energy": 0.6, "genre": "rock",
        "mood": "melancholisch", "texture": "gelaagd", "vibe": "dramatisch",
        "production_notes": ["Bruikbare productienotitie"],
    }})
    QTest.qWait(150)
    assert "rock" in texts(visible("trackInsightDescriptor-genre"))
    assert "60%" in texts(visible("trackInsightMetric-0"))
    for name in ("mood", "texture", "vibe"):
        assert visible("trackInsightDescriptor-" + name) is not None
    grid = visible("trackInsightMetricsGrid")
    assert grid is not None and grid.height() > 0
    assert any("Bruikbare productienotitie" in line for line in texts(window.contentItem()))
    backend._apply_track_insight_data({"error": "current_track_unavailable"})
    QTest.qWait(60)
    assert visible("trackInsightDescriptor-genre") is None and visible("trackInsightMetricsGrid") is None

    with patch("djconnect_pi.app.clip_format", return_value=None) as qt_encoder, patch(
        "djconnect_pi.app.ffmpeg_clip_encoder", side_effect=[None, "/usr/bin/ffmpeg"],
    ):
        assert backend.enterDemoMode()
        backend._apply_track_insight_data({"track": track, "analysis": {"summary": "Gekwalificeerde beschrijving"}})
        QTest.qWait(180)
        qt_encoder.assert_not_called()
        share = visible("trackInsightShareOpen")
        assert share is not None and QMetaObject.invokeMethod(share, "click")
        QTest.qWait(240)
        qt_encoder.assert_called_once()
        notice = visible("trackInsightClipUnavailable")
        assert notice.property("text") == backend.t("track_insight_clip_checking")
        assert not backend.trackInsightClipSupportKnown
        pending = [call.args[0] for call in backend._executor.submit.call_args_list
                   if call.args[0] == backend._probe_ffmpeg_clip_encoder]
        assert len(pending) == 1
        pending[0]()
        assert backend.trackInsightClipSupportKnown
        assert notice.property("text") == backend.t("track_insight_clip_unavailable")
        assert visible("trackInsightShareAnimate") is not None
        popup = window.findChild(QObject, "trackInsightSharePopup")
        assert QMetaObject.invokeMethod(popup, "close")
        QTest.qWait(240)
        assert QMetaObject.invokeMethod(share, "click")
        QTest.qWait(240)
        assert notice.property("text") == backend.t("track_insight_clip_checking")
        pending = [call.args[0] for call in backend._executor.submit.call_args_list
                   if call.args[0] == backend._probe_ffmpeg_clip_encoder]
        assert len(pending) == 2
        pending[1]()
        assert visible("trackInsightShareClip") is not None
        assert visible("trackInsightClipUnavailable") is None
        qt_encoder.assert_called_once()
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
