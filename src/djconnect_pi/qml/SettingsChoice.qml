import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

BrandComboBox {
    id: choice
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    property var formatOption: null
    font.pixelSize: 19
    Accessible.description: displayText
    delegate: ItemDelegate {
        id: option
        required property int index
        objectName: "settingsChoiceOption"
        width: choice.width
        implicitHeight: Math.max(48, optionText.implicitHeight + 20)
        text: choice.formatOption ? choice.formatOption(choice.textAt(index)) : choice.textAt(index)
        highlighted: choice.highlightedIndex === index
        contentItem: Text {
            id: optionText
            text: option.text
            color: BrandTheme.colors.text
            font.pixelSize: choice.font.pixelSize
            verticalAlignment: Text.AlignVCenter
            wrapMode: Text.Wrap
        }
    }
}
