import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

Button {
    id: action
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
    implicitHeight: Math.max(50, label.implicitHeight + topPadding + bottomPadding)
    Accessible.name: text
    background: GlassSurface {
        radius: 14
        interactive: true
        destructive: action.destructive
        pressed: action.down
        focused: action.visualFocus
        opacity: action.enabled ? 1 : 0.6
    }
    contentItem: RowLayout {
        spacing: 10
        FeatureIcon {
            iconName: action.iconName
            iconColor: action.foreground
            Layout.preferredWidth: 24
            Layout.preferredHeight: 24
            Accessible.ignored: true
        }
        Text {
            id: label
            text: action.text
            textFormat: Text.PlainText
            color: action.foreground
            font.pixelSize: 19
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Accessible.ignored: true
        }
        FeatureIcon {
            visible: !action.busy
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
