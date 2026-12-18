import QtQuick
import "DJSessionMenuDrawing.js" as MenuDrawing

// Same repository-owned DJPersonaMark geometry as the iOS menu symbol.
// Source: djconnect-app e106a467, DJPersonaAvatarView.swift, 100-unit canvas.
Canvas {
    id: symbol
    property color iconColor: "white"
    property var gradientColors: []
    implicitWidth: 32
    implicitHeight: 32
    onIconColorChanged: requestPaint()
    onGradientColorsChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onPaint: MenuDrawing.draw(getContext("2d"), width, height, iconColor, gradientColors)
}
