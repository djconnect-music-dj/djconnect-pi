import QtQuick
import "BrandTheme.js" as BrandTheme

Rectangle {
    id: tile
    required property url artworkSource
    required property string scopeKey
    required property string fallbackIcon
    required property bool inViewport
    required property var backend
    readonly property bool cropAllowed: visible && inViewport && artworkSource.toString().length > 0
    property int generation: 0
    property int attemptedGeneration: -1
    property bool cropPending: false
    property url roundedSource: ""
    color: "#22FFFFFF"

    function invalidate() {
        generation++
        roundedSource = ""
        cropTimer.restart()
    }
    function cropVisibleThumbnail() {
        if (!cropAllowed || cropPending || attemptedGeneration === generation || raw.status !== Image.Ready
                || width <= 0 || height <= 0 || !GlassStyle.claimPalette(tile)) return
        const ticket = generation
        const target = tile
        const size = Qt.size(Math.min(96, Math.ceil(width)), Math.min(96, Math.ceil(height)))
        const fraction = Math.min(0.4, radius / Math.min(width, height))
        attemptedGeneration = ticket
        cropPending = true
        if (!raw.grabToImage(function(result) {
            if (!target) return
            target.cropPending = false
            try {
                if (ticket === target.generation && target.cropAllowed)
                    target.roundedSource = target.backend.roundVisibleArtwork(result.image, fraction)
            } finally {
                GlassStyle.releasePalette(target)
                if (ticket !== target.generation) cropTimer.restart()
            }
        }, size)) {
            cropPending = false
            GlassStyle.releasePalette(tile)
        }
    }

    onArtworkSourceChanged: invalidate()
    onScopeKeyChanged: invalidate()
    onCropAllowedChanged: invalidate()
    onWidthChanged: invalidate()
    onHeightChanged: invalidate()
    onRadiusChanged: invalidate()
    Component.onDestruction: GlassStyle.releasePalette(tile)
    Timer { id: cropTimer; interval: 0; onTriggered: tile.cropVisibleThumbnail() }
    Connections {
        target: GlassStyle
        function onPaletteOwnerChanged() {
            if (tile.cropAllowed && !GlassStyle.paletteOwner && tile.attemptedGeneration !== tile.generation)
                cropTimer.restart()
        }
    }

    FeatureIcon {
        objectName: "mediaArtworkFallback"
        anchors.centerIn: parent
        width: parent.width * 0.52; height: width
        visible: rounded.status !== Image.Ready
        iconName: tile.fallbackIcon
        iconColor: BrandTheme.colors.muted
    }
    Image {
        id: raw
        objectName: "mediaArtworkRaw"
        anchors.fill: parent
        source: tile.cropAllowed ? tile.artworkSource : ""
        sourceSize: Qt.size(Math.min(96, Math.ceil(width)), Math.min(96, Math.ceil(height)))
        opacity: 0
        asynchronous: true
        cache: false
        retainWhileLoading: false
        fillMode: Image.PreserveAspectCrop
        onStatusChanged: if (status === Image.Ready) cropTimer.restart()
    }
    Image {
        id: rounded
        objectName: "mediaArtworkRounded"
        anchors.fill: parent
        source: tile.cropAllowed ? tile.roundedSource : ""
        visible: status === Image.Ready
        asynchronous: true
        cache: false
        retainWhileLoading: false
    }
}
