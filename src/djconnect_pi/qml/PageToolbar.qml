import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

// iPad-style separated action capsules and large title; compact keeps one row.
Control {
    id: bar
    objectName: "pageToolbar"
    z: 2
    property string title: ""
    property bool showConnection: false
    property bool showLeading: true
    property bool leadingGlass: true
    property string connectionLabel: ""
    property string connectionText: ""
    property string connectionDetail: ""
    property string connectionIcon: "globe"
    property color connectionIconColor: BrandTheme.colors.text
    property string aboutLabel: ""
    property string aiCostsLabel: ""
    property string aiBackendTitle: ""
    property string aiBackendMessage: ""
    property string aiBackendStatus: ""
    property string stopDemoLabel: ""
    property string pairAgainLabel: ""
    property string connectionRetryLabel: ""
    property bool connectionRetryEnabled: true
    signal aboutRequested(Item opener)
    signal aiCostsRequested(Item opener)
    signal stopDemoRequested()
    signal pairAgainRequested()
    signal connectionRetryRequested()
    onVisibleChanged: if (!visible) connectionInfo.close()
    property bool compact: width < 900
    default property alias actions: trailingRow.data
    property alias leading: leadingRow.data
    implicitHeight: compact ? 58 : 118
    Layout.fillWidth: true
    Layout.preferredHeight: implicitHeight
    property ConnectionStatusPopup connectionInfo: ConnectionStatusPopup {
        sourceControl: connectionButton
        contentItem: ColumnLayout {
            ConnectionStatusPopup.Heading {
                objectName: "pageToolbarConnectionHeading"
                text: bar.connectionLabel
            }
            ConnectionAboutAction {
                objectName: "pageToolbarConnectionAbout"
                visible: bar.aboutLabel.length > 0
                text: bar.aboutLabel
                status: bar.connectionText
                onClicked: {
                    connectionInfo.close()
                    bar.aboutRequested(connectionButton)
                }
            }
            Text {
                visible: !bar.aboutLabel.length
                text: bar.connectionText
                textFormat: Text.PlainText
                font.pixelSize: 22
                color: BrandTheme.colors.muted
                Layout.fillWidth: true
                wrapMode: Text.Wrap
            }
            Text {
                objectName: "pageToolbarConnectionDetail"
                visible: text.length > 0
                text: bar.connectionDetail
                textFormat: Text.PlainText
                font.pixelSize: 18
                color: BrandTheme.colors.muted
                Layout.fillWidth: true
                wrapMode: Text.Wrap
            }
            ConnectionAiBackendStatus {
                status: bar.aiBackendStatus
                costsLabel: bar.aiCostsLabel
                onCostsRequested: {
                    connectionInfo.close()
                    bar.aiCostsRequested(connectionButton)
                }
                heading: bar.aiBackendTitle
                message: bar.aiBackendMessage
            }
            GlassButton {
                objectName: "pageToolbarRetryConnection"
                visible: bar.connectionRetryLabel.length > 0
                enabled: bar.connectionRetryEnabled
                text: bar.connectionRetryLabel
                iconName: "refresh"
                Layout.fillWidth: true
                onClicked: {
                    connectionInfo.close()
                    bar.connectionRetryRequested()
                }
            }
            GlassButton {
                objectName: "pageToolbarPairAgain"
                visible: bar.pairAgainLabel.length > 0
                text: bar.pairAgainLabel
                iconName: "globe"
                Layout.fillWidth: true
                onClicked: {
                    connectionInfo.close()
                    bar.pairAgainRequested()
                }
            }
            ConnectionStatusPopup.StopDemoAction {
                objectName: "pageToolbarStopDemo"
                visible: bar.stopDemoLabel.length > 0
                text: bar.stopDemoLabel
                onClicked: {
                    connectionInfo.close()
                    bar.stopDemoRequested()
                }
            }
        }
    }
    padding: 0
    contentItem: Item {
        RowLayout {
            id: chrome
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            height: 58; spacing: 12
            GlassSurface {
                objectName: "pageToolbarLeading"
                highOpacityChrome: true
                tertiary: !bar.leadingGlass
                visible: bar.showLeading && leadingRow.children.length > 0
                Layout.preferredWidth: leadingRow.implicitWidth + 12
                Layout.fillHeight: true; radius: height / 2
                RowLayout { id: leadingRow; anchors.centerIn: parent; spacing: 2 }
            }
            Text {
                visible: bar.compact
                text: bar.title; textFormat: Text.PlainText
                color: BrandTheme.colors.text; font.pixelSize: 34; font.bold: true
                elide: Text.ElideRight; Layout.fillWidth: true
            }
            Item { visible: !bar.compact; Layout.fillWidth: true }
            GlassSurface {
                objectName: "pageToolbarTrailing"
                highOpacityChrome: true
                visible: bar.showConnection || trailingRow.children.length > 0
                Layout.preferredWidth: trailingGroup.implicitWidth + 12
                Layout.fillHeight: true; radius: height / 2
                RowLayout {
                    id: trailingGroup; anchors.centerIn: parent; spacing: 2
                    GlassButton {
                        id: connectionButton
                        objectName: "pageToolbarConnection"
                        visible: bar.showConnection
                        iconName: bar.connectionIcon
                        foregroundColor: bar.connectionIconColor
                        tertiary: true; implicitWidth: 52
                        Accessible.name: bar.connectionLabel
                        Accessible.description: bar.connectionText
                        onClicked: connectionInfo.open()
                    }
                    RowLayout { id: trailingRow; spacing: 2 }
                }
            }
        }
        Text {
            objectName: "pageToolbarLargeTitle"
            visible: !bar.compact
            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
            height: 48; text: bar.title; textFormat: Text.PlainText
            color: BrandTheme.colors.text; font.pixelSize: 40; font.bold: true
            elide: Text.ElideRight
        }
    }
}
