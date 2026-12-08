import QtQuick
import QtQuick.Layouts

GridLayout {
    id: layout
    required property Item artwork
    readonly property bool wide: width >= 700 && artwork.visible
    readonly property real artworkMaximumWidth: wide ? Math.min(540, (width - columnSpacing) / 2) : Infinity
    columns: wide ? 2 : 1
    columnSpacing: 20
    rowSpacing: 16
    Layout.fillWidth: true
}
