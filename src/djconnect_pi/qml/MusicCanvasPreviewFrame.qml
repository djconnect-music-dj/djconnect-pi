import QtQuick

Canvas {
    id: frame
    objectName: "musicCanvasPreviewFrame"
    required property bool switchBot
    property string finish: ""
    readonly property int inset: switchBot ? 10 : 7
    readonly property color material: switchBot ? "#362b23" : (finishes[finish] || finishes.teak)
    readonly property var finishes: ({
        white: "#f4f2ed", teak: "#c0ac91", walnut: "#584034",
        sand_gold: "#c9af86", terracotta: "#a8614d"
    })

    onMaterialChanged: requestPaint()
    onInsetChanged: requestPaint()
    onCanvasSizeChanged: requestPaint()
    onVisibleChanged: if (visible) requestPaint()

    function shade(amount) {
        if (amount < 0)
            return Qt.rgba(material.r * (1 + amount), material.g * (1 + amount),
                           material.b * (1 + amount), 1)
        return Qt.rgba(material.r + (1 - material.r) * amount,
                       material.g + (1 - material.g) * amount,
                       material.b + (1 - material.b) * amount, 1)
    }

    onPaint: {
        const ctx = getContext("2d")
        ctx.clearRect(0, 0, width, height)
        if (width <= 2 * inset || height <= 2 * inset)
            return

        const outer = [[0, 0], [width, 0], [width, height], [0, height]]
        const inner = [[inset, inset], [width - inset, inset],
                       [width - inset, height - inset], [inset, height - inset]]
        const normals = [[0, inset], [-inset, 0], [0, -inset], [inset, 0]]
        const light = [0.13, -0.05, -0.20, 0.04]
        for (let side = 0; side < outer.length; ++side) {
            const next = (side + 1) % outer.length
            const [x, y] = outer[side]
            const [dx, dy] = normals[side]
            const tone = light[side]
            const gradient = ctx.createLinearGradient(x, y, x + dx, y + dy)
            gradient.addColorStop(0, shade(tone - 0.10))
            gradient.addColorStop(0.20, shade(tone + 0.10))
            gradient.addColorStop(0.64, shade(tone))
            gradient.addColorStop(1, shade(tone - 0.29))
            ctx.beginPath()
            ctx.moveTo(x, y)
            ctx.lineTo(outer[next][0], outer[next][1])
            ctx.lineTo(inner[next][0], inner[next][1])
            ctx.lineTo(inner[side][0], inner[side][1])
            ctx.closePath()
            ctx.fillStyle = gradient
            ctx.fill()
        }

        ctx.beginPath()
        for (let corner = 0; corner < outer.length; ++corner) {
            ctx.moveTo(outer[corner][0], outer[corner][1])
            ctx.lineTo(inner[corner][0], inner[corner][1])
        }
        ctx.strokeStyle = Qt.rgba(0, 0, 0, 0.24)
        ctx.lineWidth = 0.5
        ctx.stroke()

        ctx.strokeStyle = Qt.rgba(0, 0, 0, 0.45)
        ctx.lineWidth = 1
        ctx.strokeRect(inset - 0.5, inset - 0.5, width - 2 * inset + 1, height - 2 * inset + 1)
    }
}
