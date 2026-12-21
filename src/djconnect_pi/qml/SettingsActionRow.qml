import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

Button {
    id: action
    property string fieldLabel: ""
    property string fieldDescription: ""
    required property string iconName
    property bool destructive: false
    property bool caution: false
    property bool busy: false
    readonly property color foreground: !enabled ? BrandTheme.colors.disabledText
        : destructive ? BrandTheme.colors.actionDanger
        : caution ? BrandTheme.colors.warning : BrandTheme.colors.text

    Layout.fillWidth: true
    Layout.minimumWidth: 0
    padding: 10
    topPadding: fieldLabel ? 3 : 10
    bottomPadding: topPadding
    implicitHeight: Math.max(50, contentItem.implicitHeight + topPadding + bottomPadding)
    Accessible.name: fieldLabel ? fieldLabel + ", " + text : text
    background: Item {
        GlassSurface {
            objectName: "settingsActionSurface"
            readonly property bool inField: action.fieldLabel.length > 0
            width: inField ? Math.min(label.width, Math.max(44, label.paintedWidth + label.leftPadding + label.rightPadding)) : parent.width
            height: inField ? label.height : parent.height
            x: inField ? action.leftPadding + label.x + label.width - width : 0
            y: inField ? action.topPadding + label.y : 0
            radius: inField ? height / 2 : 14
            interactive: true
            destructive: action.destructive
            pressed: action.down
            focused: action.visualFocus
            opacity: action.enabled ? 1 : 0.6
        }
    }
    contentItem: RowLayout {
        spacing: 10
        ColumnLayout {
            visible: action.fieldLabel.length > 0
            spacing: 4
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Text {
                text: action.fieldLabel
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: 19
                font.weight: Font.DemiBold
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                wrapMode: Text.Wrap
                Accessible.ignored: true
            }
            Text {
                visible: text.length > 0
                text: action.fieldDescription
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 17
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                wrapMode: Text.Wrap
            }
        }
        FeatureIcon {
            visible: !action.fieldLabel
            iconName: action.iconName
            iconColor: action.foreground
            Layout.preferredWidth: 24
            Layout.preferredHeight: 24
            Accessible.ignored: true
        }
        Text {
            id: label
            verticalAlignment: Text.AlignVCenter
            leftPadding: action.fieldLabel ? 16 : 0
            rightPadding: leftPadding
            topPadding: action.fieldLabel ? 6 : 0
            bottomPadding: topPadding
            Layout.minimumHeight: action.fieldLabel ? 44 : 0
            horizontalAlignment: action.fieldLabel ? Text.AlignRight : Text.AlignLeft
            text: action.text
            textFormat: Text.PlainText
            color: action.foreground
            font.pixelSize: 19
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
            Layout.fillWidth: true
            // Reserve room for the action when the description is much longer.
            Layout.minimumWidth: action.fieldLabel ? Math.min(Math.ceil(implicitWidth), Math.floor(action.availableWidth / 2)) : 0
            Accessible.ignored: true
        }
        FeatureIcon {
            visible: !action.busy && !action.fieldLabel
            iconName: "chevron_right"
            iconColor: action.enabled ? BrandTheme.colors.muted : BrandTheme.colors.disabledText
            Layout.preferredWidth: 19
            Layout.preferredHeight: 19
            Accessible.ignored: true
        }
        BrandBusyIndicator {
            visible: action.busy
            running: action.busy
            Layout.preferredWidth: 19
            Layout.preferredHeight: 19
            Accessible.ignored: true
        }
    }
}
