import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

TextEdit {
    id: copyableText
    property Item copyHost
    property Menu copyMenu
    property bool copyAllowed: false
    property bool useCardMenu: false
    property bool copyOnRightClick: false
    signal cardMenuRequested(point position)
    property string copyScope: ""
    readOnly: true
    // Keep drags on the text available to the surrounding scroll view.
    selectByMouse: false
    selectByKeyboard: copyAllowed
    textFormat: TextEdit.PlainText
    wrapMode: TextEdit.Wrap
    color: BrandTheme.colors.text
    font.pixelSize: 23
    Layout.fillWidth: true

    onCopyAllowedChanged: if (!copyAllowed) clearCopySelection()
    onCopyScopeChanged: clearCopySelection()
    onTextChanged: clearCopySelection()
    onVisibleChanged: if (!visible) clearCopySelection()
    Component.onDestruction: dismissCopyMenu()
    function dismissCopyMenu() {
        if (copyMenu && copyMenu.sourceText === copyableText) copyMenu.close()
    }
    function clearCopySelection() {
        deselect()
        dismissCopyMenu()
    }

    function openCopyMenu(position) {
        if (!copyAllowed || !text.length) return
        if (useCardMenu) {
            cardMenuRequested(position)
            return
        }
        if (!copyHost || !copyMenu) return
        copyMenu.sourceText = copyableText
        copyMenu.originalText = text
        copyMenu.scope = copyScope
        copyMenu.popup(copyHost, mapToItem(copyHost, position))
    }

    TapHandler {
        property string pressedScope: ""
        enabled: copyableText.copyAllowed
        onPressedChanged: if (pressed) pressedScope = copyableText.copyScope
        onLongPressed: if (pressedScope === copyableText.copyScope) copyableText.openCopyMenu(point.position)
    }
    TapHandler {
        property string pressedScope: ""
        enabled: copyableText.copyAllowed && copyableText.copyOnRightClick
        acceptedButtons: Qt.RightButton
        onPressedChanged: if (pressed) pressedScope = copyableText.copyScope
        onTapped: if (pressedScope === copyableText.copyScope) copyableText.openCopyMenu(point.position)
    }
}
