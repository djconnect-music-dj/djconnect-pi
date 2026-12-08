import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

FeatureIcon {
    required property string label
    iconName: "sparkles"
    iconColor: BrandTheme.colors.actionAccent
    Layout.alignment: Qt.AlignTop
    Layout.preferredWidth: 18
    Layout.preferredHeight: 18
    Layout.topMargin: 3
    Accessible.role: Accessible.Graphic
    Accessible.name: label
    ToolTip.text: label
    ToolTip.visible: provenanceHover.hovered
    ToolTip.delay: 500
    HoverHandler { id: provenanceHover }
}
