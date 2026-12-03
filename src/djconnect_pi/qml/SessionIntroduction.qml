import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: guide
    objectName: "sessionIntroduction"
    required property var translate
    required property string activeSessionId
    property string startedSessionId: ""
    property int step: 0
    readonly property var steps: [
        { name: "toolbar", icon: "control" },
        { name: "chat", icon: "chat" },
        { name: "artwork", icon: "image" },
        { name: "navigation", icon: "more" }
    ]
    readonly property bool lastStep: step === steps.length - 1
    anchors.centerIn: parent
    width: Math.min(parent.width - 32, 500)
    padding: 22
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    onActiveSessionIdChanged: if (visible && activeSessionId !== startedSessionId) close()
    onAboutToShow: step = 0
    onOpened: forward.forceActiveFocus()
    background: GlassSurface { elevated: true }

    contentItem: ColumnLayout {
        spacing: 16
        RowLayout {
            Layout.fillWidth: true
            FeatureIcon {
                iconName: guide.steps[guide.step].icon
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
            }
            Text {
                objectName: "sessionIntroductionTitle"
                Layout.fillWidth: true
                text: guide.translate("session_intro_" + guide.steps[guide.step].name + "_title")
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: 24
                font.bold: true
                wrapMode: Text.WordWrap
                Accessible.role: Accessible.Heading
            }
        }
        Text {
            objectName: "sessionIntroductionBody"
            Layout.fillWidth: true
            text: guide.translate("session_intro_" + guide.steps[guide.step].name + "_body")
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted
            font.pixelSize: 20
            wrapMode: Text.WordWrap
        }
        RowLayout {
            Layout.fillWidth: true
            GlassButton {
                objectName: "sessionIntroductionSkip"
                text: guide.translate("session_intro_skip")
                onClicked: guide.close()
            }
            Item { Layout.fillWidth: true }
            GlassButton {
                objectName: "sessionIntroductionBack"
                visible: guide.step > 0
                text: guide.translate("previous")
                onClicked: --guide.step
            }
            GlassButton {
                id: forward
                objectName: "sessionIntroductionNext"
                primary: true
                text: guide.translate(guide.lastStep ? "done" : "next")
                onClicked: if (guide.lastStep) guide.close(); else ++guide.step
            }
        }
    }
}
