"""Verify actual full-height Pi viewport geometry, transparency and pointer routing."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def wait_for(predicate):
    for _ in range(90):
        if predicate():
            return
        QTest.qWait(20)
    raise AssertionError("Overlay view did not settle")


def walk(item):
    yield item
    for child in item.childItems():
        yield from walk(child)


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, path = int(sys.argv[1]), Path(sys.argv[2])
height = 1920 if width == 1200 else 720
save_config(path, Config(language="nl", glass_enabled=True,
                         release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
                         log_file=str(path.with_suffix(".log"))))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend.enterDemoMode()
owner = backend.djSession
owner._demo_action("start", "chill")
for n in range(24):
    owner._append_demo_entry("dj_moment", f"Overlay fixture {n} " * 12)
owner.changed.emit()
engine = QQmlApplicationEngine()
qml_warnings = []
engine.warnings.connect(lambda warnings: qml_warnings.extend(warning.toString() for warning in warnings))
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, height)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()


def item(name):
    selected = next((o for o in walk(window.contentItem())
                     if o.objectName() == name and o.isVisible()), None)
    if not selected:
        wait_for(lambda: any(o.objectName() == name and o.isVisible() for o in walk(window.contentItem())))
        return item(name)
    return selected


def y(item):
    return item.mapToScene(QPointF()).y()


def tap(target):
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                     target.mapToScene(target.boundingRect().center()).toPoint())


def overlay(scroll, top, bottom, *, scrolls_under_title=True):
    # A compact loader can expose a visible ScrollView before its layout
    # and internally owned Flickable are ready. Keep the geometry assertions
    # below; only wait for the real viewport to exist before inspecting it.
    wait_for(lambda: scroll.height() > 0 and scroll.property("contentItem") is not None)
    # A nonzero implicit height can precede the first layout pass. Check
    # the actual rendered viewport, without polling for a passing geometry.
    frames = QSignalSpy(window.frameSwapped)
    window.update()
    wait_for(lambda: frames.count() > 0)
    flick = scroll.property("contentItem")
    assert scroll.height() > 0
    if scrolls_under_title:
        assert y(scroll) <= y(top) + 2
        assert flick.property("topMargin") >= top.height()
    else:
        assert y(scroll) >= y(top) + top.height(), (scroll.objectName(), y(scroll), y(top), top.height())
    assert y(scroll) + scroll.height() >= y(bottom) + bottom.height() - 3
    assert flick.property("bottomMargin") >= bottom.height()
    return flick


try:
    wait_for(lambda: not any(o.objectName() == "launchSplash" and o.isVisible()
                             for o in walk(window.contentItem())))
    workbar = item("sessionWorkbar")
    modes = item("sessionModeStrip")
    nav = item("bottomNavigationOverlay")
    dock = item("sessionComposerDock")
    for capsule in (dock, nav, item("sessionWorkbarLeading"), item("sessionWorkbarTrailing")):
        assert capsule.property("highOpacityChrome")
        assert capsule.property("color").alphaF() >= 0.9
    flow = item("sessionHistoryScroll")
    f = overlay(flow, workbar, nav)
    assert f.property("bottomMargin") >= height - y(dock)
    wait_for(lambda: f.property("atYBeginning"))
    if width == 1200:
        meter = item("sessionPlaybackMeter")
        wait_for(lambda: meter.property("animating"))
        start = f.property("contentY")
        f.setProperty("contentY", start + 1000)
        wait_for(lambda: y(meter) + meter.height() < y(flow))
        phase = meter.property("phase")
        QTest.qWait(250)
        assert not meter.property("animating") and meter.property("phase") == phase
        f.setProperty("contentY", start)
        wait_for(lambda: meter.property("phase") != phase)
    tap(item("sessionForecastMode"))
    horizon = item("sessionForecastScroll")
    horizon_flick = overlay(horizon, workbar, nav)
    wait_for(lambda: horizon_flick.property("atYBeginning"))
    assert y(modes) >= y(workbar) + workbar.height() - 2
    horizon_flick.setProperty("contentY", horizon_flick.property("contentY") + y(modes) - y(workbar) - 8)
    QTest.qWait(70)
    assert y(workbar) < y(modes) < y(workbar) + workbar.height()
    horizon_flick.setProperty("contentY", horizon_flick.property("contentY") + workbar.height() + modes.height() + 20)
    QTest.qWait(70)
    assert y(modes) + modes.height() < y(workbar)
    horizon_flick.setProperty("contentY", horizon_flick.property("originY") - horizon_flick.property("topMargin"))
    QTest.qWait(70)
    tap(item("sessionFlowMode"))
    wait_for(flow.isVisible)
    QTest.qWait(240) # finish the deferred reading-position restore
    wait_for(lambda: f.property("atYBeginning"))
    top = y(modes)
    assert top >= y(workbar) + workbar.height() - 2, (top, y(workbar), workbar.height(), f.property("contentY"))
    # Position the actual selector in the workbar’s painted band: the
    # viewport contains that region, and the selector moves with its content.
    f.setProperty("contentY", f.property("contentY") + top - y(workbar) - 8)
    QTest.qWait(80)
    assert y(workbar) < y(modes) < y(workbar) + workbar.height(), (y(workbar), y(modes))
    assert y(flow) <= y(modes)
    if len(sys.argv) > 3:
        assert window.grabWindow().save(str(Path(sys.argv[3]) / f"flow-under-workbar-{width}.png"))
    f.setProperty("contentY", f.property("contentY") + workbar.height() + modes.height() + 20)
    QTest.qWait(65)
    assert y(modes) + modes.height() < y(workbar)
    # Tapping current route must preserve theme, position, focus and team state.
    selected = item("appTab-session")
    label = item("navLabel-session")
    icon = item("navIcon-session")
    selected_colors = label.property("color"), icon.property("iconColor")
    prior = f.property("contentY")
    focus = window.activeFocusItem()
    tap(selected)
    assert selected.property("currentTab")
    assert (label.property("color"), icon.property("iconColor")) == selected_colors
    assert window.property("activeScreen") == "session" and f.property("contentY") == prior
    assert window.activeFocusItem() == focus

    # Switch tabs via a real click even though Flow was painted underneath.
    tap(item("appTab-more"))
    wait_for(lambda: window.property("activeScreen") == "more")
    more = item("moreMenuScroll")
    overlay(more, item("pageToolbar"), nav, scrolls_under_title=False)
    assert item("appTab-more").property("currentTab") and not selected.property("currentTab")
    assert item("navLabel-more").property("color") == selected_colors[0]
    # Standalone Ask DJ also lets its list paint under its composer; the
    # actual input remains a separate interactive surface.
    window.setProperty("activeScreen", "askdj")
    ask = item("askDjScroll")
    chat = item("askDjChatBar")
    # Bindings and the Layout polish can settle on different frames.
    wait_for(lambda: ask.property("bottomOverlay") >= chat.height() + nav.height()
             and y(ask) + ask.height() > y(chat) + chat.height())
    toolbar = next(child for child in ask.parentItem().childItems() if child.objectName() == "pageToolbar")
    wait_for(lambda: y(toolbar) > 0)
    overlay(ask, toolbar, nav, scrolls_under_title=False)
    for name in ("pageToolbarLeading", "pageToolbarTrailing"):
        capsule = next(child for child in walk(toolbar) if child.objectName() == name)
        assert capsule.property("highOpacityChrome")
        assert capsule.property("color").alphaF() >= 0.9
    assert chat.property("highOpacityChrome") and chat.property("color").alphaF() >= 0.9
    tap(item("appTab-trackinsight"))
    wait_for(lambda: window.property("activeScreen") == "trackinsight")
    backend._apply_track_insight_data({
        "track": {"title": "Overlay test", "artist": "Test artist"},
        "analysis": {"summary": "Overlays leave analysis reachable.", "genre": "rock"},
    })
    hero = item("trackInsightSubjectHero")
    motion = item("trackInsightHeroMotionArea")
    scroll = item("trackInsightScroll")
    overlay(scroll, item("pageToolbar"), nav, scrolls_under_title=False)
    if width == 720:
        wait_for(lambda: hero.height() >= scroll.height() - scroll.property("topOverlay")
                 - scroll.property("bottomOverlay") - 2 and motion.height() >= 108)
    else:
        wait_for(lambda: motion.height() >= 76)
    if len(sys.argv) > 3:
        assert window.grabWindow().save(str(Path(sys.argv[3]) / f"insight-hero-{width}.png"))
    hero_height, motion_height = hero.height(), motion.height()
    for route, name in (("settings", "settingsScroll"), ("legal", "informationScroll"),
                        ("privacy", "informationScroll"), ("discover", "discoveryFeed")):
        window.setProperty("activeScreen", route)
        viewport = item(name)
        toolbar = item("pageToolbar")
        overlay(viewport, toolbar, nav, scrolls_under_title=False)
        assert toolbar.property("z") > viewport.property("z"), route
        print(f"{width} {route}: viewport [{y(viewport):.0f},{y(viewport)+viewport.height():.0f}] "
              f"toolbar [{y(toolbar):.0f},{y(toolbar)+toolbar.height():.0f}]", flush=True)

    discover_scroll = item("discoveryFeed")
    discover_flick = discover_scroll.property("contentItem")
    intro = item("discoveryIntroduction")
    glyph = item("introductionGlyph")
    wait_for(lambda: glyph.property("glowing"))
    resting_y = discover_flick.property("contentY")
    glyph_bottom = resting_y + y(glyph) + glyph.height() - y(discover_flick)
    discover_flick.setProperty("contentY", glyph_bottom + 1)
    assert y(glyph) + glyph.height() < y(discover_flick) < y(intro) + intro.height()
    phase = glyph.property("phase")
    QTest.qWait(150)
    assert not glyph.property("glowing") and glyph.property("phase") == phase
    discover_flick.setProperty("contentY", resting_y)
    wait_for(lambda: glyph.property("glowing") and glyph.property("phase") != phase)

    for route in ("queue", "playlists"):
        window.setProperty("activeScreen", route)
        viewport = item("mediaRows")
        toolbar = item("pageToolbar")
        wait_for(lambda viewport=viewport: viewport.height() > 0)
        assert viewport.clip()
        assert y(viewport) >= y(toolbar) + toolbar.height()
        assert y(viewport) + viewport.height() >= y(nav) + nav.height()
        assert viewport.property("bottomMargin") >= nav.height()
    if width == 1200:
        window.resize(1920, 1200)
        wait_for(lambda: window.width() == 1920 and window.height() == 1200)

        def verify_centered(name, expected_width):
            target = item(name)
            QTest.qWait(80)
            midpoint = target.mapToScene(QPointF(target.width() / 2, 0)).x()
            assert abs(midpoint - window.width() / 2) <= 1, (name, midpoint)
            assert abs(target.width() - expected_width) <= 1, (name, target.width())

        backend._music_dna_enabled = backend._music_dna_loaded = True
        backend.musicDnaChanged.emit()
        for route, name in (("queue", "mediaRows"), ("playlists", "mediaRows"), ("askdj", "askDjScroll"),
                            ("trackinsight", "trackInsightScroll"), ("discover", "discoveryFeed"), ("musicdna", "musicDnaScroll"),
                            ("settings", "settingsScroll"), ("legal", "informationScroll"),
                            ("privacy", "informationScroll")):
            window.setProperty("activeScreen", route)
            verify_centered(name, 1000)
        window.setProperty("aboutOpen", True)
        verify_centered("aboutScroll", 1000)
        window.setProperty("aboutOpen", False)
        backend.cfg.log_level = "DEBUG"
        backend.showLogs()
        verify_centered("logsView", 1048)
        backend.hideLogs()
        owner._demo_action("end", None)
        window.setProperty("activeScreen", "session")
        verify_centered("sessionStartCard", 960)
        features = [feature.mapToScene(QPointF()) for feature in walk(item("sessionStartCard"))
                    if feature.objectName() == "sessionWelcomeFeature" and feature.isVisible()]
        assert len(features) == 3 and features[0].x() < features[1].x() < features[2].x()
        assert max(point.y() for point in features) - min(point.y() for point in features) <= 1
        print("Landscape list and More detail columns stay centered", flush=True)
    else:
        owner._demo_action("end", None)
        window.setProperty("activeScreen", "session")
        welcome = item("sessionStartCard")
        idle = item("sessionHistoryScroll")
        overlay(idle, item("sessionWorkbar"), nav, scrolls_under_title=False)
        assert y(welcome) >= y(idle) + 15
        features = [feature.mapToScene(QPointF()) for feature in walk(welcome)
                    if feature.objectName() == "sessionWelcomeFeature" and feature.isVisible()]
        assert len(features) == 3 and features[0].y() < features[1].y() < features[2].y()
        assert max(point.x() for point in features) - min(point.x() for point in features) <= 1
        start = item("sessionStartAction")
        original_language = backend.language
        for language in ("en", "nl", "de", "fr", "es"):
            backend.setLanguage(language)
            QTest.qWait(100)
            assert start.mapToScene(QPointF(0, start.height())).y() < y(nav), language
        backend.setLanguage(original_language)
        window.setProperty("activeScreen", "control")
        favorite = item("playbackControlFavorite")
        wait_for(lambda: favorite.isEnabled() and favorite.width() >= 44 and favorite.height() >= 44)
        original_uri = backend.playback.uri
        point = favorite.mapToScene(favorite.boundingRect().center()).toPoint()
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        assert favorite.property("pressed")
        backend._move_demo_track(1)
        assert backend.playback.uri != original_uri and not backend.currentTrackFavorite
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
        assert not backend.currentTrackFavorite
        tap(favorite)
        assert backend.currentTrackFavorite
        favorite.forceActiveFocus(Qt.TabFocusReason)
        QTest.keyClick(window, Qt.Key.Key_Space)
        assert not backend.currentTrackFavorite

    window.resize(width, height)
    window.setProperty("activeScreen", "session")
    start = item("sessionStartAction")
    owner._running = True
    owner._running_action = "start"
    owner.changed.emit()
    content = start.property("contentItem")
    frames = QSignalSpy(window.frameSwapped)
    window.update()
    wait_for(lambda: frames.count() > 0)
    spinner = next(child for child in walk(content) if child.objectName() == "buttonBusyIndicator")
    label = next(child for child in walk(content)
                 if child.property("text") == backend.t("session_start"))
    assert start.property("busy") and not start.isEnabled()
    assert spinner.mapToScene(QPointF()).x() > label.mapToScene(QPointF(label.width(), 0)).x()
    owner._running = False
    owner._running_action = ""
    owner.changed.emit()
    assert not start.property("busy") and start.isEnabled()

    QTest.qWait(120)
    invalid_insets = [warning for warning in qml_warnings if "PageScrollInsets.qml" in warning]
    assert not invalid_insets, invalid_insets
    print(f"{width}: real scroll behind fixed workbar/docks, moving selector, nav hit, "
          f"insight hero {hero_height:.0f}px / animation {motion_height:.0f}px")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
