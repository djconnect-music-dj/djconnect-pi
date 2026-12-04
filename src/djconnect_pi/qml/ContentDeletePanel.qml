import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: panel
    required property var owner
    required property var translate
    required property var deletion
    property bool compact: true
    anchors.centerIn: parent
    width: Math.min(parent.width - 40, 560); padding: 24; modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    onAboutToHide: panel.owner.cancelContentDelete()
    background: GlassSurface { elevated: true }
    contentItem: ColumnLayout {
        spacing: 14
        Text {
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: BrandTheme.colors.text; font.pixelSize: panel.compact ? 20 : 24
            text: {
                var status = panel.deletion.status
                if (status === "confirm") return panel.translate("session_content_delete_confirm")
                if (status === "deleted") return panel.translate("session_content_delete_complete")
                if (status === "pending") return panel.translate("session_delete_status_pending")
                if (status === "expired_unknown") return panel.translate("session_delete_status_expired")
                if (status === "unknown" || status === "uncertain") return panel.translate("session_content_delete_uncertain")
                return panel.translate(status === "loading" ? "loading" : "session_error")
            }
        }
        Text {
            visible: panel.deletion.status === "confirm"
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: BrandTheme.colors.muted; font.pixelSize: 17
            text: !visible ? "" : panel.translate("session_content_delete_" + panel.deletion.unit)
                + " · " + panel.translate("session_content_delete_expires").replace("%1",
                    new Date(panel.deletion.expires).toLocaleTimeString(Qt.locale(), Locale.ShortFormat))
                + "\n" + panel.translate("session_content_delete_scope")
                .replace("%1", panel.deletion.remove_entries)
                .replace("%2", panel.deletion.unavailable_entries)
                .replace("%3", panel.deletion.remove_messages)
                .replace("%4", panel.deletion.unavailable_messages)
                .replace("%5", panel.deletion.moments)
                .replace("%6", panel.deletion.fenced)
        }
        GlassButton {
            objectName: "sessionContentDeleteConfirm"
            Layout.fillWidth: true; visible: panel.deletion.status === "confirm"
            text: panel.translate("session_content_delete_action"); iconName: "trash"; primary: true; tint: BrandTheme.colors.danger
            enabled: !panel.owner.busy && !panel.owner.questionBusy && panel.deletion.lease > 0
            onClicked: panel.owner.confirmContentDelete(panel.deletion.lease)
        }
        GlassButton {
            Layout.fillWidth: true; visible: !!panel.deletion.status_available
            text: panel.translate("session_delete_status_action"); enabled: !panel.owner.busy && !panel.owner.questionBusy
                && !panel.deletion.status_blocked
            onClicked: panel.owner.checkContentDeleteStatus()
        }
        GlassButton {
            objectName: "sessionContentDeleteClose"
            Layout.fillWidth: true
            text: panel.translate(panel.deletion.status === "confirm" ? "cancel" : "close")
            onClicked: panel.close()
        }
    }
}
