import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassButton {
    id: action
    required property string status
    property color statusColor: BrandTheme.colors.muted
    Accessible.description: status
    tertiary: true
    Layout.fillWidth: true
    implicitHeight: Math.max(48, contentItem.implicitHeight)
    padding: 0

    contentItem: RowLayout {
        spacing: 12
        Text {
            objectName: "connectionAboutStatus"
            text: action.status
            textFormat: Text.PlainText
            font.pixelSize: 22
            color: action.statusColor
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            wrapMode: Text.Wrap
            Accessible.ignored: true
        }
        FeatureIcon {
            objectName: "connectionAboutGlyph"
            iconName: "info"
            iconColor: BrandTheme.colors.text
            Layout.preferredWidth: 28
            Layout.preferredHeight: 28
            Accessible.ignored: true
        }
    }
}
