import QtQuick
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassCard {
    id: card
    objectName: "sessionForYou"
    property var offer: ({})
    property var translate
    property bool compact: false
    signal actionRequested(string operation, string actionId)
    function tr(key) { return translate ? translate(key) : "" }

    RowLayout {
        Layout.fillWidth: true
        Text {
            text: card.offer.title || ""
            color: BrandTheme.colors.text
            textFormat: Text.PlainText
            font.pixelSize: card.compact ? 21 : 26
            font.bold: true
            Accessible.role: Accessible.Heading
            wrapMode: Text.Wrap
            Layout.fillWidth: true
        }
        BrandBusyIndicator {
            running: card.visible && (card.offer.busy === true || card.offer.awaiting_confirmation === true)
            visible: running
            Layout.preferredWidth: 26
            Layout.preferredHeight: 26
        }
        GlassButton {
            objectName: "sessionForYouRefresh"
            visible: card.offer.can_refresh === true
            iconName: "refresh"
            Accessible.name: card.tr("refresh")
            Layout.preferredWidth: 44
            Layout.preferredHeight: 44
            onClicked: card.actionRequested("refresh", "")
        }
        GlassButton {
            objectName: "sessionForYouClose"
            visible: card.offer.can_dismiss === true
            iconName: "close"
            Accessible.name: card.tr("close")
            Layout.preferredWidth: 44
            Layout.preferredHeight: 44
            onClicked: card.actionRequested("dismiss", "")
        }
    }

    Text {
        visible: text.length > 0
        text: card.offer.intro || ""
        textFormat: Text.PlainText
        color: BrandTheme.colors.text
        font.pixelSize: card.compact ? 16 : 19
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }

    GridLayout {
        columns: card.compact ? 1 : 3
        Layout.fillWidth: true
        Repeater {
            model: card.offer.options || []
            delegate: GlassButton {
                required property var modelData
                objectName: "sessionForYouOption-" + modelData.option_id
                text: modelData.label
                enabled: card.offer.can_choose === true
                Layout.fillWidth: true
                id: option
                Layout.preferredHeight: card.compact ? 48 : 122
                Layout.preferredWidth: 1
                cornerRadius: 16
                contentItem: ColumnLayout {
                    spacing: 6
                    RecipeLandscape {
                        visible: !card.compact
                        direction: option.modelData.direction
                        mood: option.modelData.mood
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                    }
                    Text {
                        text: option.text
                        color: option.foregroundColor
                        textFormat: Text.PlainText
                        font.pixelSize: card.compact ? 15 : 17
                        font.bold: true
                        horizontalAlignment: card.compact ? Text.AlignHCenter : Text.AlignLeft
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                        Accessible.ignored: true
                    }
                }
                onClicked: card.actionRequested("select", modelData.action_id)
            }
        }
    }

    Text {
        visible: !!(card.offer.outputs && card.offer.outputs.length)
        text: card.tr("session_for_you_output")
        color: BrandTheme.colors.text
        textFormat: Text.PlainText
        font.pixelSize: card.compact ? 16 : 19
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }

    Text {
        visible: card.offer.preparing === true || card.offer.state === "unavailable"
        text: card.tr(card.offer.preparing ? "session_for_you_preparing" : "session_for_you_unavailable")
        color: BrandTheme.colors.muted
        textFormat: Text.PlainText
        font.pixelSize: card.compact ? 16 : 19
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }

    Repeater {
        model: card.offer.outputs || []
        delegate: GlassButton {
            required property var modelData
            objectName: "sessionForYouOutput-" + modelData.action_id
            text: modelData.label
            Layout.fillWidth: true
            Layout.preferredHeight: 48
            onClicked: card.actionRequested("select", modelData.action_id)
        }
    }

    component RecipeLandscape: Canvas {
        id: landscape
        property string direction
        property string mood
        Accessible.ignored: true
        onDirectionChanged: requestPaint()
        onMoodChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()

        onPaint: {
            const ctx = getContext("2d")
            const w = width, h = height
            ctx.reset()
            const palettes = {
                chill: ["#203354", "#769bb2", "#98adbb", "#627d95", "#344d6a"],
                groove: ["#463b70", "#c5a1a0", "#aa8cae", "#765e91", "#493868"],
                energy: ["#54274e", "#dd9e75", "#d48189", "#934977", "#61335f"],
                party: ["#30225e", "#b667a9", "#a273b7", "#6e4592", "#48286c"]
            }
            const palette = palettes[mood] || palettes.groove
            const sky = ctx.createLinearGradient(0, 0, 0, h)
            sky.addColorStop(0, palette[0])
            sky.addColorStop(1, palette[1])
            ctx.fillStyle = sky
            ctx.fillRect(0, 0, w, h)
            const ridge = direction === "mountain_horizon"
            const valley = direction === "misty_valley"
            for (let layer = 0; layer < 3; layer++) {
                const y = h * (0.50 + layer * 0.15)
                ctx.beginPath()
                ctx.moveTo(0, y)
                if (ridge) {
                    ctx.lineTo(w * 0.22, y - h * 0.16)
                    ctx.lineTo(w * 0.36, y + h * 0.02)
                    ctx.lineTo(w * 0.61, y - h * 0.21)
                    ctx.lineTo(w * 0.81, y - h * 0.03)
                    ctx.lineTo(w, y + h * 0.05)
                } else if (valley) {
                    ctx.bezierCurveTo(w * 0.30, y - h * 0.16, w * 0.51, y + h * 0.30, w, y - h * 0.10)
                } else {
                    ctx.bezierCurveTo(w * 0.35, y + h * 0.19, w * 0.49, y - h * 0.24, w, y + h * 0.05)
                }
                ctx.lineTo(w, h)
                ctx.lineTo(0, h)
                ctx.closePath()
                ctx.fillStyle = palette[2 + layer]
                ctx.fill()
            }
        }
    }
}
