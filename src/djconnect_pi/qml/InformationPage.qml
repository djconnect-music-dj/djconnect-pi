import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

Item {
    id: page
    property real navigationBottomInset: 112
    property real detailSideInset: 0
    property var backend
    property bool privacy: false
    property bool feedback: false
    property bool feedbackOpenFailed: false
    property string fontLicense: ""
    signal back()
    signal inputActivity()
    function tr(key) { backend.translationVersion; return backend.t(key) }

    function updateFeedbackPrompt() {
        if (visible && feedback) feedbackPrompt.open()
        else feedbackPrompt.close()
    }

    GlassPopup {
        id: feedbackPrompt
        objectName: "feedbackPrompt"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(page.width - 40, 620)
        padding: 22
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        onAboutToShow: page.feedbackOpenFailed = false
        onClosed: if (page.visible && page.feedback) page.back()
        background: GlassSurface { elevated: true }
        contentItem: ColumnLayout {
            spacing: 16
            AppBanner { detailText: page.tr("tagline") }
            Text {
                text: page.tr("feedback_share")
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: 24
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            Text {
                text: page.tr("feedback_help")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 22
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GlassButton {
                objectName: "feedbackOpenIssue"
                primary: true
                text: page.tr("feedback_open")
                iconName: "external_link"
                Layout.fillWidth: true
                onClicked: {
                    page.feedbackOpenFailed = !page.backend.openFeedbackIssue()
                    if (!page.feedbackOpenFailed) feedbackPrompt.close()
                }
            }
            Text { objectName: "feedbackOpenError"; visible: page.feedbackOpenFailed; text: page.tr("feedback_unavailable"); textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 22; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            GlassButton {
                objectName: "feedbackNotNow"
                tertiary: true
                text: page.tr("feedback_not_now")
                Layout.fillWidth: true
                onClicked: feedbackPrompt.close()
            }
        }
    }

    component SelectableNotice: TextEdit {
        id: notice
        Layout.fillWidth: true
        textFormat: TextEdit.PlainText
        color: BrandTheme.colors.text
        font.pixelSize: 22
        wrapMode: TextEdit.Wrap
        readOnly: true
        selectByMouse: true
        selectByKeyboard: true

        TapHandler {
            onLongPressed: {
                noticeCopyMenu.notice = notice
                noticeCopyMenu.popup(notice, point.position)
            }
        }
    }

    Menu {
        id: noticeCopyMenu
        objectName: "informationNoticeCopyMenu"
        property TextEdit notice: null
        onClosed: notice = null
        MenuItem {
            objectName: "informationCopyNotice"
            text: page.tr("copy_notice")
            onTriggered: {
                const source = noticeCopyMenu.notice
                if (!source || !source.visible) return
                source.selectAll()
                source.copy()
                source.deselect()
            }
        }
    }

    ColumnLayout {
        visible: !page.feedback
        anchors.fill: parent
        anchors.margins: 24
        anchors.leftMargin: page.detailSideInset + anchors.margins
        anchors.rightMargin: anchors.leftMargin
        anchors.bottomMargin: page.navigationBottomInset + 18
        spacing: 20
        PageToolbar {
            title: page.tr(page.privacy ? "privacy" : "legal")
            leading: [ GlassButton { objectName: "informationBack"; iconName: "back"; tertiary: true; implicitWidth: 52; Accessible.name: page.tr("more"); onClicked: page.back() } ]
        }
        PageScrollView {
            id: scroll
            bottomOverlay: parent.anchors.bottomMargin
            objectName: "informationScroll"
            Layout.fillWidth: true; Layout.fillHeight: true
            contentWidth: availableWidth; clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            TapHandler {
                onPressedChanged: if (pressed) page.inputActivity()
            }
            Connections {
                target: scroll.insetBounds.viewport
                function onDraggingChanged() {
                    if (target.dragging) page.inputActivity()
                }
                function onContentYChanged() {
                    if (target.dragging) page.inputActivity()
                }
            }
            ColumnLayout {
                width: scroll.availableWidth
                spacing: 20
                AppBanner { detailText: page.tr("tagline") }
                GlassCard {
                    visible: page.privacy && !page.feedback
                    Layout.fillWidth: true
                    Text { text: page.tr("privacy"); textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: 20; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                    Repeater {
                        model: ["privacy_data_body", "privacy_tokens_body", "privacy_profile_body",
                                "privacy_ai_body", "privacy_choices_body", "privacy_diagnostics_body"]
                        SelectableNotice {
                            required property string modelData
                            objectName: modelData
                            text: page.tr(modelData)
                        }
                    }
                    GlassButton {
                        objectName: "privacyOpenStatement"
                        text: page.tr("privacy_full_statement")
                        iconName: "globe"
                        Layout.fillWidth: true
                        onClicked: page.backend.openPrivacyStatement()
                    }
                }
                GlassCard {
                    visible: !page.privacy && !page.feedback
                    Layout.fillWidth: true
                    Text { text: page.tr("legal"); textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: 20; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                    SelectableNotice { objectName: "legalIndependenceNotice"; text: page.tr("legal_independence") }
                    SelectableNotice { objectName: "legalTrademarksNotice"; text: page.tr("legal_trademarks") }
                }
                GlassCard {
                    visible: !page.privacy && !page.feedback
                    Layout.fillWidth: true
                    Text { text: page.tr("legal_oss"); textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: 26; font.bold: true; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                    SelectableNotice { objectName: "legalOssNotice"; text: page.tr("legal_oss_body") }
                    GlassButton { text: page.tr("legal_license"); onClicked: Qt.openUrlExternally("https://github.com/djconnect-music-dj/djconnect-pi/blob/main/LICENSE") }
                    GlassButton {
                        id: fontLicenseDisclosure
                        objectName: "legalFontLicenseDisclosure"
                        text: page.tr("legal_inter_license")
                        checkable: true
                        iconName: checked ? "arrow_down" : "chevron_right"
                        textAlignment: Text.AlignLeft
                        wrapText: true
                        Layout.fillWidth: true
                        onClicked: if (checked && !page.fontLicense) page.fontLicense = page.backend.bundledFontLicense()
                    }
                    SelectableNotice {
                        objectName: "legalFontLicenseText"
                        visible: fontLicenseDisclosure.checked
                        text: visible ? (page.fontLicense || page.tr("legal_license_unavailable")) : ""
                        font.pixelSize: 17
                    }
                }
            }
        }
    }
    onVisibleChanged: {
        feedbackOpenFailed = false
        fontLicenseDisclosure.checked = false
        if (visible) scroll.insetBounds.rewind()
        else noticeCopyMenu.close()
        Qt.callLater(updateFeedbackPrompt)
    }
    onPrivacyChanged: noticeCopyMenu.close()
    onFeedbackChanged: {
        noticeCopyMenu.close()
        feedbackOpenFailed = false
        scroll.insetBounds.rewind()
        Qt.callLater(updateFeedbackPrompt)
    }
}
