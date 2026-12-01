import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

ColumnLayout {
    id: frame
    required property var photo
    required property string namePrefix
    required property string detailsLabel
    signal detailsRequested()
    property bool compact: false
    property bool lowMemory: false
    visible: !!photo.source && eventPhoto.status === Image.Ready
    Layout.fillWidth: true
    spacing: 4

    function restoreFocus() { if (visible) photoButton.forceActiveFocus(Qt.PopupFocusReason) }

    AbstractButton {
        id: photoButton
        objectName: frame.namePrefix + "OpenPhoto"
        Layout.fillWidth: true
        Layout.maximumWidth: frame.photo.width || 0
        Layout.preferredHeight: Math.min(frame.compact ? 240 : 360,
            width * (frame.photo.height || 1) / (frame.photo.width || 1))
        focusPolicy: Qt.StrongFocus
        Accessible.name: [frame.detailsLabel, frame.photo.alt || ""].filter(value => !!value).join(". ")
        onClicked: frame.detailsRequested()
        contentItem: Image {
            id: eventPhoto
            objectName: frame.namePrefix + "Photo"
            source: frame.photo.source || ""
            cache: false
            asynchronous: true
            fillMode: Image.PreserveAspectFit
            sourceSize: frame.lowMemory ? Qt.size(720, 720) : Qt.size(0, 0)
            Accessible.ignored: true
        }
    }
    Text {
        objectName: frame.namePrefix + "PhotoCredit"
        Layout.fillWidth: true
        text: frame.photo.credit || ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.pixelSize: 15
        color: BrandTheme.colors.muted
    }
}
