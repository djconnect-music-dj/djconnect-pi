import QtQuick
import QtQuick.Controls
import "BrandTheme.js" as BrandTheme

GlassButton {
    id: deletionAction
    required property Item card
    required property bool allowed
    required property string actionLabel
    property bool gesturesOnly: true
    property Item dismissalSurface: null
    property Item contextText: null
    property string scope: ""
    property var contextActions: []
    property bool revealed: false
    readonly property real revealWidth: revealed ? width + 8 : 0
    readonly property bool canReveal: gesturesOnly && allowed && enabled && card.visible
    readonly property bool canOpenContext: canReveal || (gesturesOnly && contextActions.length > 0 && card.visible)

    signal deleteRequested()
    signal contextActionRequested(string name)

    parent: gesturesOnly ? card : card.contentItem
    anchors.right: gesturesOnly && parent === card ? parent.right : undefined
    anchors.rightMargin: 4
    anchors.verticalCenter: gesturesOnly && parent === card ? parent.verticalCenter : undefined
    z: gesturesOnly ? 1 : 0
    visible: allowed && (!gesturesOnly || revealed)
    iconName: "trash"
    tint: BrandTheme.colors.danger
    Accessible.name: actionLabel

    onCanRevealChanged: if (!canReveal) dismiss()
    onContextActionsChanged: if (contextMenu) contextMenu.close()
    onScopeChanged: dismiss()
    onRevealedChanged: {
        if (!dismissalSurface) return
        if (revealed) {
            if (dismissalSurface.revealedFlowAction)
                dismissalSurface.revealedFlowAction.dismiss()
            dismissalSurface.revealedFlowAction = deletionAction
        } else if (dismissalSurface.revealedFlowAction === deletionAction) {
            dismissalSurface.revealedFlowAction = null
        }
    }
    onClicked: requestDelete()

    function dismiss() {
        revealed = false
        contextMenu.close()
    }

    function requestDelete() {
        if (!allowed || !enabled || !card.visible) return
        dismiss()
        deleteRequested()
    }

    function openContext(source, position) {
        if (canOpenContext) contextMenu.popup(card, source.mapToItem(card, position))
    }

    DragHandler {
        parent: deletionAction.card
        target: null
        enabled: deletionAction.canReveal
        yAxis.enabled: false
        property string pressedScope: ""
        onGrabChanged: (transition, point) => {
            if (transition === PointerDevice.GrabPassive) {
                pressedScope = deletionAction.scope
                return
            }
            if (transition !== PointerDevice.UngrabExclusive
                    || point.state !== EventPoint.Released || !deletionAction.canReveal
                    || pressedScope !== deletionAction.scope) return
            const dx = point.scenePosition.x - point.scenePressPosition.x
            const dy = point.scenePosition.y - point.scenePressPosition.y
            if (Math.abs(dx) <= 1.5 * Math.abs(dy)) return
            if (dx < -64) deletionAction.revealed = true
            else if (dx > 32) deletionAction.revealed = false
        }
    }

    TapHandler {
        parent: deletionAction.card
        enabled: deletionAction.canOpenContext
        property string pressedScope: ""
        onPressedChanged: if (pressed) pressedScope = deletionAction.scope
        onLongPressed: {
            if (pressedScope !== deletionAction.scope) return
            const text = deletionAction.contextText
            if (!text || !text.contains(text.mapFromItem(deletionAction.card, point.position)))
                contextMenu.popup(card, point.position)
        }
    }

    TapHandler {
        parent: deletionAction.card
        enabled: deletionAction.canOpenContext
        acceptedButtons: Qt.RightButton
        property string pressedScope: ""
        onPressedChanged: if (pressed) pressedScope = deletionAction.scope
        onTapped: if (pressedScope === deletionAction.scope) contextMenu.popup(card, point.position)
    }

    FlowContextMenu {
        id: contextMenu
        objectName: "sessionFlowContextMenu"
        FlowContextMenuItem {
            visible: deletionAction.canReveal
            text: deletionAction.actionLabel
            onTriggered: deletionAction.requestDelete()
        }
        Instantiator {
            model: deletionAction.contextActions
            delegate: FlowContextMenuItem {
                required property var modelData
                objectName: "sessionFlowContext-" + modelData.name
                text: modelData.label
                onTriggered: if (deletionAction.card.visible && deletionAction.contextActions.some(item => item.name === modelData.name))
                    deletionAction.contextActionRequested(modelData.name)
            }
            onObjectAdded: (index, item) => contextMenu.insertItem(index + 1, item)
            onObjectRemoved: (index, item) => contextMenu.removeItem(item)
        }
    }
}
