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
    property bool deferContent: false
    property bool contributionConfirmation: false
    readonly property bool contributionPreview: contributionConfirmation && deletion.status === "confirm"
    anchors.centerIn: parent
    width: Math.min(parent.width - 40, 560); padding: 24; modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    onAboutToHide: panel.owner.cancelContentDelete()
    onClosed: panel.contributionConfirmation = false
    background: GlassSurface { elevated: true }
    function statusText() {
        switch (deletion.status) {
            case "confirm": return translate("session_content_delete_confirm")
            case "deleted": return translate("session_content_delete_complete")
            case "readback": return translate("session_content_delete_readback")
            case "pending": return translate("session_delete_status_pending")
            case "expired_unknown": return translate("session_delete_status_expired")
            case "unknown":
            case "uncertain": return translate("session_content_delete_uncertain")
            case "loading": return translate("loading")
            default: return translate("session_error")
        }
    }
    contentItem: Loader {
        active: !panel.deferContent || panel.visible
        sourceComponent: DeleteContents {}
    }
    component DeleteContents: ColumnLayout {
        spacing: 14
        Text {
            objectName: "sessionContentDeletePrompt"
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: BrandTheme.colors.text; font.pixelSize: panel.compact ? 20 : 24
            font.bold: panel.contributionPreview
            text: panel.contributionPreview ? panel.translate("session_contribution_delete_title") : panel.statusText()
        }
        Text {
            objectName: "sessionContentDeletePreserved"
            visible: panel.contributionPreview
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: BrandTheme.colors.muted; font.pixelSize: panel.compact ? 17 : 20
            text: panel.translate("session_contribution_delete_keeps_session")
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
            text: panel.translate("session_content_delete_action")
            // The contribution confirmation has two matching glass pills;
            // the action stays destructive through its explicit red label.
            iconName: panel.contributionPreview ? "" : "trash"
            primary: !panel.contributionPreview
            destructive: !panel.contributionPreview
            foregroundColor: BrandTheme.colors.actionDanger
            tint: BrandTheme.colors.danger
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
