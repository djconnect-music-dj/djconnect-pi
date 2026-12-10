import QtQuick

// Insets belong to scroll content, not the clipped viewport. This lets the
// moving content pass under chrome while keeping its first/last item clear.
Item {
    id: insets
    visible: false
    width: 0
    height: 0
    property Flickable viewport
    property real topInset: 0
    property real bottomInset: 0
    readonly property real start: viewport ? viewport.originY - Math.max(0, topInset) : 0
    readonly property real end: viewport
        ? Math.max(start, viewport.originY + viewport.contentHeight + Math.max(0, bottomInset) - viewport.height) : 0
    function clamp(y) { return Math.max(start, Math.min(end, y)) }
    function rewind() { if (viewport) viewport.contentY = start }
    property Flickable appliedViewport
    property real appliedTop: 0

    function syncRest() {
        const view = insets.viewport
        if (!view) return
        const first = appliedViewport !== view
        const wasResting = Math.abs(view.contentY - (view.originY - appliedTop)) <= 2
        appliedViewport = view
        appliedTop = Math.max(0, topInset)
        if ((first || wasResting || view.atYBeginning) && !view.dragging && !view.flicking)
            rewind()
    }
    // Compact pages unload on navigation. Own the deferred polish step so
    // it cannot survive the viewport's QML context or rewind a retired page.
    Timer {
        id: restAfterLayout
        interval: 0
        onTriggered: insets.syncRest()
    }
    onViewportChanged: restAfterLayout.start()
    onTopInsetChanged: restAfterLayout.start()
    Component.onCompleted: restAfterLayout.start()
    Binding { target: insets.viewport; property: "topMargin"; value: Math.max(0, insets.topInset); when: !!insets.viewport }
    Binding { target: insets.viewport; property: "bottomMargin"; value: Math.max(0, insets.bottomInset); when: !!insets.viewport }
}
