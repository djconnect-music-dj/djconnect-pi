import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme
import "LocalSearch.js" as LocalSearch

Item {
    id: view
    objectName: "logsView"
    required property var backend
    property bool confirmationOpen: false
    property bool findShortcutEnabled: true
    signal clearRequested()
    signal inputActivity()

    readonly property bool compact: width < 900
    readonly property int inset: compact ? 14 : 26
    readonly property var lines: backend.logsText ? backend.logsText.split("\n") : []
    readonly property string newestLine: lines[0] || ""
    property bool searching: false
    property bool keyboardOpen: false
    property int matchIndex: -1
    property string matchQuery: ""
    readonly property string query: searchInput.text.trim()
    readonly property var searchableLines: searching ? lines.map(searchableLine) : []
    readonly property var searchMatches: findMatches(searchableLines, query)
    readonly property var matches: searchMatches.ordered
    readonly property var currentMatch: matches[matchIndex] || null
    property var selectedLine: null

    function tr(key) { backend.translationVersion; return backend.t(key) }
    function searchableLine(line) {
        const ascii = /^[\x00-\x7f]*$/.test(line)
        const search = ascii ? {key: line.toLowerCase(), splits: []} : backend.localSearchIndex(line)
        return {original: line, ascii: ascii, search: search}
    }
    function sourceOffsets(line) {
        // Qt uses UTF-16 offsets. Keep each whole source cluster when its key expands.
        const clusters = /[\s\S][\u0300-\u036f]*/gu
        const offsets = []
        var cluster
        while ((cluster = clusters.exec(line)) !== null) {
            const text = cluster[0]
            const length = text.length === 1 && text.charCodeAt(0) < 128 ? 1 : backend.localSearchKey(text).length
            for (let offset = 0; offset < length; offset++)
                offsets.push({start: cluster.index, end: clusters.lastIndex})
        }
        return offsets
    }
    function findMatches(rows, query) {
        const result = {ordered: [], byRow: {}}
        const needle = backend.localSearchKey(query)
        if (!needle) return result
        for (let row = 0; row < rows.length; row++) {
            const line = rows[row]
            let start = LocalSearch.find(line.search, needle, 0)
            if (start < 0) continue
            const offsets = line.ascii ? null : sourceOffsets(line.original)
            const hits = []
            while (start >= 0) {
                const end = start + needle.length
                const match = {start: offsets ? offsets[start].start : start,
                    end: offsets ? offsets[end - 1].end : end}
                const previous = hits[hits.length - 1]
                if (previous && match.start < previous.end) previous.end = match.end
                else hits.push(match)
                start = LocalSearch.find(line.search, needle, end)
            }
            result.ordered.push({row: row})
            result.byRow[row] = hits
        }
        return result
    }
    function escapeText(value) {
        return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    }
    function lineText(row, text) {
        const rowMatches = searchMatches.byRow[row]
        if (!rowMatches) return escapeText(text)
        const active = currentMatch && currentMatch.row === row
        const color = active ? BrandTheme.colors.actionAccent : BrandTheme.colors.warning
        var styled = ""
        var cursor = 0
        for (const hit of rowMatches) {
            const highlight = '<font color="' + color + '">' + escapeText(text.slice(hit.start, hit.end)) + '</font>'
            styled += escapeText(text.slice(cursor, hit.start)) + (active ? '<b>' + highlight + '</b>' : highlight)
            cursor = hit.end
        }
        return styled + escapeText(text.slice(cursor))
    }
    function moveMatch(step) {
        if (!matches.length) return false
        matchIndex = (matchIndex + step + matches.length) % matches.length
        positionCurrentMatch()
        return true
    }
    function positionCurrentMatch() {
        if (visible && currentMatch) logRows.positionViewAtIndex(currentMatch.row, ListView.Center)
    }
    function positionLatest() {
        if (visible && !query && lines.length) logRows.positionViewAtBeginning()
    }
    function refresh() {
        const y = logRows.contentY
        let index = logRows.indexAt(1, y)
        if (index < 0) index = logRows.indexAt(1, y + logRows.spacing)
        const top = query && logRows.itemAtIndex(index)
        const anchor = top ? {line: lines[index], index: index, offset: top.y - y, query: query} : null
        backend.refreshLogs()
        if (anchor) Qt.callLater(restoreSearchReading, anchor)
        else Qt.callLater(positionLatest)
    }
    function restoreSearchReading(anchor) {
        if (!visible || query !== anchor.query || currentMatch || !lines.length || logRows.moving) return
        const match = lines.indexOf(anchor.line)
        const index = match >= 0 && match === lines.lastIndexOf(anchor.line)
            ? match : Math.min(anchor.index, lines.length - 1)
        logRows.positionViewAtIndex(index, ListView.Beginning)
        logRows.forceLayout()
        const row = logRows.itemAtIndex(index)
        if (row) logRows.contentY = Math.max(logRows.originY, Math.min(row.y - anchor.offset,
            logRows.originY + Math.max(0, logRows.contentHeight - logRows.height)))
    }
    function showSearch(showKeyboard) {
        searching = true
        keyboardOpen = showKeyboard
        searchInput.forceActiveFocus()
    }
    function closeSearch() {
        const restoreFocus = searching && visible && !confirmationOpen
        keyboardOpen = false
        searching = false
        searchInput.clear()
        if (restoreFocus && searchToggle.enabled) searchToggle.forceActiveFocus()
    }
    function submitSearch() {
        keyboardOpen = false
        positionCurrentMatch()
    }
    function selectLogLine(row, text) {
        if (!visible || confirmationOpen || lineSelection.visible || !text || lines[row] !== text) return
        selectedLine = {row: row, revision: backend.logsRevision, text: text}
        lineSelection.open()
    }
    function copySelectedLine() {
        const line = selectedLine
        if (lineSelection.opened && line
            && backend.copyLogSelection(line.row, line.revision, selectionText.selectedText)) {
            lineSelection.close()
        }
    }
    onMatchesChanged: {
        const previousIndex = matchQuery === query ? Math.max(0, matchIndex) : 0
        matchQuery = query
        matchIndex = Math.min(previousIndex, matches.length - 1)
        Qt.callLater(positionCurrentMatch)
    }
    onVisibleChanged: {
        if (visible) Qt.callLater(positionLatest)
        else {
            lineSelection.close()
            closeSearch()
        }
    }
    onNewestLineChanged: Qt.callLater(positionLatest)
    onLinesChanged: if (!lines.length && searching) closeSearch()

    Connections {
        target: view.backend
        function onLogsChanged() { lineSelection.close() }
    }

    Shortcut {
        sequences: [StandardKey.Find]
        enabled: view.visible && view.findShortcutEnabled && !view.confirmationOpen
            && !lineSelection.visible && searchToggle.enabled
        onActivated: view.showSearch(false)
    }

    component LogAction: GlassButton {
        implicitWidth: 48; implicitHeight: 48; padding: 9
    }
    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        Item {
            Layout.fillWidth: true
            Layout.preferredHeight: 58
            Layout.leftMargin: view.inset; Layout.rightMargin: view.inset
            Layout.topMargin: view.inset
            LogAction {
                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                iconName: "back"; Accessible.name: view.tr("close")
                onClicked: view.backend.hideLogs()
            }
            Text {
                anchors.centerIn: parent
                text: view.tr("logs"); font.pixelSize: view.compact ? 24 : 29
                font.bold: true; color: BrandTheme.colors.text
            }
            GlassSurface {
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                width: tools.implicitWidth + 12; height: 54; radius: height / 2
                RowLayout {
                    id: tools
                    anchors.centerIn: parent
                    spacing: 0
                    LogAction {
                        id: searchToggle
                        objectName: "logsSearchOpen"
                        iconName: "search"; Accessible.name: view.tr(view.searching ? "close_search" : "logs_search")
                        checked: view.searching
                        enabled: view.lines.length > 0
                        background: Item {}
                        foregroundColor: checked ? BrandTheme.colors.actionAccent : BrandTheme.colors.text
                        onClicked: view.searching ? view.closeSearch() : view.showSearch(true)
                    }
                    LogAction {
                        objectName: "logsRefresh"
                        iconName: "refresh"; Accessible.name: view.tr("refresh_logs")
                        background: Item {}
                        onClicked: view.refresh()
                    }
                    LogAction {
                        objectName: "logsCopy"
                        iconName: "copy"; Accessible.name: view.tr("copy_logs")
                        enabled: view.lines.length > 0; background: Item {}
                        onClicked: view.backend.copyLogs()
                    }
                    LogAction {
                        objectName: "logsClear"
                        iconName: "trash"; Accessible.name: view.tr("clear_logs")
                        tint: BrandTheme.colors.actionDanger; background: Item {}
                        onClicked: view.clearRequested()
                    }
                }
            }
        }
        GlassCard {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
            Layout.leftMargin: view.inset; Layout.rightMargin: view.inset
            padding: view.compact ? 12 : 20
            spacing: 10

            Control {
                visible: view.searching
                Layout.fillWidth: true
                padding: 4
                background: GlassSurface {
                    radius: 20; interactive: true; focused: searchInput.activeFocus
                }
                contentItem: RowLayout {
                    spacing: 2
                    FeatureIcon { iconName: "search"; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
                    TextField {
                        id: searchInput
                        objectName: "logsSearchInput"
                        Layout.fillWidth: true
                        Layout.minimumHeight: 48
                        background: Item {}
                        placeholderText: view.tr("logs_search")
                        Accessible.name: placeholderText
                        font.pixelSize: view.compact ? 18 : 21
                        maximumLength: 120
                        selectByMouse: true
                        TapHandler { onTapped: view.keyboardOpen = true }
                        Keys.onEscapePressed: if (view.keyboardOpen) view.submitSearch(); else view.closeSearch()
                        Keys.onUpPressed: function(event) { event.accepted = view.moveMatch(-1) }
                        Keys.onDownPressed: function(event) { event.accepted = view.moveMatch(1) }
                        onAccepted: {
                            if (view.keyboardOpen) view.submitSearch()
                            else view.moveMatch(1)
                        }
                    }
                    Text {
                        objectName: "logsSearchMatchCount"
                        visible: view.query.length > 0
                        text: view.matches.length ? (view.matchIndex + 1) + "/" + view.matches.length : "0"
                        Layout.minimumWidth: 44
                        horizontalAlignment: Text.AlignRight
                        Accessible.role: Accessible.StaticText
                        Accessible.name: view.matches.length ? text : view.tr("logs_no_matches")
                        color: BrandTheme.colors.muted; font.pixelSize: 15
                    }
                    LogAction {
                        objectName: "logsPreviousMatch"
                        iconName: "arrow_up"; Accessible.name: view.tr("logs_previous_match")
                        enabled: view.matches.length > 0
                        background: Item {}
                        onClicked: view.moveMatch(-1)
                    }
                    LogAction {
                        objectName: "logsNextMatch"
                        iconName: "arrow_down"; Accessible.name: view.tr("logs_next_match")
                        enabled: view.matches.length > 0
                        background: Item {}
                        onClicked: view.moveMatch(1)
                    }
                    LogAction {
                        objectName: "logsSearchClose"
                        iconName: "close"; Accessible.name: view.tr("close_search")
                        background: Item {}
                        onClicked: view.closeSearch()
                    }
                }
            }
            ListView {
                id: logRows
                objectName: "logRows"
                visible: view.lines.length > 0
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                model: view.lines
                clip: true
                spacing: 3
                activeFocusOnTab: true
                keyNavigationEnabled: true
                onDraggingChanged: if (dragging) view.inputActivity()
                onContentYChanged: if (dragging) view.inputActivity()
                TapHandler {
                    onPressedChanged: if (pressed) view.inputActivity()
                }
                onActiveFocusChanged: {
                    if (!activeFocus) return
                    const item = currentItem
                    if (item && item.y + item.height > contentY && item.y < contentY + height) return
                    const top = indexAt(1, contentY)
                    currentIndex = top >= 0 ? top : indexAt(1, contentY + spacing)
                }
                Keys.onReturnPressed: if (currentItem) view.selectLogLine(currentIndex, currentItem.modelData)
                Keys.onEnterPressed: if (currentItem) view.selectLogLine(currentIndex, currentItem.modelData)
                ScrollBar.vertical: ScrollBar {}
                delegate: RowLayout {
                    id: entry
                    required property int index
                    required property string modelData
                    objectName: "logLine-" + index
                    width: logRows.width - 10
                    spacing: 12
                    TapHandler {
                        gesturePolicy: TapHandler.DragThreshold
                        onLongPressed: view.selectLogLine(entry.index, entry.modelData)
                    }
                    TapHandler {
                        acceptedButtons: Qt.RightButton
                        gesturePolicy: TapHandler.DragThreshold
                        property int pressedRevision: -1
                        onPressedChanged: if (pressed) pressedRevision = view.backend.logsRevision
                        onTapped: if (pressedRevision === view.backend.logsRevision)
                            view.selectLogLine(entry.index, entry.modelData)
                    }
                    Text {
                        text: entry.index + 1
                        font.family: "monospace"; font.pixelSize: view.compact ? 16 : 20
                        color: logRows.activeFocus && logRows.currentIndex === entry.index
                            ? BrandTheme.colors.actionAccent : BrandTheme.colors.disabledText
                        horizontalAlignment: Text.AlignRight
                        Layout.preferredWidth: 46; Layout.alignment: Qt.AlignTop
                    }
                    Text {
                        text: view.lineText(entry.index, entry.modelData)
                        textFormat: Text.StyledText
                        font.family: "monospace"; font.pixelSize: view.compact ? 16 : 20
                        color: BrandTheme.colors.text
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }
            Item {
                visible: view.lines.length === 0
                Layout.fillWidth: true
                Layout.fillHeight: true
                ColumnLayout {
                    anchors.centerIn: parent
                    width: Math.min(parent.width, 420)
                    spacing: 12
                    FeatureIcon {
                        iconName: view.backend.logsReadError ? "info" : "logs"
                        iconColor: view.backend.logsReadError ? BrandTheme.colors.warning : BrandTheme.colors.text
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: 44
                        Layout.preferredHeight: 44
                    }
                    Text {
                        objectName: "logsEmptyMessage"
                        text: view.tr(view.backend.logsReadError ? "logs_read_unavailable" : "logs_empty")
                        color: BrandTheme.colors.muted
                        font.pixelSize: view.compact ? 19 : 23
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "logsReadErrorDetail"
                        visible: text.length > 0
                        text: view.backend.logsReadError
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: view.compact ? 16 : 18
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }
        }
        Text {
            visible: !view.keyboardOpen
            Layout.fillWidth: true
            Layout.leftMargin: view.inset; Layout.rightMargin: view.inset
            Layout.bottomMargin: view.inset
            text: view.tr("log") + ": " + view.backend.logFile
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            font.pixelSize: 15
            color: BrandTheme.colors.muted
        }
        SearchKeyboardDock {
            objectName: "logsSearchDock"
            keyboardName: "logsTouchKeyboard"
            visible: view.keyboardOpen && !view.confirmationOpen
            Layout.fillWidth: true
            backend: view.backend
            target: searchInput
            onSubmitted: view.submitSearch()
            onDismissed: view.keyboardOpen = false
        }
    }

    GlassPopup {
        id: lineSelection
        anchors.centerIn: Overlay.overlay
        modal: true
        focus: true
        width: Math.min(view.width - 2 * view.inset, 760)
        padding: 20
        background: GlassSurface { elevated: true; radius: 24 }
        onOpened: {
            selectionText.forceActiveFocus()
            selectionText.selectAll()
            Qt.callLater(() => {
                if (lineSelection.opened) {
                    const viewport = selectionScroll.contentItem
                    viewport.contentY = viewport.originY
                }
            })
        }
        onAboutToHide: view.selectedLine = null
        contentItem: ColumnLayout {
            spacing: 12
            Text {
                text: view.tr("log_line")
                font.pixelSize: 22
                font.bold: true
                color: BrandTheme.colors.text
            }
            ScrollView {
                id: selectionScroll
                Layout.fillWidth: true
                Layout.preferredHeight: Math.max(64, Math.min(selectionText.implicitHeight, view.height / 2))
                contentWidth: availableWidth
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical: ScrollBar {
                    objectName: "logsLineSelectionScrollBar"
                    policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                    orientation: Qt.Vertical
                    interactive: true
                    width: 36
                    height: selectionScroll.availableHeight
                    minimumSize: Math.min(1, 32 / height)
                    leftPadding: 13
                    rightPadding: 13
                    onPressedChanged: if (pressed) view.inputActivity()
                    onPositionChanged: if (pressed) view.inputActivity()
                }
                TextArea {
                    id: selectionText
                    objectName: "logsLineSelectionText"
                    width: selectionScroll.availableWidth
                    rightPadding: Math.max(leftPadding, selectionScroll.effectiveScrollBarWidth)
                    text: view.selectedLine ? view.selectedLine.text : ""
                    textFormat: TextEdit.PlainText
                    readOnly: true
                    persistentSelection: true
                    selectByMouse: true
                    selectByKeyboard: true
                    wrapMode: TextEdit.Wrap
                    font.family: "monospace"
                    font.pixelSize: view.compact ? 16 : 20
                    Accessible.name: view.tr("log_line")
                    Keys.onPressed: function(event) {
                        if (event.matches(StandardKey.Copy)) {
                            event.accepted = true
                            view.copySelectedLine()
                        }
                    }
                }
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                GlassButton {
                    text: view.tr("close")
                    onClicked: lineSelection.close()
                }
                GlassButton {
                    objectName: "logsLineSelectionCopy"
                    text: view.tr("copy_log_selection")
                    enabled: selectionText.selectedText.length > 0
                    onClicked: view.copySelectedLine()
                }
            }
        }
    }
}
