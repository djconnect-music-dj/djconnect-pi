import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

RowLayout {
    id: row
    objectName: "connectionAiBackendStatus"
    property string heading: ""
    property string message: ""
    visible: heading.length > 0
    Layout.fillWidth: true
    spacing: 10

    FeatureIcon {
        iconName: "sparkles"
        Layout.preferredWidth: 24
        Layout.preferredHeight: 24
        Layout.alignment: Qt.AlignTop
        Accessible.ignored: true
    }
    ColumnLayout {
        Layout.fillWidth: true
        spacing: 4
        Text {
            text: row.heading
            textFormat: Text.PlainText
            color: BrandTheme.colors.text
            font.pixelSize: 18
            font.bold: true
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
        Text {
            objectName: "connectionAiBackendMessage"
            text: row.message
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted
            font.pixelSize: 18
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
    }
}
