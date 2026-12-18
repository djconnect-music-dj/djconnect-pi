import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

GlassSheet {
    id: panel
    objectName: "sessionMusicCanvasPanel"
    property var controller: null
    property var translate
    readonly property var state: controller ? controller.state : ({})
    readonly property var target: state.target || ({})
    readonly property bool hasTargetStatusHelp: [
        "waiting_screen", "canvas_upload_unknown", "canvas_switchbot_setup_required", "canvas_context_changed"
    ].includes(target.status)
    readonly property var style: target.style || ({})
    readonly property var geometry: target.screen || ({})
    readonly property string targetId: state.detail_target_id || ""
    readonly property bool presentationAvailable: !!target.presentation_available
    readonly property bool matteSizeAvailable: presentationAvailable && !!target.matte_size_available
        && !!style.matte && style.matte !== "off"
    readonly property bool frameFinishAvailable: presentationAvailable && !!target.frame_available && style.matte === "frame"
    readonly property string forgettableTargetId: state.can_manage ? (target.id || "") : ""
    readonly property string forgetActionText: tr(target.allow_remaining || target.forgetting ? "forget_anyway" : "forget")
    property bool presentationSettingsOpen: false
    property string expandedChoice: ""
    property string screenOrientation: "portrait"
    property var input: null
    signal activity()
    onInputChanged: if (input) Qt.callLater(keepInputVisible)
    onTargetIdChanged: {
        presentationSettingsOpen = false
        expandedChoice = ""
        screenOrientation = "portrait"
    }
    // A transient read removes the entire current target projection, not its selected identity.
    // Keep the disclosure for that retry, but collapse it on a confirmed capability withdrawal.
    onTargetChanged: if (target.id && !target.presentation_available) presentationSettingsOpen = false
    onPresentationSettingsOpenChanged: if (!presentationSettingsOpen) expandedChoice = ""

    function tr(key) { return translate ? translate("canvas_" + key) : "" }
    function showCanvas() { if (controller && controller.open()) open() }
    function status(key) { return tr("state_" + key) }
    function keepInputVisible() {
        if (!input || !input.visible || !keypad.visible || scroller.height <= 0) return
        const margin = 10
        const top = input.mapToItem(scroller, 0, 0).y
        const bottom = top + input.height
        const adjustment = top < margin ? top - margin
            : Math.max(0, bottom - (scroller.height - margin))
        if (adjustment === 0) return
        const first = scroller.originY
        const last = first + Math.max(0, scroller.contentHeight - scroller.height)
        scroller.contentY = Math.max(first, Math.min(last, scroller.contentY + adjustment))
    }
    function selectScreen(id) {
        const previous = targetId
        if (!controller.select(id)) return
        widthInput.text = ""
        heightInput.text = ""
        input = null
        scroller.contentY = 0
        if (id) backButton.forceActiveFocus(Qt.OtherFocusReason)
        else {
            for (let i = 0; i < targets.count; ++i) {
                const row = targets.itemAt(i)
                if (row && row.modelData.id === previous && row.settingsButton.enabled) {
                    row.settingsButton.forceActiveFocus(Qt.OtherFocusReason)
                    break
                }
            }
        }
    }

    Shortcut {
        sequence: "Escape"
        enabled: panel.opened && panel.activeFocus && !forgetConfirmation.visible
        onActivated: {
            if (panel.input) panel.input = null
            else if (panel.expandedChoice) panel.expandedChoice = ""
            else if (panel.state.detail_open) {
                if (panel.state.can_navigate) panel.selectScreen("")
            } else panel.close()
        }
    }

    onClosed: {
        forgetConfirmation.close()
        input = null
        presentationSettingsOpen = false
        expandedChoice = ""
        if (controller && controller.opened) controller.close()
    }
    onForgettableTargetIdChanged: {
        forgetConfirmation.close()
        if (cleanup) cleanup.checked = false
    }
    Connections {
        target: panel.controller
        function onChanged() { if (!panel.controller.opened && panel.visible) panel.close() }
    }

    component CanvasText: Text {
        Accessible.role: Accessible.StaticText
        Accessible.name: text
        color: BrandTheme.colors.text
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.pixelSize: panel.compact ? 18 : 24
        Layout.fillWidth: true
    }
    component CanvasChoice: ColumnLayout {
        id: field
        required property string setting
        required property string selection
        required property var choices
        property string optionPrefix: setting + "_"
        property var applyChoice: value => panel.controller.setChoice(setting, value)
        readonly property bool expanded: panel.expandedChoice === setting
        spacing: 4
        Layout.fillWidth: true
        function choose(value) {
            panel.expandedChoice = ""
            if (value !== selection) applyChoice(value)
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            CanvasText {
                objectName: "musicCanvasChoiceLabel-" + field.setting
                text: panel.tr(field.setting)
                Layout.preferredWidth: 240
                Layout.minimumWidth: 0
                Accessible.ignored: true
            }
            GlassButton {
                objectName: "musicCanvasChoice-" + field.setting
                Layout.fillWidth: true
                Layout.preferredWidth: 240
                Layout.minimumWidth: 52
                implicitHeight: Math.max(panel.compact ? 54 : 62, contentItem.implicitHeight + topPadding + bottomPadding)
                font.pixelSize: panel.compact ? 18 : 23
                tertiary: true
                textAlignment: Text.AlignRight
                wrapText: true
                text: field.selection ? panel.tr(field.optionPrefix + field.selection) : ""
                Accessible.name: panel.tr(field.setting)
                Accessible.description: text
                enabled: !!panel.state.can_edit
                rightPadding: 48
                onClicked: panel.expandedChoice = field.expanded ? "" : field.setting
                FeatureIcon {
                    anchors.right: parent.right
                    anchors.rightMargin: 14
                    anchors.verticalCenter: parent.verticalCenter
                    width: 24; height: 24
                    iconName: "chevron_right"
                    rotation: field.expanded ? -90 : 90
                }
            }
        }
        Repeater {
            model: field.expanded ? field.choices : []
            GlassButton {
                required property string modelData
                objectName: "musicCanvasOption-" + field.setting + "-" + modelData
                Layout.fillWidth: true
                implicitHeight: panel.compact ? 48 : 56
                font.pixelSize: panel.compact ? 18 : 23
                tertiary: true
                textAlignment: Text.AlignLeft
                wrapText: true
                iconName: modelData === field.selection ? "checkmark" : ""
                text: panel.tr(field.optionPrefix + modelData)
                enabled: !!panel.state.can_edit
                onClicked: field.choose(modelData)
            }
        }
    }
    component GeometryInput: RowLayout {
        id: geometryRow
        required property string field
        property alias text: numberInput.text
        Layout.fillWidth: true
        spacing: 12
        CanvasText {
            objectName: "musicCanvasGeometryLabel-" + geometryRow.field
            text: panel.tr(geometryRow.field)
            Accessible.ignored: true
        }
        TextField {
            id: numberInput
            objectName: "musicCanvasGeometryInput-" + geometryRow.field
            Layout.preferredWidth: panel.compact ? 100 : 130
            Layout.minimumHeight: 48
            maximumLength: 4
            horizontalAlignment: Text.AlignRight
            inputMethodHints: Qt.ImhDigitsOnly
            validator: RegularExpressionValidator { regularExpression: /[0-9]{0,4}/ }
            Accessible.name: panel.tr(geometryRow.field)
            selectByMouse: true
            TapHandler {
                onTapped: {
                    panel.activity()
                    panel.input = numberInput
                }
            }
            onActiveFocusChanged: {
                if (activeFocus && panel.input) {
                    panel.input = numberInput
                } else if (panel.input === numberInput) {
                    Qt.callLater(function() {
                        if (!numberInput.activeFocus && panel.input === numberInput) panel.input = null
                    })
                }
            }
            onAccepted: if (panel.input === numberInput) panel.input = null
            Keys.onEscapePressed: event => {
                event.accepted = panel.input === numberInput
                if (event.accepted) panel.input = null
            }
        }
    }

    contentItem: ColumnLayout {
        anchors.fill: parent
        spacing: 0
        Item {
            Layout.fillWidth: true
            Layout.margins: 12
            Layout.preferredHeight: Math.max(56, canvasHeading.implicitHeight)
            GlassButton {
                id: backButton
                objectName: "musicCanvasBack"
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                visible: !!panel.state.detail_open
                iconName: "back"
                Accessible.name: panel.tr("back")
                implicitWidth: 52
                enabled: !!panel.state.can_navigate
                onClicked: panel.selectScreen("")
            }
            ColumnLayout {
                id: canvasHeading
                anchors.centerIn: parent
                width: Math.max(0, parent.width - 128)
                spacing: 2
                FeatureIcon {
                    iconName: "image"
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: panel.compact ? 24 : 36
                    Layout.preferredHeight: Layout.preferredWidth
                    Accessible.ignored: true
                }
                CanvasText {
                    objectName: "musicCanvasTitle"
                    text: panel.tr("title")
                    horizontalAlignment: Text.AlignHCenter
                    font.pixelSize: panel.compact ? 24 : 34
                    font.bold: true
                    Accessible.role: Accessible.Heading
                }
            }
            BrandBusyIndicator {
                objectName: "musicCanvasListProgress"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: 32; height: 32
                running: !!panel.state.busy && !!panel.state.loaded && !panel.state.detail_open
                visible: running
                Accessible.name: panel.tr("working")
            }
            GlassButton {
                objectName: "musicCanvasHideKeypad"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                visible: keypad.visible
                iconName: "chevron_down"
                implicitWidth: 52
                Accessible.name: panel.translate ? panel.translate("keyboard_hide") : ""
                onPressed: panel.activity()
                onClicked: panel.input = null
            }
        }

        RowLayout {
            visible: !!panel.state.notice
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: body.width
            Layout.bottomMargin: 8
            spacing: 12
            CanvasText {
                text: panel.state.notice ? panel.tr(panel.state.notice) : ""
                color: BrandTheme.colors.warning
            }
            GlassButton {
                objectName: "musicCanvasRetry"
                enabled: !panel.state.busy
                text: panel.tr("retry")
                onClicked: panel.controller.refresh(true)
            }
        }

        Flickable {
            id: scroller
            objectName: "musicCanvasScroll"
            onHeightChanged: if (panel.input) Qt.callLater(panel.keepInputVisible)
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: width
            contentHeight: body.height + 24
            boundsBehavior: Flickable.StopAtBounds
            onDraggingChanged: if (dragging) panel.activity()
            onContentYChanged: if (dragging) panel.activity()
            TapHandler {
                onPressedChanged: if (pressed) panel.activity()
            }
            ScrollBar.vertical: ScrollBar {}
            ColumnLayout {
                id: body
                width: Math.max(0, Math.min(scroller.width - 36, panel.compact ? 640 : 800))
                x: (scroller.width - width) / 2
                y: 8
                spacing: 12

                CanvasText {
                    objectName: "musicCanvasConnectionStatus"
                    visible: !!panel.state.offline
                    text: panel.translate ? panel.translate("session_connection_offline") : ""
                    color: BrandTheme.colors.warning
                }

                CanvasText {
                    objectName: "musicCanvasDescription"
                    visible: !panel.state.detail_open
                    text: panel.tr("description")
                    color: BrandTheme.colors.muted
                }
                BrandBusyIndicator {
                    objectName: "musicCanvasInitialProgress"
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredHeight: 42
                    Layout.preferredWidth: 42
                    running: !!panel.state.busy && !panel.state.loaded
                    visible: running
                    Accessible.name: panel.tr("working")
                }
                CanvasText {
                    visible: !!panel.state.loaded && !panel.state.detail_open
                    text: panel.tr(panel.state.targets && panel.state.targets.length ? "choose_screens" : "no_screens")
                    font.bold: true
                }
                CanvasText {
                    objectName: "musicCanvasSelectionFull"
                    visible: !!panel.state.selection_full && !panel.state.detail_open
                        && panel.state.targets.length > panel.state.selected.length
                    text: panel.tr("selection_full")
                    color: BrandTheme.colors.muted
                }
                Repeater {
                    id: targets
                    model: panel.state.loaded && !panel.state.detail_open ? panel.state.targets : []
                    RowLayout {
                        id: screenRow
                        readonly property alias settingsButton: screenSettings
                        required property var modelData
                        Layout.fillWidth: true
                        GlassButton {
                            id: screenToggle
                            objectName: "musicCanvasScreenToggle"
                            Layout.alignment: Qt.AlignTop
                            Layout.preferredWidth: 52
                            Layout.topMargin: (screenSettings.implicitHeight - implicitHeight) / 2
                            padding: 8
                            checkable: true
                            readonly property bool selectedInSnapshot: !!panel.state.enabled
                                && panel.state.selected.indexOf(screenRow.modelData.id) >= 0
                            enabled: !!panel.state.can_edit && (selectedInSnapshot || !panel.state.selection_full)
                            checked: selectedInSnapshot
                            Accessible.role: Accessible.CheckBox
                            Accessible.name: panel.tr("enabled") + " · " + screenRow.modelData.name
                            contentItem: Item {
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: 26; height: width
                                    radius: width / 2
                                    color: "transparent"
                                    border.width: 2
                                    border.color: screenToggle.checked ? BrandTheme.colors.text : BrandTheme.colors.muted
                                    FeatureIcon {
                                        anchors.centerIn: parent
                                        width: 20; height: width
                                        iconName: "checkmark"
                                        visible: screenToggle.checked
                                    }
                                }
                            }
                            onClicked: {
                                panel.controller.toggleTarget(screenRow.modelData.id)
                                checked = Qt.binding(() => selectedInSnapshot)
                            }
                        }
                        GlassButton {
                            id: screenSettings
                            objectName: "musicCanvasScreenSettings"
                            Layout.fillWidth: true
                            text: screenRow.modelData.name
                            selectionFill: screenToggle.selectedInSnapshot
                                ? BrandTheme.alpha(BrandTheme.colors.actionAccent, "32") : "transparent"
                            implicitHeight: Math.max(panel.compact ? 58 : 68,
                                                     contentItem.implicitHeight + topPadding + bottomPadding)
                            Accessible.name: (panel.translate ? panel.translate("settings") : "") + " · " + text
                            Accessible.description: panel.status(screenRow.modelData.status)
                                + (setupHint.visible ? " · " + setupHint.text : "")
                            enabled: !!panel.state.can_open_screen
                            onClicked: panel.selectScreen(screenRow.modelData.id)
                            contentItem: RowLayout {
                                spacing: 12
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    spacing: 3
                                    CanvasText {
                                        objectName: "musicCanvasScreenName"
                                        text: screenSettings.text
                                        font.bold: true
                                        Accessible.ignored: true
                                    }
                                    CanvasText {
                                        objectName: "musicCanvasScreenState"
                                        text: panel.status(screenRow.modelData.status)
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: panel.compact ? 16 : 20
                                        Accessible.ignored: true
                                    }
                                    CanvasText {
                                        id: setupHint
                                        objectName: "musicCanvasScreenSetupHint"
                                        visible: !!screenRow.modelData.show_setup_hint
                                        text: panel.tr("switchbot_ha_setup")
                                        font.pixelSize: panel.compact ? 14 : 18
                                        color: BrandTheme.colors.muted
                                        Accessible.ignored: true
                                    }
                                }
                                FeatureIcon {
                                    iconName: "chevron_right"
                                    Layout.preferredWidth: 24
                                    Layout.preferredHeight: 24
                                    Accessible.ignored: true
                                }
                            }
                        }
                    }
                }
                ColumnLayout {
                    visible: !!panel.target.id
                    Layout.fillWidth: true
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Accessible.role: Accessible.Heading
                        Accessible.name: [targetName.text, targetStatus.text].filter(Boolean).join(" · ")
                        CanvasText {
                            id: targetName
                            objectName: "musicCanvasTargetName"
                            text: panel.target.name || ""
                            horizontalAlignment: Text.AlignHCenter
                            font.bold: true
                            font.pixelSize: panel.compact ? 22 : 30
                            Accessible.ignored: true
                        }
                        CanvasText {
                            id: targetStatus
                            objectName: "musicCanvasTargetStatus"
                            Accessible.ignored: true
                            visible: text.length > 0
                            text: panel.target.status ? panel.status(panel.target.status) : ""
                            horizontalAlignment: Text.AlignHCenter
                            color: BrandTheme.colors.muted
                        }
                    }
                    CanvasText {
                        objectName: "musicCanvasTargetStatusHelp"
                        visible: panel.hasTargetStatusHelp
                        text: visible ? panel.status(panel.target.status + "_help") : ""
                        color: BrandTheme.colors.muted
                    }
                    Item {
                        id: previewArea
                        objectName: "musicCanvasPreviewArea"
                        readonly property real screenRatio: {
                            const width = panel.geometry.width
                            const height = panel.geometry.height
                            if (Number.isInteger(width) && width >= 256 && width <= 8192
                                    && Number.isInteger(height) && height >= 256 && height <= 8192)
                                return width / height
                            return panel.target.adapter === "switchbot" ? 3 / 4 : 16 / 9
                        }
                        readonly property int frameInset: previewFrame.inset
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(panel.compact ? 280 : 500, panel.height * 0.43,
                            Math.max(0, width - 2 * frameInset) / screenRatio + 2 * frameInset)
                        visible: !!panel.target.preview_available
                        MusicCanvasPreviewFrame {
                            id: previewFrame
                            switchBot: panel.target.adapter === "switchbot"
                            finish: panel.style.frame_finish || ""
                            anchors.centerIn: parent
                            width: artwork.paintedWidth + 2 * previewArea.frameInset
                            height: artwork.paintedHeight + 2 * previewArea.frameInset
                            visible: artwork.visible
                        }
                        Image {
                            id: artwork
                            objectName: "musicCanvasPreview"
                            anchors.fill: parent
                            anchors.margins: previewArea.frameInset
                            source: previewArea.visible && panel.controller ? panel.controller.previewSource : ""
                            fillMode: Image.PreserveAspectFit
                            cache: false
                            asynchronous: true
                            visible: status === Image.Ready
                            onStatusChanged: {
                                if (panel.visible && panel.controller && (status === Image.Ready || status === Image.Error))
                                    panel.controller.reportPreviewRendered(source, status === Image.Ready)
                            }
                        }
                    }
                    CanvasText {
                        objectName: "musicCanvasLastConfirmedArtwork"
                        visible: artwork.visible && !!panel.target.last_confirmed_artwork
                        text: panel.tr("last_confirmed_artwork")
                        color: BrandTheme.colors.muted
                        font.pixelSize: panel.compact ? 16 : 20
                    }
                    GlassButton {
                        id: presentationSettings
                        objectName: "musicCanvasPresentationSettings"
                        visible: panel.presentationAvailable
                        enabled: !panel.state.busy
                        Layout.fillWidth: true
                        tertiary: true
                        textAlignment: Text.AlignLeft
                        text: panel.translate ? panel.translate("settings") : ""
                        rightPadding: 48
                        onClicked: panel.presentationSettingsOpen = !panel.presentationSettingsOpen

                        FeatureIcon {
                            anchors.right: parent.right
                            anchors.rightMargin: 14
                            anchors.verticalCenter: parent.verticalCenter
                            width: 24; height: 24
                            iconName: "chevron_right"
                            rotation: panel.presentationSettingsOpen ? 90 : 0
                        }
                    }
                    Loader {
                        objectName: "musicCanvasPresentationFields"
                        active: presentationSettings.visible && panel.presentationSettingsOpen
                        visible: active
                        Layout.fillWidth: true
                        Layout.preferredHeight: item ? item.implicitHeight : 0
                        sourceComponent: ColumnLayout {
                            spacing: 12
                            CanvasChoice {
                                visible: !!panel.target.presentation_available && !!panel.target.per_screen
                                setting: "composition"; selection: panel.style.composition || ""
                                choices: ["central", "free", "full"]
                            }
                            CanvasChoice {
                                visible: !!panel.target.presentation_available && !!panel.target.per_screen
                                setting: "cadence"; selection: panel.style.cadence || ""
                                choices: ["track", "900", "1800", "3600"]
                            }
                            CanvasChoice {
                                visible: !!panel.target.presentation_available
                                setting: "matte"; selection: panel.style.matte || ""
                                choices: panel.target.frame_available ? ["off", "matching", "contrast", "frame"] : ["off", "matching", "contrast"]
                            }
                            CanvasChoice {
                                visible: panel.frameFinishAvailable
                                setting: "frame_finish"; selection: panel.style.frame_finish || ""
                                choices: ["white", "teak", "walnut", "sand_gold", "terracotta"]
                            }
                            CanvasChoice {
                                visible: panel.matteSizeAvailable
                                setting: "matte_size"; selection: panel.style.matte_size || ""
                                choices: ["small", "medium", "large"]
                            }
                            RowLayout {
                                visible: !!panel.target.presentation_available
                                Layout.fillWidth: true
                                spacing: 12
                                CanvasText {
                                    objectName: "musicCanvasTrackTitleLabel"
                                    text: panel.tr("show_track_title")
                                    Accessible.ignored: true
                                }
                                BrandSwitch {
                                    objectName: "musicCanvasTrackTitle"
                                    Layout.minimumHeight: 44
                                    Accessible.name: panel.tr("show_track_title")
                                    enabled: !!panel.state.can_edit
                                    checked: !!panel.style.show_track_title
                                    onClicked: {
                                        panel.controller.setTrackTitle(checked)
                                        checked = Qt.binding(() => !!panel.style.show_track_title)
                                    }
                                }
                            }
                        }
                    }

                    CanvasText {
                        visible: !!panel.target.needs_setup && panel.target.adapter === "switchbot" && !panel.state.can_manage
                        text: panel.tr("switchbot_ha_setup")
                        color: BrandTheme.colors.muted
                    }
                    ColumnLayout {
                        visible: !!panel.state.can_manage && !!panel.target.needs_setup
                        enabled: !!panel.state.can_edit_geometry
                        Layout.fillWidth: true
                        spacing: 8
                        GlassButton {
                            visible: panel.target.adapter === "switchbot" && widthInput.visible && heightInput.visible && orientation.visible
                            Layout.fillWidth: true
                            text: panel.tr("switchbot_13_portrait")
                            wrapText: true
                            onClicked: {
                                widthInput.text = "1200"
                                heightInput.text = "1600"
                                panel.screenOrientation = "portrait"
                                panel.expandedChoice = ""
                                panel.input = null
                            }
                        }
                        GeometryInput {
                            id: widthInput
                            visible: panel.geometry.width === undefined
                            field: "width"
                        }
                        GeometryInput {
                            id: heightInput
                            visible: panel.geometry.height === undefined
                            field: "height"
                        }
                        CanvasChoice {
                            id: orientation
                            visible: panel.geometry.orientation === undefined
                            setting: "orientation"
                            selection: panel.screenOrientation
                            choices: ["portrait", "landscape"]
                            optionPrefix: ""
                            applyChoice: value => panel.screenOrientation = value
                        }
                        CanvasText {
                            text: panel.tr(panel.target.adapter === "samsung" ? "tv_permission" : "screen_setup")
                            color: BrandTheme.colors.muted
                        }
                        GlassButton {
                            objectName: "musicCanvasConnect"
                            Layout.fillWidth: true
                            enabled: !!panel.state.can_edit
                            text: panel.tr("connect")
                            onClicked: {
                                panel.input = null
                                panel.controller.setup(widthInput.text, heightInput.text, panel.screenOrientation)
                            }
                        }
                    }

                    ColumnLayout {
                        visible: !!panel.forgettableTargetId
                        enabled: !!panel.state.can_edit
                        Layout.fillWidth: true
                        spacing: 8
                        CanvasText {
                            objectName: "musicCanvasSharedWarning"
                            visible: !!panel.target.shared
                            text: panel.tr("shared_warning")
                            color: BrandTheme.colors.muted
                        }
                        BrandSwitch {
                            id: cleanup
                            objectName: "musicCanvasCleanupRemote"
                            visible: !!panel.target.remote_cleanup && !panel.target.forgetting
                            text: panel.tr("cleanup_remote")
                            Layout.fillWidth: true
                        }
                        GlassButton {
                            objectName: "musicCanvasForget"
                            Layout.fillWidth: true
                            text: panel.forgetActionText
                            wrapText: true
                            tint: BrandTheme.colors.danger
                            onClicked: forgetConfirmation.open()
                        }
                    }
                }

                CanvasText {
                    visible: !!panel.state.needs_provider
                    text: panel.tr("provider_required")
                    color: BrandTheme.colors.muted
                }
            }
        }
        GlassButton {
            id: refreshArtwork
            objectName: "musicCanvasNewArtwork"
            visible: !!panel.target.artwork_available
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: body.width
            Layout.topMargin: 8
            text: panel.tr("new_artwork")
            iconName: "image"
            busy: !!panel.target.artwork_pending
            enabled: !!panel.state.can_edit && !!panel.target.can_request_artwork
            readonly property string actionTarget: visible && enabled ? (panel.target.id || "") : ""
            property string pressedTarget: ""
            onActionTargetChanged: pressedTarget = ""
            onPressed: pressedTarget = actionTarget
            onCanceled: pressedTarget = ""
            opacity: enabled || busy ? 1 : 0.4
            implicitHeight: Math.max(56, contentItem.implicitHeight + topPadding + bottomPadding)
            Accessible.description: busy ? panel.tr("working") : ""
            // Match the Apple action: keep the icon/title centered as a
            // single group. The spinner overlays a reserved trailing slot.
            contentItem: Item {
                readonly property int sideInset: 34
                implicitWidth: artworkLabel.implicitWidth + sideInset * 2
                implicitHeight: artworkLabel.implicitHeight
                RowLayout {
                    id: artworkLabel
                    objectName: "musicCanvasArtworkLabelGroup"
                    anchors.centerIn: parent
                    width: Math.min(implicitWidth, Math.max(0, parent.width - parent.sideInset * 2))
                    spacing: 10
                    FeatureIcon {
                        objectName: "musicCanvasArtworkGlyph"
                        iconName: refreshArtwork.iconName
                        iconColor: refreshArtwork.foregroundColor
                        Layout.preferredWidth: 26
                        Layout.preferredHeight: 26
                        Accessible.ignored: true
                    }
                    Text {
                        objectName: "musicCanvasArtworkLabel"
                        text: refreshArtwork.text
                        textFormat: Text.PlainText
                        color: refreshArtwork.foregroundColor
                        font: refreshArtwork.font
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.Wrap
                        Layout.minimumWidth: 0
                        Layout.fillWidth: true
                        Accessible.ignored: true
                    }
                }
                Loader {
                    active: refreshArtwork.busy && refreshArtwork.visible
                    visible: active
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 26
                    height: 26
                    sourceComponent: BrandBusyIndicator {
                        objectName: "buttonBusyIndicator"
                        palette.dark: refreshArtwork.foregroundColor
                        running: true
                        Accessible.ignored: true
                    }
                }
            }
            onClicked: {
                const target = pressedTarget
                pressedTarget = ""
                if (target && target === actionTarget) panel.controller.newArtwork()
            }
        }
        GlassButton {
            objectName: "musicCanvasDone"
            visible: !keypad.visible
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: body.width
            Layout.topMargin: 8
            Layout.bottomMargin: 12
            text: panel.tr("done")
            primary: true
            onClicked: panel.close()
        }
        GridLayout {
            id: keypad
            visible: !!panel.input && panel.input.visible
            Layout.fillWidth: true
            Layout.margins: 8
            columns: 6
            Repeater {
                model: ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "⌫", "✓"]
                GlassButton {
                    required property string modelData
                    objectName: "musicCanvasKeypad-" + modelData
                    Layout.fillWidth: true
                    implicitWidth: 44
                    implicitHeight: 46
                    padding: 4
                    text: modelData
                    Accessible.name: modelData === "⌫" ? panel.tr("delete_digit") : modelData === "✓" ? panel.tr("done") : modelData
                    focusPolicy: Qt.NoFocus
                    onPressed: panel.activity()
                    onClicked: {
                        const entry = panel.input
                        if (!entry || !entry.enabled) return
                        if (modelData === "✓") { panel.input = null; return }
                        let start = Math.min(entry.selectionStart, entry.selectionEnd)
                        const end = Math.max(entry.selectionStart, entry.selectionEnd)
                        if (start !== end) entry.remove(start, end)
                        if (modelData === "⌫" && start === end && start > 0) entry.remove(--start, end)
                        if (modelData !== "⌫" && entry.length < 4) entry.insert(start++, modelData)
                        entry.cursorPosition = start
                    }
                }
            }
        }
    }

    GlassPopup {
        id: forgetConfirmation
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(panel.width - 36, 500)
        padding: 20
        modal: true
        focus: true
        background: GlassSurface { elevated: true }
        contentItem: ColumnLayout {
            spacing: 12
            CanvasText {
                objectName: "musicCanvasForgetTitle"
                text: panel.tr("forget") + " — " + (panel.target.name || "")
                font.bold: true
            }
            CanvasText { text: panel.tr("forget_detail") }
            GlassButton {
                objectName: "musicCanvasConfirmForget"
                Layout.fillWidth: true
                enabled: !!panel.forgettableTargetId && !!panel.state.can_edit
                text: panel.forgetActionText
                wrapText: true
                tint: BrandTheme.colors.danger
                onClicked: {
                    forgetConfirmation.close()
                    panel.controller.forget(cleanup.visible && cleanup.checked)
                }
            }
            GlassButton {
                objectName: "musicCanvasCancelForget"
                Layout.fillWidth: true
                text: panel.tr("cancel")
                onClicked: forgetConfirmation.close()
            }
        }
    }
}
