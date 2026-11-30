import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: viewer
    objectName: "liveImpressionPhotoViewer"
    required property var translate
    property bool lowMemory: false
    property Item opener: null
    property string openedIdentity: ""
    readonly property var photo: opener && opener.visible ? opener.photo : ({})
    readonly property string identity: photo.source
        ? JSON.stringify([photo.session_id, photo.target_id, photo.photo_id, photo.revision]) : ""
    readonly property bool holdsRequestedResult: opened && !!opener && opener.namePrefix === "requestedLiveImpression"
    readonly property bool entitled: identity.length > 0 && identity === openedIdentity

    x: parent ? (parent.width - width) / 2 : 0
    y: parent ? (parent.height - height) / 2 : 0
    width: parent ? Math.min(980, parent.width - 32) : 0
    height: parent ? Math.min(parent.height - 32, contentItem.implicitHeight + 2 * padding) : 0
    padding: 16
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    background: GlassSurface { elevated: true }

    function openFrom(item) {
        if (!item || !item.visible || !item.photo.source) return
        opener = item
        openedIdentity = identity
        if (entitled) open()
    }

    onEntitledChanged: {
        if (visible && !entitled) Qt.callLater(function() {
            if (viewer.visible && !viewer.entitled) viewer.close()
        })
    }
    onOpened: closeButton.forceActiveFocus(Qt.PopupFocusReason)
    onClosed: {
        if (opener && opener.visible) opener.restoreFocus()
        openedIdentity = ""
        opener = null
    }

    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: viewer.translate("live_impression_title")
                textFormat: Text.PlainText
                font.bold: true
                font.pixelSize: 24
                color: BrandTheme.colors.text
                Accessible.role: Accessible.Heading
            }
            GlassButton {
                id: closeButton
                objectName: "closeLiveImpressionPhotoViewer"
                iconName: "close"
                Accessible.name: viewer.translate("close")
                onClicked: viewer.close()
            }
        }
        ScrollView {
            id: photoScroll
            Layout.fillWidth: true
            Layout.preferredHeight: contentHeight
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            ColumnLayout {
                width: photoScroll.availableWidth
                spacing: 10
                Image {
                    objectName: "liveImpressionDetailPhoto"
                    source: viewer.entitled ? viewer.photo.source : ""
                    cache: false
                    asynchronous: true
                    fillMode: Image.PreserveAspectFit
                    sourceSize: viewer.lowMemory ? Qt.size(720, 720) : Qt.size(0, 0)
                    Layout.preferredWidth: Math.min(parent.width, viewer.photo.width || 0)
                    Layout.preferredHeight: width * (viewer.photo.height || 1) / (viewer.photo.width || 1)
                    Layout.alignment: Qt.AlignHCenter
                    Accessible.name: viewer.photo.alt || ""
                }
                Text {
                    objectName: "liveImpressionPhotoCaption"
                    text: viewer.entitled ? (viewer.photo.caption || "") : ""
                    visible: !!text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.pixelSize: 19
                    color: BrandTheme.colors.text
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "liveImpressionPhotoMaker"
                    text: viewer.entitled ? (viewer.photo.credit || "") : ""
                    visible: !!text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.pixelSize: 16
                    color: BrandTheme.colors.muted
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "liveImpressionPhotoSource"
                    visible: viewer.entitled && !!viewer.photo.source_url
                    text: viewer.translate("live_impression_photo_source")
                    wrapText: true
                    tertiary: true
                    Layout.fillWidth: true
                    onClicked: if (viewer.entitled) Qt.openUrlExternally(viewer.photo.source_url)
                }
                GlassButton {
                    objectName: "liveImpressionPhotoLicense"
                    visible: viewer.entitled && !!viewer.photo.license_url
                    text: viewer.photo.license || viewer.translate("live_impression_photo_license")
                    wrapText: true
                    tertiary: true
                    Layout.fillWidth: true
                    onClicked: if (viewer.entitled) Qt.openUrlExternally(viewer.photo.license_url)
                }
            }
        }
    }
}
