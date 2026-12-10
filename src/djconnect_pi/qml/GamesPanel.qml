import QtQuick
import "BrandTheme.js" as BrandTheme
import QtQuick.Controls
import QtQuick.Layouts
import "MoodTheme.js" as MoodTheme

Rectangle {
    id: root
    objectName: "gamesPanel"
    readonly property bool compact: width < 900
    readonly property bool fillsPortrait: !compact && height > width
    property bool routeOpen: false
    property bool foreground: false
    readonly property bool gameplayActive: routeOpen && visible && foreground
    property bool reduceMotion: GlassStyle.reduceMotion
    onReduceMotionChanged: if (gameCanvas) gameCanvas.requestPaint()
    visible: routeOpen
    color: BrandTheme.colors.background
    SessionMoodCanvas { anchors.fill: parent; mood: root.gameMood; activeSession: true }

    signal closeRequested()
    signal activity()

    property int trVersion: djconnect.translationVersion

    function tr(key) {
        root.trVersion
        return djconnect.t(key)
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        hoverEnabled: true
        preventStealing: true
        propagateComposedEvents: false
        onClicked: function(mouse) { mouse.accepted = true }
        onPressed: function(mouse) { mouse.accepted = true }
        onReleased: function(mouse) { mouse.accepted = true }
        onWheel: function(wheel) { wheel.accepted = true }
    }

    property var games: [
        { id: "pong", titleKey: "game_pong", mood: "chill", icon: "game_racket" },
        { id: "asteroids", titleKey: "game_asteroids", mood: "groove", icon: "mood_chill" },
        { id: "fly", titleKey: "game_fly", mood: "energy", icon: "game_plane" },
        { id: "pacman", titleKey: "game_pacman", mood: "party", icon: "game_maze" }
    ]
    property int gameIndex: 0
    property string gameId: games[gameIndex].id
    property string gameTitle: root.tr(games[gameIndex].titleKey)
    readonly property int baseBoardHeight: gameId === "asteroids" ? 340 : 170
    readonly property real boardHeight: fillsPortrait && gameViewport.width > 8
        ? Math.max(baseBoardHeight, 320 * (gameViewport.height - 8) / (gameViewport.width - 8))
        : baseBoardHeight
    // Like iPad, expand the Meteor playfield horizontally rather than
    // drawing its tall base board as a narrow strip in a short viewport.
    readonly property real meteorExtraWidth: gameId === "asteroids" && compact && gameViewport.height > 8
        ? Math.max(0, baseBoardHeight * (gameViewport.width - 8) / (gameViewport.height - 8) - 320) : 0
    readonly property real boardWidth: 320 + Math.floor(Math.min(784, meteorExtraWidth) / 28) * 28
    property real previousMeteorWidth: 320
    onBoardWidthChanged: {
        const before = previousMeteorWidth
        const after = boardWidth
        previousMeteorWidth = after
        if (gameId !== "asteroids" || before === after) return
        shipX = 24 + (shipX - 24) * (after - 48) / (before - 48)
        asteroidX = 40 + (asteroidX - 40) * (after - 80) / (before - 80)
        for (const star of stars || []) star.x = star.x * after / before
        for (const explosion of explosions || []) explosion.x = explosion.x * after / before
        if (gameCanvas) gameCanvas.requestPaint()
    }
    readonly property real boardCenterY: 86 + (boardHeight - baseBoardHeight) / 2
    property real previousBoardHeight: 0
    property string previousBoardGame: ""
    onBoardHeightChanged: {
        if (previousBoardHeight > 0 && previousBoardGame === gameId)
            resizePlayingField(previousBoardHeight, boardHeight)
        previousBoardHeight = boardHeight
        previousBoardGame = gameId
    }
    onGameIdChanged: {
        previousBoardHeight = boardHeight
        previousBoardGame = gameId
    }
    function resizePlayingField(before, after) {
        if (before === after) return
        function remap(y, top, bottomGap) {
            return top + (y - top) * (after - top - bottomGap) / (before - top - bottomGap)
        }
        if (gameId === "pong") {
            paddleY = remap(paddleY, 19, 19)
            ballY = remap(ballY, 6, 6)
        } else if (gameId === "fly") {
            planeY = remap(planeY, 14, 14)
            obstacleY = remap(obstacleY, 24, 24)
        } else if (gameId === "pacman") {
            // Preserve rows, exact intersections and collected pellet ids on resize.
            pacmanY = remap(pacmanY, pacmanPelletOriginY, 21)
            ghostY = remap(ghostY, pacmanPelletOriginY, 21)
        } else {
            asteroidY = remap(asteroidY, 0, 0)
            if (asteroidBulletActive) asteroidBulletY = remap(asteroidBulletY, 36, 50)
        }
        for (const star of stars) star.y = remap(star.y, 0, 0)
        for (const explosion of explosions) explosion.y = remap(explosion.y, 0, 0)
        if (gameCanvas) gameCanvas.requestPaint()
    }
    readonly property string gameMood: games[gameIndex].mood
    readonly property color gameTint: MoodTheme.moodColor(gameMood, "gradientStart")
    readonly property bool horizontalControls: gameId === "asteroids" || gameId === "pacman"
    readonly property bool verticalControls: gameId !== "asteroids"
    readonly property bool fireControl: gameId === "asteroids" || gameId === "fly"
    function useDirection(direction) {
        if (direction === "left" || direction === "right") {
            if (horizontalControls) moveHorizontal(direction === "left" ? -1 : 1)
        } else if (verticalControls) move(direction === "up" ? -1 : 1)
    }
    onRouteOpenChanged: {
        if (routeOpen || !gameCanvas) return
        resetRound()
    }
    onGameplayActiveChanged: {
        if (gameplayActive) {
            forceActiveFocus()
            return
        }
        if (!playing) return
        pauseRound()
        gameCanvas.requestPaint()
    }
    function pauseRound() {
        playing = false
        flashTimer.stop()
        flash = false
        djconnect.stopGameSounds()
    }
    function resetRound() {
        pauseRound()
        resetGame()
    }
    Keys.onUpPressed: root.useDirection("up")
    Keys.onDownPressed: root.useDirection("down")
    Keys.onLeftPressed: root.useDirection("left")
    Keys.onRightPressed: root.useDirection("right")
    Keys.onSpacePressed: root.fire()
    Keys.onEscapePressed: root.closeRequested()
    property bool playing: false
    property int score: 0
    property bool flash: false
    property int paddleMissTicks: 0
    property int hitPulseTicks: 0
    property int wallPulseTicks: 0
    property int deathTicks: 0
    property var explosions: []
    property var stars: []

    property real paddleY: 86
    property real ballX: 160
    property real ballY: 86
    property real ballVX: 3
    property real ballVY: 2
    property real shipX: 160
    property real asteroidX: 80
    property real asteroidY: 42
    property real asteroidSpeed: 1.2
    property real asteroidSize: 9
    property int asteroidShape: 0
    property real asteroidBulletY: boardHeight - 50
    property bool asteroidBulletActive: false
    readonly property int cannonRecoilDuration: 6
    property int cannonRecoilTicks: 0
    property real planeY: 86
    property real obstacleX: 300
    property real obstacleY: 90
    property int obstacleShape: 0
    property color obstacleColor: "#9a6b3f"
    property real flyShotX: 58
    property bool flyShotActive: false
    readonly property int skyCrashDuration: 26
    property int skyCrashTicks: 0
    property real pacmanX: 46
    property real pacmanY: 86
    property real pacmanDX: 1
    property real pacmanDY: 0
    property int pacmanTurnDX: 1
    property int pacmanTurnDY: 0
    property real ghostX: 250
    property real ghostY: 86
    readonly property int pacmanPelletColumns: compact ? 10 : 11
    readonly property int pacmanPelletRows: compact ? 6 : 10
    readonly property real pacmanPelletOriginX: compact ? 20 : 40
    readonly property real pacmanPelletOriginY: compact ? 24 : 21
    readonly property real pacmanPelletSpacingX: (320 - 2 * pacmanPelletOriginX) / (pacmanPelletColumns - 1)
    readonly property real pacmanPelletSpacingY: ((compact ? 140 : 128) + boardHeight - baseBoardHeight) / (pacmanPelletRows - 1)
    readonly property int pelletCount: pacmanPelletColumns * pacmanPelletRows
    readonly property var powerPellets: [0, pacmanPelletColumns - 1, pelletCount - pacmanPelletColumns, pelletCount - 1]
    readonly property int pacmanPowerTicks: 300
    onCompactChanged: if (gameCanvas && gameId === "pacman") {
        pauseRound()
        Qt.callLater(function() {
            if (root.gameId === "pacman") root.resetGame()
        })
    }
    property int ghostVulnerableTicks: 0
    readonly property bool ghostBlinking: ghostVulnerableTicks > 0 && ghostVulnerableTicks < 55
        && Math.floor(ghostVulnerableTicks / 6) % 2 === 0
    property var pellets: []

    function highScore() {
        return djconnect.gameHighScores[gameId] || 0
    }

    function setScore(value) {
        score = value
        if (value > highScore()) djconnect.recordGameHighScore(gameId, value)
    }

    function startGame() {
        if (!gameplayActive) return false
        activity()
        if (!playing) {
            playing = true
            playSfx("start")
        }
        return true
    }

    function resetGame() {
        flashTimer.stop()
        flash = false
        score = 0
        paddleY = boardCenterY
        ballX = 160
        ballY = boardCenterY
        ballVX = 3
        ballVY = 2
        shipX = boardWidth / 2
        asteroidBulletActive = false
        cannonRecoilTicks = 0
        planeY = boardCenterY
        flyShotActive = false
        skyCrashTicks = 0
        paddleMissTicks = 0
        hitPulseTicks = 0
        wallPulseTicks = 0
        deathTicks = 0
        explosions = []
        resetStars()
        resetPacman()
        resetAsteroid()
        resetObstacle()
        gameCanvas.requestPaint()
    }

    function resetAsteroid() {
        asteroidX = 40 + Math.random() * (boardWidth - 80)
        asteroidY = 42
        asteroidSpeed = 1.05 + Math.random() * 0.8
        asteroidSize = 10 + Math.random() * 8
        asteroidShape = Math.floor(Math.random() * 4)
    }

    function resetObstacle() {
        obstacleX = 310
        obstacleY = 24 + Math.random() * (boardHeight - 48)
        const colors = ["#9a6b3f", "#e879f9", "#38bdf8", "#facc15", "#fb923c"]
        obstacleShape = Math.floor(Math.random() * colors.length)
        obstacleColor = colors[obstacleShape]
    }

    function resetPacman() {
        pacmanX = pacmanPelletX(pacmanPelletColumns)
        pacmanY = pacmanPelletY(pacmanPelletColumns)
        pacmanDX = 1
        pacmanDY = 0
        setPacmanTurn(1, 0)
        deathTicks = 0
        refillPacmanBoard()
    }

    function refillPacmanBoard() {
        const ghostStart = pacmanPelletColumns * 2 - 2
        ghostX = pacmanPelletX(ghostStart)
        ghostY = pacmanPelletY(ghostStart)
        ghostVulnerableTicks = 0
        pellets = []
        for (var i = 0; i < pelletCount; i++) pellets.push(i)
    }

    function pacmanPelletX(pellet) {
        return pacmanPelletOriginX + (pellet % pacmanPelletColumns) * pacmanPelletSpacingX
    }

    function pacmanPelletY(pellet) {
        return pacmanPelletOriginY + Math.floor(pellet / pacmanPelletColumns) * pacmanPelletSpacingY
    }

    function pacmanMinX() {
        return pacmanPelletOriginX
    }

    function pacmanMaxX() {
        return pacmanPelletOriginX + (pacmanPelletColumns - 1) * pacmanPelletSpacingX
    }

    function pacmanMinY() {
        return pacmanPelletOriginY
    }

    function pacmanMaxY() {
        return pacmanPelletOriginY + (pacmanPelletRows - 1) * pacmanPelletSpacingY
    }

    function setPacmanTurn(dx, dy) {
        pacmanTurnDX = dx
        pacmanTurnDY = dy
    }

    function stopAtNextIntersection(position, delta, origin, spacing) {
        if (!delta) return position
        const index = (position - origin) / spacing
        const crossing = origin + (delta > 0 ? Math.ceil(index) : Math.floor(index)) * spacing
        return delta > 0 ? Math.min(position + delta, crossing) : Math.max(position + delta, crossing)
    }

    function advancePacman() {
        const column = (pacmanX - pacmanPelletOriginX) / pacmanPelletSpacingX
        const row = (pacmanY - pacmanPelletOriginY) / pacmanPelletSpacingY
        const intersection = Math.abs(column - Math.round(column)) < 0.001
            && Math.abs(row - Math.round(row)) < 0.001
        const reverse = pacmanDX === -pacmanTurnDX && pacmanDY === -pacmanTurnDY
        if (intersection || reverse) {
            pacmanDX = pacmanTurnDX
            pacmanDY = pacmanTurnDY
        }
        const pending = pacmanDX !== pacmanTurnDX || pacmanDY !== pacmanTurnDY
        // A four-unit step can cross a junction on the Pi's unevenly spaced board.
        // Stop on that junction so the requested turn starts there on the next tick.
        const nextX = pending ? stopAtNextIntersection(pacmanX, pacmanDX * 4,
            pacmanPelletOriginX, pacmanPelletSpacingX) : pacmanX + pacmanDX * 4
        const nextY = pending ? stopAtNextIntersection(pacmanY, pacmanDY * 4,
            pacmanPelletOriginY, pacmanPelletSpacingY) : pacmanY + pacmanDY * 4
        pacmanX = Math.max(pacmanMinX(), Math.min(pacmanMaxX(), nextX))
        pacmanY = Math.max(pacmanMinY(), Math.min(pacmanMaxY(), nextY))
    }

    function resetStars() {
        stars = []
        if (gameId === "asteroids") {
            for (let index = 0; index < 36; index++) {
                const layer = index % 3
                stars.push({
                    x: (10 + (index * 73) % 300) * boardWidth / 320, y: (index * 97 + 31) % boardHeight,
                    speed: [5, 11, 20][layer] / 30, phase: index * 1.71,
                    radius: [0.5, 0.8, 1.15][layer], opacity: [0.32, 0.5, 0.76][layer],
                    trail: [0, 0, 5.5][layer]
                })
            }
            return
        }
        for (var i = 0; i < 32; i++) {
            stars.push({ x: Math.random() * 320, y: 30 + Math.random() * (boardHeight - 40),
                speed: 0.35 + Math.random() * 1.8, phase: Math.random() * 6.28 })
        }
    }

    function moveMeteorStars(step) {
        for (const star of stars) {
            star.y = (star.y + star.speed * step) % boardHeight
            star.phase += 0.03 * step
        }
    }

    function showFlash() {
        flash = true
        flashTimer.restart()
    }

    function playSfx(kind) {
        djconnect.playGameSound(kind, root.gameId)
        haptic()
    }

    function haptic() {
        if (typeof navigator !== "undefined" && navigator.vibrate) navigator.vibrate(10)
    }

    function addExplosion(x, y, tint, duration = 18) {
        explosions.push({ x: x, y: y, age: 0, tint: tint, duration: duration })
    }

    function selectGame(index) {
        if (index === gameIndex) return
        gameIndex = index
        resetRound()
    }

    function clampedVerticalPosition(y, margin) {
        return Math.max(margin, Math.min(boardHeight - margin, y))
    }

    function move(direction) {
        if (!startGame()) return
        playSfx("move")
        if (gameId === "pong") {
            paddleY = clampedVerticalPosition(paddleY + direction * 12, 19)
        } else if (gameId === "asteroids") {
            shipX = Math.max(24, Math.min(boardWidth - 24, shipX + direction * 14))
        } else if (gameId === "fly") {
            planeY = clampedVerticalPosition(planeY + direction * 12, 14)
        } else {
            setPacmanTurn(0, direction)
        }
        gameCanvas.requestPaint()
    }

    function moveHorizontal(direction) {
        if (!startGame()) return
        playSfx("move")
        if (gameId === "pacman") {
            setPacmanTurn(direction, 0)
        } else if (gameId === "asteroids") {
            shipX = Math.max(24, Math.min(boardWidth - 24, shipX + direction * 14))
        }
        gameCanvas.requestPaint()
    }

    function fire() {
        if (!playing) {
            startGame()
            return
        }
        if (!fireControl || !startGame()) return
        if (gameId === "asteroids" && !asteroidBulletActive) {
            asteroidBulletActive = true
            asteroidBulletY = boardHeight - 50
            cannonRecoilTicks = cannonRecoilDuration
            gameCanvas.requestPaint()
            playSfx("fire")
        } else if (gameId === "fly" && !flyShotActive) {
            flyShotActive = true
            flyShotX = 58
            playSfx("fire")
        }
    }

    function handleTouch(x, y) {
        if (!startGame()) return
        var gx = x / gameCanvas.width * boardWidth
        var gy = y / gameCanvas.height * boardHeight
        if (gameId === "pong") {
            paddleY = clampedVerticalPosition(gy, 19)
        } else if (gameId === "asteroids") {
            shipX = Math.max(24, Math.min(boardWidth - 24, gx))
        } else if (gameId === "fly") {
            planeY = clampedVerticalPosition(gy, 14)
        } else {
            var dx = gx - pacmanX
            var dy = gy - pacmanY
            if (Math.abs(dx) > Math.abs(dy)) {
                setPacmanTurn(dx < 0 ? -1 : 1, 0)
            } else {
                setPacmanTurn(0, dy < 0 ? -1 : 1)
            }
        }
        gameCanvas.requestPaint()
    }

    function tickGame() {
        if (!playing) return
        for (var e = explosions.length - 1; e >= 0; e--) {
            explosions[e].age += 1
            if (explosions[e].age >= explosions[e].duration) explosions.splice(e, 1)
        }
        if (paddleMissTicks > 0) {
            paddleMissTicks -= 1
            if (paddleMissTicks === 0) {
                ballX = 160
                ballY = boardCenterY
                ballVX = 3
                ballVY = Math.random() > 0.5 ? 2 : -2
                wallPulseTicks = 0
            }
            gameCanvas.requestPaint()
            return
        }
        if (skyCrashTicks > 0) {
            skyCrashTicks -= 1
            if (skyCrashTicks === 0) resetObstacle()
            gameCanvas.requestPaint()
            return
        }
        if (hitPulseTicks > 0) hitPulseTicks -= 1
        if (wallPulseTicks > 0) wallPulseTicks -= 1
        if (!reduceMotion && gameId === "asteroids") {
            moveMeteorStars(1)
        } else if (!reduceMotion && gameId === "fly") {
            const scenerySpeed = 4 + Math.min(Math.floor(score / 8), 4)
            for (const star of stars) {
                star.x -= star.speed * 1.8 * scenerySpeed / 4
                if (star.x < 0) {
                    star.x = 320
                    star.y = 30 + Math.random() * (boardHeight - 40)
                }
            }
        }
        if (gameId === "pong") {
            ballX += ballVX
            ballY += ballVY
            if (ballY < 6 || ballY > boardHeight - 6) {
                ballY = clampedVerticalPosition(ballY, 6)
                ballVY *= -1
                wallPulseTicks = 8
                playSfx("wall")
            }
            if (ballX >= 306) {
                ballVX = -Math.abs(ballVX)
                wallPulseTicks = 8
                playSfx("wall")
            }
            if (ballX <= 30) {
                if (ballY >= paddleY - 20 && ballY <= paddleY + 20) {
                    ballVX = Math.abs(ballVX)
                    hitPulseTicks = 10
                    playSfx("hit")
                    setScore(score + 1)
                } else {
                    showFlash()
                    playSfx("gameover")
                    setScore(0)
                    ballVX = 0
                    ballVY = 0
                    paddleMissTicks = 24
                }
            }
        } else if (gameId === "asteroids") {
            if (cannonRecoilTicks > 0) cannonRecoilTicks -= 1
            asteroidY += asteroidSpeed + Math.min(Math.floor(score / 8), 3) * 0.18
            if (asteroidBulletActive) {
                const hitRadius = Math.max(14, asteroidSize)
                asteroidBulletY -= 8
                if (asteroidBulletY < 36) asteroidBulletActive = false
                else if (Math.abs(asteroidX - shipX) < hitRadius && Math.abs(asteroidY - asteroidBulletY) < hitRadius) {
                    asteroidBulletActive = false
                    addExplosion(asteroidX, asteroidY, MoodTheme.moodColor(gameMood, "gradientMid"))
                    playSfx("explode")
                    setScore(score + 1)
                    resetAsteroid()
                }
            }
            if (asteroidY > boardHeight - 20) {
                showFlash()
                playSfx("gameover")
                setScore(0)
                resetAsteroid()
            }
        } else if (gameId === "fly") {
            obstacleX -= 4 + Math.min(Math.floor(score / 6), 4)
            if (flyShotActive) {
                flyShotX += 9
                if (flyShotX > 310) flyShotActive = false
                else if (Math.abs(flyShotX - obstacleX) < 22 && Math.abs(planeY - obstacleY) < 26) {
                    flyShotActive = false
                    addExplosion(obstacleX, obstacleY, obstacleColor.toString())
                    playSfx("explode")
                    setScore(score + 1)
                    resetObstacle()
                }
            }
            if (obstacleX < 24) {
                playSfx("collect")
                setScore(score + 1)
                resetObstacle()
            }
            if (obstacleX < 70 && obstacleX > 28 && Math.abs(planeY - obstacleY) < 30) {
                showFlash()
                addExplosion(54, planeY, "#ff5b5b", skyCrashDuration)
                playSfx("crash")
                flyShotActive = false
                setScore(0)
                skyCrashTicks = skyCrashDuration
            }
        } else {
            if (deathTicks > 0) {
                deathTicks -= 1
                if (deathTicks === 0) resetPacman()
                gameCanvas.requestPaint()
                return
            }
            advancePacman()
            if (ghostVulnerableTicks > 0) ghostVulnerableTicks -= 1
            const step = (ghostVulnerableTicks > 0 ? 0.62 : 0.88) + Math.min(Math.floor(score / 12), 3) * 0.20
            if (Math.abs(ghostX - pacmanX) > 2) ghostX += ghostX < pacmanX ? step : -step
            if (Math.abs(ghostY - pacmanY) > 2) ghostY += ghostY < pacmanY ? step : -step
            for (var p = 0; p < pellets.length; p++) {
                var pellet = pellets[p]
                var px = pacmanPelletX(pellet)
                var py = pacmanPelletY(pellet)
                if (Math.hypot(px - pacmanX, py - pacmanY) <= 4) {
                    pellets.splice(p, 1)
                    setScore(score + 1)
                    if (powerPellets.indexOf(pellet) >= 0) {
                        ghostVulnerableTicks = pacmanPowerTicks
                        playSfx("power")
                    } else {
                        playSfx("pellet")
                    }
                    break
                }
            }
            if (pellets.length === 0) refillPacmanBoard()
            if (Math.abs(ghostX - pacmanX) < 14 && Math.abs(ghostY - pacmanY) < 14) {
                showFlash()
                if (ghostVulnerableTicks > 0) {
                    setScore(score + 5)
                    playSfx("ghost")
                    ghostX = 250
                    ghostY = boardCenterY
                } else {
                    setScore(0)
                    playSfx("death")
                    deathTicks = 34
                }
            }
        }
        gameCanvas.requestPaint()
    }

    Timer {
        interval: root.playing ? 33 : 66
        running: root.gameplayActive && (root.playing || (root.gameId === "asteroids" && !root.reduceMotion))
        repeat: true
        onTriggered: {
            if (root.playing) {
                root.tickGame()
            } else {
                root.moveMeteorStars(2)
                gameCanvas.requestPaint()
            }
        }
    }

    Timer {
        id: flashTimer
        interval: 350
        repeat: false
        onTriggered: {
            flash = false
            gameCanvas.requestPaint()
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: root.compact ? 14 : 26
        anchors.bottomMargin: root.compact ? 120 : 130
        spacing: root.compact ? 8 : 20

        RowLayout {
            Layout.fillWidth: true
            GlassButton {
                objectName: "gameBack"
                iconName: "back"; Accessible.name: root.tr("more")
                implicitWidth: 48; implicitHeight: 48; padding: 10
                onClicked: root.closeRequested()
            }
            Item { Layout.fillWidth: true }
            GlassSurface {
                id: gameSelector
                Layout.preferredWidth: selector.implicitWidth + 12
                Layout.preferredHeight: root.compact ? 50 : 66
                radius: height / 2
                RowLayout {
                    id: selector
                    anchors.centerIn: parent
                    spacing: root.compact ? 1 : 8
                    Repeater {
                        model: root.games
                        GlassButton {
                            required property var modelData
                            required property int index
                            objectName: "gameSelect-" + modelData.id
                            iconName: modelData.icon
                            Accessible.name: root.tr(modelData.titleKey)
                            ToolTip.text: Accessible.name
                            ToolTip.visible: hovered
                            checked: index === root.gameIndex
                            foregroundColor: checked ? BrandTheme.colors.actionAccent : BrandTheme.colors.text
                            implicitWidth: root.compact ? 48 : 64
                            implicitHeight: root.compact ? 46 : 58
                            padding: 9
                            background: Item {}
                            onClicked: {
                                root.selectGame(index)
                                root.forceActiveFocus(Qt.OtherFocusReason)
                            }
                        }
                    }
                    GlassButton {
                        objectName: "gameReset"
                        iconName: "refresh"; Accessible.name: root.tr("reset")
                        implicitWidth: root.compact ? 48 : 64
                        implicitHeight: root.compact ? 46 : 58
                        padding: 9; background: Item {}
                        onClicked: {
                            root.resetGame()
                            root.forceActiveFocus(Qt.OtherFocusReason)
                        }
                    }
                }
            }
        }

        GlassCard {
            objectName: "gameContentCard"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            Layout.maximumHeight: root.fillsPortrait ? Number.POSITIVE_INFINITY : implicitHeight
            padding: root.compact ? 12 : 20
            spacing: root.compact ? 8 : 18

            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                FeatureIcon {
                    iconName: root.games[root.gameIndex].icon
                    iconColor: root.gameTint
                    Layout.preferredWidth: 30; Layout.preferredHeight: 30
                }
                Text {
                    text: root.gameTitle; color: root.gameTint
                    font.pixelSize: root.compact ? 22 : 29; font.bold: true
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
                Text {
                    text: root.tr("score") + " " + root.score
                    color: BrandTheme.colors.text; font.pixelSize: root.compact ? 16 : 20
                }
                Text {
                    objectName: "gameHighScore"
                    text: root.tr("high") + " " + root.highScore()
                    color: BrandTheme.colors.muted; font.pixelSize: root.compact ? 16 : 20
                }
            }

            Item {
                id: gameViewport
                objectName: "gameViewport"
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 120
                Layout.preferredHeight: Math.max(Layout.minimumHeight, (parent.width - 8) * root.baseBoardHeight / 320 + 8)
                Layout.maximumHeight: root.fillsPortrait ? Number.POSITIVE_INFINITY : Layout.preferredHeight
                Rectangle {
                    anchors.fill: gameCanvas
                    anchors.margins: -4
                    radius: 12
                    color: "#0E000000"
                    border.color: "#27FFFFFF"
                }
                Canvas {
                    id: gameCanvas
                    objectName: "gameCanvas"
                    readonly property real boardScale: Math.max(0, Math.min(
                        (parent.width - 8) / root.boardWidth, (parent.height - 8) / root.boardHeight))
                    anchors.centerIn: parent
                    width: root.boardWidth * boardScale
                    height: root.boardHeight * boardScale
                    antialiasing: true
                    clip: true

                    onPaint: {
                        var ctx = getContext("2d")
                        function rx(v) { return v * boardScale }
                        function ry(v) { return v * boardScale }
                        function size(v) { return v * boardScale }
                        ctx.reset()
                        ctx.clearRect(0, 0, width, height)
                        ctx.setLineDash([])
                        if (root.gameId === "asteroids" || root.gameId === "fly") {
                            for (var st = 0; st < root.stars.length; st++) {
                                var star = root.stars[st]
                                if (root.gameId === "fly") {
                                    ctx.fillStyle = "rgba(255,255,255,0.28)"
                                    ctx.fillRect(rx(star.x), ry(star.y), rx(8 + star.speed * 4), Math.max(1, ry(1)))
                                } else {
                                    const alpha = star.opacity * (root.reduceMotion ? 0.85 : 0.85 + 0.15 * Math.sin(star.phase))
                                    const diameter = Math.max(1, size(star.radius * 2))
                                    if (!root.reduceMotion && star.trail) {
                                        ctx.fillStyle = "rgba(255,255,255," + alpha * 0.26 + ")"
                                        ctx.fillRect(rx(star.x), ry(star.y - star.trail), 1, ry(star.trail))
                                    }
                                    ctx.fillStyle = "rgba(255,255,255," + alpha + ")"
                                    ctx.fillRect(rx(star.x), ry(star.y), diameter, diameter)
                                }
                            }
                        }
                        if (root.gameId === "pong") {
                            ctx.strokeStyle = "rgba(255,255,255,0.22)"
                            ctx.setLineDash([rx(5), rx(7)])
                            ctx.beginPath()
                            ctx.moveTo(rx(160), ry(3))
                            ctx.lineTo(rx(160), ry(root.boardHeight - 3))
                            ctx.stroke()
                            ctx.setLineDash([])
                            ctx.fillStyle = MoodTheme.moodColor(root.gameMood, "gradientEnd")
                            ctx.fillRect(rx(18 - (root.hitPulseTicks > 0 ? 2 : 0)), ry(root.paddleY - 17), rx(root.hitPulseTicks > 0 ? 12 : 8), ry(34))
                            if (root.playing) {
                                const ballColor = MoodTheme.moodColor(root.gameMood, "gradientMid")
                                if (root.wallPulseTicks > 0) {
                                    const progress = 1 - root.wallPulseTicks / 8
                                    ctx.strokeStyle = ballColor
                                    ctx.lineWidth = size(1.5)
                                    ctx.globalAlpha = 0.55 * (1 - progress)
                                    ctx.beginPath()
                                    ctx.arc(rx(root.ballX), ry(root.ballY), size(5 + progress * 6), 0, Math.PI * 2)
                                    ctx.stroke()
                                    ctx.globalAlpha = 1
                                }
                                ctx.fillStyle = ballColor
                                ctx.beginPath()
                                ctx.arc(rx(root.ballX), ry(root.ballY), size(4), 0, Math.PI * 2)
                                ctx.fill()
                            }
                        } else if (root.gameId === "asteroids") {
                            const deckY = root.boardHeight - 26
                            ctx.fillStyle = root.gameTint
                            ctx.strokeStyle = MoodTheme.moodColor(root.gameMood, "gradientMid")
                            ctx.lineWidth = 2
                            ctx.beginPath()
                            ctx.moveTo(rx(root.shipX), ry(deckY - 20))
                            ctx.lineTo(rx(root.shipX - 9), ry(deckY - 7))
                            ctx.lineTo(rx(root.shipX - 7), ry(deckY + 10))
                            ctx.lineTo(rx(root.shipX + 7), ry(deckY + 10))
                            ctx.lineTo(rx(root.shipX + 9), ry(deckY - 7))
                            ctx.closePath()
                            ctx.fill(); ctx.stroke()
                            const recoil = root.reduceMotion ? 0 : 3 * root.cannonRecoilTicks / root.cannonRecoilDuration
                            ctx.fillStyle = root.gameTint
                            ctx.fillRect(rx(root.shipX - 1.5), ry(deckY - 24 + recoil), rx(3), ry(8))
                            if (!root.reduceMotion && root.cannonRecoilTicks >= root.cannonRecoilDuration - 1) {
                                ctx.fillStyle = "#fff"
                                ctx.beginPath()
                                ctx.moveTo(rx(root.shipX), ry(deckY - 34))
                                ctx.lineTo(rx(root.shipX + 5), ry(deckY - 29))
                                ctx.lineTo(rx(root.shipX), ry(deckY - 25))
                                ctx.lineTo(rx(root.shipX - 5), ry(deckY - 29))
                                ctx.closePath()
                                ctx.fill()
                            }
                            const meteorX = root.asteroidX
                            const meteorY = root.asteroidY
                            const half = root.asteroidSize / 2
                            ctx.strokeStyle = ["#ff6fb3", "#facc15", "#a78bfa", "#67e8f9"][root.asteroidShape]
                            ctx.beginPath()
                            if (root.asteroidShape === 0) {
                                ctx.arc(rx(meteorX), ry(meteorY), size(half), 0, Math.PI * 2)
                            } else if (root.asteroidShape === 1) {
                                ctx.moveTo(rx(meteorX - half * 0.7), ry(meteorY - half))
                                ctx.lineTo(rx(meteorX + half * 0.8), ry(meteorY - half * 0.6))
                                ctx.lineTo(rx(meteorX + half), ry(meteorY + half * 0.35))
                                ctx.lineTo(rx(meteorX + half * 0.2), ry(meteorY + half))
                                ctx.lineTo(rx(meteorX - half), ry(meteorY + half * 0.45))
                                ctx.closePath()
                            } else if (root.asteroidShape === 2) {
                                ctx.moveTo(rx(meteorX), ry(meteorY - half))
                                ctx.lineTo(rx(meteorX + half), ry(meteorY))
                                ctx.lineTo(rx(meteorX), ry(meteorY + half))
                                ctx.lineTo(rx(meteorX - half), ry(meteorY))
                                ctx.closePath()
                            } else {
                                ctx.roundedRect(rx(meteorX - half), ry(meteorY - half * 0.75),
                                    rx(root.asteroidSize), ry(root.asteroidSize * 1.5), size(4), size(4))
                            }
                            ctx.stroke()
                            if (root.asteroidBulletActive) {
                                ctx.fillStyle = "#48d8ff"
                                ctx.fillRect(rx(root.shipX - 2), ry(root.asteroidBulletY), rx(4), ry(10))
                            }
                        } else if (root.gameId === "fly") {
                            var planeX = rx(46)
                            var planeY = ry(root.planeY)
                            ctx.fillStyle = MoodTheme.moodColor(root.gameMood, "gradientEnd")
                            ctx.beginPath()
                            ctx.moveTo(planeX - size(6), planeY - size(13))
                            ctx.lineTo(planeX + size(10), planeY)
                            ctx.lineTo(planeX - size(6), planeY + size(13))
                            ctx.lineTo(planeX - size(12), planeY)
                            ctx.closePath(); ctx.fill()
                            ctx.fillStyle = root.gameTint
                            ctx.beginPath()
                            ctx.moveTo(planeX + size(17), planeY)
                            ctx.lineTo(planeX + size(2), planeY + size(4))
                            ctx.lineTo(planeX - size(17), planeY + size(4))
                            ctx.lineTo(planeX - size(17), planeY - size(4))
                            ctx.lineTo(planeX + size(2), planeY - size(4))
                            ctx.closePath(); ctx.fill()
                            ctx.fillStyle = root.obstacleColor
                            ctx.beginPath()
                            if (root.obstacleShape === 0) {
                                ctx.fillRect(rx(root.obstacleX - 8), ry(root.obstacleY - 18), rx(16), ry(36))
                            } else if (root.obstacleShape === 1) {
                                ctx.arc(rx(root.obstacleX), ry(root.obstacleY), size(13), 0, Math.PI * 2)
                                ctx.fill()
                            } else if (root.obstacleShape === 2) {
                                ctx.moveTo(rx(root.obstacleX), ry(root.obstacleY - 18))
                                ctx.lineTo(rx(root.obstacleX + 16), ry(root.obstacleY))
                                ctx.lineTo(rx(root.obstacleX), ry(root.obstacleY + 18))
                                ctx.lineTo(rx(root.obstacleX - 16), ry(root.obstacleY))
                                ctx.closePath()
                                ctx.fill()
                            } else if (root.obstacleShape === 3) {
                                ctx.fillRect(rx(root.obstacleX - 14), ry(root.obstacleY - 8), rx(28), ry(16))
                            } else {
                                ctx.fillRect(rx(root.obstacleX - 15), ry(root.obstacleY - 20), rx(13), ry(18))
                                ctx.fillRect(rx(root.obstacleX + 2), ry(root.obstacleY + 2), rx(13), ry(18))
                                ctx.strokeStyle = "#55ffffff"
                                ctx.lineWidth = 1
                                ctx.strokeRect(rx(root.obstacleX - 16), ry(root.obstacleY - 21), rx(32), ry(42))
                            }
                            if (root.flyShotActive) {
                                ctx.fillStyle = "#d9fbff"
                                ctx.fillRect(rx(root.flyShotX), ry(root.planeY - 2), rx(14), ry(4))
                            }
                        } else {
                            ctx.fillStyle = "rgba(255,255,255,0.82)"
                            for (var i = 0; i < root.pellets.length; i++) {
                                var pellet = root.pellets[i]
                                var isPowerPellet = root.powerPellets.indexOf(pellet) >= 0
                                ctx.beginPath()
                                ctx.arc(
                                    rx(root.pacmanPelletX(pellet)),
                                    ry(root.pacmanPelletY(pellet)),
                                    isPowerPellet ? size(5) : size(2),
                                    0,
                                    Math.PI * 2
                                )
                                ctx.fill()
                            }
                            var pacRadius = size(10)
                            var mouthCenter = root.pacmanDX < 0 ? Math.PI
                                : root.pacmanDY < 0 ? Math.PI * 1.5
                                : root.pacmanDY > 0 ? Math.PI / 2
                                : 0
                            var mouthOpen = Math.PI / 5
                            ctx.fillStyle = root.gameTint
                            ctx.beginPath()
                            ctx.moveTo(rx(root.pacmanX), ry(root.pacmanY))
                            ctx.arc(
                                rx(root.pacmanX),
                                ry(root.pacmanY),
                                pacRadius,
                                mouthCenter + mouthOpen,
                                mouthCenter + Math.PI * 2 - mouthOpen,
                                false
                            )
                            ctx.closePath()
                            ctx.fill()
                            ctx.fillStyle = "#111827"
                            var eyeX = root.pacmanX + (root.pacmanDX !== 0 ? root.pacmanDX * 3 : 2)
                            var eyeY = root.pacmanY + (root.pacmanDY !== 0 ? root.pacmanDY * 3 : -4)
                            ctx.beginPath()
                            ctx.arc(rx(eyeX), ry(eyeY), size(1.8), 0, Math.PI * 2)
                            ctx.fill()
                            if (root.deathTicks > 0) {
                                ctx.strokeStyle = "#fff7ad"
                                ctx.lineWidth = 3
                                ctx.beginPath()
                                ctx.arc(rx(root.pacmanX), ry(root.pacmanY), Math.max(rx(16 + (34 - root.deathTicks) * 0.7), ry(16)), 0, Math.PI * 2)
                                ctx.stroke()
                            }
                            ctx.fillStyle = root.ghostVulnerableTicks > 0 ? (root.ghostBlinking ? "#e0f2fe" : "#3b82f6") : "#ff6fb3"
                            ctx.beginPath()
                            ctx.arc(rx(root.ghostX), ry(root.ghostY) - size(2), size(9), Math.PI, 0)
                            ctx.lineTo(rx(root.ghostX + 9), ry(root.ghostY) + size(9))
                            ctx.lineTo(rx(root.ghostX + 4), ry(root.ghostY) + size(5))
                            ctx.lineTo(rx(root.ghostX), ry(root.ghostY) + size(9))
                            ctx.lineTo(rx(root.ghostX - 4), ry(root.ghostY) + size(5))
                            ctx.lineTo(rx(root.ghostX - 9), ry(root.ghostY) + size(9))
                            ctx.closePath()
                            ctx.fill()
                            ctx.fillStyle = BrandTheme.colors.text
                            ctx.beginPath()
                            ctx.arc(rx(root.ghostX - 4), ry(root.ghostY) - size(2), size(2.6), 0, Math.PI * 2)
                            ctx.arc(rx(root.ghostX + 4), ry(root.ghostY) - size(2), size(2.6), 0, Math.PI * 2)
                            ctx.fill()
                            ctx.fillStyle = "#1d2bff"
                            ctx.beginPath()
                            ctx.arc(rx(root.ghostX - 3), ry(root.ghostY) - size(2), size(1.2), 0, Math.PI * 2)
                            ctx.arc(rx(root.ghostX + 5), ry(root.ghostY) - size(2), size(1.2), 0, Math.PI * 2)
                            ctx.fill()
                        }

                        if (root.flash) {
                            ctx.strokeStyle = "#ff5b5b"
                            ctx.lineWidth = 5
                            ctx.strokeRect(4, 4, width - 8, height - 8)
                        }
                        for (var ex = 0; ex < root.explosions.length; ex++) {
                            var boom = root.explosions[ex]
                            const progress = boom.age / boom.duration
                            const meteor = root.gameId === "asteroids"
                            const radius = meteor ? 4 + progress * 9 : 4 + progress * 27
                            ctx.strokeStyle = boom.tint
                            ctx.globalAlpha = 1 - progress
                            ctx.lineWidth = meteor ? 2 : 3
                            ctx.beginPath()
                            ctx.arc(rx(boom.x), ry(boom.y), size(radius), 0, Math.PI * 2)
                            ctx.stroke()
                            if (meteor) {
                                const distance = 6 + progress * 18
                                ctx.fillStyle = root.gameTint
                                for (let spark = 0; spark < 8; spark++) {
                                    const angle = spark * Math.PI / 4
                                    ctx.beginPath()
                                    ctx.arc(rx(boom.x + Math.cos(angle) * distance),
                                        ry(boom.y + Math.sin(angle) * distance), size(2), 0, Math.PI * 2)
                                    ctx.fill()
                                }
                            }
                            ctx.globalAlpha = 1
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        onPressed: function(mouse) { root.handleTouch(mouse.x, mouse.y) }
                        onPositionChanged: function(mouse) { if (pressed) root.handleTouch(mouse.x, mouse.y) }
                        onReleased: root.fire()
                    }
                }

                GlassButton {
                    objectName: "gameStart"
                    anchors.centerIn: parent
                    visible: !root.playing
                    enabled: root.gameplayActive
                    text: root.tr("tap_to_play")
                    iconName: "play"
                    primary: true
                    font.pixelSize: 22
                    onClicked: root.startGame()
                }
            }

            GameDirectionPad {
                objectName: "gameDirectionPad"
                Layout.alignment: Qt.AlignHCenter
                // iPad separates the stacked controller from both the canvas and its hint.
                Layout.topMargin: root.fillsPortrait ? 16 : 0
                Layout.bottomMargin: Layout.topMargin
                Layout.preferredWidth: root.compact ? 138 : 238
                Layout.preferredHeight: Layout.preferredWidth
                horizontal: root.horizontalControls
                vertical: root.verticalControls
                canFire: root.fireControl
                accent: root.gameTint
                translate: root.tr
                onDirection: function(name) { root.useDirection(name) }
                onFire: root.fire()
            }

            Text {
                objectName: "gameInstructions"
                text: root.gameId === "pong" ? root.tr("game_help_pong")
                    : root.gameId === "asteroids" ? root.tr("game_help_asteroids")
                    : root.gameId === "fly" ? root.tr("game_help_fly")
                    : root.tr("game_help_pacman")
                color: BrandTheme.colors.muted
                font.pixelSize: root.compact ? 15 : 20
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
        }
        Item { visible: !root.compact && !root.fillsPortrait; Layout.fillHeight: true }
    }

    Component.onCompleted: resetGame()
}
