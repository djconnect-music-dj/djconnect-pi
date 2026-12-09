import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

ColumnLayout {
    id: row
    required property string title
    property string caption: ""
    property string additionalCaption: ""
    property bool stacked: false
    default property alias controls: accessories.data
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    spacing: 4

    GridLayout {
        id: line
        columns: row.stacked || row.width < 310 ? 1 : 2
        Layout.fillWidth: true
        rowSpacing: 4
        columnSpacing: 12
        Text {
            text: row.title
            textFormat: Text.PlainText
            color: BrandTheme.colors.text
            font.pixelSize: 19
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.alignment: Qt.AlignVCenter
            // The input itself has the same localized Accessible.name.
            Accessible.ignored: true
        }
        RowLayout {
            id: accessories
            spacing: 8
            Layout.minimumWidth: 0
            Layout.fillWidth: line.columns === 1
            Layout.preferredWidth: line.columns === 1 ? -1 : 216
            Layout.maximumWidth: line.columns === 1 ? Number.POSITIVE_INFINITY : 216
            Layout.alignment: Qt.AlignRight | Qt.AlignVCenter
            Item {
                visible: line.columns > 1
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 0
            }
        }
    }
    Repeater {
        model: [row.caption, row.additionalCaption]
        Text {
            required property string modelData
            visible: modelData.length > 0
            text: modelData
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted
            font.pixelSize: 17
            wrapMode: Text.Wrap
            Layout.fillWidth: true
            Layout.minimumWidth: 0
        }
    }
}
