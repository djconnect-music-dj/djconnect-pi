import QtQuick
import "BrandTheme.js" as BrandTheme

// An atmospheric light ribbon, not a waveform, spectrum, beat or analysis.
Item {
    id: scene
    objectName: "trackInsightAmbient"
    required property bool motionActive
    required property color tint
    required property color highlight
    required property bool compact
    readonly property real drift: compact ? 12 : 24
    property real travel: 0
    clip: true
    Accessible.ignored: true

    // Raster once on geometry/palette changes, translate the scene node only.
    // The caller unloads us when the hero leaves its real clipped viewport.
    Canvas {
        id: ribbon
        objectName: "trackInsightAmbientRibbon"
        x: -scene.drift - 2
        readonly property real drawnWidth: scene.width + 2 * (scene.drift + 2)
        width: Math.max(1, Math.min(768, drawnWidth))
        // The tall hero uses a bounded raster on Pi; the node stretches it once.
        height: Math.max(1, Math.min(288, scene.height))
        canvasSize: Qt.size(Math.ceil(width), Math.max(1, Math.ceil(height)))
        antialiasing: true
        transform: [
            Scale {
                xScale: ribbon.drawnWidth / ribbon.width
                yScale: scene.height / ribbon.height
            },
            Translate { x: scene.travel }
        ]
        Connections {
            target: scene
            function onTintChanged() { ribbon.requestPaint() }
            function onHighlightChanged() { ribbon.requestPaint() }
        }
        onCanvasSizeChanged: requestPaint()
        onPaint: {
            const c = getContext("2d")
            const w = canvasSize.width
            const h = canvasSize.height
            c.reset()
            c.clearRect(0, 0, w, h)
            const halo = c.createLinearGradient(0, 0, 0, h)
            halo.addColorStop(0, "transparent")
            halo.addColorStop(0.58, BrandTheme.alpha(scene.tint.toString(), "68"))
            halo.addColorStop(1, BrandTheme.alpha(scene.highlight.toString(), "18"))
            c.fillStyle = halo
            c.fillRect(0, 0, w, h)
            for (let lane = 0; lane < 3; ++lane) {
                const level = h * (0.46 + lane * 0.12)
                const sway = h * (0.24 - lane * 0.04)
                const glow = c.createLinearGradient(0, 0, w, 0)
                glow.addColorStop(0, BrandTheme.alpha(scene.tint.toString(), "32"))
                glow.addColorStop(0.37, BrandTheme.alpha(scene.highlight.toString(), lane === 0 ? "d8" : "66"))
                glow.addColorStop(0.72, BrandTheme.alpha(scene.tint.toString(), "b0"))
                glow.addColorStop(1, BrandTheme.alpha(scene.highlight.toString(), "56"))
                c.strokeStyle = glow
                c.lineWidth = lane === 0 ? 2 : 1.2
                c.beginPath()
                c.moveTo(0, level)
                c.bezierCurveTo(w * 0.19, level - sway, w * 0.32, level + sway, w * 0.51, level)
                c.bezierCurveTo(w * 0.69, level - sway, w * 0.83, level + sway, w, level - sway * 0.3)
                c.stroke()
            }
            // Sparse deterministic light specks share the same raster and
            // transform as the ribbon; compact never mounts a particle system.
            const count = scene.compact ? 5 : 12
            for (let spark = 0; spark < count; ++spark) {
                const xp = (((spark * 73 + 13) % 97) + 3) / 103
                const yp = (((spark * 33 + 19) % 71) + 9) / 100
                c.fillStyle = BrandTheme.alpha(scene.highlight.toString(), spark % 3 === 0 ? "a4" : "58")
                c.beginPath()
                c.arc(w * xp, h * yp, spark % 3 === 0 ? 1.45 : 0.85, 0, Math.PI * 2)
                c.fill()
            }
        }
    }

    SequentialAnimation on travel {
        id: motion
        running: scene.motionActive && scene.visible
        loops: Animation.Infinite
        NumberAnimation { to: scene.drift; duration: 3500; easing.type: Easing.InOutSine }
        NumberAnimation { to: -scene.drift; duration: 3500; easing.type: Easing.InOutSine }
    }
}
