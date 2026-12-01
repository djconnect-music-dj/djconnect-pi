import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

RowLayout {
    required property string label
    property string iconName: "sparkles"
    spacing: 8
    Layout.fillWidth: true
    FeatureIcon {
        visible: !!parent.iconName
        iconName: parent.iconName
        Layout.preferredWidth: 20
        Layout.preferredHeight: 20
        Accessible.ignored: true
    }
    Text {
        objectName: "sessionContributionTitle"
        text: parent.label
        textFormat: Text.PlainText
        color: BrandTheme.colors.text
        font.pixelSize: 18
        font.bold: true
        wrapMode: Text.WordWrap
        Layout.fillWidth: true
        Accessible.role: Accessible.Heading
    }
}
