import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Shapes
import "BrandTheme.js" as BrandTheme
import "ForecastGuidance.js" as ForecastGuidance
import "MoodTheme.js" as MoodTheme

Item {
    id: screen
    property real navigationBottomInset: 112
    objectName: "djSessionScreen"
    // A fullscreen VibeScape visit covers the reader while retaining its place.
    property bool routeOpen: visible
    property bool pollingAllowed: true
    readonly property alias connectionControl: sessionConnectionButton
    property bool vibeScapeActive: false
    onVibeScapeActiveChanged: if (!vibeScapeActive && flowBeforeVibeScape) Qt.callLater(restoreFlowAfterVibeScape)
    property bool vibeScapeAvailable: false
    property bool trackArtworkOverlayOpen: false
    onTrackArtworkOverlayOpenChanged: if (trackArtworkOverlayOpen && owner) owner.clearArtworkPlaybackFeedback()
    property Item trackInsightMoodSurface: null
    property Item introductionNavigationTarget: null
    onTrackInsightMoodSurfaceChanged: if (!trackInsightMoodSurface && toolbarChoice.item?.fromTrackInsight) toolbarChoice.close()
    readonly property bool liveViewOpen: visible && !historical && pollingAllowed
    readonly property bool historyViewOpen: visible && historical && pollingAllowed
    readonly property var visibleTimelineEntries: {
        if (!visible || !historical) return []
        const entries = (state.timeline.entries || []).filter(entry => entry.kind !== "dj_publication")
        // The archive opens with the latest contribution. The explicit
        // read-from-start and forward cursor pages still run chronologically.
        return !currentHistory && state.timeline.window === "tail" ? entries.reverse() : entries
    }
    readonly property var musicCanvas: owner ? owner.musicCanvas : null
    readonly property bool musicCanvasAvailable: liveViewOpen && !vibeScapeActive
        && !!musicCanvas && musicCanvas.available
    onMusicCanvasAvailableChanged: {
        if (musicCanvas) musicCanvas.setToolbarVisible(musicCanvasAvailable)
        if (!musicCanvasAvailable && musicCanvasPanel) musicCanvasPanel.close()
    }
    readonly property var requestedMoments: owner ? owner.requestedMoments : null
    readonly property var flowImpressionPhoto: owner ? owner.flowImpressionPhoto : ({})
    readonly property var savedImpressionPhoto: owner ? owner.savedImpressionPhoto : ({})
    readonly property string playbackOutputDisplayName: {
        backend.translationVersion
        backend.outputDeviceChoices
        backend.outputDeviceId
        backend.trackInsightPlaybackItemId
        const control = state.playback_control || {}
        const playback = state.playback || {}
        const outputs = control.outputs || {}
        const outputId = outputs.origin || (control.volume || {}).output_id || ""
        return backend.sessionOutputDisplayName(playback.target_name || "", playback.item_id || "",
            outputId, outputs.choices || [])
    }
    readonly property var playbackVolumeDisplay: {
        const volume = (state.playback_control || {}).display_volume_percent
        if (typeof volume === "number") return volume
        const observed = owner ? owner.observedSessionVolume : -1
        return observed >= 0 ? observed : null
    }
    function outputDisplayName(name, reported) {
        backend.translationVersion
        return backend.outputDisplayName(name || "", reported, false)
    }
    readonly property var retainedEntryArtwork: owner ? owner.retainedEntryArtwork : ({})
    readonly property string replyFeedbackAnswer: liveViewOpen && !showForecast && !vibeScapeActive && owner
        ? owner.replyFeedbackAnswer : ""
    // Read shared action state once per screen instead of crossing into
    // Python from every retained card and archive row on each refresh.
    readonly property bool sessionBusy: owner.busy
    readonly property bool replyActionsBusy: sessionBusy || owner.questionBusy
    readonly property bool savedReplyActionsBusy: replyActionsBusy || (historical && backend.askDjBusy)
    readonly property bool conversationDraftEnabled: liveViewOpen && !showForecast && !vibeScapeActive
        && state.composer_available && !draft.length && !state.selection.kind && !owner.busy && !owner.questionBusy
    function askAboutHistoryEntry(sessionId, entryId) {
        if (state.standalone_saved_composer) {
            askAboutSavedInChat(sessionId, entryId)
        } else if (owner.selectEntry(sessionId, entryId)) {
            navigate("session")
            composerLoader.open()
        }
    }
    function openConversationDraft(prompt) {
        if (!conversationDraftEnabled || !prompt) return
        draft = prompt
        composerLoader.open()
    }
    readonly property bool inlineQuestionRecovery: pendingQuestionCard.visible && !!pendingQuestionCard.unresolvedText
    component QuestionRecoveryButton: GlassButton {
        required property bool inlineForQuestion
        objectName: inlineForQuestion ? "sessionQuestionInlineRecovery" : "sessionQuestionRecovery"
        readonly property var recovery: screen.state.question_recovery || ({})
        visible: screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive && !!recovery.action
            && inlineForQuestion === screen.inlineQuestionRecovery
        enabled: recovery.action === "review" ? screen.conversationDraftEnabled
            : !screen.owner.busy && !screen.owner.questionBusy && !screen.owner.refreshing
        text: screen.tr(recovery.action === "review" ? "session_review_question"
            : recovery.action === "retry" ? "track_insight_retry_action" : "refresh")
        iconName: recovery.action === "review" ? "text_cursor" : "refresh"
        tertiary: true
        wrapText: true
        Layout.fillWidth: true
        onClicked: {
            if (!visible || !enabled) return
            if (recovery.action === "review")
                screen.openConversationDraft(screen.owner.reviewUnconfirmedQuestion(recovery.request_id))
            else if (recovery.action === "refresh")
                screen.owner.refresh(true)
            else if (recovery.action === "retry") {
                screen.submittingManualQuestion = true
                screen.owner.retryBusyQuestion(recovery.request_id)
                screen.submittingManualQuestion = false
            }
        }
    }
    component CurrentConversationDraftButton: GlassButton {
        required property bool question
        readonly property var reply: screen.state.current_reply
        readonly property string displayedText: (question ? reply.question_text : reply.text) || ""
        visible: screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive
            && !!screen.state.current_reply_actions_available && currentReplySources.ready
            && displayedText.trim().length > 0 && displayedText.trim().length <= 4000
        enabled: screen.conversationDraftEnabled
        iconName: "text_cursor"
        tertiary: true
        padding: 0
        Layout.preferredWidth: 44
        Layout.preferredHeight: 44
        Accessible.name: screen.tr("ask_dj_use_as_draft")
        ToolTip.text: Accessible.name
        ToolTip.visible: hovered
        onClicked: {
            if (!visible || !enabled) return
            screen.openConversationDraft(screen.owner.currentConversationDraft(
                reply.session_id, reply.reply_id, question, displayedText))
        }
    }
    component CurrentConversationMenu: SessionFlowDelete {
        id: conversationMenu
        required property CurrentConversationDraftButton draftAction
        property GlassButton feedbackAction: null
        property SessionCopyableText body: null
        contextText: body && body.copyAllowed ? body : null
        allowed: false
        actionLabel: ""
        scope: JSON.stringify([screen.composerContext, draftAction.reply.reply_id, draftAction.displayedText])
        contextActions: (body && body.copyAllowed ? [{name: "copy", label: screen.tr("copy_notice")}] : [])
            .concat(draftAction.visible && draftAction.enabled
                ? [{name: "draft", label: screen.tr("ask_dj_use_as_draft")}] : [])
            .concat(feedbackAction && feedbackAction.visible && feedbackAction.enabled
                ? [{name: "feedback", label: screen.tr("ask_dj_feedback_title")}] : [])
        onContextActionRequested: name => {
            if (name === "draft") draftAction.clicked()
            else if (name === "feedback") feedbackAction.clicked()
            else if (name === "copy" && body.copyAllowed) {
                body.selectAll()
                body.copy()
                body.deselect()
            }
        }
    }
    onReplyFeedbackAnswerChanged: if (!replyFeedbackAnswer) Qt.callLater(function() {
        if (!screen.replyFeedbackAnswer && replyFeedbackLoader.popupVisible)
            replyFeedbackLoader.item.close()
    })
    Loader {
        id: replyFeedbackLoader
        objectName: "sessionReplyFeedbackLoader"
        property bool requested: false
        readonly property bool popupVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function open() {
            if (!screen.replyFeedbackAnswer) return
            requested = true
            if (item) item.open()
        }

        sourceComponent: AskDjFeedbackPopup {
            parent: screen
            objectName: "sessionReplyFeedbackPopup"
            backend: screen.backend
            translate: screen.tr
            width: Math.min(screen.width - 40, 620)
            answer: screen.replyFeedbackAnswer
            onClosed: {
                screen.owner.clearReplyFeedback()
                Qt.callLater(() => {
                    if (!replyFeedbackLoader.popupVisible) replyFeedbackLoader.requested = false
                })
            }
            onActivity: screen.popupInputActivity()
            onCopyRequested: (note, editedAnswer) => screen.owner.copyReplyFeedback(note, editedAnswer)
            onIssueRequested: {
                if (screen.replyFeedbackAnswer && !screen.owner.openReplyFeedbackIssue())
                    screen.backend.showToastForContext(screen.tr("feedback_unavailable"), "connectivity")
            }
        }
    }
    readonly property bool momentsMenuAvailable: liveViewOpen && !showForecast && !vibeScapeActive
        && ((!!requestedMoments && requestedMoments.available) || (!!owner && owner.forYouAvailable === true))
    readonly property bool liveContributionSurface: liveViewOpen && !showForecast && !vibeScapeActive
        && !trackArtworkOverlayOpen
        && !(composerLoader.panelVisible || sessionIntroduction.panelVisible
            || outputPanelLoader.panelVisible || musicCanvasPanel.panelVisible || sessionDjSettingsLoader.panelVisible
            || endConfirmationLoader.panelVisible || searchPanel.showing || replyFeedbackLoader.popupVisible)
    readonly property var requestedMomentPresentation: requestedMoments ? requestedMoments.presentation : ({})
    readonly property bool personaReactionSurface: liveContributionSurface && !momentsPopup.panelVisible
    readonly property string momentSpeakerSurface: liveContributionSurface ? (momentsPopup.panelVisible ? "requested" : "flow") : ""
    function syncLiveContributionSurfaces() {
        if (!owner) return
        owner.setPersonaReactionSurface(personaReactionSurface)
        owner.setMomentSpeakerSurface(momentSpeakerSurface)
    }
    onPersonaReactionSurfaceChanged: syncLiveContributionSurfaces()
    onMomentSpeakerSurfaceChanged: syncLiveContributionSurfaces()
    component CurrentDJAvatar: SessionConfirmationAvatar {
        id: currentAvatar
        property bool reactionEligible: true
        readonly property bool reactionScopeAvailable: reactionEligible && screen.personaReactionSurface
            && screen.owner.personaReactionAvailable
        reactionAvailable: visible && reactionScopeAvailable
        reactionScopeGeneration: screen.owner.personaReactionScopeGeneration
        momentsLabel: screen.tr("ask_moments_title")
        playfulLabel: screen.tr("session_reaction_playful")
        easterEggLabel: screen.tr("session_reaction_easter_egg")
        reactionHint: screen.tr("session_reaction_avatar_hint")
        onMomentsRequested: momentsPopup.openFrom(currentAvatar)
        onReactionRequested: (kind) => screen.owner.requestPersonaReaction(kind)
    }
    onMomentsMenuAvailableChanged: if (!momentsMenuAvailable && momentsPopup.panelVisible) Qt.callLater(function() {
        if (!screen.momentsMenuAvailable) momentsPopup.close()
    })
    onLiveViewOpenChanged: {
        syncSessionVisibility()
        syncSavedImpressionView()
        if (!liveViewOpen) {
            if (sessionIntroduction) sessionIntroduction.close()
            stopSubmittedQuestionFollowing()
            if (composerLoader && composerLoader.item) composerLoader.item.closeExamples()
            if (outputPopup && outputPopup.speakerChoice) outputPopup.close()
        }
    }
    // Keep an unchanged empty value on cards unrelated to a media update.
    readonly property var emptyEntryMedia: Object.freeze({})
    component PhotoRetainedEntry: SessionRetainedEntry {
        required property string sourceView
        copyHost: screen
        copyMenu: sessionCopyMenu
        copyAllowed: sourceView === "timeline" ? screen.historyViewOpen
            : screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive && !entry.inline_history_only
        copyScope: JSON.stringify([screen.composerContext, sourceView, entry.session_id, entry.entry_id])
        savedPhotoAvailable: screen.savedImpressionPhoto.available === true
            && screen.savedImpressionPhoto.view === sourceView
        savedPhoto: {
            const photo = screen.savedImpressionPhoto
            return photo.view === sourceView && photo.session_id === entry.session_id
                && photo.entry_id === entry.entry_id ? photo : screen.emptyEntryMedia
        }
        compactPhoto: screen.compact
        lowMemoryPhoto: screen.lowMemoryProfile
        entryArtwork: {
            const artwork = screen.retainedEntryArtwork[entry.entry_id]
            return artwork && artwork.view === sourceView && artwork.session_id === entry.session_id
                && (artwork.can_prepare === true || artwork.explicit === true
                    || artwork.revision === (entry.session_media || {}).revision) ? artwork : screen.emptyEntryMedia
        }
        onEntryArtworkRequested: (sessionId, entryId) =>
            screen.owner.prepareRetainedEntryArtwork(sourceView, sessionId, entryId)
        onSavedPhotoRequested: (sessionId, entryId, photoId) => screen.owner.showSavedImpressionPhoto(sessionId, entryId, photoId)
        onSavedPhotoDetailsRequested: frame => photoViewerLoader.openFrom(frame)
    }
    property Item revealedFlowAction: null
    readonly property bool trackArtworkAvailable: playbackMetadata.visible && playbackSources.ready
    readonly property url trackArtworkSource: coverTile.visible && trackArtworkFrame.admittedCover
        ? (owner.playbackArtwork.source || "") : ""
    signal expandTrackArtwork(Item source)
    signal artworkTransportActivated()
    signal popupInputActivity()
    // Observe taps from the ancestor without an overlay above the trash button.
    TapHandler {
        enabled: !!screen.revealedFlowAction
        gesturePolicy: TapHandler.DragThreshold
        onTapped: eventPoint => {
            const action = screen.revealedFlowAction
            if (action && !action.contains(action.mapFromItem(screen, eventPoint.position)))
                action.dismiss()
        }
    }
    property var backend
    readonly property var summaryLocale: Qt.locale(backend ? backend.language : "en")
    property bool historical: false
    property bool currentHistory: false
    property bool returnToAskDj: false
    readonly property bool compact: width < 900
    readonly property bool lowMemoryProfile: backend.releaseProfile === "pi-zero-2w-arm64"
    readonly property real ipadScale: compact ? 1 : Math.min(1.45, width / 835)
    readonly property bool idleWelcome: !historical && state.loaded && !state.session_id && !state.error
    readonly property bool sessionControlsVisible: !historical && state.session_id.length > 0 && !state.owner_read_only
    property var owner: backend.djSession
    property var state: owner.screenState
    readonly property int pendingSeekPosition: state.playback_control.pending_seek_position_ms ?? -1
    readonly property int displayedPlaybackPosition: pendingSeekPosition >= 0 ? pendingSeekPosition
        : owner.displayedPlaybackPositionMilliseconds >= 0 ? owner.displayedPlaybackPositionMilliseconds
        : state.playback.position_ms ?? -1
    readonly property string displayedPlaybackTime: displayedPlaybackPosition >= 0
        ? playbackTimeLabel(displayedPlaybackPosition) : state.playback.time_label || ""
    function playbackTimeLabel(position) {
        function clock(milliseconds) {
            const seconds = Math.floor(milliseconds / 1000)
            return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
        }
        return clock(position) + " / " + clock(state.playback.duration_ms || 0)
    }
    readonly property bool connectionOffline: !backend.demoMode && (state.connection_offline || state.error === "offline")
    onConnectionOfflineChanged: {
        if (!connectionOffline) return
        if (volumePanelLoader) volumePanelLoader.scheduleReload()
        if (outputPopup && outputPopup.opened) outputPopup.reloadPending = true
    }
    readonly property bool connectionRetrying: connectionOffline && owner.connectionReadInFlight
    readonly property bool pairingRecoveryNeeded: !backend.demoMode && backend.paired && !backend.haUrl.trim().length
    readonly property bool connectionMusicUnavailable: !backend.demoMode && !connectionOffline && backend.paired
        && backend.backendAvailable && backend.musicBackendId.length > 0 && !backend.musicBackendAvailable
    readonly property string connectionStatusText: backend.demoMode ? tr("demo_mode")
        : pairingRecoveryNeeded ? tr("session_connection_address_missing")
        : connectionRetrying ? tr("session_connection_retrying") : connectionOffline ? tr("session_connection_offline")
        : connectionMusicUnavailable ? tr("backend_unavailable") : backend.connectionStatusLabel
    readonly property var archiveSessions: visible && historical && !currentHistory && !state.timeline.session
        ? owner.archiveRows : []
    readonly property bool archiveEmpty: historical && !currentHistory && !owner.busy && !state.error
        && state.history_loaded && archiveSessions.length === 0 && !state.timeline.session
    readonly property bool archiveHasOtherWindows: state.archive_older_window
        || state.has_more_sessions || state.has_older_sessions
    readonly property bool sessionVoiceAvailable: backend.sessionVoiceAvailable
    onSessionVoiceAvailableChanged: {
        const choice = toolbarChoice.item
        if (!sessionVoiceAvailable && choice?.field === "voice" && !choice.settingsAction && !choice.errorKey)
            toolbarChoice.close()
    }
    // Keep the canonical rows in the controller, but do not marshal or retain
    // their presentation copy when the low-memory profile is showing Horizon.
    readonly property bool flowProjectionVisible: routeOpen && !historical
        && (!lowMemoryProfile || !showForecast)
    readonly property bool flowReaderVisible: liveViewOpen && !showForecast && !vibeScapeActive
        && !historical && !searchPanel.inlineFiltering
    onFlowReaderVisibleChanged: if (owner) owner.setFlowReaderVisible(flowReaderVisible)
    readonly property var projectedFlow: flowProjectionVisible ? owner.flowRows : []
    property bool paceFlowOpening: false
    readonly property alias displayedFlow: flowSlots.displayed
    onProjectedFlowChanged: syncRowSlots(flowSlots, projectedFlow)
    onArchiveSessionsChanged: syncRowSlots(archiveSlots, archiveSessions)
    onVisibleTimelineEntriesChanged: syncRowSlots(timelineSlots, visibleTimelineEntries)
    // The controller supplies an ordered list of JSON-like values, never
    // mutable QML objects. Compare it directly instead of retaining a second,
    // serialized copy of every card's text and nested data.
    function sameFlowValue(previous, next, depth) {
        if (previous === next) return true
        if (depth >= 32 || previous === null || next === null
                || typeof previous !== "object" || typeof next !== "object") return false
        const isArray = Array.isArray(previous)
        if (isArray !== Array.isArray(next) || (isArray && previous.length !== next.length)) return false
        if (!isArray) {
            const tag = Object.prototype.toString.call(previous)
            // Qt 6.12 exposes nested QVariant maps and lists as reference
            // objects and sequences. Unknown wrappers force a safe rebuild.
            if (tag !== Object.prototype.toString.call(next)) return false
            if (tag === "[object V4Sequence]") {
                if (previous.length !== next.length) return false
                for (let i = 0; i < previous.length; ++i) {
                    if (!sameFlowValue(previous[i], next[i], depth + 1)) return false
                }
                return true
            } else if (tag !== "[object Object]" && tag !== "[object V4ReferenceObject]") return false
        }
        const keys = Object.keys(previous)
        if (keys.length !== Object.keys(next).length) return false
        for (let i = 0; i < keys.length; ++i) {
            const key = keys[i]
            if (!Object.prototype.hasOwnProperty.call(next, key)
                    || !sameFlowValue(previous[key], next[key], depth + 1)) return false
        }
        return true
    }
    // Replace only the changed interval. Keep the original QVariant payloads
    // outside the roles (ListModel would convert nested arrays to models).
    ListModel {
        id: flowSlots
        property var displayed: []
        property int admittedCards: 0
        property var measuredHeights: Object.create(null)
        property real pendingHeightShift: 0
        function settleHeightShift() {
            const shift = pendingHeightShift
            pendingHeightShift = 0
            const flick = historyScroll.contentItem
            if (!shift || !screen.flowReaderVisible || !flick || flick.moving || screen.flowReturn) return
            historyContent.ensurePolished()
            flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + shift)
        }
    }
    // Keep lightweight layout slots for scrolling and only instantiate nearby
    // cards on the compact Pi. Never replace the authorized controller rows.
    readonly property bool limitFlowCards: lowMemoryProfile && flowSlots.count > 16
    // Let compact hardware paint the session header before building the rest
    // of the Flow cards. A hidden reader does not keep its card delegates.
    Timer {
        interval: 16
        repeat: true
        running: screen.lowMemoryProfile && screen.flowProjectionVisible && flowSlots.admittedCards < flowSlots.count
        onTriggered: flowSlots.admittedCards = Math.min(flowSlots.count, flowSlots.admittedCards + 3)
    }
    ListModel { id: archiveSlots; property var displayed: [] }
    ListModel { id: timelineSlots; property var displayed: [] }
    // A bounded window can lose one end as it gains rows at the other.
    // Verify the whole overlap, including edits, before reusing any card.
    function flowOverlap(left, right) {
        if (!left.length || !right.length) return 0
        let start = Math.max(1, left.length - right.length)
        while (start < left.length && !sameFlowValue(left[start], right[0], 0)) ++start
        for (let i = start + 1; i < left.length; ++i) {
            if (!sameFlowValue(left[i], right[i - start], 0)) return 0
        }
        return Math.max(0, left.length - start)
    }
    function syncRowSlots(rowSlots, rows) {
        if (!rowSlots || !rows) return
        const previous = rowSlots.displayed
        if (rowSlots === flowSlots && screen.lowMemoryProfile && rows.length) {
            if (!previous.length) {
                flowSlots.admittedCards = screen.paceFlowOpening ? Math.min(2, rows.length) : rows.length
                screen.paceFlowOpening = false
            } else if (flowSlots.admittedCards >= previous.length) {
                flowSlots.admittedCards = rows.length
            }
        }
        const limit = Math.min(previous.length, rows.length)
        let first = 0
        while (first < limit && sameFlowValue(previous[first], rows[first], 0)) ++first
        if (first === previous.length && first === rows.length) return
        if (rowSlots === flowSlots && first < previous.length && screen.flowReaderVisible
                && !screen.followingQuestion && !screen.flowReturn && historyScroll.contentItem
                && !historyScroll.contentItem.atYBeginning && !historyScroll.contentItem.moving) {
            screen.rememberArtworkReading()
            if (screen.flowReturn) {
                flowReturnRestore.resetIfMissing = false
                flowReturnRestore.restart()
            }
        }
        let tail = 0
        while (tail < limit - first && sameFlowValue(previous[previous.length - tail - 1],
                                                     rows[rows.length - tail - 1], 0)) ++tail
        let removeAt = first
        let insertAt = first
        let kept = first + tail
        if (!kept && limit > 1) {
            kept = flowOverlap(rows, previous)
            if (kept) removeAt = kept
            else {
                kept = flowOverlap(previous, rows)
                insertAt = kept
            }
        }
        // Two separate edits can surround an unchanged, focused card.
        // Keep equal runs at the same indices unless this is a sliding window.
        if (previous.length === rows.length && kept === first + tail && limit - kept > 2) {
            const end = limit - tail
            const edits = []
            let start = first
            for (let i = first + 1; i < end - 1; ++i) {
                if (!sameFlowValue(previous[i], rows[i], 0)) continue
                if (start < i) edits.push({index: start, count: i - start})
                start = i + 1
            }
            edits.push({index: start, count: end - start})
            for (let i = edits.length - 1; i >= 0; --i)
                rowSlots.remove(edits[i].index, edits[i].count)
            rowSlots.displayed = rows
            for (const edit of edits)
                rowSlots.insert(edit.index, Array(edit.count).fill({ occupied: true }))
            return
        }
        if (previous.length > kept) rowSlots.remove(removeAt, previous.length - kept)
        rowSlots.displayed = rows
        if (rows.length > kept) rowSlots.insert(insertAt, Array(rows.length - kept).fill({ occupied: true }))
    }
    readonly property var contentDeletion: state.content_delete || ({})
    readonly property bool canDeleteUnrelatedContent: !!contentDeletion.available
        && !contentDeletion.flow_request_blocks_deletion && !backend.askDjUnrelatedDeletionBlocked
    function deleteContent(kind, sessionId, identifier, contributionConfirmation) {
        if (!owner.beginContentDelete(kind, sessionId, identifier)) return
        contentDeletePanel.contributionConfirmation = contributionConfirmation === true
        contentDeletePanel.open()
    }
    component SessionTimingCard: GlassCard {
        id: timingCard
        required property string startedAt
        readonly property string started: screen.displayDate(startedAt)
        visible: started.length > 0
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            FeatureIcon { iconName: "history"; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
            Text {
                text: screen.tr("session_start_metadata").replace("%1", timingCard.started)
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: screen.compact ? 17 : 20
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
        }
    }
    component ArchiveSessionRow: GlassButton {
        required property var modelData
        id: archiveRow
        signal sessionRequested(string sessionId)
        readonly property bool opening: screen.sessionBusy && screen.openingArchiveSessionId === modelData.session_id
        readonly property string lifecycleNote: modelData.lifecycle_status === "INTERRUPTED"
            ? screen.tr("session_history_interrupted") : ""
        Layout.fillWidth: true
        implicitHeight: Math.max(78, contentItem.implicitHeight + topPadding + bottomPadding)
        objectName: "sessionArchiveRow"
        Accessible.description: lifecycleNote
        contentItem: RowLayout {
            spacing: 12
            ArchiveMoodMark {
                objectName: "sessionArchiveMoodMark"
                metrics: archiveRow.modelData.summary_metrics || []
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Text {
                    objectName: "sessionArchiveRowTitle"
                    text: archiveRow.text
                    font: archiveRow.font
                    color: archiveRow.foregroundColor
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "sessionArchiveRowStatus"
                    text: archiveRow.lifecycleNote
                    visible: text.length > 0
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: BrandTheme.colors.muted
                    font.pixelSize: 16
                    Accessible.ignored: true
                    Layout.fillWidth: true
                }
                Repeater {
                    objectName: "sessionArchiveSummary"
                    model: (archiveRow.modelData.summary_metrics || [])
                        .filter(metric => metric.label !== "session_summary_mood")
                    SessionSummaryMetric {
                        compactMetric: true
                        labelOverride: modelData.label === "session_summary_tracks" ? "session_archive_tracks"
                            : modelData.label === "session_summary_moments" ? "session_archive_moments" : ""
                    }
                }
            }
            Loader {
                Layout.preferredWidth: 22
                Layout.preferredHeight: Layout.preferredWidth
                active: archiveRow.opening
                sourceComponent: BrandBusyIndicator {
                    objectName: "sessionArchiveRowOpening"
                    running: visible
                }
                FeatureIcon {
                    objectName: "sessionArchiveRowChevron"
                    anchors.fill: parent
                    visible: !archiveRow.opening
                    iconName: "chevron_right"
                    iconColor: BrandTheme.colors.muted
                    Accessible.ignored: true
                }
            }
        }
        enabled: !screen.sessionBusy && !screen.archiveIntent
        opacity: enabled || opening ? 1 : 0.4
        text: {
            screen.backend.translationVersion
            if (!modelData.session_id) return ""
            return screen.owner.formatArchiveTiming(modelData) || screen.tr("session_title")
        }
        onClicked: sessionRequested(modelData.session_id)
    }

    component SavedInterruptionNote: Text {
        visible: screen.historical && !!screen.state.timeline.session
            && screen.state.timeline.session.lifecycle_status === "INTERRUPTED"
        text: screen.tr("session_history_interrupted")
        textFormat: Text.PlainText
        color: BrandTheme.colors.muted
        font.pixelSize: 17
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
    }

    component LiveMomentCard: GlassCard {
        id: liveCard
        objectName: "sessionLiveMomentCard"
        artworkTint: currentMomentArtworkFrame.artworkTint
        currentMoment: modelData.current
        trailingRevealWidth: deleteAction.revealWidth
        required property var modelData
        Layout.fillWidth: true
        property alias bodyItem: momentBody
        property bool requestedResult: false
        readonly property var musicOrigin: modelData.music_origin_display || ({})
        readonly property var impression: modelData.live_impression_display || ({})
        readonly property var impressionPhoto: requestedResult && screen.requestedMoments
            ? screen.requestedMoments.photo
            : (screen.flowImpressionPhoto || {}).moment_id === modelData.moment_id ? screen.flowImpressionPhoto : ({})
        function chooseImpressionPhoto(photoId) {
            if (requestedResult)
                screen.requestedMoments.selectPhoto(modelData.moment_id, screen.requestedMomentPresentation.generation, photoId)
            else screen.owner.selectFlowImpressionPhoto(screen.state.session_id, modelData.moment_id, photoId)
        }
        property string expandedImpressionId: ""
        readonly property bool impressionExpanded: expandedImpressionId.length > 0
            && expandedImpressionId === modelData.moment_id
        readonly property bool dialogueAvailable: screen.state.composer_available && liveSources.ready
            && (requestedResult ? screen.state.contribution_exploration && !!screen.requestedMomentPresentation.dialogue_available
                : typeof modelData.dialogue_deadline === "number")
        readonly property bool canAsk: dialogueAvailable && !screen.owner.busy && !screen.owner.questionBusy
        function askAbout() {
            if (requestedResult) {
                tellMore()
                return
            }
            if (canAsk && screen.owner.selectMoment(screen.state.session_id, modelData.moment_id))
                composerLoader.open()
        }
        function tellMore() {
            if (!canAsk) return
            screen.followQuestionReply = true
            const sent = requestedResult
                ? screen.owner.exploreRequestedMoment(screen.state.session_id, modelData.moment_id)
                : screen.owner.exploreMoment(screen.state.session_id, modelData.moment_id)
            if (!sent)
                screen.followQuestionReply = false
            else if (requestedResult)
                momentsPopup.close()
        }
        SessionFlowDelete {
            id: deleteAction
            objectName: "sessionDeleteLiveMoment"
            compactContributionMenu: true
            card: liveCard
            dismissalSurface: screen
            allowed: screen.liveViewOpen && screen.canDeleteUnrelatedContent && liveSources.ready
                && !!screen.state.session_id && !!modelData.moment_id
                && !screen.owner.busy && !screen.owner.questionBusy && !screen.showForecast
                && !screen.vibeScapeActive && !screen.connectionOffline
                && (!liveCard.requestedResult || momentsPopup.panelOpened)
            scope: JSON.stringify([screen.composerContext, screen.state.session_id, modelData.moment_id,
                liveCard.requestedResult ? screen.requestedMomentPresentation.generation : null])
            actionLabel: screen.tr("session_content_delete_action")
            contextText: momentBody.copyAllowed ? momentBody : null
            contextActions: (momentBody.copyAllowed ? [{name: "copy", label: screen.tr("copy_notice")}] : [])
                .concat(liveCard.canAsk && screen.state.contribution_exploration
                    ? [{name: "explore", label: screen.tr("ask_dj_tell_more")}] : [])
            onContextActionRequested: name => {
                if (name === "explore" && liveCard.canAsk && screen.state.contribution_exploration) liveCard.tellMore()
                else if (name === "copy" && momentBody.copyAllowed) {
                    momentBody.selectAll()
                    momentBody.copy()
                    momentBody.deselect()
                }
            }
            onDeleteRequested: {
                if (liveCard.requestedResult) {
                    if (screen.owner.beginRequestedMomentDelete(screen.state.session_id, modelData.moment_id)) {
                        contentDeletePanel.contributionConfirmation = true
                        contentDeletePanel.open()
                    }
                } else {
                    screen.deleteContent("moment", screen.state.session_id, modelData.moment_id, true)
                }
            }
        }
        RowLayout {
            visible: liveSources.ready
            Layout.fillWidth: true
            spacing: 8
            SessionContributionHeading {
                iconName: modelData.flow_bulletin === true ? "newspaper"
                    : modelData.moment_type === "music_announcement" ? "megaphone" : "sparkles"
                label: screen.tr(modelData.flow_bulletin === true ? "session_dj_bulletin"
                    : modelData.moment_type === "music_announcement" ? "session_music_announcement" : "session_dj_contribution")
            }
            GlassButton {
                objectName: "sessionLiveAskAbout"
                visible: liveCard.dialogueAvailable
                enabled: liveCard.canAsk
                iconName: "chat"
                tertiary: true
                padding: 0
                Layout.preferredWidth: 44; Layout.preferredHeight: 44
                Layout.alignment: Qt.AlignTop
                Accessible.name: screen.tr("session_ask_about")
                ToolTip.text: Accessible.name
                ToolTip.visible: hovered
                onClicked: liveCard.askAbout()
            }
        }
        MusicOriginDetails {
            visible: liveSources.ready && !!liveCard.musicOrigin.relation_key
            origin: liveCard.musicOrigin
            translate: screen.tr
        }
        readonly property bool scopedMomentArtwork: !requestedResult && screen.liveContributionSurface
            && modelData.current && !!screen.owner.momentArtwork.source
            && screen.owner.momentArtwork.moment_id === modelData.moment_id
        ColumnLayout {
            objectName: "sessionMomentArtworkCard"
            visible: liveSources.ready && liveCard.scopedMomentArtwork
            Layout.fillWidth: true
            GlassArtworkFrame {
                Connections {
                    target: screen.owner
                    function onArtworkAboutToChange() { currentMomentArtworkFrame.invalidatePalette() }
                }
                id: currentMomentArtworkFrame
                objectName: "sessionMomentArtworkFrame"
                backend: screen.backend; imageItem: currentMomentArtworkImage
                leaseKey: screen.scopeProfileId + "|" + screen.state.session_id + "|" + modelData.moment_id
                admissionCheck: function() {
                    return liveSources.ready && liveCard.scopedMomentArtwork
                }
                Layout.preferredWidth: 100 * (screen.owner.momentArtwork.width || 100) / Math.max(screen.owner.momentArtwork.width || 100, screen.owner.momentArtwork.height || 100)
                Layout.preferredHeight: 100 * (screen.owner.momentArtwork.height || 100) / Math.max(screen.owner.momentArtwork.width || 100, screen.owner.momentArtwork.height || 100)
                Layout.alignment: Qt.AlignLeft
                Image {
                    id: currentMomentArtworkImage
                    objectName: "sessionMomentArtworkImage"
                    sourceSize: Qt.size(192, 192)
                    source: parent.visible ? (screen.owner.momentArtwork.source || "") : ""
                    cache: false; asynchronous: true; retainWhileLoading: false
                    fillMode: Image.PreserveAspectFit
                    anchors.fill: parent
                    Accessible.name: screen.owner.momentArtwork.artist || ""
                }
            }
        }
        LiveImpressionLayout {
            id: impressionLayout
            objectName: "sessionLiveImpressionLayout"
            artwork: impressionArtwork
            ColumnLayout {
                id: impressionArtwork
                objectName: "sessionLiveImpressionArtworkColumn"
                visible: liveSources.ready && !!liveCard.impression.lead && (!!liveCard.impressionPhoto.source
                    || !!liveCard.impressionPhoto.status || impressionPhotoChoices.photoIds.length > 1)
                Layout.fillWidth: true
                Layout.maximumWidth: impressionLayout.artworkMaximumWidth
                Layout.alignment: Qt.AlignTop
                spacing: 8
                LiveImpressionPhoto {
                    id: liveImpressionFrame
                    photo: liveSources.ready ? liveCard.impressionPhoto : ({})
                    namePrefix: liveCard.requestedResult ? "requestedLiveImpression" : "flowLiveImpression"
                    detailsLabel: screen.tr("live_impression_view_photo")
                    compact: screen.compact
                    lowMemory: screen.lowMemoryProfile
                    onDetailsRequested: photoViewerLoader.openFrom(liveImpressionFrame)
                }
                BrandBusyIndicator {
                    objectName: "liveImpressionPhotoProgress"
                    visible: liveSources.ready && liveCard.impressionPhoto.status === "loading"
                    running: visible
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: 42
                    Layout.preferredHeight: 42
                    Accessible.name: screen.tr("live_impression_view_photo")
                }
                Text {
                    visible: liveSources.ready && liveCard.impressionPhoto.status === "unavailable"
                    text: screen.tr("live_impression_photo_unavailable")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: BrandTheme.colors.muted
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "liveImpressionPhotoRetry"
                    visible: liveSources.ready && liveCard.impressionPhoto.status === "unavailable"
                        && !!liveCard.impressionPhoto.can_retry
                    text: screen.tr("live_impression_retry_photo")
                    tertiary: true
                    wrapText: true
                    onClicked: liveCard.chooseImpressionPhoto(impressionPhotoChoices.selection.photo_id)
                }
                RowLayout {
                    id: impressionPhotoChoices
                    objectName: liveCard.requestedResult ? "requestedLiveImpressionPhotos" : "flowLiveImpressionPhotos"
                    readonly property var selection: liveCard.requestedResult ? screen.requestedMomentPresentation : liveCard.impressionPhoto
                    readonly property var photoIds: liveSources.ready ? selection.photo_ids || [] : []
                    visible: photoIds.length > 1
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: impressionPhotoChoices.photoIds.length > 1 ? impressionPhotoChoices.photoIds : []
                        GlassButton {
                            required property string modelData
                            required property int index
                            objectName: (liveCard.requestedResult ? "requestedLiveImpressionPhoto-" : "flowLiveImpressionPhoto-") + index
                            Layout.fillWidth: true
                            wrapText: true
                            primary: modelData === impressionPhotoChoices.selection.photo_id
                            text: screen.tr("live_impression_photo_choice").replace("%1", index + 1)
                            onClicked: liveCard.chooseImpressionPhoto(modelData)
                        }
                    }
                }
            }
            ColumnLayout {
                objectName: "sessionLiveImpressionNarrativeColumn"
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignTop
                spacing: 8
                LiveImpressionEvent {
                    visible: liveSources.ready && !!liveCard.impression.lead
                    impression: liveCard.impression
                    translate: screen.tr
                }
                RowLayout {
                    visible: liveSources.ready
                    Layout.fillWidth: true
                    spacing: screen.compact ? 12 : 16
                    CurrentDJAvatar {
                        id: settingsConfirmationAvatar
                        objectName: modelData.current ? "sessionCurrentMomentIdentity" : "sessionConfirmationAvatar"
                        visible: modelData.settings_confirmation === true
                        reactionEligible: modelData.current === true
                        mood: screen.state.mood || ""
                        momentsAvailable: modelData.current && screen.momentsMenuAvailable
                    }
                    CurrentDJAvatar {
                        id: currentMomentAvatar
                        objectName: "sessionCurrentMomentIdentity"
                        visible: modelData.current && modelData.settings_confirmation !== true
                        mood: screen.state.mood || ""
                        momentsAvailable: screen.momentsMenuAvailable
                        Layout.preferredWidth: screen.compact ? 52 : 76
                        Layout.preferredHeight: Layout.preferredWidth
                        Layout.alignment: Qt.AlignTop
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        SessionCopyableText {
                            id: momentBody
                            objectName: "sessionLiveMomentBody"
                            visible: modelData.private_bulletin_headlines !== true
                            copyHost: screen
                            useCardMenu: true
                            onCardMenuRequested: position => deleteAction.openContext(momentBody, position)
                            copyAllowed: visible && screen.liveViewOpen && !screen.showForecast
                                && !screen.vibeScapeActive && liveCard.dialogueAvailable
                                && (!liveCard.requestedResult || momentsPopup.panelOpened)
                                && !liveCard.impression.lead && !liveCard.musicOrigin.relation_key
                            copyScope: JSON.stringify([screen.composerContext, modelData.moment_id,
                                liveCard.requestedResult ? screen.requestedMomentPresentation.generation : null])
                            text: liveCard.impressionExpanded ? modelData.body : (liveCard.impression.lead || modelData.body)
                            wrapMode: TextEdit.WordWrap
                            TapHandler {
                                enabled: liveCard.canAsk
                                onTapped: screen.state.contribution_exploration ? liveCard.tellMore() : liveCard.askAbout()
                            }
                        }
                        GlassButton {
                            objectName: "sessionLiveImpressionExpand"
                            visible: !!liveCard.impression.lead && liveCard.impression.lead !== modelData.body
                            text: screen.tr(liveCard.impressionExpanded ? "live_impression_read_less" : "live_impression_read_more")
                            wrapText: true
                            tertiary: true
                            onClicked: liveCard.expandedImpressionId = liveCard.impressionExpanded ? "" : modelData.moment_id
                        }
                        GlassButton {
                            objectName: "sessionMusicOriginDiscover"
                            visible: liveCard.dialogueAvailable && !!liveCard.musicOrigin.can_discover_original
                            enabled: liveCard.canAsk
                            text: screen.tr("music_origin_discover")
                            wrapText: true
                            Layout.fillWidth: true
                            tertiary: true
                            onClicked: screen.discoverMusicOrigin(screen.state.session_id, modelData.moment_id,
                                                                  liveCard.requestedResult ? "requested" : "moment")
                        }

                    }
                }
            }
        }
        Text {
            objectName: "sessionLiveMomentDate"
            visible: liveSources.ready && (!screen.compact || modelData.settings_confirmation === true) && text.length > 0
            text: screen.displayDate(modelData.occurred_at)
            color: BrandTheme.colors.muted
            font.pixelSize: 16
            textFormat: Text.PlainText
        }
        GlassButton {
            objectName: "sessionMomentPlayOnSpeaker"
            readonly property var speaker: screen.owner ? (screen.owner.momentSpeaker || {}) : ({})
            readonly property bool uncertain: (speaker.uncertain || []).includes(modelData.moment_id)
            visible: liveSources.ready && !!modelData.speaker_replay
                && speaker.surface === (liveCard.requestedResult ? "requested" : "flow")
            enabled: !speaker.pending && !uncertain
            busy: speaker.pending === modelData.moment_id
            text: screen.tr(uncertain ? "session_speaker_replay_uncertain" : "session_speaker_replay")
            iconName: "speaker"
            wrapText: true
            onClicked: screen.owner.playMomentOnSpeaker(modelData.moment_id)
        }
        GlassButton {
            objectName: "sessionOpenMomentInsight"
            readonly property var reference: (screen.state.moment_insight_offer || {}).reference || ({})
            visible: screen.liveViewOpen && liveSources.ready && modelData.current && reference.moment_id === modelData.moment_id
            text: screen.tr("session_moment_insight_open")
            iconName: "trackInsight"
            wrapText: true
            Layout.fillWidth: true
            onClicked: screen.owner.openMomentTrackInsight(reference.action_id)
        }
        GlassButton {
            objectName: "sessionPrepareArtwork"
            visible: liveSources.ready && modelData.current && screen.state.artwork_prepare.available && screen.state.artwork_prepare.moment_id === modelData.moment_id
            text: screen.tr(screen.state.artwork_prepare.status === "loading" ? "session_artwork_loading" : "session_artwork_load")
            enabled: !screen.owner.busy && !screen.owner.questionBusy
            onClicked: screen.owner.prepareArtwork(screen.state.session_id, modelData.moment_id)
        }
        Text {
            objectName: "sessionPrepareArtworkStatus"
            visible: modelData.current && liveSources.ready && (screen.state.artwork_prepare.status === "unavailable" || screen.state.artwork_prepare.status === "uncertain")
            text: screen.tr(screen.state.artwork_prepare.status === "uncertain" ? "session_artwork_uncertain" : "session_artwork_unavailable")
            textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 20; wrapMode: Text.WordWrap; Layout.fillWidth: true
        }
        SessionAttribution {
            id: liveSources
            compactCredits: !bulletinSources.length && !["dj_bulletin", "live_impression"].includes(modelData.moment_type)
            bulletinSources: modelData.bulletin_sources || []
            privateBulletinHeadlines: modelData.private_bulletin_headlines === true
            sources: bulletinSources.length ? [] : modelData.display_sources || []
            sourceHeading: liveCard.impression.lead ? screen.tr("sources") : ""
            individualSourceLinks: true
            requiresSpotify: modelData.requires_spotify_attribution === true || liveCard.scopedMomentArtwork
            spotifyURL: modelData.spotify_source_url || (liveCard.scopedMomentArtwork ? screen.owner.momentArtwork.source_url : "")
            Layout.fillWidth: true
        }

    }
    readonly property string scopeProfileId: state.owner_profile_id || backend.activeProfileId
    readonly property string artworkTint: {
        if (!visible || historical || showForecast) return ""
        if (trackArtworkFrame.artworkTint) return trackArtworkFrame.artworkTint
        if (!liveMomentRows) return ""
        for (var i = 0; i < liveMomentRows.count; i++) {
            var card = liveMomentRows.itemAt(i)
            if (card && card.visible && card.modelData.current) return card.artworkTint
        }
        return ""
    }
    property string draft: ""
    property int draftEditRevision: 0
    onDraftChanged: draftEditRevision += 1
    property bool followQuestionReply: false
    property string pendingReplyId: ""
    property bool submittingManualQuestion: false
    property var submittedQuestion: null
    readonly property bool followingQuestion: followQuestionReply || !!submittedQuestionAnchor
    readonly property string submittedQuestionAnchor: {
        const target = state.submitted_question_target || {}
        if (!submittedQuestion || target.session_id !== submittedQuestion.session_id
                || target.client_message_id !== submittedQuestion.client_message_id) return ""
        return target.kind === "retained" ? "retained:" + target.entry_id : target.kind
    }
    onSubmittedQuestionAnchorChanged: {
        submittedQuestionPosition.stop()
        if (!submittedQuestionAnchor) return
        submittedQuestionPosition.tries = 0
        submittedQuestionPosition.lastGeometry = ""
        submittedQuestionPosition.restart()
    }
    function stopSubmittedQuestionFollowing() {
        if (submittedQuestionPosition) submittedQuestionPosition.stop()
        submittedQuestion = null
    }
    readonly property string composerContext: state.session_id + "|" + scopeProfileId + "|" + (state.owner_epoch || 0)
    readonly property var replyPlaybackOffer: state.reply_playback || ({})
    // A runtime refresh replaces the offer map even when no card has an offer.
    // Let unrelated cards observe only its scalar identity.
    readonly property string replyPlaybackEntryId: replyPlaybackOffer.entry_id || ""
    readonly property bool replyOutputOffered: replyPlaybackOffer.output === true
    property var awaitingReplyOutput: null
    onReplyOutputOfferedChanged: if (replyOutputOffered && awaitingReplyOutput) replyOutputPosition.restart()
    function chooseReplyPlayback(entryId, actionId) {
        if (owner.playReplyChoice(entryId, actionId) && !replyOutputOffered) {
            awaitingReplyOutput = {entryId, context: composerContext, position: historyScroll.contentItem.contentY}
        }
    }
    readonly property string playbackMenuScope: JSON.stringify([
        state.playback.item_id || "", state.playback.source_url || "", state.playback.target_name || ""
    ])
    readonly property string pendingBasicPlaybackCommand: {
        const control = state.playback_control
        return control.status === "sending" && ["play", "pause", "next", "previous"].includes(control.pending_command)
            ? control.pending_command : ""
    }
    readonly property string playbackOutputScope: JSON.stringify([
        backend ? backend.outputDeviceId : "", state.playback.target_name || ""
    ])
    onPlaybackOutputScopeChanged: {
        const requestedOutput = outputPopup && outputPopup.pendingOutput ? outputPopup.pendingOutput.id : ""
        closePlaybackPanels(!!requestedOutput && backend.outputDeviceId === requestedOutput)
    }
    onPlaybackMenuScopeChanged: {
        if (transportPanel) transportPanel.close()
        if (volumePanelLoader) volumePanelLoader.scheduleReload()
        if (outputPopup && outputPopup.opened) {
            if (outputPopup.speakerChoice) outputPopup.close()
            else outputPopup.reloadPending = true
        }
    }
    function closePlaybackPanels(keepOutputs) {
        if (transportPanel) transportPanel.close()
        if (volumePanelLoader) volumePanelLoader.close()
        if (outputPopup && !keepOutputs) outputPopup.close()
    }
    property bool forecastMode: false
    property var flowBeforeForecast: null
    property var flowBeforeVibeScape: null
    // One return only: retain IDs and fingerprints, never hidden cards or their prose.
    property var flowImpressionsBeforeForecast: null
    function flowImpressionRevision(row) {
        const impression = row.live_impression_display || {}
        if (row.state === "source_withdrawn" || !impression.lead) return ""
        return Qt.md5(JSON.stringify([row.revision || "", impression.lead, row.text || "", row.body || ""]))
    }
    function rememberFlowImpressionExpansion() {
        if (!lowMemoryProfile) return
        const rows = Object.create(null)
        for (let i = 0; i < conversationRows.count; i++) {
            const card = flowCardAt(conversationRows, i)
            if (!card || !card.impressionExpanded) continue
            const row = card.modelData
            const id = row.entry_id || row.moment_id
            const revision = flowImpressionRevision(row)
            if (id && revision) rows[(row.entry_id ? "entry:" : "moment:") + id] = revision
        }
        flowImpressionsBeforeForecast = {context: composerContext, rows: rows}
    }
    function restoreFlowImpressionExpansion(card) {
        const saved = flowImpressionsBeforeForecast
        if (!saved || saved.context !== composerContext || !card) return
        const row = card.modelData
        const id = row.entry_id || row.moment_id
        const expected = saved.rows[(row.entry_id ? "entry:" : "moment:") + id]
        if (id && expected && expected === flowImpressionRevision(row)) card.expandedImpressionId = id
    }
    readonly property bool showForecast: !historical && state.forecast_supported && forecastMode
    readonly property bool flowSearchBlocked: showForecast || vibeScapeActive
    onFlowSearchBlockedChanged: if (flowSearchBlocked && searchPanel && searchPanel.showing) searchPanel.closeSearch()
    property Item pullRefreshView: null
    property bool historyPullRefreshing: false
    property bool historyToolbarRefreshing: false
    readonly property bool historyReadOutstanding: !!archiveIntent || historyReadPending || owner.busy
    readonly property string historyPullScope: JSON.stringify([
        scopeProfileId, currentHistory, (state.timeline.session || {}).session_id || ""
    ])
    function clearHistoryRefreshIndicators() {
        historyPullRefreshing = false
        historyToolbarRefreshing = false
    }
    onHistoryReadOutstandingChanged: if (!historyReadOutstanding) clearHistoryRefreshIndicators()
    onHistoryPullScopeChanged: clearHistoryRefreshIndicators()
    onHistoryViewOpenChanged: {
        if (!historyViewOpen) clearHistoryRefreshIndicators()
        syncSavedImpressionView()
    }
    function syncSavedImpressionView() {
        if (owner) owner.setSavedImpressionView(historyViewOpen ? "timeline" : liveViewOpen && !showForecast ? "flow" : "")
        if (owner && !historyViewOpen && (!liveViewOpen || showForecast))
            owner.observeRetainedEntryArtwork("", "", [])
        else retainedCoverVisibility.start()
    }
    function refreshRuntime(view) {
        owner.refresh(true)
        if (owner.refreshing) {
            if (view) pullRefreshView = view
            backend.showToastForContext(screen.tr("refreshing"), "refresh")
        }
    }
    function refreshHistoryFromPull() {
        refreshHistory(true)
        historyPullRefreshing = historyReadOutstanding
    }
    function refreshDisplayedSession() {
        if (!toolbarRefresh.enabled) return
        if (historical) {
            refreshHistory(true)
            historyToolbarRefreshing = historyReadOutstanding
        } else refreshRuntime(null)
        backend.pollSharedSettings()
    }

    readonly property bool playbackArtworkWanted: visible && !historical
        && (!showForecast || !!screen.state.forecast.now_playing)
    onPlaybackArtworkWantedChanged: if (owner) owner.setPlaybackArtworkVisible(playbackArtworkWanted)

    function syncMediaVisibility() {
        if (!owner) return
        owner.setContentDeleteVisible(visible && !showForecast)
        owner.setArchiveDeleteVisible(visible && historical && !currentHistory)
        owner.setPlaybackControlsVisible(visible && !historical && !showForecast)
        owner.setMomentArtworkVisible(visible && !historical && !showForecast)
        owner.setPlaybackArtworkVisible(playbackArtworkWanted)
    }
    function syncSessionVisibility() {
        if (owner) owner.setViewActive(liveViewOpen)
    }
    Component.onCompleted: {
        syncRowSlots(flowSlots, projectedFlow)
        syncRowSlots(timelineSlots, visibleTimelineEntries)
        syncRowSlots(archiveSlots, archiveSessions)
        syncSessionVisibility()
        syncLiveContributionSurfaces()
        syncMediaVisibility()
        syncSavedImpressionView()
        if (musicCanvas) musicCanvas.setToolbarVisible(musicCanvasAvailable)
    }
    onShowForecastChanged: {
        if (showForecast) {
            stopSubmittedQuestionFollowing()
            closePlaybackPanels()
        }
        else {
            if (forecastScroll && forecastScroll.contentItem) forecastScroll.contentItem.cancelFlick()
            restoreFlowAfterForecast()
            if (flowImpressionsBeforeForecast) Qt.callLater(function() {
                if (!screen.showForecast) screen.flowImpressionsBeforeForecast = null
            })
        }
        syncMediaVisibility()
        syncSavedImpressionView()
    }
    onStateChanged: {
        if (submittedQuestion && ["", "uncertain", "failed", "busy", "reference_unavailable"].includes(state.question_status))
            stopSubmittedQuestionFollowing()
        if (endConfirmationLoader && endConfirmationLoader.panelVisible && !endConfirmationLoader.item.currentSession)
            endConfirmationLoader.close()
        if (contentDeletePanel && contentDeletePanel.opened && state.content_delete
                && (!state.content_delete.status
                    || (!state.content_delete.available && !state.content_delete.status_available)))
            contentDeletePanel.close()
        if (archiveDeleteLoader && archiveDeleteLoader.panelOpened && state.archive_delete
                && !state.archive_delete.status && !state.archive_delete.running) archiveDeleteLoader.close()
        var control = state.playback_control
        if (!control) return
        if (volumePanelLoader && (!control.available || !control.volume_supported)) volumePanelLoader.close()
        if (outputPopup && (!control.available || !control.outputs_supported
                || (outputPopup.speakerChoice && !control.speaker_choice_available
                    && !outputPopup.switchingOutput))) outputPopup.close()
    }
    onComposerContextChanged: {
        if (searchPanel && searchPanel.inlineOpen) searchPanel.closeSearch(false)
        clearFlowReturn()
        flowBeforeForecast = null
        flowBeforeVibeScape = null
        flowImpressionsBeforeForecast = null
        flowSlots.measuredHeights = Object.create(null)
        flowSlots.pendingHeightShift = 0
        if (forecastScroll && forecastScroll.contentItem)
            forecastScroll.insetBounds.rewind()
        forecastMode = false
        closeTransient()
        if (historyReadPending && historyReadKind === "current") {
            historyRead.stop()
            historyReadPending = false
            navigate("session")
        }
    }
    function clearComposerDraft() {
        draft = ""
        if (composerLoader && composerLoader.item) composerLoader.item.clearInput()
    }
    function clearComposer() {
        stopSubmittedQuestionFollowing()
        followQuestionReply = false
        pendingReplyId = ""
        clearComposerDraft()
        if (composerLoader) composerLoader.close()
        if (owner) owner.clearSelection()
    }
    function discoverMusicOrigin(sessionId, contributionId, source) {
        followQuestionReply = true
        if (!owner.discoverMusicOrigin(sessionId, contributionId, source)) {
            followQuestionReply = false
            return
        }
        if (source === "requested") momentsPopup.close()
        if (historical) navigate("session")
    }
    function submitQuestion() {
        // A local demo answer can arrive before sendQuestion returns.
        if (backend.demoMode) followQuestionReply = true
        submittingManualQuestion = !backend.demoMode
        const sent = owner.sendQuestion(draft)
        submittingManualQuestion = false
        if (!sent) {
            if (backend.demoMode) followQuestionReply = false
            return
        }
        forecastMode = false
        clearComposerDraft()
        composerLoader.close()
    }
    property string proposedMood: "groove"
    readonly property string searchTarget: historical ? ((state.timeline.session || {}).session_id || "") : state.session_id
    property string appliedSearchTarget: ""
    readonly property bool archiveSearchAvailable: historical && !currentHistory && !state.timeline.session
        && (backend.demoMode || (state.search_available && backend.paired))
    readonly property bool searchAvailable: !flowSearchBlocked
        && (archiveSearchAvailable || ((backend.demoMode || state.search_available) && searchTarget.length > 0))
    readonly property string searchLabel: tr(archiveSearchAvailable ? "session_archive_search" : "session_search")
    property real readingOffset: 0
    function readingAnchor() {
        if (!historical || !historyRows) return ""
        const flick = historyScroll.contentItem
        const top = historyContent.mapFromItem(flick, 0, 0).y
        for (var i = 0; i < historyRows.count; i++) {
            var card = historyRows.itemAt(i)
            if (!card || card.y + card.height <= top) continue
            var y = card.mapToItem(flick, 0, 0).y
            if (y + card.height > 0) { readingOffset = y; return card.modelData.entry_id }
        }
        readingOffset = 0
        return ""
    }
    property string pendingReadingAnchor: ""
    function restoreReading(anchor) { pendingReadingAnchor = anchor; readingRestore.restart() }
    Timer {
        id: readingRestore
        interval: 32
        onTriggered: {
            var anchor = screen.pendingReadingAnchor
            if (!screen.historical) return
            var flick = historyScroll.contentItem
            if (flick.dragging) return
            if (!anchor) { historyScroll.insetBounds.rewind(); return }
            for (var i = 0; i < historyRows.count; i++) {
                var card = historyRows.itemAt(i)
                if (card && card.modelData.entry_id === anchor) {
                    var delta = card.mapToItem(flick, 0, 0).y - screen.readingOffset
                    flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + delta)
                    return
                }
            }
            historyScroll.insetBounds.rewind()
        }
    }
    // Only identity/position survives the history view, never a cached body.
    property var flowReturn: null
    property string flowReturnMomentFallback: ""
    function clearFlowReturn() {
        flowReturnRestore.stop()
        flowReturnRestore.artworkTries = 0
        flowReturnRestore.artworkLayout = ""
        flowReturnRestore.resetIfMissing = true
        flowReturnRestore.fallbackOffset = null
        flowReturn = null
        flowReturnMomentFallback = ""
    }
    function captureFlowPosition() {
        const flick = historyScroll.contentItem
        flick.cancelFlick()
        if (!flick.atYBeginning) rememberFlow()
        const saved = {context: composerContext,
            anchor: flick.atYBeginning ? null : flowReturn, offset: flick.contentY - historyScroll.insetBounds.start}
        clearFlowReturn()
        return saved
    }
    function keepFlowPositionForVibeScape() {
        if (!showForecast) flowBeforeVibeScape = captureFlowPosition()
    }
    function restoreFlowAfterVibeScape() {
        if (vibeScapeActive) return
        const saved = flowBeforeVibeScape
        flowBeforeVibeScape = null
        if (!liveViewOpen || !saved || saved.context !== composerContext) return
        if (showForecast) flowBeforeForecast = saved
        else restoreFlowPosition(saved)
    }
    function restoreFlowAfterForecast() {
        const saved = flowBeforeForecast
        flowBeforeForecast = null
        restoreFlowPosition(saved)
    }
    function restoreFlowPosition(saved) {
        if (!saved || !liveViewOpen || saved.context !== composerContext) return
        clearFlowReturn()
        flowReturn = saved.anchor
        flowReturnRestore.fallbackOffset = saved.offset
        flowReturnRestore.restart()
    }
    function rememberFlow() {
        clearFlowReturn()
        if (historical || showForecast || !state.session_id) return
        followQuestionReply = false
        stopSubmittedQuestionFollowing()
        replyRestore.stop()
        currentReplyPosition.stop()
        pendingQuestionPosition.stop()
        // Use actual visible order, including current-only replies above saved rows.
        var best = null
        const flick = historyScroll.contentItem
        const top = historyContent.mapFromItem(flick, 0, 0).y
        const bottom = top + flick.height
        const groups = [liveMomentRows, conversationRows]
        for (const rows of groups) {
            for (let i = 0; i < rows.count; ++i) {
                // Both groups share the column. Only resolve a loaded card and
                // map its exact anchor if its row intersects the viewport.
                const row = rows.itemAt(i)
                if (!row || row.y >= bottom || row.y + row.height <= top) continue
                const card = rows === conversationRows ? row.item : row
                if (!card || !card.visible) continue
                const y = card.mapToItem(flick, 0, 0).y
                if (y + card.height > 0 && y < flick.height && isFinite(y) && Math.abs(y) <= 1000000 && (!best || y < best.offset)) {
                    best = {session: state.session_id, profile: scopeProfileId,
                        kind: card.modelData.entry_id ? "conversation" : "moment",
                        id: card.modelData.entry_id || card.modelData.moment_id, offset: y}
                }
            }
        }
        if (currentReplyCard.visible && state.current_reply.reply_id) {
            var replyY = currentReplyCard.mapToItem(historyScroll.contentItem, 0, 0).y
            if (replyY + currentReplyCard.height > 0 && replyY < historyScroll.contentItem.height && isFinite(replyY) && Math.abs(replyY) <= 1000000 && (!best || replyY < best.offset)) {
                best = {session: state.session_id, profile: scopeProfileId,
                    kind: "current_reply", id: state.current_reply.reply_id, offset: replyY}
            }
        }
        // Playback is a navigation fallback only; existing admitted prose keeps priority.
        if (!best && playbackMetadata.visible && playbackSources.ready && state.playback.item_id) {
            var playbackY = playbackMetadata.mapToItem(historyScroll.contentItem, 0, 0).y
            if (playbackY + playbackMetadata.height > 0 && playbackY < historyScroll.contentItem.height && isFinite(playbackY) && Math.abs(playbackY) <= 1000000) {
                best = {session: state.session_id, profile: scopeProfileId,
                    kind: "playback", id: state.playback.item_id, offset: playbackY}
            }
        }
        flowReturn = best
    }
    function rememberArtworkReading() {
        for (var i = 0; i < liveMomentRows.count; i++) {
            var card = liveMomentRows.itemAt(i)
            var body = card ? card.bodyItem : null
            if (!body || !body.visible) continue
            var y = body.mapToItem(historyScroll.contentItem, 0, 0).y
            if (y <= 0 && y + body.height > 0 && isFinite(y) && Math.abs(y) <= 1000000) {
                clearFlowReturn()
                flowReturn = {session: state.session_id, profile: scopeProfileId,
                    kind: "moment_text", id: card.modelData.moment_id, offset: y}
                return
            }
        }
        rememberFlow()
    }
    function flowIdentityPresent(saved) {
        if (!saved || typeof saved.id !== "string" || saved.id.length === 0 ||
                typeof saved.offset !== "number" || !isFinite(saved.offset) || Math.abs(saved.offset) > 1000000) return false
        if (saved.kind === "playback") return state.playback.item_id === saved.id && playbackSources.ready
        if (saved.kind === "current_reply") return state.current_reply.reply_id === saved.id
        if (saved.kind === "moment" || saved.kind === "moment_text") return state.moments.some(function(row) { return row.moment_id === saved.id }) ||
            displayedFlow.some(function(item) {
                var row = item.contribution
                return !item.bulletin && row.kind === "dj_moment" && row.session_id === state.session_id && row.moment_id === saved.id
            })
        if (saved.kind === "conversation") return owner.retainedFlowAnchor(saved.session, saved.id).present === true
        return false
    }
    function flowCardAt(rows, index) {
        var delegate = rows.itemAt(index)
        return rows === conversationRows && delegate ? delegate.item : delegate
    }
    function findFlowCard(field, identity, match) {
        var groups = [liveMomentRows, conversationRows]
        for (var g = 0; g < groups.length; g++) {
            for (var i = 0; i < groups[g].count; i++) {
                var card = flowCardAt(groups[g], i)
                if (card && card.visible && card.modelData[field] === identity && match(card.modelData)) return card
            }
        }
        return null
    }
    function flowTarget(saved) {
        if (saved.kind === "playback") return playbackMetadata.visible ? playbackMetadata : null
        if (saved.kind === "current_reply") return currentReplyCard.visible ? currentReplyCard : null
        var nativeRow = saved.kind === "moment" || saved.kind === "moment_text"
        var card = findFlowCard(nativeRow ? "moment_id" : "entry_id", saved.id,
                                function(row) { return !nativeRow || !row.entry_id })
        if (!card && nativeRow) {
            card = findFlowCard("moment_id", saved.id, function(row) {
                return row.kind === "dj_moment" && row.session_id === state.session_id
            })
        } else if (!card) {
            // The canonical entry must still authorize matching the exact Moment.
            const retained = owner.retainedFlowAnchor(saved.session, saved.id)
            if (typeof retained.moment_id === "string") {
                flowReturnMomentFallback = retained.moment_id
                card = findFlowCard("moment_id", retained.moment_id, function(row) { return !row.entry_id })
            }
        }
        return card && saved.kind === "moment_text" ? card.bodyItem : card
    }
    Timer {
        id: flowReturnRestore
        objectName: "sessionArtworkReadingRestore"
        interval: 32
        property int artworkTries: 0
        property bool resetIfMissing: true
        property var fallbackOffset: null
        property string artworkLayout: ""
        function finishMissingTarget(flick) {
            if (fallbackOffset !== null) {
                historyContent.ensurePolished()
                flick.ensurePolished()
                flick.contentY = historyScroll.insetBounds.clamp(historyScroll.insetBounds.start + fallbackOffset)
            } else if (resetIfMissing) historyScroll.insetBounds.rewind()
            screen.clearFlowReturn()
        }
        onTriggered: {
            var saved = screen.flowReturn
            if (!saved && fallbackOffset === null) return
            var flick = historyScroll.contentItem
            if (!screen.visible || screen.historical || screen.showForecast || screen.followingQuestion || flick.dragging || flick.moving) { screen.clearFlowReturn(); return }
            if (fallbackOffset !== null && !screen.liveViewOpen) { screen.clearFlowReturn(); return }
            // Re-resolve admission and the visual item on every bounded attempt.
            if (saved && (saved.session !== screen.state.session_id || saved.profile !== screen.scopeProfileId)) {
                if (fallbackOffset === null && resetIfMissing) historyScroll.insetBounds.rewind()
                screen.clearFlowReturn()
                return
            }
            if (!saved || !screen.flowIdentityPresent(saved)) {
                finishMissingTarget(flick)
                return
            }
            historyContent.ensurePolished()
            var target = screen.flowTarget(saved)
            artworkTries++
            if (!target || !target.visible || target.height <= 0 || flick.contentHeight + 1 < historyContent.implicitHeight) {
                if (artworkTries < 8) restart()
                else finishMissingTarget(flick)
                return
            }
            target.ensurePolished(); flick.ensurePolished()
            var delta = target.mapToItem(flick, 0, 0).y - saved.offset
            flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + delta)
            var mark = [historyContent.implicitHeight, flick.contentHeight, flick.height, target.width, target.height, target.mapToItem(historyContent, 0, 0).y].join("|")
            var settled = artworkLayout === mark && Math.abs(target.mapToItem(flick, 0, 0).y - saved.offset) <= 1
            artworkLayout = mark
            if (!settled && artworkTries < 8) restart()
            else screen.clearFlowReturn()
        }
    }
    property string historyReadProfile: ""
    property bool historyReadPending: false
    property string historyReadKind: "archive"
    property string historyReadSession: ""
    property bool historyReadManual: false
    function openCurrentHistory(manual) {
        if (!state.session_id) return
        if (!historical) rememberFlow()
        historyReadPending = true
        historyReadKind = "current"
        historyReadManual = !!manual
        historyReadSession = state.session_id
        historyReadProfile = scopeProfileId
        navigate("session-history")
        owner.closeSaved()
        historyRead.restart()
    }
    function openArchive(manual) {
        clearFlowReturn()
        historyReadPending = true
        historyReadKind = "archive"
        historyReadManual = !!manual
        historyReadProfile = scopeProfileId
        navigate("history")
        owner.closeSaved()
        historyRead.restart()
    }
    Timer {
        id: historyRead
        interval: 0
        onTriggered: {
            if (screen.historyReadPending && screen.visible && screen.historical && screen.historyReadProfile === screen.scopeProfileId && !screen.owner.busy) {
                if (screen.historyReadKind === "archive" && !screen.currentHistory) screen.owner.loadHistory(screen.historyReadManual)
                else if (screen.historyReadKind === "current" && screen.currentHistory && screen.historyReadSession === screen.state.session_id) screen.owner.readCurrentHistory(screen.historyReadManual)
                screen.historyReadPending = false
                screen.historyReadManual = false
                screen.historyReadSession = ""
                screen.historyReadProfile = ""
            }
        }
    }
    readonly property bool historyNavigationBlocked: searchPanel.showing || archiveDeleteLoader.panelVisible || contentDeletePanel.visible
        || moreChoices.panelVisible || connectionInfoLoader.panelVisible || toolbarChoice.panelVisible
    readonly property string timelineExtendScope: historyViewOpen && timelineExtend.visible && timelineExtend.enabled
        && backend.paired && !backend.demoMode && !historyNavigationBlocked && !state.error
        && !owner.refreshing && !historyReadPending
        ? JSON.stringify([historyPullScope, state.timeline.revision, state.timeline.next_cursor]) : ""
    function navigateBackFromHistory() {
        if (!historical) return
        if (returnToAskDj) {
            returnToAskDj = false
            owner.closeSaved()
            navigate("askdj")
            return
        }
        if (currentHistory) {
            owner.closeSaved()
            navigate("session")
            if (!flowReturn) {
                const flick = historyScroll.contentItem
                flick.cancelFlick()
                historyScroll.insetBounds.rewind()
            }
        } else if (state.timeline.session) returnArchiveDetail()
        else { owner.closeSaved(); navigate("more") }
    }
    function refreshHistory(manual) {
        if (!historical) return
        if (state.timeline.session) owner.refreshSaved(readingAnchor(), !!manual)
        else if (currentHistory) openCurrentHistory(manual)
        else if (state.history_loaded) refreshArchiveList(manual)
        else openArchive(manual)
        if (manual && historyReadOutstanding)
            backend.showToastForContext(screen.tr("refreshing"), "refresh")
    }
    property var archiveIntent: null
    property string openingArchiveSessionId: ""
    property bool archiveReadActive: false
    property bool archiveMoreLoading: false
    property var archiveReturn: null
    property var archiveDetailReturn: null
    property string archiveLayoutMark: ""
    property int archivePositionTries: 0
    property bool archivePositionApplied: false
    readonly property bool archivePositionPending: archivePosition.running
    function scheduleArchivePosition() {
        archiveLayoutMark = ""; archivePositionTries = 0; archivePositionApplied = false
        archivePosition.restart()
    }
    function cancelArchiveRead() { archiveRead.stop(); archivePosition.stop(); archiveIntent = null; archiveReadActive = false; archiveMoreLoading = false; archiveReturn = null }
    function rememberArchive() {
        archiveReturn = null
        var flick = historyScroll.contentItem
        if (flick.dragging) return
        historyContent.ensurePolished()
        const top = historyContent.mapFromItem(flick, 0, 0).y
        const bottom = top + flick.height
        for (var i = 0; i < archiveRows.count; i++) {
            var row = archiveRows.itemAt(i)
            if (!row || row.y >= bottom || row.y + row.height <= top) continue
            var y = row.mapToItem(flick, 0, 0).y
            if (y + row.height > 0 && y < flick.height && isFinite(y) && Math.abs(y) <= 1000000) {
                archiveReturn = {id: row.modelData.session_id, profile: scopeProfileId, offset: y}
                return
            }
        }
    }
    function openArchiveSession(sessionId) {
        if (!visible || !historical || currentHistory || state.timeline.session || owner.busy || archiveIntent) return
        if (!archiveSessions.some(function(row) { return row.session_id === sessionId })) return
        rememberArchive(); archiveDetailReturn = archiveReturn; archiveReturn = null
        openingArchiveSessionId = sessionId
        owner.openSaved(sessionId)
        if (!owner.busy) openingArchiveSessionId = ""
    }
    function returnArchiveDetail() {
        var saved = archiveDetailReturn
        const source = archiveSearchOrigin && archiveSearchOrigin.sessionId === searchTarget ? archiveSearchOrigin : null
        archiveSearchOrigin = null
        const anchor = readingAnchor()
        owner.closeSaved(anchor, readingOffset)
        archiveDetailReturn = null; archiveReturn = saved
        if (source && source.scope === composerContext && archiveSearchAvailable) {
            pendingArchiveSearchReturn = source
            Qt.callLater(restoreArchiveSearch)
            return
        }
        archiveIntent = {profile: scopeProfileId}
        archiveRead.restart()
    }
    function changeArchiveWindow(direction) {
        if (!visible || !historical || currentHistory || state.timeline.session || owner.busy || archiveIntent || archiveReadActive) return
        if (direction === "older" && !state.has_older_sessions) return
        if (direction === "newer" && !state.has_newer_sessions) return
        if (direction === "newest" && !state.archive_older_window) return
        rememberArchive()
        var saved = archiveReturn
        archiveReturn = null; archivePosition.stop(); archiveReadActive = true
        if (direction === "older") owner.olderSessions(saved ? saved.id : "", saved ? saved.offset : 0)
        else if (direction === "newer") owner.newerSessions()
        else owner.loadHistory()
    }
    function refreshArchiveList(manual) {
        if (!visible || !historical || currentHistory || state.timeline.session || archiveIntent || archiveReadActive) return
        rememberArchive()
        archiveIntent = {profile: scopeProfileId, manual: !!manual}
        archiveRead.restart()
    }
    function loadMoreArchive() {
        if (!historyViewOpen || !archiveMore.visible || !archiveMore.enabled || searchPanel.showing) return
        rememberArchive()
        archiveReadActive = true
        owner.moreHistory()
        archiveReadActive = owner.busy
        archiveMoreLoading = archiveReadActive
    }
    Timer {
        id: archiveRead; interval: 0
        onTriggered: {
            var intent = screen.archiveIntent
            if (!intent || screen.owner.busy) return
            if (screen.visible && screen.historical && !screen.currentHistory && !screen.state.timeline.session && intent.profile === screen.scopeProfileId) { screen.archiveReadActive = true; screen.owner.refreshArchive(!!intent.manual) }
            screen.archiveIntent = null
        }
    }
    Timer {
        id: archivePosition; objectName: "sessionArchivePositionTimer"; interval: 32
        onTriggered: {
            var saved = screen.archiveReturn
            var flick = historyScroll.contentItem
            if (!screen.visible || !screen.historical || screen.currentHistory || screen.state.timeline.session || !saved || saved.profile !== screen.scopeProfileId || flick.dragging) { screen.archiveReturn = null; return }
            if (!saved.id) { historyScroll.insetBounds.rewind(); screen.archiveReturn = null; return }
            historyContent.ensurePolished()
            var target = null
            for (var i = 0; i < archiveRows.count; i++) {
                var card = archiveRows.itemAt(i)
                if (card && card.modelData.session_id === saved.id) { target = card; break }
            }
            screen.archivePositionTries++
            var ready = target && archiveRows.count === screen.archiveSessions.length && flick.contentHeight + 1 >= historyContent.implicitHeight
            var mark = ready ? [archiveRows.count, historyContent.implicitHeight, flick.contentHeight, flick.height, target.y, target.height].join("|") : ""
            if (!ready || mark !== screen.archiveLayoutMark) {
                screen.archiveLayoutMark = mark; screen.archivePositionApplied = false
                if (screen.archivePositionTries < 8) archivePosition.restart()
                else { historyScroll.insetBounds.rewind(); screen.archiveReturn = null }
                return
            }
            var destination = historyScroll.insetBounds.clamp(flick.contentY + target.mapToItem(flick, 0, 0).y - saved.offset)
            if (screen.archivePositionApplied && Math.abs(flick.contentY - destination) < 1) { screen.archiveReturn = null; return }
            flick.contentY = destination; screen.archivePositionApplied = true
            if (screen.archivePositionTries < 8) archivePosition.restart()
            else screen.archiveReturn = null
        }
    }
    property var searchReturn: null
    property var searchRefreshIntent: null
    readonly property bool searchRefreshPending: !!searchRefreshIntent
    function cancelSearchRead() { searchRead.stop(); searchPosition.stop(); searchRefreshIntent = null; searchReturn = null }
    function rememberSearch() {
        searchReturn = null
        const rows = archiveSearchAvailable ? archiveSearchRows : searchRows
        for (var i = 0; i < rows.count; i++) {
            var card = rows.itemAt(i)
            if (!card) continue
            var y = card.mapToItem(searchScroll.contentItem, 0, 0).y
            if (y + card.height > 0 && y < searchScroll.contentItem.height && isFinite(y) && Math.abs(y) <= 1000000) {
                searchReturn = {id: searchPanel.matchId(card.modelData), offset: y,
                    selectedId: searchPanel.selectedMatchId, selectedIndex: searchPanel.selectedMatchIndex}
                return
            }
        }
    }
    function refreshSearchResults() {
        if (!searchPanel.showing || archiveSearchAvailable || !searchPanel.hasSearchResults || searchRefreshPending) return
        rememberSearch()
        searchRefreshIntent = {session: state.search.session_id, query: state.search.query, profile: scopeProfileId}
        searchRead.restart()
    }
    function scheduleArchiveSearchPosition() {
        if (archiveSearchAvailable && searchReturn && searchPanel.matchingQuery
                && "sessions" in searchPanel.result) searchPosition.restart()
    }
    Timer {
        id: searchRead; interval: 0
        onTriggered: {
            var intent = screen.searchRefreshIntent
            if (!intent || screen.owner.busy) return
            if (searchPanel.showing && !screen.archiveSearchAvailable && searchPanel.hasSearchResults
                    && intent.profile === screen.scopeProfileId && intent.session === screen.state.search.session_id
                    && intent.query === screen.state.search.query) screen.owner.refreshSearch()
            screen.searchRefreshIntent = null
        }
    }
    Timer { objectName: "sessionSearchRevalidationTimer"; interval: 15000; repeat: true; running: searchPanel.showing; onTriggered: screen.refreshSearchResults() }
    Timer {
        id: searchPosition; interval: 32
        onTriggered: {
            var saved = screen.searchReturn
            screen.searchReturn = null
            var flick = searchScroll.contentItem
            if (!searchPanel.showing || flick.dragging) return
            const rows = screen.archiveSearchAvailable ? archiveSearchRows : searchRows
            let selectedIndex = -1
            if (saved && saved.selectedId) {
                selectedIndex = searchPanel.findMatchIndex(saved.selectedId, screen.archiveSearchAvailable ? saved.selectedIndex : -1)
                if (selectedIndex >= 0)
                    searchPanel.selectedMatchId = searchPanel.matchId(searchPanel.matches[selectedIndex])
            }
            for (var i = 0; saved && i < rows.count; i++) {
                var card = rows.itemAt(i)
                if (card && searchPanel.matchId(card.modelData) === saved.id) {
                    flick.contentY = searchScroll.insetBounds.clamp(flick.contentY + card.mapToItem(flick, 0, 0).y - saved.offset)
                    return
                }
            }
            if (screen.archiveSearchAvailable && selectedIndex >= 0 && searchPanel.revealMatch(selectedIndex)) {
                screen.searchReturn = null
                return
            }
            searchScroll.insetBounds.rewind()
        }
    }
    Connections {
        id: searchScrollGestures
        target: searchScroll.contentItem
        property var pageDrag: null
        function onDragStarted() {
            const flick = searchScroll.contentItem
            pageDrag = !searchPanel.keyboardVisible && searchPanel.canLoadMoreMatches ? {
                sessionId: screen.searchTarget, query: searchPanel.result.query,
                cursor: searchPanel.result.next_cursor, startY: flick.contentY
            } : null
            searchPosition.stop()
            screen.searchReturn = null
            searchPanel.keyboardDismissalDrag = searchPanel.keyboardVisible
            searchPanel.keyboardVisible = false
        }
        function onDragEnded() { Qt.callLater(searchPanel.finishKeyboardDismissalDrag) }
        function onMovementEnded() {
            const drag = pageDrag
            pageDrag = null
            const flick = searchScroll.contentItem
            if (drag && searchPanel.showing && !searchPanel.keyboardVisible && drag.sessionId === screen.searchTarget
                    && drag.query === searchPanel.result.query && drag.cursor === searchPanel.result.next_cursor
                    && flick.contentY > drag.startY && flick.contentY + flick.height >= flick.originY + flick.contentHeight - 24)
                searchPanel.loadMoreMatches()
        }
    }
    function searchNow() {
        searchPanel.cancelTypedSearch()
        cancelSearchRead()
        if (archiveSearchAvailable) {
            if (searchPanel.matchingQuery) rememberSearch()
            owner.searchArchive(searchInput.text)
        } else if (searchPanel.inlineOpen) owner.searchInline(searchTarget, searchInput.text)
        else owner.search(searchTarget, searchInput.text)
    }
    function showSearch(touchKeyboard = true) {
        if (!searchAvailable) return
        syncSearchTarget()
        searchPanel.openSearch(touchKeyboard)
    }
    function closeSearchForSleep() {
        pendingArchiveSearchReturn = null
        if (searchPanel.showing) searchPanel.closeSearch()
    }
    function restoreSearchControlFocus() {
        if (!(liveViewOpen || historyViewOpen) || searchPanel.showing) return
        const control = toolbarSearch.visible ? toolbarSearch : toolbarMoreActions
        if (control.visible && control.enabled) control.forceActiveFocus()
    }
    Shortcut {
        sequences: [StandardKey.Find]
        enabled: (screen.liveViewOpen || screen.historyViewOpen) && screen.searchAvailable
            && !screen.trackArtworkOverlayOpen
            && (!screen.historyNavigationBlocked || searchPanel.showing)
            && !(composerLoader.panelVisible || outputPanelLoader.panelVisible || sessionDjSettingsLoader.panelVisible || musicCanvasPanel.panelVisible
                || momentsPopup.panelVisible || endConfirmationLoader.panelVisible || replyFeedbackLoader.popupVisible)
        onActivated: screen.showSearch(false)
    }
    property var archiveSearchHandoff: null
    property var archiveSearchOrigin: null
    property var pendingArchiveSearchReturn: null
    function restoreArchiveSearch() {
        const pending = pendingArchiveSearchReturn
        if (!pending) return
        if (!historyViewOpen || !archiveSearchAvailable || pending.scope !== composerContext) {
            pendingArchiveSearchReturn = null
            return
        }
        if (owner.busy || searchPanel.showing) return
        pendingArchiveSearchReturn = null
        searchPanel.openTouchKeyboard = false
        searchPanel.open()
        searchPanel.keyboardVisible = false
        searchInput.text = pending.query
        searchPanel.pendingArchiveMatch = pending
        if (owner.restoreArchiveSearch(pending.query, pending.sessionId))
            Qt.callLater(searchPanel.restoreArchiveMatch)
        else owner.searchArchive(pending.query)
    }
    function openArchiveMatch(sessionId) {
        if (!archiveSearchAvailable || !searchPanel.matchingQuery || owner.busy) return
        const index = searchPanel.findMatchIndex(sessionId, -1)
        if (index < 0) return
        const card = archiveSearchRows.itemAt(index)
        if (!card) return
        const offset = card.mapToItem(searchScroll.contentItem, 0, 0).y
        archiveSearchHandoff = {sessionId: sessionId, query: searchPanel.result.query,
            scope: composerContext, index: index, offset: offset}
        openingArchiveSessionId = sessionId
        owner.openArchiveSearchResult(sessionId)
        if (!owner.busy) openingArchiveSessionId = ""
    }
    function closeTransient() {
        openingArchiveSessionId = ""
        archiveDetailReturn = null
        archiveSearchOrigin = null
        pendingArchiveSearchReturn = null
        cancelSearchRead()
        clearComposer()
        closePlaybackPanels()
        if (musicCanvasPanel) musicCanvasPanel.close()
        if (momentsPopup) momentsPopup.close()
        if (sessionIntroduction) sessionIntroduction.close()
        if (searchPanel) searchPanel.closeSearch()
        if (searchInput) searchInput.clear()
        toolbarChoice.close()
        if (sessionDjSettingsLoader) sessionDjSettingsLoader.close()
        if (moreChoices) moreChoices.close()
        if (connectionInfoLoader) connectionInfoLoader.close()
        if (endConfirmationLoader) endConfirmationLoader.close()
        if (archiveDeleteLoader) archiveDeleteLoader.close()
        if (contentDeletePanel) contentDeletePanel.close()
        if (owner) owner.clearSearch()
    }
    onVisibleChanged: syncMediaVisibility()
    onRouteOpenChanged: {
        if (routeOpen) return
        paceFlowOpening = true
        returnToAskDj = false
        cancelArchiveRead()
        if (owner) owner.clearArchive()
        flowBeforeForecast = null
        flowBeforeVibeScape = null
        flowImpressionsBeforeForecast = null
        clearFlowReturn()
        historyRead.stop()
        historyReadProfile = ""
        historyReadSession = ""
        historyReadPending = false
        readingRestore.stop()
        pendingReadingAnchor = ""
        closeTransient()
    }
    onHistoricalChanged: { if (historical && searchPanel && searchPanel.inlineOpen) searchPanel.closeSearch(false); if (historical) closePlaybackPanels(); syncMediaVisibility(); if (!historical) { archiveDetailReturn = null; cancelArchiveRead(); if (owner) owner.clearArchive() } readingRestore.stop(); pendingReadingAnchor = ""; readingOffset = 0; if (!historical && flowReturn) { historyScroll.contentItem.cancelFlick(); flowReturnRestore.restart() } }
    onSearchTargetChanged: Qt.callLater(syncSearchTarget)
    onSearchAvailableChanged: if (!searchAvailable && searchPanel && searchPanel.inlineOpen) searchPanel.closeSearch()
    function syncSearchTarget() {
        if (appliedSearchTarget === searchTarget) return
        appliedSearchTarget = searchTarget
        if (searchPanel) searchPanel.cancelTypedSearch()
        const handoff = archiveSearchHandoff
        archiveSearchHandoff = null
        if (handoff && searchPanel.showing && historical && handoff.scope === composerContext
                && handoff.sessionId === searchTarget && handoff.query === searchInput.text.trim()) {
            archiveSearchOrigin = handoff
            searchPanel.keyboardVisible = false
            Qt.callLater(function() {
                if (screen.historyViewOpen && searchPanel.showing && handoff.scope === screen.composerContext
                        && handoff.sessionId === screen.searchTarget && handoff.query === searchInput.text.trim()) {
                    screen.owner.suspendArchiveSearchForDetail()
                    screen.owner.search(handoff.sessionId, handoff.query)
                }
            })
            return
        }
        if (searchPanel) searchPanel.closeSearch()
        if (searchInput) searchInput.clear()
        if (owner) owner.clearSearch()
    }
    readonly property alias vibeScapeControl: modeSwitch.lastModeControl
    signal openVibeScape(real pickerTop)
    signal navigate(string destination)
    signal askAboutSavedInChat(string sessionId, string entryId)
    signal pairingRecoveryRequested()
    signal stopDemoRequested()
    // Reuse static labels across cards. A language change replaces the map
    // and invalidates every binding that read it, including cache hits.
    readonly property var translatedLabels: {
        backend.translationVersion
        return new Map()
    }
    function tr(key) {
        const labels = translatedLabels
        if (labels.has(key)) return labels.get(key)
        const label = backend.t(key)
        if (typeof key === "string" && label !== key) labels.set(key, label)
        return label
    }
    function displayDate(value) { backend.translationVersion; return value ? owner.formatTimestamp(value) : "" }
    function savedDurationSuffix(header) {
        backend.translationVersion
        var duration = owner.formatSavedDuration(header || ({}))
        return duration ? " · " + duration : ""
    }
    function toolbarChoiceLabel(field) {
        if (field === "mood") return tr("session_choice_your_mood")
        if (field === "persona") return tr("session_choice_dj_character")
        return tr("shared_field_" + field)
    }
    function toolbarValue(field) {
        if (backend.demoMode) return owner.demoPreferences[field] || ""
        var shared = backend.sharedSettings
        var value = (shared.values || {})[field]
        if (shared.available && !shared.selection_required && typeof value === "string") return value
        if (field === "mood") return typeof state.mood === "string" ? state.mood : ""
        if (field === "presence") return typeof state.presence === "string" ? state.presence : ""
        return ""
    }
    function toolbarIcon(field) {
        var value = toolbarValue(field)
        if (field === "mood") return ["chill", "groove", "energy", "party"].indexOf(value) >= 0 ? "mood_" + value : "waveform"
        if (field === "presence") return ["music_only", "occasional", "balanced", "talkative", "presenter"].indexOf(value) >= 0 ? "presence_" + value : "chat"
        return ["home_dj", "radio_dj", "club_dj", "festival_dj"].indexOf(value) >= 0 ? "persona_" + value : "session_persona"
    }
    function openChoice(field, button, surface) {
        if (!sessionControlsVisible || (field === "voice" && !sessionVoiceAvailable)
                || (surface && (field !== "mood" || surface !== trackInsightMoodSurface))) return
        toolbarChoice.requested = true
        const choices = toolbarChoice.item
        if (!choices) return
        choices.fromTrackInsight = !!surface
        choices.sessionId = state.session_id
        choices.profileId = scopeProfileId
        choices.field = field
        const settings = backend.sharedSettings
        choices.editToken = settings.available ? settings.edit_token || "" : ""
        const anchor = button.mapToItem(choices.parent, button.width / 2, button.height)
        choices.x = Math.max(12, Math.min(anchor.x - choices.width / 2, choices.parent.width - choices.width - 12))
        choices.invokerX = anchor.x
        choices.trackInsightTop = anchor.y + 12
        choices.open()
    }
    Timer {
        objectName: "sessionRuntimePollTimer"
        interval: screen.backend.sessionRefreshSeconds * 1000
        running: screen.liveViewOpen && screen.backend.paired && !screen.searchRefreshPending
        repeat: true
        triggeredOnStart: true
        onTriggered: if (screen.liveViewOpen) screen.owner.poll()
    }
    Timer {
        objectName: "sessionArchiveInitialReadTimer"
        interval: 3000
        running: screen.historyViewOpen && screen.backend.paired && !screen.historyReadPending && !screen.searchRefreshPending
            && !screen.currentHistory && !screen.state.history_loaded
        repeat: true
        triggeredOnStart: true
        onTriggered: screen.owner.loadHistory()
    }
    Timer { objectName: "sessionHistoryRevalidationTimer"; interval: 15000; running: screen.historyViewOpen && screen.backend.paired; repeat: true; onTriggered: { if (!screen.state.saved_open_retry) screen.refreshHistory() } }
    Timer {
        id: replyOutputPosition
        interval: 32
        onTriggered: {
            const follow = screen.awaitingReplyOutput
            screen.awaitingReplyOutput = null
            const flick = historyScroll.contentItem
            if (!follow || !screen.replyOutputOffered || follow.entryId !== screen.replyPlaybackOffer.entry_id
                    || follow.context !== screen.composerContext || !screen.liveViewOpen || screen.showForecast
                    || searchPanel.showing || flick.dragging || flick.moving
                    || Math.abs(flick.contentY - follow.position) > 40) return
            const current = currentReplyCard.visible && screen.state.current_reply.reply_id === follow.entryId
            const card = current ? null : screen.findFlowCard("entry_id", follow.entryId,
                row => row.session_id === screen.state.session_id)
            const choice = current ? currentReplyChoices.itemAt(0) : card?.firstPlaybackChoice()
            if (!choice || !choice.visible) return
            historyContent.ensurePolished()
            choice.ensurePolished()
            const bottom = flick.height - historyScroll.dockClearance
            const delta = choice.mapToItem(flick, 0, choice.height).y + 8 - bottom
            if (delta > 0) flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + delta)
        }
    }
    Timer {
        id: submittedQuestionPosition
        interval: 32
        property int tries: 0
        property string lastGeometry: ""
        onTriggered: {
            const anchor = screen.submittedQuestionAnchor
            const flick = historyScroll.contentItem
            if (!anchor || !screen.liveViewOpen || screen.showForecast || searchPanel.showing) return
            if (flick.dragging || flick.moving) {
                screen.stopSubmittedQuestionFollowing()
                return
            }
            historyContent.ensurePolished()
            let card = anchor === "pending" ? pendingQuestionCard : anchor === "current" ? currentQuestionCard : null
            if (anchor.startsWith("retained:")) {
                const target = screen.state.submitted_question_target
                card = screen.findFlowCard("entry_id", target.entry_id, row =>
                    row.session_id === target.session_id && row.kind === "conversation_user"
                        && row.client_message_id === target.client_message_id)
            }
            ++tries
            if (!card || !card.visible) {
                if (tries < 8) restart()
                else if (anchor !== "pending") screen.stopSubmittedQuestionFollowing()
                return
            }
            card.ensurePolished()
            const bottom = Math.max(44, flick.height - historyScroll.dockClearance)
            const offset = card.height <= bottom - 12 ? bottom - card.height : 12
            const delta = card.mapToItem(flick, 0, 0).y - offset
            flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + delta)
            const geometry = [flick.contentHeight, flick.height, card.height, card.y, offset].join("|")
            if (geometry !== lastGeometry && tries < 8) {
                lastGeometry = geometry
                restart()
            } else if (anchor !== "pending") {
                screen.stopSubmittedQuestionFollowing()
            }
        }
    }
    Timer {
        id: replyRestore
        interval: 32
        onTriggered: {
            if (!screen.visible || screen.historical || !screen.followQuestionReply) return
            for (var i = 0; i < conversationRows.count; i++) {
                var card = flowCardAt(conversationRows, i)
                if (card && card.modelData.entry_id === screen.pendingReplyId) {
                    var flick = historyScroll.contentItem
                    flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + card.mapToItem(flick, 0, 0).y - 12)
                    screen.followQuestionReply = false
                    screen.pendingReplyId = ""
                    return
                }
            }
        }
    }
    Timer {
        id: pendingQuestionPosition; objectName: "sessionPendingQuestionPosition"; interval: 32
        property string messageId: ""
        property int tries: 0
        property string layoutMark: ""
        onTriggered: {
            var flick = historyScroll.contentItem
            if (!screen.visible || screen.historical || !screen.followQuestionReply || !pendingQuestionCard.pendingText ||
                    messageId !== screen.state.pending_question.client_message_id || flick.dragging || flick.moving) { messageId = ""; return }
            historyContent.ensurePolished(); pendingQuestionCard.ensurePolished()
            flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + pendingQuestionCard.mapToItem(flick, 0, 0).y - 12)
            var mark = [historyContent.implicitHeight, flick.contentHeight, flick.height, pendingQuestionCard.height, pendingQuestionCard.y].join("|")
            var settled = layoutMark === mark && Math.abs(pendingQuestionCard.mapToItem(flick, 0, 0).y - 12) <= 1
            layoutMark = mark; tries++
            if (!settled && tries < 8) restart()
            else messageId = ""
        }
    }
    Timer {
        id: currentReplyPosition; interval: 32
        onTriggered: {
            if (!screen.visible || screen.historical || !screen.followQuestionReply || !screen.state.current_reply.text || historyScroll.contentItem.dragging) return
            var flick = historyScroll.contentItem
            flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + currentReplyCard.mapToItem(flick, 0, 0).y - 12)
            screen.followQuestionReply = false
        }
    }
    Connections {
        target: historyScroll.contentItem
        // A legacy Core can still extend the live list by scrolling, but never
        // exposes an extra button or sends the active session to History.
        readonly property string flowLoadContext: !screen.historical && !screen.state.flow_reader_enabled
            && !!screen.state.flow_more && !screen.state.flow_read_failed
            && !screen.state.flow_retry_earlier
            ? screen.composerContext + "|" + (screen.state.flow_history_hint ? "expanded" : "tail") : ""
        property string flowScrollContext: ""
        property string newestReaderContext: ""
        property real flowScrollStart: 0
        property int readerDirection: 0
        function observeReaderMovement() {
            if (!newestReaderContext) return
            const flick = historyScroll.contentItem
            const displacement = flick.contentY + flick.verticalOvershoot - flowScrollStart
            if (Math.abs(displacement) >= 3) readerDirection = displacement > 0 ? 1 : -1
        }
        function onContentYChanged() {
            if (target.dragging) screen.popupInputActivity()
            observeReaderMovement()
        }
        function onVerticalOvershootChanged() { observeReaderMovement() }
        property string automaticLoadContext: ""
        property string archiveDragScope: ""
        property string timelineDragScope: ""
        property real dragStart: 0
        function oldestFlowRowVisible(flick) {
            // Reserve the area behind the dock for prefetch when virtual rows
            // are still settling. A slot can reach that edge without a card.
            const visibleBottom = flick.height - (screen.limitFlowCards ? 0 : historyScroll.dockClearance)
            for (let index = conversationRows.count - 1; index >= 0; --index) {
                const row = conversationRows.itemAt(index)
                if (!row || !row.visible || !row.entryId) continue
                const top = row.mapToItem(flick, 0, 0).y
                return top < visibleBottom && top + row.height > 0
            }
            return false
        }
        function onDraggingChanged() {
            var flick = historyScroll.contentItem
            if (!flick.dragging) return
            screen.popupInputActivity()
            archiveDragScope = historyScroll.archiveAutoPageAllowed ? screen.historyPullScope : ""
            timelineDragScope = screen.timelineExtendScope
            dragStart = flick.contentY
            archivePosition.stop()
            screen.archiveReturn = null
            screen.followQuestionReply = false
            screen.stopSubmittedQuestionFollowing()
            readingRestore.stop()
            if (!screen.historical) screen.clearFlowReturn()
        }
        function onMovementStarted() {
            flowScrollContext = screen.visible ? flowLoadContext : ""
            flowScrollStart = historyScroll.contentItem.contentY
            newestReaderContext = screen.flowReaderVisible && screen.state.flow_reader_enabled
                ? screen.composerContext : ""
            readerDirection = 0
            if (screen.submittedQuestion) screen.stopSubmittedQuestionFollowing()
            if (flowReturnRestore.fallbackOffset !== null) screen.clearFlowReturn()
        }
        function onMovementEnded() {
            const scrollContext = flowScrollContext
            flowScrollContext = ""
            const archiveScope = archiveDragScope
            archiveDragScope = ""
            const timelineScope = timelineDragScope
            timelineDragScope = ""
            const flick = historyScroll.contentItem
            const draggedTowardEarlier = flick.contentY > dragStart
            const readerContext = newestReaderContext
            newestReaderContext = ""
            if (readerContext && readerContext === screen.composerContext && screen.flowReaderVisible) {
                if (readerDirection > 0 && screen.state.flow_reader_older
                        && (flick.atYEnd || oldestFlowRowVisible(flick)))
                    screen.owner.readFlowPage("older")
                else if (readerDirection < 0 && screen.state.flow_reader_newer
                        && (flick.atYBeginning || flick.contentY <= historyScroll.insetBounds.start + 80))
                    screen.owner.readFlowPage("newer")
                return
            }
            if (draggedTowardEarlier && archiveScope && archiveScope === screen.historyPullScope && historyScroll.archiveAutoPageAllowed
                    && flick.contentY + flick.height >= flick.originY + flick.contentHeight - 100) {
                screen.loadMoreArchive()
                return
            }
            if (draggedTowardEarlier && timelineScope && timelineScope === screen.timelineExtendScope
                    && flick.contentY + flick.height >= flick.originY + flick.contentHeight - 24) {
                screen.owner.extendEntries(screen.readingAnchor(), screen.readingOffset)
                return
            }
            if (flick.contentY <= flowScrollStart || !scrollContext || scrollContext !== flowLoadContext
                    || scrollContext === automaticLoadContext
                    || !screen.visible || screen.owner.busy || screen.owner.questionBusy || screen.owner.refreshing
                    || (!flick.atYEnd && !oldestFlowRowVisible(flick))) return
            automaticLoadContext = scrollContext
            screen.owner.expandFlow(screen.state.session_id)
        }
    }
    Connections {
        target: screen.owner
        function onRefreshingChanged() {
            if (screen.owner.refreshing) forecastScroll.openingReadPending = false
            else screen.pullRefreshView = null
        }
        function onFlowExpansionAboutToChange() {
            if (!screen.visible || screen.historical || screen.showForecast || screen.followingQuestion
                    || historyScroll.contentItem.moving || screen.flowReturn) return
            screen.rememberFlow()
            if (screen.flowReturn) {
                flowReturnRestore.resetIfMissing = false
                flowReturnRestore.restart()
            }
        }
        function onFlowIdleHeaderAboutToChange() {
            if (screen.historical || !jumpCurrent.visible || screen.followingQuestion || historyScroll.contentItem.moving || screen.flowReturn) return
            screen.rememberArtworkReading()
            if (screen.flowReturn) {
                flowReturnRestore.resetIfMissing = false
                flowReturnRestore.restart()
            }
        }
        function onArtworkAboutToChange() { if (screen.visible && !screen.historical && !screen.showForecast && !screen.followingQuestion && !historyScroll.contentItem.moving && !screen.flowReturn) screen.rememberArtworkReading() }
        function onArtworkChanged() { if (screen.visible && !screen.historical && !screen.showForecast && !screen.followingQuestion && !historyScroll.contentItem.moving && screen.flowReturn) { flowReturnRestore.artworkTries = 0; flowReturnRestore.artworkLayout = ""; flowReturnRestore.restart() } }
        function onPendingQuestionReady() {
            screen.stopSubmittedQuestionFollowing()
            const pending = screen.state.pending_question
            if (screen.submittingManualQuestion && pending.client_message_id && pending.session_id) {
                screen.followQuestionReply = false
                screen.pendingReplyId = ""
                replyRestore.stop()
                currentReplyPosition.stop()
                pendingQuestionPosition.stop()
                screen.submittedQuestion = {session_id: pending.session_id, client_message_id: pending.client_message_id}
                return
            }
            pendingQuestionPosition.messageId = pending.client_message_id || ""
            pendingQuestionPosition.tries = 0
            pendingQuestionPosition.layoutMark = ""
            pendingQuestionPosition.restart()
        }
        function onCurrentReplyReady() { currentReplyPosition.restart() }
        function onQuestionConfirmed(entryId) { if (screen.followQuestionReply) { screen.pendingReplyId = entryId; replyRestore.restart() } }
        function onSelectionInvalidated() { screen.clearComposer() }
        function onTimelineUpdated(anchor) { screen.restoreReading(anchor) }
        function onTimelinePositioned(anchor, offset) { screen.readingOffset = offset; screen.restoreReading(anchor) }
        function onHistoryUpdated() { screen.scheduleArchivePosition() }
        function onArchiveRefreshFinished(succeeded) {
            if (screen.historyViewOpen && !screen.currentHistory && !screen.state.timeline.session)
                screen.backend.showToastForContext(screen.tr(succeeded ? "session_archive_updated" : "session_archive_refresh_failed"), "refresh")
        }
        function onRuntimeRefreshFinished(succeeded) {
            if (screen.liveViewOpen)
                screen.backend.showToastForContext(screen.tr(succeeded ? "session_runtime_updated" : "session_runtime_refresh_failed"), "refresh")
        }
        function onSavedRefreshFinished(succeeded) {
            if (screen.historyViewOpen) {
                const key = screen.currentHistory
                    ? (succeeded ? "session_current_history_updated" : "session_current_history_refresh_failed")
                    : (succeeded ? "session_saved_updated" : "session_saved_refresh_failed")
                screen.backend.showToastForContext(screen.tr(key), "refresh")
            }
        }
        function onArchiveInvalidated() {
            screen.cancelArchiveRead(); screen.archiveReturn = null; screen.archiveDetailReturn = null
            screen.openingArchiveSessionId = ""
            screen.archiveSearchOrigin = null; screen.pendingArchiveSearchReturn = null
            screen.searchReturn = null; screen.cancelSearchRead(); searchPanel.closeSearch()
            readingRestore.stop(); screen.pendingReadingAnchor = ""; screen.readingOffset = 0
            if (screen.historyReadKind === "archive") { historyRead.stop(); screen.historyReadPending = false }
        }
        function onArchivePositioned(sessionId, offset) {
            if (!screen.visible || !screen.historical || screen.currentHistory || screen.state.timeline.session || historyScroll.contentItem.dragging) return
            screen.archiveReturn = {id: sessionId, profile: screen.scopeProfileId, offset: offset}
            screen.scheduleArchivePosition()
        }
        function onChanged() {
            if (!screen.owner.busy) {
                screen.openingArchiveSessionId = ""
                screen.archiveReadActive = false
                screen.archiveMoreLoading = false
            }
            if (!screen.historical || screen.currentHistory || screen.state.timeline.session) screen.cancelArchiveRead()
            if (screen.archiveIntent && !screen.owner.busy) archiveRead.restart()
            if (!searchPanel.result.query) screen.cancelSearchRead()
            if (screen.historyReadPending && !screen.owner.busy) historyRead.restart()
            if (screen.searchRefreshPending && !screen.owner.busy) searchRead.restart()
            if (screen.pendingArchiveSearchReturn && !screen.owner.busy) Qt.callLater(screen.restoreArchiveSearch)
            if (!screen.owner.busy) searchPanel.scheduleTypedSearch()
        }
        function onSessionStarted(sessionId) {
            if (screen.liveViewOpen && screen.backend.claimSessionIntroduction(sessionId))
                sessionIntroduction.begin(sessionId)
        }
        function onSearchUpdated() { searchPosition.restart() }
        function onContextCleared() { screen.cancelArchiveRead(); screen.clearFlowReturn(); historyRead.stop(); screen.historyReadProfile = ""; screen.historyReadSession = ""; readingRestore.stop(); screen.pendingReadingAnchor = ""; screen.readingOffset = 0; screen.closeTransient(); if (screen.historical) screen.navigate(screen.currentHistory ? "session" : "more"); screen.historyReadPending = false }
        function onEntryOpened() {
            const timeline = screen.state.timeline || {}
            const anchor = timeline.selected_entry_id || ""
            if (!screen.historical) {
                screen.returnToAskDj = timeline._opened_from_ask_dj === true
                if (!screen.returnToAskDj) screen.rememberFlow()
            }
            searchPanel.closeSearch()
            screen.readingOffset = 0
            screen.navigate(screen.currentHistory || !screen.historical ? "session-history" : "history")
            screen.restoreReading(anchor)
        }
    }


    Connections {
        target: screen.backend
        function onProfileChanged() { screen.cancelArchiveRead(); screen.clearFlowReturn(); if (screen.historyReadPending) screen.navigate(screen.historyReadKind === "current" ? "session" : "more"); historyRead.stop(); screen.historyReadProfile = ""; screen.historyReadSession = ""; screen.historyReadPending = false; screen.closeTransient(); screen.proposedMood = "groove" }
        function onSharedSettingsChanged() { if (toolbarChoice.item) toolbarChoice.item.sharedSettingsChanged() }
    }
    component HistoryBackButton: GlassButton {
        objectName: "sessionHistoryBack"
        iconName: "back"
        tertiary: true
        implicitWidth: 52
        Accessible.name: screen.tr(screen.returnToAskDj ? "ask_dj_back" : screen.currentHistory ? "session_back"
            : screen.state.timeline.session ? "session_history" : "more")
        onClicked: screen.navigateBackFromHistory()
    }

    RowLayout {
        id: toolbar
        objectName: "sessionWorkbar"
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 20; height: 58; spacing: 10
        z: 3
        HistoryBackButton {
            visible: screen.historical && !(searchPanel.showing && searchPanel.showsHistoryBack)
        }
        GlassSurface {
            objectName: "sessionWorkbarLeading"
            highOpacityChrome: true
            visible: screen.sessionControlsVisible || screen.searchAvailable || deleteSavedSessions.visible
            Layout.preferredWidth: toolbarButtons.implicitWidth + 18
            Layout.fillHeight: true
            radius: height / 2
            RowLayout {
                id: toolbarButtons
                anchors.centerIn: parent; spacing: 2
                GlassButton {
                    id: toolbarMoreActions
                    objectName: "sessionToolbarMore"
                    visible: screen.compact && screen.sessionControlsVisible
                        && (screen.searchAvailable || screen.musicCanvasAvailable)
                    onVisibleChanged: if (!visible && moreChoices) moreChoices.close()
                    iconName: "more"; Accessible.name: screen.tr("more")
                    implicitWidth: 52; background: Item {}
                    onClicked: moreChoices.showMenu()
                }
                GlassButton {
                    id: toolbarSearch
                    objectName: "sessionToolbarSearch"
                    visible: (!screen.compact || !screen.sessionControlsVisible) && screen.searchAvailable
                    iconName: "search"; Accessible.name: screen.searchLabel
                    implicitWidth: 52; background: Item {}
                    onClicked: screen.showSearch()
                }
                GlassButton {
                    id: deleteSavedSessions
                    objectName: "sessionDeleteAllSaved"
                    visible: screen.historical && !screen.currentHistory && !screen.state.timeline.session
                        && !!screen.state.archive_delete && screen.state.archive_delete.bulk_available
                    enabled: !screen.owner.busy && !screen.state.archive_delete.blocked
                    iconName: "trash"; foregroundColor: BrandTheme.colors.danger
                    Accessible.name: screen.tr("session_delete_all_action")
                    ToolTip.text: Accessible.name
                    ToolTip.visible: hovered
                    hoverEnabled: true
                    implicitWidth: 52; background: Item {}
                    onClicked: { if (screen.owner.beginBulkHistoryDelete()) archiveDeleteLoader.open() }
                }
                GlassButton {
                    id: moodButton
                    objectName: "sessionToolbarMood"
                    visible: screen.sessionControlsVisible
                    iconName: screen.toolbarIcon("mood"); Accessible.name: screen.toolbarChoiceLabel("mood")
                    implicitWidth: 52; background: Item {}
                    onClicked: screen.openChoice("mood", moodButton)
                }
                GlassButton {
                    id: presenceButton
                    objectName: "sessionToolbarPresence"
                    visible: screen.sessionControlsVisible
                    iconName: screen.toolbarIcon("presence"); Accessible.name: screen.toolbarChoiceLabel("presence")
                    implicitWidth: 52; background: Item {}
                    onClicked: screen.openChoice("presence", presenceButton)
                }
                GlassButton {
                    id: personaButton
                    objectName: "sessionToolbarPersona"
                    visible: screen.sessionControlsVisible
                    iconName: screen.toolbarIcon("persona"); Accessible.name: screen.toolbarChoiceLabel("persona")
                    implicitWidth: 52; background: Item {}
                    onClicked: screen.openChoice("persona", personaButton)
                }
                GlassButton {
                    id: voiceButton
                    objectName: "sessionToolbarVoice"
                    visible: screen.sessionControlsVisible && screen.sessionVoiceAvailable
                    iconName: "voice"; Accessible.name: screen.tr("shared_field_voice")
                    implicitWidth: 52; background: Item {}
                    onClicked: screen.openChoice("voice", voiceButton)
                }
                GlassButton {
                    objectName: "sessionToolbarDjSettings"
                    visible: screen.sessionControlsVisible && screen.state.runtime_state === "active"
                        && !screen.backend.demoMode && !!screen.backend.sharedSettings.active
                    iconName: "settings"; Accessible.name: screen.tr("shared_title")
                    implicitWidth: 52; background: Item {}
                    onVisibleChanged: if (!visible && sessionDjSettingsLoader) sessionDjSettingsLoader.close()
                    onClicked: sessionDjSettingsLoader.showSettings()
                }
                GlassButton {
                    objectName: "sessionToolbarVibeCast"
                    visible: screen.sessionControlsVisible && !screen.showForecast && screen.state.vibecast.available
                    enabled: !screen.state.vibecast.busy
                    readonly property bool displayActive: !!screen.state.vibecast.display_active
                    iconName: "vibecast"
                    foregroundColor: displayActive ? BrandTheme.colors.actionAccent : BrandTheme.colors.text
                    Accessible.name: displayActive ? screen.tr("vibecast_display_active") : "VibeCast"
                    ToolTip.text: Accessible.name
                    ToolTip.visible: hovered
                    implicitWidth: 52; background: Item {}
                    onClicked: { if (screen.owner.openVibeCast()) vibeCastPanel.open() }
                }
                GlassButton {
                    objectName: "sessionToolbarMusicCanvas"
                    visible: !screen.compact && screen.musicCanvasAvailable && screen.sessionControlsVisible
                    iconName: "image"; Accessible.name: screen.tr("canvas_open")
                    foregroundColor: screen.musicCanvas?.activeOnToolbar ? BrandTheme.colors.actionAccent : BrandTheme.colors.text
                    implicitWidth: 52; background: Item {}
                    onClicked: musicCanvasPanel.showCanvas()
                }
                GlassButton {
                    visible: screen.sessionControlsVisible
                    objectName: "sessionCompactEnd"
                    iconName: "end"; Accessible.name: screen.tr("session_end")
                    enabled: !screen.owner.lifecycleBusy && screen.state.runtime_state !== "ending"
                    implicitWidth: 52; background: Item {}
                    onClicked: endConfirmationLoader.openForCurrentSession()
                }
            }
        }
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Text {
                objectName: "sessionSavedCompactTitle"
                anchors.fill: parent
                visible: !!savedHeader.timing.navigation_title && historyScroll.visible
                    && historyScroll.contentItem.contentY >= historyHeading.y + historyHeading.height
                text: savedHeader.timing.navigation_title || ""
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: screen.compact ? 19 : 23
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
            }
        }
        GlassSurface {
            objectName: "sessionWorkbarTrailing"
            highOpacityChrome: true
            Layout.preferredWidth: connectionButtons.implicitWidth + 18
            Layout.fillHeight: true; radius: height / 2
            RowLayout {
                id: connectionButtons
                anchors.centerIn: parent; spacing: 2
                GlassButton {
                    objectName: "sessionDeleteSaved"
                    visible: screen.historical && !screen.currentHistory && !!screen.state.timeline.session
                        && !!screen.state.archive_delete && screen.state.archive_delete.available
                    enabled: !screen.owner.busy && !screen.state.archive_delete.blocked
                    iconName: "trash"; foregroundColor: BrandTheme.colors.danger
                    Accessible.name: screen.tr("session_delete_action")
                    ToolTip.text: Accessible.name
                    ToolTip.visible: hovered
                    hoverEnabled: true
                    implicitWidth: 52; background: Item {}
                    onClicked: { if (screen.owner.beginHistoryDelete(screen.state.timeline.session.session_id)) archiveDeleteLoader.open() }
                }
                GlassButton {
                    id: sessionConnectionButton
                    objectName: "sessionToolbarConnection"
                    iconName: screen.connectionRetrying ? "refresh"
                        : screen.connectionOffline || screen.connectionMusicUnavailable || screen.pairingRecoveryNeeded ? "info" : "globe"
                    foregroundColor: screen.connectionRetrying ? BrandTheme.colors.cyan : screen.connectionOffline ? BrandTheme.colors.danger
                        : screen.connectionMusicUnavailable || screen.pairingRecoveryNeeded ? BrandTheme.colors.warning
                        : screen.idleWelcome ? BrandTheme.colors.cyan : BrandTheme.colors.text
                    Accessible.name: screen.tr("ha_connection_status")
                    Accessible.description: screen.connectionStatusText
                    implicitWidth: 52; background: Item {}
                    onClicked: connectionInfoLoader.open()
                }
                GlassButton {
                    id: toolbarRefresh
                    objectName: "sessionRefresh"
                    readonly property bool refreshing: screen.historical ? screen.historyToolbarRefreshing : screen.owner.refreshing
                    iconName: refreshing ? "" : "refresh"
                    Accessible.name: screen.tr("refresh")
                    implicitWidth: 52; background: Item {}
                    enabled: screen.backend.paired && !screen.backend.demoMode && !refreshing
                        && (screen.historical ? !screen.historyReadOutstanding && !screen.archiveReadActive : !screen.owner.busy)
                    opacity: enabled || refreshing ? 1 : 0.4
                    onClicked: screen.refreshDisplayedSession()
                    BrandBusyIndicator {
                        objectName: "sessionRefreshSpinner"
                        anchors.centerIn: parent
                        width: 28
                        height: width
                        visible: toolbarRefresh.refreshing
                        running: visible
                        Accessible.name: screen.tr("loading")
                    }
                }
            }
        }
    }

    readonly property bool showSessionModes: !screen.historical && !searchPanel.inlineOpen
        && (screen.state.forecast_supported || screen.vibeScapeAvailable)
    SessionModeStrip {
        id: modeSwitch
        // Both readers keep their own Flickable and position. Only move the
        // single selector between persistent content slots.
        parent: screen.showForecast ? forecastModeSlot : flowModeSlot
        translate: screen.tr
        mood: screen.state.mood
        forecastAvailable: screen.state.forecast_supported
        vibeScapeAvailable: screen.vibeScapeAvailable
        showingForecast: screen.showForecast
        visible: screen.showSessionModes
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        onFlowRequested: screen.forecastMode = false
        onForecastRequested: {
            if (screen.showForecast) return
            screen.flowBeforeForecast = screen.captureFlowPosition()
            screen.rememberFlowImpressionExpansion()
            screen.forecastMode = true
        }
        onVibeScapeRequested: screen.openVibeScape(modeSwitch.mapToItem(null, 0, 0).y)
    }
    BrandBusyIndicator {
        id: pullRefreshSpinner
        objectName: "sessionPullRefreshSpinner"
        readonly property Item activeView: screen.historyViewOpen && screen.historyPullRefreshing
            ? historyScroll : screen.liveViewOpen ? screen.pullRefreshView : null
        anchors.horizontalCenter: parent.horizontalCenter
        y: activeView ? activeView.y + 8 : 0
        z: 1
        width: 40
        height: width
        padding: 7
        visible: activeView !== null && activeView.visible && !searchPanel.showing
        running: visible
        Accessible.name: screen.tr("loading")
        background: GlassSurface { elevated: true; radius: width / 2 }
    }
    component ForecastCopyableText: SessionCopyableText {
        copyHost: screen
        copyMenu: sessionCopyMenu
        copyAllowed: forecastScroll.liveForecastVisible
        copyOnRightClick: true
        copyScope: screen.composerContext
    }

    FlowContextMenu {
        id: sessionCopyMenu
        objectName: "sessionCopyMenu"
        property var sourceText: null
        property string originalText: ""
        property string scope: ""
        onClosed: {
            sourceText = null
            originalText = ""
            scope = ""
        }
        FlowContextMenuItem {
            objectName: "sessionCopyText"
            text: screen.tr("copy_notice")
            onTriggered: {
                const source = sessionCopyMenu.sourceText
                if (!source || !source.visible || !source.copyAllowed
                        || sessionCopyMenu.scope !== source.copyScope
                        || source.text !== sessionCopyMenu.originalText) return
                source.selectAll()
                source.copy()
                source.deselect()
            }
        }
    }

    PageScrollView {
        id: forecastScroll
        objectName: "sessionForecastScroll"
        visible: screen.showForecast
        readonly property bool liveForecastVisible: visible && screen.liveViewOpen
        onLiveForecastVisibleChanged: if (screen.owner) screen.owner.setForecastVisible(liveForecastVisible)
        property bool openingReadPending: false
        property string initialReadScope: ""
        property string completedReadScope: ""
        readonly property string forecastReadScope: screen.composerContext
        readonly property bool readingForecast: screen.owner.refreshing
        readonly property bool initialForecastLoading: !screen.connectionOffline && completedReadScope !== forecastReadScope
            && (openingReadPending || initialReadScope === forecastReadScope)
        readonly property bool canRefreshForecast: visible && screen.liveViewOpen && screen.backend.paired
            && !screen.backend.demoMode && !screen.connectionOffline && !screen.owner.busy && !readingForecast
        function refreshOnOpen() {
            if (!visible || !openingReadPending || !canRefreshForecast) return
            openingReadPending = false
            if (!screen.state.forecast.sections.length) screen.owner.refresh()
        }
        onVisibleChanged: {
            if (!visible) initialReadScope = ""
            else if (screen.state.forecast.sections.length) completedReadScope = forecastReadScope
            else if (readingForecast && completedReadScope !== forecastReadScope) initialReadScope = forecastReadScope
            openingReadPending = visible && screen.liveViewOpen && screen.backend.paired
                && !screen.backend.demoMode && !readingForecast && !screen.state.forecast.sections.length
            refreshOnOpen()
        }
        onReadingForecastChanged: {
            if (readingForecast && visible && completedReadScope !== forecastReadScope) {
                initialReadScope = forecastReadScope
            } else if (!readingForecast && initialReadScope) {
                completedReadScope = initialReadScope
                initialReadScope = ""
            }
        }
        onCanRefreshForecastChanged: if (openingReadPending) Qt.callLater(refreshOnOpen)
        anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.left: parent.left; anchors.right: parent.right
        anchors.leftMargin: 20; anchors.rightMargin: 20
        topOverlay: toolbar.y + toolbar.height + 10
        bottomOverlay: screen.navigationBottomInset + 20
        clip: true; contentWidth: availableWidth
        contentHeight: forecastColumn.implicitHeight
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        TapHandler {
            onPressedChanged: if (pressed) screen.popupInputActivity()
        }
        Connections {
            target: forecastScroll.insetBounds.viewport
            function onDraggingChanged() {
                if (target.dragging) screen.popupInputActivity()
            }
            function onContentYChanged() {
                if (target.dragging) screen.popupInputActivity()
            }
        }
        PullToRefresh {
            objectName: "sessionForecastPullToRefresh"
            flickable: forecastScroll.contentItem
            canRefresh: forecastScroll.canRefreshForecast
            onRefreshRequested: screen.refreshRuntime(forecastScroll)
        }
        ColumnLayout {
            id: forecastColumn
            width: forecastScroll.availableWidth
            spacing: 20
            Item {
                id: forecastModeSlot
                visible: screen.showSessionModes
                Layout.fillWidth: true
                Layout.preferredHeight: modeSwitch.height
            }
            Loader {
                id: forecastContentLoader
                objectName: "sessionForecastContentLoader"
                Layout.fillWidth: true
                active: forecastScroll.visible
                sourceComponent: forecastContent
            }
        }
    }
    Component {
        id: forecastContent
        ColumnLayout {
            width: parent.width; spacing: 16
            Rectangle {
                id: horizonBanner
                // Bundled Apple HorizonHero with its luminosity palettes pre-rendered for Pi.
                readonly property string mood: MoodTheme.key(screen.state.mood)
                readonly property bool motionEligible: visible && forecastScroll.liveForecastVisible
                    && screen.state.playback.state === "playing" && !screen.connectionOffline
                    && GlassStyle.awake && !GlassStyle.reduceMotion && Qt.application.state === Qt.ApplicationActive
                readonly property int motionExtent: screen.compact ? 2 : 4
                property real phase: 0
                onMotionEligibleChanged: if (!motionEligible) phase = 0
                readonly property bool withinViewport: {
                    const flick = forecastScroll.contentItem
                    if (!flick || !parent || flick.height <= 0 || height <= 0) return false
                    // Use the entire viewport: the glass overlays are transparent.
                    const top = forecastColumn.y + forecastContentLoader.y + parent.y + y - flick.contentY
                    return top < flick.height && top + height > 0
                }
                readonly property bool animating: motionEligible && withinViewport
                Layout.fillWidth: true
                Layout.preferredHeight: Math.max(96, Math.min(148, width * 0.155))
                radius: 22
                color: MoodTheme.mix(BrandTheme.colors.background,
                                     MoodTheme.moodColor(mood, "gradientEnd"), 0.42)
                border.color: "#55ffffff"
                Accessible.ignored: true
                Timer {
                    interval: screen.lowMemoryProfile ? 80 : 33
                    repeat: true
                    running: horizonBanner.animating
                    onTriggered: horizonBanner.phase = (horizonBanner.phase + 2 * Math.PI * interval / 9000) % (2 * Math.PI)
                }
                Item {
                    id: horizonArtViewport
                    objectName: "sessionHorizonBanner"
                    readonly property real motionOffset: horizonBanner.motionExtent * Math.sin(horizonBanner.phase)
                    anchors.fill: parent; anchors.margins: 8
                    clip: true
                    Accessible.ignored: true
                    Image {
                        anchors.centerIn: parent
                        width: parent.width
                        height: parent.height + 2 * horizonBanner.motionExtent
                        source: "horizon-hero-" + horizonBanner.mood + ".png"
                        cache: false
                        transform: Translate { y: horizonArtViewport.motionOffset }
                    }
                    // Stationary caps blend into the flat frame and keep the translated
                    // art rounded on software Qt without capturing or repainting it.
                    Repeater {
                        model: 4
                        Canvas {
                            required property int index
                            width: Math.max(0, horizonBanner.radius - horizonArtViewport.anchors.margins)
                            height: width
                            x: index === 1 || index === 2 ? horizonArtViewport.width - width : 0
                            y: index >= 2 ? horizonArtViewport.height - height : 0
                            rotation: index * 90
                            readonly property color capColor: horizonBanner.color
                            onCapColorChanged: requestPaint()
                            onCanvasSizeChanged: requestPaint()
                            onPaint: {
                                const ctx = getContext("2d")
                                const r = width
                                ctx.clearRect(0, 0, r, r)
                                ctx.fillStyle = capColor
                                ctx.beginPath()
                                ctx.moveTo(0, 0)
                                ctx.lineTo(r, 0)
                                ctx.arc(r, r, r, -Math.PI / 2, -Math.PI, true)
                                ctx.closePath()
                                ctx.fill()
                            }
                        }
                    }
                }
            }
            Text {
                text: screen.tr("session_forecast"); textFormat: Text.PlainText
                color: BrandTheme.colors.text; font.pixelSize: screen.compact ? 28 : 36
                font.bold: true; wrapMode: Text.WordWrap; Layout.fillWidth: true
                Accessible.role: Accessible.Heading
            }
            Text {
                objectName: "sessionForecastNotice"
                text: screen.tr("session_forecast_notice")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: screen.compact ? 17 : 20
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            Text {
                objectName: "sessionForecastDemoNotice"
                visible: !!screen.state.forecast.demo
                text: screen.tr("demo_horizon_notice")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 17
                font.bold: true
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            Text {
                objectName: "sessionForecastHandoffLoading"
                visible: !!screen.state.forecast.handoff_pending
                text: screen.tr("session_forecast_loading")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 23
                wrapMode: Text.Wrap; Layout.fillWidth: true
            }
            Repeater {
                objectName: "sessionForecastRows"
                model: screen.state.forecast.handoff_pending
                    ? (screen.state.forecast.previous_direction || []) : screen.state.forecast.sections
                GlassCard {
                    required property var modelData
                    objectName: "sessionForecastSection-" + modelData.id
                    readonly property string sectionTitle: screen.state.forecast.demo && modelData.title_key
                        ? screen.tr(modelData.title_key) : modelData.title || ""
                    readonly property string sectionBody: screen.state.forecast.demo && modelData.text_key
                        ? screen.tr(modelData.text_key) : modelData.text || ""
                    readonly property var nowPlaying: modelData.id === "current"
                        ? (screen.state.forecast.now_playing || {}) : ({})
                    visible: forecastSource.ready
                    Layout.fillWidth: true
                    RowLayout {
                        spacing: 10; Layout.fillWidth: true
                        FeatureIcon {
                            objectName: "sessionForecastSectionIcon"
                            iconName: modelData.id === "current" ? "play" : modelData.id === "guidance" ? "forecast_clock" : "forecast_target"
                            Layout.preferredWidth: 26; Layout.preferredHeight: 26; Layout.alignment: Qt.AlignTop
                            Accessible.ignored: true
                        }
                        Text {
                            text: sectionTitle; textFormat: Text.PlainText; color: BrandTheme.colors.text
                            font.pixelSize: 25; font.bold: true; wrapMode: Text.Wrap; Layout.fillWidth: true
                            Accessible.role: Accessible.Heading
                        }
                    }
                    Text { text: screen.tr("session_forecast_" + modelData.claim_type); visible: text !== sectionTitle && !nowPlaying.title; textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 18; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                    readonly property var guidance: ForecastGuidance.split(modelData.id, sectionBody)
                    ForecastCopyableText {
                        objectName: "sessionForecastSectionBody"
                        visible: !nowPlaying.title
                        text: guidance ? guidance.intro : sectionBody
                    }
                    RowLayout {
                        visible: !!nowPlaying.title || forecastSource.requiresSpotify
                        Layout.fillWidth: true
                        spacing: 12
                        GlassArtworkFrame {
                            id: forecastCover
                            readonly property var cover: screen.owner ? screen.owner.playbackArtwork : ({})
                            readonly property bool admitted: screen.showForecast && screen.liveViewOpen && GlassStyle.awake && !!nowPlaying.title
                                && forecastSource.requiresSpotify && forecastSource.ready
                                && cover.session_id === screen.state.session_id
                                && cover.item_id === screen.state.playback.item_id
                            visible: coverImage.status === Image.Ready
                            Layout.preferredWidth: screen.compact ? 84 : 100
                            Layout.preferredHeight: Layout.preferredWidth
                            Layout.alignment: Qt.AlignTop
                            radius: 14
                            padding: 3
                            imageItem: coverImage
                            Image {
                                id: coverImage
                                objectName: "sessionForecastCurrentArtwork"
                                anchors.fill: parent
                                source: forecastCover.admitted ? (forecastCover.cover.inline_source || "") : ""
                                sourceSize: screen.lowMemoryProfile ? Qt.size(128, 128) : Qt.size(0, 0)
                                cache: false
                                asynchronous: true
                                retainWhileLoading: false
                                fillMode: Image.PreserveAspectFit
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            Text {
                                objectName: "sessionForecastCurrentTitle"
                                text: nowPlaying.title || ""
                                visible: text.length > 0
                                textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: 23
                                font.bold: true; wrapMode: Text.Wrap; Layout.fillWidth: true
                            }
                            Text {
                                objectName: "sessionForecastCurrentArtist"
                                text: nowPlaying.artist || ""
                                visible: text.length > 0
                                textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 19
                                wrapMode: Text.Wrap; Layout.fillWidth: true
                            }
                            SessionAttribution {
                                id: forecastSource
                                objectName: "sessionForecastCurrentAttribution"
                                spotifyURL: modelData.id === "current" ? (screen.state.forecast.source_url || "") : ""
                                requiresSpotify: spotifyURL.length > 0
                                visible: requiresSpotify
                                Layout.fillWidth: true
                            }
                        }
                    }
                    ColumnLayout {
                        visible: !!guidance
                        spacing: 7; Layout.fillWidth: true
                        Repeater {
                            model: guidance ? guidance.tracks : []
                            RowLayout {
                                required property string modelData
                                spacing: 8; Layout.fillWidth: true
                                Text {
                                    text: "•"; color: BrandTheme.colors.text; font.pixelSize: 23
                                    Layout.alignment: Qt.AlignTop; Accessible.ignored: true
                                }
                                ForecastCopyableText {
                                    objectName: "sessionForecastQueueTrack"; text: modelData
                                }
                            }
                        }
                    }
                    ForecastCopyableText {
                        objectName: "sessionForecastQueueNote"; visible: !!guidance
                        text: guidance ? guidance.note : ""
                    }
                    GlassCard {
                        id: upNext
                        objectName: "sessionHorizonUpNext"
                        readonly property var preview: screen.state.forecast.up_next || ({})
                        visible: modelData.id === "current" && !!preview.title && nextSource.ready
                        Layout.fillWidth: true
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            SessionConfirmationAvatar {
                                objectName: "sessionHorizonUpNextAvatar"
                                mood: screen.state.mood || ""
                                Layout.preferredWidth: 32
                                Layout.preferredHeight: 32
                            }
                            SessionContributionHeading {
                                iconName: ""
                                label: screen.tr("session_forecast_up_next")
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 12
                            GlassArtworkFrame {
                                id: nextCover
                                readonly property var cover: screen.owner ? screen.owner.horizonArtwork : ({})
                                readonly property bool admitted: upNext.visible && nextSource.ready
                                    && cover.session_id === screen.state.session_id
                                    && cover.preview_id === upNext.preview.preview_id
                                    && cover.source_url === upNext.preview.source_url
                                visible: nextCoverImage.status === Image.Ready
                                Layout.preferredWidth: screen.compact ? 84 : 100
                                Layout.preferredHeight: Layout.preferredWidth
                                Layout.alignment: Qt.AlignTop
                                radius: 14
                                padding: 3
                                imageItem: nextCoverImage
                                Image {
                                    id: nextCoverImage
                                    objectName: "sessionHorizonUpNextArtwork"
                                    anchors.fill: parent
                                    source: nextCover.admitted ? (nextCover.cover.source || "") : ""
                                    sourceSize: screen.lowMemoryProfile ? Qt.size(128, 128) : Qt.size(0, 0)
                                    cache: false
                                    asynchronous: true
                                    retainWhileLoading: false
                                    fillMode: Image.PreserveAspectFit
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Text {
                                    objectName: "sessionHorizonUpNextTitle"
                                    Accessible.role: Accessible.StaticText
                                    Accessible.name: text
                                    text: upNext.preview.title || ""
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.text; font.pixelSize: 23; font.bold: true
                                    wrapMode: Text.Wrap; Layout.fillWidth: true
                                }
                                Text {
                                    objectName: "sessionHorizonUpNextArtist"
                                    Accessible.role: Accessible.StaticText
                                    Accessible.name: text
                                    text: upNext.preview.artist || ""
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted; font.pixelSize: 19
                                    wrapMode: Text.Wrap; Layout.fillWidth: true
                                }
                                SessionAttribution {
                                    id: nextSource
                                    objectName: "sessionHorizonUpNextAttribution"
                                    requiresSpotify: true
                                    spotifyURL: upNext.preview.source_url || ""
                                    Layout.fillWidth: true
                                }
                                Text {
                                    objectName: "sessionHorizonUpNextIntro"
                                    Accessible.role: Accessible.StaticText
                                    Accessible.name: text
                                    text: upNext.preview.text || ""
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.text; font.pixelSize: 21
                                    wrapMode: Text.Wrap; Layout.fillWidth: true
                                }
                            }
                        }
                    }
                }
            }
            Item {
                objectName: "sessionForecastEmpty"
                visible: screen.state.forecast.sections.length === 0 && !screen.state.forecast.handoff_pending
                Layout.fillWidth: true
                implicitHeight: Math.max(screen.compact ? 160 : 360, forecastEmptyContent.implicitHeight + 24)
                ColumnLayout {
                    id: forecastEmptyContent
                    anchors.centerIn: parent
                    width: parent.width
                    spacing: 12
                    FeatureIcon {
                        objectName: "sessionForecastEmptyIcon"
                        visible: !forecastScroll.initialForecastLoading
                        iconName: "forecast_horizon"
                        iconColor: BrandTheme.colors.muted
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: 40
                        Layout.preferredHeight: 40
                        Accessible.ignored: true
                    }
                    Text {
                        objectName: "sessionForecastEmptyMessage"
                        text: screen.tr(forecastScroll.initialForecastLoading ? "session_forecast_loading" : "session_forecast_empty")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 23
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignHCenter
                        Layout.fillWidth: true
                    }
                }
            }
        }
    }
    Rectangle {
        id: personaReactionCard
        objectName: "sessionPersonaReactionCard"
        visible: screen.personaReactionSurface && reactionText.text.length > 0
        anchors.top: historyScroll.top
        anchors.topMargin: 12
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(screen.width - 40, 540)
        height: reactionLayout.implicitHeight + 24
        z: 40
        radius: 16
        color: "#222740"
        border.color: "#557EA1CD"

        RowLayout {
            id: reactionLayout
            anchors.fill: parent
            anchors.margins: 12
            spacing: 12
            Text {
                id: reactionText
                objectName: "sessionPersonaReactionText"
                Layout.fillWidth: true
                text: screen.owner ? screen.owner.personaReactionText : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: BrandTheme.colors.text
                font.pixelSize: screen.compact ? 19 : 23
                Accessible.role: Accessible.StaticText
                Accessible.name: text
            }
            Button {
                objectName: "sessionPersonaReactionDismiss"
                text: screen.tr("close")
                Layout.minimumHeight: 44
                onClicked: screen.owner.dismissPersonaReaction()
            }
        }
        Shortcut {
            enabled: personaReactionCard.visible
            sequences: [StandardKey.Cancel]
            onActivated: screen.owner.dismissPersonaReaction()
        }
    }
    PageScrollView {
        id: historyScroll
        visible: !screen.showForecast && !searchPanel.inlineFiltering
        objectName: "sessionHistoryScroll"
        readonly property bool spaciousFlow: !screen.compact && !screen.historical
            && screen.state.loaded && screen.state.runtime_state === "active" && !screen.state.error
        readonly property int flowSpacing: spaciousFlow ? 26 : 22
        readonly property real dockClearance: composerDock.visible
            ? screen.height - composerDock.y + 24 : screen.navigationBottomInset + 20
        readonly property bool archiveAutoPageAllowed: visible && screen.historyViewOpen && screen.backend.paired
            && !screen.backend.demoMode && !screen.state.error && archiveMore.visible && archiveMore.enabled
            && !screen.historyNavigationBlocked && !screen.archiveMoreLoading
        readonly property bool timelineAutoPageAllowed: !!screen.timelineExtendScope && contentItem.atYBeginning
            && timelineExtend.y < contentItem.height
        readonly property bool recentTimelineAutoPageAllowed: visible && recentTimelineMore.visible
            && recentTimelineMore.enabled && !screen.historyNavigationBlocked && !screen.state.error
            && !contentItem.moving && recentTimelineMore.y + recentTimelineMore.height - contentItem.contentY
                <= contentItem.height - bottomOverlay + 2
        anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.left: parent.left; anchors.right: parent.right
        anchors.leftMargin: 20; anchors.rightMargin: 20
        readonly property int restingTopMargin: screen.idleWelcome && !screen.compact ? 44 : spaciousFlow ? flowSpacing : 20
        readonly property bool keyboardInset: searchPanel.inlineOpen && searchPanel.keyboardVisible
        anchors.topMargin: screen.historical || (screen.compact && screen.idleWelcome)
            ? toolbar.y + toolbar.height : 0
        anchors.bottomMargin: keyboardInset ? searchKeyboard.height + screen.navigationBottomInset + 20 : 0
        topOverlay: (screen.idleWelcome && !screen.compact ? 0 : toolbar.y + toolbar.height - anchors.topMargin)
            + (searchPanel.inlineOpen ? restingTopMargin + activeSearchHeader.height + 12
                : screen.showSessionModes ? 10 : restingTopMargin)
        bottomOverlay: keyboardInset ? 0 : dockClearance
        clip: true; contentWidth: availableWidth
        contentHeight: historyContent.implicitHeight
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        onContentHeightChanged: retainedCoverVisibility.start()
        onHeightChanged: retainedCoverVisibility.start()
        readonly property bool automaticRetainedArtworkVisible: !searchPanel.showing && !screen.trackArtworkOverlayOpen
        readonly property real flowViewportTop: {
            if (!contentItem || !Number.isFinite(contentItem.contentY)) return 0
            return historyContent.mapFromItem(contentItem, 0, 0).y
        }
        onAutomaticRetainedArtworkVisibleChanged: retainedCoverVisibility.start()
        TapHandler {
            onPressedChanged: if (pressed) screen.popupInputActivity()
        }
        Connections {
            target: historyScroll.contentItem
            function onContentYChanged() { retainedCoverVisibility.start() }
            function onMovingChanged() { retainedCoverVisibility.start() }
        }
        Timer {
            id: retainedCoverVisibility
            interval: 60
            function firstArtworkRow(rows, top) {
                const first = rows.itemAt(0)
                if (!first || first.y + first.height > top) return 0
                let low = 1
                let high = rows.count
                while (low < high) {
                    const middle = Math.floor((low + high) / 2)
                    const row = rows.itemAt(middle)
                    if (!row) return 0
                    if (row.y + row.height <= top) low = middle + 1
                    else high = middle
                }
                return low
            }
            onTriggered: {
                if (!screen.owner) return
                const timeline = screen.historyViewOpen
                if (!timeline && (!screen.liveViewOpen || screen.showForecast || searchPanel.inlineFiltering)) {
                    screen.owner.observeRetainedEntryArtwork("", "", [])
                    return
                }
                const sid = timeline ? (screen.state.timeline.session || {}).session_id || "" : screen.state.session_id
                const rows = timeline ? historyRows : conversationRows
                const flick = historyScroll.contentItem
                const candidates = []
                const automatic = []
                // Both repeaters place their delegates in historyContent. A Flow
                // loader fills its row, so reject offscreen rows before reading
                // their QVariant metadata or mapping individual card positions.
                const top = flick && rows.count ? historyContent.mapFromItem(flick, 0, 0).y : 0
                const bottom = top + (flick ? flick.height : 0)
                const visibleTop = top + historyScroll.topOverlay
                const visibleBottom = bottom - historyScroll.bottomOverlay
                const first = flick && rows.count ? firstArtworkRow(rows, top) : 0
                for (let i = first; flick && i < rows.count; ++i) {
                    const delegate = rows.itemAt(i)
                    if (!delegate) continue
                    // This ColumnLayout places each successive row below the last.
                    if (delegate.y >= bottom) break
                    if (delegate.y + delegate.height <= top) continue
                    const card = timeline ? delegate : delegate.item
                    const entry = card ? card.entry : null
                    if (!entry || entry.session_id !== sid) continue
                    const media = (entry.session_media || {}).artwork || {}
                    if (entry.kind !== "conversation_dj" && entry.kind !== "playback_observed"
                            && (entry.kind !== "dj_moment" || (!(media.state === "ready"
                                && ["cover", "contextual_artist"].includes(media.role)) && !entry.spotify_source_url))) continue
                    if (!card.visible) continue
                    candidates.push(entry.entry_id)
                    if (historyScroll.automaticRetainedArtworkVisible
                            && (entry.kind === "playback_observed" || entry.music_announcement_display === true)
                            && Math.min(visibleBottom, delegate.y + delegate.height)
                                 - Math.max(visibleTop, delegate.y) >= 24)
                        automatic.push(entry.entry_id)
                }
                screen.owner.observeVisibleRetainedEntryArtwork(timeline ? "timeline" : "flow", sid,
                    candidates, automatic, !!flick && !flick.moving)
            }
        }
        Binding {
            target: historyScroll.contentItem
            property: "flickableDirection"
            value: Flickable.VerticalFlick
        }
        Timer {
            interval: 120
            running: historyScroll.recentTimelineAutoPageAllowed || historyScroll.timelineAutoPageAllowed
                || (historyScroll.archiveAutoPageAllowed
                && historyScroll.contentItem.contentHeight <= historyScroll.contentItem.height)
            onTriggered: {
                if (historyScroll.recentTimelineAutoPageAllowed)
                    recentTimelineMore.clicked()
                else if (historyScroll.timelineAutoPageAllowed)
                    screen.owner.extendEntries(screen.readingAnchor(), screen.readingOffset)
                else screen.loadMoreArchive()
            }
        }
        PullToRefresh {
            objectName: "sessionFlowPullToRefresh"
            readonly property bool flowRefreshAllowed: screen.liveViewOpen && !!screen.state.session_id
            readonly property string savedSessionId: (screen.state.timeline.session || {}).session_id || ""
            readonly property bool currentHistoryCanRecover: screen.currentHistory && !!screen.state.session_id
                && ["offline", "unavailable", "conflict"].includes(screen.state.error)
            readonly property bool historyRefreshAllowed: screen.historyViewOpen
                && (savedSessionId.length > 0 || !screen.currentHistory || currentHistoryCanRecover)
                && !screen.state.saved_open_retry
                && !screen.historyReadPending && !screen.archiveIntent && !screen.archiveReadActive
            onHistoryRefreshAllowedChanged: armed = false
            onSavedSessionIdChanged: armed = false
            flickable: historyScroll.contentItem
            canRefresh: historyScroll.visible && (flowRefreshAllowed || historyRefreshAllowed) && screen.backend.paired
                && !screen.backend.demoMode && !screen.owner.busy && !screen.owner.refreshing
                && !searchPanel.showing && !screen.searchRefreshPending
            onRefreshRequested: {
                if (historyRefreshAllowed) screen.refreshHistoryFromPull()
                else screen.refreshRuntime(historyScroll)
            }
        }
        ColumnLayout {
            id: historyContent
            width: parent.width; spacing: historyScroll.flowSpacing
            Item {
                id: flowModeSlot
                visible: screen.showSessionModes && !screen.showForecast
                Layout.fillWidth: true
                Layout.preferredHeight: modeSwitch.height
            }
            Text {
                id: historyHeading
                objectName: "sessionFlowHeading"
                visible: !screen.idleWelcome && (screen.historical || screen.backend.demoMode || !screen.state.loaded
                    || !screen.state.session_id || screen.state.runtime_state !== "active" || !!screen.state.error)
                text: {
                    const showingTimeline = screen.currentHistory || !!screen.state.timeline.session
                    const key = screen.historical ? (showingTimeline ? "session_history_title" : "session_history") : "session_title"
                    return (savedHeader.timing.navigation_title || screen.tr(key))
                        + (screen.backend.demoMode ? " · " + screen.tr("demo_mode") : "")
                }
                color: BrandTheme.colors.text; font.pixelSize: screen.width > 800 ? 40 : 30; font.bold: true
                textFormat: Text.PlainText; Layout.fillWidth: true
            }
            Text {
                objectName: "sessionInitialLoading"
                visible: !screen.historical && screen.owner.refreshing && !screen.state.loaded
                    && !screen.state.session_id && !screen.state.error
                text: screen.tr("loading")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 21
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            RowLayout {
                id: historyInitialLoading
                objectName: screen.currentHistory ? "sessionCurrentHistoryLoading" : "sessionArchiveInitialLoading"
                visible: screen.historyViewOpen && !screen.state.timeline.session
                    && (screen.currentHistory || !screen.state.history_loaded)
                    && !screen.state.error && !screen.backend.demoMode
                    && screen.historyReadOutstanding
                Layout.alignment: Qt.AlignHCenter
                spacing: 10
                BrandBusyIndicator {
                    running: parent.visible
                    Layout.preferredWidth: 30
                    Layout.preferredHeight: 30
                }
                Text {
                    text: screen.tr("loading")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 21
                }
            }
            GlassCard {
                id: flowConnectionCard
                visible: screen.liveViewOpen && !screen.showForecast && screen.backend.paired && !screen.backend.demoMode
                    && !!screen.state.session_id && screen.state.connection_offline
                Layout.fillWidth: true
                Text {
                    objectName: "sessionFlowConnectionStatus"
                    text: screen.tr(screen.connectionRetrying ? "session_connection_retrying" : "session_connection_offline")
                    color: BrandTheme.colors.warning
                    font.pixelSize: 21
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "sessionFlowReconnect"
                    enabled: !screen.owner.busy && !screen.owner.connectionReadInFlight
                    busy: screen.connectionRetrying
                    opacity: enabled || busy ? 1 : 0.4
                    iconName: "refresh"
                    text: screen.tr("session_connection_retry")
                    onClicked: screen.owner.refresh(true)
                }
            }
            VinylPlaceholder {
                id: waitingVinyl
                objectName: "sessionWaitingVinyl"
                readonly property real compactHeightRatio: waitingCard.showStartHint && composerDock.visible ? 0.26 : 0.38
                visible: !screen.historical && screen.state.session_id.length > 0 && screen.state.loaded
                    && !screen.state.playback.item_id
                    && (!screen.state.profile_confirmation_required || screen.backend.demoMode)
                Layout.preferredWidth: Math.min(parent.width, screen.compact ? screen.height * compactHeightRatio : 520)
                Layout.preferredHeight: width
                Layout.alignment: Qt.AlignHCenter
            }
            GlassCard {
                readonly property bool profileMissing: screen.state.error === "profile_unavailable" || screen.state.error === "profile_required"
                id: sessionErrorCard
                visible: screen.state.error.length > 0
                Layout.fillWidth: true
                Text {
                    objectName: "sessionRuntimeErrorMessage"
                    text: screen.tr(screen.state.error === "uncertain" ? "session_uncertain"
                        : screen.state.error === "session_projection_too_large" ? "session_projection_too_large"
                        : sessionErrorCard.profileMissing ? "session_profile_missing" : "session_error")
                    color: BrandTheme.colors.warning; font.pixelSize: 21; wrapMode: Text.WordWrap
                    Layout.fillWidth: true; textFormat: Text.PlainText
                }
                GlassButton {
                    objectName: "sessionRecheckProfile"
                    visible: sessionErrorCard.profileMissing && screen.backend.paired && !screen.backend.demoMode
                    enabled: toolbarRefresh.enabled
                    iconName: toolbarRefresh.refreshing ? "" : "refresh"
                    text: screen.tr(toolbarRefresh.refreshing ? "loading" : "session_profile_recheck")
                    onClicked: screen.refreshDisplayedSession()
                }
                GlassButton {
                    objectName: "sessionRuntimeRetry"
                    visible: screen.liveViewOpen && !screen.showForecast && !flowConnectionCard.visible
                        && screen.backend.paired && !screen.backend.demoMode
                        && !(screen.state.question_recovery || ({})).action
                        && ["offline", "unavailable", "conflict", "uncertain", "session_projection_too_large"]
                            .includes(screen.state.error)
                    enabled: toolbarRefresh.enabled
                    busy: toolbarRefresh.refreshing
                    iconName: "refresh"
                    text: screen.tr("session_archive_retry")
                    onClicked: screen.owner.refresh(true)
                }
                GlassButton {
                    objectName: "sessionArchiveRetry"
                    visible: screen.historyViewOpen && (screen.state.history_available || screen.currentHistory)
                        && ["offline", "unavailable", "conflict"].indexOf(screen.state.error) >= 0
                    enabled: !screen.owner.busy && !screen.historyReadPending
                        && !screen.archiveReadActive && !screen.archiveIntent
                    iconName: "refresh"
                    text: screen.tr(screen.state.saved_open_retry ? "session_saved_reopen" : "session_archive_retry")
                    onClicked: {
                        if (screen.state.saved_open_retry) screen.owner.retrySavedOpen()
                        else screen.refreshHistory(true)
                    }
                }
            }
            GlassCard {
                objectName: "sessionFlowReadError"
                visible: screen.liveViewOpen && !screen.showForecast && !flowConnectionCard.visible
                    && !screen.state.error && screen.state.flow_read_failed
                Layout.fillWidth: true
                Text {
                    text: screen.tr("session_flow_read_failed")
                    color: BrandTheme.colors.warning
                    font.pixelSize: 21
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "sessionFlowRetry"
                    visible: screen.backend.paired && !screen.backend.demoMode
                    enabled: !screen.owner.busy && !screen.owner.refreshing
                    iconName: screen.owner.refreshing ? "" : "refresh"
                    text: screen.tr(screen.owner.refreshing ? "loading" : "session_archive_retry")
                    onClicked: screen.owner.refresh(true)
                }
            }
            Text {
                visible: !screen.historical && !!screen.state.owner_read_only
                text: screen.tr("session_owner_read_only"); textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 21
                wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            Loader {
                visible: screen.idleWelcome
                active: !screen.lowMemoryProfile || visible
                Layout.fillWidth: true
                Layout.maximumWidth: screen.width > screen.height ? 960 : Infinity
                Layout.alignment: Qt.AlignHCenter
                sourceComponent: SessionStartCard {
                    backend: screen.backend
                    ownerConfirmed: !screen.state.profile_confirmation_required && !screen.state.owner_read_only
                        && !screen.connectionOffline
                    busy: screen.owner.busy
                    starting: screen.owner.startingSession
                    onStartRequested: function(mood) { screen.owner.start(mood) }
                    onSettingsReviewShown: function(panel) {
                        const flick = historyScroll.contentItem
                        if (!historyScroll.visible || !flick || flick.dragging || flick.moving) return
                        historyContent.ensurePolished()
                        panel.ensurePolished()
                        const top = panel.mapToItem(flick, 0, 0).y
                        const bottom = flick.height - historyScroll.dockClearance
                        const delta = Math.min(top - 12, top + panel.height + 12 - bottom)
                        if (delta > 0) flick.contentY = historyScroll.insetBounds.clamp(flick.contentY + delta)
                    }
                }
            }
            // Current music context precedes admitted native Moments, as in the Apple header.
            GlassCard {
                id: playbackMetadata
                objectName: "sessionPlaybackMetadata"
                artworkTint: screen.artworkTint
                visible: !screen.historical && !!screen.state.playback.item_id
                readonly property bool compactPaused: screen.compact && screen.state.playback.state === "paused"
                Layout.fillWidth: true
                padding: screen.compact ? 16 : 0
                background: GlassSurface { visible: screen.compact; artworkTint: playbackMetadata.artworkTint }
                GridLayout {
                    id: playbackGrid
                    objectName: "sessionPlaybackGrid"
                    columns: 2
                    columnSpacing: screen.compact ? 12 : 24 * screen.ipadScale
                    rowSpacing: screen.compact ? 8 : 10
                    Layout.fillWidth: true
                    readonly property bool wideDisplaySplit: !screen.compact && screen.backend.releaseProfile === "pi5-arm64"
                    // Split only the width the two columns can actually use.
                    readonly property real artSlotWidth: wideDisplaySplit
                        ? Math.floor(Math.max(0, playbackMetadata.availableWidth - columnSpacing) * 0.4) : 0
                    Item {
                        id: coverTile
                        visible: screen.trackArtworkAvailable
                        Layout.row: 0
                        Layout.column: 0
                        Layout.rowSpan: screen.compact ? 1 : 3
                        Layout.minimumWidth: playbackGrid.wideDisplaySplit ? playbackGrid.artSlotWidth : 0
                        Layout.maximumWidth: playbackGrid.wideDisplaySplit ? playbackGrid.artSlotWidth
                            : Math.floor(playbackMetadata.availableWidth / 2)
                        Layout.preferredWidth: playbackGrid.wideDisplaySplit ? playbackGrid.artSlotWidth
                            : Math.min(Layout.maximumWidth, screen.compact ? 120 : 2 * Math.round(270 * screen.ipadScale))
                        Layout.preferredHeight: Layout.preferredWidth
                        Layout.alignment: playbackGrid.wideDisplaySplit ? (Qt.AlignTop | Qt.AlignHCenter) : Qt.AlignTop

                        Item {
                            id: artworkPlayback
                            objectName: "sessionArtworkPlayback"
                            anchors.fill: parent
                            readonly property string playPause: screen.owner.artworkToggleCommand
                                || (screen.state.playback.state === "paused" ? "play" : "pause")
                            readonly property bool needsSpeaker: !!screen.state.playback_control.speaker_choice_available
                            readonly property string gestureScope: {
                                const control = screen.state.playback_control
                                const item = screen.state.playback.item_id
                                const output = screen.backend.outputDeviceId
                                const observedItem = screen.backend.trackInsightPlaybackItemId
                                if (!screen.liveViewOpen || screen.showForecast || screen.trackArtworkOverlayOpen
                                        || outputPanelLoader.panelVisible
                                        || !visible || !control.enabled || !control.transport_epoch
                                        || !item || (needsSpeaker ? observedItem && item !== observedItem
                                            : !output || item !== observedItem))
                                    return ""
                                return JSON.stringify([screen.composerContext, item, output,
                                    screen.state.playback.target_name || "", control.transport_epoch, needsSpeaker, playPause])
                            }
                            property string pressedScope: ""
                            property int taps: 0

                            function cancelTaps() {
                                tapDeadline.stop()
                                taps = 0
                                pressedScope = ""
                            }
                            function sendCommand(command) {
                                if (!gestureScope) return
                                cancelTaps()
                                if (needsSpeaker) {
                                    if (command === "play" || command === "pause")
                                        outputPanelLoader.openFrom(artworkPlayback, true)
                                    return
                                }
                                screen.owner.playbackArtworkCommand(screen.state.session_id,
                                    screen.state.playback.item_id, command,
                                    screen.state.playback_control.transport_epoch, screen.backend.outputDeviceId)
                            }
                            onGestureScopeChanged: cancelTaps()
                            Accessible.role: Accessible.Button
                            Accessible.ignored: !gestureScope
                            Accessible.name: screen.tr(needsSpeaker ? "output_device" : playPause)
                            Accessible.onPressAction: sendCommand(playPause)
                            activeFocusOnTab: !!gestureScope
                            Keys.onSpacePressed: function(event) {
                                if (!event.isAutoRepeat) artworkPlayback.sendCommand(artworkPlayback.playPause)
                            }
                            Keys.onReturnPressed: function(event) {
                                if (!event.isAutoRepeat) artworkPlayback.sendCommand(artworkPlayback.playPause)
                            }

                            TapHandler {
                                id: artworkTap
                                enabled: !!artworkPlayback.gestureScope
                                gesturePolicy: TapHandler.DragThreshold
                                onPressedChanged: {
                                    if (!pressed) return
                                    const position = artworkTrigger.mapFromItem(artworkPlayback, point.position)
                                    if (artworkTrigger.contains(position)) artworkPlayback.cancelTaps()
                                    else artworkPlayback.pressedScope = artworkPlayback.gestureScope
                                }
                                onCanceled: artworkPlayback.cancelTaps()
                                onTapped: {
                                    if (!artworkPlayback.pressedScope
                                            || artworkPlayback.pressedScope !== artworkPlayback.gestureScope) return
                                    ++artworkPlayback.taps
                                    tapDeadline.restart()
                                }
                            }
                            Timer {
                                id: tapDeadline
                                interval: 320
                                onTriggered: {
                                    const count = artworkPlayback.taps
                                    const current = !artworkTap.pressed
                                        && artworkPlayback.pressedScope === artworkPlayback.gestureScope
                                    artworkPlayback.cancelTaps()
                                    if (!current) return
                                    if (count === 1) artworkPlayback.sendCommand(artworkPlayback.playPause)
                                    else if (count === 2) artworkPlayback.sendCommand("next")
                                    else if (count === 3) artworkPlayback.sendCommand("previous")
                                }
                            }

                            Item {
                                anchors.fill: parent
                                VinylPlaceholder {
                                    objectName: "sessionPlaybackVinyl"
                                    cacheRotation: screen.lowMemoryProfile
                                    anchors.fill: parent
                                    visible: trackArtworkFrame.active && trackCover.status !== Image.Ready
                                    radius: screen.compact ? 14 : 24
                                    playing: screen.liveViewOpen && !screen.showForecast && !screen.trackArtworkOverlayOpen
                                        && screen.state.playback.state === "playing" && screen.backend.playing
                                        && screen.state.playback.item_id === screen.backend.trackInsightPlaybackItemId
                                        && artworkPlayback.playPause === "pause"
                                }
                                GlassArtworkFrame {
                                    id: trackArtworkFrame
                                    objectName: "sessionTrackArtworkFrame"
                                    anchors.fill: parent
                                    visible: trackCover.status === Image.Ready
                                    radius: screen.compact ? 14 : 24
                                    padding: screen.compact ? 3 : 6
                                    backend: screen.backend
                                    imageItem: trackCover
                                    leaseKey: screen.state.playback.item_id || ""
                                    active: screen.liveViewOpen && !screen.showForecast && !screen.trackArtworkOverlayOpen
                                        && GlassStyle.awake && exposesArtwork
                                    // QML visibility alone does not include the ScrollView's clip.
                                    readonly property bool exposesArtwork: {
                                        const flick = historyScroll.contentItem
                                        if (!coverTile.visible || !flick || flick.height <= 0 || height <= 0) return false
                                        const position = flick.contentY + playbackMetadata.y + coverTile.y + historyScroll.height
                                        if (!Number.isFinite(position)) return false
                                        const top = mapToItem(flick, 0, 0).y
                                        return top < flick.height && top + height > 0
                                    }
                                    readonly property bool breathes: active && !GlassStyle.reduceMotion
                                        && trackCover.status === Image.Ready
                                        && screen.state.playback.state === "playing" && screen.backend.playing
                                        && screen.state.playback.item_id === screen.backend.trackInsightPlaybackItemId
                                        && screen.owner.artworkToggleCommand === "pause"
                                    readonly property int breathingHalfCycle: 2100
                                    readonly property real breathingMinimum: 0.97
                                    property int breathingElapsed: 0
                                    property real breathingScale: 1
                                    scale: breathingScale
                                    onBreathesChanged: if (!breathes) {
                                        breathingElapsed = 0
                                        breathingScale = 1
                                    }
                                    Timer {
                                        interval: 80
                                        repeat: true
                                        running: trackArtworkFrame.breathes && screen.lowMemoryProfile
                                        onTriggered: {
                                            const halfCycle = trackArtworkFrame.breathingHalfCycle
                                            const elapsed = (trackArtworkFrame.breathingElapsed + interval) % (2 * halfCycle)
                                            trackArtworkFrame.breathingElapsed = elapsed
                                            trackArtworkFrame.breathingScale = 1 - (1 - trackArtworkFrame.breathingMinimum)
                                                * (1 - Math.cos(Math.PI * elapsed / halfCycle)) / 2
                                        }
                                    }
                                    SequentialAnimation on breathingScale {
                                        running: trackArtworkFrame.breathes && !screen.lowMemoryProfile
                                        loops: Animation.Infinite
                                        NumberAnimation { to: trackArtworkFrame.breathingMinimum; duration: trackArtworkFrame.breathingHalfCycle; easing.type: Easing.InOutSine }
                                        NumberAnimation { to: 1; duration: trackArtworkFrame.breathingHalfCycle; easing.type: Easing.InOutSine }
                                    }
                                    admissionCheck: function() {
                                        return screen.owner.playbackArtwork.session_id === screen.state.session_id
                                            && screen.owner.playbackArtwork.item_id === screen.state.playback.item_id
                                            && !!screen.owner.playbackArtwork.source
                                    }
                                    Image {
                                        id: trackCover
                                        objectName: "sessionTrackArtwork"
                                        sourceSize: screen.lowMemoryProfile ? Qt.size(128, 128) : Qt.size(0, 0)
                                        anchors.fill: parent
                                        source: trackArtworkFrame.active && trackArtworkFrame.admittedCover
                                            ? (screen.owner.playbackArtwork.inline_source || "") : ""
                                        cache: false
                                        asynchronous: true
                                        retainWhileLoading: false
                                        fillMode: Image.PreserveAspectFit
                                    }
                                    readonly property bool admittedCover: admissionCheck()
                                }
                            }
                            Rectangle {
                                anchors.fill: parent
                                visible: artworkPlayback.activeFocus
                                color: "transparent"
                                border.color: BrandTheme.colors.actionAccent
                                border.width: 2
                                radius: screen.compact ? 14 : 24
                            }
                        }
                        Rectangle {
                            id: artworkCommandFeedback
                            objectName: "sessionArtworkCommandFeedback"
                            readonly property string command: screen.owner.artworkPlaybackFeedback
                            anchors.centerIn: parent
                            width: screen.compact ? 64 : 96
                            height: width
                            radius: width / 2
                            color: "#73000000"
                            visible: screen.liveViewOpen && !screen.trackArtworkOverlayOpen && !!command

                            FeatureIcon {
                                anchors.centerIn: parent
                                width: parent.width * 0.56
                                height: width
                                objectName: "sessionArtworkCommandSymbol"
                                iconName: artworkCommandFeedback.command
                                iconColor: "white"
                            }
                        }
                        Rectangle {
                            objectName: "sessionArtworkResume"
                            anchors.centerIn: parent
                            width: screen.compact ? 52 : 76
                            height: width
                            radius: width / 2
                            color: "#73000000"
                            visible: !!artworkPlayback.gestureScope && artworkPlayback.playPause === "play"
                                && !artworkTap.pressed && !artworkPlayback.taps && !artworkCommandFeedback.visible
                                && !screen.owner.artworkResumeSuppressed
                            FeatureIcon {
                                anchors.centerIn: parent
                                width: parent.width * 0.56
                                height: width
                                iconName: "play"
                                iconColor: "white"
                            }
                        }
                        GlassButton {
                            id: artworkTrigger
                            objectName: "sessionExpandTrackArtwork"
                            anchors.top: parent.top
                            anchors.right: parent.right
                            anchors.margins: 6
                            width: 44
                            height: 44
                            padding: 6
                            iconName: "fullscreen"
                            Accessible.name: screen.tr("track_artwork_fullscreen")
                            onClicked: screen.expandTrackArtwork(artworkTrigger)
                        }
                    }
                    RowLayout {
                        id: trackTitleRow
                        Layout.row: 0
                        Layout.column: 1
                        Layout.alignment: Qt.AlignTop
                        Layout.fillWidth: true
                        spacing: 12
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: screen.compact ? 4 : 12
                            objectName: "sessionExpandTrackMetadata"
                            TapHandler {
                                enabled: screen.trackArtworkAvailable
                                onTapped: screen.expandTrackArtwork(artworkTrigger)
                            }
                            Text {
                                objectName: "sessionPlaybackTitle"
                                visible: playbackSources.ready && text.trim().length > 0
                                text: screen.state.playback.title || ""; textFormat: Text.PlainText
                                font.pixelSize: screen.compact ? 24 : 30; font.bold: true
                                color: BrandTheme.colors.text; wrapMode: Text.Wrap
                                maximumLineCount: playbackMetadata.compactPaused ? 2 : 2147483647
                                elide: playbackMetadata.compactPaused ? Text.ElideRight : Text.ElideNone
                                Accessible.name: text
                                Layout.fillWidth: true; Layout.minimumWidth: 0
                            }
                            Text {
                                objectName: "sessionPlaybackArtist"
                                visible: playbackSources.ready && text.length > 0
                                text: screen.state.playback.artist || ""
                                textFormat: Text.PlainText; font.pixelSize: screen.compact ? 22 : 26
                                color: BrandTheme.colors.muted; wrapMode: Text.Wrap; Layout.fillWidth: true
                                maximumLineCount: playbackMetadata.compactPaused ? 1 : 2147483647
                                elide: playbackMetadata.compactPaused ? Text.ElideRight : Text.ElideNone
                                Accessible.name: text
                            }
                            Text {
                                objectName: "sessionPlaybackAlbum"
                                visible: playbackSources.ready && text.length > 0
                                text: screen.state.playback.album || ""
                                textFormat: Text.PlainText; font.pixelSize: screen.compact ? 21 : 23
                                color: BrandTheme.colors.muted; wrapMode: Text.Wrap; Layout.fillWidth: true
                                maximumLineCount: playbackMetadata.compactPaused ? 1 : 2147483647
                                elide: playbackMetadata.compactPaused ? Text.ElideRight : Text.ElideNone
                                Accessible.name: text
                            }
                        }
                    }
                    GridLayout {
                        id: playbackProgressRow
                        columns: 2
                        objectName: "sessionPlaybackProgressRow"
                        readonly property var control: screen.state.playback_control
                        readonly property string outputId: screen.backend.outputDeviceId || ""
                        readonly property var favorite: control.overlay_output === outputId
                            ? (control.overlay_state || {}).toggle_favorite : undefined
                        readonly property string favoriteScope: visible && screen.liveViewOpen
                            && !screen.trackArtworkOverlayOpen && outputId && control.transport_epoch
                            && (control.overlay_commands || []).includes("toggle_favorite")
                            ? JSON.stringify([control.transport_epoch, control.overlay_revision, outputId]) : ""
                        property string requestedFavoriteScope: ""
                        readonly property bool needsFavoriteRead: !!favoriteScope && favoriteScope !== requestedFavoriteScope
                            && typeof favorite !== "boolean" && control.enabled && !screen.owner.refreshing
                        onFavoriteScopeChanged: if (!favoriteScope) requestedFavoriteScope = ""
                        onNeedsFavoriteReadChanged: if (needsFavoriteRead) Qt.callLater(readFavorite)
                        Component.onCompleted: if (needsFavoriteRead) Qt.callLater(readFavorite)

                        function readFavorite() {
                            if (!needsFavoriteRead) return
                            const scope = favoriteScope
                            if (screen.owner.readPlaybackOverlay(screen.state.session_id, screen.state.playback.item_id,
                                    control.transport_epoch, outputId))
                                requestedFavoriteScope = scope
                        }

                        visible: playbackSources.ready && screen.state.playback.time_label !== undefined
                        Layout.row: 1
                        Layout.column: screen.compact ? 0 : 1
                        Layout.columnSpan: screen.compact ? 2 : 1
                        Layout.fillWidth: true
                        SessionTransportButton {
                            objectName: "sessionPlaybackFavorite"
                            Layout.row: 1
                            Layout.column: 0
                            commandName: "toggle_favorite"
                            buttonSize: 44
                            tint: GlassStyle.enabled ? BrandTheme.colors.white : BrandTheme.colors.actionAccent
                            foregroundColor: BrandTheme.colors.white
                            visible: !!playbackProgressRow.favoriteScope
                                && (typeof playbackProgressRow.favorite === "boolean" || waiting)
                            checked: playbackProgressRow.favorite === true
                            iconName: checked ? "heart_filled" : "heart"
                            accessibleLabelKey: checked ? "session_favorite_remove" : "session_favorite_add"
                            helpText: transportPanel.visible || volumePanelLoader.panelVisible || outputPanelLoader.panelVisible
                                ? "" : screen.tr(accessibleLabelKey)
                            waiting: !!playbackProgressRow.control.toggling_favorite
                        }
                        SessionPlaybackShortcut {
                            id: insightShortcut
                            objectName: "sessionPlaybackInsight"
                            Layout.row: 0
                            Layout.column: 0
                            Layout.preferredWidth: 44
                            implicitHeight: 44
                            opacity: 1
                            padding: 0
                            enabled: screen.liveViewOpen && !!screen.state.playback_control.available
                                && screen.backend.hasTrackTitle && !screen.backend.askDjBusy
                                && screen.state.playback.item_id === screen.backend.trackInsightPlaybackItemId
                            Accessible.name: screen.tr("track_insight")
                            Accessible.onPressAction: {
                                if (insightShortcut.enabled && insightShortcut.visible)
                                    insightShortcut.currentTrackClicked()
                            }
                            background: Item {}
                            onCurrentTrackClicked: {
                                if (!screen.backend.canOpenSessionTrackInsight(screen.state.session_id, screen.state.playback.item_id))
                                    return
                                screen.navigate("trackinsight")
                                if (!screen.backend.playing) screen.backend.openTrackInsight(true)
                            }
                            contentItem: Item {
                                Row {
                                    id: playbackMeter
                                    objectName: "sessionPlaybackMeter"
                                    readonly property bool playing: screen.state.playback.state === "playing"
                                    readonly property bool withinViewport: {
                                        const flick = historyScroll.contentItem
                                        if (!flick || !parent || flick.height <= 0) return false
                                        const top = historyContent.y + playbackMetadata.y + playbackMetadata.contentItem.y
                                            + playbackGrid.y + playbackProgressRow.y + insightShortcut.y + parent.y + y - flick.contentY
                                        return top < flick.height && top + height > 0
                                    }
                                    readonly property bool animating: visible && playing && GlassStyle.motionEnabled
                                        && screen.backend.releaseProfile !== "pi-zero-2w-arm64"
                                        && Qt.application.state === Qt.ApplicationActive && withinViewport
                                    property real phase: 0
                                    spacing: 2
                                    anchors.centerIn: parent
                                    width: 18
                                    height: 20
                                    Accessible.ignored: true
                                    Timer {
                                        interval: 80
                                        repeat: true
                                        running: playbackMeter.animating
                                        onTriggered: playbackMeter.phase = (playbackMeter.phase + 0.32) % (2 * Math.PI)
                                    }
                                    Repeater {
                                        model: [0.85, 0.35, 0.62, 0.25]
                                        Rectangle {
                                            required property int index
                                            required property real modelData
                                            readonly property real level: playbackMeter.animating
                                                ? 0.18 + 0.82 * (0.5 + 0.5 * Math.sin(playbackMeter.phase + index * 1.7))
                                                : playbackMeter.playing ? modelData : 0.16
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 3
                                            height: Math.max(3, playbackMeter.height * level)
                                            radius: 1
                                            color: BrandTheme.colors.text
                                        }
                                    }
                                }
                            }
                        }
                        SessionPlaybackShortcut {
                            id: progressButton
                            objectName: "sessionPlaybackProgress"
                            Layout.row: 0
                            Layout.column: 1
                            Layout.fillWidth: true
                            enabled: !!screen.state.playback_control.available && !screen.connectionOffline
                            opacity: 1
                            padding: 0
                            implicitHeight: 44
                            Accessible.name: screen.tr("session_playback_controls")
                            Accessible.description: screen.displayedPlaybackTime
                            Accessible.onPressAction: {
                                if (progressButton.visible && progressButton.enabled && progressButton.transportEpoch > 0)
                                    progressButton.currentTrackClicked()
                            }
                            background: Rectangle {
                                radius: 8
                                color: progressButton.down ? BrandTheme.colors.surfaceRaised : "transparent"
                                border.color: progressButton.activeFocus ? BrandTheme.colors.actionAccent : "transparent"
                            }
                            onVisibleChanged: if (!visible && transportPanel) transportPanel.close()
                            onEnabledChanged: if (!enabled && transportPanel) transportPanel.close()
                            onCurrentTrackClicked: {
                                transportPanel.openFromControl(progressButton)
                            }
                            contentItem: RowLayout {
                                SessionPlaybackPositionBar {
                                    objectName: "sessionPlaybackBar"
                                    Layout.fillWidth: true
                                }
                                Text {
                                    id: playbackTime
                                    objectName: "sessionPlaybackTime"
                                    text: screen.displayedPlaybackTime
                                    textFormat: Text.PlainText
                                    font.pixelSize: screen.compact ? 16 : 18
                                    font.features: ({ "tnum": 1 })
                                    color: BrandTheme.colors.muted
                                    horizontalAlignment: Text.AlignRight
                                    Layout.preferredWidth: Math.max(implicitWidth, playbackTimeWidth.advanceWidth)
                                    Accessible.ignored: true

                                    TextMetrics {
                                        id: playbackTimeWidth
                                        font: playbackTime.font
                                        text: {
                                            const duration = playbackTime.text.split(" / ")[1]
                                            return duration ? duration + " / " + duration : playbackTime.text
                                        }
                                    }
                                }
                            }
                        }
                    }
                    RowLayout {
                        visible: playbackSources.ready && (!!outputShortcut.currentOutput || outputShortcut.canChooseOutput
                            || volumeShortcut.visible || playbackSources.visible)
                        Layout.row: 2
                        Layout.column: screen.compact ? 0 : 1
                        Layout.columnSpan: screen.compact ? 2 : 1
                        Layout.fillWidth: true
                        SessionPlaybackShortcut {
                            id: outputShortcut
                            objectName: "sessionCurrentOutput"
                            readonly property string currentOutput: screen.playbackOutputDisplayName
                            readonly property bool canChooseOutput: !!screen.state.playback_control.available
                                && !!screen.state.playback_control.outputs_supported
                            visible: !!currentOutput || canChooseOutput
                            enabled: canChooseOutput && !!screen.state.playback_control.enabled
                            iconName: "speaker"
                            text: currentOutput || screen.tr("session_output_choose")
                            textAlignment: Text.AlignLeft
                            wrapText: true
                            Accessible.name: currentOutput ? screen.tr("output_device") + ": " + text : text
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            opacity: 1
                            padding: 4
                            implicitHeight: Math.max(44, contentItem.implicitHeight + topPadding + bottomPadding)
                            background: Item {}
                            onCurrentTrackClicked: outputPanelLoader.openFrom(outputShortcut, false)
                        }
                        SessionPlaybackShortcut {
                            id: volumeShortcut
                            objectName: "sessionCurrentVolume"
                            readonly property var observation: screen.state.playback_control.volume || ({})
                            readonly property var pendingPercent: screen.state.playback_control.pending_volume_percent
                            readonly property var percent: typeof pendingPercent === "number" ? pendingPercent
                                : typeof observation.percent === "number" ? observation.percent
                                : screen.playbackVolumeDisplay
                            readonly property bool known: typeof percent === "number"
                            visible: !!screen.state.playback_control.available && !!screen.state.playback_control.volume_supported
                            enabled: !!screen.state.playback_control.enabled
                            iconName: !known ? "" : percent === 0 ? "voice_muted" : "voice"
                            text: known ? percent + "%" : "–"
                            font.features: ({ "tnum": 1 })
                            textAlignment: Text.AlignRight
                            Layout.preferredWidth: known ? Math.ceil(volumeLabelWidth.advanceWidth) + 44 : implicitWidth
                            Accessible.name: screen.tr("volume") + (known ? " " + text : "")
                            padding: 4
                            implicitHeight: 44
                            background: Item {}
                            onCurrentTrackClicked: volumePanelLoader.openFrom(volumeShortcut)
                            TextMetrics { id: volumeLabelWidth; font: volumeShortcut.font; text: "100%" }
                        }
                        // Required linked source stays with its playback data, not a separate Flow row.
                        SessionAttribution {
                            id: playbackSources
                            objectName: "sessionPlaybackAttribution"
                            requiresSpotify: !!screen.state.playback.requires_spotify_attribution
                            spotifyURL: screen.state.playback.source_url || ""
                            visible: requiresSpotify && ready
                            Layout.preferredWidth: 90
                        }
                    }
                }
            }
            GlassCard {
                id: waitingCard
                objectName: "sessionWaitingCard"
                readonly property bool confirmedIdle: screen.state.loaded && !screen.state.error
                    && !screen.backend.demoMode && !!screen.state.current_moment_idle
                    && !screen.state.moments.some(function(moment) { return moment.current })
                    && playbackSources.ready
                readonly property bool compactIdle: confirmedIdle && screen.state.playback.state === "playing"
                readonly property bool playbackPaused: !screen.state.error && playbackSources.ready
                    && screen.state.playback.state === "paused"
                readonly property bool compactPause: screen.compact && playbackPaused
                readonly property int badgeSize: compactPause ? 48 : 64
                readonly property bool idleMoments: confirmedIdle && screen.momentsMenuAvailable
                    && !screen.state.playback.item_id
                readonly property bool emptyFlow: screen.state.moments.length === 0 && screen.state.retained_flow_count === 0
                readonly property bool showStartHint: (emptyFlow || idleMoments) && screen.state.runtime_state === "active"
                    && screen.state.loaded && !screen.state.error && !screen.state.playback.item_id
                    && !screen.state.profile_confirmation_required && !screen.backend.demoMode
                    && !pendingQuestionCard.visible && !screen.state.current_reply.text
                visible: !screen.historical && screen.state.session_id.length > 0
                    && (emptyFlow || compactIdle || (confirmedIdle && playbackPaused) || idleMoments)
                Layout.fillWidth: !compactIdle
                Layout.alignment: Qt.AlignLeft
                padding: compactPause ? 12 : compactIdle ? 14 : 22
                RowLayout {
                    Layout.fillWidth: true; spacing: waitingCard.compactPause ? 12 : 18
                    CurrentDJAvatar {
                        id: waitingAvatar
                        objectName: "sessionWaitingAvatar"
                        mood: screen.state.mood || ""
                        visible: !waitingCard.playbackPaused || screen.momentsMenuAvailable || reactionScopeAvailable
                        momentsAvailable: screen.momentsMenuAvailable
                        Accessible.ignored: !momentsAvailable && !reactionAvailable && !waitingCard.compactIdle
                        Layout.preferredWidth: waitingCard.badgeSize
                        Layout.preferredHeight: waitingCard.badgeSize
                        Accessible.role: momentsAvailable || reactionAvailable ? Accessible.Button : Accessible.StaticText
                        Accessible.name: momentsAvailable ? momentsLabel : screen.tr("session_listening")
                    }
                    Rectangle {
                        objectName: "sessionWaitingPauseBadge"
                        visible: waitingCard.playbackPaused
                        Layout.alignment: Qt.AlignTop
                        Layout.preferredWidth: waitingCard.badgeSize
                        Layout.preferredHeight: waitingCard.badgeSize
                        radius: width / 2
                        color: "#99000000"
                        Accessible.ignored: true
                        FeatureIcon {
                            anchors.centerIn: parent
                            width: waitingCard.compactPause ? 24 : 30
                            height: width
                            iconName: "pause"
                            iconColor: BrandTheme.colors.muted
                        }
                    }
                    ColumnLayout {
                        visible: !waitingCard.compactIdle
                        Layout.fillWidth: true
                        Text {
                            objectName: "sessionWaitingTitle"
                            text: screen.tr(waitingCard.showStartHint ? "session_start_here"
                                : waitingCard.playbackPaused ? "session_playback_paused"
                                : screen.state.runtime_state === "opening" ? "session_starting"
                                : screen.state.runtime_state === "ending" ? "session_ending" : "session_listening")
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text; font.pixelSize: screen.compact ? 24 : 30
                            font.bold: true; wrapMode: Text.WordWrap; Layout.fillWidth: true
                        }
                        Text {
                            objectName: "sessionWaitingStartHint"
                            visible: waitingCard.showStartHint
                            text: visible ? screen.tr(screen.state.composer_available
                                ? "session_start_here_ask" : "session_start_here_music") : ""
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted; font.pixelSize: 22
                            wrapMode: Text.WordWrap; Layout.fillWidth: true
                        }
                        Text {
                            objectName: "sessionWaitingPausedDetail"
                            visible: waitingCard.playbackPaused
                            text: screen.tr("session_playback_paused_detail")
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted; font.pixelSize: waitingCard.compactPause ? 18 : 22
                            wrapMode: Text.WordWrap; Layout.fillWidth: true
                        }
                    }
                }
                Text {
                    visible: screen.backend.demoMode
                    text: screen.tr("session_demo_body"); textFormat: Text.PlainText
                    color: BrandTheme.colors.muted; font.pixelSize: 22
                    wrapMode: Text.WordWrap; Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: waitingCard.emptyFlow && !waitingCard.compactIdle && !screen.state.owner_read_only
                    Item { Layout.fillWidth: true }
                    GlassButton {
                        objectName: "sessionExpandedEnd"
                        iconName: "end"; Accessible.name: screen.tr("session_end")
                        enabled: !screen.owner.lifecycleBusy && screen.state.runtime_state !== "ending"
                        onClicked: endConfirmationLoader.openForCurrentSession()
                    }
                }
            }
            GlassCard {
                objectName: "sessionContentDeleteNotice"
                visible: !!screen.contentDeletion.status_available
                Layout.fillWidth: true
                Text {
                    objectName: "sessionContentDeleteNoticeText"
                    text: contentDeletePanel.statusText()
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.warning
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "sessionContentDeleteStatus"
                    iconName: "refresh"
                    text: screen.tr("session_delete_status_action")
                    busy: screen.contentDeletion.status === "loading"
                    enabled: !screen.owner.busy && !screen.owner.questionBusy && !screen.contentDeletion.status_blocked
                    onClicked: { if (screen.owner.checkContentDeleteStatus()) contentDeletePanel.open() }
                }
            }
            Repeater {
                id: liveMomentRows
                objectName: "sessionLiveMomentRows"
                model: screen.routeOpen && !screen.historical ? screen.state.moments.filter(function(moment) {
                    if (moment.current) return true
                    if (moment.flow_bulletin) return false
                    return !moment.session_opening || !screen.projectedFlow.some(row =>
                        row.retained_opening && row.contribution.moment_id === moment.moment_id)
                }) : []
                LiveMomentCard {}
            }
            RowLayout {
                visible: !screen.historical && screen.backend.demoMode && !!screen.state.playback.item_id
                Layout.alignment: Qt.AlignHCenter
                GlassButton {
                    objectName: "sessionDemoFavorite"
                    iconName: screen.backend.currentTrackFavorite ? "heart_filled" : "heart"
                    Accessible.name: screen.tr(screen.backend.currentTrackFavorite ? "session_favorite_remove" : "session_favorite_add")
                    enabled: screen.backend.favoriteAvailable
                    onClicked: {
                        if (screen.backend.currentTrackFavorite) screen.backend.removeCurrentTrackFavorite()
                        else screen.backend.saveCurrentTrack()
                    }
                }
                GlassButton {
                    iconName: "previous"; Accessible.name: screen.tr("previous")
                    onClicked: screen.backend.previous()
                }
                GlassButton {
                    iconName: screen.backend.playing ? "pause" : "play"
                    Accessible.name: screen.tr(screen.backend.playing ? "pause" : "play")
                    onClicked: screen.backend.togglePlay()
                }
                GlassButton {
                    iconName: "next"; Accessible.name: screen.tr("next")
                    onClicked: screen.backend.next()
                }
            }
            GlassCard {
                id: pendingQuestionCard
                objectName: "sessionPendingQuestion"
                readonly property string pendingText: (screen.state.submitted_question_target || {}).kind === "retained"
                    ? "" : screen.state.pending_question.text || ""
                readonly property string unresolvedText: (screen.state.unconfirmed_question || {}).text || ""
                visible: !screen.historical && !!(pendingText || unresolvedText)
                Layout.fillWidth: true
                Layout.maximumWidth: parent.width * 0.85
                Layout.alignment: Qt.AlignRight
                Text { text: screen.tr("session_you"); textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 18; Layout.fillWidth: true }
                Text { objectName: "sessionPendingQuestionText"; text: pendingQuestionCard.pendingText || pendingQuestionCard.unresolvedText; textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: 22; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                Text {
                    objectName: "sessionQuestionInlineStatus"
                    visible: screen.inlineQuestionRecovery && !!screen.state.question_status
                    text: screen.tr("session_question_" + (screen.state.question_status || "uncertain"))
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 16
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                QuestionRecoveryButton { inlineForQuestion: true }
                RowLayout {
                    visible: !!pendingQuestionCard.pendingText
                    Layout.fillWidth: true
                    spacing: 8
                    FeatureIcon {
                        iconName: "chat"
                        iconColor: BrandTheme.colors.muted
                        Layout.preferredWidth: 22
                        Layout.preferredHeight: 22
                    }
                    Text {
                        objectName: "sessionPendingQuestionStatus"
                        text: screen.tr("session_question_awaiting_reply")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 16
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }
            ColumnLayout {
                id: currentReplyCard
                objectName: "sessionCurrentReply"
                visible: !screen.historical && !!screen.state.current_reply.text
                Layout.fillWidth: true
                spacing: 12
                readonly property var playbackOffer: screen.replyPlaybackOffer
                readonly property var playbackChoices: playbackOffer.entry_id === screen.state.current_reply.reply_id
                    ? playbackOffer.choices || [] : []
                GlassCard {
                    id: currentQuestionCard
                    objectName: "sessionCurrentQuestion"
                    visible: !!screen.state.current_reply.question_text
                    Layout.fillWidth: true
                    Layout.maximumWidth: currentReplyCard.width * 0.85
                    Layout.alignment: Qt.AlignRight
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: screen.tr("session_you"); textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 18; Layout.fillWidth: true }
                        CurrentConversationDraftButton {
                            id: currentQuestionDraft
                            objectName: "sessionCurrentQuestionUseAsDraft"
                            question: true
                        }
                    }
                    Text { objectName: "sessionCurrentQuestionText"; text: screen.state.current_reply.question_text || ""; textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: 22; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                    CurrentConversationMenu { card: currentQuestionCard; draftAction: currentQuestionDraft }
                }
                GlassCard {
                    id: currentAnswerCard
                    Layout.fillWidth: true
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: screen.tr("session_current_response"); textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 18; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                        CurrentConversationDraftButton {
                            id: currentReplyDraft
                            objectName: "sessionCurrentReplyUseAsDraft"
                            question: false
                        }
                        GlassButton {
                            id: currentReplyFeedback
                            objectName: "sessionCurrentReplyFeedback"
                            visible: screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive
                                && !!screen.state.current_reply_actions_available && currentReplySources.ready
                            iconName: "chat"
                            tertiary: true
                            padding: 0
                            Layout.preferredWidth: 44
                            Layout.preferredHeight: 44
                            Accessible.name: screen.tr("ask_dj_feedback_title")
                            ToolTip.text: Accessible.name
                            ToolTip.visible: hovered
                            onClicked: {
                                var reply = screen.state.current_reply
                                if (screen.owner.beginCurrentReplyFeedback(reply.session_id, reply.reply_id) && screen.replyFeedbackAnswer)
                                    replyFeedbackLoader.open()
                            }
                        }
                    }
                    RowLayout {
                        visible: currentReplySources.ready
                        Layout.fillWidth: true
                        spacing: 7
                        GeneratedAnswerIcon {
                            objectName: "sessionCurrentReplyGeneratedTextIcon"
                            visible: screen.state.current_reply.show_generated_text === true
                            label: screen.tr("ask_dj_generated_text")
                        }
                        SessionCopyableText {
                            id: currentReplyBody
                            objectName: "sessionCurrentReplyText"
                            copyHost: screen
                            copyMenu: sessionCopyMenu
                            copyAllowed: visible && screen.liveViewOpen && !screen.showForecast
                                && !screen.vibeScapeActive && !!screen.state.current_reply_actions_available
                            copyScope: screen.composerContext + "|" + (screen.state.current_reply.reply_id || "")
                            useCardMenu: true
                            onCardMenuRequested: position => currentAnswerMenu.openContext(currentReplyBody, position)
                            text: screen.state.current_reply.text || ""
                            font.pixelSize: 22
                            Layout.minimumWidth: 0
                        }
                    }
                    CurrentConversationMenu {
                        id: currentAnswerMenu
                        card: currentAnswerCard
                        draftAction: currentReplyDraft
                        feedbackAction: currentReplyFeedback
                        body: currentReplyBody
                    }
                    SessionAttribution { id: currentReplySources; sources: screen.state.current_reply.display_sources || []; requiresSpotify: screen.state.current_reply.requires_spotify_attribution || false; spotifyURL: screen.state.current_reply.spotify_source_url || ""; Layout.fillWidth: true }
                    Text {
                        objectName: "sessionCurrentReplyQueueNotice"
                        visible: currentReplySources.ready && !!noticeKey
                        readonly property string noticeKey: (screen.state.current_reply.queue_notice || {}).key || ""
                        text: noticeKey ? screen.tr(noticeKey) : ""
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 18
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionCurrentReplyQueue"
                        visible: currentReplySources.ready && currentReplyQueueSource.ready
                            && currentReplyCard.playbackOffer.show_queue_heading === true && currentReplyCard.playbackChoices.length > 0
                        text: screen.tr("session_forecast_reply_queue")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 18
                        Layout.fillWidth: true
                    }
                    SessionAttribution {
                        id: currentReplyQueueSource
                        visible: !!currentReplyCard.playbackOffer.queue_source_url && currentReplyCard.playbackChoices.length > 0
                        requiresSpotify: visible
                        spotifyURL: currentReplyCard.playbackOffer.queue_source_url || ""
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionCurrentReplyChooseOutput"
                        visible: currentReplySources.ready && currentReplyCard.playbackOffer.output === true
                            && currentReplyCard.playbackChoices.length > 0
                        text: screen.tr("session_output_choose")
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: BrandTheme.colors.muted
                        font.pixelSize: 18
                        Layout.fillWidth: true
                    }
                    Repeater {
                        id: currentReplyChoices
                        model: currentReplySources.ready && currentReplyQueueSource.ready ? currentReplyCard.playbackChoices : []
                        GlassButton {
                            required property var modelData
                            objectName: "sessionCurrentReplyPlayChoice"
                            Layout.fillWidth: true
                            iconName: currentReplyCard.playbackOffer.output ? "speaker" : "play"
                            text: modelData.subtitle ? modelData.title + "\n" + modelData.subtitle : modelData.title
                            wrapText: true
                            tertiary: true
                            Accessible.name: screen.tr("play_now") + " · " + text
                            busy: currentReplyCard.playbackOffer.sending === modelData.id
                            enabled: !screen.owner.busy && !screen.owner.questionBusy
                                && !currentReplyCard.playbackOffer.sending
                            opacity: enabled || busy ? 1 : 0.4
                            onClicked: screen.chooseReplyPlayback(screen.state.current_reply.reply_id, modelData.id)
                        }
                    }
                }
            }
            Repeater {
                id: conversationRows
                objectName: "sessionConversationRows"
                onItemAdded: retainedCoverVisibility.start()
                onItemRemoved: retainedCoverVisibility.start()
                model: flowSlots
                Loader {
                    id: flowRow
                    required property int index
                    readonly property var contribution: modelData ? modelData.contribution : ({})
                    readonly property string entryId: contribution.entry_id || ""
                    readonly property string momentId: contribution.moment_id || ""
                    readonly property string metricKey: screen.limitFlowCards ? JSON.stringify([
                        entryId || momentId, !!entryId, contribution.revision || "",
                        screen.backend.language, Math.round(width)
                    ]) : ""
                    property real measuredHeight: 0
                    readonly property real slotHeight: measuredHeight > 0 ? measuredHeight : 224
                    readonly property bool nearViewport: screen.limitFlowCards && (index === 0 || y > 0)
                        && y + slotHeight >= historyScroll.flowViewportTop - historyScroll.height / 4
                        && y <= historyScroll.flowViewportTop + historyScroll.height * 1.25
                    // Keep cards reached during a flick nearby for a possible reversal.
                    readonly property bool withinReleaseWindow: screen.limitFlowCards
                        && y + slotHeight >= historyScroll.flowViewportTop - historyScroll.height
                        && y <= historyScroll.flowViewportTop + historyScroll.height * 2
                    property bool keepNearby: false
                    onNearViewportChanged: {
                        if (nearViewport && historyScroll.contentItem.moving) keepNearby = true
                    }
                    onWithinReleaseWindowChanged: if (!withinReleaseWindow) keepNearby = false
                    readonly property bool navigationTarget: !!(screen.flowReturn && screen.flowReturn.id
                        && (screen.flowReturn.id === entryId || screen.flowReturn.id === momentId))
                        || (momentId && !entryId && screen.flowReturnMomentFallback === momentId)
                        || (entryId && (screen.pendingReplyId === entryId
                            || screen.submittedQuestionAnchor === "retained:" + entryId))
                    readonly property bool returningExpanded: {
                        const saved = screen.flowImpressionsBeforeForecast
                        return !!saved && saved.context === screen.composerContext
                            && !!saved.rows[entryId ? "entry:" + entryId : "moment:" + momentId]
                    }
                    // Releasing the last pin can destroy the card and change focus.
                    // Defer only release so that focusing an onscreen card pins it immediately.
                    property bool keepInteraction: false
                    function holdInteraction() {
                        if (activeFocus || (item && item.impressionExpanded === true))
                            keepInteraction = true
                        else if (keepInteraction)
                            Qt.callLater(releaseInteraction)
                    }
                    function releaseInteraction() {
                        if (flowRow && !activeFocus && (!item || item.impressionExpanded !== true))
                            keepInteraction = false
                    }
                    onActiveFocusChanged: if (screen.limitFlowCards) holdInteraction()
                    active: !screen.lowMemoryProfile || (screen.limitFlowCards
                        ? navigationTarget || returningExpanded || keepInteraction
                            || (index < flowSlots.admittedCards && (nearViewport || keepNearby))
                        : index < flowSlots.admittedCards)
                    Layout.preferredHeight: screen.limitFlowCards ? slotHeight : -1
                    // Snapshot once. Index shifts must not rebind a surviving card.
                    property var modelData
                    Component.onCompleted: modelData = screen.displayedFlow[index]
                    Layout.fillWidth: true
                    sourceComponent: !modelData ? null : modelData.bulletin ? bulletin : retained
                    function measureCard() {
                        if (!flowRow || !flowSlots || !screen.limitFlowCards || !item || width <= 0 || item.implicitHeight <= 0) return
                        const nextHeight = item.implicitHeight
                        const flick = historyScroll.contentItem
                        if (nextHeight !== slotHeight && flick && !flick.atYBeginning && !flick.moving
                                && !screen.flowReturn && y + Math.max(slotHeight, nextHeight) < historyScroll.flowViewportTop) {
                            flowSlots.pendingHeightShift += nextHeight - slotHeight
                            Qt.callLater(flowSlots.settleHeightShift)
                        }
                        measuredHeight = nextHeight
                        if (!entryId && !momentId) return
                        const heights = flowSlots.measuredHeights
                        if (!(metricKey in heights)) {
                            const keys = Object.keys(heights)
                            if (keys.length >= 256) delete heights[keys[0]]
                        }
                        heights[metricKey] = measuredHeight
                    }
                    function restoreMetric() {
                        if (!flowRow || !flowSlots) return
                        measuredHeight = flowSlots.measuredHeights[metricKey] || 0
                        measureCard()
                    }
                    onMetricKeyChanged: if (metricKey.length) Qt.callLater(restoreMetric)
                    onLoaded: {
                        if (returningExpanded) keepInteraction = true
                        screen.restoreFlowImpressionExpansion(item)
                        if (screen.lowMemoryProfile) holdInteraction()
                        if (screen.limitFlowCards) {
                            Qt.callLater(measureCard)
                            retainedCoverVisibility.start()
                        }
                    }
                    Connections {
                        target: screen.limitFlowCards ? flowRow.item : null
                        function onImplicitHeightChanged() { Qt.callLater(flowRow.measureCard) }
                        function onImpressionExpandedChanged() { flowRow.holdInteraction() }
                    }
                    Component {
                        id: bulletin
                        LiveMomentCard { modelData: flowRow.modelData.contribution }
                    }
                    Component {
                        id: retained
                        PhotoRetainedEntry {
                            objectName: "sessionConversationCard"
                            sourceView: "flow"
                            readonly property var modelData: flowRow.modelData.contribution
                            readonly property var playbackOffer: screen.replyPlaybackEntryId === modelData.entry_id
                                ? screen.replyPlaybackOffer : null
                            entry: modelData; translate: screen.tr; dateText: screen.displayDate(modelData.occurred_at)
                            confirmationMood: screen.state.mood || ""
                            selectionAvailable: !modelData.inline_history_only && screen.state.composer_available
                            musicOriginDiscoveryAvailable: !modelData.inline_history_only && screen.state.composer_available
                            onDiscoverOriginal: (sessionId, entryId) => screen.discoverMusicOrigin(sessionId, entryId, "flow")
                            selectionBusy: screen.replyActionsBusy
                            explorationAvailable: !modelData.inline_history_only && screen.state.contribution_exploration
                            feedbackAvailable: !modelData.inline_history_only && screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive
                                && screen.state.retained_conversation_actions_available
                            draftAvailable: feedbackAvailable && screen.state.composer_available
                            draftEnabled: screen.conversationDraftEnabled
                            playbackChoices: screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive
                                && playbackOffer ? playbackOffer.choices : []
                            playbackChoiceEnabled: !selectionBusy
                            playbackChoiceSending: playbackOffer ? playbackOffer.sending || "" : ""
                            playbackChoiceIsOutput: !!playbackOffer && playbackOffer.output === true
                            playbackQueueSourceUrl: playbackOffer
                                ? playbackOffer.queue_source_url || "" : ""
                            onPlaybackChoiceRequested: (entryId, actionId) => screen.chooseReplyPlayback(entryId, actionId)
                            onDraftRequested: (sessionId, entryId, turnId, displayedText) => {
                                if (draftAvailable && draftEnabled)
                                    screen.openConversationDraft(screen.owner.retainedConversationDraft(
                                        sessionId, entryId, turnId, displayedText))
                            }
                            onFeedbackRequested: (sessionId, entryId) => {
                                if (screen.owner.beginReplyFeedback(sessionId, entryId) && screen.replyFeedbackAnswer)
                                    replyFeedbackLoader.open()
                            }
                            deletionAvailable: !modelData.inline_history_only && screen.liveViewOpen && screen.canDeleteUnrelatedContent
                                && !screen.showForecast && !screen.vibeScapeActive && !screen.connectionOffline
                                && modelData.session_id === screen.state.session_id && !!modelData.entry_id
                            flowDeletionScope: screen.composerContext + "|" + modelData.entry_id
                            flowSurface: screen
                            onDeleteEntry: (sessionId, entryId) => screen.deleteContent("entry", sessionId, entryId,
                                modelData.kind === "dj_moment")
                            onAskAbout: (sessionId, entryId) => { if (screen.owner.selectFlowEntry(sessionId, entryId)) composerLoader.open() }
                            onTellMore: (sessionId, entryId) => {
                                screen.followQuestionReply = true
                                if (!screen.owner.exploreFlowEntry(sessionId, entryId)) screen.followQuestionReply = false
                            }
                        }
                    }
                }
            }
            Text {
                objectName: "sessionFlowEmpty"
                visible: screen.liveViewOpen && !screen.showForecast && screen.state.flow_confirmed_empty
                    && !pendingQuestionCard.visible && !screen.state.current_reply.text
                    && screen.projectedFlow.length === 0
                text: screen.tr("session_flow_empty")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: screen.compact ? 18 : 21
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            SessionTimingCard {
                objectName: "sessionFlowStartMetadata"
                startedAt: !screen.historical && screen.state.runtime_state === "active"
                    ? (screen.state.started_at || "") : ""
            }
            Text {
                objectName: "sessionFlowReaderLoading"
                visible: screen.flowReaderVisible && screen.state.flow_reader_enabled && screen.state.flow_reader_busy
                text: screen.tr("loading")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                Layout.fillWidth: true
            }
            Text {
                objectName: "sessionArchiveWindowReset"
                visible: screen.historical && !screen.state.timeline.session && screen.state.archive_window_reset
                text: screen.tr("session_archive_reset"); textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 18; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            Repeater {
                id: archiveRows
                objectName: "sessionArchiveRows"
                model: archiveSlots
                ArchiveSessionRow {
                    required property int index
                    modelData: ({})
                    Component.onCompleted: modelData = archiveSlots.displayed[index]
                    onSessionRequested: sessionId => screen.openArchiveSession(sessionId)
                }
            }
            Text {
                objectName: "sessionArchiveEmpty"
                visible: screen.archiveEmpty && screen.archiveHasOtherWindows
                text: screen.tr("session_archive_window_empty")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 22
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            Text {
                objectName: "sessionHistoryAccessLabel"
                visible: screen.historical && !!screen.state.timeline.session
                text: {
                    const hasActions = screen.state.archive_delete.available || screen.canDeleteUnrelatedContent
                        || screen.contentDeletion.status_available
                    const title = hasActions ? (screen.currentHistory ? "session_title" : "session_saved_title")
                        : "session_history_view_readonly"
                    return screen.tr(title)
                        + (screen.currentHistory ? screen.savedDurationSuffix(screen.state.timeline.session) : "")
                }
                color: BrandTheme.colors.muted; font.pixelSize: 20
            }
            SavedInterruptionNote {
                visible: screen.historical && screen.currentHistory && !!screen.state.timeline.session
                    && screen.state.timeline.session.lifecycle_status === "INTERRUPTED"
            }
            RowLayout {
                id: savedHeader
                readonly property var timing: {
                    screen.backend.translationVersion
                    return visible ? screen.owner.archiveTiming(screen.state.timeline.session) : ({})
                }
                visible: screen.historical && !screen.currentHistory && !!screen.state.timeline.session
                Layout.fillWidth: true
                spacing: 12
                SavedMoodMark {
                    objectName: "sessionSavedMoodMark"
                    metrics: screen.state.saved_summary || []
                    Layout.alignment: Qt.AlignTop
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        objectName: "sessionSavedTimingTitle"
                        visible: !!savedHeader.timing.title
                        text: savedHeader.timing.title || ""
                        color: BrandTheme.colors.text
                        font.bold: true
                        font.pixelSize: 22
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionSavedStartTime"
                        visible: !!savedHeader.timing.start
                        text: screen.tr("session_archive_start_label").replace("%1", savedHeader.timing.start || "")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 18
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionSavedEndTime"
                        visible: !!savedHeader.timing.end
                        text: screen.tr("session_archive_end_label").replace("%1", savedHeader.timing.end || "")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 18
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    SavedInterruptionNote { objectName: "sessionSavedInterruptedStatus" }
                    Repeater {
                        objectName: "sessionSavedSummary"
                        model: screen.visible && screen.historical ? (screen.state.saved_summary || []) : []
                        SessionSummaryMetric { objectName: "sessionSavedSummaryMetric" }
                    }
                }
            }
            GlassButton {
                visible: screen.historical && !!screen.state.timeline.session
                text: screen.tr("session_history_first"); enabled: !screen.owner.busy
                onClicked: screen.owner.firstEntries()
            }
            Text {
                objectName: "sessionDeleteUncertain"
                visible: screen.historical && !!screen.state.archive_delete && screen.state.archive_delete.blocked
                text: screen.tr("session_delete_uncertain"); textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 20; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            GlassButton {
                objectName: "sessionDeleteStatus"
                visible: screen.historical && !!screen.state.archive_delete && screen.state.archive_delete.status_available
                text: screen.tr("session_delete_status_action"); enabled: !screen.owner.busy; Layout.fillWidth: true
                onClicked: { if (screen.owner.checkHistoryDeleteStatus()) archiveDeleteLoader.open() }
            }
            GlassButton {
                objectName: "sessionDeleteRecovery"
                visible: screen.historical && !!screen.state.archive_delete && (screen.state.archive_delete.blocked || screen.state.archive_delete.status === "deleted")
                text: screen.tr("refresh"); enabled: !screen.owner.busy
                onClicked: screen.owner.recoverHistoryDelete()
            }
            Text {
                objectName: "sessionTimelineEmpty"
                readonly property var timeline: screen.state.timeline
                visible: screen.historical && !!screen.state.timeline.session && !!screen.state.timeline.revision
                    && !screen.owner.busy && !screen.historyReadPending && !screen.state.error
                    && screen.visibleTimelineEntries.length === 0
                text: screen.tr(timeline.window === "tail" && timeline.scan_complete === true
                    && !timeline.next_cursor && (timeline.entries || []).length === 0
                    ? (screen.currentHistory && (timeline.session || {}).lifecycle_status === "ACTIVE"
                        ? "session_flow_empty" : "session_timeline_empty_saved")
                    : "session_timeline_empty")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: screen.compact ? 18 : 21
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            Repeater {
                id: historyRows
                objectName: "sessionHistoryRows"
                onItemAdded: retainedCoverVisibility.start()
                onItemRemoved: retainedCoverVisibility.start()
                model: timelineSlots
                PhotoRetainedEntry {
                    sourceView: "timeline"
                    required property int index
                    // A retained card keeps its entry when an adjacent row moves.
                    property var modelData: ({})
                    Component.onCompleted: modelData = timelineSlots.displayed[index]
                    entry: modelData; translate: screen.tr; dateText: screen.displayDate(modelData.occurred_at)
                    selected: !sourceWithdrawn && attributionReady && modelData.entry_id === screen.state.timeline.selected_entry_id
                        && modelData.session_id === (screen.state.timeline.session || {}).session_id
                    Accessible.selected: selected
                    selectionAvailable: screen.state.composer_available || (screen.state.standalone_saved_composer
                        && screen.backend.canAskAboutSavedEntry(modelData.session_id, modelData.entry_id))
                    musicOriginDiscoveryAvailable: screen.state.composer_available || screen.state.standalone_exploration
                    onDiscoverOriginal: (sessionId, entryId) => {
                        if (screen.state.standalone_exploration) {
                            if (screen.backend.exploreSavedAskDjEntry(sessionId, entryId, true)) screen.navigate("askdj")
                        } else screen.discoverMusicOrigin(sessionId, entryId, "timeline")
                    }
                    selectionBusy: screen.savedReplyActionsBusy
                    explorationAvailable: screen.historyViewOpen
                        && (screen.state.contribution_exploration || screen.state.standalone_exploration)
                    deletionAvailable: screen.canDeleteUnrelatedContent
                    onDeleteEntry: (sessionId, entryId) => screen.deleteContent("entry", sessionId, entryId)
                    onAskAbout: (sessionId, entryId) => screen.askAboutHistoryEntry(sessionId, entryId)
                    onTellMore: (sessionId, entryId) => {
                        if (!screen.historyViewOpen) return
                        if (screen.state.standalone_exploration) {
                            if (screen.backend.exploreSavedAskDjEntry(sessionId, entryId)) screen.navigate("askdj")
                            return
                        }
                        screen.followQuestionReply = true
                        if (screen.owner.exploreSavedEntry(sessionId, entryId)) screen.navigate("session")
                        else screen.followQuestionReply = false
                    }
                }
            }
            SessionTimingCard {
                objectName: "sessionSavedStartMetadata"
                readonly property var header: screen.state.timeline.session || ({})
                startedAt: screen.historical && header.session_id && typeof header.started_at === "string"
                    ? header.started_at : ""
            }
            GlassButton {
                id: recentTimelineMore
                objectName: "sessionSavedRecentMore"
                visible: screen.historyViewOpen && !screen.currentHistory && screen.backend.paired
                    && !screen.backend.demoMode && screen.state.timeline.window === "tail"
                    && screen.state.timeline.scan_complete === false && !screen.state.timeline._saved_recent_limit
                text: screen.tr("session_more")
                enabled: !screen.owner.busy && !screen.owner.refreshing
                onClicked: screen.owner.extendSavedRecentEntries(screen.readingAnchor(), screen.readingOffset)
            }
            GlassButton {
                id: timelineExtend
                objectName: "sessionHistoryExtend"
                visible: screen.historical && !!screen.state.timeline.session && screen.state.timeline._page_cursor === "" && !!screen.state.timeline.next_cursor && (screen.state.timeline._prefix_pages || 1) < 5
                text: screen.tr("session_more"); enabled: !screen.owner.busy
                onClicked: screen.owner.extendEntries(screen.readingAnchor(), screen.readingOffset)
            }
            Text {
                objectName: "sessionHistoryWindowLimit"
                visible: screen.historical && !!screen.state.timeline.next_cursor && (screen.state.timeline._prefix_pages || 0) >= 5
                text: screen.tr("session_history_window_limit"); textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 18; wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            Flow {
                visible: screen.historical && !!screen.state.timeline.session
                Layout.fillWidth: true; spacing: 10
                GlassButton { objectName: "sessionHistoryPrevious"; text: screen.tr("session_history_previous"); visible: screen.state.has_previous_entries; enabled: !screen.owner.busy; onClicked: screen.owner.previousEntries(screen.readingAnchor()) }
                GlassButton { objectName: "sessionHistoryNext"; text: screen.tr("session_history_next"); visible: !!screen.state.timeline.next_cursor; enabled: !screen.owner.busy; onClicked: screen.owner.nextEntries(screen.readingAnchor(), screen.readingOffset) }
            }
            Item {
                visible: screen.historical && !screen.currentHistory && !screen.state.timeline.session && screen.state.has_more_sessions
                implicitWidth: archiveMore.implicitWidth
                implicitHeight: archiveMore.implicitHeight
                GlassButton {
                    id: archiveMore
                    objectName: "sessionArchiveMore"
                    anchors.fill: parent
                    enabled: !screen.historyReadOutstanding && !screen.archiveReadActive
                    opacity: screen.archiveMoreLoading ? 0 : enabled ? 1 : 0.4
                    Accessible.ignored: screen.archiveMoreLoading
                    text: screen.tr("session_more")
                    onClicked: screen.loadMoreArchive()
                }
                BrandBusyIndicator {
                    id: archiveMoreSpinner
                    objectName: "sessionArchiveMoreSpinner"
                    anchors.centerIn: parent
                    width: 32
                    height: width
                    visible: screen.archiveMoreLoading
                    running: visible
                    Accessible.name: screen.tr("loading")
                }
            }
            Text { objectName: "sessionArchiveLimit"; visible: screen.historical && !screen.state.timeline.session && screen.state.history_limit_reached; text: screen.tr("session_archive_limit"); textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 18; wrapMode: Text.WordWrap; Layout.fillWidth: true }

            Flow {
                visible: screen.historical && !screen.currentHistory && !screen.state.timeline.session
                Layout.fillWidth: true; spacing: 10
                GlassButton { objectName: "sessionArchiveNewer"; text: screen.tr("session_archive_newer"); visible: screen.state.has_newer_sessions; enabled: !screen.owner.busy && !screen.archiveIntent; onClicked: screen.changeArchiveWindow("newer") }
                GlassButton { objectName: "sessionArchiveOlder"; text: screen.tr("session_archive_older"); visible: screen.state.has_older_sessions; enabled: !screen.owner.busy && !screen.archiveIntent; onClicked: screen.changeArchiveWindow("older") }
                GlassButton { objectName: "sessionArchiveNewest"; text: screen.tr("session_archive_newest"); visible: screen.state.archive_older_window; enabled: !screen.owner.busy && !screen.archiveIntent; onClicked: screen.changeArchiveWindow("newest") }
            }
            BrandBusyIndicator {
                objectName: "sessionHistoryBusy"
                visible: screen.owner.busy && !screen.owner.refreshing
                    && !(screen.historical && pullRefreshSpinner.visible)
                    && !historyInitialLoading.visible && !archiveMoreSpinner.visible
                running: visible
                Layout.alignment: Qt.AlignHCenter
            }
        }
    }
    ColumnLayout {
        objectName: "sessionArchiveEmptyState"
        anchors.centerIn: historyScroll
        width: Math.max(0, Math.min(historyScroll.width - 48, 520))
        visible: screen.archiveEmpty && !screen.archiveHasOtherWindows
        spacing: 14
        FeatureIcon {
            objectName: "sessionArchiveEmptyIcon"
            iconName: "history"
            iconColor: BrandTheme.colors.muted
            Accessible.ignored: true
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredWidth: screen.compact ? 40 : 62
            Layout.preferredHeight: Layout.preferredWidth
        }
        Text {
            objectName: "sessionArchiveEmptyTitle"
            text: screen.tr("session_history_empty")
            textFormat: Text.PlainText
            horizontalAlignment: Text.AlignHCenter
            color: BrandTheme.colors.muted
            font.pixelSize: screen.compact ? 20 : 24
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
    }
    GlassButton {
        id: jumpCurrent
        objectName: "sessionJumpCurrent"
        readonly property real currentHeaderBottom: {
            if (screen.historical)
                return screen.state.timeline.session && historyHeading.visible ? historyHeading.y + historyHeading.height : 0
            for (var i = 0; i < liveMomentRows.count; i++) {
                var card = liveMomentRows.itemAt(i)
                if (card && card.modelData.current && card.visible)
                    return card.y + card.height
            }
            if (waitingCard.visible) return waitingCard.y + waitingCard.height
            if (waitingVinyl.visible) return waitingVinyl.y + waitingVinyl.height
            if (playbackMetadata.visible && playbackSources.ready)
                return playbackMetadata.y + playbackMetadata.height
            return 0
        }
        visible: screen.visible && !screen.showForecast
            && (screen.historical ? !!screen.state.timeline.session : !!screen.state.session_id)
            && currentHeaderBottom > 0 && historyScroll.contentItem.contentY >= currentHeaderBottom
        enabled: !screen.historical || !screen.owner.busy
        anchors.right: historyScroll.right
        anchors.bottom: historyScroll.bottom
        anchors.margins: 8
        anchors.bottomMargin: 8 + (screen.historical ? 0 : historyScroll.dockClearance)
        width: 52
        height: 52
        iconName: "arrow_up"
        Accessible.name: screen.tr(screen.historical ? "session_back_top" : "session_back_current")
        onClicked: {
            if (screen.historical) {
                readingRestore.stop()
                screen.pendingReadingAnchor = ""
                screen.readingOffset = 0
            }
            screen.followQuestionReply = false
            screen.stopSubmittedQuestionFollowing()
            screen.pendingReplyId = ""
            replyRestore.stop()
            currentReplyPosition.stop()
            pendingQuestionPosition.stop()
            screen.clearFlowReturn()
            var flick = historyScroll.contentItem
            flick.cancelFlick()
            historyScroll.insetBounds.rewind()
        }
    }
    GlassSurface {
        id: composerDock
        objectName: "sessionComposerDock"
        highOpacityChrome: true
        z: 2
        visible: !screen.historical && !screen.showForecast && !searchPanel.showing
            && screen.state.composer_available
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom; anchors.bottomMargin: screen.navigationBottomInset + 8
        readonly property real expandedWidth: screen.compact ? parent.width - 40 : Math.min(1000, parent.width - 24) * 0.75
        readonly property bool fitsPlaceholder: !screen.draft.length && !composerLoader.panelVisible
            && !composerLauncher.activeFocus && !screen.state.selection.kind && composerColumn.visibleChildren.length === 1
        width: fitsPlaceholder ? Math.min(expandedWidth, composerRow.implicitWidth + 2 * composerColumn.anchors.margins)
            : expandedWidth
        height: composerColumn.implicitHeight + 16; radius: 30; elevated: true
        readonly property string confirmedMood: screen.state.runtime_state === "active" && screen.state.session_id
            ? MoodTheme.key(screen.state.mood) : "default"
        border.width: moodOutline.visible ? 0 : 1

        // Reuse the Session palette for only the decorative outer stroke. The
        // standalone Ask DJ surface, field, actions and opaque fallback stay neutral.
        Canvas {
            id: moodOutline
            objectName: "sessionComposerMoodOutline"
            anchors.fill: parent
            visible: GlassStyle.enabled && composerDock.confirmedMood !== "default"
            enabled: false
            Accessible.ignored: true
            readonly property color leadingColor: MoodTheme.moodColor(composerDock.confirmedMood, "gradientStart")
            readonly property color midColor: MoodTheme.moodColor(composerDock.confirmedMood, "gradientMid")
            readonly property color trailingColor: MoodTheme.moodColor(composerDock.confirmedMood, "gradientEnd")
            onLeadingColorChanged: requestPaint()
            onMidColorChanged: requestPaint()
            onTrailingColorChanged: requestPaint()
            onAvailableChanged: if (available) requestPaint()
            onVisibleChanged: if (visible) requestPaint()
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                if (!visible || width < 2 || height < 2) return
                const gradient = ctx.createLinearGradient(0, 0, width, 0)
                gradient.addColorStop(0, leadingColor)
                gradient.addColorStop(0.5, midColor)
                gradient.addColorStop(1, trailingColor)
                ctx.beginPath()
                ctx.roundedRect(0.5, 0.5, width - 1, height - 1,
                                Math.min(composerDock.radius - 0.5, (height - 1) / 2),
                                Math.min(composerDock.radius - 0.5, (height - 1) / 2))
                ctx.strokeStyle = gradient
                ctx.lineWidth = 0.75
                ctx.stroke()
            }
        }
        // Acknowledge the transition briefly, independently of the retained question
        // and its recovery state. Like standalone Ask DJ, repeated reads do not replay it.
        Timer {
            id: composerAcknowledgement
            interval: 2500
            property bool observing: false
            readonly property bool accepted: screen.state.question_status === "accepted"
            readonly property string sessionId: screen.state.session_id || ""
            onAcceptedChanged: {
                if (!accepted) stop()
                else if (observing) start()
            }
            onSessionIdChanged: stop()
            Component.onCompleted: observing = true
        }
        ColumnLayout {
            id: composerColumn
            anchors.fill: parent; anchors.margins: 8; spacing: 4
            Text {
                objectName: "sessionComposerStatus"
                visible: !screen.inlineQuestionRecovery && screen.state.question_status.length > 0
                    && (!composerAcknowledgement.accepted || composerAcknowledgement.running)
                    && (screen.state.question_status !== "sending" || !pendingQuestionCard.visible)
                text: screen.tr("session_question_" + (screen.state.question_status || "sending"))
                Layout.fillWidth: true; Layout.leftMargin: 16
                color: BrandTheme.colors.muted; font.pixelSize: 16; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            Text {
                objectName: "sessionDeleteBlockedReason"
                visible: screen.contentDeletion.flow_request_blocks_deletion
                    && !!(screen.state.question_delete_target || {}).request_id
                text: visible ? screen.tr("session_content_delete_blocked_request") : ""
                Layout.fillWidth: true; Layout.leftMargin: 16
                color: BrandTheme.colors.muted; font.pixelSize: 16; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            QuestionRecoveryButton { inlineForQuestion: false }
            GlassButton {
                objectName: "sessionDeleteUnconfirmedQuestion"
                readonly property var target: screen.state.question_delete_target || ({})
                visible: screen.liveViewOpen && !screen.showForecast && !screen.vibeScapeActive
                    && !!screen.contentDeletion.available && !!target.request_id
                enabled: !screen.owner.busy && !screen.owner.questionBusy
                text: screen.tr("session_content_delete_action")
                iconName: "trash"
                tint: BrandTheme.colors.danger
                tertiary: true
                Layout.fillWidth: true
                onClicked: screen.deleteContent("request", target.session_id, target.request_id)
            }
            RowLayout {
                id: composerRow
                Layout.fillWidth: true; spacing: 8
                GlassButton {
                    id: composerLauncher
                    objectName: "openSessionComposer"
                    Accessible.name: screen.tr("session_question_placeholder")
                    Layout.fillWidth: true; enabled: !screen.owner.busy
                    onClicked: composerLoader.open()
                    contentItem: Text { text: screen.draft || screen.tr("session_question_placeholder"); textFormat: Text.PlainText; elide: Text.ElideRight; color: BrandTheme.colors.muted; font.pixelSize: 21; verticalAlignment: Text.AlignVCenter }
                }
                GlassButton {
                    iconName: "send"; Accessible.name: screen.tr("session_send"); primary: true
                    enabled: !screen.owner.busy && !screen.owner.questionBusy && screen.draft.trim().length > 0
                    onClicked: screen.submitQuestion()
                }
            }
        }
    }
    // A headphone-only Session Pulse, matching the Apple list. The only
    // authoritative color source is the closed session's admitted aggregate.
    component ArchiveMoodMark: Item {
        id: archiveMood
        required property var metrics
        readonly property string moodValue: {
            const mood = metrics.find(metric => metric.label === "session_summary_mood"
                && metric.coverage === "complete")
            return mood && typeof mood.value === "string" ? mood.value : ""
        }
        readonly property string moodKey: MoodTheme.key(moodValue)
        implicitWidth: screen.compact ? 42 : 52
        implicitHeight: implicitWidth
        Layout.alignment: Qt.AlignVCenter
        Accessible.role: Accessible.Graphic
        Accessible.name: screen.tr(moodValue === "mixed" ? "session_summary_mixed"
            : moodKey === "default" ? "session_summary_unknown" : "mood_" + moodKey)

        Shape {
            objectName: "savedMoodIcon"
            width: 100; height: 100
            scale: archiveMood.width / width
            transformOrigin: Item.TopLeft
            ShapePath {
                strokeWidth: -1
                fillGradient: LinearGradient {
                    x1: 0; y1: 0; x2: 100; y2: 100
                    GradientStop { position: 0; color: MoodTheme.moodColor(archiveMood.moodKey, "gradientStart") }
                    GradientStop { position: 0.5; color: MoodTheme.moodColor(archiveMood.moodKey, "gradientMid") }
                    GradientStop { position: 1; color: MoodTheme.moodColor(archiveMood.moodKey, "gradientEnd") }
                }
                PathSvg {
                    path: "M10 55 C5 -7 95 -7 90 55 L85 55 C90 0 10 0 15 55 Z M12 43 H13 Q18 43 18 48 V65 Q18 70 13 70 H12 Q7 70 7 65 V48 Q7 43 12 43 Z M87 43 H88 Q93 43 93 48 V65 Q93 70 88 70 H87 Q82 70 82 65 V48 Q82 43 87 43 Z"
                }
            }
        }
    }

    component SavedMoodMark: Rectangle {
        id: moodMark
        required property var metrics
        readonly property string moodKey: {
            const mood = metrics.find(metric => metric.label === "session_summary_mood"
                                      && metric.coverage === "complete")
            return MoodTheme.key(mood ? mood.value : "")
        }
        implicitWidth: screen.compact ? 42 : 52
        implicitHeight: implicitWidth
        Layout.alignment: Qt.AlignVCenter
        radius: width / 2
        border.width: 1
        border.color: moodKey === "default" ? BrandTheme.colors.border : MoodTheme.moodColor(moodKey, "focus")
        Accessible.ignored: true

        gradient: Gradient {
            GradientStop {
                position: 0
                color: moodMark.moodKey === "default" ? BrandTheme.colors.surfaceRaised
                    : MoodTheme.mix(BrandTheme.colors.surface, MoodTheme.moodColor(moodMark.moodKey, "gradientStart"), 0.35)
            }
            GradientStop { position: 1; color: BrandTheme.colors.surface }
        }
        FeatureIcon {
            objectName: "savedMoodIcon"
            anchors.centerIn: parent
            width: parent.width * 0.62
            height: width
            iconName: moodMark.moodKey === "default" ? "session" : "mood_" + moodMark.moodKey
        }
    }
    component SessionSummaryMetric: Text {
        required property var modelData
        property bool compactMetric: false
        property string labelOverride: ""
        readonly property string valueText: {
            if (modelData.coverage === "withdrawn") return screen.tr("session_summary_withdrawn")
            const value = modelData.value
            if (typeof value === "string")
                return screen.tr(value === "mixed" ? "session_summary_mixed" : "mood_" + value)
            if (!Number.isFinite(value)) return screen.tr("session_summary_unknown")
            const count = value.toLocaleString(screen.summaryLocale, "f", 0)
            return modelData.coverage === "partial" ? count + " · " + screen.tr("session_summary_partial") : count
        }
        text: screen.tr(labelOverride || modelData.label) + ": " + valueText
        textFormat: Text.PlainText
        color: BrandTheme.colors.muted
        font.pixelSize: compactMetric || screen.compact ? 17 : 20
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
    }
    component SessionPlaybackPositionBar: ProgressBar {
        id: positionBar
        value: screen.displayedPlaybackPosition >= 0 && screen.state.playback.duration_ms > 0
            ? screen.displayedPlaybackPosition / screen.state.playback.duration_ms : screen.state.playback.progress || 0
        Accessible.ignored: true
        background: Rectangle { implicitHeight: 6; radius: 3; color: BrandTheme.colors.text; opacity: 0.18 }
        contentItem: Item {
            implicitHeight: 6
            Rectangle { width: positionBar.visualPosition * parent.width; height: parent.height; radius: 3; color: BrandTheme.colors.text }
        }
    }
    component SessionPlaybackShortcut: GlassButton {
        signal currentTrackClicked()
        readonly property int transportEpoch: screen.state.playback_control.transport_epoch || 0
        readonly property string reportedOutput: screen.state.playback.target_name || ""
        property int pressedEpoch: 0

        onPressed: pressedEpoch = transportEpoch
        onCanceled: pressedEpoch = 0
        onReportedOutputChanged: pressedEpoch = 0
        onVisibleChanged: if (!visible) pressedEpoch = 0
        onEnabledChanged: if (!enabled) pressedEpoch = 0
        onClicked: {
            var epoch = pressedEpoch
            pressedEpoch = 0
            if (epoch && epoch === transportEpoch) currentTrackClicked()
        }
    }
    readonly property Component artworkTransportControls: Component {
        SessionTransportControls {
            objectName: "trackArtworkTransportControls"
            overArtwork: true
            buttonSize: Math.max(0, Math.min(156 * screen.ipadScale,
                (width - 24) / 3, (height - 88) / 3))
        }
    }
    component SessionTransportControls: ColumnLayout {
        id: transportControls
        required property real buttonSize
        property bool overArtwork: false
        property Item refreshFocusFallback: null
        readonly property var playbackControl: screen.state.playback_control
        readonly property string overlayOutput: screen.backend.outputDeviceId || ""
        readonly property var overlayState: Object.assign({},
            playbackControl.overlay_output === overlayOutput ? playbackControl.overlay_state : {},
            playbackControl.overlay_preview_output === overlayOutput ? playbackControl.overlay_preview : {})
        function repeatLabel(mode) {
            const keys = {off: "repeat_off", track: "repeat_one", context: "repeat_context"}
            return keys[mode] ? screen.tr(keys[mode]) : ""
        }
        readonly property string overlayScope: {
            const commands = (playbackControl.overlay_commands || []).filter(
                command => command === "shuffle" || command === "repeat")
            if (!visible || !screen.liveViewOpen || !overlayOutput || !playbackControl.transport_epoch || !commands.length)
                return ""
            return JSON.stringify([playbackControl.transport_epoch, playbackControl.overlay_revision,
                overlayOutput, commands])
        }
        property string requestedOverlayScope: ""
        readonly property bool needsOverlayRead: !!overlayScope && overlayScope !== requestedOverlayScope
            && !!playbackControl.enabled && !screen.owner.refreshing
        onOverlayScopeChanged: if (!overlayScope) requestedOverlayScope = ""
        onNeedsOverlayReadChanged: if (needsOverlayRead) Qt.callLater(readOverlay)
        Component.onCompleted: if (needsOverlayRead) Qt.callLater(readOverlay)
        function readOverlay() {
            if (!needsOverlayRead) return
            const scope = overlayScope
            if (screen.owner.readPlaybackOverlay(screen.state.session_id, screen.state.playback.item_id,
                    playbackControl.transport_epoch, overlayOutput))
                requestedOverlayScope = scope
        }
        readonly property var artworkFocusOrder: [seekBackTransport, seekForwardTransport,
            previousTransport, toggleTransport, nextTransport, shuffleTransport, repeatTransport, refreshTransport]
        spacing: 8
        function focusFirstControl() {
            const first = [seekBackTransport, previousTransport, refreshTransport].find(button => button.visible && button.enabled)
            if (first) first.forceActiveFocus(Qt.PopupFocusReason)
        }
        Item { visible: transportControls.overArtwork; Layout.fillHeight: true }
        Text {
            objectName: "sessionTransportTrackTitle"
            visible: !transportControls.overArtwork && playbackSources.ready && !!screen.state.playback.item_id
            text: (screen.state.playback.title || "").trim() || screen.tr("session_track_title_unknown")
            textFormat: Text.PlainText
            Accessible.role: Accessible.Heading
            Accessible.name: text
            color: BrandTheme.colors.text; font.pixelSize: 24; font.bold: true
            wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
            Layout.fillWidth: true
        }
        Text {
            objectName: "sessionTransportTrackSubtitle"
            readonly property string artist: (screen.state.playback.artist || "").trim()
            visible: !transportControls.overArtwork && playbackSources.ready && text.length > 0
            text: artist || screen.playbackOutputDisplayName; textFormat: Text.PlainText
            Accessible.name: artist ? text : screen.tr("output_device") + ": " + text
            color: BrandTheme.colors.muted; font.pixelSize: 18
            wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
            Layout.fillWidth: true
        }
        ColumnLayout {
            visible: !transportControls.overArtwork && playbackSources.ready && positionText.text.length > 0
            Layout.fillWidth: true
            spacing: 4
            Slider {
                id: playbackPositionSlider
                objectName: "sessionPlaybackPositionSlider"
                KeyNavigation.tab: seekBackTransport
                KeyNavigation.backtab: repeatTransport
                readonly property int transportEpoch: screen.state.playback_control.transport_epoch || 0
                readonly property string outputId: screen.backend.outputDeviceId
                visible: to > 0
                enabled: visible && !!screen.state.playback_control.enabled
                    && (screen.state.playback_control.overlay_commands || []).includes("seek_to")
                    && screen.backend.playbackSeekOutputKnown
                opacity: enabled ? 1 : 0.55
                to: screen.state.playback.duration_ms || 0
                stepSize: 1000
                Layout.fillWidth: true
                Layout.preferredHeight: 44
                Accessible.name: screen.tr("session_playback_position")
                value: playbackPositionPointer.epoch > 0 ? playbackPositionPointer.draft
                    : Math.max(0, screen.displayedPlaybackPosition)
                background: Rectangle {
                    x: playbackPositionSlider.leftPadding
                    y: playbackPositionSlider.topPadding + (playbackPositionSlider.availableHeight - height) / 2
                    width: playbackPositionSlider.availableWidth
                    height: 6
                    radius: height / 2
                    // Apple tints the played portion with the primary action
                    // fill; the remaining rail softly lifts the underlying glass.
                    color: BrandTheme.alpha(BrandTheme.colors.white, "2e")
                    Rectangle {
                        width: parent.width * playbackPositionSlider.position
                        height: parent.height
                        x: playbackPositionSlider.mirrored ? parent.width - width : 0
                        radius: parent.radius
                        color: BrandTheme.colors.primaryActionFill
                    }
                }
                handle: Rectangle {
                    implicitWidth: 26
                    implicitHeight: 20
                    x: playbackPositionSlider.leftPadding + playbackPositionSlider.visualPosition
                        * (playbackPositionSlider.availableWidth - width)
                    y: playbackPositionSlider.topPadding + (playbackPositionSlider.availableHeight - height) / 2
                    radius: height / 2
                    color: "white"
                    border.width: playbackPositionSlider.activeFocus ? 2 : 0
                    border.color: BrandTheme.colors.purple
                }
                function seekIfMoved(target, epoch, output) {
                    if (Math.abs(target - screen.displayedPlaybackPosition) < 500) return
                    screen.owner.setPlaybackPosition(screen.state.session_id, screen.state.playback.item_id,
                        epoch, target, output)
                }
                onMoved: if (!playbackPositionPointer.pressed)
                    seekIfMoved(Math.round(value), transportEpoch, outputId)
                MouseArea {
                    id: playbackPositionPointer
                    anchors.fill: parent
                    acceptedButtons: Qt.LeftButton
                    property int epoch: 0
                    property string outputAtPress: ""
                    property int draft: 0
                    function targetAt(x) {
                        const slider = playbackPositionSlider
                        const inset = slider.leftPadding + slider.handle.width / 2
                        const travel = Math.max(1, slider.availableWidth - slider.handle.width)
                        const fraction = Math.max(0, Math.min(1, (x - inset) / travel))
                        const position = slider.mirrored ? 1 - fraction : fraction
                        // Keep the keyboard step separate from the touch position.
                        return Math.round(slider.from + position * (slider.to - slider.from))
                    }
                    onPressed: function(mouse) {
                        screen.popupInputActivity()
                        playbackPositionSlider.forceActiveFocus(Qt.MouseFocusReason)
                        epoch = playbackPositionSlider.transportEpoch
                        outputAtPress = playbackPositionSlider.outputId
                        draft = targetAt(mouse.x)
                    }
                    onPositionChanged: function(mouse) {
                        if (epoch > 0) {
                            screen.popupInputActivity()
                            draft = targetAt(mouse.x)
                        }
                    }
                    onReleased: function(mouse) {
                        const captured = epoch
                        epoch = 0
                        if (captured > 0 && playbackPositionSlider.enabled && outputAtPress === playbackPositionSlider.outputId)
                            playbackPositionSlider.seekIfMoved(targetAt(mouse.x), captured, outputAtPress)
                    }
                    onCanceled: epoch = 0
                }
                onEnabledChanged: if (!enabled && playbackPositionPointer) playbackPositionPointer.epoch = 0
                onTransportEpochChanged: if (playbackPositionPointer) playbackPositionPointer.epoch = 0
                onOutputIdChanged: if (playbackPositionPointer) playbackPositionPointer.epoch = 0
                onToChanged: if (playbackPositionPointer) playbackPositionPointer.epoch = 0
            }
            Text {
                id: positionText
                objectName: "sessionTransportPosition"
                text: playbackPositionPointer.epoch > 0
                    ? screen.playbackTimeLabel(playbackPositionPointer.draft) : screen.displayedPlaybackTime
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 16; font.features: ({ "tnum": 1 })
                Layout.alignment: Qt.AlignRight
            }
        }
        GridLayout {
            Layout.alignment: Qt.AlignHCenter
            columns: 3
            rowSpacing: transportControls.spacing
            columnSpacing: 12
            // Both playback surfaces use the same centered 2–3–2 arrangement.
            GridLayout {
                id: seekPair
                Layout.row: 0; Layout.column: 0; Layout.columnSpan: 3
                Layout.alignment: Qt.AlignHCenter
                columns: 2
                columnSpacing: 14
            }
            GridLayout {
                id: optionPair
                Layout.row: 2; Layout.column: 0; Layout.columnSpan: 3
                Layout.alignment: Qt.AlignHCenter
                columns: 2
                columnSpacing: 14
            }
            SessionTransportButton {
                id: repeatTransport
                objectName: "sessionPlaybackRepeat"
                parent: optionPair
                Layout.row: 0
                Layout.column: 1
                KeyNavigation.tab: transportControls.overArtwork ? null
                    : playbackPositionSlider.visible && playbackPositionSlider.enabled ? playbackPositionSlider : seekBackTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null : shuffleTransport
                commandName: "repeat"
                foregroundColor: checked ? BrandTheme.colors.actionAccent : Qt.rgba(1, 1, 1, 0.68)
                iconName: transportControls.overlayState.repeat === "track" ? "repeat_one" : "repeat"
                checked: transportControls.overlayState.repeat === "track" || transportControls.overlayState.repeat === "context"
                helpText: {
                    const current = transportControls.repeatLabel(transportControls.overlayState.repeat)
                    const next = transportControls.repeatLabel(transportControls.playbackControl.next_repeat_mode)
                    return current && next ? screen.tr("session_repeat_help").replace("%1", current).replace("%2", next)
                        : screen.tr("repeat")
                }
                buttonSize: transportControls.buttonSize
            }
            SessionTransportButton {
                id: shuffleTransport
                objectName: "sessionPlaybackShuffle"
                parent: optionPair
                Layout.row: 0
                Layout.column: 0
                KeyNavigation.tab: transportControls.overArtwork ? null : repeatTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null : nextTransport
                commandName: "shuffle"
                foregroundColor: checked ? BrandTheme.colors.actionAccent : Qt.rgba(1, 1, 1, 0.68)
                checked: transportControls.overlayState.shuffle === true
                helpText: screen.tr(typeof transportControls.overlayState.shuffle !== "boolean" ? "shuffle"
                    : checked ? "shuffle_on" : "shuffle_off")
                buttonSize: transportControls.buttonSize
            }
            SessionTransportButton {
                id: previousTransport
                objectName: "sessionPlaybackPrevious"
                Layout.row: 1; Layout.column: 0
                KeyNavigation.tab: transportControls.overArtwork ? null : toggleTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null : seekForwardTransport
                commandName: "previous"
                accessibleLabelKey: "session_playback_previous_track"
                buttonSize: transportControls.buttonSize
            }
            SessionTransportButton {
                id: toggleTransport
                objectName: "sessionPlaybackToggle"
                Layout.row: 1; Layout.column: 1
                KeyNavigation.tab: transportControls.overArtwork ? null : nextTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null : previousTransport
                commandName: screen.state.playback.state === "playing" ? "pause" : "play"
                buttonSize: transportControls.buttonSize
                checked: true
            }
            SessionTransportButton {
                id: nextTransport
                objectName: "sessionPlaybackNext"
                Layout.row: 1; Layout.column: 2
                KeyNavigation.tab: transportControls.overArtwork ? null : shuffleTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null : toggleTransport
                commandName: "next"
                accessibleLabelKey: "session_playback_next_track"
                buttonSize: transportControls.buttonSize
            }
            SessionTransportButton {
                id: seekBackTransport
                objectName: "sessionPlaybackSeekBack"
                parent: seekPair
                Layout.row: 0
                Layout.column: 0
                KeyNavigation.tab: transportControls.overArtwork ? null : seekForwardTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null
                    : playbackPositionSlider.visible && playbackPositionSlider.enabled ? playbackPositionSlider : repeatTransport
                commandName: "seek_back_15"
                buttonSize: transportControls.buttonSize
            }
            SessionTransportButton {
                id: seekForwardTransport
                objectName: "sessionPlaybackSeekForward"
                parent: seekPair
                Layout.row: 0
                Layout.column: 1
                KeyNavigation.tab: transportControls.overArtwork ? null : previousTransport
                KeyNavigation.backtab: transportControls.overArtwork ? null : seekBackTransport
                commandName: "seek_forward_15"
                buttonSize: transportControls.buttonSize
            }
        }
        RowLayout {
            id: commandFeedback
            readonly property string status: screen.state.playback_control.status || ""
            visible: status.length > 0
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            FeatureIcon {
                objectName: "sessionTransportPendingIcon"
                visible: !!screen.pendingBasicPlaybackCommand
                iconName: screen.pendingBasicPlaybackCommand
                Layout.preferredWidth: 26
                Layout.preferredHeight: 26
                Accessible.ignored: true
            }
            Text {
                objectName: "sessionTransportCommandStatus"
                text: screen.tr(commandFeedback.status === "sending" ? "session_playback_command_sending"
                    : commandFeedback.status === "accepted" ? "session_playback_sent"
                    : refreshTransport.refreshFailed ? "session_playback_refresh_failed" : "session_uncertain")
                textFormat: Text.PlainText
                Accessible.role: Accessible.StatusBar
                Accessible.name: text
                onTextChanged: if (commandFeedback.status.length) Qt.callLater(announceStatus)
                function announceStatus() {
                    if (visible && commandFeedback.status.length && !refreshTransport.refreshingStatus) Accessible.announce(text)
                }
                color: BrandTheme.colors.text
                font.pixelSize: 18
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                Layout.maximumWidth: Math.max(0, commandFeedback.width - 48)
            }
            Item { Layout.fillWidth: true }
        }
        GlassButton {
            id: refreshTransport
            objectName: "trackArtworkPlaybackRefresh"
            property bool refreshingStatus: false
            property bool refreshFailed: false
            property bool restoreFocusAfterRefresh: false
            visible: refreshingStatus || screen.state.playback_control.status === "uncertain"
            Layout.alignment: Qt.AlignHCenter
            Layout.maximumWidth: transportControls.width
            iconName: refreshingStatus ? "" : "refresh"
            text: screen.tr(refreshingStatus ? "session_refreshing_playback_status" : "session_refresh_playback_status")
            enabled: !refreshingStatus && !screen.owner.busy && !screen.owner.refreshing
            opacity: enabled || refreshingStatus ? 1 : 0.4
            leftPadding: refreshingStatus ? 50 : padding
            implicitWidth: contentItem.implicitWidth + (refreshingStatus ? 72 : 36)
            onClicked: {
                const fallback = transportControls.refreshFocusFallback
                restoreFocusAfterRefresh = visualFocus && !!fallback
                if (restoreFocusAfterRefresh) fallback.forceActiveFocus(Qt.TabFocusReason)
                refreshingStatus = true
                refreshFailed = false
                screen.owner.refreshPlayback()
                if (!screen.owner.refreshing) refreshingStatus = false
            }
            onVisibleChanged: {
                if (visible) return
                refreshingStatus = false
                refreshFailed = false
                restoreFocusAfterRefresh = false
            }
            function finishRefresh() {
                if (!refreshingStatus || screen.owner.refreshing) return
                refreshFailed = screen.state.playback_control.status === "uncertain"
                refreshingStatus = false
                const fallback = transportControls.refreshFocusFallback
                if (restoreFocusAfterRefresh && refreshFailed && visible && enabled && fallback && fallback.activeFocus)
                    forceActiveFocus(Qt.TabFocusReason)
                restoreFocusAfterRefresh = false
            }
            BrandBusyIndicator {
                objectName: "trackArtworkPlaybackRefreshSpinner"
                anchors.left: parent.left
                anchors.leftMargin: 14
                anchors.verticalCenter: parent.verticalCenter
                width: 26; height: 26
                visible: refreshTransport.refreshingStatus
                running: visible
            }
            Connections {
                target: screen.owner
                function onRefreshingChanged() {
                    if (!screen.owner.refreshing) Qt.callLater(refreshTransport.finishRefresh)
                }
            }
        }
        Item { visible: transportControls.overArtwork; Layout.fillHeight: true }
    }
    component SessionTransportButton: GlassButton {
        id: transportButton
        required property string commandName
        required property real buttonSize
        property string accessibleLabelKey: commandName
        property string helpText: screen.tr(accessibleLabelKey)
        property int pressedEpoch: 0
        property bool waiting: false
        readonly property bool basicTransport: ["previous", "play", "pause", "next"].includes(commandName)
        hoverEnabled: !!helpText
        iconName: commandName
        Accessible.name: screen.tr(accessibleLabelKey)
        ToolTip.text: helpText
        ToolTip.visible: hovered && !!helpText
        ToolTip.delay: 500
        implicitWidth: buttonSize
        implicitHeight: buttonSize
        padding: 0
        contentItem: Item {
            FeatureIcon {
                visible: !transportButton.waiting
                anchors.centerIn: parent
                width: Math.min(78 * screen.ipadScale, transportButton.buttonSize * 0.65)
                height: width
                iconName: transportButton.iconName
                iconColor: transportButton.foregroundColor
                strokeWidth: width * 0.065
            }
            Loader {
                anchors.centerIn: parent
                width: 28
                height: width
                active: transportButton.waiting
                sourceComponent: BrandBusyIndicator {
                    objectName: "sessionPlaybackFavoriteSpinner"
                    running: true
                }
            }
        }
        enabled: visible && screen.liveViewOpen && !!screen.state.playback_control.enabled
            && !(screen.state.playback_control.overlay_preview_output === screen.backend.outputDeviceId
                && commandName in (screen.state.playback_control.overlay_preview || {}))
            && (basicTransport || (screen.state.playback_control.overlay_commands || []).includes(commandName))
        onPressed: pressedEpoch = screen.state.playback_control.transport_epoch || 0
        onCanceled: pressedEpoch = 0
        onEnabledChanged: if (!enabled) pressedEpoch = 0
        onClicked: {
            var epoch = pressedEpoch
            pressedEpoch = 0
            if (epoch && enabled) {
                if (screen.trackArtworkOverlayOpen) screen.artworkTransportActivated()
                screen.owner.playbackCommand(screen.state.session_id, screen.state.playback.item_id, commandName, epoch)
            }
        }
    }
    component AnchoredPlaybackPopup: GlassPopup {
        id: anchoredPopup
        property rect sourceRect: Qt.rect(0, 0, 0, 0)
        property Item openingControl: null
        property string openingScope: ""
        readonly property bool anchored: sourceRect.width > 0
        readonly property real edgeMargin: 16
        readonly property real bottomEdge: screen.height - (screen.compact
            ? Math.max(edgeMargin, screen.navigationBottomInset + 8) : edgeMargin)
        readonly property real pointingGap: 12
        readonly property real belowSource: sourceRect.y + sourceRect.height + pointingGap
        readonly property real aboveSource: sourceRect.y - height - pointingGap
        readonly property real lastTop: bottomEdge - height
        readonly property string sourceEdge: !anchored ? "" : belowSource <= lastTop ? "top"
            : aboveSource >= edgeMargin ? "bottom" : ""
        property bool reloadPending: false
        signal reloadPlayback()
        readonly property bool canReload: opened && reloadPending && !!screen.state.playback_control.enabled
        onCanReloadChanged: if (canReload) Qt.callLater(reloadCurrentPlayback)
        function reloadCurrentPlayback() {
            if (!canReload) return
            reloadPending = false
            openingScope = screen.playbackMenuScope
            reloadPlayback()
        }
        function openFromControl(source, prepare) {
            var top = source.mapToItem(screen, 0, 0)
            var bottom = source.mapToItem(screen, source.width, source.height)
            sourceRect = Qt.rect(top.x, top.y, bottom.x - top.x, bottom.y - top.y)
            if (prepare && !prepare()) return false
            openingControl = source
            openingScope = screen.playbackMenuScope
            open()
            return true
        }
        onClosed: {
            reloadPending = false
            const source = openingControl
            const sameScope = openingScope === screen.playbackMenuScope
            openingControl = null
            openingScope = ""
            if (sameScope && screen.liveViewOpen && !screen.showForecast && source && source.visible && source.enabled)
                source.forceActiveFocus(Qt.PopupFocusReason)
        }
        x: anchored
            ? Math.max(edgeMargin, Math.min(sourceRect.x + (sourceRect.width - width) / 2, screen.width - width - edgeMargin))
            : (screen.width - width) / 2
        y: {
            if (!anchored) return toolbar.y + toolbar.height + 8
            if (sourceEdge === "top") return belowSource
            if (sourceEdge === "bottom") return aboveSource
            return Math.max(edgeMargin, lastTop)
        }
        property int compactWidth: 520
        property int wideWidth: 380
        width: Math.min(screen.width - 32, screen.compact ? compactWidth : Math.round(wideWidth * screen.ipadScale))
        padding: 20; modal: true; dim: false; focus: true
        background: GlassSurface {
            id: playbackMaterial
            elevated: true
            popover: !screen.compact
            GlassPopoutPointer {
                objectName: "sessionPlaybackPopoverPointer"
                edge: anchoredPopup.sourceEdge
                anchorX: anchoredPopup.sourceRect.x + anchoredPopup.sourceRect.width / 2 - anchoredPopup.x
                fillColor: playbackMaterial.glassEnabled ? playbackMaterial.surfaceFill : playbackMaterial.resolvedTint
                strokeColor: playbackMaterial.border.color
            }
        }
    }
    readonly property var outputPopup: outputPanelLoader.item
    Loader {
        id: outputPanelLoader
        objectName: "sessionOutputLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested
        sourceComponent: SessionOutputPopup { parent: screen }

        function openFrom(source, forSpeakerChoice) {
            requested = true
            if (!item || !item.openForCurrentItem(source, forSpeakerChoice)) requested = panelVisible
        }
    }
    AnchoredPlaybackPopup {
        id: transportPanel
        objectName: "sessionTransportPanel"
        readonly property bool limitedHeight: screen.compact && anchored
            && Math.max(sourceRect.y, bottomEdge - sourceRect.y - sourceRect.height) < 420
        compactWidth: limitedHeight ? 520 : 320
        wideWidth: 320
        padding: limitedHeight ? 10 : screen.compact ? 16 : 20
        onOpened: if (transportLoader.item) transportLoader.item.focusFirstControl()
        onAboutToHide: if (screen.owner) screen.owner.cancelPlaybackIntent()
        contentItem: Loader {
            id: transportLoader
            active: transportPanel.visible
            sourceComponent: SessionTransportControls {
                spacing: transportPanel.limitedHeight ? 3 : 8
                buttonSize: Math.min(transportPanel.limitedHeight ? 48 : screen.compact ? 58 : 72,
                                     (transportPanel.availableWidth - 24) / 3)
            }
        }
    }
    Loader {
        id: volumePanelLoader
        objectName: "sessionVolumeLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested
        sourceComponent: SessionVolumePopup { parent: screen }

        function openFrom(source) {
            requested = true
            if (!item || !item.openFromControl(source, () => screen.owner.readPlaybackVolume(
                    screen.state.session_id, screen.state.playback.item_id))) requested = panelVisible
        }

        function scheduleReload() {
            if (item && item.opened) item.reloadPending = true
        }

        function close() {
            if (panelVisible) item.close()
        }
    }
    component SessionVolumePopup: AnchoredPlaybackPopup {
        id: volumePanel
        objectName: "sessionVolumePanel"
        wideWidth: 320
        onReloadPlayback: screen.owner.readPlaybackVolume(screen.state.session_id, screen.state.playback.item_id)
        onAboutToHide: if (screen.owner) screen.owner.dismissPlaybackVolume()
        onClosed: Qt.callLater(() => {
            if (!volumePanelLoader.panelVisible) volumePanelLoader.requested = false
        })
        contentItem: ColumnLayout {
            spacing: 12
            Text {
                objectName: "sessionVolumeHeading"
                text: screen.tr("volume")
                font.pixelSize: 25; font.bold: true; color: BrandTheme.colors.text
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                Accessible.role: Accessible.Heading
                Accessible.name: text
            }
            ColumnLayout {
                id: volumeControls
                objectName: "sessionVolumeControls"
                Layout.fillWidth: true; spacing: 8
                readonly property var observation: screen.state.playback_control.volume || ({})
                readonly property bool known: typeof observation.percent === "number"
                readonly property var pendingPercent: screen.state.playback_control.pending_volume_percent
                readonly property bool sending: typeof pendingPercent === "number"
                readonly property string outputName: screen.outputDisplayName(
                    observation.output_name || screen.state.playback.target_name, !!observation.output_id)
                readonly property var displayPercent: sending ? pendingPercent
                    : volumePointer.intentLease >= 0 ? volumePointer.draft
                    : known ? observation.percent : screen.playbackVolumeDisplay
                Text {
                    objectName: "sessionVolumeOutputName"
                    text: volumeControls.outputName
                    visible: text.length > 0; textFormat: Text.PlainText
                    color: BrandTheme.colors.muted; font.pixelSize: 16; Layout.fillWidth: true; wrapMode: Text.WordWrap
                }
                RowLayout {
                    visible: typeof volumeControls.displayPercent === "number"
                    Layout.fillWidth: true
                    spacing: 12
                    FeatureIcon {
                        objectName: "sessionVolumeObservedIcon"
                        iconName: volumeControls.displayPercent === 0 ? "voice_muted" : "voice"
                        Layout.preferredWidth: 24; Layout.preferredHeight: 24
                        Accessible.ignored: true
                    }
                    Slider {
                        id: sessionVolumeSlider
                        objectName: "sessionVolumeSlider"
                        from: 0; to: 60; stepSize: 1; Layout.fillWidth: true
                        implicitHeight: 44
                        visible: volumeControls.sending || (volumeControls.known && volumeControls.observation.percent <= 60)
                        enabled: !!screen.state.playback_control.enabled && volumeControls.known
                        Accessible.name: screen.tr("volume")
                        Accessible.description: volumeControls.outputName
                        // Qt Basic Slider paints its filled track with palette.dark.
                        palette.dark: enabled ? BrandTheme.colors.purple : BrandTheme.colors.border
                        readonly property int observationLease: volumeControls.known ? volumeControls.observation.lease : -1
                        onObservationLeaseChanged: volumePointer.intentLease = -1
                        onMoved: {
                            if (!volumePointer.pressed && observationLease >= 0)
                                screen.owner.setPlaybackVolume(screen.state.session_id, screen.state.playback.item_id, observationLease, Math.round(value))
                        }
                        MouseArea {
                            id: volumePointer
                            objectName: "sessionVolumePointer"
                            anchors.fill: parent
                            acceptedButtons: Qt.LeftButton
                            property int intentLease: -1
                            property int draft: 0

                            function valueAt(x) {
                                var slider = sessionVolumeSlider
                                var halfHandle = slider.handle ? slider.handle.width / 2 : 0
                                var travel = Math.max(1, slider.availableWidth - 2 * halfHandle)
                                var position = Math.max(0, Math.min(1, (x - slider.leftPadding - halfHandle) / travel))
                                return Math.round(slider.valueAt(slider.mirrored ? 1 - position : position))
                            }

                            onPressed: function(mouse) {
                                screen.popupInputActivity()
                                sessionVolumeSlider.forceActiveFocus(Qt.MouseFocusReason)
                                draft = valueAt(mouse.x)
                                intentLease = sessionVolumeSlider.observationLease
                            }
                            onPositionChanged: function(mouse) {
                                if (pressed && intentLease >= 0) {
                                    screen.popupInputActivity()
                                    draft = valueAt(mouse.x)
                                }
                            }
                            onReleased: function(mouse) {
                                var lease = intentLease
                                intentLease = -1
                                if (lease >= 0 && lease === sessionVolumeSlider.observationLease
                                        && sessionVolumeSlider.enabled && sessionVolumeSlider.visible && volumePanel.opened)
                                    screen.owner.setPlaybackVolume(screen.state.session_id, screen.state.playback.item_id, lease, valueAt(mouse.x))
                            }
                            // Losing the grab is not a user release.
                            onCanceled: intentLease = -1
                        }
                        Binding {
                            target: sessionVolumeSlider; property: "value"
                            value: volumeControls.known || volumeControls.sending ? volumeControls.displayPercent : 0
                            restoreMode: Binding.RestoreNone
                        }
                    }
                    Text {
                        objectName: "sessionVolumeObserved"
                        text: typeof volumeControls.displayPercent === "number" ? volumeControls.displayPercent + "%" : ""
                        color: BrandTheme.colors.text; font.pixelSize: 19; font.features: ({ "tnum": 1 })
                        Layout.minimumWidth: 44; Layout.alignment: Qt.AlignRight
                        horizontalAlignment: Text.AlignRight
                    }
                }
                Text {
                    visible: volumeControls.sending || typeof volumeControls.displayPercent !== "number"
                    text: volumeControls.sending ? screen.tr("session_volume_sending").replace("%1", volumeControls.pendingPercent)
                        : screen.tr(screen.state.playback_control.volume_status === "unavailable" ? "session_volume_unavailable" : "session_volume_unknown")
                    textFormat: Text.PlainText; color: BrandTheme.colors.text
                    font.pixelSize: 19; Layout.fillWidth: true; wrapMode: Text.WordWrap
                }
                Text {
                    visible: parent.known
                    text: screen.tr("session_volume_limit"); textFormat: Text.PlainText
                    color: BrandTheme.colors.muted; font.pixelSize: 16; Layout.fillWidth: true; wrapMode: Text.WordWrap
                }
                GlassButton {
                    objectName: "sessionVolumeReduce"
                    visible: parent.known && parent.observation.percent > 60
                    text: screen.tr("session_volume_reduce"); Layout.fillWidth: true
                    enabled: !!screen.state.playback_control.enabled
                    onClicked: screen.owner.setPlaybackVolume(screen.state.session_id, screen.state.playback.item_id, screen.state.playback_control.volume.lease, 60)
                }
                GlassButton {
                    id: volumeRead
                    objectName: "sessionVolumeRead"
                    readonly property bool reading: !!screen.state.playback_control.reading_volume
                    visible: !volumeControls.known && !volumeControls.sending
                    text: reading ? "" : screen.tr("session_volume_read")
                    Accessible.name: screen.tr(reading ? "loading" : "session_volume_read")
                    Layout.fillWidth: true
                    enabled: !reading && !screen.connectionOffline && !screen.owner.busy && !screen.state.playback_control.running
                    opacity: enabled || reading ? 1 : 0.4
                    onClicked: {
                        if (screen.state.playback_control.status === "uncertain") screen.owner.refreshPlayback()
                        else screen.owner.readPlaybackVolume(screen.state.session_id, screen.state.playback.item_id)
                    }
                    BrandBusyIndicator {
                        objectName: "sessionVolumeReadSpinner"
                        anchors.centerIn: parent
                        width: 28; height: width
                        visible: volumeRead.reading
                        running: visible
                        Accessible.ignored: true
                    }
                }
            }
            Text {
                readonly property var control: screen.state.playback_control
                visible: text.length > 0
                text: control.reading_volume || volumeControls.sending ? ""
                    : control.status === "sending" ? screen.tr("session_question_sending")
                    : control.status === "accepted" ? screen.tr("session_playback_sent")
                    : control.status === "uncertain" ? screen.tr("session_uncertain") : ""
                textFormat: Text.PlainText; font.pixelSize: 18; color: BrandTheme.colors.muted
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            GlassButton {
                objectName: "sessionVolumeClose"
                text: screen.tr("close")
                Layout.alignment: Qt.AlignRight
                onClicked: volumePanel.close()
            }
        }
    }
    component SessionOutputPopup: AnchoredPlaybackPopup {
        id: outputsPanel
        objectName: "sessionOutputPanel"
        wideWidth: 360
        padding: screen.compact ? 20 : 16
        readonly property var observation: screen.state.playback_control.outputs || ({})
        // Keep the displayed rows stable while their writable lease is renewed.
        property var choices: []
        property bool refreshingChoices: false
        property bool manualRefresh: false
        property bool speakerChoice: false
        property var refreshAnchor: null
        onObservationChanged: {
            const observedChoices = observation.choices
            if (observedChoices && JSON.stringify(outputsPanel.choices) !== JSON.stringify(observedChoices)) {
                const anchor = pendingOutput ? outputChoices.rememberPosition() : null
                outputsPanel.choices = observedChoices
                if (anchor) Qt.callLater(() => outputChoices.restorePosition(anchor))
            }
        }
        property var pendingOutput: null
        readonly property string pendingOutputName: pendingOutput ? screen.outputDisplayName(pendingOutput.name, true) : ""
        readonly property bool switchingOutput: !!pendingOutput && screen.state.playback_control.status === "sending"
            && screen.state.playback_control.pending_command === "set_output"
        function openForCurrentItem(source, forSpeakerChoice) {
            return openFromControl(source, () => {
                if (!forSpeakerChoice) return screen.owner.readPlaybackOutputs(
                    screen.state.session_id, screen.state.playback.item_id)
                if (!screen.owner.requestSessionSpeakerChoice(screen.state.session_id,
                        screen.state.playback.item_id, screen.state.playback_control.transport_epoch))
                    return false
                speakerChoice = true
                return true
            })
        }
        onReloadPlayback: refreshCurrentChoices(false)
        function refreshCurrentChoices(manual) {
            const anchor = outputChoices.rememberPosition()
            if (screen.owner.readPlaybackOutputs(screen.state.session_id, screen.state.playback.item_id)) {
                refreshAnchor = anchor
                refreshingChoices = true
                manualRefresh = manual
                if (manual) screen.backend.showToastForContext(screen.tr("refreshing"), "refresh")
            }
        }
        function finishChoiceRefresh() {
            const control = screen.state.playback_control
            if (!refreshingChoices || !opened || control.reading_outputs) return
            const anchor = refreshAnchor
            refreshAnchor = null
            refreshingChoices = false
            if (observation.lease !== undefined) {
                outputChoices.restorePosition(anchor)
                if (manualRefresh) screen.backend.showToastForContext(screen.tr("session_output_updated"), "refresh")
            } else if (control.outputs_status === "unavailable") {
                outputsPanel.choices = []
                if (manualRefresh) screen.backend.showToastForContext(screen.tr("session_output_unavailable"), "refresh")
            }
            manualRefresh = false
        }
        function chooseOutput(id, name) {
            if (screen.owner.setPlaybackOutput(screen.state.session_id, screen.state.playback.item_id, observation.lease, id)) {
                pendingOutput = {id: id, name: name}
            }
        }
        Connections {
            target: screen.owner
            function onChanged() {
                if (outputsPanel.refreshingChoices) Qt.callLater(outputsPanel.finishChoiceRefresh)
                if (!screen.state.playback_control.running && outputsPanel.pendingOutput) {
                    outputsPanel.pendingOutput = null
                    if (outputsPanel.observation.lease === undefined
                            && screen.state.playback_control.outputs_status !== "switch_unconfirmed")
                        outputsPanel.choices = []
                }
            }
        }
        onAboutToHide: {
            outputsPanel.choices = []
            refreshingChoices = false
            manualRefresh = false
            refreshAnchor = null
            pendingOutput = null
            const wasSpeakerChoice = speakerChoice
            speakerChoice = false
            if (screen.owner) {
                if (wasSpeakerChoice) screen.owner.cancelSessionSpeakerChoice()
                screen.owner.cancelPlaybackIntent()
            }
        }
        onClosed: Qt.callLater(() => {
            if (!outputPanelLoader.panelVisible) outputPanelLoader.requested = false
        })
        contentItem: ColumnLayout {
            id: outputLayout
            spacing: 16
            RowLayout {
                id: outputHeader
                Layout.fillWidth: true
                Text {
                    objectName: "sessionOutputHeading"
                    text: screen.tr("output_device"); textFormat: Text.PlainText
                    font.pixelSize: 25; font.bold: true; color: BrandTheme.colors.text
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    Accessible.role: Accessible.Heading
                    Accessible.name: text
                }
                GlassButton {
                    id: outputRefresh
                    objectName: "sessionOutputRead"
                    visible: !outputsPanel.speakerChoice
                    readonly property bool reading: !!screen.state.playback_control.reading_outputs
                    iconName: reading ? "" : "refresh"
                    implicitWidth: implicitHeight
                    Accessible.name: screen.tr("session_output_refresh")
                    enabled: !reading && !screen.connectionOffline && !screen.owner.busy && !!screen.state.playback_control.available
                        && !!screen.state.playback_control.outputs_supported && !outputsPanel.refreshingChoices
                    opacity: enabled || reading ? 1 : 0.4
                    onClicked: {
                        if (screen.state.playback_control.status === "uncertain") screen.owner.refreshPlayback()
                        else outputsPanel.refreshCurrentChoices(true)
                    }
                    BrandBusyIndicator {
                        objectName: "sessionOutputReadSpinner"
                        anchors.centerIn: parent
                        width: 28
                        height: width
                        visible: outputRefresh.reading
                        running: visible
                        Accessible.name: screen.tr("loading")
                    }
                }
            }
            ListView {
                id: outputChoices
                objectName: "sessionOutputChoices"
                Layout.fillWidth: true
                readonly property real availableListHeight: {
                    const normal = 300 * screen.ipadScale
                    if (!screen.compact || !outputsPanel.anchored) return normal
                    const source = outputsPanel.sourceRect
                    const room = Math.max(source.y - outputsPanel.edgeMargin,
                                          outputsPanel.bottomEdge - source.y - source.height)
                        - outputsPanel.pointingGap
                    const chrome = outputsPanel.topPadding + outputsPanel.bottomPadding
                        + outputHeader.implicitHeight + outputFooter.implicitHeight + 2 * outputLayout.spacing
                        + (outputNotice.visible ? outputNotice.implicitHeight + outputLayout.spacing : 0)
                    return Math.max(56, Math.min(normal, room - chrome))
                }
                Layout.preferredHeight: Math.min(availableListHeight, contentHeight)
                // Never leave stale speakers presented as choices after an invalidated read.
                visible: count > 0 && (outputsPanel.observation.lease !== undefined
                    || outputsPanel.refreshingChoices || outputsPanel.switchingOutput)
                clip: true; spacing: 8; model: outputsPanel.choices
                keyNavigationEnabled: false
                // A late inventory read may not rewind newer user scrolling.
                onMovementStarted: outputsPanel.refreshAnchor = null
                onDraggingChanged: if (dragging) screen.popupInputActivity()
                onContentYChanged: if (dragging) screen.popupInputActivity()
                TapHandler {
                    onPressedChanged: if (pressed) screen.popupInputActivity()
                }
                function rememberPosition() {
                    if (moving) return null
                    for (let index = 0; index < count; index++) {
                        const row = itemAtIndex(index)
                        if (row && row.y + row.height > contentY && row.y < contentY + height)
                            return {id: outputsPanel.choices[index].id, index: index, offset: row.y - contentY}
                    }
                    return null
                }
                function restorePosition(anchor) {
                    if (!anchor || moving || !count) return
                    const matchingIndex = outputsPanel.choices.findIndex(row => row.id === anchor.id)
                    const index = matchingIndex >= 0 ? matchingIndex : Math.min(anchor.index, count - 1)
                    forceLayout()
                    positionViewAtIndex(index, ListView.Beginning)
                    const row = itemAtIndex(index)
                    if (row) contentY = Math.max(originY, Math.min(row.y - anchor.offset, originY + contentHeight - height))
                }
                function focusChoiceFrom(index, step) {
                    if (!screen.state.playback_control.enabled || outputsPanel.observation.lease === undefined)
                        return false
                    for (let row = index + step; row >= 0 && row < count; row += step) {
                        if (outputsPanel.choices[row].active) continue
                        currentIndex = row
                        positionViewAtIndex(row, ListView.Contain)
                        if (!currentItem) return false
                        currentItem.forceActiveFocus(Qt.TabFocusReason)
                        return true
                    }
                    return false
                }
                ScrollBar.vertical: ScrollBar { }
                delegate: GlassButton {
                    id: outputChoice
                    required property int index
                    required property var modelData
                    property var pressedLease: undefined
                    objectName: "sessionOutputChoice-" + modelData.id
                    readonly property bool volumeKnown: typeof modelData.volume_percent === "number"
                    readonly property string volumeLabel: volumeKnown ? modelData.volume_percent + "%" : "–"
                    readonly property bool switching: outputsPanel.switchingOutput
                        && outputsPanel.pendingOutput.id === modelData.id
                    width: outputChoices.width
                    text: screen.outputDisplayName(modelData.name, true)
                    Accessible.name: text + (modelData.active ? " · " + screen.tr("session_output_current") : "")
                    Accessible.description: volumeKnown ? screen.tr("volume") + " " + volumeLabel : ""
                    Accessible.selected: modelData.active
                    checked: modelData.active
                    cornerRadius: 14
                    opacity: modelData.active || switching || enabled ? 1 : 0.4
                    enabled: !!screen.state.playback_control.enabled && !outputsPanel.switchingOutput
                        && !outputsPanel.refreshingChoices && outputsPanel.observation.lease !== undefined && !modelData.active
                    onPressed: pressedLease = outputsPanel.observation.lease
                    onCanceled: pressedLease = undefined
                    onEnabledChanged: if (!enabled) pressedLease = undefined
                    Keys.onUpPressed: function(event) { event.accepted = outputChoices.focusChoiceFrom(index, -1) }
                    Keys.onDownPressed: function(event) { event.accepted = outputChoices.focusChoiceFrom(index, 1) }
                    implicitHeight: Math.max(56, outputChoiceLabels.implicitHeight + 28)
                    contentItem: RowLayout {
                        spacing: 12
                        FeatureIcon {
                            objectName: "sessionOutputChoiceSpeaker"
                            iconName: "output_device"
                            outputType: typeof modelData.type === "string" ? modelData.type : ""
                            Layout.preferredWidth: 24; Layout.preferredHeight: 24
                        }
                        ColumnLayout {
                            id: outputChoiceLabels
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            spacing: 2
                            Text {
                                objectName: "sessionOutputChoiceName"
                                text: outputChoice.text; textFormat: Text.PlainText; wrapMode: Text.Wrap
                                font: outputChoice.font; color: BrandTheme.colors.text
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignLeft
                            }
                            Text {
                                objectName: "sessionOutputChoiceVolume"
                                text: outputChoice.volumeLabel; textFormat: Text.PlainText
                                color: BrandTheme.colors.muted; font.pixelSize: 15
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignLeft
                                Accessible.ignored: true
                            }
                        }
                        Text {
                            objectName: "sessionOutputChoiceCheck"
                            visible: outputChoice.modelData.active && !outputChoice.switching
                            text: "✓"; color: BrandTheme.colors.text; font.pixelSize: 20
                            Accessible.ignored: true
                        }
                        BrandBusyIndicator {
                            objectName: "sessionOutputSwitchSpinner"
                            visible: outputChoice.switching
                            running: visible
                            Layout.preferredWidth: 24; Layout.preferredHeight: 24
                            Accessible.ignored: true
                        }
                    }
                    onClicked: {
                        const lease = pressedLease
                        pressedLease = undefined
                        if (lease !== undefined && lease === outputsPanel.observation.lease)
                            outputsPanel.chooseOutput(modelData.id, modelData.name)
                    }
                }
            }
            RowLayout {
                id: outputNotice
                Layout.fillWidth: true
                visible: outputStatus.text.length > 0
                Text {
                    id: outputStatus
                    objectName: "sessionOutputStatus"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    color: BrandTheme.colors.muted; font.pixelSize: 18
                    text: screen.connectionOffline ? screen.tr("session_connection_offline")
                        : outputsPanel.speakerChoice && screen.state.question_status === "sending" ? screen.tr("loading")
                        : screen.state.playback_control.reading_outputs ? screen.tr("loading")
                        : outputsPanel.switchingOutput ? screen.tr("session_output_switching").replace("%1", () => outputsPanel.pendingOutputName)
                        : screen.state.playback_control.status === "sending" ? screen.tr("session_question_sending")
                        : screen.state.playback_control.status === "uncertain" ? screen.tr("session_uncertain")
                        : screen.state.playback_control.outputs_status === "switch_unconfirmed" ? screen.tr("session_output_switch_unconfirmed")
                        : screen.state.playback_control.outputs_status === "unavailable" ? screen.tr("session_output_unavailable")
                        : screen.state.playback_control.status === "accepted" ? screen.tr("session_playback_sent")
                        : outputsPanel.observation.lease !== undefined
                            && !outputsPanel.choices.some(row => !row.active)
                            ? screen.tr(outputsPanel.choices.length ? "session_output_empty" : "playback_outputs_none_found")
                        // A track/authority change can discard the request without a transport error.
                        : !outputsPanel.speakerChoice && outputsPanel.observation.lease === undefined
                            && !outputsPanel.reloadPending ? screen.tr("session_output_unavailable") : ""
                }
            }
            RowLayout {
                id: outputFooter
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                GlassButton { objectName: "sessionOutputClose"; text: screen.tr("close"); onClicked: outputsPanel.close() }
            }
        }
    }
    Loader {
        id: photoViewerLoader
        property bool requested: false
        readonly property bool holdsRequestedResult: !!item && item.holdsRequestedResult
        active: !screen.lowMemoryProfile || requested

        function openFrom(frame) {
            if (!frame || !frame.visible || !frame.photo.source) return
            requested = true
            if (item) item.openFrom(frame)
        }

        sourceComponent: LiveImpressionPhotoViewer {
            parent: screen
            translate: screen.tr
            lowMemory: screen.lowMemoryProfile
            onInputActivity: screen.popupInputActivity()
            onClosed: Qt.callLater(() => {
                if (photoViewerLoader.item && !photoViewerLoader.item.visible)
                    photoViewerLoader.requested = false
            })
        }
    }
    Loader {
        id: sessionIntroduction
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function begin(sessionId) {
            requested = true
            if (item) {
                item.startedSessionId = sessionId
                item.open()
            }
        }

        function close() {
            if (item) item.close()
        }

        sourceComponent: SessionIntroduction {
            parent: Overlay.overlay
            translate: screen.tr
            activeSessionId: screen.state.session_id
            targets: [toolbar, composerDock, artworkPlayback, screen.introductionNavigationTarget]
            onClosed: Qt.callLater(() => {
                if (!sessionIntroduction.panelVisible) sessionIntroduction.requested = false
            })
        }
    }
    component RequestedMomentChoice: GlassButton {
        id: row
        property string choiceIcon: ""
        property var subjectDetails: []
        property string reason: ""
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredWidth: momentChoices.minimumCardWidth
        Layout.alignment: Qt.AlignTop
        implicitHeight: Math.max(68, contentItem.implicitHeight + topPadding + bottomPadding)
        opacity: 1
        Accessible.name: [text].concat(subjectDetails, [reason]).filter(line => !!line).join(", ")
        contentItem: RowLayout {
            spacing: 12
            FeatureIcon {
                objectName: "requestedMomentChoiceIcon"
                iconName: row.choiceIcon
                iconColor: row.enabled ? BrandTheme.colors.text : BrandTheme.colors.muted
                gradientColors: row.enabled ? [
                    MoodTheme.moodColor(screen.state.mood, "gradientStart"),
                    MoodTheme.moodColor(screen.state.mood, "gradientMid"),
                    MoodTheme.moodColor(screen.state.mood, "gradientEnd")
                ] : []
                Layout.alignment: Qt.AlignVCenter
                Layout.preferredWidth: 32
                Layout.preferredHeight: 32
                Accessible.ignored: true
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 4
                Text {
                    objectName: "requestedMomentChoiceTitle"
                    text: row.text
                    textFormat: Text.PlainText
                    font: row.font
                    color: row.enabled ? BrandTheme.colors.text : BrandTheme.colors.muted
                    horizontalAlignment: Text.AlignLeft
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                Repeater {
                    model: row.subjectDetails.concat(row.reason ? [row.reason] : [])
                    delegate: Text {
                        required property string modelData
                        text: modelData
                        textFormat: Text.PlainText
                        font.pixelSize: 17
                        color: BrandTheme.colors.muted
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                }
            }
        }
    }
    component MomentsScrollView: ScrollView {
        id: scroll
        Layout.fillWidth: true
        Layout.preferredHeight: contentHeight
        Layout.fillHeight: true
        contentWidth: availableWidth
        clip: true
        TapHandler {
            onPressedChanged: if (pressed) screen.popupInputActivity()
        }
        Connections {
            target: scroll.contentItem
            function onDraggingChanged() {
                if (target.dragging) screen.popupInputActivity()
            }
            function onContentYChanged() {
                if (target.dragging) screen.popupInputActivity()
            }
        }
    }
    Loader {
        id: momentsPopup
        objectName: "sessionRequestedMomentsLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        readonly property bool panelOpened: !!item && item.opened
        active: !screen.lowMemoryProfile || requested
        sourceComponent: RequestedMomentsPopup { parent: screen }

        function openFrom(avatar) {
            if (!screen.momentsMenuAvailable) return
            requested = true
            if (!item || !item.openFrom(avatar)) requested = panelVisible
        }

        function close() {
            if (panelVisible) item.close()
        }
    }
    component RequestedMomentsPopup: GlassPopup {
        id: momentsPanel
        objectName: "sessionRequestedMomentsPanel"
        property Item opener: null
        readonly property bool showingForYou: !!screen.owner && screen.owner.forYouDetailOpen === true
        readonly property bool forYouAvailable: !!screen.owner && screen.owner.forYouAvailable === true
        property string manuallyHeldScope: ""
        readonly property var detail: screen.requestedMomentPresentation
        readonly property bool pending: detail.state === "pending" || detail.state === "cancelling"
        readonly property string resultId: (detail.card || {}).moment_id || ""
        readonly property string readingScope: resultId ? detail.generation + ":" + resultId : ""
        readonly property bool manualReadingHeld: !!readingScope && readingScope === manuallyHeldScope
        readonly property bool readingHeld: opened && !showingForYou && resultId.length > 0
            && (manualReadingHeld || contentDeletePanel.visible || (momentsScroll.contentItem && momentsScroll.contentItem.moving)
                || (requestedCard.item && requestedCard.item.impressionExpanded) || photoViewerLoader.holdsRequestedResult)
        readonly property bool resultInViewport: {
            const card = requestedCard.item
            const viewport = momentsScroll.contentItem
            if (!opened || !screen.liveViewOpen || !card || !card.visible || !viewport || !viewport.visible)
                return false
            const origin = requestedCard.parent.mapToItem(viewport.contentItem,
                requestedCard.x + card.x, requestedCard.y + card.y)
            const width = Math.min(origin.x + card.width, viewport.contentX + viewport.width)
                - Math.max(origin.x, viewport.contentX)
            const height = Math.min(origin.y + card.height, viewport.contentY + viewport.height)
                - Math.max(origin.y, viewport.contentY)
            return width > 0 && height > 0 && width * height >= card.width * card.height * 0.01
        }
        readonly property var readingPresentation: resultId ? {
            moment: resultId, generation: detail.generation, visible: resultInViewport, held: readingHeld
        } : null
        onReadingScopeChanged: manuallyHeldScope = ""
        onReadingPresentationChanged: {
            const current = readingPresentation
            if (current) Qt.callLater(function() {
                if (readingPresentation === current && screen.requestedMoments)
                    screen.requestedMoments.setReadingPresentation(current.moment, current.generation,
                        current.visible, current.held)
            })
        }
        x: (screen.width - width) / 2
        y: (screen.height - height) / 2
        width: Math.min(screen.width - 32, 660)
        height: Math.min(screen.height - 32, contentItem.implicitHeight + 2 * padding)
        padding: screen.compact ? 16 : 24
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        background: GlassSurface { elevated: true }
        function choiceIcon(type) {
            switch (type) {
            case "artist_story":
            case "artist_discovery": return "persona"
            case "album_story":
            case "album_continuity": return "disc"
            case "shared_producer":
            case "producer_recommendation":
            case "recording_story": return "control"
            case "music_origin": return "search"
            case "dj_bulletin": return "newspaper"
            default: return "music"
            }
        }
        function openFrom(avatar) {
            const momentsOpened = screen.requestedMoments && screen.requestedMoments.open()
            if (!momentsOpened && !forYouAvailable) return false
            opener = avatar
            open()
            return true
        }
        function returnFromForYou() {
            if (screen.owner) screen.owner.closeForYou()
            if (forYouChoice.visible) forYouChoice.forceActiveFocus(Qt.PopupFocusReason)
        }
        onForYouAvailableChanged: if (!forYouAvailable && showingForYou) returnFromForYou()
        onDetailChanged: {
            if (opened && !forYouAvailable && (!detail.state || detail.state === "expired")) Qt.callLater(function() {
                if (momentsPanel.opened && !forYouAvailable
                    && (!momentsPanel.detail.state || momentsPanel.detail.state === "expired"))
                    momentsPanel.close()
            })
        }
        onClosed: {
            if (showingForYou) returnFromForYou()
            manuallyHeldScope = ""
            if (screen.requestedMoments) screen.requestedMoments.close()
            if (opener && opener.visible && screen.momentsMenuAvailable)
                opener.forceActiveFocus(Qt.PopupFocusReason)
            opener = null
            Qt.callLater(() => {
                if (!momentsPopup.panelVisible) momentsPopup.requested = false
            })
        }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                GlassButton {
                    id: forYouBack
                    objectName: "sessionForYouBack"
                    visible: momentsPanel.showingForYou
                    iconName: "back"
                    Accessible.name: screen.tr("session_for_you_back")
                    Layout.preferredWidth: 48
                    Layout.preferredHeight: 48
                    onClicked: momentsPanel.returnFromForYou()
                }
                Text {
                    Layout.fillWidth: true
                    text: screen.tr(momentsPanel.showingForYou ? "session_for_you_title" : "ask_moments_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 26; font.bold: true
                    textFormat: Text.PlainText
                    Accessible.role: Accessible.Heading
                }
                GlassButton {
                    objectName: "closeRequestedMoments"
                    visible: !momentsPanel.showingForYou
                    iconName: "close"
                    Accessible.name: screen.tr("close")
                    onClicked: momentsPanel.close()
                }
            }
            MomentsScrollView {
                visible: momentsPanel.showingForYou
                SessionForYouCard {
                    width: parent.width
                    offer: screen.owner ? screen.owner.forYouOffer : ({})
                    loading: !!screen.owner && screen.owner.forYouLoading === true
                    compact: screen.compact
                    translate: screen.tr
                    onActionRequested: function(operation, actionId) {
                        screen.owner.forYouAction(offer.offer_id, operation, actionId)
                    }
                }
            }
            MomentsScrollView {
                id: momentsScroll
                visible: !momentsPanel.showingForYou
                ColumnLayout {
                    width: momentsScroll.availableWidth
                    spacing: 10
                    Text {
                        objectName: "requestedMomentOfflineMessage"
                        Layout.fillWidth: true
                        visible: screen.connectionOffline
                            && (momentsPanel.detail.state === "choices" || momentsPanel.pending
                                || !!momentsPanel.detail.can_reload_choices)
                        text: screen.tr("session_connection_offline")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 19
                        wrapMode: Text.WordWrap
                        Accessible.role: Accessible.StatusBar
                    }
                    ColumnLayout {
                        objectName: "requestedMomentSubjectContext"
                        Layout.fillWidth: true
                        visible: momentsPanel.detail.state === "choices" && subjectFacts.count > 0
                        spacing: 6
                        Repeater {
                            id: subjectFacts
                            model: {
                                const context = momentsPanel.detail.subject_context || {}
                                return [
                                    {key: "artist", value: context.artist, icon: ""},
                                    {key: "album", value: context.album, icon: "disc"},
                                    {key: "track_title", value: context.track_title, icon: "music"}
                                ].filter(fact => !!fact.value)
                            }
                            RowLayout {
                                id: factRow
                                required property var modelData
                                readonly property bool artist: modelData.key === "artist"
                                Layout.fillWidth: true
                                spacing: 8
                                FeatureIcon {
                                    visible: !!factRow.modelData.icon
                                    iconName: factRow.modelData.icon
                                    iconColor: BrandTheme.colors.muted
                                    Layout.preferredWidth: 18
                                    Layout.preferredHeight: 18
                                    Layout.alignment: Qt.AlignTop
                                    Accessible.ignored: true
                                }
                                Text {
                                    objectName: "requestedMomentSubject-" + factRow.modelData.key
                                    text: factRow.modelData.value
                                    color: factRow.artist ? BrandTheme.colors.text : BrandTheme.colors.muted
                                    font.bold: factRow.artist
                                    font.pixelSize: factRow.artist ? 22 : 19
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                }
                            }
                        }
                    }
                    Text {
                        objectName: "requestedMomentNoChoices"
                        Layout.fillWidth: true
                        visible: momentsPanel.detail.state === "choices" && !momentsPanel.detail.choices.length
                            && !momentsPanel.forYouAvailable
                        text: screen.tr("ask_moments_no_choices")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 19
                        wrapMode: Text.Wrap
                    }
                    GridLayout {
                        id: momentChoices
                        objectName: "requestedMomentChoices"
                        visible: momentsPanel.forYouAvailable
                            || (momentsPanel.detail.state === "choices" && !!momentsPanel.detail.choices.length)
                        Layout.fillWidth: true
                        columns: !screen.compact && width >= 2 * minimumCardWidth + columnSpacing ? 2 : 1
                        readonly property int minimumCardWidth: 230
                        columnSpacing: 10
                        rowSpacing: 10
                        uniformCellWidths: true
                        RequestedMomentChoice {
                            id: forYouChoice
                            objectName: "sessionRequestedMomentForYou"
                            visible: momentsPanel.forYouAvailable
                            enabled: !screen.connectionOffline
                            text: screen.tr("session_for_you_title")
                            choiceIcon: "music"
                            onClicked: if (screen.owner.openForYou()) {
                                forYouBack.forceActiveFocus(Qt.PopupFocusReason)
                            }
                        }
                        Repeater {
                            model: momentsPanel.detail.state === "choices" ? momentsPanel.detail.choices : []
                            delegate: RequestedMomentChoice {
                                required property var modelData
                                reason: modelData.available ? "" : modelData.reason || screen.tr("ask_moments_unavailable")
                                subjectDetails: {
                                    const context = momentsPanel.detail.subject_context || {}
                                    const header = [context.artist, context.album, context.track_title]
                                    return [modelData.subject_title, modelData.subject_subtitle]
                                        .filter((line, index, lines) => !!line && line !== modelData.title && !header.includes(line)
                                            && lines.indexOf(line) === index)
                                }
                                objectName: "sessionRequestedMoment-" + modelData.type_id
                                enabled: modelData.available && !screen.connectionOffline
                                text: modelData.title
                                choiceIcon: momentsPanel.choiceIcon(modelData.type_id)
                                onClicked: screen.requestedMoments.choose(modelData.type_id)
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: statusMessage.text.length > 0
                        spacing: 10
                        BrandBusyIndicator {
                            objectName: "requestedMomentProgress"
                            visible: momentsPanel.detail.state === "loading"
                                || (momentsPanel.pending && !momentsPanel.detail.outcome_unknown)
                            running: visible
                            Layout.preferredWidth: 30
                            Layout.preferredHeight: 30
                            Accessible.ignored: true
                        }
                        Text {
                            id: statusMessage
                            objectName: "requestedMomentStatusMessage"
                            Layout.fillWidth: true
                            text: {
                                const detail = momentsPanel.detail
                                if (!detail.state || detail.state === "choices" || (detail.card && detail.card.moment_id)) return ""
                                if (detail.outcome_unknown) return screen.tr("ask_moments_outcome_unknown")
                                if (detail.state === "cancelling") return screen.tr("ask_moments_cancelling")
                                const fallbackKeys = {
                                    loading: "ask_moments_loading_choices",
                                    pending: "ask_moments_pending",
                                    cancelled: "ask_moments_cancelled",
                                    choice_expired: "ask_moments_choice_expired",
                                    not_found: "ask_moments_no_result",
                                    temporarily_unavailable: "ask_moments_temporarily_unavailable",
                                    denied: "ask_moments_denied",
                                    https_required: "ask_moments_secure_connection"
                                }
                                return detail.message || screen.tr(fallbackKeys[detail.state] || "ask_moments_unavailable")
                            }
                            color: BrandTheme.colors.text
                            font.pixelSize: 21
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            Accessible.role: Accessible.StatusBar
                        }
                    }
                    Loader {
                        id: requestedCard
                        Layout.fillWidth: true
                        active: !!momentsPanel.detail.card && !!momentsPanel.detail.card.moment_id
                        visible: active
                        sourceComponent: LiveMomentCard {
                            modelData: momentsPanel.detail.card || ({})
                            requestedResult: true
                        }
                    }
                    Text {
                        objectName: "requestedMomentRetention"
                        readonly property var card: momentsPanel.detail.card || ({})
                        readonly property string retention: card.retention || ""
                        readonly property bool hasBulletinHeadlines: card.private_bulletin_headlines === true
                        visible: text.length > 0
                        text: retention === "not_retained" && !hasBulletinHeadlines ? screen.tr("ask_moments_not_retained") : ""
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }
            GlassButton {
                objectName: "keepReadingRequestedMoment"
                property string pressedScope: ""
                visible: !momentsPanel.showingForYou && momentsPanel.resultId.length > 0
                checked: momentsPanel.manualReadingHeld
                text: screen.tr(checked ? "ask_moments_release_reading" : "ask_moments_keep_reading")
                wrapText: true
                Layout.fillWidth: true
                onPressed: pressedScope = momentsPanel.readingScope
                onCanceled: pressedScope = ""
                onClicked: {
                    if (pressedScope && pressedScope === momentsPanel.readingScope)
                        momentsPanel.manuallyHeldScope = checked ? "" : pressedScope
                    pressedScope = ""
                }
            }
            GlassButton {
                objectName: "refreshRequestedMomentChoices"
                visible: !momentsPanel.showingForYou && !!momentsPanel.detail.can_reload_choices
                enabled: !screen.connectionOffline
                text: screen.tr("ask_moments_refresh_choices")
                Layout.fillWidth: true
                onClicked: screen.requestedMoments.reloadChoices()
            }
            GlassButton {
                objectName: "checkRequestedMomentStatus"
                visible: !momentsPanel.showingForYou && !!momentsPanel.detail.can_check_status
                enabled: !momentsPanel.detail.checking_status
                busy: !!momentsPanel.detail.checking_status
                opacity: enabled || busy ? 1 : 0.4
                text: screen.tr("ask_moments_check_status")
                Layout.fillWidth: true
                onClicked: screen.requestedMoments.checkStatus()
            }
            GlassButton {
                objectName: "cancelRequestedMoment"
                visible: !momentsPanel.showingForYou && momentsPanel.pending
                enabled: momentsPanel.detail.state === "pending" && !screen.connectionOffline
                text: screen.tr("cancel")
                Layout.fillWidth: true
                onClicked: screen.requestedMoments.cancel()
            }
        }
    }
    Loader {
        id: composerLoader
        objectName: "sessionComposerLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        property bool keyboardShifted: false
        property bool keyboardNumbers: false
        property bool keyboardAccents: false
        property var draftCursor: null
        active: !screen.lowMemoryProfile || requested
        sourceComponent: SessionComposerPopup { parent: screen }

        function open() {
            requested = true
            if (item) item.open()
        }

        function close() {
            if (panelVisible) item.close()
        }
    }
    component SessionComposerPopup: GlassPopup {
        id: composerPanel
        objectName: "sessionComposerPanel"
        property bool keyboardVisible: true
        property bool examplesOpen: false
        function clearInput() { composeInput.clear() }
        function closeExamples() {
            if (!examplesOpen) return
            examplesOpen = false
            screen.backend.closeAskDjHelp()
        }
        x: screen.compact ? 8 : 16
        y: screen.height - height - 8
        width: screen.width - 2 * x
        height: Math.min(screen.height - 16, contentItem.implicitHeight + 2 * padding)
        padding: screen.compact ? 12 : 20
        modal: true; dim: false
        onOpened: {
            keyboardVisible = true
            composeInput.text = screen.draft
            composeInput.forceActiveFocus()
            const cursor = composerLoader.draftCursor
            if (cursor && cursor.revision === screen.draftEditRevision)
                composeInput.cursorPosition = cursor.position
        }
        onClosed: {
            closeExamples()
            composerLoader.draftCursor = {
                revision: screen.draftEditRevision,
                position: composeInput.cursorPosition
            }
            Qt.callLater(() => {
                if (!composerLoader.panelVisible) composerLoader.requested = false
            })
        }
        Connections {
            target: screen.backend
            function onAskDjHelpSelected(text, placeholder, revision) {
                if (!composerPanel.examplesOpen || !screen.liveViewOpen || !screen.state.composer_available
                        || screen.owner.busy || screen.owner.questionBusy || screen.state.selection.kind
                        || revision !== screen.draftEditRevision || composeInput.text !== "") return
                composerPanel.closeExamples()
                composeInput.text = text
                if (!placeholder) {
                    screen.submitQuestion()
                    return
                }
                const start = text.indexOf(placeholder)
                composerPanel.keyboardVisible = true
                composeInput.forceActiveFocus()
                composeInput.select(start, start + placeholder.length)
            }
            function onAskDjSuggestionSelected(text, revision) {
                if (!composerPanel.examplesOpen || !screen.liveViewOpen || !screen.state.composer_available
                        || screen.owner.busy || screen.owner.questionBusy || screen.state.selection.kind
                        || revision !== screen.draftEditRevision || composeInput.text !== "") return
                composerPanel.closeExamples()
                composeInput.text = text
                composeInput.forceActiveFocus()
                composeInput.cursorPosition = text.length
            }
        }
        background: GlassSurface { elevated: true }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: screen.tr("session_question_title")
                    color: BrandTheme.colors.text
                    font.bold: true; font.pixelSize: 25
                    textFormat: Text.PlainText; Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "sessionAskDjHelpToggle"
                    iconName: "info"; tertiary: true
                    Accessible.name: screen.tr("ask_dj_example_questions")
                    enabled: screen.liveViewOpen && screen.state.composer_available && !screen.state.selection.kind
                    onClicked: {
                        if (composerPanel.examplesOpen) {
                            composerPanel.closeExamples()
                        } else {
                            composerPanel.keyboardVisible = false
                            composerPanel.examplesOpen = true
                        }
                    }
                }
            }
            Loader {
                visible: composerPanel.examplesOpen
                active: !screen.lowMemoryProfile || composerPanel.examplesOpen
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(340, screen.height * 0.36)
                sourceComponent: AskDjExamples {
                    objectName: "sessionAskDjHelpPanel"
                    refreshContext: visible && composerPanel.opened && screen.liveViewOpen && !screen.connectionOffline
                        && !screen.backend.versionMismatchVisible && screen.state.composer_available && !screen.state.selection.kind
                        && (screen.backend.demoMode || (screen.backend.backendAvailable && screen.backend.musicBackendAvailable))
                        ? JSON.stringify([screen.composerContext, screen.backend.language, screen.backend.musicBackendId,
                            screen.state.playback.item_id, screen.state.playback.state, screen.state.playback.title,
                            screen.state.playback.artist, screen.state.playback.album, screen.state.playback.source_url,
                            screen.state.mood, screen.state.persona, screen.state.presence]) : ""
                    backend: screen.backend
                    canChoose: !screen.owner.busy && !screen.owner.questionBusy
                        && !screen.state.selection.kind && composeInput.text === ""
                    onActivity: screen.popupInputActivity()
                    onRefreshRequested: screen.backend.openSessionAskDjHelp()
                    onCloseRequested: composerPanel.closeExamples()
                    onExampleChosen: entryId => screen.backend.selectAskDjHelp(entryId, screen.draftEditRevision)
                    onSuggestionChosen: entryId => screen.backend.selectAskDjSuggestion(entryId, screen.draftEditRevision)
                }
            }
            ContributionSelection {
                visible: !!screen.state.selection.kind
                Layout.fillWidth: true
                preview: screen.state.selection_preview || ({})
                previewObjectName: "sessionSelectedContributionPreview"
                translate: screen.tr
                onInputActivity: screen.popupInputActivity()
                onCleared: screen.owner.clearSelection()
            }
            TextField {
                id: composeInput
                objectName: "sessionComposerInput"
                Layout.fillWidth: true; Layout.minimumHeight: screen.compact ? 58 : 96
                placeholderText: screen.tr("session_question_placeholder")
                Accessible.name: screen.tr("session_question_placeholder")
                maximumLength: 4000; selectByMouse: true; font.pixelSize: screen.compact ? 22 : 30
                onTextChanged: screen.draft = text
                onAccepted: screen.submitQuestion()
                TapHandler {
                    onTapped: {
                        screen.popupInputActivity()
                        composerPanel.keyboardVisible = true
                    }
                }
                Keys.onPressed: function(event) {
                    if (inputMethodComposing || (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter)) return
                    const modifiers = event.modifiers & (Qt.ControlModifier | Qt.MetaModifier | Qt.AltModifier | Qt.ShiftModifier)
                    event.accepted = true
                    if (modifiers === Qt.ShiftModifier)
                        composerKeyboard.insertKey("\n")
                    else if ((!modifiers || modifiers === Qt.ControlModifier) && !event.isAutoRepeat)
                        screen.submitQuestion()
                }
            }
            TouchKeyboard {
                id: composerKeyboard
                objectName: "sessionComposerKeyboard"
                lazyKeys: screen.lowMemoryProfile
                shifted: composerLoader.keyboardShifted
                numbers: composerLoader.keyboardNumbers
                accents: composerLoader.keyboardAccents
                onShiftedChanged: composerLoader.keyboardShifted = shifted
                onNumbersChanged: composerLoader.keyboardNumbers = numbers
                onAccentsChanged: composerLoader.keyboardAccents = accents
                visible: composerPanel.keyboardVisible && !composerPanel.examplesOpen
                docked: true
                keyHeight: screen.compact ? 44 : Math.max(44, Math.min(88, Math.floor(screen.height / 10)))
                keyFontSize: screen.compact ? 19 : 30
                keyGap: screen.compact ? 4 : 8
                Layout.fillWidth: true; target: composeInput; backend: screen.backend
                submitIcon: "send"; submitLabel: screen.tr("session_send")
                onActivity: screen.popupInputActivity()
                onSubmitted: screen.submitQuestion()
                onDismissed: composerPanel.keyboardVisible = false
            }
            RowLayout {
                visible: !composerPanel.keyboardVisible
                Layout.fillWidth: true
                GlassButton { text: screen.tr("close"); onClicked: composerPanel.close() }
                Item { Layout.fillWidth: true }
                GlassButton { text: screen.tr("session_send"); iconName: "send"; primary: true; enabled: !screen.owner.busy && !screen.owner.questionBusy && composeInput.text.trim().length > 0; onClicked: screen.submitQuestion() }
            }
        }
    }
    Item {
        id: activeSearchHost
        objectName: "activeSessionInlineSearch"
        visible: searchPanel.inlineOpen
        z: 25
        anchors.top: toolbar.bottom
        anchors.topMargin: historyScroll.restingTopMargin
        anchors.left: parent.left; anchors.right: parent.right
        anchors.leftMargin: 20; anchors.rightMargin: 20
        anchors.bottom: parent.bottom; anchors.bottomMargin: 132
    }
    GlassPopup {
        id: searchPanel
        objectName: "sessionSearchPanel"
        property bool inlineOpen: false
        readonly property bool showing: inlineOpen || visible
        readonly property bool inlineFiltering: inlineOpen && !!searchInput.text.trim()
        property var priorInlineReading: null
        function openSearch(touchKeyboard) {
            if (!screen.searchAvailable) return
            openTouchKeyboard = touchKeyboard
            keyboardVisible = touchKeyboard && !searchInput.text.length
            if (screen.liveViewOpen && !screen.historical) {
                if (!inlineOpen) {
                    screen.rememberFlow()
                    priorInlineReading = {context: screen.composerContext, anchor: screen.flowReturn,
                                          y: historyScroll.contentItem.contentY}
                    screen.clearFlowReturn()
                    inlineOpen = true
                }
                screen.stopSubmittedQuestionFollowing()
            } else open()
            searchInput.forceActiveFocus()
        }
        function closeSearch(restoreReading = true) {
            if (!inlineOpen) { close(); return }
            const saved = priorInlineReading
            priorInlineReading = null
            inlineOpen = false
            closedSearch(true)
            if (restoreReading && saved && saved.context === screen.composerContext && screen.liveViewOpen) {
                screen.clearFlowReturn()
                screen.flowReturn = saved.anchor
                flowReturnRestore.fallbackOffset = saved.y
                flowReturnRestore.restart()
            }
        }
        function openMatch(row) {
            if (!inlineOpen) { screen.owner.openEntry(row.session_id, row.entry_id); return }
            if (!matchingQuery || row.session_id !== screen.state.session_id
                    || !priorInlineReading || priorInlineReading.context !== screen.composerContext) return
            const ix = findMatchIndex(row.entry_id, -1)
            if (ix < 0) return
            keyboardVisible = false
            if (!screen.owner.retainedFlowAnchor(row.session_id, row.entry_id).present) {
                revealMatch(ix)
                return
            }
            closeSearch(false)
            screen.clearFlowReturn()
            screen.flowReturn = {session: row.session_id, profile: screen.scopeProfileId,
                                 id: row.entry_id, kind: "conversation", offset: 0}
            flowReturnRestore.restart()
        }
        readonly property bool showsHistoryBack: screen.historical && !screen.currentHistory && !!screen.state.timeline.session
        onVisibleChanged: if (visible) screen.stopSubmittedQuestionFollowing()
        property bool keyboardVisible: false
        property bool openTouchKeyboard: true
        property bool keyboardDismissalDrag: false
        property bool restoreControlFocus: false
        property string selectedMatchId: ""
        property var pendingArchiveMatch: null
        property string typedSearchQuery: ""
        readonly property bool searchInProgress: !!typedSearchQuery || screen.searchRefreshPending || screen.owner.searchBusy
        readonly property var result: screen.archiveSearchAvailable ? screen.owner.archiveSearchState : screen.state.search
        readonly property var matches: screen.archiveSearchAvailable ? (result.sessions || []) : (result.matches || [])
        readonly property string searchError: result.error || screen.state.error
        readonly property bool matchingQuery: !!result.query && result.query === searchInput.text.trim()
            && (screen.archiveSearchAvailable || result.session_id === screen.searchTarget)
        readonly property bool hasSearchResults: matchingQuery && !searchError
            && (screen.archiveSearchAvailable ? "sessions" in result : "matches" in result)
        readonly property int selectedMatchIndex: matches.findIndex(function(row) { return matchId(row) === selectedMatchId })
        readonly property bool noMatches: matchingQuery && result.complete === true
            && matches.length === 0 && !searchInProgress && !screen.owner.busy && !searchError
        function matchId(row) { return screen.archiveSearchAvailable ? row.session_id : row.entry_id }
        function findMatchIndex(id, fallbackIndex) {
            const index = matches.findIndex(row => matchId(row) === id)
            return index >= 0 || fallbackIndex < 0 ? index : Math.min(fallbackIndex, matches.length - 1)
        }
        onMatchesChanged: {
            if (selectedMatchId && selectedMatchIndex < 0)
                selectedMatchId = ""
            if (screen.searchReturn && screen.archiveSearchAvailable)
                Qt.callLater(screen.scheduleArchiveSearchPosition)
            else if (screen.archiveSearchAvailable && !pendingArchiveMatch && !selectedMatchId
                    && matches.length && result.query === searchInput.text.trim())
                selectedMatchId = matchId(matches[0])
        }
        onResultChanged: if (pendingArchiveMatch) Qt.callLater(restoreArchiveMatch)
        onHasSearchResultsChanged: if (pendingArchiveMatch && hasSearchResults) Qt.callLater(restoreArchiveMatch)
        function resetSearch(preserveArchiveResults = false) {
            cancelTypedSearch()
            selectedMatchId = ""
            pendingArchiveMatch = null
            screen.archiveSearchHandoff = null
            screen.owner.clearSearch()
            if (!preserveArchiveResults) screen.owner.clearArchiveSearch()
        }
        function cancelTypedSearch() {
            typedSearchQuery = ""
            typedSearch.stop()
        }
        function editSearch() {
            const query = searchInput.text.trim()
            if (query && (query === typedSearchQuery || matchingQuery)) return
            resetSearch(inlineOpen)
            if (screen.searchAvailable && query) {
                typedSearchQuery = query
                scheduleTypedSearch()
            }
        }
        function scheduleTypedSearch() {
            if (typedSearchQuery && !typedSearch.running)
                typedSearch.start()
        }
        Timer {
            id: typedSearch
            interval: screen.archiveSearchAvailable ? 350 : 300
            onTriggered: {
                if (!searchPanel.showing || !screen.searchAvailable
                        || searchPanel.typedSearchQuery !== searchInput.text.trim()) searchPanel.cancelTypedSearch()
                else if (!screen.owner.busy) screen.searchNow()
            }
        }
        function moveMatch(delta) {
            const count = matches.length
            if (!matchingQuery || !count) return false
            if (delta > 0 && moreMatchesAvailable && selectedMatchIndex === count - 1) {
                loadMoreMatches()
                return true
            }
            const index = selectedMatchIndex < 0 ? (delta < 0 ? count - 1 : 0)
                : (selectedMatchIndex + delta + count) % count
            if (!revealMatch(index)) return false
            if (delta > 0 && index >= count - 3) loadMoreMatches()
            return true
        }
        function loadMoreMatches() {
            if (!canLoadMoreMatches) return
            screen.rememberSearch()
            screen.owner.moreSearch()
        }
        readonly property bool moreMatchesAvailable: !screen.archiveSearchAvailable && matchingQuery
            && !!result.next_cursor && !screen.state.search_limit_reached && !searchError
        readonly property bool canLoadMoreMatches: moreMatchesAvailable && !searchInProgress && !screen.owner.busy
        readonly property bool canPrefetchMatches: showing && canLoadMoreMatches && matches.length < 100
        onCanPrefetchMatchesChanged: if (canPrefetchMatches) Qt.callLater(prefetchMatches)
        function prefetchMatches() {
            if (!canPrefetchMatches) return
            screen.rememberSearch()
            screen.owner.prefetchSearch()
        }
        function restoreArchiveMatch() {
            if (!pendingArchiveMatch || !showing || !screen.archiveSearchAvailable || !hasSearchResults) return
            const index = findMatchIndex(pendingArchiveMatch.sessionId, pendingArchiveMatch.index)
            const sameSession = index >= 0 && matchId(matches[index]) === pendingArchiveMatch.sessionId
            if (index < 0 || revealMatch(index, sameSession ? pendingArchiveMatch.offset : 0))
                pendingArchiveMatch = null
        }
        function revealMatch(index, offset = 0) {
            const card = (screen.archiveSearchAvailable ? archiveSearchRows : searchRows).itemAt(index)
            if (!card) return false
            selectedMatchId = matchId(card.modelData)
            var flick = searchScroll.contentItem
            flick.cancelFlick()
            searchPosition.stop()
            var top = flick.contentY + card.mapToItem(flick, 0, 0).y - offset
            flick.contentY = searchScroll.insetBounds.clamp(top)
            screen.rememberSearch()
            return true
        }
        readonly property int bodyMargin: keyboardVisible ? 20 : 0
        function submitSearch() {
            if (screen.owner.busy || !searchInput.text.trim().length) return
            keyboardVisible = false
            screen.searchNow()
        }
        function activateSearchButton() {
            if (!screen.backend.demoMode && !screen.archiveSearchAvailable && hasSearchResults) {
                keyboardVisible = false
                screen.refreshSearchResults()
            } else submitSearch()
        }
        function acceptSearchInput() {
            if (moveMatch(1) || noMatches) {
                keyboardVisible = false
                return
            }
            submitSearch()
        }
        function closeAndRestoreFocus() {
            restoreControlFocus = true
            closeSearch()
        }
        function finishKeyboardDismissalDrag() {
            if (!searchScroll.contentItem.dragging) keyboardDismissalDrag = false
        }
        onOpened: keyboardVisible = openTouchKeyboard && !searchInput.text.length
        onClosed: closedSearch()
        function closedSearch(preserveArchive = false) {
            keyboardVisible = false
            keyboardDismissalDrag = false
            searchScrollGestures.pageDrag = null
            screen.cancelSearchRead()
            searchInput.clear()
            resetSearch(preserveArchive || !!screen.pendingArchiveSearchReturn)
            if (screen.pendingArchiveSearchReturn) Qt.callLater(screen.restoreArchiveSearch)
            else if (restoreControlFocus) Qt.callLater(screen.restoreSearchControlFocus)
            restoreControlFocus = false
        }
        x: keyboardVisible ? 0 : 16
        y: toolbar.y + toolbar.height + 8
        width: screen.width - 2 * x
        height: keyboardVisible ? screen.height - y : Math.min(screen.height - y - 126, 760)
        padding: keyboardVisible ? 0 : 20
        topPadding: 20
        modal: true; dim: false
        background: GlassSurface { elevated: true }
        contentItem: Item { id: archiveSearchHost }
    }
    ColumnLayout {
        id: searchContent
        parent: searchPanel.inlineOpen ? activeSearchHost : archiveSearchHost
        anchors.fill: parent
        spacing: 12
        RowLayout {
                id: activeSearchHeader
                Layout.fillWidth: true
                Layout.leftMargin: searchPanel.bodyMargin; Layout.rightMargin: searchPanel.bodyMargin
                HistoryBackButton { visible: searchPanel.showsHistoryBack }
                Keys.onUpPressed: function(event) { event.accepted = searchPanel.moveMatch(-1) }
                Keys.onDownPressed: function(event) { event.accepted = searchPanel.moveMatch(1) }
                Keys.onEscapePressed: searchPanel.closeAndRestoreFocus()
                TextField {
                    id: searchInput
                    objectName: "sessionSearchInput"
                    placeholderText: screen.searchLabel
                    maximumLength: 200; font.pixelSize: 21
                    Layout.fillWidth: true; Layout.minimumHeight: 52
                    background: GlassSurface { radius: 20; interactive: true; focused: searchInput.activeFocus }
                    Accessible.name: screen.searchLabel
                    selectByMouse: true
                    onTextEdited: searchPanel.editSearch()
                    TapHandler {
                        onTapped: {
                            searchPanel.keyboardVisible = true
                            if (!searchPanel.inlineOpen) screen.popupInputActivity()
                        }
                    }
                    onAccepted: searchPanel.acceptSearchInput()
                }
                GlassButton {
                    objectName: "sessionSearchSubmit"
                    iconName: searchPanel.searchInProgress ? "" : searchPanel.hasSearchResults ? "refresh" : "search"
                    Accessible.name: searchPanel.hasSearchResults ? screen.tr("session_archive_refresh_search") : screen.searchLabel
                    implicitWidth: 56
                    enabled: !screen.owner.busy && !screen.searchRefreshPending && searchInput.text.trim().length > 0
                    onClicked: searchPanel.activateSearchButton()
                    BrandBusyIndicator {
                        objectName: "sessionSearchProgress"
                        anchors.centerIn: parent
                        width: 28
                        height: width
                        visible: searchPanel.searchInProgress
                        running: visible
                        Accessible.name: screen.tr("loading")
                    }
                }
                Text {
                    objectName: "sessionSearchMatchCount"
                    visible: searchPanel.matchingQuery && (searchPanel.matches.length > 0 || searchPanel.noMatches)
                    text: searchPanel.selectedMatchIndex < 0 ? String(searchPanel.matches.length)
                        : (searchPanel.selectedMatchIndex + 1) + " / " + searchPanel.matches.length
                    color: BrandTheme.colors.muted; font.pixelSize: 17
                }
                GlassButton {
                    objectName: "sessionSearchPreviousMatch"
                    iconName: "arrow_up"; Accessible.name: screen.tr("session_search_previous_match")
                    enabled: searchPanel.matchingQuery && searchPanel.matches.length > 0
                    onClicked: searchPanel.moveMatch(-1)
                }
                GlassButton {
                    objectName: "sessionSearchNextMatch"
                    iconName: "arrow_down"; Accessible.name: screen.tr("session_search_next_match")
                    enabled: searchPanel.matchingQuery && searchPanel.matches.length > 0
                    onClicked: searchPanel.moveMatch(1)
                }
                GlassButton {
                    objectName: "sessionSearchClose"
                    text: searchPanel.inlineOpen && screen.compact ? "" : screen.tr("close_search")
                    iconName: searchPanel.inlineOpen && screen.compact ? "close" : ""
                    Accessible.name: screen.tr("close_search")
                    onClicked: searchPanel.closeAndRestoreFocus()
                }
            }
            RowLayout {
                Layout.leftMargin: searchPanel.bodyMargin; Layout.rightMargin: searchPanel.bodyMargin
                Layout.fillWidth: true
                visible: searchPanel.searchError.length > 0
                spacing: 12
                Text {
                    objectName: "sessionSearchErrorMessage"
                    text: screen.tr(searchPanel.searchError === "uncertain" ? "session_uncertain"
                        : (searchPanel.searchError === "profile_unavailable" || searchPanel.searchError === "profile_required")
                        ? "session_profile_missing" : screen.archiveSearchAvailable ? "session_archive_search_error" : "session_error")
                    color: BrandTheme.colors.warning
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "sessionSearchRetry"
                    text: screen.tr("track_insight_retry_action")
                    visible: searchInput.text.trim().length > 0
                    enabled: !screen.owner.busy
                    onClicked: searchPanel.submitSearch()
                }
            }
            Text {
                objectName: "sessionSearchCoverage"
                Layout.leftMargin: searchPanel.bodyMargin; Layout.rightMargin: searchPanel.bodyMargin
                visible: searchPanel.matchingQuery && !searchPanel.noMatches && !screen.owner.busy && !searchPanel.searchError
                    && (!screen.archiveSearchAvailable || searchPanel.result.complete === false)
                text: screen.tr(screen.archiveSearchAvailable ? "session_archive_search_partial"
                    : screen.state.search_limit_reached ? "session_search_limit"
                    : searchPanel.result.complete ? "session_search_complete" : "session_search_partial")
                color: BrandTheme.colors.muted; font.pixelSize: 18
                wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            PageScrollView {
                id: searchScroll
                objectName: "sessionSearchScroll"
                visible: !searchPanel.inlineOpen || searchPanel.inlineFiltering
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                Layout.leftMargin: searchPanel.bodyMargin; Layout.rightMargin: searchPanel.bodyMargin
                contentWidth: availableWidth; clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                TapHandler {
                    onPressedChanged: if (pressed) screen.popupInputActivity()
                }
                Connections {
                    target: searchScroll.contentItem
                    function onDraggingChanged() {
                        if (target.dragging) screen.popupInputActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) screen.popupInputActivity()
                    }
                }
                background: Item {
                    objectName: "sessionSearchEmpty"
                    visible: searchPanel.noMatches
                    ColumnLayout {
                        anchors.centerIn: parent
                        width: parent.width
                        spacing: 12
                        FeatureIcon {
                            iconName: "search"
                            iconColor: BrandTheme.colors.muted
                            Accessible.ignored: true
                            Layout.alignment: Qt.AlignHCenter
                            Layout.preferredWidth: screen.compact ? 40 : 54
                            Layout.preferredHeight: Layout.preferredWidth
                        }
                        Text {
                            objectName: "sessionSearchEmptyMessage"
                            text: screen.tr(screen.archiveSearchAvailable ? "session_archive_search_empty" : "session_search_empty")
                            textFormat: Text.PlainText
                            horizontalAlignment: Text.AlignHCenter
                            color: BrandTheme.colors.muted
                            font.pixelSize: 20
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }
                }
                Binding {
                    target: searchScroll.contentItem
                    property: "flickableDirection"
                    value: Flickable.VerticalFlick
                }
                PullToRefresh {
                    flickable: searchScroll.contentItem
                    canRefresh: searchPanel.showing && !searchPanel.keyboardVisible && screen.backend.paired
                        && !searchPanel.keyboardDismissalDrag
                        && !screen.backend.demoMode && searchPanel.matchingQuery && !screen.owner.busy
                        && !screen.searchRefreshPending && (screen.liveViewOpen || screen.historyViewOpen)
                    onRefreshRequested: {
                        if (screen.archiveSearchAvailable) screen.searchNow()
                        else screen.refreshSearchResults()
                    }
                }
                ColumnLayout {
                    width: searchScroll.availableWidth; spacing: 14
                    Repeater {
                        id: archiveSearchRows
                        model: screen.archiveSearchAvailable && searchPanel.matchingQuery ? searchPanel.matches : []
                        ArchiveSessionRow {
                            objectName: "sessionArchiveSearchRow"
                            selectionFill: selected ? BrandTheme.colors.actionAccent : "transparent"
                            readonly property bool selected: searchPanel.selectedMatchId === modelData.session_id
                            Accessible.selected: selected
                            onSessionRequested: sessionId => screen.openArchiveMatch(sessionId)
                        }
                    }
                    Repeater {
                        id: searchRows
                        objectName: "sessionSearchRows"
                        model: !screen.archiveSearchAvailable && searchPanel.matchingQuery ? searchPanel.matches : []
                        GlassCard {
                            id: searchMatch
                            required property var modelData
                            readonly property bool selectedMatch: modelData.entry_id === searchPanel.selectedMatchId
                            readonly property var playbackFields: modelData.highlighted_playback || ({})
                            readonly property bool observedPlayback: modelData.kind === "playback_observed"
                            readonly property bool structuredPlayback: !screen.compact && observedPlayback
                                && !!(playbackFields.title || playbackFields.artist || playbackFields.album)
                            Layout.fillWidth: true
                            Accessible.selected: selectedMatch
                            background: GlassSurface { selected: searchMatch.selectedMatch }
                            SessionContributionHeading {
                                objectName: "sessionSearchMusicAnnouncement"
                                visible: searchSources.ready && modelData.music_announcement_display === true
                                label: screen.tr("session_music_announcement")
                                iconName: "megaphone"
                            }
                            Text { visible: searchSources.ready; text: searchMatch.observedPlayback ? screen.tr("session_history_playback") : modelData.summary || screen.tr("session_title"); textFormat: Text.PlainText; color: BrandTheme.colors.text; font.bold: true; font.pixelSize: 22; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text { objectName: "sessionSearchHighlightedBody"; visible: searchSources.ready && !searchMatch.structuredPlayback; text: modelData.highlighted_text || ""; textFormat: Text.StyledText; color: BrandTheme.colors.text; font.pixelSize: 20; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Repeater {
                                model: searchMatch.structuredPlayback && searchSources.ready ? ["title", "artist", "album"] : []
                                Text {
                                    required property string modelData
                                    objectName: "sessionSearchPlaybackField-" + modelData
                                    text: searchMatch.playbackFields[modelData] || ""
                                    visible: text.length > 0
                                    textFormat: Text.StyledText
                                    color: modelData === "album" ? BrandTheme.colors.muted : BrandTheme.colors.text
                                    font.pixelSize: modelData === "title" ? 22 : 18
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }
                            }
                            Text {
                                objectName: "sessionSearchResultTime"
                                visible: searchSources.ready && text.length > 0
                                text: screen.displayDate(modelData.occurred_at)
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 16
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                            }
                            Text {
                                objectName: "sessionSearchPlaybackCoverage"
                                visible: searchSources.ready && searchMatch.observedPlayback
                                    && (modelData.playback || {}).coverage === "observed_playing_not_full_listen"
                                text: screen.tr("session_search_playback_coverage")
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 16
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                            }
                            SessionAttribution { id: searchSources; sources: modelData.display_sources || []; requiresSpotify: modelData.requires_spotify_attribution || false; spotifyURL: modelData.spotify_source_url || ""; Layout.fillWidth: true }
                            GlassButton {
                                objectName: "sessionSearchOpenEntry"
                                text: screen.tr(searchPanel.inlineOpen
                                    && !screen.owner.retainedFlowAnchor(modelData.session_id, modelData.entry_id).present
                                    ? "session_search_select_result" : "session_open_entry")
                                enabled: !screen.owner.busy
                                onClicked: searchPanel.openMatch(modelData)
                            }
                        }
                    }
                    GlassButton {
                        visible: !screen.archiveSearchAvailable && searchPanel.matchingQuery
                            && !!searchPanel.result.next_cursor && !screen.state.search_limit_reached
                        text: screen.tr("session_more"); enabled: searchPanel.canLoadMoreMatches
                        onClicked: searchPanel.loadMoreMatches()
                    }
                    BrandBusyIndicator {
                        visible: screen.owner.busy && !searchPanel.searchInProgress
                        running: visible
                        Layout.alignment: Qt.AlignHCenter
                    }
                }
            }
            Item { Layout.fillHeight: true; visible: searchPanel.inlineOpen && !searchPanel.inlineFiltering }
            SearchKeyboardDock {
                id: searchKeyboard
                visible: searchPanel.keyboardVisible
                lazyKeys: screen.lowMemoryProfile
                Layout.fillWidth: true
                target: searchInput; backend: screen.backend
                onEdited: searchPanel.editSearch()
                onSubmitted: searchPanel.acceptSearchInput()
                onDismissed: searchPanel.keyboardVisible = false
                onActivity: if (!searchPanel.inlineOpen) screen.popupInputActivity()
            }
    }
    Loader {
        visible: screen.liveViewOpen && !!screen.owner.momentTrackInsight.status
        active: !screen.lowMemoryProfile || visible
        sourceComponent: MomentInsightPopup { parent: screen }
    }
    component MomentInsightPopup: GlassPopup {
        id: momentInsight
        objectName: "sessionMomentInsight"
        readonly property var detail: screen.owner.momentTrackInsight
        readonly property var credit: detail.credit || ({})
        readonly property string summary: detail.summary_key ? screen.tr(detail.summary_key) : detail.summary || ""
        readonly property bool separateSummary: !credit.context || credit.context !== summary
        readonly property var listeningCues: detail.listening_cues || []
        property bool refreshNoticeVisible: false
        onDetailChanged: {
            refreshNoticeVisible = detail.status === "ready" && detail.refreshed === true
            if (refreshNoticeVisible) refreshNoticeTimer.restart()
            else refreshNoticeTimer.stop()
        }
        Timer {
            id: refreshNoticeTimer
            interval: 2200
            onTriggered: momentInsight.refreshNoticeVisible = false
        }
        anchors.centerIn: parent
        width: Math.min(screen.width - 32, 680)
        padding: 20
        modal: true
        closePolicy: Popup.NoAutoClose
        visible: screen.liveViewOpen && !!detail.status
        contentItem: ColumnLayout {
            spacing: 16
            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: screen.tr("track_insight")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.text
                    font.pixelSize: 25; font.bold: true
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "sessionMomentInsightRefresh"
                    readonly property bool loading: momentInsight.detail.status === "loading"
                    iconName: loading ? "" : "refresh"
                    Accessible.name: screen.tr("refresh_track_insight")
                    ToolTip.text: Accessible.name
                    ToolTip.visible: hovered
                    visible: loading || momentInsight.detail.status === "ready"
                    enabled: !loading
                    tertiary: true
                    Layout.preferredWidth: 48
                    Layout.preferredHeight: 48
                    BrandBusyIndicator {
                        anchors.centerIn: parent
                        width: 26
                        height: width
                        running: parent.loading
                        visible: running
                    }
                    onClicked: screen.owner.retryMomentTrackInsight()
                }
            }
            RowLayout {
                visible: momentInsight.detail.status !== "ready"
                Layout.fillWidth: true
                BrandBusyIndicator {
                    visible: momentInsight.detail.status === "loading"
                    running: visible
                    Layout.preferredWidth: 28
                    Layout.preferredHeight: 28
                }
                Text {
                    objectName: "sessionMomentInsightStatus"
                    text: screen.tr(momentInsight.detail.status === "loading" ? "session_moment_insight_loading"
                        : momentInsight.detail.status === "expired" ? "session_moment_insight_expired"
                        : momentInsight.detail.status === "context_changed" ? "session_moment_insight_context_changed"
                        : "session_moment_insight_unavailable")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 20
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }
            Text {
                objectName: "sessionMomentInsightRefreshNotice"
                visible: momentInsight.refreshNoticeVisible && momentInsight.detail.status === "ready"
                text: screen.tr("track_insight_updated")
                color: BrandTheme.colors.success
                textFormat: Text.PlainText
                font.pixelSize: 17
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
            ScrollView {
                id: momentInsightScroll
                objectName: "sessionMomentInsightScroll"
                visible: momentInsight.detail.status === "ready"
                clip: true
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(momentInsightContent.implicitHeight, screen.height * 0.58)
                contentWidth: availableWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                TapHandler {
                    onPressedChanged: if (pressed) screen.popupInputActivity()
                }
                Connections {
                    target: momentInsightScroll.contentItem
                    function onDraggingChanged() {
                        if (target.dragging) screen.popupInputActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) screen.popupInputActivity()
                    }
                }
                Binding {
                    target: momentInsightScroll.contentItem
                    property: "flickableDirection"
                    value: Flickable.VerticalFlick
                }
                PullToRefresh {
                    objectName: "sessionMomentInsightPullToRefresh"
                    flickable: momentInsightScroll.contentItem
                    canRefresh: momentInsight.opened && screen.liveViewOpen && momentInsight.detail.status === "ready"
                    onRefreshRequested: screen.owner.retryMomentTrackInsight()
                }
                ColumnLayout {
                    id: momentInsightContent
                    width: momentInsightScroll.availableWidth
                    spacing: 12
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 14
                        Rectangle {
                            id: pinnedInsightMark
                            objectName: "sessionMomentInsightPlaceholder"
                            visible: momentInsight.detail.status === "ready"
                            Layout.preferredWidth: Math.min(screen.compact ? 104 : 134, momentInsightScroll.availableWidth * 0.27)
                            Layout.preferredHeight: Layout.preferredWidth
                            Layout.alignment: Qt.AlignTop
                            radius: 18
                            readonly property var colors: visible ? momentInsight.detail.palette || [] : []
                            gradient: Gradient {
                                GradientStop { position: 0; color: pinnedInsightMark.colors[0] || BrandTheme.colors.surface }
                                GradientStop { position: 0.58; color: pinnedInsightMark.colors[1] || BrandTheme.colors.actionAccent }
                                GradientStop { position: 1; color: pinnedInsightMark.colors[2] || BrandTheme.colors.background }
                            }
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width * 0.72
                                height: width
                                radius: width / 2
                                color: "#a0080c19"
                            }
                            FeatureIcon {
                                anchors.centerIn: parent
                                width: parent.width * 0.55
                                height: width
                                iconName: "trackInsight"
                                iconColor: BrandTheme.colors.text
                                Accessible.ignored: true
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text {
                                objectName: "sessionMomentInsightTitle"
                                text: momentInsight.detail.title || ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: 26; font.bold: true
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                            Text {
                                visible: text.length > 0
                                text: momentInsight.detail.artist || ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 21
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                            Text {
                                objectName: "sessionMomentInsightAlbum"
                                visible: text.length > 0
                                text: momentInsight.detail.album || ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 18
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                        }
                    }
                    Text {
                        visible: !!momentInsight.credit.context
                        text: screen.tr("track_insight_verified_credits")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17; font.bold: true
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionMomentInsightVerifiedContext"
                        visible: text.length > 0
                        text: momentInsight.credit.context || ""
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.text
                        font.pixelSize: 20
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                    SessionAttribution {
                        objectName: "sessionMomentInsightAttribution"
                        visible: sources.length > 0
                        sources: momentInsight.credit.url ? [{ provider: momentInsight.credit.provider,
                            license: momentInsight.credit.license, links: [momentInsight.credit.url] }] : []
                        Layout.fillWidth: true
                    }
                    Text {
                        visible: momentInsight.separateSummary
                        text: screen.tr("track_insight_interpretation")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17; font.bold: true
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionMomentInsightSummary"
                        visible: momentInsight.separateSummary
                        text: momentInsight.summary
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.text
                        font.pixelSize: 20
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionMomentInsightUnmeasured"
                        visible: momentInsight.detail.unmeasured_audio === true
                        text: screen.tr("track_insight_unmeasured_audio")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    Text {
                        objectName: "sessionMomentInsightCueHeading"
                        visible: momentInsight.listeningCues.length > 0
                        text: screen.tr("track_insight_listening_cues")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17; font.bold: true
                        Layout.fillWidth: true
                    }
                    Repeater {
                        model: momentInsight.listeningCues
                        Text {
                            objectName: "sessionMomentInsightListeningCue"
                            required property string modelData
                            text: modelData
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 20
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }
            GlassButton {
                objectName: "sessionMomentInsightRetry"
                visible: momentInsight.detail.retryable === true
                text: screen.tr("track_insight_retry_action")
                primary: true
                Layout.fillWidth: true
                onClicked: screen.owner.retryMomentTrackInsight()
            }
            GlassButton {
                objectName: "sessionMomentInsightClose"
                text: screen.tr("close")
                Layout.fillWidth: true
                onClicked: screen.owner.closeMomentTrackInsight()
            }
        }
    }
    Loader {
        id: sessionDjSettingsLoader
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function showSettings() {
            requested = true
            if (item) item.open()
        }

        function close() {
            if (item) item.close()
        }

        sourceComponent: GlassPopup {
            id: sessionDjSettings
            objectName: "sessionDjSettings"
            parent: screen
            focus: true
            anchors.centerIn: parent
            width: Math.min(screen.width - 32, 560)
            height: Math.min(screen.height - 32, djSettingsEditor.implicitHeight + topPadding + bottomPadding)
            padding: 20; modal: true; dim: false
            background: GlassSurface { elevated: true }
            onClosed: Qt.callLater(() => {
                if (!sessionDjSettingsLoader.panelVisible) sessionDjSettingsLoader.requested = false
            })
            contentItem: ScrollView {
                id: djSettingsScroll
                clip: true; contentWidth: availableWidth; contentHeight: djSettingsEditor.implicitHeight
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                TapHandler {
                    onPressedChanged: if (pressed) screen.popupInputActivity()
                }
                Connections {
                    target: djSettingsScroll.contentItem
                    function onDraggingChanged() {
                        if (target.dragging) screen.popupInputActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) screen.popupInputActivity()
                    }
                }
                Loader {
                    id: djSettingsEditor
                    active: sessionDjSettings.visible
                    width: djSettingsScroll.availableWidth
                    sourceComponent: SharedSettingsPanel {
                        backend: screen.backend
                        fields: ["gender", "announcement_output"]
                    }
                }
            }
        }
    }
    Loader {
        id: moreChoices
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function showMenu() {
            requested = true
            if (item) item.open()
        }

        function close() {
            if (item) item.close()
        }

        sourceComponent: GlassPopup {
            parent: screen
            objectName: "sessionMoreChoices"
            focus: true
            x: 20; y: toolbar.y + toolbar.height + 8
            width: Math.min(screen.width - 40, 420); padding: 16
            modal: true; dim: false
            background: GlassSurface { elevated: true }
            onClosed: Qt.callLater(() => {
                if (!moreChoices.panelVisible) moreChoices.requested = false
            })
            contentItem: ColumnLayout {
                spacing: 10
                GlassButton {
                    objectName: "sessionMoreSearch"
                    visible: screen.searchAvailable
                    text: screen.tr("session_search"); iconName: "search"
                    Layout.fillWidth: true
                    onClicked: { moreChoices.close(); screen.showSearch() }
                }
                GlassButton {
                    objectName: "sessionMoreMusicCanvas"
                    visible: screen.musicCanvasAvailable
                    iconName: "image"
                    foregroundColor: screen.musicCanvas?.activeOnToolbar ? BrandTheme.colors.actionAccent : BrandTheme.colors.text
                    text: screen.tr("canvas_open"); Layout.fillWidth: true
                    onClicked: { moreChoices.close(); musicCanvasPanel.showCanvas() }
                }
            }
        }
    }
    Loader {
        id: musicCanvasPanel
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function showCanvas() {
            if (!screen.musicCanvasAvailable) return
            requested = true
            if (item) item.showCanvas()
            if (!panelVisible) requested = false
        }

        function close() {
            if (item) item.close()
        }

        sourceComponent: MusicCanvasPanel {
            parent: screen
            controller: screen.musicCanvas
            translate: screen.tr
            onActivity: screen.popupInputActivity()
            onClosed: Qt.callLater(() => {
                if (!musicCanvasPanel.panelVisible) musicCanvasPanel.requested = false
            })
        }
    }
    Loader {
        id: connectionInfoLoader
        objectName: "sessionConnectionInfoLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested
        sourceComponent: SessionConnectionInfo {}

        function open() {
            requested = true
            if (item) item.open()
        }

        function close() {
            if (panelVisible) item.close()
        }
    }
    component SessionConnectionInfo: ConnectionStatusPopup {
        sourceControl: sessionConnectionButton
        id: connectionInfo
        objectName: "sessionConnectionInfo"
        focus: true
        property bool recoveryRequested: false
        property bool stopDemoOnClose: false
        onClosed: {
            const recover = recoveryRequested
            const stopDemo = stopDemoOnClose
            recoveryRequested = false
            stopDemoOnClose = false
            if (recover && screen.visible && screen.pairingRecoveryNeeded) screen.pairingRecoveryRequested()
            if (stopDemo && screen.visible && screen.backend.demoMode) screen.stopDemoRequested()
            Qt.callLater(() => {
                if (!connectionInfoLoader.panelVisible) connectionInfoLoader.requested = false
            })
        }
        contentItem: ColumnLayout {
            ConnectionStatusPopup.Heading {
                objectName: "sessionConnectionHeading"
                text: screen.tr("ha_connection_status")
            }
            ConnectionAboutAction {
                objectName: "sessionConnectionAbout"
                text: screen.tr("about")
                status: screen.connectionStatusText
                statusColor: screen.pairingRecoveryNeeded ? BrandTheme.colors.warning
                    : screen.connectionRetrying ? BrandTheme.colors.cyan : screen.connectionOffline ? BrandTheme.colors.danger
                    : screen.connectionMusicUnavailable ? BrandTheme.colors.warning : BrandTheme.colors.muted
                onClicked: {
                    connectionInfo.close()
                    screen.navigate("about")
                }
            }
            Text {
                objectName: "sessionConnectionMusicRetry"
                visible: screen.connectionMusicUnavailable
                text: screen.tr(screen.backend.musicBackendRecoveryKey); textFormat: Text.PlainText
                font.pixelSize: 18; color: BrandTheme.colors.muted
                wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            ConnectionAiBackendStatus {
                status: screen.backend.aiBackendStatus
                costsLabel: screen.tr("ai_costs_title")
                onCostsRequested: {
                    connectionInfo.close()
                    screen.navigate("about-ai-costs")
                }
                heading: screen.backend.paired && !screen.backend.demoMode ? screen.tr("ai_backend_title") : ""
                message: screen.tr("ai_backend_" + screen.backend.aiBackendStatus)
            }
            GlassButton {
                objectName: "sessionConnectionPairAgain"
                visible: screen.pairingRecoveryNeeded
                iconName: "globe"
                text: screen.tr("reset_pairing")
                Layout.fillWidth: true
                onClicked: {
                    connectionInfo.recoveryRequested = true
                    connectionInfo.close()
                }
            }
            GlassButton {
                objectName: "sessionConnectionRetry"
                visible: !screen.historical && screen.backend.paired && !screen.backend.demoMode
                    && !screen.pairingRecoveryNeeded && (screen.connectionOffline || (screen.idleWelcome && !screen.compact))
                enabled: !screen.owner.busy && !screen.owner.connectionReadInFlight
                busy: screen.connectionRetrying
                opacity: enabled || busy ? 1 : 0.4
                iconName: "refresh"
                text: screen.tr(screen.connectionOffline ? "session_connection_retry" : "refresh")
                Layout.fillWidth: true
                onClicked: {
                    if (screen.connectionOffline) screen.owner.refresh()
                    else {
                        connectionInfo.close()
                        screen.owner.refresh()
                        screen.backend.pollSharedSettings()
                    }
                }
            }
            ConnectionStatusPopup.StopDemoAction {
                objectName: "sessionConnectionStopDemo"
                visible: screen.backend.demoMode
                text: screen.tr("exit_demo")
                onClicked: {
                    connectionInfo.stopDemoOnClose = true
                    connectionInfo.close()
                }
            }
        }
    }
    Loader {
        id: toolbarChoice
        objectName: "sessionToolbarChoiceLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function close() {
            if (item) item.close()
        }

        sourceComponent: SessionToolbarChoice {
            onClosed: Qt.callLater(() => {
                if (!toolbarChoice.panelVisible) toolbarChoice.requested = false
            })
        }
    }
    component SessionToolbarChoice: GlassPopup {
        id: choices
        objectName: "sessionToolbarChoice"
        property bool fromTrackInsight: false
        property real trackInsightTop: 0
        property real invokerX: -1
        parent: fromTrackInsight && screen.trackInsightMoodSurface ? screen.trackInsightMoodSurface : screen
        property string sessionId: ""
        property string profileId: ""
        property string field: "mood"
        property string editToken: ""
        property string settingsAction: ""
        property var requestedValue: null
        property bool saveRejected: false
        readonly property var settings: screen.backend.sharedSettings
        readonly property bool outcomeUncertain: settings.error === "uncertain"
            || !!settings.operation_pending || !!settings.operation_unknown
        readonly property bool progressVisible: !screen.backend.demoMode && screen.backend.sharedSettingsBusy
            && (!!settingsAction || !settings.available)
        readonly property string errorKey: {
            if (outcomeUncertain) return "shared_error_uncertain"
            const error = settings.error || ""
            if (["denied", "unsupported", "conflict", "offline"].includes(error)) return "shared_error_" + error
            if (settings.selection_required) return "shared_selection_required"
            return error || saveRejected ? "shared_error_rejected" : ""
        }
        readonly property bool iconPicker: field === "mood" || field === "persona" || field === "presence"
        readonly property var options: (screen.backend.demoMode
            ? screen.owner.demoOptions : screen.backend.sharedSettings.options || {})[field] || []
        readonly property string selectedValue: screen.toolbarValue(field)
        readonly property var selectedVoice: field === "voice" && screen.sessionVoiceAvailable
            ? (screen.backend.sharedSettings.values || {}).voice : null
        readonly property string voiceGender: (screen.backend.sharedSettings.values || {}).gender || "default"
        readonly property color selectionColor: MoodTheme.moodColor(screen.toolbarValue("mood"), "gradientStart")
        readonly property color selectedForeground: selectionColor.r * 0.21 + selectionColor.g * 0.72 + selectionColor.b * 0.07 > 0.55
            ? "#101433" : BrandTheme.colors.text

        function submit(value) {
            if (!canSubmit || (iconPicker && value === selectedValue)) return
            if (screen.backend.demoMode) {
                screen.owner.setDemoPreference(field, value)
                if (!iconPicker) close()
                return
            }
            var patch = {_edit_token: editToken}
            patch[field] = value
            requestedValue = value
            saveRejected = false
            settingsAction = "save"
            screen.backend.saveSharedSettings(patch)
            if (!screen.backend.sharedSettingsBusy && settingsAction) settingsAction = ""
        }
        function checkSettings(acceptCurrent) {
            if (!canCheck) return
            saveRejected = false
            settingsAction = "read"
            if (acceptCurrent) screen.backend.useConfirmedSharedSettings()
            else screen.backend.pollSharedSettings()
            if (!screen.backend.sharedSettingsBusy && settingsAction) settingsAction = ""
        }
        function sharedSettingsChanged() {
            if (!visible || screen.backend.demoMode) return
            if (!scopeCurrent) { close(); return }
            if (settingsAction) {
                if (screen.backend.sharedSettingsBusy) return
                const action = settingsAction
                settingsAction = ""
                editToken = settings.edit_token || ""
                if (action === "save" && settings.available && !outcomeUncertain && !errorKey) {
                    const confirmed = (settings.values || {})[field]
                    const matched = field === "voice" ? confirmed && isSelected({value: requestedValue}) : confirmed === requestedValue
                    if (!matched) saveRejected = true
                    else if (!iconPicker) close()
                }
                requestedValue = null
            } else if (!editToken) {
                if (settings.available) editToken = settings.edit_token || ""
            } else if (editToken !== (settings.edit_token || "")) close()
        }
        function voiceOptionAllowed(option) {
            return field !== "voice" || option.value.kind === "provider_default"
                || voiceGender === "default" || option.gender === voiceGender
        }
        function isSelected(option) {
            if (field !== "voice") return selectedValue === option.value
            const voice = option.value
            return !!selectedVoice && voice.kind === selectedVoice.kind
                && voice.provider_id === selectedVoice.provider_id && voice.voice_id === selectedVoice.voice_id
        }

        readonly property bool scopeCurrent: screen.state.runtime_state === "active"
            && screen.sessionControlsVisible && choices.sessionId === screen.state.session_id
            && choices.profileId === screen.scopeProfileId
            && (!choices.fromTrackInsight || !!screen.trackInsightMoodSurface)
        readonly property bool canCheck: visible && scopeCurrent && !screen.backend.demoMode
            && screen.backend.paired && !screen.backend.sharedSettingsBusy && !settingsAction
        readonly property bool canSubmit: visible && scopeCurrent && !settingsAction
            && (screen.backend.demoMode ? (screen.owner.demoOptions[choices.field] || []).length > 0
                : ((choices.field !== "voice" || screen.sessionVoiceAvailable)
                    && choices.editToken === (screen.backend.sharedSettings.edit_token || "")
                    && !!screen.backend.sharedSettings.available && !screen.backend.sharedSettingsBusy
                    && !screen.backend.sharedSettings.selection_required && choices.editToken.length > 0
                    && !screen.backend.sharedSettings.operation_pending
                    && !screen.backend.sharedSettings.operation_unknown))
        y: fromTrackInsight ? trackInsightTop : toolbar.y + toolbar.height + 12
        width: Math.min(screen.width - 24, 560); padding: 22
        height: field === "voice" ? Math.min(implicitHeight, Math.max(0, screen.height - y - 12)) : implicitHeight
        modal: true; dim: false
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onAboutToShow: voiceCatalog.contentY = 0
        onOpened: if (!settings.available) checkSettings(false)
        onClosed: {
            settingsAction = ""
            requestedValue = null
            saveRejected = false
            invokerX = -1
        }
        background: GlassSurface {
            id: choiceMaterial
            radius: 28; elevated: true
            GlassPopoutPointer {
                objectName: "sessionToolbarPopoverPointer"
                edge: choices.invokerX < 0 ? "" : "top"
                anchorX: choices.invokerX - choices.x
                fillColor: choiceMaterial.glassEnabled ? choiceMaterial.surfaceFill : choiceMaterial.resolvedTint
                strokeColor: choiceMaterial.border.color
            }
        }
        contentItem: ColumnLayout {
            spacing: 16
            Text {
                text: screen.toolbarChoiceLabel(choices.field)
                color: BrandTheme.colors.text
                font.pixelSize: 26
                font.bold: true
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GlassSurface {
                visible: choices.iconPicker && choices.options.length > 0
                objectName: "sessionToolbarIconChoices"
                Layout.fillWidth: true
                implicitHeight: iconChoices.implicitHeight + 16
                radius: height / 2
                RowLayout {
                    id: iconChoices
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 6
                    Repeater {
                        model: choices.iconPicker ? choices.options : []
                        GlassButton {
                            id: option
                            required property string modelData
                            objectName: "sessionToolbarOption"
                            iconName: choices.field + "_" + modelData
                            checked: choices.selectedValue === modelData
                            enabled: choices.canSubmit
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.preferredHeight: screen.compact ? 60 : 70
                            padding: 0
                            selectionFill: choices.selectionColor
                            foregroundColor: checked ? choices.selectedForeground : BrandTheme.colors.text
                            Accessible.name: screen.tr("shared_" + choices.field + "_" + modelData)
                            contentItem: Item {
                                FeatureIcon {
                                    anchors.centerIn: parent
                                    width: screen.compact ? 30 : 36
                                    height: width
                                    iconName: option.iconName
                                    iconColor: option.foregroundColor
                                    Accessible.ignored: true
                                }
                            }
                            onClicked: choices.submit(modelData)
                        }
                    }
                }
            }
            Text {
                objectName: "sessionToolbarSelectedLabel"
                visible: choices.iconPicker && choices.options.includes(choices.selectedValue)
                text: visible ? screen.tr("shared_" + choices.field + "_" + choices.selectedValue) : ""
                textFormat: Text.PlainText
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                font.pixelSize: 22
                font.bold: true
                color: BrandTheme.colors.text
                Layout.fillWidth: true
            }
            Flickable {
                id: voiceCatalog
                objectName: "sessionToolbarVoiceCatalog"
                visible: !choices.iconPicker
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredHeight: contentHeight
                Layout.maximumHeight: contentHeight
                clip: true
                contentWidth: width
                contentHeight: voiceChoices.implicitHeight
                flickableDirection: Flickable.VerticalFlick
                boundsBehavior: Flickable.StopAtBounds
                onContentYChanged: if (dragging) screen.popupInputActivity()
                TapHandler {
                    onPressedChanged: if (pressed) screen.popupInputActivity()
                }
                ScrollBar.vertical: ScrollBar {}
                Flow {
                    id: voiceChoices
                    width: voiceCatalog.width
                    spacing: 10
                    Repeater {
                        model: choices.iconPicker ? [] : choices.options
                        GlassButton {
                            required property var modelData
                            text: modelData.label_key ? screen.tr(modelData.label_key) : modelData.label || ""
                            width: Math.min(implicitWidth, voiceChoices.width)
                            implicitHeight: Math.max(56, contentItem.implicitHeight + topPadding + bottomPadding)
                            wrapText: true
                            checked: choices.isSelected(modelData)
                            enabled: choices.canSubmit && choices.voiceOptionAllowed(modelData)
                            objectName: "sessionToolbarOption"
                            onActiveFocusChanged: {
                                if (activeFocus && (focusReason === Qt.TabFocusReason || focusReason === Qt.BacktabFocusReason))
                                    voiceCatalog.contentY = Math.max(y + height - voiceCatalog.height,
                                                                    Math.min(y, voiceCatalog.contentY))
                            }
                            onClicked: {
                                if (!choices.canSubmit || !choices.voiceOptionAllowed(modelData)) return
                                if (checked) choices.close()
                                else choices.submit(modelData.value)
                            }
                        }
                    }
                }
            }
            Text {
                objectName: "sessionToolbarSavedVoiceUnavailable"
                visible: !!choices.selectedVoice && !choices.options.some(option => choices.isSelected(option))
                text: screen.tr("shared_unavailable_selection")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 17
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            RowLayout {
                visible: choices.progressVisible
                Layout.fillWidth: true
                BrandBusyIndicator {
                    objectName: "sessionToolbarSettingsProgress"
                    running: parent.visible
                    Layout.preferredWidth: 30
                    Layout.preferredHeight: 30
                }
                Text {
                    text: screen.tr(choices.settingsAction === "save" ? "shared_saving" : "loading")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 18
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
            }
            Text {
                objectName: "sessionToolbarSettingsError"
                visible: !screen.backend.demoMode && !!choices.errorKey && !choices.progressVisible
                text: visible ? screen.tr(choices.errorKey) : ""
                textFormat: Text.PlainText
                color: BrandTheme.colors.warning
                font.pixelSize: 18
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
            GlassButton {
                objectName: "sessionToolbarSettingsCheck"
                visible: !screen.backend.demoMode && !choices.progressVisible
                    && (!!choices.errorKey || !choices.settings.available)
                enabled: choices.canCheck
                text: screen.tr(choices.outcomeUncertain ? "shared_check_outcome" : "shared_reload")
                iconName: "refresh"
                Layout.fillWidth: true
                onClicked: choices.checkSettings(false)
            }
            GlassButton {
                objectName: "sessionToolbarSettingsUseConfirmed"
                visible: !screen.backend.demoMode && !choices.progressVisible && !!choices.settings.operation_unknown
                enabled: choices.canCheck
                text: screen.tr("shared_use_confirmed")
                wrapText: true
                Layout.fillWidth: true
                onClicked: choices.checkSettings(true)
            }
        }
    }
    component VibeCastPartyChoice: ColumnLayout {
        id: partyChoice
        required property string controlName
        property bool partyEnabled: false
        signal partyRequested(bool enabled)
        Layout.fillWidth: true
        Text {
            text: screen.tr("vibecast_party_mode")
            color: BrandTheme.colors.text
            font.pixelSize: 18
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
        RowLayout {
            objectName: partyChoice.controlName + "Mode"
            Layout.fillWidth: true
            GlassButton {
                objectName: partyChoice.controlName + "Off"
                text: screen.tr("vibecast_party_off")
                Accessible.name: screen.tr("vibecast_party_mode") + " " + text
                checked: !partyChoice.partyEnabled
                Layout.fillWidth: true
                onClicked: if (!checked) partyChoice.partyRequested(false)
            }
            GlassButton {
                objectName: partyChoice.controlName + "On"
                text: screen.tr("vibecast_party_on")
                Accessible.name: screen.tr("vibecast_party_mode") + " " + text
                iconName: "mood_party"
                checked: partyChoice.partyEnabled
                Layout.fillWidth: true
                onClicked: if (!checked) partyChoice.partyRequested(true)
            }
        }
    }
    GlassPopup {
        id: vibeCastPanel
        objectName: "sessionVibeCastPanel"
        focus: true
        anchors.centerIn: parent
        width: Math.min(screen.width - 32, 520)
        height: Math.min(screen.height - 32, vibeCastContent.implicitHeight + topPadding + bottomPadding)
        padding: 18
        modal: true
        background: GlassSurface { elevated: true }
        readonly property var sender: screen.state.vibecast
        readonly property var remote: sender.remote || ({})
        readonly property bool remoteInline: !!sender.has_share && sender.status !== "confirm"
        readonly property bool choosingInitialParty: sender.status === "confirm"
            && !sender.has_share && !!sender.can_select_screen
        property bool submittedLookup: false
        property string previousSenderStatus: ""
        property bool startParty: false
        onChoosingInitialPartyChanged: if (!choosingInitialParty) startParty = false
        function clearCode(preserveLookup) {
            const showLookupError = preserveLookup && submittedLookup
            if (vibeCastContent && vibeCastContent.item) vibeCastContent.item.code.clear()
            if (showLookupError) submittedLookup = true
        }
        onSenderChanged: {
            const statusChanged = previousSenderStatus !== sender.status
            const rejectedLookup = statusChanged && sender.status === "lookup_failed"
            previousSenderStatus = sender.status || ""
            if (!sender.can_enter_code || sender.display_active || rejectedLookup || (statusChanged
                    && ["confirm", "failed", "https_required", "uncertain", "sharing", "expired",
                        "stopped", "display_stopped", "share_changed"].includes(sender.status)))
                clearCode(rejectedLookup)
        }
        onAboutToHide: {
            submittedLookup = false
            previousSenderStatus = ""
            startParty = false
            clearCode()
            screen.owner.closeVibeCast()
        }
        Connections {
            target: screen
            function onStateChanged() {
                if (vibeCastPanel.opened && !vibeCastPanel.sender.open) vibeCastPanel.close()
            }
            function onShowForecastChanged() { if (screen.showForecast) vibeCastPanel.close() }
            function onVisibleChanged() { if (!screen.visible) vibeCastPanel.close() }
            function onHistoricalChanged() { if (screen.historical) vibeCastPanel.close() }
        }
        onAboutToShow: vibeCastFormScroll.contentItem.contentY = 0
        contentItem: ScrollView {
            id: vibeCastFormScroll
            objectName: "sessionVibeCastFormScroll"
            clip: true
            contentWidth: availableWidth
            contentHeight: vibeCastContent.implicitHeight
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            TapHandler {
                onPressedChanged: if (pressed) screen.popupInputActivity()
            }
            Connections {
                target: vibeCastFormScroll.contentItem
                function onDraggingChanged() {
                    if (target.dragging) screen.popupInputActivity()
                }
                function onContentYChanged() {
                    if (target.dragging) screen.popupInputActivity()
                }
            }
            Loader {
                id: vibeCastContent
                width: vibeCastFormScroll.availableWidth
                // Popup and sender ownership keep their existing lifecycle. Only
                // the controls are absent while the compact panel is hidden.
                active: !screen.lowMemoryProfile || vibeCastPanel.visible
                sourceComponent: VibeCastControls {}
            }
        }
        component VibeCastControls: ColumnLayout {
            property alias code: codeInput
            spacing: 8
            FeatureIcon {
                objectName: "sessionVibeCastGlyph"
                iconName: "vibecast"
                heroGradient: true
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: screen.compact ? 48 : 64
                Layout.preferredHeight: Layout.preferredWidth
            }
            Text {
                objectName: "sessionVibeCastTitle"
                text: "VibeCast"
                color: BrandTheme.colors.text
                font.pixelSize: 23; font.bold: true
                Layout.alignment: Qt.AlignHCenter
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                BrandBusyIndicator {
                    objectName: "sessionVibeCastProgress"
                    visible: !!vibeCastPanel.sender.busy
                    running: visible
                    Layout.preferredWidth: 32
                    Layout.preferredHeight: 32
                    Accessible.ignored: true
                }
                Text {
                    objectName: "sessionVibeCastStatus"
                    Layout.fillWidth: true
                    color: BrandTheme.colors.text
                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    text: {
                        const sender = vibeCastPanel.sender
                        const staleLookup = sender.status === "lookup_failed" && (!vibeCastPanel.submittedLookup || !sender.can_enter_code)
                        const status = staleLookup ? (sender.has_share ? "active" : "ready") : sender.status
                        if (status === "loading") return screen.tr("loading")
                        if (screen.connectionOffline) return screen.tr("session_connection_offline")
                        if ((!sender.can_select_screen && status === "confirm")
                                || (!sender.can_enter_code && ["ready", "active", "screen_unavailable"].includes(status))) {
                            if (sender.display_active) return screen.tr("vibecast_display_active")
                            return screen.tr(sender.screen_status_unknown ? "vibecast_screen_status_unknown" : "vibecast_screen_unavailable")
                        }
                        if (status === "screen_unavailable")
                            return screen.tr(vibeCastPanel.sender.has_share ? "vibecast_active" : "vibecast_ready")
                        if (status === "confirm" && vibeCastPanel.sender.has_share)
                            return screen.tr("vibecast_confirm_existing")
                        return screen.tr("vibecast_" + (status || "ready"))
                    }
                }
            }
            Text {
                objectName: "sessionVibeCastShareRemaining"
                visible: text.length > 0
                text: vibeCastPanel.sender.share_remaining
                    ? screen.tr("vibecast_share_remaining").replace("%1", vibeCastPanel.sender.share_remaining) : ""
                color: BrandTheme.colors.muted
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            TextField {
                id: codeInput
                objectName: "sessionVibeCastCode"
                visible: !!vibeCastPanel.sender.can_enter_code
                    && ((vibeCastPanel.submittedLookup && vibeCastPanel.sender.busy)
                        || ["ready", "active", "sharing", "stopped", "lookup_failed", "expired", "display_stopped",
                            "share_changed", "screen_unavailable"].includes(vibeCastPanel.sender.status))
                enabled: !screen.connectionOffline && !vibeCastPanel.sender.busy
                Layout.fillWidth: true
                Layout.preferredHeight: screen.compact ? 48 : 60
                readonly property int cellGap: 6
                readonly property real cellWidth: Math.max(0, (width - 5 * cellGap) / 6)
                color: "transparent"
                selectionColor: "transparent"
                selectedTextColor: "transparent"
                cursorDelegate: Item { width: 1 }
                font.pixelSize: screen.compact ? 24 : 28
                Accessible.name: screen.tr("vibecast_code")
                maximumLength: 6
                validator: RegularExpressionValidator { regularExpression: /^[0-9]{0,6}$/ }
                inputMethodHints: Qt.ImhDigitsOnly | Qt.ImhNoPredictiveText
                onAccepted: lookupCode.clicked()
                onTextChanged: vibeCastPanel.submittedLookup = false
                function writeDigits(digits) {
                    if (!visible || !enabled || !digits) return
                    const start = digits.length === maximumLength ? 0 : selectionStart
                    const replacement = digits.slice(0, maximumLength - start)
                    if (!replacement) return
                    const end = Math.max(selectionEnd, Math.min(start + replacement.length, length))
                    text = text.slice(0, start) + replacement + text.slice(end)
                    cursorPosition = start + replacement.length
                    if (digits.length > 1 && length === maximumLength)
                        cursorPosition = length
                }
                Keys.onPressed: function(event) {
                    if (event.matches(StandardKey.Paste)) {
                        event.accepted = true
                        codeInput.writeDigits(screen.backend.vibeCastClipboardDigits())
                    } else if (!(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))
                            && /^[0-9]$/.test(event.text)) {
                        event.accepted = true
                        codeInput.writeDigits(event.text)
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    onClicked: (mouse) => {
                        screen.popupInputActivity()
                        codeInput.forceActiveFocus(Qt.MouseFocusReason)
                        const cell = Math.floor(mouse.x / (codeInput.cellWidth + codeInput.cellGap))
                        codeInput.cursorPosition = Math.min(codeInput.length, cell)
                    }
                }
                background: Row {
                    spacing: codeInput.cellGap
                    Repeater {
                        model: 6
                        GlassSurface {
                            required property int index
                            objectName: "sessionVibeCastCodeCell-" + index
                            width: codeInput.cellWidth
                            height: codeInput.height
                            radius: 12
                            interactive: true
                            selected: index >= codeInput.selectionStart && index < codeInput.selectionEnd
                            focused: codeInput.activeFocus && index === Math.min(codeInput.cursorPosition, 5)
                            Text {
                                anchors.centerIn: parent
                                text: codeInput.text.charAt(parent.index)
                                color: BrandTheme.colors.text
                                font.pixelSize: codeInput.font.pixelSize
                                font.bold: true
                                Accessible.ignored: true
                            }
                        }
                    }
                }
            }
            GridLayout {
                visible: codeInput.visible
                enabled: codeInput.enabled
                Layout.fillWidth: true
                columns: 6
                Repeater {
                    model: ["1", "2", "3", "4", "5", "⌫", "6", "7", "8", "9", "0"]
                    GlassButton {
                        required property string modelData
                        objectName: "sessionVibeCastDigit-" + modelData
                        text: modelData
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        Layout.preferredHeight: 42
                        focusPolicy: Qt.NoFocus
                        Accessible.name: modelData === "⌫" ? screen.tr("keyboard_delete") : modelData
                        onPressed: screen.popupInputActivity()
                        onClicked: {
                            if (modelData !== "⌫") {
                                codeInput.writeDigits(modelData)
                                return
                            }
                            const start = codeInput.selectionStart
                            const end = codeInput.selectionEnd
                            const removeFrom = start === end ? Math.max(0, start - 1) : start
                            codeInput.remove(removeFrom, end)
                            codeInput.cursorPosition = removeFrom
                        }
                    }
                }
            }
            GlassButton {
                id: lookupCode
                objectName: "sessionVibeCastResolve"
                visible: codeInput.visible
                enabled: visible && !!vibeCastPanel.sender.can_select_screen && codeInput.enabled
                    && codeInput.acceptableInput && codeInput.length === 6
                text: screen.tr("vibecast_lookup")
                primary: true
                Layout.fillWidth: true
                Keys.onReturnPressed: event => { if (!event.isAutoRepeat && enabled) clicked() }
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat && enabled) clicked() }
                onClicked: {
                    if (enabled) vibeCastPanel.submittedLookup = screen.owner.resolveVibeCastCode(codeInput.text)
                }
            }
            VibeCastPartyChoice {
                controlName: "sessionVibeCastStartParty"
                visible: vibeCastPanel.choosingInitialParty
                enabled: !screen.connectionOffline && !vibeCastPanel.sender.busy
                partyEnabled: vibeCastPanel.startParty
                onPartyRequested: (enabled) => vibeCastPanel.startParty = enabled
            }
            Text {
                visible: vibeCastPanel.choosingInitialParty && vibeCastPanel.startParty
                text: screen.tr("vibecast_party_create_notice")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 16
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GlassButton {
                objectName: "sessionVibeCastApprove"
                visible: vibeCastPanel.sender.status === "confirm"
                enabled: !screen.connectionOffline && !!vibeCastPanel.sender.can_select_screen
                text: screen.tr("vibecast_approve"); primary: true
                iconName: "vibecast"
                wrapText: true
                Layout.fillWidth: true
                onClicked: screen.owner.approveVibeCast(vibeCastPanel.choosingInitialParty && vibeCastPanel.startParty)
            }
            ColumnLayout {
                visible: vibeCastPanel.remoteInline && !!vibeCastPanel.remote.mode
                enabled: !!vibeCastPanel.sender.can_edit_remote
                Layout.fillWidth: true
                Text {
                    text: screen.tr("vibecast_remote_control")
                    color: BrandTheme.colors.text
                    font.pixelSize: 20
                    font.bold: true
                    Layout.fillWidth: true
                }
                VibeCastPartyChoice {
                    controlName: "sessionVibeCastParty"
                    partyEnabled: vibeCastPanel.remote.party === true
                    onPartyRequested: (enabled) => screen.owner.setVibeCastParty(enabled)
                }
                Text {
                    text: screen.tr("vibecast_remote_tv_view")
                    color: BrandTheme.colors.text
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    GlassButton {
                        objectName: "sessionVibeCastRemoteFlow"
                        text: screen.tr("session_flow")
                        checked: vibeCastPanel.remote.mode === "flow"
                        Layout.fillWidth: true
                        onClicked: if (!checked) screen.owner.setVibeCastView("flow")
                    }
                    GlassButton {
                        objectName: "sessionVibeCastRemoteVibeScape"
                        text: "VibeScape"
                        checked: vibeCastPanel.remote.mode === "vibescape"
                        Layout.fillWidth: true
                        onClicked: if (!checked) screen.owner.setVibeCastView("vibescape")
                    }
                }
                Text {
                    visible: remoteDynamics.visible
                    text: screen.tr("vibescape_dynamics")
                    color: BrandTheme.colors.text
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                Slider {
                    id: remoteDynamics
                    objectName: "sessionVibeCastRemoteDynamics"
                    readonly property real confirmedValue: Number.isFinite(vibeCastPanel.remote.dynamics)
                        ? vibeCastPanel.remote.dynamics : 0
                    visible: vibeCastPanel.remote.mode === "vibescape"
                    Layout.fillWidth: true
                    from: 0
                    to: 1
                    stepSize: 0.01
                    Accessible.name: screen.tr("vibescape_dynamics")
                    Component.onCompleted: value = confirmedValue
                    onConfirmedValueChanged: if (!pressed) value = confirmedValue
                    onPressedChanged: {
                        if (pressed) screen.popupInputActivity()
                        else submit()
                    }
                    onMoved: {
                        screen.popupInputActivity()
                        if (!pressed) submit()
                    }
                    function submit() {
                        const desired = value
                        value = confirmedValue
                        if (visible && enabled && Math.abs(desired - confirmedValue) >= 0.005)
                            screen.owner.setVibeCastDynamics(desired)
                    }
                }
            }
            Text {
                objectName: "sessionVibeCastRemoteNotice"
                visible: vibeCastPanel.remoteInline && !!vibeCastPanel.sender.remote_notice
                text: {
                    if (!visible) return ""
                    const notice = vibeCastPanel.sender.remote_notice
                    if (notice === "share_changed") return screen.tr("vibecast_share_changed")
                    return screen.tr(notice === "uncertain" ? "vibecast_remote_uncertain" : "vibecast_remote_failed")
                }
                color: BrandTheme.colors.warning
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GlassButton {
                objectName: "sessionVibeCastDisconnect"
                visible: vibeCastPanel.sender.can_disconnect_display && !vibeCastPanel.sender.busy
                    && vibeCastPanel.sender.status !== "confirm"
                text: screen.tr(vibeCastPanel.sender.can_stop_screen
                    ? "vibecast_disconnect_active_display" : "vibecast_disconnect_display")
                Layout.fillWidth: true
                onClicked: screen.owner.disconnectVibeCastDisplay()
            }
            GlassButton {
                objectName: "sessionVibeCastStop"
                visible: vibeCastPanel.sender.has_share
                enabled: !vibeCastPanel.sender.busy && !screen.connectionOffline
                text: screen.tr("vibecast_stop_all")
                tint: BrandTheme.colors.danger
                Layout.fillWidth: true
                onClicked: screen.owner.stopVibeCast()
            }
            RowLayout {
                Layout.fillWidth: true
                GlassButton {
                    objectName: "sessionVibeCastRefresh"
                    text: screen.tr("refresh")
                    visible: vibeCastPanel.sender.status !== "https_required"
                    enabled: !vibeCastPanel.sender.busy
                    Layout.fillWidth: true
                    onClicked: { codeInput.clear(); screen.owner.refreshVibeCast() }
                }
                GlassButton {
                    objectName: "sessionVibeCastClose"
                    text: screen.tr("close")
                    Layout.fillWidth: true
                    onClicked: vibeCastPanel.close()
                }
            }
        }
    }

    ContentDeletePanel {
        id: contentDeletePanel
        objectName: "sessionContentDeletePanel"
        owner: screen.owner
        translate: screen.tr
        deletion: screen.contentDeletion
        compact: screen.compact
        deferContent: screen.lowMemoryProfile
    }
    Loader {
        id: archiveDeleteLoader
        objectName: "sessionArchiveDeleteLoader"
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        readonly property bool panelOpened: !!item && item.opened
        active: !screen.lowMemoryProfile || requested
        sourceComponent: SessionArchiveDeletePopup { parent: screen }

        function open() {
            requested = true
            if (item) item.open()
        }

        function close() {
            if (panelVisible) item.close()
        }
    }
    component SessionArchiveDeletePopup: GlassPopup {
        id: archiveDeletePanel
        objectName: "sessionDeletePanel"
        readonly property bool bulk: screen.state.archive_delete.kind === "bulk"
        anchors.centerIn: parent
        width: Math.min(screen.width - 40, 560); padding: 24; modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onAboutToHide: screen.owner.cancelHistoryDelete()
        onClosed: Qt.callLater(() => {
            if (!archiveDeleteLoader.panelVisible) archiveDeleteLoader.requested = false
        })
        background: GlassSurface { elevated: true }
        contentItem: ColumnLayout {
            spacing: screen.compact ? 14 : 18
            Text {
                objectName: "sessionDeleteMessage"
                text: screen.tr(screen.state.archive_delete.status === "confirm" ? (archiveDeletePanel.bulk ? "session_delete_all_confirm" : "session_delete_confirm") : screen.state.archive_delete.status === "deleted" ? (archiveDeletePanel.bulk ? "session_delete_all_complete" : "session_delete_complete") : screen.state.archive_delete.status === "uncertain" ? "session_delete_uncertain" : screen.state.archive_delete.status === "pending" ? "session_delete_status_pending" : screen.state.archive_delete.status === "unknown" ? "session_delete_status_unknown" : screen.state.archive_delete.status === "expired_unknown" ? "session_delete_status_expired" : screen.state.archive_delete.status === "empty" ? "session_delete_all_empty" : screen.state.archive_delete.status === "snapshot_conflict" ? "session_delete_all_conflict" : screen.state.archive_delete.status === "failed" ? "session_error" : "loading").replace("%1", String(screen.state.archive_delete.count))
                textFormat: Text.PlainText; color: BrandTheme.colors.text; font.pixelSize: screen.compact ? 22 : 28
                wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            Text {
                objectName: "sessionDeleteTarget"
                visible: screen.state.archive_delete.status === "confirm" && !archiveDeletePanel.bulk
                text: screen.tr("session_title") + " · " + screen.displayDate((screen.state.timeline.session || {}).started_at || (screen.state.timeline.session || {}).created_at)
                textFormat: Text.PlainText; color: BrandTheme.colors.muted; font.pixelSize: 20
                wrapMode: Text.WordWrap; Layout.fillWidth: true
            }
            GlassButton {
                objectName: "sessionDeleteConfirm"
                visible: screen.state.archive_delete.status === "confirm"
                text: screen.tr(archiveDeletePanel.bulk ? "session_delete_all_action" : "session_delete_action"); iconName: "trash"; primary: true; tint: BrandTheme.colors.danger; Layout.fillWidth: true
                enabled: !screen.owner.busy && screen.state.archive_delete.lease > 0
                onClicked: screen.owner.confirmHistoryDelete(screen.state.archive_delete.lease)
            }
            GlassButton {
                objectName: "sessionDeletePanelStatus"
                visible: screen.state.archive_delete.status_available
                text: screen.tr("session_delete_status_action"); Layout.fillWidth: true; enabled: !screen.owner.busy
                onClicked: screen.owner.checkHistoryDeleteStatus()
            }
            GlassButton {
                objectName: "sessionDeletePanelRefresh"
                visible: screen.state.archive_delete.status === "pending" || screen.state.archive_delete.status === "unknown" || screen.state.archive_delete.status === "expired_unknown" || screen.state.archive_delete.status === "snapshot_conflict" || screen.state.archive_delete.status === "empty" || screen.state.archive_delete.status === "failed" || screen.state.archive_delete.status === "uncertain" || screen.state.archive_delete.status === "deleted"
                text: screen.tr("refresh"); Layout.fillWidth: true; enabled: !screen.owner.busy
                onClicked: { if (screen.owner.recoverHistoryDelete()) archiveDeletePanel.close() }
            }
            GlassButton { objectName: "sessionDeleteCancel"; text: screen.tr((screen.state.archive_delete.status === "reading" && !screen.state.archive_delete.attempted) || screen.state.archive_delete.status === "confirm" ? "cancel" : "close"); Layout.fillWidth: true; onClicked: archiveDeletePanel.close() }
        }
    }
    Loader {
        id: endConfirmationLoader
        property bool requested: false
        readonly property bool panelVisible: !!item && item.visible
        active: !screen.lowMemoryProfile || requested

        function openForCurrentSession() {
            if (!screen.state.session_id) return
            requested = true
            if (item) item.openForCurrentSession()
        }

        function close() {
            if (item) item.close()
        }

        sourceComponent: SessionEndDialog { parent: screen }
    }
    component SessionEndDialog: GlassPopup {
        id: endConfirmation
        objectName: "sessionEndConfirmation"
        property string expectedSessionId: ""
        property string confirmedMood: ""
        readonly property bool currentSession: !!expectedSessionId && expectedSessionId === screen.state.session_id
        anchors.centerIn: parent
        width: Math.min(screen.width - 40, 520); padding: 24; modal: true
        focus: true
        background: GlassSurface { elevated: true }
        function openForCurrentSession() {
            if (!screen.state.session_id) return
            expectedSessionId = screen.state.session_id
            confirmedMood = screen.state.mood || ""
            open()
        }
        onClosed: {
            expectedSessionId = ""
            confirmedMood = ""
            Qt.callLater(() => {
                if (!endConfirmationLoader.panelVisible) endConfirmationLoader.requested = false
            })
        }
        contentItem: ColumnLayout {
            spacing: screen.compact ? 14 : 18
            SessionConfirmationAvatar {
                objectName: "sessionEndAvatar"
                mood: endConfirmation.confirmedMood
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 72
                Layout.preferredHeight: 72
            }
            Text {
                text: screen.tr("session_end_confirm")
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: screen.compact ? 24 : 28
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            Text {
                objectName: "sessionEndHistoryNotice"
                visible: screen.state.history_available && !screen.backend.demoMode
                text: screen.tr("session_end_saved_in_profile")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 18
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            GlassButton {
                objectName: "sessionEndConfirmAction"
                text: screen.tr("session_end")
                tint: BrandTheme.colors.danger
                primary: true
                Layout.fillWidth: true
                enabled: endConfirmation.currentSession && !screen.owner.lifecycleBusy && screen.state.runtime_state !== "ending"
                onClicked: {
                    if (!enabled) return
                    screen.owner.end(endConfirmation.expectedSessionId)
                    endConfirmation.close()
                }
            }
            GlassButton {
                objectName: "sessionEndCancelAction"
                text: screen.tr("cancel")
                Layout.fillWidth: true
                onClicked: endConfirmation.close()
            }
        }
    }
}
