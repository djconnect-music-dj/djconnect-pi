import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

RowLayout {
    id: row
    objectName: "connectionAiBackendStatus"
    property string heading: ""
    property string message: ""
    required property string status
    required property string costsLabel
    readonly property bool needsAttention: status === "billing" || status === "configuration_required"
        || status === "unavailable"
    signal costsRequested()
    visible: heading.length > 0
    Layout.fillWidth: true
    spacing: 10

    Rectangle {
        readonly property color tint: row.needsAttention ? BrandTheme.colors.warning : BrandTheme.colors.text
        Layout.preferredWidth: 28
        Layout.preferredHeight: 28
        radius: width / 2
        color: Qt.rgba(tint.r, tint.g, tint.b, 0.12)
        Accessible.ignored: true
        FeatureIcon {
            objectName: "connectionAiBackendIcon"
            anchors.centerIn: parent
            width: 20; height: 20
            iconName: row.needsAttention ? "warning" : "sparkles"
            iconColor: parent.tint
            Accessible.ignored: true
        }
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
