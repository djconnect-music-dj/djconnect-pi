import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: viewer
    objectName: "liveImpressionPhotoViewer"
    required property var translate
    property bool lowMemory: false
    signal inputActivity()
    property Item opener: null
    property string openedIdentity: ""
    readonly property var photo: opener && opener.visible ? opener.photo : ({})
    readonly property string identity: photo.source
        ? JSON.stringify([photo.session_id, photo.target_id, photo.photo_id, photo.revision]) : ""
    readonly property bool holdsRequestedResult: opened && !!opener && opener.namePrefix === "requestedLiveImpression"
    readonly property bool entitled: identity.length > 0 && identity === openedIdentity
    readonly property real nativeWidth: {
        const width = photo.width || 0
        return lowMemory ? width * Math.min(1, 720 / Math.max(1, width, photo.height || 0)) : width
    }
    readonly property real baseWidth: Math.max(0, Math.min(800, photoScroll.availableWidth, nativeWidth))
    readonly property real maximumZoom: baseWidth > 0 ? Math.min(4, nativeWidth / baseWidth) : 1
    property real zoom: 1
    readonly property real imageWidth: baseWidth * zoom
    onMaximumZoomChanged: if (zoom > maximumZoom) zoom = maximumZoom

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
        zoom = 1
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
                objectName: "liveImpressionPhotoZoomOut"
                visible: viewer.entitled && viewer.maximumZoom > 1
                enabled: viewer.zoom > 1
                Layout.preferredWidth: 48
                text: "−"
                Accessible.name: viewer.translate("live_impression_photo_zoom_out")
                onClicked: viewer.zoom = Math.max(1, viewer.zoom - 0.5)
            }
            GlassButton {
                objectName: "liveImpressionPhotoZoomIn"
                visible: viewer.entitled && viewer.maximumZoom > 1
                enabled: viewer.zoom < viewer.maximumZoom
                Layout.preferredWidth: 48
                text: "+"
                Accessible.name: viewer.translate("live_impression_photo_zoom_in")
                onClicked: viewer.zoom = Math.min(viewer.maximumZoom, viewer.zoom + 0.5)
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
            contentWidth: Math.max(availableWidth, viewer.imageWidth)
            clip: true
            TapHandler {
                onPressedChanged: if (pressed) viewer.inputActivity()
            }
            Connections {
                target: photoScroll.contentItem
                function onDraggingChanged() {
                    if (target.dragging) viewer.inputActivity()
                }
                function onContentXChanged() {
                    if (target.dragging) viewer.inputActivity()
                }
                function onContentYChanged() {
                    if (target.dragging) viewer.inputActivity()
                }
            }
            ColumnLayout {
                width: photoScroll.contentWidth
                spacing: 10
                Image {
                    objectName: "liveImpressionDetailPhoto"
                    source: viewer.entitled ? viewer.photo.source : ""
                    cache: false
                    asynchronous: true
                    fillMode: Image.PreserveAspectFit
                    sourceSize: viewer.lowMemory ? Qt.size(720, 720) : Qt.size(0, 0)
                    Layout.preferredWidth: viewer.imageWidth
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
                GlassButton {
                    objectName: "liveImpressionPhotoSource"
                    visible: viewer.entitled && !!viewer.photo.source_url
                    text: viewer.photo.credit || viewer.translate("live_impression_photo_source")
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
