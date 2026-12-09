import QtQuick

Item {
    id: backdrop
    required property bool lowMemoryProfile
    required property bool showsSession
    required property bool sessionActive
    required property string sessionMood

    SessionMoodCanvas {
        objectName: "primaryPageMoodCanvas"
        anchors.fill: parent
        // On the compact profile the default canvas would fully cover the session canvas.
        // Repaint one persistent canvas rather than keeping both rasters alive.
        mood: backdrop.lowMemoryProfile && !backdrop.showsSession ? "chill" : backdrop.sessionMood
        activeSession: backdrop.lowMemoryProfile ? backdrop.showsSession : backdrop.sessionActive
    }
    Loader {
        anchors.fill: parent
        active: !backdrop.lowMemoryProfile
        visible: !backdrop.showsSession
        sourceComponent: SessionMoodCanvas {
            objectName: "defaultPageMoodCanvas"
            mood: "chill"
            activeSession: false
        }
    }
}
