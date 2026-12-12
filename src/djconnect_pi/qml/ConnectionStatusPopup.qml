import QtQuick
import QtQuick.Controls

GlassPopup {
    id: popup
    required property Item sourceControl
    parent: sourceControl
    width: Math.min(420, Overlay.overlay.width - 32)
    x: (sourceControl.width - width) / 2
    y: sourceControl.height + 12
    margins: 16
    padding: 22
    modal: true
    dim: false
    focus: true
    background: GlassSurface {
        id: material
        elevated: true
        GlassPopoutPointer {
            objectName: "connectionStatusPointer"
            edge: "top"
            anchorX: popup.sourceControl.width / 2 - popup.x
            fillColor: material.glassEnabled ? material.surfaceFill : material.resolvedTint
            strokeColor: material.border.color
        }
    }
}
