"""Native Music DNA palette readback without live backend calls."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QObject, QPointF, QTimer, qInstallMessageHandler
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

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
backend._music_dna_enabled = True
backend._music_dna_loaded = True
backend._shared_settings_state = {"available": True, "values": {"mood": "groove"}}
artist_covers = "--artist-covers" in sys.argv
track_covers = "--track-covers" in sys.argv
cover_fixtures = (("favorite_artists", "", "#26964c"), ("top_artists", "long_term", "#b32368")) if artist_covers else (
    ("recent_tracks", "", "#3689bd"),
    ("recent_favorites", "", "#d87638"),
    ("top_tracks", "long_term", "#a52c67"),
) if track_covers else ()
if cover_fixtures:
    cards = []
    for index, (key, group, color) in enumerate(cover_fixtures):
        path = config_path.with_name(f"{key}.png")
        fixture = QImage(128, 128, QImage.Format.Format_RGB32)
        fixture.fill(QColor(color))
        assert fixture.save(str(path))
        entity = "artist" if artist_covers else "track"
        rows = [{
            "title": key, "imageUrl": path.as_uri(), "payload": key,
            "imageSourceUrl": f"https://open.spotify.com/{entity}/" + str(index) * 22,
        }]
        grouped = artist_covers or bool(group)
        cards.append({
            "key": "music_dna_card_" + key, "icon": "session_persona" if artist_covers else "music",
            "rows": [] if grouped else rows,
            "groups": [{"key": "music_dna_card_" + group, "shelf": artist_covers, "rows": rows}] if grouped else [],
        })
    backend._music_dna_sections = cards
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "musicdna")
window.requestActivate()

def visible_item(parent, name):
    if not parent.isVisible():
        return None
    if parent.objectName() == name:
        return parent
    return next((found for child in parent.childItems() if (found := visible_item(child, name))), None)

def visible(name):
    for _ in range(50):
        if item := visible_item(window.contentItem(), name):
            return item
        QTest.qWait(40)
    raise AssertionError(name)

def rendered(item):
    QTest.qWait(120)
    image_grab = item.grabToImage()
    for _ in range(25):
        if not (image := image_grab.image()).isNull():
            return image
        QTest.qWait(30)
    raise AssertionError(item.objectName())


def verify_consent_sheet():
    loader = window.findChild(QObject, "musicDnaOptInLoader")
    assert loader is not None
    assert (loader.property("item") is not None) == (width == 1200)
    # This fixture does not run the queued initial profile read.
    backend._music_dna_busy = False
    backend.musicDnaChanged.emit()

    def open_prompt(discovery):
        value = "true" if discovery else "false"
        expression = QQmlExpression(QQmlEngine.contextForObject(window), window, f"openMusicDnaPrompt({value})")
        expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        sheet = loader.property("item")
        assert loader.property("panelVisible") and sheet.property("currentProfile")
        assert sheet.property("discoveryConsent") == discovery
        return visible("musicDnaDeclineEnable")

    def verify_closed():
        for _ in range(50):
            sheet = loader.property("item")
            ready = sheet is None if width < 900 else sheet is not None and sheet.property("profileRevision") == -1
            if not loader.property("panelVisible") and ready:
                return
            QTest.qWait(20)
        raise AssertionError("Consent sheet did not close and restore its idle lifecycle")

    decline = open_prompt(False)
    assert QMetaObject.invokeMethod(decline, "click")
    verify_closed()
    assert backend.cfg.music_dna_opt_in_seen

    open_prompt(True)
    warnings = []
    previous_handler = qInstallMessageHandler(lambda _kind, _context, message: warnings.append(message))
    try:
        backend._music_dna_context_revision += 1
        backend.musicDnaChanged.emit()
        verify_closed()
    finally:
        qInstallMessageHandler(previous_handler)
    assert not any('Binding loop detected for property "currentProfile"' in warning for warning in warnings), warnings
    assert not backend._music_discovery_consent_rejected

    # The fixture does not run the new profile's queued read either.
    backend._music_dna_busy = False
    backend.musicDnaChanged.emit()
    decline = open_prompt(True)
    assert QMetaObject.invokeMethod(decline, "click")
    verify_closed()
    assert backend._music_discovery_consent_rejected


try:
    viewport = visible("musicDnaScroll")
    refresh = visible("musicDnaRefreshButton")
    QTest.qWait(120)
    assert viewport.clip()
    assert viewport.mapToScene(QPointF()).y() >= refresh.mapToScene(QPointF(0, refresh.height())).y()
    if cover_fixtures:
        scroll = viewport.property("contentItem")
        results = []
        for key, _, color in cover_fixtures:
            card = visible("music_dna_card_" + key)
            if card.mapToItem(scroll, 0, 0).y() + card.height() > scroll.height():
                scroll.setProperty("contentY", min(card.y(), scroll.property("contentHeight") - scroll.height()))
            def current_cover(card=card):
                for name in ("discoveryRoundedTrackCover", "discoveryArtworkImage"):
                    if (cover := visible_item(card, name)) and cover.opacity() > 0:
                        return cover
                return None

            for _ in range(50):
                if chosen := current_cover():
                    break
                QTest.qWait(40)
            assert chosen is not None, key
            pixels = rendered(chosen)
            assert pixels.pixelColor(pixels.width() // 2, pixels.height() // 2).name() == color
            x, y = round(pixels.width() * 0.06), round(pixels.height() * 0.21)
            corner = pixels.pixelColor(0, 0).alpha()
            results.append((key, corner, pixels.pixelColor(x, y).alpha() if artist_covers else corner))
        assert results == [(key, 0, 0) for key, _, _ in cover_fixtures], results
        owner.transport.playback_command.assert_not_called()
        sys.exit(0)
    verify_consent_sheet()
    hero = visible("musicDnaActiveHero")
    graphic = visible("musicDnaHelix")
    backdrop = visible("musicDnaHelixBackdrop")
    def reduced_motion(value):
        expression = QQmlExpression(
            QQmlEngine.contextForObject(hero), hero, f"GlassStyle.reduceMotion = {str(value).lower()}",
        )
        assert expression.evaluate() == (value, False)

    reduced_motion(False)
    scroll = viewport.property("contentItem")
    resting_y = scroll.property("contentY")
    illustration_top = graphic.mapToItem(scroll.property("contentItem"), 0, 0).y()
    illustration_bottom = illustration_top + graphic.height()
    assert hero.property("animate")
    # Leave only the last visible pixel at either edge, then fully clip the helix.
    for partially_visible, fully_clipped in (
        (illustration_bottom - 1, illustration_bottom),
        (illustration_top - scroll.height() + 1, illustration_top - scroll.height()),
    ):
        scroll.setProperty("contentY", partially_visible)
        assert hero.property("animate")
        scroll.setProperty("contentY", fully_clipped)
        assert not hero.property("animate")
        phase = graphic.property("phase")
        QTest.qWait(180)
        assert graphic.property("phase") == phase
    scroll.setProperty("contentY", resting_y)
    assert hero.property("animate")
    reduced_motion(True)
    assert hero.property("mood") == "groove"
    assert graphic.property("startColor") == "#2EC4B6"
    assert graphic.property("midColor") == "#7B61FF"
    assert graphic.property("endColor") == "#D184FF"
    first = rendered(backdrop)
    first_strands = rendered(graphic)
    assert first.pixelColor(first.width() // 3, 10).alpha() > 0
    assert first.pixelColor(0, 0).alpha() == 0
    owner._session = {"session_id": "fixture-live", "runtime_state": "active", "selected_mood": "energy",
                      "broadcast": {"session": {"session_id": "fixture-live"}}}
    owner.changed.emit()
    second = rendered(backdrop)
    second_strands = rendered(graphic)
    assert hero is visible("musicDnaActiveHero") and hero.property("mood") == "energy"
    assert graphic.property("startColor") == "#8AC926"
    assert graphic.property("midColor") == "#FFD166"
    assert graphic.property("endColor") == "#FF6A3D"
    assert first.pixelColor(first.width() // 3, 10) != second.pixelColor(second.width() // 3, 10)
    assert first_strands != second_strands
    assert not hero.property("animate")
    phase = graphic.property("phase")
    QTest.qWait(180)
    assert graphic.property("phase") == phase
    owner._session = {}
    owner.changed.emit()
    QTest.qWait(120)
    assert hero.property("mood") == "groove"
    owner.transport.playback_command.assert_not_called()
    print(f"{width}: real Music DNA pixels follow toolbar Groove -> session Energy -> toolbar Groove; reduced motion still stops helix")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
