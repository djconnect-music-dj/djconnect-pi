import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme
import "VibeScapeCompact.js" as CompactWorld

// Rendering stays local. The host can forward an explicit dynamics edit for a confirmed TV share.
Rectangle {
    id: scene
    objectName: "vibeScapeVisit"
    Accessible.ignored: helpPanel.visible
    Accessible.role: Accessible.Grouping
    Accessible.name: tr("vibescape_title")
    Accessible.description: tr(motionProfile ? motionProfile.titleKey : "vibescape_persona_unavailable")
    Accessible.onPressAction: scene.showControls()
    required property var backend
    required property bool admitted
    property bool forecastAvailable: false
    required property string playbackItemId
    required property real pickerTop
    required property string mood
    property var personaObservation: ({persona: "", revision: -1})
    property string persona: ""
    property double personaRevision: -1
    property bool personaConflict: false
    property bool reduceMotion: GlassStyle.reduceMotion
    property bool shaderFailed: false
    property bool compactScene: false
    readonly property bool shaderRenderable: !compactScene && GraphicsInfo.api === GraphicsInfo.OpenGL && !shaderFailed
    readonly property bool renderable: compactScene || shaderRenderable
    property real phase: 0
    property real dynamics: 0.5
    property bool manualDynamics: false
    property real sharedDynamics: -1
    onSharedDynamicsChanged: {
        if (dynamicsSlider && !dynamicsSlider.pressed && sharedDynamics >= 0 && sharedDynamics <= 1) {
            dynamics = sharedDynamics
            manualDynamics = true
        }
    }
    readonly property real atmosphere: Number(({chill: 0.60, energy: 1.20, party: 1.40})[mood]) || 1
    // The Pi shader uses the same relative speed and excursion endpoints as Apple.
    readonly property var motionProfile: ({
        home_dj: {titleKey: "vibescape_world_home", world: 0, evolution: [0.60, 1.45], parallax: [0.72, 1.20],
                  baseline: 0.30, speed: [0.24, 2.05], excursion: [0.48, 1.65]},
        radio_dj: {titleKey: "vibescape_world_radio", world: 1, evolution: [0.40, 1.90], parallax: [0.80, 1.25],
                  baseline: 0.24, speed: [0.30, 2.20], excursion: [0.32, 1.82]},
        club_dj: {titleKey: "vibescape_world_club", world: 2, evolution: [0.55, 1.65], parallax: [0.35, 1.65],
                  baseline: 0.20, speed: [0.22, 1.75], excursion: [0.35, 1.60]},
        festival_dj: {titleKey: "vibescape_world_festival", world: 3, evolution: [0.35, 1.85], parallax: [0.65, 1.35],
                  baseline: 0.26, speed: [0.28, 1.90], excursion: [0.35, 1.95]}
    })[persona] || null
    readonly property real baselineMotion: motionProfile ? motionProfile.baseline * atmosphere : 0.12
    readonly property real motionSpeed: motionProfile ? dynamicsMultiplier(motionProfile.speed) : 1
    readonly property real motionExcursion: motionProfile ? dynamicsMultiplier(motionProfile.excursion) : 1
    property real touchClock: 0
    property var touches: []
    property bool controlsVisible: true
    readonly property bool controlsHovered: sceneHover.hovered
        && inControlArea(sceneHover.point.position.x, sceneHover.point.position.y)
    readonly property bool controlsEngaged: controlsHovered || modeStrip.keyboardFocus || dynamicsSlider.visualFocus
        || resetDynamics.visualFocus || helpButton.visualFocus || helpPanel.visible
    readonly property var scenePalette: mood === "chill" ? ["#4DA3FF", "#7B61FF", "#D184FF"] : mood === "groove" ? ["#06C7AD", "#169BC8", "#10B981"] : mood === "energy" ? ["#DDFF00", "#00B8FF", "#39FF78"] : mood === "party" ? ["#FF287F", "#AA38F5", "#F43DCE"] : ["#3285FF", "#843DF5", "#CB27F5"]
    property string compositionItemId: ""
    property vector4d composition: newComposition()
    signal closeRequested()
    signal flowRequested()
    signal forecastRequested()
    signal dynamicsCommitted(real value)
    color: {
        if (!admitted || !renderable || motionProfile) return "black"
        const tint = Qt.color(scenePalette[0])
        return Qt.rgba(tint.r * 0.025, tint.g * 0.025, tint.b * 0.025, 1)
    }
    focus: true
    Keys.onEscapePressed: closeRequested()
    Keys.onTabPressed: moveControlFocus(false)
    Keys.onBacktabPressed: moveControlFocus(true)
    function moveControlFocus(backward) {
        showControls()
        if (backward) {
            var lastControl = helpButton.visible ? helpButton : modeStrip.lastModeControl
            lastControl.forceActiveFocus(Qt.BacktabFocusReason)
        } else {
            modeStrip.firstTabControl.forceActiveFocus(Qt.TabFocusReason)
        }
    }
    function tr(key) { backend.translationVersion; return backend.t(key) }
    function colorVector(value, w) { var c = Qt.color(value); return Qt.vector4d(c.r,c.g,c.b,w) }
    function newComposition() {
        return Qt.vector4d(Math.random(), Math.random(), Math.random(), Math.random())
    }
    function syncPersona() {
        const observation = personaObservation
        if (observation.revision < personaRevision) return
        if (observation.revision < 0 || observation.revision > personaRevision) {
            personaRevision = observation.revision
            personaConflict = observation.revision >= 0 && !observation.persona
            persona = observation.persona
        } else if (!personaConflict && persona !== observation.persona) {
            personaConflict = true
            persona = ""
        }
    }
    function dynamicsMultiplier(range) {
        const value = Number.isFinite(dynamics) && dynamics >= 0 && dynamics <= 1 ? dynamics : 0.5
        const lowerHalf = value <= 0.5
        const fraction = lowerHalf ? value * 2 : value * 2 - 1
        const eased = fraction * fraction * (3 - 2 * fraction)
        return lowerHalf ? range[0] + (1 - range[0]) * eased : 1 + (range[1] - 1) * eased
    }
    function touchVector(i) {
        var t = touches[i]
        return t ? Qt.vector4d(t.x, t.y, touchClock - t.at, t.strength) : Qt.vector4d(0,0,0,0)
    }
    function showControls() {
        controlsVisible = true
        if (!controlsEngaged) controlsTimeout.restart()
    }
    function hideControls() {
        hoverReveal.stop()
        controlsTimeout.stop()
        controlsVisible = false
        forceActiveFocus()
    }
    function inControlArea(x, y) {
        return nearControl(modeStrip, x, y) || (renderable && nearControl(dynamicsCard, x, y))
    }
    function nearControl(control, x, y) {
        const point = control.mapFromItem(scene, x, y)
        const margin = 12
        return point.x >= -margin && point.x <= control.width + margin
            && point.y >= -margin && point.y <= control.height + margin
    }
    function impulse(x, y, strength) {
        if (!admitted || reduceMotion || !motionProfile) return
        var fresh = touches.filter(function(t) { return touchClock-t.at < 2.6 })
        // Accept at most one impulse per animation tick.
        if (fresh.length && fresh[fresh.length-1].at === touchClock) return
        fresh.push({x: (x / width * 2 - 1) * width / height, y: 1 - y / height * 2,
                    at: touchClock, strength: strength})
        touches = fresh.slice(-4)
    }
    onAdmittedChanged: if (!admitted) { touches = []; closeRequested() }
    onMoodChanged: touches = []
    onPersonaChanged: touches = []
    onPersonaObservationChanged: syncPersona()
    onPlaybackItemIdChanged: {
        touches = []
        if (playbackItemId && playbackItemId !== compositionItemId) {
            compositionItemId = playbackItemId
            composition = newComposition()
        }
    }
    onReduceMotionChanged: if (reduceMotion) touches = []
    onControlsEngagedChanged: {
        if (controlsEngaged) controlsTimeout.stop()
        else if (controlsVisible) controlsTimeout.restart()
    }
    onControlsHoveredChanged: if (controlsHovered) hoverReveal.restart()
    HoverHandler {
        id: sceneHover
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
    }
    Timer {
        id: hoverReveal
        interval: 0
        onTriggered: if (scene.controlsHovered && !canvasInput.pressed) scene.showControls()
    }
    Component.onCompleted: {
        syncPersona()
        showControls()
    }
    Timer {
        interval: scene.compactScene ? 100 : 33; repeat: true
        running: scene.visible && scene.admitted && scene.renderable && !!scene.motionProfile && !scene.reduceMotion
        onTriggered: {
            // Bounded local animation clock, independent of track progress/beat.
            scene.touchClock += interval / 1000
            scene.phase += interval / 1000 * scene.baselineMotion * scene.motionSpeed
            if (scene.touches.length && scene.touchClock-scene.touches[scene.touches.length-1].at > 2.6) scene.touches = []
        }
    }
    Timer {
        id: controlsTimeout; interval: 3000
        onTriggered: { if (!dynamicsSlider.pressed) scene.hideControls(); else restart() }
    }
    Item {
        anchors.fill: parent
        // Fixed pixel budget; GPU renders the field at <=480x768 then scales.
        layer.smooth: true
        layer.enabled: scene.shaderRenderable && scene.admitted && !!scene.motionProfile
        layer.textureSize: Qt.size(Math.min(480,width), Math.min(768,height))
        Loader {
            anchors.fill: parent
            active: scene.shaderRenderable && scene.admitted && !!scene.motionProfile
            sourceComponent: ShaderEffect {
                objectName: "vibeScapeShader"
                property vector4d resolutionTime: Qt.vector4d(width, height, scene.phase, scene.motionProfile ? scene.motionProfile.world : 0)
                property vector4d composition: scene.composition
                property vector4d paletteMotion: scene.colorVector(scene.scenePalette[0],scene.dynamics)
                property vector4d secondary: scene.colorVector(scene.scenePalette[1],0)
                property vector4d accent: scene.colorVector(scene.scenePalette[2],0)
                property vector4d shape: Qt.vector4d(0.6, 0.08,
                    (0.25 + 0.45 * scene.composition.z) * scene.motionExcursion, scene.composition.w)
                property vector4d style: scene.motionProfile
                    ? Qt.vector4d(scene.dynamicsMultiplier(scene.motionProfile.evolution),
                                  scene.dynamicsMultiplier(scene.motionProfile.parallax), 0, scene.motionExcursion)
                    : Qt.vector4d(1, 1, 0, 1)
                property vector4d touch0: scene.touchVector(0)
                property vector4d touch1: scene.touchVector(1)
                property vector4d touch2: scene.touchVector(2)
                property vector4d touch3: scene.touchVector(3)
                onStatusChanged: if (status === ShaderEffect.Error) scene.shaderFailed = true
                fragmentShader: scene.persona === "home_dj"
                    ? "vibescape.frag.qsb" : "vibescape_worlds.frag.qsb"
            }
        }
    }
    Loader {
        anchors.fill: parent
        active: scene.compactScene && scene.admitted && !!scene.motionProfile
        sourceComponent: Item {
            Canvas {
                id: compactField
                objectName: "vibeScapeCompactField"
                // Paint a small image and let Qt scale it once for the square panel.
                width: 180
                height: 180
                scale: parent.width / width
                transformOrigin: Item.TopLeft
                smooth: true
                onPaint: {
                    const ctx = getContext("2d")
                    const palette = scene.scenePalette
                    const seed = scene.composition
                    const phase = scene.phase
                    ctx.fillStyle = "#050811"
                    ctx.fillRect(0, 0, width, height)
                    if (scene.persona !== "home_dj") {
                        CompactWorld.paint(ctx, scene.persona, width, height, palette, seed, phase,
                                           scene.dynamics, scene.motionExcursion, scene.touches, scene.touchClock)
                        return
                    }
                    // The eleven lanes share a centreline. Sample it once per column.
                    const w = width, h = height
                    const centers = []
                    const falloff = -40 / (h * h)
                    const clock = scene.touchClock
                    const contacts = scene.touches
                    const touches = contacts.length ? contacts.map(t => ({
                        x: (w + t.x * h) / 2, y: (1 - t.y) * h / 2,
                        weight: 7 * t.strength * Math.exp(-1.8 * (clock - t.at))
                    })) : contacts
                    const excursion = scene.motionExcursion
                    for (let x = 0; x <= w; x += 3) {
                        const u = 2 * x / w - 1
                        centers.push(h * (0.67 - (0.105 * Math.sin(u*2.6 + phase*0.24)
                                                       + 0.05 * Math.sin(u*5 - phase*0.17)) * excursion))
                    }
                    const spacing = 2.4
                    const columns = centers.length
                    const shifts = touches.length ? new Float32Array(11 * columns) : null
                    // A Gaussian sampled at equally spaced lanes has a constant
                    // second ratio. Evaluate two exponentials per contact/column.
                    const ratioStep = Math.exp(2 * falloff * spacing * spacing)
                    for (const touch of touches) {
                        for (let i = 0; i < columns; ++i) {
                            const dx = i * 3 - touch.x
                            const dy = centers[i] - 5 * spacing - touch.y
                            let dent = touch.weight * Math.exp(falloff * (dx * dx + dy * dy))
                            let ratio = Math.exp(falloff * spacing * (2 * dy + spacing))
                            for (let lane = 0; lane < 11; ++lane) {
                                shifts[lane * columns + i] += dent
                                dent *= ratio
                                ratio *= ratioStep
                            }
                        }
                    }
                    ctx.lineWidth = 0.8
                    for (let lane = -5; lane <= 5; ++lane) {
                        ctx.strokeStyle = palette[Math.abs(lane) % palette.length]
                        ctx.beginPath()
                        const offset = (lane + 5) * columns
                        const laneY = lane * spacing
                        ctx.moveTo(0, centers[0] + laneY + (shifts ? shifts[offset] : 0))
                        for (let i = 1; i < columns; ++i)
                            ctx.lineTo(i * 3, centers[i] + laneY + (shifts ? shifts[offset + i] : 0))
                        ctx.stroke()
                    }
                    CompactWorld.drawHome(ctx, width, height, palette, seed, phase, scene.motionExcursion)
                }
                Connections {
                    target: scene
                    function onPersonaChanged() { compactField.requestPaint() }
                    function onPhaseChanged() { compactField.requestPaint() }
                    function onCompositionChanged() { compactField.requestPaint() }
                    function onScenePaletteChanged() { compactField.requestPaint() }
                    function onTouchesChanged() { compactField.requestPaint() }
                    function onMotionExcursionChanged() { compactField.requestPaint() }
                }
            }
        }
    }
    MouseArea {
        id: canvasInput
        anchors.fill: parent
        property bool pressOnControlArea: false
        property bool trackingStroke: false
        property point lastStrokePoint
        readonly property real strokeSpacing: 8

        function tryStroke(x, y) {
            if (Math.hypot(x - lastStrokePoint.x, y - lastStrokePoint.y) < strokeSpacing) return
            trackingStroke = true
            if (pressOnControlArea || scene.inControlArea(x, y)) return
            lastStrokePoint = Qt.point(x, y)
            scene.impulse(x, y, 0.8)
        }

        onPressed: mouse => {
            pressOnControlArea = scene.inControlArea(mouse.x, mouse.y)
            trackingStroke = false
            lastStrokePoint = Qt.point(mouse.x, mouse.y)
        }
        onPositionChanged: mouse => {
            if (pressed) tryStroke(mouse.x, mouse.y)
        }
        onReleased: mouse => {
            tryStroke(mouse.x, mouse.y)
            if (trackingStroke) return
            if (pressOnControlArea) {
                if (scene.inControlArea(mouse.x, mouse.y)) scene.showControls()
            } else if (!scene.inControlArea(mouse.x, mouse.y)) {
                scene.impulse(mouse.x, mouse.y, 2.4)
            }
        }
    }
    Text {
        objectName: "vibeScapeUnavailable"
        Accessible.role: Accessible.StaticText
        Accessible.name: text
        visible: !scene.renderable
        anchors.centerIn: parent; width: parent.width-64
        text: scene.tr("vibescape_unavailable"); textFormat: Text.PlainText
        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
        color: "white"; font.pixelSize: 26
    }
    SessionModeStrip {
        id: modeStrip
        translate: scene.tr
        mood: scene.mood
        forecastAvailable: scene.forecastAvailable
        vibeScapeAvailable: true
        inVibeScape: true
        nextAfterModes: dynamicsSlider.visible ? dynamicsSlider : null
        previousBeforeModes: helpButton.visible ? helpButton : null
        anchors.top: parent.top; anchors.horizontalCenter: parent.horizontalCenter
        anchors.topMargin: Math.min(Math.max(4, scene.pickerTop), Math.max(4, scene.height - height - 12))
        visible: scene.controlsVisible || opacity > 0
        enabled: scene.controlsVisible && !helpPanel.visible
        opacity: scene.controlsVisible ? 1 : 0
        Behavior on opacity {
            enabled: !scene.reduceMotion
            NumberAnimation { duration: 240; easing.type: Easing.InOutQuad }
        }
        onFlowRequested: scene.flowRequested()
        onForecastRequested: scene.forecastRequested()
        onVibeScapeRequested: scene.hideControls()
    }
    Text {
        objectName: "vibeScapePersonaStatus"
        anchors.bottom: dynamicsCard.top
        anchors.bottomMargin: 8
        anchors.horizontalCenter: dynamicsCard.horizontalCenter
        width: dynamicsCard.width
        text: scene.tr("vibescape_persona_unavailable")
        textFormat: Text.PlainText
        color: "white"
        font.pixelSize: 16
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        Accessible.ignored: helpPanel.visible
        visible: dynamicsCard.visible && !scene.motionProfile
        opacity: dynamicsCard.opacity
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }
    GlassSurface {
        id: dynamicsCard
        anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottomMargin: 32; width: Math.min(parent.width - 32, 480); height: 90
        visible: scene.renderable && (scene.controlsVisible || opacity > 0)
        enabled: scene.controlsVisible && !helpPanel.visible
        opacity: scene.controlsVisible ? 1 : 0
        elevated: true
        Behavior on opacity {
            enabled: !scene.reduceMotion
            NumberAnimation { duration: 240; easing.type: Easing.InOutQuad }
        }
        RowLayout {
            anchors.fill: parent; anchors.margins: 12; spacing: 12
            FeatureIcon {
                iconName: "mood_energy"; iconColor: "white"
                Layout.preferredWidth: 24; Layout.preferredHeight: 24
            }
            ColumnLayout {
                spacing: 2
                Text {
                    id: dynamicsPercent
                    objectName: "vibeScapeDynamicsPercent"
                    text: scene.tr("vibescape_dynamics_percent").replace("%1", Math.round(scene.dynamics * 100))
                    color: "white"; font.pixelSize: 20; textFormat: Text.PlainText
                }
                Text {
                    id: dynamicsMode
                    objectName: "vibeScapeDynamicsMode"
                    text: scene.tr(scene.manualDynamics ? "vibescape_dynamics_manual" : "vibescape_dynamics_default")
                    color: BrandTheme.colors.muted; font.pixelSize: 14; textFormat: Text.PlainText
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; Layout.fillHeight: true
                spacing: 2
                Slider {
                    id: dynamicsSlider; objectName: "vibeScapeDynamics"
                    property bool changedDuringPress: false
                    KeyNavigation.priority: KeyNavigation.BeforeItem
                    KeyNavigation.tab: resetDynamics
                    KeyNavigation.backtab: modeStrip.lastModeControl
                    Layout.fillWidth: true; Layout.fillHeight: true
                    Layout.minimumHeight: 44
                    from: 0; to: 1; value: scene.dynamics
                    palette.window: BrandTheme.colors.white
                    palette.light: BrandTheme.colors.muted
                    palette.dark: Qt.rgba(1, 1, 1, 0.50)
                    palette.midlight: Qt.rgba(1, 1, 1, 0.22)
                    palette.mid: visualFocus ? BrandTheme.colors.focus : "transparent"
                    Accessible.ignored: !enabled
                    Accessible.name: scene.tr("vibescape_dynamics")
                    Accessible.description: dynamicsPercent.text + " · " + dynamicsMode.text
                    onMoved: {
                        scene.dynamics = value
                        scene.manualDynamics = true
                        scene.showControls()
                        if (pressed) changedDuringPress = true
                        else scene.dynamicsCommitted(scene.dynamics)
                    }
                    onPressedChanged: {
                        scene.showControls()
                        if (!pressed && changedDuringPress) {
                            changedDuringPress = false
                            scene.dynamicsCommitted(scene.dynamics)
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        objectName: "vibeScapeDynamicsCalm"
                        text: scene.tr("vibescape_dynamics_calm")
                        color: BrandTheme.colors.muted
                        textFormat: Text.PlainText
                        font.pixelSize: 14
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        objectName: "vibeScapeDynamicsFollow"
                        text: scene.tr("vibescape_dynamics_reset")
                        color: BrandTheme.colors.muted
                        textFormat: Text.PlainText
                        font.pixelSize: 14
                        Accessible.ignored: true
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        objectName: "vibeScapeDynamicsIntense"
                        text: scene.tr("vibescape_dynamics_intense")
                        color: BrandTheme.colors.muted
                        textFormat: Text.PlainText
                        font.pixelSize: 14
                    }
                }
            }
            GlassButton {
                id: resetDynamics
                objectName: "vibeScapeResetDynamics"
                iconName: "undo"
                tertiary: true
                Layout.preferredWidth: 48
                Layout.preferredHeight: 48
                Accessible.ignored: !enabled
                Accessible.name: scene.tr("vibescape_dynamics_reset")
                KeyNavigation.priority: KeyNavigation.BeforeItem
                KeyNavigation.tab: helpButton
                KeyNavigation.backtab: dynamicsSlider
                onClicked: {
                    scene.dynamics = 0.5
                    scene.manualDynamics = false
                    scene.showControls()
                    scene.dynamicsCommitted(scene.dynamics)
                }
            }
            GlassButton {
                id: helpButton
                objectName: "vibeScapeHelpButton"
                iconName: "help"
                tertiary: true
                Layout.preferredWidth: 48
                Layout.preferredHeight: 48
                Accessible.ignored: !enabled
                Accessible.name: scene.tr("vibescape_help")
                KeyNavigation.priority: KeyNavigation.BeforeItem
                KeyNavigation.tab: modeStrip.firstTabControl
                KeyNavigation.backtab: resetDynamics
                onClicked: {
                    helpPanel.controlFocusReason = visualFocus ? Qt.TabFocusReason : Qt.PopupFocusReason
                    helpPanel.open()
                }
            }
        }
    }
    GlassPopup {
        id: helpPanel
        objectName: "vibeScapeHelpPanel"
        anchors.centerIn: parent
        width: Math.min(scene.width - 32, 500)
        padding: 20
        modal: true
        focus: true
        property int controlFocusReason: Qt.PopupFocusReason
        onOpened: {
            closeHelp.forceActiveFocus(controlFocusReason)
            closeHelp.focusReason = controlFocusReason
        }
        onClosed: {
            if (!scene.visible || !scene.admitted || !helpButton.enabled) return
            helpButton.forceActiveFocus(controlFocusReason)
            if (controlFocusReason === Qt.TabFocusReason) Qt.callLater(function() {
                // Qt restores PopupFocusReason after the close signal.
                if (helpButton.activeFocus && !helpPanel.visible) helpButton.focusReason = Qt.TabFocusReason
            })
        }
        background: GlassSurface { elevated: true }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: scene.tr("vibescape_help")
                    Accessible.role: Accessible.Heading
                    Accessible.name: text
                    color: BrandTheme.colors.text
                    font.bold: true
                    font.pixelSize: 24
                    wrapMode: Text.Wrap
                }
                GlassButton {
                    id: closeHelp
                    objectName: "vibeScapeCloseHelp"
                    iconName: "close"
                    tertiary: true
                    Layout.preferredWidth: 48
                    Layout.preferredHeight: 48
                    Accessible.name: scene.tr("close")
                    onClicked: helpPanel.close()
                }
            }
            Repeater {
                model: ["vibescape_help_touch", "vibescape_help_dynamics", "vibescape_help_controls"]
                Text {
                    required property string modelData
                    Layout.fillWidth: true
                    text: scene.tr(modelData)
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                    color: BrandTheme.colors.text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.pixelSize: 18
                }
            }
        }
    }
}
