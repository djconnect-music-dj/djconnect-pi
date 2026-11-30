import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

ColumnLayout {
    id: details
    objectName: "musicOriginDetails"
    required property var origin
    required property var translate
    Layout.fillWidth: true
    spacing: 4

    component DetailText: Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: BrandTheme.colors.text
        font.pixelSize: 20
    }

    DetailText {
        text: details.translate("music_origin_label")
        color: BrandTheme.colors.muted
        font.pixelSize: 16
    }
    DetailText {
        text: details.origin.subject_title || ""
        font.bold: true
    }
    DetailText {
        text: details.origin.subject_artist || ""
        color: BrandTheme.colors.muted
    }
    DetailText {
        objectName: "musicOriginRelation"
        text: {
            if (!details.origin.relation_key) return ""
            const certainty = details.origin.uncertainty
            const prefix = certainty === "stated" ? "" : details.translate("music_origin_" + certainty) + " "
            return prefix + details.translate(details.origin.relation_key)
        }
    }
    DetailText {
        text: [details.origin.target_title, details.origin.target_artist].filter(value => !!value).join(" · ")
        font.bold: true
    }
}
