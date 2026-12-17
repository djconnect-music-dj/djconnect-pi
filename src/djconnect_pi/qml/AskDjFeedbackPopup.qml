import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: askDjFeedbackPopup
    anchors.centerIn: Overlay.overlay
    required property var backend
    required property var translate
    property string answer: ""
    signal copyRequested(string note, string editedAnswer)
    signal issueRequested()
    signal activity()
    modal: true
    padding: 20
    property Item keyboardTarget: null
    property string originalAnswer: ""
    onAboutToShow: {
        originalAnswer = answer
        answerText.text = originalAnswer
    }
    onClosed: {
        keyboardTarget = null
        originalAnswer = ""
        feedbackNote.clear()
        answerText.clear()
    }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text {
                text: askDjFeedbackPopup.translate("ask_dj_feedback_title"); textFormat: Text.PlainText
                color: BrandTheme.colors.text; font.pixelSize: 24; font.bold: true
                wrapMode: Text.Wrap; Layout.fillWidth: true
            }
            GlassButton {
                id: restoreAnswer
                objectName: "askDjFeedbackRestoreAnswer"
                text: askDjFeedbackPopup.translate("ask_dj_feedback_restore_answer")
                tertiary: true
                Layout.preferredWidth: 48
                Layout.preferredHeight: 48
                ToolTip.text: text
                ToolTip.visible: hovered
                visible: !askDjFeedbackPopup.keyboardTarget
                enabled: !!askDjFeedbackPopup.answer && answerText.text !== askDjFeedbackPopup.originalAnswer
                onClicked: answerText.text = askDjFeedbackPopup.originalAnswer
                contentItem: Item {
                    FeatureIcon {
                        anchors.centerIn: parent
                        width: 28
                        height: 28
                        iconName: "refresh"
                        iconColor: restoreAnswer.enabled ? BrandTheme.colors.text : BrandTheme.colors.disabledText
                        strokeWidth: 2.8
                    }
                }
            }
        }
        ScrollView {
            id: answerScroll
            visible: !!askDjFeedbackPopup.answer
                && (!askDjFeedbackPopup.keyboardTarget || askDjFeedbackPopup.keyboardTarget === answerText)
            Layout.fillWidth: true
            Layout.preferredHeight: Math.max(56, Math.min(answerText.implicitHeight, askDjFeedbackPopup.keyboardTarget ? 112 : 180))
            contentWidth: availableWidth; clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: ScrollBar {
                objectName: "askDjFeedbackAnswerScrollBar"
                policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                orientation: Qt.Vertical
                interactive: true
                width: 36
                height: answerScroll.availableHeight
                minimumSize: Math.min(1, 32 / height)
                leftPadding: 13
                rightPadding: 13
                onPressedChanged: if (pressed) askDjFeedbackPopup.activity()
                onPositionChanged: if (pressed) askDjFeedbackPopup.activity()
            }
            TextArea {
                id: answerText
                objectName: "askDjFeedbackAnswer"
                width: answerScroll.availableWidth
                rightPadding: Math.max(leftPadding, answerScroll.effectiveScrollBarWidth)
                textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                selectByMouse: true
                Accessible.name: askDjFeedbackPopup.translate("ask_dj_feedback_edit_answer")
                color: BrandTheme.colors.text; font.pixelSize: 20
                background: GlassSurface { radius: 18; interactive: true; focused: answerText.activeFocus }
                TapHandler {
                    onTapped: {
                        askDjFeedbackPopup.activity()
                        askDjFeedbackPopup.keyboardTarget = answerText
                    }
                }
            }
        }
        Text {
            visible: !askDjFeedbackPopup.keyboardTarget
            text: askDjFeedbackPopup.translate("ask_dj_feedback_review"); textFormat: Text.PlainText
            color: BrandTheme.colors.muted; font.pixelSize: 18
            wrapMode: Text.Wrap; Layout.fillWidth: true
        }
        TextField {
            id: feedbackNote
            objectName: "askDjFeedbackNote"
            visible: !!askDjFeedbackPopup.answer
                && (!askDjFeedbackPopup.keyboardTarget || askDjFeedbackPopup.keyboardTarget === feedbackNote)
            placeholderText: askDjFeedbackPopup.translate("ask_dj_feedback_note_prompt")
            Accessible.name: placeholderText
            maximumLength: 1200
            selectByMouse: true
            background: GlassSurface { radius: 18; interactive: true; focused: feedbackNote.activeFocus }
            Layout.fillWidth: true
            Layout.minimumHeight: 48
            onAccepted: askDjFeedbackPopup.keyboardTarget = null
            TapHandler {
                onTapped: {
                    askDjFeedbackPopup.activity()
                    askDjFeedbackPopup.keyboardTarget = feedbackNote
                }
            }
        }
        SearchKeyboardDock {
            visible: !!askDjFeedbackPopup.keyboardTarget
            Layout.fillWidth: true
            backend: askDjFeedbackPopup.backend
            target: askDjFeedbackPopup.keyboardTarget
            lazyKeys: askDjFeedbackPopup.backend.releaseProfile === "pi-zero-2w-arm64"
            keyboardName: "askDjFeedbackNoteKeyboard"
            onActivity: askDjFeedbackPopup.activity()
            onSubmitted: askDjFeedbackPopup.keyboardTarget = null
            onDismissed: askDjFeedbackPopup.keyboardTarget = null
        }
        GlassButton {
            objectName: "askDjFeedbackCopy"
            visible: !askDjFeedbackPopup.keyboardTarget
            iconName: "copy"; text: askDjFeedbackPopup.translate(feedbackNote.text.trim().length ? "ask_dj_feedback_copy_with_note" : "ask_dj_feedback_copy")
            Layout.fillWidth: true
            enabled: !!askDjFeedbackPopup.answer && !!(answerText.text.trim() || feedbackNote.text.trim())
            onClicked: askDjFeedbackPopup.copyRequested(feedbackNote.text, answerText.text)
        }
        GlassButton {
            objectName: "askDjFeedbackOpenIssue"
            visible: !askDjFeedbackPopup.keyboardTarget
            iconName: "globe"; text: askDjFeedbackPopup.translate("feedback_open")
            Layout.fillWidth: true; enabled: !!askDjFeedbackPopup.answer
            onClicked: askDjFeedbackPopup.issueRequested()
        }
        GlassButton {
            objectName: "askDjFeedbackClose"
            visible: !askDjFeedbackPopup.keyboardTarget
            text: askDjFeedbackPopup.translate("close"); tertiary: true; Layout.fillWidth: true
            onClicked: askDjFeedbackPopup.close()
        }
    }
}
