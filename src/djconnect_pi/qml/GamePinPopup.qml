import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: popup
    objectName: "gamePinPopup"
    required property var translate
    required property var acceptPin
    property string titleKey: "games"
    property string promptKey: "games_pin_prompt"
    property string submitKey: "games_pin_unlock"
    property string errorKey: "games_pin_incorrect"
    property bool canCancel: true
    signal unlocked(string code)
    signal cancelled()
    signal activity()
    property bool incorrect: false

    modal: true
    focus: true
    anchors.centerIn: parent
    closePolicy: Popup.NoAutoClose
    padding: 18
    width: Math.min(parent.width - 32, 360)
    background: GlassSurface { elevated: true }

    function submit() {
        if (pin.length !== 4) return
        activity()
        const code = pin.text
        pin.clear()
        incorrect = !acceptPin(code)
        pin.forceActiveFocus(Qt.PopupFocusReason)
        if (!incorrect) unlocked(code)
    }

    onOpened: pin.forceActiveFocus(Qt.PopupFocusReason)
    onClosed: {
        pin.clear()
        incorrect = false
    }

    contentItem: ColumnLayout {
        spacing: 10
        Keys.onEscapePressed: if (popup.canCancel) popup.cancelled()

        Text {
            text: popup.translate(popup.titleKey)
            textFormat: Text.PlainText
            color: BrandTheme.colors.text
            font.pixelSize: 24
            font.bold: true
            Layout.fillWidth: true
        }
        Text {
            objectName: "gamePinPrompt"
            text: popup.translate(popup.promptKey)
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted
            font.pixelSize: 16
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
        TextField {
            id: pin
            objectName: "gamePinInput"
            Accessible.name: popup.translate(popup.promptKey)
            horizontalAlignment: TextInput.AlignHCenter
            font.pixelSize: 22
            Layout.fillWidth: true
            Layout.minimumHeight: 48
            maximumLength: 4
            echoMode: TextInput.Password
            inputMethodHints: Qt.ImhDigitsOnly | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
            validator: RegularExpressionValidator { regularExpression: /[0-9]{0,4}/ }
            onPressed: popup.activity()
            onTextChanged: if (length > 0) {
                popup.incorrect = false
                popup.activity()
            }
            onAccepted: popup.submit()
        }
        Text {
            objectName: "gamePinError"
            visible: popup.incorrect
            text: popup.translate(popup.errorKey)
            textFormat: Text.PlainText
            color: BrandTheme.colors.danger
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
        GridLayout {
            columns: 3
            Layout.fillWidth: true

            Repeater {
                model: ["1", "2", "3", "4", "5", "6", "7", "8", "9"]
                GlassButton {
                    required property string modelData
                    objectName: "gamePinDigit-" + modelData
                    text: modelData
                    enabled: pin.length < pin.maximumLength
                    Layout.fillWidth: true
                    Layout.minimumHeight: 44
                    focusPolicy: Qt.NoFocus
                    onPressed: popup.activity()
                    onClicked: pin.insert(pin.length, modelData)
                }
            }
            Item { Layout.fillWidth: true }
            GlassButton {
                objectName: "gamePinDigit-0"
                text: "0"
                enabled: pin.length < pin.maximumLength
                Layout.fillWidth: true
                Layout.minimumHeight: 44
                focusPolicy: Qt.NoFocus
                onPressed: popup.activity()
                onClicked: pin.insert(pin.length, "0")
            }
            GlassButton {
                text: "⌫"
                Accessible.name: popup.translate("keyboard_delete")
                enabled: pin.length > 0
                Layout.fillWidth: true
                Layout.minimumHeight: 44
                focusPolicy: Qt.NoFocus
                onPressed: popup.activity()
                onClicked: pin.remove(pin.length - 1, pin.length)
            }
        }
        RowLayout {
            Layout.fillWidth: true

            GlassButton {
                objectName: "gamePinCancel"
                visible: popup.canCancel
                text: popup.translate("cancel")
                Layout.fillWidth: true
                Layout.minimumHeight: 44
                onPressed: popup.activity()
                onClicked: popup.cancelled()
            }
            GlassButton {
                objectName: "gamePinSubmit"
                text: popup.translate(popup.submitKey)
                primary: true
                enabled: pin.length === pin.maximumLength
                Layout.fillWidth: true
                Layout.minimumHeight: 44
                onPressed: popup.activity()
                onClicked: popup.submit()
            }
        }
    }
}
