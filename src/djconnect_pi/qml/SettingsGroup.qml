import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

Control {
    id: group
    required property string title
    property string iconName: "settings"
    property bool destructive: false
    default property alias entries: entries.data
    padding: 18
    implicitHeight: contentItem.implicitHeight + topPadding + bottomPadding
    implicitWidth: 360
    Layout.fillWidth: true
    Layout.alignment: Qt.AlignTop
    background: GlassSurface { destructive: group.destructive }

    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            FeatureIcon {
                iconName: group.iconName
                iconColor: group.destructive ? BrandTheme.colors.actionDanger : BrandTheme.colors.cyan
                Layout.preferredWidth: 26
                Layout.preferredHeight: 26
                Accessible.ignored: true
            }
            Text {
                text: group.title
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: 22
                font.bold: true
                wrapMode: Text.Wrap
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Accessible.role: Accessible.Heading
            }
        }
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 1
            color: BrandTheme.colors.border
        }
        ColumnLayout {
            id: entries
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 8
        }
    }
}
