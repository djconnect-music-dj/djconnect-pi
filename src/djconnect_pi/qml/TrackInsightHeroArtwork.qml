import QtQuick
import "BrandTheme.js" as BrandTheme

GlassArtworkFrame {
    id: frame
    required property url originalSource
    required property bool compact
    // The hero uses the authorized mood palette, never sampled album pixels.
    property int generation: 0
    property int attempted: -1
    property bool pending: false
    property url maskedSource: ""
    function withdraw() {
        generation++
        maskedSource = ""
        nextCrop.restart()
    }
    function captureCrop() {
        if (!active || !visible || pending || attempted === generation
                || raw.status !== Image.Ready || raw.width <= 0 || raw.height <= 0 || !backend)
            return
        if (!GlassStyle.claimPalette(frame)) return
        const target = frame
        const ticket = generation
        const ratio = Math.min(1, 224 / Math.max(raw.width, raw.height))
        const size = Qt.size(Math.max(1, Math.floor(raw.width * ratio)), Math.max(1, Math.floor(raw.height * ratio)))
        const fraction = Math.min(0.4, Math.max(0, radius - contentInset) / Math.min(raw.width, raw.height))
        attempted = ticket
        pending = true
        if (!raw.grabToImage(function(result) {
            if (!target) return
            target.pending = false
            try {
                if (target.generation === ticket && target.active && target.visible)
                    target.maskedSource = target.backend.roundVisibleArtwork(result.image, fraction)
            } finally {
                GlassStyle.releasePalette(target)
                if (target.generation !== ticket) target.scheduleCrop()
            }
        }, size)) {
            pending = false
            GlassStyle.releasePalette(frame)
        }
    }
    function scheduleCrop() { nextCrop.restart() }
    onOriginalSourceChanged: withdraw()
    onLeaseKeyChanged: withdraw()
    onActiveChanged: withdraw()
    onWidthChanged: withdraw()
    onHeightChanged: withdraw()
    Component.onDestruction: GlassStyle.releasePalette(frame)
    Timer { id: nextCrop; interval: 0; onTriggered: frame.captureCrop() }
    Connections {
        target: GlassStyle
        function onPaletteOwnerChanged() {
            if (!GlassStyle.paletteOwner && frame.active && frame.attempted !== frame.generation)
                frame.scheduleCrop()
        }
    }
    FeatureIcon {
        objectName: "trackInsightArtworkPlaceholder"
        anchors.centerIn: parent
        width: Math.min(parent.width, parent.height) * 0.56
        height: width
        iconName: "trackInsight"
        iconColor: BrandTheme.colors.text
        visible: rounded.status !== Image.Ready
        Accessible.ignored: true
    }
    Image {
        id: raw
        objectName: "trackInsightArtworkImage"
        anchors.fill: parent
        source: frame.active && frame.visible ? frame.originalSource : ""
        sourceSize: frame.compact ? Qt.size(192, 192) : Qt.size(224, 224)
        asynchronous: true
        cache: false
        opacity: 0
        retainWhileLoading: false
        fillMode: Image.PreserveAspectCrop
        onStatusChanged: if (status === Image.Ready) frame.scheduleCrop()
    }
    Image {
        id: rounded
        objectName: "trackInsightRoundedArtwork"
        anchors.fill: parent
        source: frame.active ? frame.maskedSource : ""
        cache: false
        asynchronous: true
        retainWhileLoading: false
        visible: status === Image.Ready
    }
}
