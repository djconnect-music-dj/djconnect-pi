import QtQuick
import QtQuick.Shapes

// The anchor arrives in the popout's own coordinates. Clamp around the rounded corners.
Shape {
    id: pointer
    property string edge: ""
    property real anchorX: 0
    property real anchorY: 0
    property color fillColor: "transparent"
    property color strokeColor: "transparent"
    readonly property bool sideEdge: edge === "right" || edge === "left"
    visible: !!parent && edge.length > 0
    width: 26
    height: 26
    x: parent ? (sideEdge ? (edge === "right" ? parent.width - width / 2 : -width / 2)
        : Math.max(34, Math.min(anchorX, parent.width - 34)) - width / 2) : 0
    y: parent ? (sideEdge ? Math.max(34, Math.min(anchorY, parent.height - 34)) - height / 2
        : (edge === "bottom" ? parent.height - height / 2 : -height / 2)) : 0
    rotation: edge === "right" ? 90 : edge === "left" ? 270 : edge === "bottom" ? 180 : 0
    ShapePath {
        fillColor: pointer.fillColor
        strokeColor: pointer.strokeColor
        strokeWidth: 1
        startX: 1
        startY: 13
        PathQuad { x: 13; y: 1; controlX: 11; controlY: 1 }
        PathQuad { x: 25; y: 13; controlX: 15; controlY: 1 }
    }
}
