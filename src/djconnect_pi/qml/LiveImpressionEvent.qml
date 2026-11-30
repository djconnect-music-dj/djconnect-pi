import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

ColumnLayout {
    id: event
    required property var impression
    required property var translate
    Layout.fillWidth: true
    spacing: 4

    Text {
        text: event.translate("live_impression_title")
        textFormat: Text.PlainText
        font.bold: true
        font.pixelSize: 16
        color: BrandTheme.colors.muted
        Layout.fillWidth: true
        wrapMode: Text.Wrap
    }
    Text {
        objectName: "liveImpressionEventLine"
        text: [event.impression.artist, event.impression.venue, event.impression.city, event.impression.date]
            .filter(value => !!value).join(" · ")
        textFormat: Text.PlainText
        font.pixelSize: 20
        color: BrandTheme.colors.text
        Layout.fillWidth: true
        wrapMode: Text.Wrap
    }
}
