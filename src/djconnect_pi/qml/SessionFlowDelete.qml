import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

Loader {
    id: deletionAction
    required property Item card
    required property bool allowed
    required property string actionLabel
    property bool gesturesOnly: true
    property Item dismissalSurface: null
    property Item contextText: null
    property string scope: ""
    property var contextActions: []
    property bool compactContributionMenu: false
    property bool revealed: false
    property Menu contextMenu: null
    readonly property real revealWidth: revealed ? width + 8 : 0
    readonly property bool canReveal: gesturesOnly && scope.length > 0 && allowed && enabled && card.visible
    readonly property bool canOpenContext: scope.length > 0 && card.visible && (canReveal || contextActions.length > 0)

    signal deleteRequested()
    signal contextActionRequested(string name)

    parent: gesturesOnly ? card : card.contentItem
    anchors.right: gesturesOnly && parent === card ? parent.right : undefined
    anchors.rightMargin: 4
    anchors.verticalCenter: gesturesOnly && parent === card ? parent.verticalCenter : undefined
    z: gesturesOnly ? 1 : 0
    // Keep gestures on the card. Only a revealed or inline action needs a button.
    active: allowed && (!gesturesOnly || revealed)
    visible: active
    sourceComponent: GlassButton {
        primary: deletionAction.gesturesOnly && deletionAction.revealed
        iconName: "trash"
        tint: BrandTheme.colors.danger
        Accessible.name: deletionAction.actionLabel
        onClicked: deletionAction.requestDelete()
    }

    onCanRevealChanged: if (!canReveal) dismiss()
    onCanOpenContextChanged: if (!canOpenContext && contextMenu) contextMenu.close()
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

    function dismiss() {
        revealed = false
        if (contextMenu) contextMenu.close()
    }

    function requestDelete() {
        if (!allowed || !enabled || !card.visible) return
        dismiss()
        deleteRequested()
    }

    function openContext(source, position) {
        if (!canOpenContext) return
        if (revealed) revealed = false
        if (!contextMenu) contextMenu = menuComponent.createObject(deletionAction)
        if (contextMenu) contextMenu.popup(card, source.mapToItem(card, position))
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
                deletionAction.openContext(deletionAction.card, point.position)
        }
    }

    TapHandler {
        parent: deletionAction.card
        enabled: deletionAction.canOpenContext
        acceptedButtons: Qt.RightButton
        property string pressedScope: ""
        onPressedChanged: if (pressed) pressedScope = deletionAction.scope
        onTapped: if (pressedScope === deletionAction.scope) deletionAction.openContext(deletionAction.card, point.position)
    }

    // Keep the glass menu and its actions alive only for an open interaction.
    Component {
        id: menuComponent
        FlowContextMenu {
            id: popupMenu
            onClosed: {
                if (deletionAction.contextMenu === popupMenu) deletionAction.contextMenu = null
                popupMenu.destroy()
            }
            objectName: "sessionFlowContextMenu"
            dim: deletionAction.compactContributionMenu
            width: Math.min(deletionAction.compactContributionMenu ? 300 : 380,
                            (Overlay.overlay ? Overlay.overlay.width : 420) - 24)
            FlowContextMenuItem {
                id: removeContribution
                objectName: "sessionFlowContext-delete"
                visible: deletionAction.canReveal
                enabled: visible
                text: deletionAction.actionLabel
                contentItem: RowLayout {
                    spacing: 10
                    FeatureIcon {
                        iconName: "trash"
                        iconColor: BrandTheme.colors.actionDanger
                        Layout.preferredWidth: 22
                        Layout.preferredHeight: 22
                        Accessible.ignored: true
                    }
                    Text {
                        text: removeContribution.text
                        textFormat: Text.PlainText
                        font: removeContribution.font
                        color: BrandTheme.colors.actionDanger
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                        Accessible.ignored: true
                    }
                }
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
                onObjectAdded: (index, item) => popupMenu.insertItem(index + 1, item)
                onObjectRemoved: (index, item) => popupMenu.removeItem(item)
            }
        }
    }
}
