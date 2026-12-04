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

    TapHandler {
        enabled: copyableText.copyAllowed
        onLongPressed: {
            if (!text.length) return
            if (useCardMenu) {
                cardMenuRequested(point.position)
                return
            }
            if (!copyHost || !copyMenu) return
            copyMenu.sourceText = copyableText
            copyMenu.originalText = text
            copyMenu.scope = copyScope
            copyMenu.popup(copyHost, copyableText.mapToItem(copyHost, point.position))
        }
    }
}
