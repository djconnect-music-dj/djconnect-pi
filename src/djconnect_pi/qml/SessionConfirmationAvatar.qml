import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "MoodTheme.js" as MoodTheme

Item {
    id: avatar
    objectName: "sessionConfirmationAvatar"
    required property string mood
    property bool momentsAvailable: false
    property string momentsLabel: ""
    property bool reactionAvailable: false
    property string playfulLabel: ""
    property string easterEggLabel: ""
    property string reactionHint: ""
    property int reactionScopeGeneration: 0
    property int pressedReactionGeneration: 0
    property int tapCount: 0
    // Allow the platform's normal multi-tap cadence on touch and mouse, but
    // keep the delayed Moments single bounded even on extreme desktop settings.
    readonly property int reactionTapInterval: Math.max(300, Math.min(650, Qt.styleHints.mouseDoubleClickInterval))
    signal momentsRequested()
    signal reactionRequested(string kind)
    implicitWidth: 52
    implicitHeight: implicitWidth
    Layout.alignment: Qt.AlignTop
    activeFocusOnTab: momentsAvailable || reactionAvailable
    Accessible.ignored: !activeFocusOnTab
    Accessible.role: Accessible.Button
    Accessible.name: momentsLabel
    Accessible.description: reactionAvailable ? reactionHint : ""
    Accessible.onPressAction: activatePrimary()
    Keys.onReturnPressed: activatePrimary()
    Keys.onSpacePressed: activatePrimary()
    function activatePrimary() {
        if (momentsAvailable) momentsRequested()
        else if (reactionAvailable) openReactionMenu()
    }
    Keys.onPressed: function(event) {
        if (activeFocusOnTab && (event.key === Qt.Key_Menu
                || (event.key === Qt.Key_F10 && event.modifiers === Qt.ShiftModifier))) {
            openReactionMenu()
            event.accepted = true
        }
    }
    function openReactionMenu() {
        tapSequence.stop()
        tapCount = 0
        reactionMenu.popup(avatar, 0, avatar.height)
    }
    onReactionAvailableChanged: {
        tapSequence.stop()
        tapCount = 0
        if (!reactionAvailable) reactionMenu.close()
    }
    onMomentsAvailableChanged: if (!momentsAvailable && !reactionAvailable) reactionMenu.close()
    onReactionScopeGenerationChanged: {
        tapSequence.stop()
        tapCount = 0
        reactionMenu.close()
    }
    onVisibleChanged: if (!visible) {
        tapSequence.stop()
        tapCount = 0
        reactionMenu.close()
    }
    TapHandler {
        enabled: avatar.momentsAvailable || avatar.reactionAvailable
        onPressedChanged: if (pressed) avatar.pressedReactionGeneration = avatar.reactionScopeGeneration
        onTapped: {
            if (avatar.pressedReactionGeneration !== avatar.reactionScopeGeneration) return
            if (!avatar.reactionAvailable) {
                if (avatar.momentsAvailable) avatar.momentsRequested()
                return
            }
            avatar.tapCount += 1
            if (avatar.tapCount === 3) {
                tapSequence.stop()
                avatar.tapCount = 0
                avatar.reactionRequested("easter_egg")
            } else {
                tapSequence.restart()
            }
        }
        onLongPressed: if (avatar.pressedReactionGeneration === avatar.reactionScopeGeneration) avatar.openReactionMenu()
    }
    TapHandler {
        id: contextTap
        property int pressedGeneration: 0
        enabled: avatar.activeFocusOnTab
        acceptedButtons: Qt.RightButton
        // Mouse-button filters do not exclude a touchscreen contact.
        // Leave touch to the primary tap/long-press recognizer only.
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onPressedChanged: if (pressed) pressedGeneration = avatar.reactionScopeGeneration
        onTapped: if (pressedGeneration === avatar.reactionScopeGeneration) avatar.openReactionMenu()
    }
    Timer {
        id: tapSequence
        interval: avatar.reactionTapInterval
        onTriggered: {
            const count = avatar.tapCount
            avatar.tapCount = 0
            if (count === 1 && avatar.momentsAvailable) avatar.momentsRequested()
            else if (count === 2 && avatar.reactionAvailable) avatar.reactionRequested("playful")
        }
    }
    FlowContextMenu {
        id: reactionMenu
        objectName: "sessionAvatarReactionMenu"
        FlowContextMenuItem {
            objectName: "sessionAvatarMoments"
            text: avatar.momentsLabel
            enabled: avatar.momentsAvailable
            onTriggered: avatar.momentsRequested()
        }
        FlowContextMenuItem {
            objectName: "sessionAvatarPlayfulReaction"
            text: avatar.playfulLabel
            enabled: avatar.reactionAvailable
            onTriggered: avatar.reactionRequested("playful")
        }
        FlowContextMenuItem {
            objectName: "sessionAvatarEasterEggReaction"
            text: avatar.easterEggLabel
            enabled: avatar.reactionAvailable
            onTriggered: avatar.reactionRequested("easter_egg")
        }
    }

    // The mood mark has no filled disk on the native Apple Flow/confirmation surfaces.
    Rectangle {
        objectName: "sessionAvatarFocusOutline"
        visible: avatar.activeFocus
        anchors.fill: parent
        radius: width / 2
        color: "transparent"
        border.width: 2
        border.color: "white"
    }
    DJSessionMenuSymbol {
        anchors.fill: parent
        gradientColors: [
            MoodTheme.moodColor(avatar.mood, "gradientStart"),
            MoodTheme.moodColor(avatar.mood, "gradientMid"),
            MoodTheme.moodColor(avatar.mood, "gradientEnd")
        ]
    }
    Rectangle {
        objectName: "sessionAvatarActionBadge"
        visible: avatar.momentsAvailable || avatar.reactionAvailable
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        width: 22
        height: width
        radius: width / 2
        color: "#222740"
        border.color: "#557EA1CD"
        Accessible.ignored: true
        FeatureIcon {
            objectName: "sessionAvatarActionBadgeIcon"
            anchors.centerIn: parent
            width: 16
            height: width
            iconName: avatar.reactionAvailable ? "more" : "chat"
        }
    }
}
