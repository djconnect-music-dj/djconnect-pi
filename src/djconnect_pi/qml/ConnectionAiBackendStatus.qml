import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

RowLayout {
    id: row
    objectName: "connectionAiBackendStatus"
    property string heading: ""
    property string message: ""
    required property string costsLabel
    signal costsRequested()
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
        Accessible.role: Accessible.StaticText
        Accessible.name: [row.heading, row.message].filter(Boolean).join(" · ")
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
    GlassButton {
        objectName: "connectionAiCostsLink"
        iconName: "info"
        tertiary: true
        Layout.preferredWidth: 48
        Layout.preferredHeight: 48
        Accessible.name: row.costsLabel
        onClicked: row.costsRequested()
    }
}
