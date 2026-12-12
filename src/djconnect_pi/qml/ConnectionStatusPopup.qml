import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: popup
    component Heading: Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.Wrap
        color: BrandTheme.colors.text
        font.bold: true
        font.pixelSize: 24
        Accessible.role: Accessible.Heading
        Accessible.name: text
    }
    component StopDemoAction: GlassButton {
        iconName: "stop"
        tint: BrandTheme.colors.danger
        primary: true
        Layout.fillWidth: true
    }
    required property Item sourceControl
    parent: sourceControl
    width: Overlay.overlay ? Math.max(0, Math.min(420, Overlay.overlay.width - 32)) : 0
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
