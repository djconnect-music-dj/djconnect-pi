"""Drive the real game controls through the application's activity catcher."""
import math
import os
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QMetaObject,
    QObject,
    QPointF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QGuiApplication, QKeyEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def find(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        match = find(child, name)
        if match is not None:
            return match
    return None


def center(item):
    assert item and item.isVisible() and item.isEnabled()
    return item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()


def click(window, point):
    QTest.mouseMove(window, point)
    QTest.qWait(40)
    QTest.mousePress(window, Qt.LeftButton, pos=point)
    QTest.qWait(40)
    QTest.mouseRelease(window, Qt.LeftButton, pos=point)


def send_key(window, key):
    for event_type in (QEvent.KeyPress, QEvent.KeyRelease):
        QCoreApplication.sendEvent(window, QKeyEvent(event_type, key, Qt.NoModifier))


def wait_for(predicate, message):
    for _ in range(120):
        if predicate():
            return
        QTest.qWait(30)
    raise AssertionError(message)


def wait_for_frame(window):
    frames = QSignalSpy(window.frameSwapped)
    window.update()
    wait_for(lambda: frames.count() > 0, "Games fixture did not render a frame")


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width = int(sys.argv[1])
config_path = Path(sys.argv[2])
save_config(config_path, Config(
    language="nl", release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    screen_timeout_seconds=30, pin_protection="games", log_file=str(config_path.with_suffix(".log")),
))
backend = DJConnectBackend(config_path)
audio_module = ModuleType("PySide6.QtMultimedia")
audio_module.QMediaDevices = Mock(return_value=Mock(audioInputs=Mock(return_value=[]), audioOutputs=Mock(return_value=[])))
audio_module_patch = patch.dict(sys.modules, {audio_module.__name__: audio_module})
audio_module_patch.start()
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend.enterDemoMode()
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
height = int(sys.argv[3]) if len(sys.argv) > 3 else (1920 if width == 1200 else 720)
window.resize(width, height)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "session")
window.requestActivate()

try:
    content = window.contentItem()
    audio_module.QMediaDevices.assert_not_called()
    pin_loader = window.findChild(QObject, "gamesPinLoader")
    assert pin_loader is not None
    assert (pin_loader.property("item") is not None) == (width >= 900)
    assert (find(content, "gamesPanel") is not None) == (width >= 900)
    wait_for(lambda: window.isActive() and ((splash := find(content, "launchSplash")) is None
                                            or not splash.isVisible()), "Games test window did not become ready")
    wait_for_frame(window)
    click(window, center(find(content, "appTab-more")))
    wait_for(lambda: window.property("activeScreen") == "more", "More tab did not open")
    wait_for(lambda: (entry := find(content, "openGamesMenuItem")) is not None and entry.isVisible(),
             "Missing Games menu item")
    wait_for_frame(window)
    games_menu = find(content, "openGamesMenuItem")
    viewport = find(content, "moreMenuScroll").property("contentItem")
    item_y = games_menu.mapToItem(viewport.property("contentItem"), games_menu.boundingRect().center()).y()
    origin = viewport.property("originY")
    maximum = origin + max(0, viewport.property("contentHeight") - viewport.height())
    viewport.setProperty("contentY", min(maximum, max(origin, item_y - viewport.height() / 2)))
    wait_for_frame(window)
    click(window, center(games_menu))
    wait_for(lambda: window.property("activeScreen") == "games", "Games menu touch did not open the route")
    game = find(content, "gamesPanel")
    assert not game.isVisible() and not game.property("gameplayActive")
    wait_for(lambda: (pin_input := find(content, "gamePinInput")) is not None
             and pin_input.isVisible() and pin_input.hasActiveFocus(), "Games PIN did not receive focus")
    prompt = find(content, "gamePinPrompt")
    assert prompt.isVisible() and prompt.property("text") == backend.t("games_pin_prompt")
    for _ in range(4):
        QTest.keyClick(window, Qt.Key.Key_1)
    QTest.keyClick(window, Qt.Key.Key_Return)
    assert find(content, "gamePinError").isVisible() and not game.isVisible()
    click(window, center(find(content, "gamePinCancel")))
    assert window.property("activeScreen") == "more"
    QTest.qWait(120)
    assert (find(content, "gamesPanel") is not None) == (width >= 900)
    assert (pin_loader.property("item") is not None) == (width >= 900)
    window.setProperty("activeScreen", "games")
    QTest.qWait(220)
    game = find(content, "gamesPanel")
    assert not game.isVisible()
    audio_module.QMediaDevices.assert_not_called()
    assert not find(content, "gamePinSubmit").isEnabled()
    backend.cfg.screen_timeout_seconds = 2
    backend.screenTimeoutChanged.emit()
    assert QMetaObject.invokeMethod(window, "restartIdleTimer")
    for digit in "4321":
        click(window, center(find(content, f"gamePinDigit-{digit}")))
        QTest.qWait(640)
        assert not window.property("screenBlanked")
    backend.cfg.screen_timeout_seconds = 30
    backend.screenTimeoutChanged.emit()
    click(window, center(find(content, "gamePinSubmit")))
    QTest.qWait(120)
    assert game.isVisible() and game.property("gameplayActive")
    audio_module.QMediaDevices.assert_called_once_with(backend)
    wait_for(lambda: (pin_loader.property("item") is not None) == (width >= 900),
             "Compact Games PIN prompt was retained after unlocking")
    start = find(game, "gameStart")
    pad = find(game, "gameDirectionPad")
    card = find(game, "gameContentCard")
    viewport = find(game, "gameViewport")
    instructions = find(game, "gameInstructions")
    portrait = width >= 900 and height > width

    def bottom(item):
        return item.mapToScene(QPointF(0, item.height())).y()

    def top(item):
        return item.mapToScene(QPointF(0, 0)).y()

    canvas = find(game, "gameCanvas")
    assert canvas.width() > 0 and abs(canvas.width() / 320 - canvas.height() / game.property("boardHeight")) < 0.001
    blanking = []
    start_visibility = []
    window.screenBlankedChanged.connect(lambda: blanking.append(window.property("screenBlanked")))
    start.visibleChanged.connect(lambda: start_visibility.append(start.isVisible()))
    for name, direction, controlled in (
        ("pong", "up", "paddleY"),
        ("asteroids", "left", "shipX"),
        ("fly", "up", "planeY"),
        ("pacman", "up", "pacmanTurnDY"),
    ):
        click(window, center(find(game, f"gameSelect-{name}")))
        assert game.property("gameId") == name and start.isVisible()
        QTest.qWait(30)
        logical_height = game.property("boardHeight")
        base_height = 340 if name == "asteroids" else 170
        logical_width = game.property("boardWidth")
        assert math.isclose(canvas.width() / canvas.height(), logical_width / logical_height)
        if width == 720 and name == "asteroids":
            print(f"{width}×{height}: Meteor Run uses {canvas.width():.1f}/{viewport.width():.1f} px width "
                  f"at equal scale ({logical_width:.0f}×{logical_height:.0f} logical board)")
            assert canvas.width() >= (viewport.width() - 8) * 0.97, (canvas.width(), viewport.width())
            assert logical_width > 320
        else:
            assert logical_width == 320
        assert instructions.isVisible() and instructions.height() > 0
        assert bottom(viewport) < bottom(pad) < bottom(instructions) <= bottom(card)
        assert bottom(card) <= height - (120 if width < 900 else 130) + 1
        if portrait:
            assert math.isclose(bottom(card), height - 130, abs_tol=1)
            assert viewport.height() > height * 0.64
            gap_above, gap_below = top(pad) - bottom(viewport), top(instructions) - bottom(pad)
            assert gap_above >= 32 and gap_below >= 32, (name, gap_above, gap_below)
            assert logical_height > base_height
            assert abs(center(canvas).y() - center(viewport).y()) <= 1
            assert math.isclose(canvas.height(), viewport.height() - 8, abs_tol=1)
        else:
            assert logical_height == base_height
            assert viewport.height() <= (viewport.width() - 8) * logical_height / 320 + 9
        print(width, height, name, "card", round(card.height()), "viewport", round(viewport.height()),
              "canvas", round(canvas.height()), "pad", round(pad.height()))
        if name == "asteroids" and (directory := os.getenv("DJCONNECT_PI_GAMES_SNAPSHOT_DIR")):
            assert window.grabWindow().save(str(Path(directory) / f"meteor-field-{width}.png"))
        canvas_corner = canvas.mapToScene(QPointF(canvas.width(), canvas.height()))
        assert canvas_corner.x() <= window.width() and canvas_corner.y() <= window.height()
        click(window, center(start))
        assert game.property("playing"), (width, name, window.isActive(), game.property("gameplayActive"))
        if name == "asteroids":
            left = canvas.mapToScene(QPointF(1, canvas.height() / 2)).toPoint()
            right = canvas.mapToScene(QPointF(canvas.width() - 1, canvas.height() / 2)).toPoint()
            click(window, left)
            assert game.property("shipX") == 24
            click(window, right)
            assert game.property("shipX") == logical_width - 24
            game.setProperty("asteroidBulletActive", False)
        if name == "pong":
            click(window, canvas.mapToScene(QPointF(canvas.width() / 2, canvas.height() / 4)).toPoint())
            assert abs(game.property("paddleY") - logical_height / 4) <= 1
        point = center(find(pad, f"gamePad-{direction}"))
        QTest.mouseMove(window, point)
        QTest.qWait(40)
        start_visibility.clear()
        for _ in range(2):
            previous = game.property(controlled)
            QTest.mousePress(window, Qt.LeftButton, pos=point)
            assert game.property("playing") and not start.isVisible(), (width, name, blanking)
            QTest.qWait(40)
            QTest.mouseRelease(window, Qt.LeftButton, pos=point)
            assert game.property("playing") and not start.isVisible(), (width, name, blanking)
            if name != "pacman":
                assert game.property(controlled) < previous
            else:
                assert game.property(controlled) == -1
        assert not start_visibility, (width, name, start_visibility)
    assert not blanking, blanking

    if portrait:
        for name, entity in (("pong", "paddleY"), ("fly", "planeY")):
            click(window, center(find(game, f"gameSelect-{name}")))
            click(window, canvas.mapToScene(QPointF(canvas.width() * 0.5, canvas.height() * 0.8)).toPoint())
            assert abs(game.property(entity) - game.property("boardHeight") * 0.8) < 1
            assert game.property(entity) > 170
        click(window, center(find(game, "gameSelect-pacman")))
        click(window, center(start))
        resize_timer = next(timer for timer in game.findChildren(QObject)
                            if timer.metaObject().className() == "QQmlTimer" and timer.property("interval") == 33)
        assert QMetaObject.invokeMethod(resize_timer, "stop", Qt.DirectConnection)
        game.setProperty("score", 17)
        assert game.setProperty("pellets", engine.evaluate("[0, 3]"))
        initial_height = game.property("boardHeight")
        initial_y = game.property("pacmanY")
        window.resize(width, height - 240)
        QTest.qWait(70)
        assert game.property("boardHeight") < initial_height
        assert game.property("pacmanY") < initial_y
        assert game.property("playing") and game.property("score") == 17
        assert game.property("pellets").toVariant() == [0, 3]
        window.resize(width, height)
        QTest.qWait(70)
        assert math.isclose(game.property("pacmanY"), initial_y, abs_tol=0.001)
        assert QMetaObject.invokeMethod(resize_timer, "start", Qt.DirectConnection)

    for name in ("pong", "asteroids", "fly", "pacman"):
        click(window, center(find(game, f"gameSelect-{name}")))
        assert game.property("gameId") == name and start.isVisible()
        assert window.activeFocusItem() == game, (width, name)
        QTest.keyClick(window, Qt.Key.Key_Space)
        assert game.property("playing") and not start.isVisible(), (width, name)
        assert not game.property("asteroidBulletActive") and not game.property("flyShotActive")

    click(window, center(find(game, "gameSelect-asteroids")))
    assert QMetaObject.invokeMethod(game, "startGame", Qt.DirectConnection)
    left_pad = find(pad, "gamePad-left")
    left_pad.forceActiveFocus(Qt.TabFocusReason)
    assert window.activeFocusItem() == left_pad
    before = game.property("shipX")
    QTest.keyClick(window, Qt.Key.Key_Left)
    assert game.property("shipX") < before
    after = game.property("shipX")
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert game.property("asteroidBulletActive") and game.property("shipX") == after

    click(window, center(find(game, "gameSelect-pong")))
    down_pad = find(pad, "gamePad-down")
    down_pad.forceActiveFocus(Qt.TabFocusReason)
    paddle_y = game.property("paddleY")
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert game.property("playing") and game.property("paddleY") == paddle_y
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert game.property("paddleY") == paddle_y
    for name, shot in (("asteroids", "asteroidBulletActive"), ("fly", "flyShotActive")):
        click(window, center(find(game, f"gameSelect-{name}")))
        assert start.isVisible()
        fire = center(find(pad, "gamePad-fire"))
        click(window, fire)
        assert game.property("playing") and not start.isVisible() and not game.property(shot)
        click(window, fire)
        assert game.property("playing") and game.property(shot)

    click(window, center(find(game, "gameSelect-pong")))
    assert QMetaObject.invokeMethod(game, "startGame", Qt.DirectConnection)
    for boundary, velocity in ((6, -2), (game.property("boardHeight") - 6, 2)):
        game.setProperty("ballX", 160)
        game.setProperty("ballY", boundary)
        game.setProperty("ballVY", velocity)
        assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
        assert game.property("ballY") == boundary
        assert game.property("ballVY") == -velocity
    game.setProperty("ballX", 31)
    game.setProperty("ballY", 30)
    game.setProperty("ballVX", -3)
    game.setProperty("ballVY", 2)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    for _ in range(23):
        assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
        assert (game.property("ballX"), game.property("ballY")) == (28, 32)
        assert game.property("playing") and not start.isVisible()
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert (game.property("ballX"), game.property("ballY")) == (160, game.property("boardCenterY"))
    assert game.property("playing") and not start.isVisible()

    click(window, center(find(game, "gameSelect-asteroids")))
    assert QMetaObject.invokeMethod(game, "startGame", Qt.DirectConnection)
    if width == 720:
        full_width = game.property("boardWidth")
        game.setProperty("shipX", 24 + (full_width - 48) * 0.75)
        game.setProperty("score", 17)
        window.resize(650, height)
        QTest.qWait(120)
        narrowed = game.property("boardWidth")
        assert narrowed < full_width
        assert math.isclose(game.property("shipX"), 24 + (narrowed - 48) * 0.75)
        assert game.property("playing") and game.property("score") == 17
        window.resize(width, height)
        QTest.qWait(120)
        assert game.property("boardWidth") == full_width
        assert math.isclose(game.property("shipX"), 24 + (full_width - 48) * 0.75)
    stars = game.property("stars")
    assert stars.property("length").toInt() == 36
    near_star = stars.property(2)
    x, y = near_star.property("x").toNumber(), near_star.property("y").toNumber()
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert near_star.property("x").toNumber() == x
    assert math.isclose(near_star.property("y").toNumber(), y + 20 / 30)
    game.setProperty("reduceMotion", True)
    still_y = near_star.property("y").toNumber()
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert near_star.property("y").toNumber() == still_y
    game.setProperty("reduceMotion", False)
    for score, bonus in ((7, 0), (8, 0.18), (16, 0.36), (24, 0.54), (80, 0.54)):
        game.setProperty("score", score)
        game.setProperty("asteroidY", 60)
        game.setProperty("asteroidSpeed", 1.5)
        assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
        assert math.isclose(game.property("asteroidY"), 61.5 + bonus)

    game.setProperty("asteroidX", game.property("shipX"))
    meteor_height = game.property("boardHeight")
    game.setProperty("asteroidY", meteor_height - 60)
    game.setProperty("asteroidShape", 3)
    frame_timer = next(timer for timer in game.findChildren(QObject)
                       if timer.metaObject().className() == "QQmlTimer" and timer.property("interval") == 33)
    assert QMetaObject.invokeMethod(frame_timer, "stop", Qt.DirectConnection)
    assert QMetaObject.invokeMethod(game, "fire", Qt.DirectConnection)
    assert game.property("asteroidBulletY") == meteor_height - 50
    assert game.property("cannonRecoilTicks") == 6
    flash_position = canvas.mapToScene(QPointF(
        canvas.width() * game.property("shipX") / game.property("boardWidth"), canvas.height() * (meteor_height - 55) / meteor_height,
    )).toPoint()
    QTest.qWait(70)
    assert window.grabWindow().pixelColor(flash_position).lightness() > 235
    game.setProperty("reduceMotion", True)
    QTest.qWait(70)
    assert window.grabWindow().pixelColor(flash_position).lightness() < 200
    assert game.property("cannonRecoilTicks") == 6 and game.property("asteroidBulletActive")
    game.setProperty("reduceMotion", False)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("cannonRecoilTicks") == 5
    assert game.property("score") == 81 and not game.property("asteroidBulletActive")
    assert game.property("asteroidY") == 42
    assert 1.05 <= game.property("asteroidSpeed") <= 1.85
    assert 10 <= game.property("asteroidSize") <= 18
    impact = game.property("explosions").property(0)
    spark_position = canvas.mapToScene(QPointF(
        canvas.width() * (impact.property("x").toNumber() + 6) / game.property("boardWidth"),
        canvas.height() * impact.property("y").toNumber() / meteor_height,
    )).toPoint()
    QTest.qWait(70)
    spark = window.grabWindow().pixelColor(spark_position)
    tint = QColor(game.property("gameTint"))
    assert max(abs(getattr(spark, channel)() - getattr(tint, channel)())
               for channel in ("red", "green", "blue")) < 40
    game.setProperty("asteroidY", 150)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 81 and game.property("asteroidY") > 150
    game.setProperty("asteroidY", meteor_height - 20)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 0 and game.property("asteroidY") == 42
    assert game.property("playing") and not start.isVisible()
    assert QMetaObject.invokeMethod(frame_timer, "start", Qt.DirectConnection)

    click(window, center(find(game, "gameSelect-fly")))
    assert QMetaObject.invokeMethod(game, "startGame", Qt.DirectConnection)
    sky_star = game.property("stars").property(0)
    sky_star.setProperty("x", 100)
    game.setProperty("obstacleX", 200)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    moving_star_x = sky_star.property("x").toNumber()
    assert moving_star_x < 100 and game.property("obstacleX") == 196
    game.setProperty("reduceMotion", True)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert sky_star.property("x").toNumber() == moving_star_x
    assert game.property("obstacleX") == 192 and game.property("playing")
    game.setProperty("reduceMotion", False)
    for score, scenery_speed in ((7, 4), (8, 5), (24, 7), (32, 8), (80, 8)):
        game.setProperty("score", score)
        game.setProperty("obstacleX", 200)
        sky_star.setProperty("x", 100)
        assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
        assert math.isclose(100 - sky_star.property("x").toNumber(),
                            (100 - moving_star_x) * scenery_speed / 4)
    game.setProperty("score", 0)
    game.setProperty("obstacleX", 25)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 1 and game.property("obstacleX") == 310
    game.setProperty("obstacleX", 142)
    game.setProperty("obstacleY", game.property("planeY"))
    game.setProperty("flyShotActive", True)
    game.setProperty("flyShotX", 129)
    obstacle_color = game.property("obstacleColor").name()
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 2 and not game.property("flyShotActive")
    blast = game.property("explosions").property(0)
    assert blast.property("tint").toString() == obstacle_color
    assert blast.property("duration").toInt() == 18
    game.setProperty("obstacleX", 72)
    game.setProperty("obstacleShape", 4)
    game.setProperty("obstacleY", game.property("planeY"))
    game.setProperty("flyShotActive", True)
    game.setProperty("flyShotX", 270)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 0 and not game.property("flyShotActive")
    assert game.property("explosions").property(1).property("duration").toInt() == 26
    for _ in range(25):
        assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
        assert game.property("obstacleX") == 68
        assert game.property("playing") and not start.isVisible()
    assert game.property("explosions").property("length").toInt() == 1
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("obstacleX") == 310
    assert game.property("explosions").property("length").toInt() == 0
    assert game.property("playing") and not start.isVisible()

    click(window, center(find(game, "gameSelect-pacman")))
    assert QMetaObject.invokeMethod(game, "startGame", Qt.DirectConnection)
    intersection_x = game.property("pacmanPelletOriginX") + game.property("pacmanPelletSpacingX")
    intersection_y = game.property("pacmanPelletOriginY") + game.property("pacmanPelletSpacingY")
    game.setProperty("pacmanX", intersection_x - 2)
    game.setProperty("pacmanY", intersection_y)
    send_key(window, Qt.Key.Key_Down)
    assert (game.property("pacmanDX"), game.property("pacmanDY")) == (1, 0)
    assert (game.property("pacmanTurnDX"), game.property("pacmanTurnDY")) == (0, 1)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert (game.property("pacmanX"), game.property("pacmanY")) == (intersection_x, intersection_y)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert (game.property("pacmanX"), game.property("pacmanY")) == (intersection_x, intersection_y + 4)
    send_key(window, Qt.Key.Key_Up)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert (game.property("pacmanX"), game.property("pacmanY")) == (intersection_x, intersection_y)
    last_column_x = game.property("pacmanPelletOriginX") + (
        game.property("pacmanPelletColumns") - 1
    ) * game.property("pacmanPelletSpacingX")
    game.setProperty("pacmanX", last_column_x)
    send_key(window, Qt.Key.Key_Right)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert (game.property("pacmanX"), game.property("pacmanY")) == (last_column_x, intersection_y)

    assert QMetaObject.invokeMethod(game, "resetGame", Qt.DirectConnection)
    test_pellet_x = game.property("pacmanPelletOriginX")
    test_pellet_y = game.property("pacmanPelletOriginY")
    game.setProperty("pacmanX", test_pellet_x)
    game.setProperty("pacmanY", test_pellet_y + 3)
    game.setProperty("ghostX", 210)
    game.setProperty("ghostY", 126)
    game.setProperty("score", 24)
    assert game.setProperty("pellets", engine.evaluate("[0]"))
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 24  # The pellet is five units away, outside the pickup radius.
    assert math.isclose(game.property("ghostX"), 210 - 1.28)
    game.setProperty("ghostVulnerableTicks", 20)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert math.isclose(game.property("ghostX"), 210 - 1.28 - 1.02)

    assert QMetaObject.invokeMethod(game, "resetGame", Qt.DirectConnection)
    last_pellet_x = intersection_x
    last_pellet_y = game.property("pacmanPelletOriginY")
    assert game.setProperty("pellets", engine.evaluate("[1]"))
    game.setProperty("pacmanX", last_pellet_x)
    game.setProperty("pacmanY", last_pellet_y + 4)
    game.setProperty("pacmanDX", 0)
    game.setProperty("pacmanDY", -1)
    game.setProperty("pacmanTurnDX", 0)
    game.setProperty("pacmanTurnDY", -1)
    game.setProperty("ghostX", 210)
    game.setProperty("ghostVulnerableTicks", 20)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 1
    assert game.property("pellets").property("length").toInt() == game.property("pelletCount")
    assert game.property("pacmanX") == last_pellet_x and game.property("pacmanY") == last_pellet_y
    assert (game.property("pacmanDX"), game.property("pacmanDY")) == (0, -1)
    expected_ghost_x = game.property("pacmanPelletOriginX") + (
        game.property("pacmanPelletColumns") - 2
    ) * game.property("pacmanPelletSpacingX")
    assert game.property("ghostX") == expected_ghost_x and game.property("ghostY") == intersection_y
    assert game.property("ghostVulnerableTicks") == 0
    assert game.property("playing") and not start.isVisible()

    assert QMetaObject.invokeMethod(game, "resetGame", Qt.DirectConnection)
    power_x = game.property("pacmanPelletOriginX")
    power_y = game.property("pacmanPelletOriginY")
    assert game.setProperty("pellets", engine.evaluate("[0, 1]"))
    game.setProperty("pacmanX", power_x)
    game.setProperty("pacmanY", power_y + 4)
    game.setProperty("pacmanDX", 0)
    game.setProperty("pacmanDY", -1)
    game.setProperty("pacmanTurnDX", 0)
    game.setProperty("pacmanTurnDY", -1)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 1 and game.property("ghostVulnerableTicks") == 300
    game.setProperty("ghostX", power_x)
    game.setProperty("ghostY", power_y)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 6 and game.property("ghostVulnerableTicks") == 299
    for ticks, blinking in ((300, False), (60, False), (48, True), (42, False), (36, True), (0, False)):
        game.setProperty("ghostVulnerableTicks", ticks)
        assert game.property("ghostBlinking") is blinking
    game.setProperty("ghostVulnerableTicks", 0)
    game.setProperty("ghostX", power_x)
    game.setProperty("ghostY", power_y)
    assert QMetaObject.invokeMethod(game, "tickGame", Qt.DirectConnection)
    assert game.property("score") == 0 and game.property("deathTicks") > 0

    # Measure idle handling in active play, with no pending death animation
    # that could reset the buffered turn between input and its assertion.
    assert QMetaObject.invokeMethod(game, "resetGame", Qt.DirectConnection)
    backend.setScreenTimeoutSeconds(1)
    for index in range(6):
        direction = -1 if index % 2 == 0 else 1
        key = Qt.Key.Key_Left if direction < 0 else Qt.Key.Key_Right
        send_key(window, key)
        assert game.property("pacmanTurnDX") == direction
        QTest.qWait(240)
        assert game.property("playing") and not start.isVisible()
    assert not blanking, blanking

    for _ in range(20):
        if window.property("screenBlanked"):
            break
        QTest.qWait(100)
    assert window.property("screenBlanked")
    assert not game.property("playing")
    with patch("djconnect_pi.app.subprocess.run"):
        click(window, QPointF(width / 2, 80).toPoint())
    assert not window.property("screenBlanked")
    assert window.property("activeScreen") == "session"
    QTest.qWait(120)
    assert (find(content, "gamesPanel") is not None) == (width >= 900)

    backend.setScreenTimeoutSeconds(30)
    window.setProperty("activeScreen", "games")
    QTest.qWait(220)
    game = find(content, "gamesPanel")
    start = find(game, "gameStart")
    assert not game.isVisible() and find(content, "gamePinInput").hasActiveFocus()
    for key in (Qt.Key.Key_4, Qt.Key.Key_3, Qt.Key.Key_2, Qt.Key.Key_1):
        QTest.keyClick(window, key)
    QTest.keyClick(window, Qt.Key.Key_Return)
    QTest.qWait(120)
    assert game.isVisible() and game.property("gameplayActive")
    assert game.property("gameId") == "pacman" and game.property("score") == 0
    click(window, center(find(game, "gameSelect-pong")))
    click(window, center(start))
    assert game.property("playing")
    with patch.object(backend, "_trigger_update_service"), patch.object(backend, "stopGameSounds") as stop_audio:
        backend._apply_version_mismatch("4.1.12", "5.0.0")
        QTest.qWait(120)
        assert find(content, "versionMismatchPanel").isVisible()
        assert not game.property("playing") and not game.property("gameplayActive")
        stop_audio.assert_called_once()
    stopped_ball = (game.property("ballX"), game.property("ballY"))
    QTest.keyClick(window, Qt.Key.Key_Down)
    QTest.qWait(120)
    assert (game.property("ballX"), game.property("ballY")) == stopped_ball

    backend._apply_compatible_status(backend._version_recovery_context())
    assert start.isVisible() and window.activeFocusItem() == game
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert game.property("playing")
    backend.cfg.log_level = "INFO"
    backend.showLogs()
    assert backend.logsVisible and not game.property("playing") and not game.property("gameplayActive")
    backend.hideLogs()
    assert start.isVisible() and window.activeFocusItem() == game
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert game.property("playing")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
    audio_module_patch.stop()
