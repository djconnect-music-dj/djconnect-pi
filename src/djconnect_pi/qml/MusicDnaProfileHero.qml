import QtQuick
import QtQuick.Layouts
import QtQuick.Shapes
import "BrandTheme.js" as BrandTheme
import "MoodTheme.js" as MoodTheme

GlassCard {
    id: heroCard
    required property string description
    required property string mood
    required property bool animate
    readonly property real illustrationTop: topPadding + illustration.y
    readonly property real illustrationBottom: illustrationTop + illustration.height
    property bool compact: true
    hero: true
    padding: compact ? 14 : 22
    spacing: 10

    Item {
        id: illustration
        Layout.fillWidth: true
        Layout.preferredHeight: heroCard.compact ? 142 : 220
        Accessible.ignored: true

        Shape {
            id: helixBackdrop
            objectName: "musicDnaHelixBackdrop"
            anchors.fill: parent
            readonly property real radius: Math.min(heroCard.compact ? 18 : 28, width / 2, height / 2)
            ShapePath {
                strokeWidth: -1
                fillGradient: LinearGradient {
                    x1: 0; y1: 0
                    x2: helixBackdrop.width; y2: helixBackdrop.height
                    GradientStop { position: 0; color: BrandTheme.alpha(graphic.startColor, "29") }
                    GradientStop { position: 0.5; color: BrandTheme.alpha(graphic.midColor, "38") }
                    GradientStop { position: 1; color: BrandTheme.alpha(graphic.endColor, "3D") }
                }
                startX: helixBackdrop.radius; startY: 0
                PathLine { x: helixBackdrop.width - helixBackdrop.radius; y: 0 }
                PathArc { x: helixBackdrop.width; y: helixBackdrop.radius; radiusX: helixBackdrop.radius; radiusY: helixBackdrop.radius }
                PathLine { x: helixBackdrop.width; y: helixBackdrop.height - helixBackdrop.radius }
                PathArc { x: helixBackdrop.width - helixBackdrop.radius; y: helixBackdrop.height; radiusX: helixBackdrop.radius; radiusY: helixBackdrop.radius }
                PathLine { x: helixBackdrop.radius; y: helixBackdrop.height }
                PathArc { x: 0; y: helixBackdrop.height - helixBackdrop.radius; radiusX: helixBackdrop.radius; radiusY: helixBackdrop.radius }
                PathLine { x: 0; y: helixBackdrop.radius }
                PathArc { x: helixBackdrop.radius; y: 0; radiusX: helixBackdrop.radius; radiusY: helixBackdrop.radius }
            }
        }

        Canvas {
            id: graphic
            objectName: "musicDnaHelix"
            readonly property string paletteMood: MoodTheme.key(heroCard.mood) === "default"
                ? "chill" : MoodTheme.key(heroCard.mood)
            // The iPad's DNA-specific progression is also used by the mood toast;
            // it intentionally differs from the broader page-background palette.
            readonly property string startColor: MoodTheme.moodColor(paletteMood, "toastStart")
            readonly property string midColor: MoodTheme.moodColor(paletteMood, "toastMid")
            readonly property string endColor: MoodTheme.moodColor(paletteMood, "toastEnd")
            readonly property var strands: {
                const result = []
                for (let index = 0; index < 28; index++) {
                    const progress = index / 27
                    const color = progress < 0.5 ? MoodTheme.mix(startColor, midColor, progress * 2)
                        : MoodTheme.mix(midColor, endColor, progress * 2 - 1)
                    result.push({
                        progress: progress,
                        connector: BrandTheme.alpha(color, "58"),
                        left: color,
                        right: BrandTheme.alpha(color, "A8")
                    })
                }
                return result
            }
            property real phase: 0
            onPhaseChanged: requestPaint()
            onStrandsChanged: requestPaint()
            anchors.fill: parent

            Timer {
                interval: 80
                repeat: true
                running: heroCard.animate && heroCard.visible
                onTriggered: graphic.phase = (graphic.phase + 0.075) % (2 * Math.PI)
            }

            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                const amplitude = Math.min(width * 0.25, height * 1.12)
                for (const strand of strands) {
                    const y = height * (0.10 + strand.progress * 0.80)
                    const displacement = amplitude * Math.sin(strand.progress * 4 * Math.PI + phase)
                    const left = width / 2 + displacement
                    const right = width / 2 - displacement
                    ctx.strokeStyle = strand.connector
                    ctx.fillStyle = strand.left
                    ctx.lineWidth = 1
                    ctx.beginPath()
                    ctx.moveTo(left, y)
                    ctx.lineTo(right, y)
                    ctx.stroke()
                    ctx.beginPath()
                    ctx.arc(left, y, 3.8, 0, 2 * Math.PI)
                    ctx.fill()
                    ctx.fillStyle = strand.right
                    ctx.beginPath()
                    ctx.arc(right, y, 2.8, 0, 2 * Math.PI)
                    ctx.fill()
                }
            }
        }
    }
    Text {
        objectName: "musicDnaHeroDescription"
        text: heroCard.description
        textFormat: Text.PlainText
        color: BrandTheme.colors.text
        horizontalAlignment: Text.AlignHCenter
        font.pixelSize: heroCard.compact ? 17 : 20
        wrapMode: Text.WordWrap
        Layout.fillWidth: true
    }
}
