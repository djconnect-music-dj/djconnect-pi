import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ScrollView {
    id: view
    property real topOverlay: 0
    property real bottomOverlay: 0
    // Layout pages expand into their sibling chrome; anchored pages can
    // instead supply full-height anchors and use only the content insets.
    Layout.topMargin: -topOverlay
    Layout.bottomMargin: -bottomOverlay
    readonly property PageScrollInsets insetBounds: PageScrollInsets {
        viewport: view.contentItem instanceof Flickable ? view.contentItem : null
        topInset: view.topOverlay
        bottomInset: view.bottomOverlay
    }
}
