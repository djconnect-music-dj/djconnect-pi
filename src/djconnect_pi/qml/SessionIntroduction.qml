import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassPopup {
    id: guide
    objectName: "sessionIntroduction"
    required property var translate
    required property string activeSessionId
    required property var targets
    property string startedSessionId: ""
    property int step: 0
    readonly property var steps: [
        { name: "toolbar", icon: "control" },
        { name: "chat", icon: "chat" },
        { name: "artwork", icon: "image" },
        { name: "navigation", icon: "more" }
    ]
    readonly property bool lastStep: step === steps.length - 1
    readonly property rect highlight: {
        const target = targets[step]
        if (!opened || !parent || !target || !target.visible || target.width <= 0 || target.height <= 0)
            return Qt.rect(0, 0, 0, 0)
        // mapToItem does not subscribe to the position of the target or its containers.
        for (let item = target; item && item !== parent; item = item.parent) {
            void item.x
            void item.y
        }
        // The modal canvas uses scene coordinates across the entire window.
        const origin = target.mapToItem(null, -6, -6)
        const left = Math.max(4, origin.x)
        const top = Math.max(4, origin.y)
        const right = Math.min(parent.width - 4, origin.x + target.width + 12)
        const bottom = Math.min(parent.height - 4, origin.y + target.height + 12)
        return Qt.rect(left, top, Math.max(0, right - left), Math.max(0, bottom - top))
    }
    x: (parent.width - width) / 2
    y: {
        const gap = 16
        if (highlight.width && highlight.height) {
            const below = highlight.y + highlight.height + gap
            if (below + height <= parent.height - gap && highlight.y < parent.height / 2)
                return below
            const above = highlight.y - height - gap
            if (above >= gap) return above
        }
        return (parent.height - height) / 2
    }
    width: Math.min(parent.width - 32, 500)
    padding: 22
    modal: true
    focus: true
    closePolicy: Popup.CloseOnEscape
    onActiveSessionIdChanged: if (visible && activeSessionId !== startedSessionId) close()
    onAboutToShow: step = 0
    onOpened: forward.forceActiveFocus()
    background: GlassSurface { elevated: true }
    Overlay.modal: Canvas {
        readonly property rect area: guide.highlight
        onAreaChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            ctx.fillStyle = "#aa080b20"
            ctx.fillRect(0, 0, width, height)
            if (!area.width || !area.height) return
            const radius = Math.min(24, area.width / 2, area.height / 2)
            ctx.beginPath()
            ctx.roundedRect(area.x, area.y, area.width, area.height, radius, radius)
            ctx.save()
            ctx.clip()
            ctx.clearRect(area.x, area.y, area.width, area.height)
            ctx.restore()
            ctx.strokeStyle = BrandTheme.colors.text
            ctx.lineWidth = 2
            ctx.stroke()
        }
    }

    contentItem: ColumnLayout {
        spacing: 16
        RowLayout {
            Layout.fillWidth: true
            FeatureIcon {
                iconName: guide.steps[guide.step].icon
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
            }
            Text {
                objectName: "sessionIntroductionTitle"
                Layout.fillWidth: true
                text: guide.translate("session_intro_" + guide.steps[guide.step].name + "_title")
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: 24
                font.bold: true
                wrapMode: Text.WordWrap
                Accessible.role: Accessible.Heading
            }
        }
        Text {
            objectName: "sessionIntroductionBody"
            Layout.fillWidth: true
            text: guide.translate("session_intro_" + guide.steps[guide.step].name + "_body")
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted
            font.pixelSize: 20
            wrapMode: Text.WordWrap
        }
        RowLayout {
            Layout.fillWidth: true
            GlassButton {
                objectName: "sessionIntroductionSkip"
                text: guide.translate("session_intro_skip")
                onClicked: guide.close()
            }
            Item { Layout.fillWidth: true }
            GlassButton {
                objectName: "sessionIntroductionBack"
                visible: guide.step > 0
                text: guide.translate("previous")
                onClicked: --guide.step
            }
            GlassButton {
                id: forward
                objectName: "sessionIntroductionNext"
                primary: true
                text: guide.translate(guide.lastStep ? "done" : "next")
                onClicked: if (guide.lastStep) guide.close(); else ++guide.step
            }
        }
    }
}
