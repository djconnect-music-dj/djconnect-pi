import QtQuick
import QtQuick.Controls
import "BrandTheme.js" as BrandTheme

MenuItem {
    id: action
    Accessible.name: text
    font.pixelSize: 20
    font.weight: Font.DemiBold
    implicitHeight: Math.max(54, contentItem.implicitHeight + topPadding + bottomPadding)
    leftPadding: 16
    rightPadding: 16
    topPadding: 10
    bottomPadding: 10

    contentItem: Text {
        text: action.text
        font: action.font
        textFormat: Text.PlainText
        color: action.enabled ? BrandTheme.colors.text : BrandTheme.colors.muted
        verticalAlignment: Text.AlignVCenter
        wrapMode: Text.Wrap
        Accessible.ignored: true
    }

    background: GlassSurface {
        interactive: true
        tertiary: !action.highlighted && !action.down
        pressed: action.down
        focused: action.visualFocus
        radius: 12
    }
}
