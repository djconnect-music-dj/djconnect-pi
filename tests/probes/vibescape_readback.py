import json
import socket
import sys
import tempfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QTimer, qInstallMessageHandler
from PySide6.QtGui import (
    QAccessible,
    QAccessibleActionInterface,
    QColor,
    QGuiApplication,
)
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.brand_theme import apply_palette
from djconnect_pi.config import Config, save_config
from djconnect_pi.i18n import TRANSLATIONS

ROOT = Path(__file__).resolve().parents[2]
TEMP = tempfile.TemporaryDirectory()
OUT = Path(TEMP.name)
warnings = []
qInstallMessageHandler(lambda k, c, m: warnings.append(m))
QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
apply_palette(app)
rows = []


def find(item, name):
    if item.objectName() == name:
        return item
    for c in item.childItems():
        r = find(c, name)
        if r is not None:
            return r
    return None


def exposed_nodes(item):
    yield item.role(), item.text(QAccessible.Text.Name)
    for index in range(item.childCount()):
        child = item.child(index)
        if child and child.isValid() and not child.state().invisible:
            yield from exposed_nodes(child)


def startup_visible(w):
    expression = QQmlExpression(QQmlEngine.contextForObject(w), w, "splashPanel.visible")
    value, undefined = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    assert not undefined
    assert type(value) is bool
    return value


def wait_for_startup(w):
    for _ in range(500):
        if not startup_visible(w):
            return
        QTest.qWait(10)
    raise AssertionError("startup overlay still intercepts input")


def click(w, item):
    assert item and item.property("visible")
    p = item.mapToScene(QPoint(int(item.width() / 2), int(item.height() / 2)))
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, QPoint(int(p.x()), int(p.y())))
    QTest.qWait(100)


with (
    patch(
        "requests.sessions.Session.request",
        side_effect=AssertionError("network forbidden"),
    ),
    patch.object(
        socket.socket, "connect", side_effect=AssertionError("socket forbidden")
    ),
    patch("subprocess.run", side_effect=AssertionError("OS forbidden")),
):
    for width, height, profile in [
        (720, 720, "pi-zero-2w-arm64"),
        (1200, 1920, "pi5-arm64"),
    ]:
        if width != int(sys.argv[1]):
            continue
        cfg = OUT / f"fixture-{width}.json"
        save_config(
            cfg,
            Config(
                language="nl",
                release_profile=profile,
                screen_timeout_seconds=0,
                paired=True,
                device_token="synthetic",
                device_id="djconnect-raspberry-pi-fixture",
                ha_url="http://fixture.invalid",
                active_profile_id="owner",
                explicit_profile_id="owner",
                active_profile_type="personal",
                active_profile_privacy_mode="private",
                log_file=str(OUT / "fixture.log"),
            ),
        )
        b = DJConnectBackend(cfg)
        for timer in b.findChildren(QTimer):
            timer.stop()
        pools = [b._executor, b._session_executor, b._question_executor]
        for pool in pools:
            pool.submit = Mock()
        owner = b.djSession
        e = QQmlApplicationEngine()
        e.rootContext().setContextProperty("djconnect", b)
        e.rootContext().setContextProperty("startWindowed", True)
        e.load(str(ROOT / "src/djconnect_pi/qml/Main.qml"))
        assert e.rootObjects(), warnings
        w = e.rootObjects()[0]
        w.setWidth(width)
        w.setHeight(height)
        if "--slow-splash" in sys.argv:
            w.setProperty("motionStandard", 2000)
        w.setProperty("splashVisible", False)
        w.setProperty("activeScreen", "session")
        w.requestActivate()
        QTest.qWait(500)

        def reset(b=b, owner=owner, w=w):
            b.cfg.paired = True
            b.cfg.active_profile_id = "owner"
            b.cfg.explicit_profile_id = "owner"
            b._demo_mode = False
            owner._session = {
                "session_id": "original-session",
                "runtime_state": "active",
                "selected_mood": "groove",
                "broadcast": {"session": {"session_id": "original-session"}},
            }
            owner._loaded = True
            owner._foreground = True
            owner._caps = {
                "capabilities": {"session_forecast": True},
                "contract_versions": {"session_forecast": 1},
            }
            b.settingsChanged.emit()
            b.pairedChanged.emit()
            b.profileChanged.emit()
            owner.changed.emit()
            w.setProperty("activeScreen", "session")
            QTest.qWait(100)

        for lang in ["nl"]:
            b.setLanguage(lang)
            b._toast_visible = False
            b.toastChanged.emit()
            reset()
            button = find(w.contentItem(), "sessionVibeScapeMode")
            assert button is not None
            assert w.property("vibeScapeAllowed"), (
                w.property("active"),
                b.paired,
                w.property("vibeScapeAllowed"),
            )
            screen = find(w.contentItem(), "djSessionScreen")
            screen.setProperty("forecastMode", True)
            assert screen.property("showForecast")
            w.grabWindow().save(str(OUT / f"{lang}-before.png"))
            if "--slow-splash" in sys.argv:
                assert startup_visible(w), "slow-startup fixture did not exercise overlay"
            wait_for_startup(w)
            point = button.mapToScene(button.boundingRect().center()).toPoint()
            touch_device = QTest.createTouchDevice()
            sequence = QTest.touchEvent(w, touch_device, False)
            sequence.press(0, point, w).commit()
            sequence.release(0, point, w).commit()
            QTest.qWait(100)
            visit = find(w.contentItem(), "vibeScapeVisit")
            w.grabWindow().save(str(OUT / f"{lang}-after.png"))
            assert visit is not None, (
                button.mapToScene(QPoint(0, 0)),
                button.width(),
                button.height(),
                w.property("vibeScapeAllowed"),
                w.property("vibeScapeRequested"),
                w.property("activeScreen"),
                w.property("active"),
                warnings,
            )
            exposed = list(exposed_nodes(QAccessible.queryAccessibleInterface(w)))
            assert (QAccessible.Role.Grouping, "VibeScape") in exposed
            assert exposed.count((QAccessible.Role.Button, "Flow")) == 1
            assert (QAccessible.Role.Button, "Wachtrij") not in exposed
            assert (QAccessible.Role.Button, "Verversen") not in exposed
            status = "vibescape_persona_unavailable" if visit.property("renderable") else "vibescape_unavailable"
            assert (QAccessible.Role.StaticText, TRANSLATIONS[lang][status]) in exposed
            accessible_visit = QAccessible.queryAccessibleInterface(visit)
            assert accessible_visit.text(QAccessible.Text.Description) == TRANSLATIONS[lang]["vibescape_persona_unavailable"]
            strip = find(visit, "vibeScapeModeStrip")
            assert not owner.musicCanvas.toolbar_poll.isActive()
            source_strip = find(screen, "sessionModeStrip")
            assert strip.width() == source_strip.width() == 420
            assert strip.height() == source_strip.height() == 64
            assert abs(strip.mapToScene(QPoint()).y() - source_strip.mapToScene(QPoint()).y()) <= 1
            assert abs(strip.mapToScene(QPoint(210, 0)).x() - w.width() / 2) <= 1
            flow = find(visit, "vibeScapeFlow")
            horizon = find(visit, "vibeScapeForecast")
            selected = find(visit, "vibeScapeSelectedMode")
            persona_status = find(visit, "vibeScapePersonaStatus")
            assert persona_status.isVisible() == visit.property("renderable")
            assert not flow.property("checked") and not horizon.property("checked") and selected.property("checked")
            for locale in ("en", "de", "fr", "es", "nl"):
                b.setLanguage(locale)
                QTest.qWait(30)
                assert horizon.property("text") == "Horizon"
                assert persona_status.property("text") == TRANSLATIONS[locale]["vibescape_persona_unavailable"]
                for mode in (flow, horizon, selected):
                    label = next(item for item in mode.property("contentItem").childItems()
                                 if item.property("text") == mode.property("text"))
                    assert not label.property("truncated") and mode.height() == 48
            control_point = strip.mapToScene(QPoint(210, 32)).toPoint()
            if width == 720:
                point = selected.mapToScene(selected.boundingRect().center()).toPoint()
                sequence.press(0, point, w).commit()
                sequence.release(0, point, w).commit()
                QTest.qWait(100)
            else:
                click(w, selected)
            assert not visit.property("controlsVisible") and not strip.isEnabled()
            QTest.qWait(240)
            assert not strip.isVisible() and strip.opacity() == 0
            actions = QAccessible.queryAccessibleInterface(visit).actionInterface()
            press = QAccessibleActionInterface.pressAction()
            assert actions and press in actions.actionNames()
            actions.doAction(press)
            assert visit.property("controlsVisible")
            visit.hideControls()
            canvas_point = QPoint(w.width() // 2, 300)
            QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, canvas_point)
            QTest.qWait(50)
            assert not visit.property("controlsVisible")
            strength = QQmlExpression(QQmlEngine.contextForObject(visit), visit, "touches[0]?.strength || 0")
            assert strength.evaluate() == (0, False)
            assert visit.property("persona") == ""
            owner._session.update(dj_persona="home_dj", persona_revision=0)
            owner._session["broadcast"]["session"].update(dj_persona="home_dj", persona_revision=0)
            owner.changed.emit()
            assert visit.property("persona") == "home_dj"
            assert not persona_status.isVisible()
            QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, canvas_point)
            assert strength.evaluate() == (2.4, False)
            visit.setProperty("touches", [])
            QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, canvas_point)
            assert strength.evaluate() == (0, False)
            stroke_end = canvas_point + QPoint(40, 0)
            QTest.mouseMove(w, stroke_end)
            QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, stroke_end)
            assert strength.evaluate() == (0.8, False)
            visit.setProperty("touches", [])
            margin_point = strip.mapToScene(QPoint(210, strip.height() + 6)).toPoint()
            QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, margin_point)
            QTest.mouseMove(w, canvas_point)
            QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, canvas_point)
            assert strength.evaluate() == (0, False) and not visit.property("controlsVisible")
            QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, margin_point)
            QTest.qWait(50)
            assert visit.property("controlsVisible") and strip.isVisible() and strip.isEnabled()
            assert w.property("vibeScapeRequested")  # The reveal tap must not choose an underlying mode.
            QTest.qWait(240)
            assert strip.opacity() == 1
            # Moving onto a visible control pauses the real timeout; leaving starts it again.
            QTest.mouseMove(w, canvas_point)
            QTest.mouseMove(w, control_point)
            QTest.qWait(3100)
            assert visit.property("controlsVisible") and visit.property("controlsHovered")
            hidden = QSignalSpy(visit.controlsVisibleChanged)
            QTest.mouseMove(w, canvas_point)
            assert not visit.property("controlsHovered") and not visit.property("controlsEngaged")
            # A fixed qWait can return while the elapsed QML timer is queued,
            # e.g. after a scheduling pause. Require the real hide signal.
            if not hidden.count():
                assert hidden.wait(4000), "controls did not auto-hide after pointer exit"
            assert hidden.count() == 1 and not visit.property("controlsVisible")
            assert not strip.isEnabled()
            QTest.mouseMove(w, margin_point)
            QTest.qWait(50)
            assert visit.property("controlsVisible") and visit.property("controlsHovered")
            QTest.mouseMove(w, canvas_point)
            visit.hideControls()
            QTest.keyClick(w, Qt.Key_Tab)
            QTest.qWait(50)
            assert visit.property("controlsVisible") and flow.property("activeFocus")
            QTest.qWait(3200)
            assert visit.property("controlsVisible") and flow.property("activeFocus")
            final_control = find(visit, "vibeScapeHelpButton") if visit.property("renderable") else selected
            QTest.keyClick(w, Qt.Key_Backtab)
            QTest.qWait(30)
            assert final_control.property("activeFocus"), w.activeFocusItem().objectName()
            QTest.keyClick(w, Qt.Key_Tab)
            assert flow.property("activeFocus")
            QTest.keyClick(w, Qt.Key_Tab)
            assert horizon.property("activeFocus")
            assert visit.setProperty("reduceMotion", True)
            visit.hideControls()
            assert not strip.isVisible() and strip.opacity() == 0
            visit.showControls()
            assert strip.isVisible() and strip.opacity() == 1
            assert visit.setProperty("reduceMotion", False)
            assert not w.property("screenBlanked")
            assert owner._session["session_id"] == "original-session"
            b.temporaryWakeRequested.emit(10, True)  # Legacy requests may wake the screen without navigation.
            QTest.qWait(30)
            assert find(w.contentItem(), "vibeScapeVisit") is not None
            broadcast = owner._session["broadcast"]
            assert visit.property("persona") == "home_dj" and visit.property("baselineMotion") == 0.30
            owner._session.update(dj_persona="radio_dj", persona_revision=2)
            broadcast["session"].update(dj_persona="club_dj", persona_revision=1)
            owner.changed.emit()
            assert visit.property("persona") == "radio_dj" and visit.property("baselineMotion") == 0.24
            broadcast["session"]["persona_revision"] = 2
            owner.changed.emit()
            assert visit.property("persona") == "" and visit.property("baselineMotion") == 0.12
            assert find(visit, "vibeScapeCompactField") is None
            assert find(visit, "vibeScapeShader") is None
            if visit.property("renderable"):
                tint = QColor(visit.property("scenePalette").toVariant()[0])
                fill = visit.property("color")
                for channel in ("red", "green", "blue"):
                    assert abs(getattr(fill, channel)() - round(getattr(tint, channel)() * 0.025)) <= 1
                stable_phase = visit.property("phase")
                QTest.qWait(170)
                assert visit.property("phase") == stable_phase
            visit.impulse(80, 180, 2.4)
            assert strength.evaluate() == (0, False)
            broadcast["session"].update(dj_persona="radio_dj", persona_revision=2)
            owner.changed.emit()
            assert visit.property("persona") == "" and visit.property("baselineMotion") == 0.12
            broadcast["session"]["dj_persona"] = "club_dj"
            broadcast["session"]["persona_revision"] = 3
            owner.changed.emit()
            assert visit.property("persona") == "club_dj" and visit.property("baselineMotion") == 0.20
            broadcast["session"]["persona_revision"] = 1
            owner.changed.emit()
            assert visit.property("persona") == "club_dj" and visit.property("baselineMotion") == 0.20
            assert find(w.contentItem(), "vibeScapeVisit") is visit
            for value, speed, excursion in (
                (0.0, 0.22, 0.35), (0.25, 0.61, 0.675), (0.5, 1, 1),
                (0.75, 1.375, 1.3), (1.0, 1.75, 1.60),
            ):
                assert visit.setProperty("dynamics", value)
                assert abs(visit.property("motionSpeed") - speed) < 1e-8
                assert abs(visit.property("motionExcursion") - excursion) < 1e-8
            broadcast["session"].update(dj_persona="festival_dj", persona_revision=4)
            owner.changed.emit()
            assert visit.property("dynamics") == 1
            assert abs(visit.property("motionSpeed") - 1.90) < 1e-8
            assert abs(visit.property("motionExcursion") - 1.95) < 1e-8
            broadcast["playback"] = {
                "item_id": "first-track", "state": "playing", "title": "Fixture track",
                "updated_at": "2026-11-30T15:00:00Z",
            }
            owner.changed.emit()
            composition = visit.property("composition")
            touches = QQmlExpression(QQmlEngine.contextForObject(visit), visit, "touches.length")
            assert visit.setProperty("dynamics", 0.62)
            visit.impulse(80, 180, 2.4)
            broadcast["playback"]["updated_at"] = "2026-11-30T15:00:01Z"
            owner.changed.emit()
            assert touches.evaluate() == (1, False)
            assert visit.property("composition") == composition
            visit.impulse(86, 186, 0.8)
            assert touches.evaluate() == (1, False)
            stroke_start = visit.property("touchClock")
            for frame in range(1, 5):
                assert visit.setProperty("touchClock", stroke_start + frame * 0.033)
                visit.impulse(86 + frame * 8, 186, 0.8)
                assert touches.evaluate() == (min(frame + 1, 4), False)
            assert visit.setProperty("touches", [])
            visit.impulse(80, 180, 2.4)
            for item, new_track in (("second-track", True), ("", False), ("second-track", False), ("third-track", True)):
                assert touches.evaluate() == (1, False)
                if item:
                    broadcast["playback"] = {
                        "item_id": item, "state": "playing", "title": "Fixture track",
                        "updated_at": "2026-11-30T15:00:00Z",
                    }
                else:
                    broadcast.pop("playback")
                owner.changed.emit()
                assert find(w.contentItem(), "vibeScapeVisit") is visit
                assert touches.evaluate() == (0, False)
                updated_composition = visit.property("composition")
                assert (updated_composition != composition) == new_track
                composition = updated_composition
                assert visit.property("dynamics") == 0.62
                visit.impulse(80, 180, 2.4)
            assert visit.setProperty("dynamics", 0.5)
            assert visit.setProperty("touches", [])
            if profile == "pi-zero-2w-arm64" or "--mesa-dynamics" in sys.argv:
                field = find(visit, "vibeScapeCompactField" if width == 720 else "vibeScapeShader")
                assert visit.property("renderable") and field is not None
                if width == 720:
                    assert field.width() == field.height() == 180
                    assert find(visit, "vibeScapeShader") is None
                    visit.setProperty("reduceMotion", True)
                    QTest.qWait(120)
                    phase = visit.property("phase")
                    def field_pixels(window):
                        return window.grabWindow().copy(32, 270, 650, 200)
                    still = field_pixels(w)
                    assert len({still.pixel(x, y) for x in range(0, 650, 8)
                                for y in range(0, 200, 8)}) > 15
                    QTest.qWait(220)
                    assert phase == visit.property("phase") and still == field_pixels(w)
                    visit.setProperty("reduceMotion", False)
                    QTest.qWait(350)
                    assert phase < visit.property("phase") and still != field_pixels(w)
                slider = find(visit, "vibeScapeDynamics")
                percent = find(visit, "vibeScapeDynamicsPercent")
                help_button = find(visit, "vibeScapeHelpButton")
                click(w, help_button)
                close_help = find(w.contentItem(), "vibeScapeCloseHelp")
                assert close_help.hasActiveFocus() and visit.property("controlsVisible")
                modal_actions = [
                    name for role, name in exposed_nodes(QAccessible.queryAccessibleInterface(w))
                    if role in (QAccessible.Role.Button, QAccessible.Role.Slider)
                ]
                assert modal_actions == [TRANSLATIONS["nl"]["close"]], modal_actions
                for modifier in (Qt.NoModifier, Qt.ShiftModifier):
                    QTest.keyClick(w, Qt.Key_Tab, modifier)
                    assert close_help.hasActiveFocus()
                QTest.keyClick(w, Qt.Key_Escape)
                assert not close_help.isVisible() and help_button.hasActiveFocus()
                click(w, help_button)
                click(w, close_help)
                assert not close_help.isVisible() and help_button.hasActiveFocus()
                QTest.mouseMove(w, QPoint(w.width() // 2, w.height() // 2))
                visit.forceActiveFocus()
                QTest.keyClick(w, Qt.Key_Backtab)
                assert help_button.property("visualFocus")
                QTest.keyClick(w, Qt.Key_Space)
                QTest.qWait(100)
                assert close_help.property("visualFocus")
                QTest.keyClick(w, Qt.Key_Escape)
                QTest.qWait(100)
                assert help_button.property("visualFocus") and visit.property("controlsEngaged")
                assert slider.property("visible") and slider.height() >= 44
                handle = slider.property("handle")
                frame = w.grabWindow()
                thumb_center = handle.mapToScene(handle.boundingRect().center()) * frame.devicePixelRatio()
                assert frame.pixelColor(thumb_center.toPoint()).lightness() > 225
                assert visit.property("dynamics") == 0.5
                for locale in ("en", "nl", "de", "fr", "es"):
                    b.setLanguage(locale)
                    QTest.qWait(30)
                    assert accessible_visit.text(QAccessible.Text.Description) == TRANSLATIONS[locale]["vibescape_world_festival"]
                    assert percent.property("text") == TRANSLATIONS[locale]["vibescape_dynamics_percent"].replace("%1", "50")
                    assert find(visit, "vibeScapeDynamicsCalm").property("text") == TRANSLATIONS[locale]["vibescape_dynamics_calm"]
                    assert find(visit, "vibeScapeDynamicsIntense").property("text") == TRANSLATIONS[locale]["vibescape_dynamics_intense"]
                    follow = find(visit, "vibeScapeDynamicsFollow")
                    reset_button = find(visit, "vibeScapeResetDynamics")
                    assert follow.property("text") == TRANSLATIONS[locale]["vibescape_dynamics_default"]
                    assert QAccessible.queryAccessibleInterface(reset_button).text(QAccessible.Text.Name) == follow.property("text")
                    assert not follow.property("truncated")
                point = slider.mapToScene(QPoint(int(slider.width() * 0.8), int(slider.height() / 2))).toPoint()
                QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, point)
                QTest.qWait(100)
                value = visit.property("dynamics")
                assert 0.65 < value < 0.95, value
                assert percent.property("text") == TRANSLATIONS["es"]["vibescape_dynamics_percent"].replace("%1", str(int(value * 100 + 0.5)))
                mode = find(visit, "vibeScapeDynamicsMode")
                assert mode.property("text") == TRANSLATIONS["es"]["vibescape_dynamics_manual"]
                click(w, find(visit, "vibeScapeResetDynamics"))
                assert visit.property("dynamics") == slider.property("value") == 0.5
                assert mode.property("text") == TRANSLATIONS["es"]["vibescape_dynamics_default"]
                # Fixed phase and composition isolate the geometry from animation and status labels.
                assert visit.setProperty("reduceMotion", True)
                relevant_area = (width // 8, height // 3, width * 3 // 4, height // 3)
                fingerprints = {}
                for revision, persona in enumerate(("home_dj", "radio_dj", "club_dj", "festival_dj", "home_dj"), 5):
                    broadcast["session"].update(dj_persona=persona, persona_revision=revision)
                    owner.changed.emit()
                    assert visit.property("persona") == persona
                    assert accessible_visit.text(QAccessible.Text.Description) == TRANSLATIONS["es"]["vibescape_world_" + persona.removesuffix("_dj")]
                    QTest.qWait(120)
                    image = w.grabWindow().copy(*relevant_area)
                    digest = sha256(image.constBits()).digest()
                    assert fingerprints.get(persona, digest) == digest
                    fingerprints[persona] = digest
                    if persona == "home_dj" and width == 720:
                        # Keep phase fixed while sampling an admitted contact over the ribbon.
                        assert visit.setProperty("touchClock", 0.16)
                        assert visit.setProperty("touches", [{"x": 0.0, "y": -0.30, "at": 0, "strength": 2.4}])
                        QTest.qWait(120)
                        assert w.grabWindow().copy(*relevant_area) != image
                        assert visit.setProperty("touches", [])
                        QTest.qWait(120)
                        assert w.grabWindow().copy(*relevant_area) == image
                assert len(set(fingerprints.values())) == 4
                assert visit.setProperty("reduceMotion", False)
                b.setLanguage(lang)
                QTest.qWait(30)
            else:
                assert not visit.property("renderable")  # CI software scenegraph.
                assert not find(visit, "vibeScapeDynamics").property("visible")
            im = w.grabWindow()
            assert not im.isNull()
            assert im.save(str(OUT / f"{lang}-native-main.png"))
            click(w, find(w.contentItem(), "vibeScapeFlow"))
            assert find(w.contentItem(), "vibeScapeVisit") is None
            assert not screen.property("showForecast")
            assert w.property("activeScreen") == "session"
            assert (
                w.property("vibeScapeOwner") == ""
                and w.property("vibeScapeSession") == ""
            )
            rows.append(
                {
                    "profile": profile,
                    "locale": lang,
                    "case": "click-entry-render-flow-return",
                }
            )
            for withdrawal in [
                "session",
                "profile",
                "background",
                "unpaired",
                "lifecycle",
                "navigation",
            ]:
                reset()
                click(w, find(w.contentItem(), "sessionVibeScapeMode"))
                assert find(w.contentItem(), "vibeScapeVisit")
                if withdrawal == "session":
                    owner._session["session_id"] = "successor"
                    owner.changed.emit()
                elif withdrawal == "profile":
                    b.cfg.active_profile_id = "successor"
                    b.profileChanged.emit()
                    owner.changed.emit()
                elif withdrawal == "background":
                    w.hide()
                elif withdrawal == "unpaired":
                    b.cfg.paired = False
                    b.pairedChanged.emit()
                elif withdrawal == "lifecycle":
                    owner._session["runtime_state"] = "ending"
                    owner.changed.emit()
                else:
                    w.setProperty("activeScreen", "now")
                assert not w.property("vibeScapeRequested"), withdrawal  # Immediate intent withdrawal.
                QTest.qWait(60)
                assert find(w.contentItem(), "vibeScapeVisit") is None, withdrawal
                if withdrawal == "background":
                    w.show()
                    w.requestActivate()
                    QTest.qWait(60)
                assert not w.property("vibeScapeRequested"), withdrawal
                rows.append({"profile": profile, "locale": lang, "case": withdrawal})
            reset()
            click(w, find(w.contentItem(), "sessionVibeScapeMode"))
            click(w, find(w.contentItem(), "vibeScapeForecast"))
            assert not w.property("vibeScapeRequested")
            assert screen.property("showForecast")
            owner._retained_flow = [{
                "session_id": "original-session", "entry_id": f"entry-{index}", "turn_id": f"turn-{index}",
                "kind": "conversation_dj", "role": "assistant", "input_type": "text",
                "occurred_at": "2026-01-02T10:01:00Z", "retained_until": "2099-01-01T00:00:00Z",
                "text": "Synthetische regel. " * 18,
            } for index in range(12)]
            owner._retained_flow[0].update(
                kind="dj_moment", moment_type="live_impression", archive_basis="public_live_impression_v1",
                live_impression_display={"lead": "Korte indruk"},
            )
            owner.changed.emit()
            for return_to in ("sessionForecastScroll", "sessionHistoryScroll"):
                forecast = return_to == "sessionForecastScroll"
                screen.setProperty("forecastMode", forecast)
                QTest.qWait(120)
                reader = find(screen, return_to).property("contentItem")
                view = find(screen, return_to)
                end, _ = QQmlExpression(QQmlEngine.contextForObject(view), view, "insetBounds.end").evaluate()
                offset = min(reader.property("contentY") + 12, end)
                reader.setProperty("contentY", offset)
                if not forecast:
                    flow_rows = find(screen, "sessionConversationRows")
                    assert flow_rows.property("count") == 12
                    expand = find(screen, "sessionRetainedImpressionExpand")
                    assert expand is not None
                    card = expand.parentItem()
                    while card.objectName() != "sessionConversationCard":
                        card = card.parentItem()
                    expand.clicked.emit()
                    assert card.property("impressionExpanded")
                click(w, find(w.contentItem(), "sessionVibeScapeMode"))
                if not forecast:
                    assert isValid(card) and card.property("impressionExpanded")
                assert find(w.contentItem(), "vibeScapeVisit").property("activeFocus")
                QTest.keyClick(w, Qt.Key_Escape)
                QTest.qWait(80)
                assert not w.property("vibeScapeRequested") and screen.property("showForecast") == forecast
                assert (QAccessible.Role.Button, "Wachtrij") in exposed_nodes(QAccessible.queryAccessibleInterface(w))
                assert button.hasActiveFocus(), w.activeFocusItem().objectName()
                assert find(screen, return_to).property("contentItem") is reader
                assert abs(reader.property("contentY") - offset) <= 1, (return_to, offset, reader.property("contentY"), end)
            if profile == "pi-zero-2w-arm64":
                # The selector normally scrolls out of reach here. Open through
                # the same route to exercise a deep anchor during a live insertion.
                reader.setProperty("contentY", min(offset + 600, end))
                QTest.qWait(120)
                anchor = QQmlExpression(QQmlEngine.contextForObject(screen), screen,
                                        "rememberFlow(); JSON.stringify(flowReturn)")
                before = json.loads(anchor.evaluate()[0])
                assert before
                open_visit = QQmlExpression(QQmlEngine.contextForObject(w), w, "openVibeScape(64)")
                open_visit.evaluate()
                QTest.qWait(150)
                assert not open_visit.hasError() and find(w.contentItem(), "vibeScapeVisit")
                entry = dict(owner._retained_flow[-1], entry_id="while-vibescape", turn_id="while-vibescape")
                owner._retained_flow = [*owner._retained_flow, entry]
                owner._notify_flow_rows()
                QTest.qWait(120)
                assert flow_rows.property("count") == 13
                QTest.keyClick(w, Qt.Key.Key_Escape)
                restore = screen.findChild(QObject, "sessionArtworkReadingRestore")
                QTest.qWait(40)
                for _ in range(45):
                    if not w.property("vibeScapeRequested") and not restore.property("running"):
                        break
                    QTest.qWait(20)
                assert not restore.property("running")
                target = QQmlExpression(QQmlEngine.contextForObject(screen), screen,
                                        f"flowTarget({json.dumps(before)})")
                restored = target.evaluate()[0]
                assert not target.hasError() and restored is not None
                restored_offset = restored.mapToItem(reader, QPointF()).y()
                assert abs(restored_offset - before["offset"]) <= 1, (before, restored_offset)
                owner._retained_flow = owner._retained_flow[:-1]
                owner._notify_flow_rows()
                QTest.qWait(120)
                reader.setProperty("contentY", offset)
                QTest.qWait(120)
            # Local gestures never send actions. Foreground recovery and returning
            # to Flow or Horizon can restart their independent read-only work.
            jobs = [
                getattr(c.args[0], "__qualname__", "")
                for pool in pools
                for c in pool.submit.call_args_list
            ]
            assert all(
                name in {"SessionController._launch.<locals>.worker", "MusicCanvas.refresh_toolbar.<locals>.worker"}
                for name in jobs
            ), jobs
            assert (
                owner._running_action in ("", "refresh") and not owner._question_running
            ), owner._running_action
            for pool in pools:
                pool.submit.reset_mock()
        wait_for_startup(w)
        owner.invalidate()
        b._set_busy(False)
        b.cfg.paired = False
        b.cfg.active_profile_id = b.cfg.explicit_profile_id = ""
        b.pairedChanged.emit()
        b.profileChanged.emit()
        # Entering Demo wakes the display for its first seeded track.
        with patch("subprocess.run"):
            assert b.enterDemoMode()
        w.setProperty("activeScreen", "session")
        assert not w.property("vibeScapeAllowed")
        for pool in pools:
            pool.submit.reset_mock()
        owner.start("groove")
        QTest.qWait(120)
        intro_skip = find(w.contentItem(), "sessionIntroductionSkip")
        if intro_skip is not None and intro_skip.isVisible():
            click(w, intro_skip)
        assert w.property("vibeScapeAllowed")
        if w.property("trackArtworkOpen"):
            w.setProperty("trackArtworkOpen", False)
            QTest.qWait(120)
        click(w, find(w.contentItem(), "sessionVibeScapeMode"))
        assert find(w.contentItem(), "vibeScapeVisit")
        assert w.property("vibeScapeOwner") == ""
        owner.end("demo-session")
        assert not w.property("vibeScapeRequested")
        owner.start("groove")
        QTest.qWait(120)
        assert not w.property("vibeScapeRequested")
        click(w, find(w.contentItem(), "sessionVibeScapeMode"))
        assert find(w.contentItem(), "vibeScapeVisit")
        b.exitDemoMode()
        assert not w.property("vibeScapeRequested")
        for pool in pools:
            pool.submit.assert_not_called()
        rows.append({"profile": profile, "case": "local-demo"})
        touch = QTest.createTouchDevice()

        def edge_swipe(second=None, window=w, device=touch):
            sequence = QTest.touchEvent(window, device, False)
            sequence.press(0, QPoint(5, 245), window).commit()
            if second:
                sequence.stationary(0).press(1, second, window).commit()
            sequence.move(0, QPoint(155, 249), window)
            if second:
                sequence.stationary(1)
            sequence.commit()
            sequence.release(0, QPoint(155, 249), window)
            if second:
                sequence.release(1, second, window)
            sequence.commit()
            QTest.qWait(70)

        reset()
        w.setProperty("activeScreen", "settings")
        edge_swipe(QPoint(width - 8, 290))
        assert w.property("activeScreen") == "settings"
        edge_swipe()
        assert w.property("activeScreen") == "more"
        w.setProperty("activeScreen", "legal")
        edge_swipe()
        assert w.property("activeScreen") == "more"
        w.setProperty("activeScreen", "session-history")
        edge_swipe()
        assert w.property("activeScreen") == "session"
        edge_swipe()
        assert w.property("activeScreen") == "session"
        b.shutdown()
        QTest.qWait(20)
        delete(w)
        delete(e)
        for p in pools:
            p.shutdown(wait=True, cancel_futures=True)
        delete(b)
errors = [
    m
    for m in warnings
    if any(
        x in m
        for x in [
            "ReferenceError",
            "TypeError",
            "Error:",
            "Cannot assign",
            "Binding loop detected",
            "failed to load",
        ]
    )
]
(OUT / "verification.json").write_text(
    json.dumps(
        {
            "cases": rows,
            "warnings": warnings,
            "errors": errors,
            "scope": "SYNTHETIC_VM_NOT_INSTALLED_NOT_PI_GPU",
        },
        indent=2,
    )
)
assert not errors, errors
print("PASS:", len(rows), "synthetic VibeScape admission/exit cases; no GPU claim")
