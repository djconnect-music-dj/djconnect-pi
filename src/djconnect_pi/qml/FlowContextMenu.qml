import QtQuick
import QtQuick.Controls

// Keep the native Menu keyboard/touch model; only its overlay and styling change.
Menu {
    popupType: Popup.Item
    modal: true
    dim: false
    width: Math.min(380, (Overlay.overlay ? Overlay.overlay.width : 420) - 24)
    padding: 8
    background: GlassSurface {
        elevated: true
        popover: true
        radius: 24
    }
}
