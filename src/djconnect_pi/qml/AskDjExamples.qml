import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassSurface {
    id: panel
    required property var backend
    property bool canChoose: false
    property bool expanded: false
    property string refreshContext: ""
    property real suggestionsOffset: 0
    readonly property bool canUseCurrentExamples: !!refreshContext && !backend.askDjHelpBusy
    signal activity()
    signal refreshRequested()
    signal closeRequested()
    signal exampleChosen(string entryId)
    signal suggestionChosen(string entryId)
    function tr(key) { backend.translationVersion; return backend.t(key) }
    function refreshCurrentContext() {
        if (visible && refreshContext) refreshRequested()
    }
    onRefreshContextChanged: {
        suggestionsOffset = 0
        if (refreshContext) Qt.callLater(refreshCurrentContext)
    }
    onVisibleChanged: if (!visible) {
        suggestionsOffset = 0
        expanded = false
    }
    function showCatalogue() {
        const view = answers.contentItem
        suggestionsOffset = Math.max(0, view.contentY - view.originY)
        expanded = true
        view.contentY = view.originY
    }
    function restoreSuggestionsReading() {
        if (!visible || expanded) return
        const view = answers.contentItem
        const limit = Math.max(0, view.contentHeight - view.height)
        view.contentY = view.originY + Math.min(suggestionsOffset, limit)
    }
    radius: 22; elevated: true

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 10
        RowLayout {
            Layout.fillWidth: true
            GlassButton {
                objectName: "askDjHelpBackToSuggestions"
                visible: panel.expanded
                iconName: "back"; tertiary: true
                Accessible.name: panel.tr("ask_dj_suggestions")
                onClicked: {
                    panel.expanded = false
                    Qt.callLater(panel.restoreSuggestionsReading)
                }
            }
            Text {
                text: panel.tr(panel.expanded ? "ask_dj_example_questions" : "ask_dj_suggestions")
                color: BrandTheme.colors.text
                font.bold: true
                font.pixelSize: 19
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GlassButton {
                objectName: "askDjHelpRefresh"
                iconName: "refresh"; tertiary: true
                Accessible.name: panel.tr("refresh")
                enabled: panel.canUseCurrentExamples
                busy: panel.backend.askDjHelpBusy
                opacity: enabled || busy ? 1 : 0.4
                onClicked: panel.refreshRequested()
            }
            GlassButton {
                iconName: "close"; tertiary: true
                Accessible.name: panel.tr("close")
                onClicked: panel.closeRequested()
            }
        }
        Text {
            objectName: "askDjHelpStatus"
            visible: panel.backend.askDjHelpBusy
                || (panel.expanded ? panel.backend.askDjHelpSections.length === 0 : panel.backend.askDjSuggestions.length === 0)
            text: panel.tr(panel.backend.askDjHelpBusy ? "loading" : "ask_dj_examples_unavailable")
            color: BrandTheme.colors.muted
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
        ScrollView {
            id: answers
            objectName: "askDjHelpScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            TapHandler {
                onPressedChanged: if (pressed) panel.activity()
            }
            Connections {
                target: answers.contentItem
                function onDraggingChanged() {
                    if (target.dragging) panel.activity()
                }
                function onContentYChanged() {
                    if (target.dragging) panel.activity()
                }
            }
            ColumnLayout {
                width: parent.width
                Text {
                    objectName: "askDjHelpExampleInstructions"
                    visible: panel.expanded
                    text: panel.tr("ask_dj_example_instructions")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: BrandTheme.colors.muted
                    font.pixelSize: 16
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "askDjHelpAccuracyNotice"
                    visible: panel.expanded
                    text: panel.tr("ask_dj_accuracy_notice")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: BrandTheme.colors.muted
                    font.pixelSize: 15
                    Layout.fillWidth: true
                }
                Repeater {
                    model: panel.visible && !panel.expanded ? panel.backend.askDjSuggestions : []
                    delegate: GlassButton {
                        required property var modelData
                        objectName: "askDjSuggestion"
                        text: modelData.text
                        tertiary: true
                        wrapText: true
                        textAlignment: Text.AlignLeft
                        font.bold: false
                        font.pixelSize: 16
                        cornerRadius: 14
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.max(implicitHeight, contentItem.implicitHeight + topPadding + bottomPadding)
                        enabled: panel.canUseCurrentExamples && panel.canChoose
                        onClicked: panel.suggestionChosen(modelData.id)
                    }
                }
                Repeater {
                    model: panel.visible && panel.expanded ? panel.backend.askDjHelpSections : []
                    delegate: ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Text {
                            text: modelData.title
                            color: BrandTheme.colors.text
                            font.bold: true
                            font.pixelSize: 17
                            Layout.fillWidth: true
                        }
                        Repeater {
                            model: modelData.examples
                            delegate: GlassButton {
                                required property var modelData
                                objectName: "askDjHelpExample"
                                text: modelData.available ? modelData.text
                                    : modelData.text + "\n" + panel.tr("ask_dj_example_unavailable")
                                iconName: !modelData.available ? "" : modelData.placeholder ? "text_cursor" : "send"
                                tertiary: true
                                wrapText: true
                                textAlignment: Text.AlignLeft
                                font.bold: false
                                font.pixelSize: 16
                                cornerRadius: 14
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.max(implicitHeight, contentItem.implicitHeight + topPadding + bottomPadding)
                                enabled: !!modelData.available && panel.canUseCurrentExamples && panel.canChoose
                                onClicked: panel.exampleChosen(modelData.id)
                            }
                        }
                    }
                }
            }
        }
        GlassButton {
            objectName: "askDjHelpMoreExamples"
            visible: !panel.expanded
            text: panel.tr("more")
            tertiary: true
            Layout.alignment: Qt.AlignRight
            onClicked: panel.showCatalogue()
        }
    }
}
