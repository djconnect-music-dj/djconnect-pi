import QtQuick
import QtQuick.Layouts
import "MoodTheme.js" as MoodTheme

Item {
    id: avatar
    objectName: "sessionConfirmationAvatar"
    required property string mood
    property bool momentsAvailable: false
    property string momentsLabel: ""
    signal momentsRequested()
    implicitWidth: 52
    implicitHeight: implicitWidth
    Layout.alignment: Qt.AlignTop
    activeFocusOnTab: momentsAvailable
    Accessible.ignored: !momentsAvailable
    Accessible.role: Accessible.Button
    Accessible.name: momentsLabel
    Accessible.onPressAction: if (momentsAvailable) momentsRequested()
    Keys.onReturnPressed: if (momentsAvailable) momentsRequested()
    Keys.onSpacePressed: if (momentsAvailable) momentsRequested()
    TapHandler {
        enabled: avatar.momentsAvailable
        onTapped: avatar.momentsRequested()
    }

    Rectangle {
        anchors.fill: parent
        radius: width / 2
        color: "#99000000"
        border.width: avatar.activeFocus && avatar.momentsAvailable ? 2 : 0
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
}
