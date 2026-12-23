import QtQuick
import "BrandTheme.js" as BrandTheme

// The light field and its movement are decorative.
Item {
    id: scene
    objectName: "trackInsightAmbient"
    required property bool motionActive
    required property color tint
    required property color highlight
    required property bool compact
    property bool sampleMotion: false
    readonly property real drift: compact ? 12 : 24
    property real travel: 0
    property real sampledTravel: 0
    readonly property real displayTravel: sampleMotion ? sampledTravel : travel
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
            Translate { x: scene.displayTravel }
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
            const halo = c.createRadialGradient(w * 0.49, h * 0.29, 0,
                                                w * 0.49, h * 0.29, w * 0.53)
            halo.addColorStop(0, BrandTheme.alpha(scene.highlight.toString(), "d8"))
            halo.addColorStop(0.39, BrandTheme.alpha(scene.tint.toString(), "8c"))
            halo.addColorStop(1, "transparent")
            c.fillStyle = halo
            c.fillRect(0, 0, w, h)
            // These fixed lights drift with the existing scene node.
            const count = scene.compact ? 16 : 28
            for (let spark = 0; spark < count; ++spark) {
                const x = w * ((spark * 73 + 19) % 97 + 3) / 103
                const y = h * ((spark * 33 + 19) % 83 + 8) / 100
                const size = 2.5 + (spark * 13 % 9) * 0.55
                const color = (spark % 2 === 0 ? scene.highlight : scene.tint).toString()
                c.fillStyle = BrandTheme.alpha(color, spark % 3 === 0 ? "48" : "32")
                c.beginPath()
                if (spark % 4 === 0) {
                    for (let point = 0; point < 8; ++point) {
                        const angle = point * Math.PI / 4
                        const radius = point % 2 === 0 ? size * 1.5 : size * 0.56
                        const px = x + Math.cos(angle) * radius
                        const py = y + Math.sin(angle) * radius
                        if (point === 0) c.moveTo(px, py)
                        else c.lineTo(px, py)
                    }
                    c.closePath()
                } else {
                    c.arc(x, y, size, 0, Math.PI * 2)
                }
                c.fill()
            }
        }
    }

    // Keep the decorative drift while avoiding a full ribbon redraw every frame.
    Timer {
        interval: 80
        repeat: true
        triggeredOnStart: true
        running: scene.sampleMotion && scene.motionActive && scene.visible
        onTriggered: scene.sampledTravel = scene.travel
    }

    SequentialAnimation on travel {
        id: motion
        running: scene.motionActive && scene.visible
        loops: Animation.Infinite
        NumberAnimation { to: scene.drift; duration: 3500; easing.type: Easing.InOutSine }
        NumberAnimation { to: -scene.drift; duration: 3500; easing.type: Easing.InOutSine }
    }
}
