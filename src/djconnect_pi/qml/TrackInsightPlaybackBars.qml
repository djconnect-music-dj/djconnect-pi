import QtQuick

Item {
    id: bars
    objectName: "trackInsightVisualizer"
    required property bool compact
    required property bool motionActive
    required property bool hasProgress
    required property real progress
    required property string subject
    required property var visualizerData
    required property color gradientStart
    required property color gradientMid
    required property color gradientEnd
    property real phase: 0
    Accessible.ignored: true

    // The local pattern is decorative. Only admitted analysis supplies data bars.
    readonly property var paintData: {
        const data = visualizerData || {}
        const samples = data.bars || []
        const hasAnalysisBars = data.available === true && samples.length > 0
        const colors = hasAnalysisBars ? data.colors || [] : []
        const heights = []
        if (hasAnalysisBars) {
            const count = Math.min(48, samples.length)
            for (let index = 0; index < count; ++index)
                heights.push(Math.max(0.08, Math.min(1, Number(samples[index]) || 0.1)))
        } else {
            let seed = 0
            for (let i = 0; i < subject.length; ++i)
                seed = (seed * 31 + subject.charCodeAt(i)) % 997
            const count = compact ? 36 : 52
            for (let index = 0; index < count; ++index) {
                const swell = Math.pow(0.5 + 0.5 * Math.sin(index * 0.49 + seed * 0.03), 2)
                const variation = 0.5 + 0.5 * Math.cos(index * 1.77 + seed * 0.08)
                heights.push(0.22 + 0.54 * swell + 0.16 * variation)
            }
        }
        return {
            heights: heights,
            start: colors[0] || gradientStart.toString(),
            middle: colors[1] || gradientMid.toString(),
            end: colors[2] || gradientEnd.toString()
        }
    }

    onSubjectChanged: phase = 0
    onPaintDataChanged: canvas.requestPaint()
    onHasProgressChanged: canvas.requestPaint()
    onProgressChanged: canvas.requestPaint()

    Timer {
        interval: bars.compact ? 100 : 70
        repeat: true
        running: bars.motionActive && bars.visible
        onTriggered: {
            bars.phase = (bars.phase + (bars.compact ? 0.26 : 0.18)) % (2 * Math.PI)
            canvas.requestPaint()
        }
    }

    Canvas {
        id: canvas
        anchors.fill: parent
        antialiasing: true
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            ctx.clearRect(0, 0, width, height)
            const data = bars.paintData
            const count = data.heights.length
            const dot = bars.compact ? 4 : 6
            const usable = Math.max(0, width - dot * 2)
            const pitch = usable / count
            const barWidth = pitch * 0.66
            const base = height - dot - 2
            const progressX = dot + usable * bars.progress
            const gradient = ctx.createLinearGradient(0, 0, 0, base)
            gradient.addColorStop(0, data.end)
            gradient.addColorStop(0.55, data.middle)
            gradient.addColorStop(1, data.start)
            ctx.fillStyle = gradient
            for (let i = 0; i < count; ++i) {
                const x = dot + (i + 0.5) * pitch
                const pulse = 0.83 + Math.sin(bars.phase + i * 0.53) * 0.17
                const barHeight = Math.max(4, (base - 3) * data.heights[i] * pulse)
                const radius = Math.min(barWidth / 2, barHeight / 2)
                ctx.globalAlpha = !bars.hasProgress || x <= progressX ? 0.96 : 0.44
                ctx.beginPath()
                ctx.roundedRect(x - barWidth / 2, base - barHeight, barWidth, barHeight, radius, radius)
                ctx.fill()
            }
            if (bars.hasProgress) {
                ctx.globalAlpha = 1
                ctx.fillStyle = data.end
                ctx.beginPath()
                ctx.arc(progressX, base, dot, 0, 2 * Math.PI)
                ctx.fill()
                ctx.fillStyle = "#ffffff"
                ctx.beginPath()
                ctx.arc(progressX, base, dot * 0.64, 0, 2 * Math.PI)
                ctx.fill()
            }
        }
    }
}
