import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

ColumnLayout {
    id: frame
    required property var photo
    required property string namePrefix
    property bool compact: false
    property bool lowMemory: false
    visible: !!photo.source && eventPhoto.status === Image.Ready
    Layout.fillWidth: true
    spacing: 4

    Image {
        id: eventPhoto
        objectName: frame.namePrefix + "Photo"
        source: frame.photo.source || ""
        cache: false
        asynchronous: true
        fillMode: Image.PreserveAspectFit
        sourceSize: frame.lowMemory ? Qt.size(720, 720) : Qt.size(0, 0)
        Layout.fillWidth: true
        Layout.maximumWidth: frame.photo.width || 0
        Layout.preferredHeight: Math.min(frame.compact ? 240 : 360,
            width * (frame.photo.height || 1) / (frame.photo.width || 1))
        Accessible.name: frame.photo.alt || ""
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
