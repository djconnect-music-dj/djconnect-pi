import QtQuick
import "BrandTheme.js" as BrandTheme
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Window
import "MoodTheme.js" as MoodTheme

BrandWindow {
    id: root
    width: wallProfile ? Screen.width : 720
    height: wallProfile ? Screen.height : 720
    visible: true
    color: BrandTheme.colors.background
    title: "DJConnect"
    visibility: startWindowed ? Window.Windowed : Window.FullScreen

    readonly property var sessionHeader: djconnect.djSession.runtimeHeader
    onSessionHeaderChanged: syncVibeScape()
    readonly property string vibeScapeCurrentOwner: djconnect.demoMode ? ""
        : root.sessionHeader.owner_profile_id || djconnect.activeProfileId
    readonly property int vibeScapeCurrentEpoch: root.sessionHeader.owner_epoch || 0
    property int vibeScapeVisitEpoch: 0
    onVibeScapeCurrentOwnerChanged: syncVibeScape()
    onVibeScapeCurrentEpochChanged: syncVibeScape()
    property bool vibeScapeRequested: false
    property string vibeScapeOwner: ""
    property string vibeScapeSession: ""
    property real vibeScapePickerTop: 64
    readonly property bool vibeScapeAllowed: (wallProfile || lowMemoryProfile) && visible && active && activeScreen === "session" &&
        root.sessionHeader.runtime_state === "active" && (djconnect.demoMode
            ? root.sessionHeader.session_id === "demo-session"
            : djconnect.paired && vibeScapeCurrentOwner.length > 0 && root.sessionHeader.session_id.length > 0 &&
                !root.sessionHeader.profile_confirmation_required && !root.sessionHeader.owner_read_only)
    onVibeScapeAllowedChanged: if (!vibeScapeAllowed) closeVibeScape()
    function closeVibeScape() { vibeScapeLoader.active = false }
    function syncVibeScape() {
        if (vibeScapeLoader.active && (!vibeScapeAllowed ||
                vibeScapeOwner !== vibeScapeCurrentOwner || vibeScapeVisitEpoch !== vibeScapeCurrentEpoch ||
                vibeScapeSession !== root.sessionHeader.session_id)) closeVibeScape()
    }
    Connections {
        target: djconnect.djSession
        function onNewCurrentContribution() {
            if (!root.screenBlanked || !root.active || root.splashVisible || !djconnect.paired)
                return
            djconnect.wakeDisplay()
            root.temporaryWake(20, false)
        }
    }
    Connections {
        target: djconnect
        function onProfileChanged() { root.trackArtworkOpen = false; root.syncVibeScape(); musicDnaOptIn.close(); root.closeMusicDnaConfirmation(); root.closeDiscoveryDetail() }
        function onPairedChanged() { root.trackArtworkOpen = false; root.syncVibeScape(); musicDnaOptIn.close(); root.closeMusicDnaConfirmation(); root.closeDiscoveryDetail() }
        function onDemoModeChanged() {
            root.closeVibeScape()
            musicDnaOptIn.close()
            root.closeMusicDnaConfirmation()
        }
        function onMusicDnaChanged() {
            if (root.musicDnaConfirmationRevision !== djconnect.musicDnaContextRevision)
                root.closeMusicDnaConfirmation()
            if (musicDnaOptIn.visible && !musicDnaOptIn.currentProfile)
                musicDnaOptIn.close()
        }
    }
    function openVibeScape(pickerTop) {
        if (!vibeScapeAllowed) return
        vibeScapeOwner = vibeScapeCurrentOwner
        vibeScapeVisitEpoch = vibeScapeCurrentEpoch
        vibeScapeSession = root.sessionHeader.session_id
        vibeScapePickerTop = Number.isFinite(pickerTop) ? vibeScapeLoader.mapFromItem(null, 0, pickerTop).y : 64
        vibeScapeRequested = true
        vibeScapeLoader.active = true
    }
    Loader {
        id: vibeScapeLoader
        objectName: "vibeScapeLoader"
        anchors.fill: parent; z: 35
        // Explicit visit latch: invalidation cannot re-arm a returned context.
        active: false
        focus: active
        onLoaded: {
            item.forceActiveFocus()
            djconnect.djSession.setVibeCastVisit(item.renderable)
        }
        onActiveChanged: {
            if (!active) {
                djconnect.djSession.setVibeCastVisit(false)
                root.vibeScapeRequested = false
                root.vibeScapeOwner = ""
                root.vibeScapeSession = ""
                root.vibeScapePickerTop = 64
                root.restartIdleTimer()
            }
        }
        sourceComponent: VibeScape {
            backend: djconnect; admitted: root.vibeScapeAllowed
            compactScene: root.lowMemoryProfile
            mood: root.appearanceMood
            personaObservation: root.sessionHeader.vibescape_persona
            pickerTop: root.vibeScapePickerTop
            sharedDynamics: djconnect.djSession.vibeCastVisitDynamics
            forecastAvailable: root.sessionHeader.forecast_supported
            playbackItemId: (sharedSessionScreen.state.playback || {}).item_id || ""
            onRenderableChanged: if (vibeScapeLoader.active) djconnect.djSession.setVibeCastVisit(renderable)
            onDynamicsCommitted: value => djconnect.djSession.commitVibeCastVisitDynamics(value)
            onCloseRequested: {
                root.closeVibeScape()
                if (sharedSessionScreen.vibeScapeControl.visible)
                    sharedSessionScreen.vibeScapeControl.forceActiveFocus(Qt.BacktabFocusReason)
            }
            onFlowRequested: { root.closeVibeScape(); sharedSessionScreen.forecastMode = false }
            onForecastRequested: { root.closeVibeScape(); sharedSessionScreen.forecastMode = true }
        }
    }
    property bool wallProfile: djconnect.releaseProfile === "pi5-arm64"
    readonly property bool lowMemoryProfile: djconnect.releaseProfile === "pi-zero-2w-arm64"
    property string trackInsightVisualMood: "groove"
    readonly property bool trackInsightHasLiveSession: {
        const session = root.sessionHeader
        return !!session.session_id && ["opening", "active", "ending"].includes(session.runtime_state)
    }
    readonly property bool liquidGlassEnabled: djconnect.glassEnabled
    readonly property string appearanceMood: {
        if (root.activeScreen === "games") return gamesLoader.item ? gamesLoader.item.gameMood : "chill"
        if (root.activeScreen === "trackinsight" && !root.trackInsightHasLiveSession)
            return root.trackInsightVisualMood
        var session = root.sessionHeader
        if (session.session_id && ["chill", "groove", "energy", "party"].indexOf(session.mood) >= 0) return session.mood
        var settings = djconnect.sharedSettings
        var confirmed = settings && settings.available && !settings.selection_required ? (settings.values || {}).mood : ""
        return ["chill", "groove", "energy", "party"].indexOf(confirmed) >= 0 ? confirmed : ""
    }
    readonly property string visibleArtworkTint: activeScreen === "now" && nowLoader.item ? nowLoader.item.artworkTint :
        activeScreen === "trackinsight" && trackInsightLoader.item ? trackInsightLoader.item.artworkTint :
        activeScreen === "session" ? sharedSessionScreen.artworkTint : ""
    Binding { target: GlassStyle; property: "mood"; value: root.appearanceMood }
    Binding { target: GlassStyle; property: "contextArtworkTint"; value: root.visibleArtworkTint }
    Binding { target: GlassStyle; property: "moodAccent"; value: MoodTheme.moodColor(root.appearanceMood, "gradientStart") }
    Binding { target: GlassStyle; property: "surfaceTint"; value: MoodTheme.material(root.appearanceMood,root.visibleArtworkTint,GlassStyle.moodTintStrength,GlassStyle.artworkTintStrength) }
    Binding { target: GlassStyle; property: "heroStart"; value: MoodTheme.mix("#142652",MoodTheme.moodColor(root.appearanceMood,"gradientStart"),GlassStyle.heroMoodStrength) }
    Binding { target: GlassStyle; property: "heroMid"; value: MoodTheme.mix("#211745",MoodTheme.moodColor(root.appearanceMood,"gradientMid"),GlassStyle.heroMoodStrength) }
    Binding { target: GlassStyle; property: "heroEnd"; value: MoodTheme.mix("#2B1452",MoodTheme.moodColor(root.appearanceMood,"gradientEnd"),GlassStyle.heroMoodStrength) }
    Binding { target: GlassStyle; property: "enabled"; value: root.liquidGlassEnabled }
    Binding { target: GlassStyle; property: "reduceMotion"; value: djconnect.reduceMotion }
    Binding { target: GlassStyle; property: "hardware"; value: root.wallProfile && root.GraphicsInfo.api === GraphicsInfo.OpenGL }
    Binding { target: GlassStyle; property: "awake"; value: root.visible && !root.screenBlanked }
    readonly property real navigationBottomInset: bottomNav.routeVisible ? root.height - bottomNav.y : 0
    readonly property bool usesPageBackdrop: ["session", "queue", "playlists", "trackinsight", "discover",
        "more", "settings", "musicdna", "askdj", "legal", "privacy", "feedback", "history", "session-history"].includes(activeScreen)
    readonly property bool showsSessionBackdrop: activeScreen === "session" && sessionHeader.runtime_state === "active"

    // Keep the backdrop outside the page loaders so a slow page never exposes a different surface.
    PageMoodBackdrop {
        id: pageBackdrop
        objectName: "persistentPageBackdrop"
        anchors.fill: parent
        z: -999
        visible: root.usesPageBackdrop
        lowMemoryProfile: root.lowMemoryProfile
        showsSession: root.showsSessionBackdrop
        sessionActive: root.sessionHeader.runtime_state === "active"
        sessionMood: root.appearanceMood
    }
    Binding { target: GlassStyle; property: "backdrop"; value: root.usesPageBackdrop ? pageBackdrop : glassUnderlay }
    Binding { target: GlassStyle; property: "texture"; value: sharedGlassCapture.item ? sharedGlassCapture.item.texture : null }
    // Never captures private content or the material itself; no recursive feedback.
    AppBackground {
        id: glassUnderlay
        visible: false
        sessionCanvas: root.activeScreen === "session" || root.activeScreen === "games" || root.activeScreen === "discover"
    }
    Loader {
        id: sharedGlassCapture
        objectName: "sharedGlassCapture"
        active: GlassStyle.enabled && GlassStyle.hardware && GlassStyle.awake
        anchors.fill: parent; visible: false
        sourceComponent: GlassBackdrop { sourceItem: root.usesPageBackdrop ? pageBackdrop : glassUnderlay }
    }
    FrameAnimation {
        objectName: "glassGeometryAnimation"
        running: GlassStyle.active
        onTriggered: GlassStyle.geometryFrame = (GlassStyle.geometryFrame + 1) % 1000000
    }
    property real edge: wallProfile ? Math.max(56, width * 0.07) : 28
    property real wallTypeScale: wallProfile ? Math.min(width / 900, height / 1440) : 1
    property int motionFast: wallProfile ? 180 : 140
    property int motionStandard: wallProfile ? 360 : 240
    property int motionAmbient: wallProfile ? 4200 : 0
    property bool splashVisible: true
    property string activeScreen: "session"
    readonly property bool moreRouteOpen: ["more", "askdj", "history", "playlists", "games", "settings",
        "musicdna", "legal", "privacy", "feedback"].includes(activeScreen)
    property bool settingsOpen: activeScreen === "settings"
    property bool gamesOpen: activeScreen === "games"
    property bool gamesUnlocked: false
    property bool aboutOpen: false
    property Item aboutOpener: null
    function openAboutFrom(opener) {
        aboutOpener = opener
        aboutOpen = true
    }
    onAboutOpenChanged: {
        if (aboutOpen) {
            Qt.callLater(function() {
                if (root.aboutOpen && root.aboutOpener && aboutClose.visible) aboutClose.forceActiveFocus(Qt.TabFocusReason)
            })
        } else {
            const opener = aboutOpener
            const route = activeScreen
            aboutOpener = null
            Qt.callLater(function() {
                if (!root.aboutOpen && root.activeScreen === route && opener && opener.visible && opener.enabled)
                    opener.forceActiveFocus(Qt.BacktabFocusReason)
            })
        }
    }
    property bool resetPairingConfirmOpen: false
    property bool rebootConfirmOpen: false
    property bool shutdownConfirmOpen: false
    property bool clearLogsConfirmOpen: false
    property bool askDjClearConfirmOpen: false
    property int askDjClearConfirmationRevision: -1
    property string askDjDraft: ""
    property string askDjPendingQuestion: ""
    property var askDjPendingAnswerContext: null
    property var askDjDraftAnswerContext: null
    property var askDjCompletedFavorites: []
    onAskDjPendingQuestionChanged: if (!askDjPendingQuestion) askDjPendingAnswerContext = null
    onAskDjDraftChanged: {
        if (askDjDraftAnswerContext && askDjDraftAnswerContext.text !== askDjDraft)
            askDjDraftAnswerContext = null
    }
    property var pendingMediaStart: null
    property var askDjHistoryReturnReading: null
    property var pendingAskDjSavedContext: null
    readonly property int askDjDraftContextRevision: djconnect.musicDnaContextRevision
    onAskDjDraftContextRevisionChanged: {
        askDjDraft = ""
        askDjPendingQuestion = ""
        pendingAskDjSavedContext = null
        askDjCompletedFavorites = []
    }
    function askDjActionMessageKey(message) {
        if (message.id) return "id:" + message.id
        if (message._arrival_index !== undefined) return "arrival:" + message._arrival_index
        return "source:" + message._source_index
    }
    function matchesAskDjActionRow(ticket, message, index, action) {
        return ticket && action && ticket.messageKey === askDjActionMessageKey(message)
            && ticket.actionIndex === index && ticket.payload === action.payload
    }
    Connections {
        target: djconnect
        function clearAskDjState() {
            root.askDjDraft = ""
            root.askDjPendingQuestion = ""
            root.pendingMediaStart = null
            root.askDjHistoryReturnReading = null
            root.askDjCompletedFavorites = []
        }
        function onProfileChanged() { clearAskDjState() }
        function onPairedChanged() { clearAskDjState() }
        function onDemoModeChanged() { clearAskDjState() }
        function onMediaActivityChanged() {
            if (!djconnect.mediaPlaybackBusy) root.pendingMediaStart = null
        }
    }
    property bool musicDnaDisableConfirmOpen: false
    property bool musicDnaClearConfirmOpen: false
    property int musicDnaConfirmationRevision: -1
    property bool forceScreenAwake: false
    property bool forceBrightnessFull: false
    property bool suppressNextNowPanelTap: false
    property bool trackArtworkOpen: false
    property bool trackArtworkAutomatic: false
    property bool trackArtworkControlsOpen: false
    property bool trackArtworkControlsEngaged: false
    property Item trackArtworkOpeningControl: null
    property string trackArtworkOpeningScope: ""
    readonly property bool sessionArtworkMatchesPlayer: !!djconnect.trackInsightPlaybackItemId
        && djconnect.trackInsightPlaybackItemId === sharedSessionScreen.state.playback.item_id
    readonly property bool trackArtworkCanControl: trackArtworkOpen
        && trackArtworkViewOpen && !sharedSessionScreen.connectionOffline
        && !!sharedSessionScreen.state.playback_control.available
        && ((sessionTrackArtwork && !trackArtworkAutomatic) || sessionArtworkMatchesPlayer)
    onTrackArtworkCanControlChanged: if (!trackArtworkCanControl) dismissTrackArtworkControls()
    Connections {
        target: sharedSessionScreen
        function onPlaybackMenuScopeChanged() { root.dismissTrackArtworkControls() }
    }
    property bool sessionTrackArtwork: false
    readonly property bool trackArtworkViewOpen: sharedSessionScreen.liveViewOpen && !sharedSessionScreen.showForecast
    onTrackArtworkViewOpenChanged: if (!trackArtworkViewOpen) trackArtworkOpen = false
    readonly property bool overlayTrackAvailable: sessionTrackArtwork ? sharedSessionScreen.trackArtworkAvailable : djconnect.hasTrackTitle
    onOverlayTrackAvailableChanged: if (!overlayTrackAvailable) trackArtworkOpen = false
    onTrackArtworkOpenChanged: {
        if (trackArtworkOpen) return
        dismissTrackArtworkControls()
        trackArtworkDismissTimer.stop()
        const source = trackArtworkOpeningControl
        const scope = trackArtworkOpeningScope
        trackArtworkOpeningControl = null
        trackArtworkOpeningScope = ""
        if (source) Qt.callLater(function() {
            if (source && !root.trackArtworkOpen && root.trackArtworkViewOpen
                    && scope === sharedSessionScreen.playbackMenuScope && source.visible && source.enabled)
                source.forceActiveFocus(Qt.PopupFocusReason)
        })
    }
    onActiveChanged: if (!active) {
        pendingMediaStart = null
        askDjPendingQuestion = ""
        askDjDraftAnswerContext = null
    }
    onScreenBlankedChanged: {
        if (screenBlanked) {
            trackArtworkOpen = false
            pendingMediaStart = null
            askDjPendingQuestion = ""
            askDjDraftAnswerContext = null
        }
    }
    function showTrackArtwork(fromSession, automatic) {
        if (!trackArtworkViewOpen || !(fromSession ? sharedSessionScreen.trackArtworkAvailable : djconnect.hasTrackTitle))
            return
        // An open Qt popup owns input focus, including throughout its transition.
        if (automatic && (Overlay.overlay.visible || (trackArtworkOpen && !trackArtworkDismissTimer.running)))
            return
        dismissTrackArtworkControls()
        sessionTrackArtwork = fromSession
        trackArtworkAutomatic = !!automatic
        trackArtworkOpen = true
        if (automatic) trackArtworkDismissTimer.restart()
        else trackArtworkDismissTimer.stop()
    }
    function revealTrackArtworkControls() {
        if (!trackArtworkCanControl)
            return
        trackArtworkDismissTimer.stop()
        trackArtworkControlsEngaged = true
        trackArtworkControlsOpen = true
        trackArtworkControlsTimer.restart()
    }
    function dismissTrackArtworkControls() {
        if (!trackArtworkControlsEngaged)
            return
        trackArtworkControlsEngaged = false
        trackArtworkControlsTimer.stop()
        trackArtworkControlsOpen = false
        if (sharedSessionScreen.owner) sharedSessionScreen.owner.cancelPlaybackIntent()
    }
    function openTrackArtwork(source) {
        if (!trackArtworkViewOpen || !sharedSessionScreen.trackArtworkAvailable) return
        trackArtworkOpeningControl = source
        trackArtworkOpeningScope = sharedSessionScreen.playbackMenuScope
        showTrackArtwork(true)
    }
    property double lastWakeDisplayAt: 0
    property int wakeDisplayDebounceMs: 800
    property int standardButtonRadius: 24
    // Keep a 1000-pixel content column plus the two 24-pixel gutters in landscape.
    readonly property real detailSideInset: width > height ? Math.max(0, (width - 1048) / 2) : 0
    readonly property real mediaPageHorizontalInset: detailSideInset + (width < 900 ? 16 : 24)
    property bool screenBlanked: djconnect.screenTimeoutSeconds > 0 && idleTimer.expired && !root.forceScreenAwake && !vibeScapeLoader.active
    property int brightnessPreviewPercent: -1
    property real brightnessOverlayOpacity: root.screenBlanked || root.forceBrightnessFull ? 0
        : 1 - (root.brightnessPreviewPercent >= 0 ? root.brightnessPreviewPercent : djconnect.screenBrightnessPercent) / 100
    property int trVersion: djconnect.translationVersion

    readonly property string edgeBackRoute: {
        if (!root.active || root.screenBlanked || root.splashVisible || Overlay.overlay.visible
                || (!djconnect.paired && !djconnect.demoMode)
                || root.trackArtworkOpen || vibeScapeLoader.active || musicDnaOptIn.visible || root.resetPairingConfirmOpen || root.rebootConfirmOpen
                || root.shutdownConfirmOpen || root.clearLogsConfirmOpen || root.askDjClearConfirmOpen
                || root.musicDnaDisableConfirmOpen || root.musicDnaClearConfirmOpen || (musicDiscoveryLoader.item && musicDiscoveryLoader.item.detailVisible))
            return ""
        if (djconnect.logsVisible) return "logs"
        if (djconnect.versionMismatchVisible) return ""
        if (root.aboutOpen) return "about"
        if (root.activeScreen === "history" || root.activeScreen === "session-history") {
            if (sharedSessionScreen.historyNavigationBlocked) return ""
            var state = sharedSessionScreen.state
            return JSON.stringify([root.activeScreen, state.owner_profile_id || "", state.owner_epoch || 0,
                state.session_id || "", (state.timeline.session || {}).session_id || ""])
        }
        if (["askdj", "musicdna", "playlists", "settings", "legal", "privacy", "feedback", "games"].indexOf(root.activeScreen) >= 0)
            return root.activeScreen
        return ""
    }
    function navigateEdgeBack(route) {
        if (!route || route !== edgeBackRoute) return
        if (route === "logs") djconnect.hideLogs()
        else if (route === "about") root.aboutOpen = false
        else if (root.activeScreen === "history" || root.activeScreen === "session-history")
            sharedSessionScreen.navigateBackFromHistory()
        else root.activeScreen = "more"
    }

    function openMusicDnaPrompt(discoveryConsent) {
        if (musicDnaOptIn.visible || djconnect.musicDnaBusy || djconnect.musicDiscoveryBusy) return
        musicDnaOptIn.discoveryConsent = discoveryConsent
        musicDnaOptIn.profileRevision = djconnect.musicDnaContextRevision
        musicDnaOptIn.open()
    }

    function offerMusicDnaOptIn(screen) {
        if (screen !== activeScreen || !active || screenBlanked || splashVisible
                || musicDnaOptIn.visible || djconnect.musicDiscoveryBusy
                || (!djconnect.demoMode && djconnect.versionMismatchVisible)) return
        if (djconnect.offerMusicDnaOptIn(djconnect.musicDnaContextRevision))
            root.openMusicDnaPrompt(false)
    }

    function closeMusicDnaConfirmation() {
        root.musicDnaDisableConfirmOpen = false
        root.musicDnaClearConfirmOpen = false
    }

    function outputDisplayName(name, reported, fromIdentifier) {
        trVersion
        return djconnect.outputDisplayName(name || "", reported, !!fromIdentifier)
    }
    readonly property string currentOutputDisplayName: {
        trVersion
        return djconnect.currentOutputDisplayName
    }
    readonly property string pendingOutputDisplayName: outputDisplayName(djconnect.pendingOutputChoiceName,
        false, djconnect.pendingOutputChoiceNameFromId)
    readonly property var askDjMediaTypes: ({
        track: {label: "music_discovery_kind_track", icon: "music"},
        album: {label: "music_discovery_kind_album", icon: "image"},
        artist: {label: "music_discovery_kind_artist", icon: "persona"},
        playlist: {label: "music_discovery_kind_playlist", icon: "playlists"},
        podcast: {label: "ask_dj_media_podcast", icon: "waveform"}
    })

    function tr(key) {
        root.trVersion
        return djconnect.t(key)
    }

    function playbackScreenTitle(key) {
        const title = root.tr(key)
        return djconnect.demoMode ? title + " · " + root.tr("demo_mode") : title
    }

    function leaveDemoMode() {
        if (!djconnect.demoMode) return
        djconnect.exitDemoMode()
        root.activeScreen = "session"
    }

    component AppPageToolbar: PageToolbar {
        readonly property string connectionProblem: {
            if (djconnect.demoMode || !djconnect.paired) return ""
            if (djconnect.versionMismatchVisible) return "version_mismatch_title"
            if (!djconnect.haUrl.trim()) return "session_connection_address_missing"
            if (!djconnect.backendAvailable) return "ha_connection_unavailable"
            if (djconnect.musicBackendId && !djconnect.musicBackendAvailable) return "backend_unavailable"
            return ""
        }
        connectionText: djconnect.demoMode ? root.tr("demo_mode")
            : connectionProblem ? root.tr(connectionProblem) : djconnect.connectionStatusLabel
        connectionDetail: connectionProblem === "backend_unavailable" ? root.tr(djconnect.musicBackendRecoveryKey) : ""
        connectionIcon: connectionProblem ? "info" : "globe"
        connectionIconColor: connectionProblem === "ha_connection_unavailable" ? BrandTheme.colors.danger
            : connectionProblem ? BrandTheme.colors.warning : BrandTheme.colors.text
        aboutLabel: root.tr("about")
        aiCostsLabel: root.tr("ai_costs_title")
        onAiCostsRequested: opener => root.openAboutAiCosts(opener)
        aiBackendTitle: djconnect.paired && !djconnect.demoMode ? root.tr("ai_backend_title") : ""
        aiBackendStatus: djconnect.aiBackendStatus
        aiBackendMessage: root.tr("ai_backend_" + djconnect.aiBackendStatus)
        stopDemoLabel: djconnect.demoMode ? root.tr("exit_demo") : ""
        pairAgainLabel: connectionProblem === "session_connection_address_missing" ? root.tr("reset_pairing") : ""
        connectionRetryLabel: connectionProblem === "ha_connection_unavailable" ? root.tr("session_connection_retry") : ""
        connectionRetryEnabled: !djconnect.busy && !djconnect.statusRefreshing
        onConnectionRetryRequested: djconnect.refresh()
        onAboutRequested: opener => root.openAboutFrom(opener)
        onStopDemoRequested: root.leaveDemoMode()
        onPairAgainRequested: if (pairAgainLabel.length) root.resetPairingConfirmOpen = true
    }

    function openAboutAiCosts(opener) {
        root.openAboutFrom(opener || null)
        Qt.callLater(function() {
            if (root.aboutOpen && aboutScrollLoader.item) aboutScrollLoader.item.jumpToCosts()
        })
    }

    function trackInsightLabel(value) {
        var key = String(value || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "")
        var labels = {
            "summary": "track_insight_summary",
            "genre": "track_insight_genre",
            "mood": "track_insight_mood",
            "texture": "track_insight_texture",
            "vibe": "track_insight_vibe",
            "production": "track_insight_production",
            "production_notes": "track_insight_production",
            "instrumentation": "track_insight_instrumentation",
            "arrangement": "track_insight_arrangement",
            "arrangement_notes": "track_insight_arrangement",
            "listening_cues": "track_insight_listening_cues",
            "similar_tracks": "track_insight_similar_tracks",
            "why_it_fits_you": "track_insight_why_it_fits_you",
            "mood_context": "track_insight_mood_context",
            "this_expands_your_music_dna": "track_insight_music_dna_expands",
            "music_dna_match": "music_dna_match",
            "energy": "track_insight_energy",
            "danceability": "track_insight_danceability",
            "intensity": "track_insight_intensity",
            "confidence": "track_insight_confidence",
            "measured": "track_insight_measured",
            "inferred": "track_insight_inferred",
            "context": "analysis_context"
        }
        return labels[key] ? root.tr(labels[key]) : (value || "")
    }

    function moodColor(token) {
        return MoodTheme.color(root.appearanceMood, token)
    }

    function moodDisabledColor(position) {
        return MoodTheme.disabled(position)
    }

    function recordActivity() {
        var wasBlanked = root.screenBlanked
        root.restoreSessionFromSleep()
        root.forceBrightnessFull = false
        root.restartIdleTimer()
        if (root.forceScreenAwake && forcedWakeTimer.running) {
            forcedWakeTimer.restart()
        }
        if (wasBlanked) {
            root.hideTransientUi()
            root.suppressNextNowPanelTap = true
            djconnect.refresh()
        }
    }

    function restartIdleTimer() {
        if (djconnect.screenTimeoutSeconds > 0) {
            idleTimer.restart()
        }
    }

    function wakeDisplay() {
        var now = Date.now()
        if (now - root.lastWakeDisplayAt < root.wakeDisplayDebounceMs) {
            root.recordActivity()
            return
        }
        root.lastWakeDisplayAt = now
        djconnect.wakeDisplay()
        root.recordActivity()
    }

    onActiveScreenChanged: {
        if (activeScreen !== "games") gamesUnlocked = false
        if (activeScreen !== "askdj" && activeScreen !== "session-history") askDjHistoryReturnReading = null
        if (activeScreen !== "askdj") pendingAskDjSavedContext = null
        root.trackArtworkOpen = false
        if (root.wallProfile && (root.activeScreen === "now" || root.activeScreen === "control")) {
            root.closeVibeScape()
            root.activeScreen = "session"
            return
        }
        root.restartIdleTimer()
        if (root.activeScreen === "askdj") {
            root.scrollAskDjToTop()
        }
        if (root.activeScreen === "askdj" || root.activeScreen === "discover")
            Qt.callLater(root.offerMusicDnaOptIn, root.activeScreen)
    }

    function scrollAskDjToTop() {
        Qt.callLater(function() {
            if (root.activeScreen === "askdj" && askDjLoader.item)
                askDjLoader.item.scrollToTop()
        })
    }

    function hideTransientUi() {
        root.resetPairingConfirmOpen = false
        root.rebootConfirmOpen = false
        root.shutdownConfirmOpen = false
        root.clearLogsConfirmOpen = false
        root.askDjClearConfirmOpen = false
        if (askDjLoader.item) askDjLoader.item.closeSearch()
        sharedSessionScreen.closeSearchForSleep()
        root.closeMusicDnaConfirmation()
        root.closeDiscoveryDetail()
        musicDnaOptIn.close()
    }

    function restoreSessionFromSleep() {
        if (root.screenBlanked && (djconnect.paired || djconnect.demoMode))
            root.activeScreen = "session"
    }

    function temporaryWake(seconds, fullBrightness = true) {
        root.restoreSessionFromSleep()
        root.forceScreenAwake = true
        root.forceBrightnessFull = fullBrightness
        forcedWakeTimer.interval = Math.max(1000, seconds * 1000)
        forcedWakeTimer.restart()
    }

    component PurpleButton: Button {
        id: control
        property bool primary: false
        font.pixelSize: 22
        font.bold: true
        contentItem: Text {
            text: control.text
            font: control.font
            color: control.enabled ? BrandTheme.colors.text : BrandTheme.colors.disabledText
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: GlassSurface {
            radius: control.primary ? height / 2 : root.standardButtonRadius
            interactive: true
            primary: control.primary
            pressed: control.down
            focused: control.activeFocus
            opacity: control.enabled ? 1 : 0.45
            scale: control.down ? 0.98 : 1
            Behavior on scale { NumberAnimation { duration: root.motionFast; easing.type: Easing.OutCubic } }
        }
    }

    component AskDjGradientButton: Button {
        id: askDjButton
        font.pixelSize: 18
        font.bold: true
        contentItem: Text {
            text: askDjButton.text
            font: askDjButton.font
            color: askDjButton.enabled ? BrandTheme.colors.text : BrandTheme.colors.muted
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
        }
        background: GlassSurface {
            radius: height / 2
            interactive: true
            primary: true
            pressed: askDjButton.down
            focused: askDjButton.activeFocus
            opacity: askDjButton.enabled ? 1 : 0.45
        }
    }

    component MenuIcon: FeatureIcon {}

    component NavButton: PurpleButton {
        id: navControl
        property string iconName: ""
        // The route owns selection. A Button tap must never toggle it.
        property bool currentTab: false
        focusPolicy: Qt.TabFocus
        Accessible.name: text
        Accessible.checkable: true
        Accessible.checked: currentTab

        font.pixelSize: 15
        contentItem: ColumnLayout {
            spacing: 3

            MenuIcon {
                objectName: "navIcon-" + navControl.iconName
                iconName: navControl.iconName
                iconColor: !navControl.enabled ? BrandTheme.colors.disabledText
                    : navControl.currentTab ? BrandTheme.colors.actionAccent
                    : navControl.iconName === "session" ? BrandTheme.colors.white : BrandTheme.colors.muted
                strokeWidth: navControl.currentTab ? 2.8 : 2.4
                Layout.preferredWidth: navControl.currentTab ? 30 : 28
                Layout.preferredHeight: navControl.currentTab ? 30 : 28
                Layout.alignment: Qt.AlignHCenter
                Layout.fillWidth: true
            }

            Text {
                objectName: "navLabel-" + navControl.iconName
                text: navControl.text
                color: navControl.enabled ? (navControl.currentTab ? BrandTheme.colors.actionAccent : BrandTheme.colors.muted) : BrandTheme.colors.disabledText
                font: navControl.font
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                Layout.fillWidth: true
            }
        }
        background: Rectangle {
            radius: height / 2
            color: navControl.currentTab ? "#700e0b2a" : (navControl.down ? "#25ffffff" : "transparent")
            border.width: navControl.activeFocus ? 2 : 0
            border.color: BrandTheme.colors.focus
            Behavior on color { ColorAnimation { duration: 140 } }
        }
    }

    component RefreshIconButton: PurpleButton {
        id: refreshControl
        property bool loading: false

        text: root.tr("refresh")
        ToolTip.visible: hovered
        ToolTip.text: text
        Accessible.name: text
        Layout.preferredWidth: 48
        Layout.preferredHeight: 48
        background: GlassSurface { tertiary: true; interactive: true; pressed: refreshControl.down; focused: refreshControl.activeFocus }
        contentItem: Item {
            MenuIcon {
                iconName: "refresh"
                iconColor: refreshControl.enabled ? BrandTheme.colors.text : BrandTheme.colors.disabledText
                strokeWidth: 2.8
                anchors.centerIn: parent
                width: 28
                height: 28
                visible: !refreshControl.loading
            }
            BrandBusyIndicator {
                anchors.centerIn: parent
                width: 28
                height: width
                visible: refreshControl.loading
                running: visible
            }
        }
    }

    component MoreMenuButton: Button {
        id: moreControl
        property string iconName: ""

        font.pixelSize: root.wallProfile ? 24 : 21
        font.weight: Font.DemiBold
        padding: root.wallProfile ? 20 : 15
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        implicitHeight: Math.max(root.wallProfile ? 108 : 80, contentItem.implicitHeight + 2 * padding)
        Accessible.name: text
        contentItem: RowLayout {
            spacing: root.wallProfile ? 19 : 14

            Rectangle {
                Layout.preferredWidth: root.wallProfile ? 60 : 44
                Layout.preferredHeight: Layout.preferredWidth
                radius: root.wallProfile ? 19 : 14
                color: BrandTheme.alpha(BrandTheme.colors.actionAccent, "24")
                border.color: "#23FFFFFF"
                FeatureIcon {
                    anchors.centerIn: parent
                    width: parent.width * 0.63
                    height: width
                    iconName: moreControl.iconName
                    iconColor: BrandTheme.colors.actionAccent
                    Accessible.ignored: true
                }
            }
            Text {
                text: moreControl.text
                textFormat: Text.PlainText
                color: moreControl.enabled ? BrandTheme.colors.text : BrandTheme.colors.disabledText
                font: moreControl.font
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
            FeatureIcon {
                iconName: "back"
                rotation: 180
                Layout.preferredWidth: 24
                Layout.preferredHeight: 24
                iconColor: BrandTheme.colors.muted
                Accessible.ignored: true
            }
        }
        background: GlassSurface {
            introduction: true
            radius: root.wallProfile ? 34 : 24
            pressed: moreControl.down
            focused: moreControl.activeFocus
        }
    }

    component LoadingSpinner: Item {
        id: spinner
        property bool running: true
        property color dotColor: BrandTheme.colors.muted
        property bool spokes: false

        implicitWidth: 42
        implicitHeight: 42

        Repeater {
            model: 12

            Rectangle {
                required property int index
                width: spinner.spokes ? Math.max(2, spinner.width * 0.08) : Math.max(4, spinner.width * 0.13)
                height: spinner.spokes ? spinner.height * 0.23 : width
                rotation: spinner.spokes ? index * 30 + 90 : 0
                radius: width / 2
                color: spinner.dotColor
                opacity: 0.18 + (index / 11) * 0.72
                x: spinner.width / 2 - width / 2 + Math.cos((index / 12) * Math.PI * 2) * spinner.width * 0.32
                y: spinner.height / 2 - height / 2 + Math.sin((index / 12) * Math.PI * 2) * spinner.height * 0.32
            }
        }

        RotationAnimation on rotation {
            running: spinner.running && spinner.visible
            loops: Animation.Infinite
            from: 0
            to: 360
            duration: spinner.spokes ? 900 : root.wallProfile ? 1200 : 900
            easing.type: spinner.spokes ? Easing.Linear : Easing.InOutSine
        }

        SequentialAnimation on scale {
            running: spinner.running && spinner.visible && root.wallProfile && !spinner.spokes
            loops: Animation.Infinite
            NumberAnimation { to: 1.12; duration: 760; easing.type: Easing.InOutSine }
            NumberAnimation { to: 0.94; duration: 760; easing.type: Easing.InOutSine }
        }
    }

    component DangerButton: Button {
        id: control

        font.pixelSize: 24
        font.bold: true
        contentItem: Text {
            text: control.text
            font: control.font
            color: BrandTheme.colors.actionDanger
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: GlassSurface {
            radius: root.standardButtonRadius
            interactive: true; destructive: true; pressed: control.down; focused: control.activeFocus
            opacity: control.enabled ? 1 : 0.4
        }
    }

    component WarningButton: Button {
        id: control

        font.pixelSize: 24
        font.bold: true
        contentItem: Text {
            text: control.text
            font: control.font
            color: BrandTheme.colors.warning
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            radius: root.standardButtonRadius
            color: Qt.rgba(1, 0.82, 0.35, control.down ? 0.22 : 0.12)
            border.color: "#1FFFFFFF"
            border.width: 1
            opacity: control.down ? 0.82 : 1.0
        }
    }

    component ModalBlocker: MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        hoverEnabled: true
        preventStealing: true
        propagateComposedEvents: false
        onClicked: function(mouse) { root.recordActivity(); mouse.accepted = true }
        onPressed: function(mouse) { root.recordActivity(); mouse.accepted = true }
        onReleased: function(mouse) { mouse.accepted = true }
        onWheel: function(wheel) { wheel.accepted = true }
    }

    component CompactPageLoader: Loader {
        id: page
        anchors.fill: parent
        active: !root.lowMemoryProfile || visible
        asynchronous: root.lowMemoryProfile

        Text {
            objectName: "compactPageLoading"
            anchors.centerIn: parent
            visible: page.status === Loader.Loading
            text: root.tr("loading")
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted
            font.pixelSize: 24
        }
    }

    component NavigationPageLoader: CompactPageLoader {
        id: navigationPage
        Binding {
            target: navigationPage.item
            property: "visible"
            value: !root.aboutOpen
            when: !!navigationPage.item
        }
    }

    component AppBackground: Item {
        id: appCanvas
        property bool sessionCanvas: false
        // An explicitly hidden capture source is still presented through glass.
        readonly property bool presented: visible
            || (appCanvas === glassUnderlay && sharedGlassCapture.active && !root.usesPageBackdrop)
        readonly property bool motionAllowed: root.wallProfile && !root.screenBlanked
            && !sessionCanvas && presented && !djconnect.reduceMotion
        anchors.fill: parent

        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                orientation: Gradient.Vertical
                GradientStop { position: 0.0; color: root.moodColor("backgroundStart") }
                GradientStop { position: 0.48; color: root.moodColor("backgroundMid") }
                GradientStop { position: 1.0; color: root.moodColor("backgroundEnd") }
            }
        }

        Rectangle {
            property real driftX: 0
            property real driftY: 0
            width: parent.width * 0.94
            height: width
            radius: width / 2
            x: -width * 0.30 + driftX
            y: parent.height * 0.08 + driftY
            color: root.moodColor("overlayStart")
            opacity: root.wallProfile ? 0.04 : 0
            scale: 0.94

            SequentialAnimation on scale {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: 1.08; duration: 7200; easing.type: Easing.InOutSine }
                NumberAnimation { to: 0.94; duration: 7200; easing.type: Easing.InOutSine }
            }
            SequentialAnimation on driftX {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: parent.width * 0.035; duration: 18000; easing.type: Easing.InOutSine }
                NumberAnimation { to: 0; duration: 18000; easing.type: Easing.InOutSine }
            }
            SequentialAnimation on driftY {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: parent.height * 0.018; duration: 21000; easing.type: Easing.InOutSine }
                NumberAnimation { to: 0; duration: 21000; easing.type: Easing.InOutSine }
            }
        }

        Rectangle {
            property real driftX: 0
            property real driftY: 0
            width: parent.width * 0.82
            height: width
            radius: width / 2
            x: parent.width - width * 0.58 + driftX
            y: parent.height * 0.48 + driftY
            color: root.moodColor("overlayEnd")
            opacity: root.wallProfile ? 0.04 : 0
            scale: 1.05

            SequentialAnimation on scale {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: 0.92; duration: 8200; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1.05; duration: 8200; easing.type: Easing.InOutSine }
            }
            SequentialAnimation on driftX {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: -parent.width * 0.028; duration: 20000; easing.type: Easing.InOutSine }
                NumberAnimation { to: 0; duration: 20000; easing.type: Easing.InOutSine }
            }
            SequentialAnimation on driftY {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: -parent.height * 0.014; duration: 17000; easing.type: Easing.InOutSine }
                NumberAnimation { to: 0; duration: 17000; easing.type: Easing.InOutSine }
            }
        }

        Rectangle {
            anchors.fill: parent
            opacity: root.wallProfile ? 0.48 : 0.36
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: root.moodColor("overlayStart") }
                GradientStop { position: 0.48; color: "#00000000" }
                GradientStop { position: 1.0; color: root.moodColor("overlayEnd") }
            }
            SequentialAnimation on opacity {
                running: appCanvas.motionAllowed
                loops: Animation.Infinite
                NumberAnimation { to: 0.62; duration: 5200; easing.type: Easing.InOutSine }
                NumberAnimation { to: 0.42; duration: 5200; easing.type: Easing.InOutSine }
            }
        }
        Loader {
            anchors.fill: parent
            active: appCanvas.sessionCanvas && (!root.lowMemoryProfile || (appCanvas.visible && !root.screenBlanked))
            sourceComponent: SessionMoodCanvas {
                mood: root.appearanceMood
                activeSession: root.activeScreen === "games" || (root.activeScreen === "session" && root.sessionHeader.runtime_state === "active")
            }
        }
    }

    component IconButton: Button {
        id: control
        property string iconName: "play"
        property bool primary: false
        property bool active: false
        property bool waiting: false
        hoverEnabled: true
        ToolTip.text: Accessible.name
        ToolTip.visible: hovered && !!ToolTip.text
        ToolTip.delay: 500

        Layout.fillWidth: true
        Layout.fillHeight: true
        contentItem: Canvas {
            id: iconCanvas
            anchors.fill: parent
            visible: !control.waiting
            antialiasing: true
            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                var w = width
                var h = height
                var cx = w / 2
                var cy = h / 2
                var s = Math.min(w, h)
                ctx.strokeStyle = BrandTheme.colors.text
                ctx.fillStyle = BrandTheme.colors.text
                ctx.lineWidth = Math.max(4, s * 0.08)
                ctx.lineCap = "round"
                ctx.lineJoin = "round"

                function triangle(dir, x) {
                    ctx.beginPath()
                    if (dir > 0) {
                        ctx.moveTo(x - s * 0.12, cy - s * 0.20)
                        ctx.lineTo(x - s * 0.12, cy + s * 0.20)
                        ctx.lineTo(x + s * 0.18, cy)
                    } else {
                        ctx.moveTo(x + s * 0.12, cy - s * 0.20)
                        ctx.lineTo(x + s * 0.12, cy + s * 0.20)
                        ctx.lineTo(x - s * 0.18, cy)
                    }
                    ctx.closePath()
                    ctx.fill()
                }

                function arrowHead(x, y, dir) {
                    var l = s * 0.11
                    var o = s * 0.08
                    ctx.beginPath()
                    ctx.moveTo(x, y)
                    ctx.lineTo(x - dir * l, y - o)
                    ctx.moveTo(x, y)
                    ctx.lineTo(x - dir * l, y + o)
                    ctx.stroke()
                }

                if (control.iconName === "pause") {
                    ctx.fillRect(cx - s * 0.18, cy - s * 0.22, s * 0.11, s * 0.44)
                    ctx.fillRect(cx + s * 0.07, cy - s * 0.22, s * 0.11, s * 0.44)
                } else if (control.iconName === "previous") {
                    triangle(-1, cx - s * 0.05)
                    triangle(-1, cx + s * 0.17)
                    ctx.fillRect(cx - s * 0.30, cy - s * 0.24, s * 0.07, s * 0.48)
                } else if (control.iconName === "next") {
                    triangle(1, cx + s * 0.05)
                    triangle(1, cx - s * 0.17)
                    ctx.fillRect(cx + s * 0.23, cy - s * 0.24, s * 0.07, s * 0.48)
                } else if (control.iconName === "shuffle") {
                    ctx.lineWidth = Math.max(5, s * 0.09)
                    ctx.beginPath()
                    ctx.moveTo(cx - s * 0.34, cy - s * 0.19)
                    ctx.bezierCurveTo(cx - s * 0.10, cy - s * 0.19, cx + s * 0.02, cy + s * 0.19, cx + s * 0.32, cy + s * 0.19)
                    ctx.stroke()
                    arrowHead(cx + s * 0.34, cy + s * 0.19, 1)
                    ctx.beginPath()
                    ctx.moveTo(cx - s * 0.34, cy + s * 0.19)
                    ctx.bezierCurveTo(cx - s * 0.10, cy + s * 0.19, cx + s * 0.02, cy - s * 0.19, cx + s * 0.32, cy - s * 0.19)
                    ctx.stroke()
                    arrowHead(cx + s * 0.34, cy - s * 0.19, 1)
                } else if (control.iconName === "heart" || control.iconName === "heartFilled") {
                    ctx.lineWidth = Math.max(4, s * 0.075)
                    ctx.beginPath()
                    ctx.moveTo(cx, cy + s * 0.28)
                    ctx.bezierCurveTo(cx - s * 0.40, cy + s * 0.02, cx - s * 0.34, cy - s * 0.33, cx - s * 0.10, cy - s * 0.28)
                    ctx.bezierCurveTo(cx - s * 0.01, cy - s * 0.26, cx, cy - s * 0.16, cx, cy - s * 0.16)
                    ctx.bezierCurveTo(cx, cy - s * 0.16, cx + s * 0.01, cy - s * 0.26, cx + s * 0.10, cy - s * 0.28)
                    ctx.bezierCurveTo(cx + s * 0.34, cy - s * 0.33, cx + s * 0.40, cy + s * 0.02, cx, cy + s * 0.28)
                    ctx.closePath()
                    if (control.iconName === "heartFilled") {
                        ctx.fill()
                    } else {
                        ctx.stroke()
                    }
                } else if (control.iconName === "repeat" || control.iconName === "repeatOne" || control.iconName === "repeatOff") {
                    ctx.lineWidth = Math.max(5, s * 0.09)
                    ctx.beginPath()
                    ctx.moveTo(cx - s * 0.26, cy - s * 0.18)
                    ctx.lineTo(cx + s * 0.25, cy - s * 0.18)
                    ctx.stroke()
                    arrowHead(cx + s * 0.31, cy - s * 0.18, 1)
                    ctx.beginPath()
                    ctx.moveTo(cx + s * 0.26, cy + s * 0.18)
                    ctx.lineTo(cx - s * 0.25, cy + s * 0.18)
                    ctx.stroke()
                    arrowHead(cx - s * 0.31, cy + s * 0.18, -1)
                    if (control.iconName === "repeatOne") {
                        ctx.font = "bold " + Math.max(14, s * 0.24) + "px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        ctx.fillText("1", cx, cy)
                    }
                } else {
                    triangle(1, cx)
                }
            }
            Component.onCompleted: requestPaint()
            Connections {
                target: control
                function onIconNameChanged() { iconCanvas.requestPaint() }
                function onActiveChanged() { iconCanvas.requestPaint() }
                function onDownChanged() { iconCanvas.requestPaint() }
            }
        }
        Loader {
            anchors.centerIn: parent
            width: 42
            height: width
            active: control.waiting
            sourceComponent: BrandBusyIndicator {
                objectName: "playbackControlFavoriteSpinner"
                running: true
            }
        }
        background: GlassSurface {
            radius: control.primary ? height / 2 : root.standardButtonRadius
            interactive: true
            primary: control.primary
            selected: control.active
            pressed: control.down
            focused: control.activeFocus
            opacity: control.enabled ? 1 : 0.4
            scale: control.down ? 0.98 : 1
            Behavior on scale { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
        }
    }

    component MediaOverflowText: Item {
        id: overflowLabel
        property alias text: label.text
        property alias color: label.color
        property alias font: label.font
        property int stationaryLines: 1
        property bool queueLabel: false
        property bool inViewport: false
        property bool reduceMotion: GlassStyle.reduceMotion
        property real shift: 0
        readonly property real overflow: Math.max(0, metrics.advanceWidth - width)
        readonly property bool scrolling: queueLabel && root.active && GlassStyle.awake && !reduceMotion && overflow > 1
        onTextChanged: if (textMotion.running) textMotion.restart()
        onOverflowChanged: if (textMotion.running) textMotion.restart()
        implicitHeight: label.implicitHeight
        clip: scrolling

        TextMetrics { id: metrics; text: label.text; font: label.font }
        Text {
            id: label
            objectName: "mediaOverflowLabel"
            x: -overflowLabel.shift
            width: overflowLabel.scrolling ? Math.ceil(metrics.advanceWidth) : overflowLabel.width
            textFormat: Text.PlainText
            wrapMode: overflowLabel.scrolling ? Text.NoWrap : Text.Wrap
            maximumLineCount: overflowLabel.queueLabel && overflowLabel.reduceMotion ? 2147483647
                : overflowLabel.scrolling ? 1 : overflowLabel.stationaryLines
            elide: overflowLabel.scrolling || (overflowLabel.queueLabel && overflowLabel.reduceMotion)
                ? Text.ElideNone : Text.ElideRight
        }
        SequentialAnimation {
            id: textMotion
            running: overflowLabel.scrolling && overflowLabel.visible
            paused: running && !overflowLabel.inViewport
            loops: Animation.Infinite
            onRunningChanged: if (!running) overflowLabel.shift = 0
            PauseAnimation { duration: 1250 }
            NumberAnimation {
                target: overflowLabel; property: "shift"
                from: 0; to: overflowLabel.overflow
                duration: Math.round(overflowLabel.overflow * 1000 / 28)
            }
            PauseAnimation { duration: 1250 }
            NumberAnimation {
                target: overflowLabel; property: "shift"
                from: overflowLabel.overflow; to: 0
                duration: Math.round(overflowLabel.overflow * 1000 / 28)
            }
        }
    }

    component PageFindShortcut: Shortcut {
        required property bool pageReady
        sequences: [StandardKey.Find]
        enabled: pageReady && root.active && !root.screenBlanked && !root.splashVisible
            && !root.trackArtworkOpen && !djconnect.logsVisible && !djconnect.versionMismatchVisible
    }

    component MediaListPanel: Rectangle {
        id: panel
        property string heading: ""
        property string emptyText: ""
        property string loadErrorText: ""
        property bool loadFailed: false
        property string searchLabel: ""
        property string refreshLabel: root.tr("refresh")
        property string iconName: "queue"
        property string playCommand: "play_context_at"
        property bool loading: false
        property var items: []
        property bool searching: false
        property bool keyboardOpen: false
        property var pendingMediaReading: null
        property bool renderingSearch: false
        property bool modelUpdatePending: false
        property int selectedMatchIndex: 0
        property var selectedMediaMatch: null
        readonly property int mediaProfileRevision: djconnect.musicDnaContextRevision
        property bool profileReloadPending: false
        readonly property bool compact: width < 900
        readonly property bool playbackAvailable: djconnect.demoMode || (djconnect.paired && djconnect.backendAvailable
            && djconnect.musicBackendAvailable && !djconnect.versionMismatchVisible)
        readonly property bool canReloadForProfile: playbackAvailable && !loading
        readonly property bool refreshAvailable: !loading && (playbackAvailable
            || (loadFailed && djconnect.paired && !djconnect.versionMismatchVisible))
        readonly property bool trackQueue: playCommand === "play_context_at"
        readonly property var visibleItems: trackQueue && hasRepeatedQueuePlaceholder(items) ? [] : items
        readonly property string query: searching ? searchInput.text.trim() : ""
        readonly property var searchableItems: searching
            ? visibleItems.map(item => ({item: item, fields: mediaSearchFields(item)})) : []
        readonly property var matches: {
            const term = searchText(query)
            return term ? searchableItems.filter(row => row.fields.some(field => field.includes(term))).map(row => row.item)
                : visibleItems
        }
        signal refreshRequested()
        signal profileReloadRequested()

        function reloadForProfile() {
            if (!profileReloadPending || !visible || !root.active || root.screenBlanked
                    || root.splashVisible || !canReloadForProfile || djconnect.demoMode) return
            profileReloadPending = false
            profileReloadRequested()
        }
        onMediaProfileRevisionChanged: {
            pendingMediaReading = null
            profileReloadPending = mediaRouteOpen && !djconnect.demoMode
            if (profileReloadPending) Qt.callLater(reloadForProfile)
        }
        onCanReloadForProfileChanged: if (canReloadForProfile && profileReloadPending) Qt.callLater(reloadForProfile)

        function queueSubtitle(item) {
            var artist = (item.artist || item.subtitle || "").trim()
            var album = (item.album || "").trim()
            if (!artist) return album
            return album && artist.toLowerCase() !== album.toLowerCase() ? artist + " • " + album : artist
        }

        function rowTitle(item) {
            return item.title || root.tr("unknown")
        }

        function playableUri(item) {
            return String(item.uri || "").trim()
        }

        function hasRepeatedQueuePlaceholder(items) {
            if (items.length < 4) return false
            const title = String(items[0].title || "").trim().toLowerCase()
            const artist = String(items[0].artist || "").trim().toLowerCase()
            return items.every(item => !playableUri(item)
                && String(item.title || "").trim().toLowerCase() === title
                && String(item.artist || "").trim().toLowerCase() === artist)
        }

        function mediaSearchFields(item) {
            const values = [rowTitle(item), item.subtitle, item.artist, item.album, item.uri]
            if (trackQueue) {
                const artist = (item.artist || item.subtitle || "").trim()
                if (item.title && artist) values.push(item.title + " - " + artist)
                values.push(queueSubtitle(item))
            }
            return values.map(value => searchText(value || ""))
        }
        function searchText(value) {
            return String(value).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
        }
        function moveMatch(delta) {
            if (!matches.length || !query) return false
            selectedMatchIndex = (selectedMatchIndex + delta + matches.length) % matches.length
            centerMatch()
            return true
        }
        function centerMatch() {
            if (!visible || !query || !matches.length) return
            rememberMatch(matches[selectedMatchIndex])
            mediaRows.positionViewAtIndex(selectedMatchIndex, ListView.Center)
        }
        function sameQueueTrack(a, b) {
            return !!a.uri && a.uri === b.uri && a.contextUri === b.contextUri
        }
        function rememberMatch(item) {
            selectedMediaMatch = {item: item, uniqueTrack: trackQueue && !!item.uri
                && items.filter(row => sameQueueTrack(row, item)).length === 1}
        }
        function findRememberedMatch() {
            if (!query || !selectedMediaMatch) return -1
            const previous = selectedMediaMatch.item
            if (!trackQueue)
                return previous.rowKey ? matches.findIndex(item => item.rowKey === previous.rowKey) : -1
            if (Number.isInteger(previous.index))
                return matches.findIndex(item => sameQueueTrack(item, previous) && item.index === previous.index)
            if (selectedMediaMatch.uniqueTrack && items.filter(item => sameQueueTrack(item, previous)).length === 1)
                return matches.findIndex(item => sameQueueTrack(item, previous))
            return -1
        }
        function refreshList() {
            if (refreshAvailable) refreshRequested()
        }
        function captureMediaReading() {
            if (!visible || mediaRows.atYBeginning || mediaRows.moving) return null
            const y = mediaRows.contentY
            const first = mediaRows.indexAt(1, y)
            const index = first >= 0 ? first : mediaRows.indexAt(1, y + mediaRows.spacing)
            const row = index >= 0 ? mediaRows.itemAtIndex(index) : null
            return row ? {index: index, item: row.modelData, offset: row.y - y, profile: mediaProfileRevision} : null
        }
        function restoreMediaReading() {
            const anchor = pendingMediaReading
            pendingMediaReading = null
            if (!anchor || !visible || query || !matches.length || mediaRows.moving
                    || anchor.profile !== mediaProfileRevision) return
            let match = matches.findIndex(item => trackQueue
                ? sameQueueTrack(item, anchor.item) && queueIndex(item) === queueIndex(anchor.item)
                : item.rowKey && item.rowKey === anchor.item.rowKey)
            if (match < 0 && trackQueue && !Number.isInteger(anchor.item.index)) {
                const matchingTracks = matches.filter(item => sameQueueTrack(item, anchor.item))
                if (matchingTracks.length === 1) match = matches.indexOf(matchingTracks[0])
            }
            const index = match < 0 ? Math.min(anchor.index, matches.length - 1) : match
            mediaRows.positionViewAtIndex(index, ListView.Beginning)
            mediaRows.forceLayout()
            const row = mediaRows.itemAtIndex(index)
            if (row) mediaRows.contentY = mediaInsets.clamp(row.y - anchor.offset)
        }
        function openSearch(showKeyboard) {
            if (!searchToggle.enabled) return
            searching = true
            keyboardOpen = showKeyboard
            searchInput.forceActiveFocus()
        }
        function closeSearch(resetReading) {
            const restoreFocus = !resetReading && searching && visible
            if (resetReading) pendingMediaReading = null
            keyboardOpen = false
            searching = false
            searchInput.clear()
            if (restoreFocus && searchToggle.enabled) searchToggle.forceActiveFocus()
        }

        function isPendingMediaItem(item) {
            const start = root.pendingMediaStart
            if (!start || start.command !== playCommand) return false
            const pending = start.item
            if (pending === item) return true
            if (!trackQueue) return !!pending.rowKey && pending.rowKey === item.rowKey && pending.uri === item.uri
            return Number.isInteger(queueIndex(pending)) && queueIndex(pending) === queueIndex(item)
                && sameQueueTrack(pending, item)
        }

        function queueIndex(item) {
            return Number.isInteger(item.index) && item.index >= 0 ? item.index : item.sourceIndex
        }

        function itemPayload(item) {
            return JSON.stringify({
                title: item.title || "",
                subtitle: item.subtitle || "",
                artist: item.artist || "",
                album: item.album || "",
                uri: item.uri || "",
                value: item.value || "",
                contextUri: item.contextUri || "",
                context_uri: item.context_uri || "",
                queueContext: item.queueContext || "",
                queue_context: item.queue_context || "",
                index: trackQueue ? queueIndex(item) : null
            })
        }

        anchors.fill: parent
        color: "transparent"
        z: 16
        onLoadingChanged: if (!loading) mediaPullSpinner.requested = false
        readonly property bool mediaRouteOpen: trackQueue ? root.activeScreen === "queue" : root.activeScreen === "playlists"
        onVisibleChanged: if (visible && profileReloadPending) Qt.callLater(reloadForProfile)
        onMediaRouteOpenChanged: {
            if (mediaRouteOpen) mediaInsets.rewind()
            else {
                mediaPullSpinner.requested = false
                profileReloadPending = false
                closeSearch(true)
                if (modelUpdatePending) updateMediaRows()
            }
        }
        function updateMediaRows() {
            if (visible && !query && !renderingSearch && matches.length && mediaRows.moving) {
                modelUpdatePending = true
                return
            }
            modelUpdatePending = false
            // Capture the old delegate before replacing the list model.
            const anchor = !query && !renderingSearch ? pendingMediaReading || captureMediaReading() : null
            renderingSearch = !!query
            mediaRows.model = matches
            pendingMediaReading = matches.length ? anchor : null
            const previous = findRememberedMatch()
            selectedMatchIndex = previous >= 0 ? previous : Math.max(0, Math.min(selectedMatchIndex, matches.length - 1))
            if (query) Qt.callLater(centerMatch)
            else if (anchor && matches.length) Qt.callLater(restoreMediaReading)
            else mediaInsets.rewind()
        }
        onMatchesChanged: updateMediaRows()
        Component.onCompleted: updateMediaRows()
        onItemsChanged: {
            if (!trackQueue && root.pendingMediaStart?.command === playCommand
                    && !items.some(isPendingMediaItem)) root.pendingMediaStart = null
        }
        onQueryChanged: {
            selectedMatchIndex = 0
            selectedMediaMatch = null
            if (query) Qt.callLater(centerMatch)
        }
        Connections {
            target: djconnect
            function onProfileChanged() { panel.closeSearch(true) }
            function onPairedChanged() { panel.closeSearch(true) }
        }
        Connections {
            target: root
            function onActiveChanged() {
                if (!root.active) panel.closeSearch(true)
                else if (panel.profileReloadPending) Qt.callLater(panel.reloadForProfile)
            }
            function onScreenBlankedChanged() {
                if (root.screenBlanked) panel.closeSearch(true)
                else if (panel.profileReloadPending) Qt.callLater(panel.reloadForProfile)
            }
        }
        PageFindShortcut {
            pageReady: panel.visible && searchToggle.enabled
            onActivated: panel.openSearch(false)
        }

        ModalBlocker {}

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: panel.compact ? 16 : 24
            anchors.leftMargin: root.mediaPageHorizontalInset
            anchors.rightMargin: root.mediaPageHorizontalInset
            anchors.bottomMargin: panel.keyboardOpen ? 8 : root.navigationBottomInset + 20
            spacing: panel.compact ? 10 : 16

            AppPageToolbar {
                title: panel.heading
                showLeading: panel.playCommand === "start_playlist"
                leading: [ GlassButton {
                    iconName: "back"; tertiary: true; implicitWidth: 52
                    Accessible.name: root.tr("more")
                    onClicked: root.activeScreen = "more"
                } ]
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")

                GlassButton {
                    id: searchToggle
                    objectName: "mediaSearchOpen"
                    readonly property string actionLabel: panel.searching ? root.tr("close_search") : panel.searchLabel
                    iconName: "search"
                    tertiary: true
                    implicitWidth: 52
                    foregroundColor: panel.searching ? BrandTheme.colors.actionAccent : BrandTheme.colors.text
                    Accessible.name: actionLabel
                    ToolTip.visible: hovered
                    ToolTip.text: actionLabel
                    enabled: panel.searching || panel.visibleItems.length > 0
                    onClicked: {
                        if (panel.searching) panel.closeSearch()
                        else panel.openSearch(true)
                    }
                }
                RefreshIconButton {
                    objectName: "mediaRefresh"
                    text: panel.refreshLabel
                    loading: panel.loading
                    enabled: panel.refreshAvailable
                    onClicked: panel.refreshList()
                }
            }
            Control {
                z: 2
                visible: panel.searching
                Layout.fillWidth: true
                padding: 5
                background: GlassSurface { radius: 24; interactive: true; focused: searchInput.activeFocus }
                contentItem: RowLayout {
                    spacing: 4
                    FeatureIcon { iconName: "search"; Layout.preferredWidth: 27; Layout.preferredHeight: 27 }
                    TextField {
                        id: searchInput
                        objectName: "mediaSearchInput"
                        Layout.fillWidth: true
                        Layout.minimumHeight: 48
                        background: Item {}
                        placeholderText: panel.searchLabel
                        Accessible.name: placeholderText
                        font.pixelSize: panel.compact ? 18 : 22
                        maximumLength: 120
                        selectByMouse: true
                        TapHandler { onTapped: panel.keyboardOpen = true }
                        onAccepted: {
                            if (panel.keyboardOpen) panel.keyboardOpen = false
                            else panel.moveMatch(1)
                        }
                        Keys.onUpPressed: function(event) { event.accepted = panel.moveMatch(-1) }
                        Keys.onDownPressed: function(event) { event.accepted = panel.moveMatch(1) }
                        Keys.onEscapePressed: if (panel.keyboardOpen) panel.keyboardOpen = false; else panel.closeSearch()
                    }
                    Text {
                        objectName: "mediaSearchMatchCount"
                        visible: panel.query.length > 0
                        text: panel.matches.length > 0 ? (panel.selectedMatchIndex + 1) + " / " + panel.matches.length : "0"
                        Accessible.role: Accessible.StaticText
                        Accessible.name: panel.matches.length > 0 ? text : root.tr("media_no_matches")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 16
                    }
                    GlassButton {
                        objectName: "mediaSearchPreviousMatch"
                        iconName: "arrow_up"; tertiary: true
                        Accessible.name: root.tr("logs_previous_match")
                        enabled: panel.matches.length > 0 && searchInput.text.trim().length > 0
                        onClicked: panel.moveMatch(-1)
                    }
                    GlassButton {
                        objectName: "mediaSearchNextMatch"
                        iconName: "arrow_down"; tertiary: true
                        Accessible.name: root.tr("logs_next_match")
                        enabled: panel.matches.length > 0 && searchInput.text.trim().length > 0
                        onClicked: panel.moveMatch(1)
                    }
                    GlassButton {
                        objectName: "mediaSearchClose"
                        iconName: "close"; tertiary: true; Accessible.name: root.tr("close_search")
                        onClicked: panel.closeSearch()
                    }
                }
            }
            Item {
                id: mediaViewport
                readonly property real bottomOverlay: panel.keyboardOpen ? 0 : parent.anchors.bottomMargin
                Layout.bottomMargin: -bottomOverlay
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 0
                PageScrollInsets {
                    id: mediaInsets
                    viewport: mediaRows
                    bottomInset: mediaViewport.bottomOverlay
                }
                ListView {
                    id: mediaRows
                    objectName: "mediaRows"
                    anchors.fill: parent
                    clip: true
                    flickableDirection: Flickable.VerticalFlick
                    spacing: panel.compact ? 10 : 14
                    onMovementStarted: panel.pendingMediaReading = null
                    onMovementEnded: if (panel.modelUpdatePending) Qt.callLater(panel.updateMediaRows)
                    onDraggingChanged: if (dragging) root.recordActivity()
                    onContentYChanged: if (dragging) root.recordActivity()
                    TapHandler {
                        onPressedChanged: if (pressed) root.recordActivity()
                    }
                    ScrollBar.vertical: ScrollBar {}

                    PullToRefresh {
                        objectName: "mediaPullToRefresh"
                        flickable: mediaRows
                        canRefresh: panel.visible && root.active && !root.screenBlanked
                            && panel.refreshAvailable && !djconnect.demoMode
                        onRefreshRequested: {
                            if (!canRefresh) return
                            panel.refreshList()
                            mediaPullSpinner.requested = panel.loading
                        }
                    }

                    delegate: Button {
                        id: mediaRow
                        required property var modelData
                        required property int index
                        objectName: "mediaItemRow-" + index
                        readonly property bool starting: djconnect.mediaPlaybackBusy && panel.isPendingMediaItem(modelData)
                        readonly property bool hasPlayableUri: !!panel.playableUri(modelData)
                        width: mediaRows.width
                        implicitHeight: Math.max(panel.compact ? 86 : 100, contentItem.implicitHeight + 2 * verticalPadding)
                        topPadding: panel.compact ? 9 : 13
                        bottomPadding: topPadding
                        leftPadding: panel.compact ? 12 : 16
                        rightPadding: leftPadding
                        text: panel.rowTitle(modelData)
                        Accessible.name: {
                            const artist = panel.trackQueue ? (modelData.artist || modelData.subtitle || "").trim() : ""
                            return artist ? text + " - " + artist : text
                        }
                        Accessible.description: starting ? root.tr("loading") : ""
                        enabled: hasPlayableUri && panel.playbackAvailable && !panel.loading
                            && (djconnect.demoMode || !djconnect.statusRefreshing)
                            && !panel.modelUpdatePending && !djconnect.mediaPlaybackBusy
                        opacity: enabled || starting ? 1 : 0.58
                        onClicked: {
                            if (!enabled) return
                            if (panel.query) {
                                panel.selectedMatchIndex = index
                                panel.rememberMatch(modelData)
                            }
                            root.pendingMediaStart = {command: panel.playCommand, item: modelData}
                            djconnect.playMediaItem(panel.playCommand, panel.itemPayload(modelData), true)
                            if (!djconnect.mediaPlaybackBusy) root.pendingMediaStart = null
                        }
                        background: GlassSurface {
                            introduction: true
                            radius: panel.compact ? 24 : 34
                            pressed: mediaRow.down
                            focused: mediaRow.activeFocus || (panel.query.length > 0
                                && panel.selectedMatchIndex === mediaRow.index)
                        }
                        contentItem: RowLayout {
                            spacing: panel.compact ? 12 : 17
                            MediaListArtwork {
                                objectName: "mediaArtworkTile"
                                backend: djconnect
                                artworkSource: mediaRow.modelData.imageUrl || ""
                                scopeKey: [djconnect.activeProfileId, panel.playCommand,
                                    mediaRow.modelData.uri || mediaRow.modelData.value || ""].join("|")
                                fallbackIcon: panel.iconName
                                inViewport: mediaText.onScreen && panel.visible && !root.screenBlanked
                                Layout.preferredWidth: panel.compact ? 60 : 74
                                Layout.preferredHeight: Layout.preferredWidth
                                radius: panel.compact ? 14 : 19
                            }
                            ColumnLayout {
                                id: mediaText
                                readonly property bool onScreen: mediaRow.y + mediaRow.height > mediaRows.contentY
                                    && mediaRow.y < mediaRows.contentY + mediaRows.height
                                Layout.fillWidth: true
                                spacing: 3
                                MediaOverflowText {
                                    objectName: "mediaTrackTitle"
                                    text: mediaRow.text
                                    color: BrandTheme.colors.text
                                    font.pixelSize: panel.compact ? 20 : 24
                                    font.weight: Font.DemiBold
                                    stationaryLines: 2
                                    queueLabel: panel.trackQueue
                                    inViewport: mediaText.onScreen
                                    Layout.fillWidth: true
                                }
                                MediaOverflowText {
                                    objectName: "mediaTrackSubtitle"
                                    text: panel.trackQueue ? panel.queueSubtitle(mediaRow.modelData) : ""
                                    visible: text.length > 0
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: panel.compact ? 16 : 19
                                    queueLabel: panel.trackQueue
                                    inViewport: mediaText.onScreen
                                    Layout.fillWidth: true
                                }
                            }
                            Item {
                                visible: mediaRow.hasPlayableUri
                                Layout.preferredWidth: panel.compact ? 28 : 34
                                Layout.preferredHeight: Layout.preferredWidth
                                Accessible.ignored: true
                                FeatureIcon {
                                    objectName: "mediaPlayIndicator"
                                    anchors.fill: parent
                                    visible: !mediaRow.starting
                                    iconName: "play"
                                }
                                BrandBusyIndicator {
                                    objectName: "mediaPlaySpinner"
                                    anchors.fill: parent
                                    visible: mediaRow.starting
                                    running: visible
                                }
                            }
                        }
                    }
                }
                BrandBusyIndicator {
                    id: mediaPullSpinner
                    objectName: "mediaPullRefreshSpinner"
                    property bool requested: false
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 8
                    z: 1
                    width: 40
                    height: width
                    padding: 7
                    visible: requested && panel.loading
                    running: visible
                    Accessible.name: root.tr("loading")
                    background: GlassSurface { elevated: true; radius: width / 2 }
                }
                ColumnLayout {
                    objectName: "mediaEmptyState"
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: Math.max(0, (Math.min(parent.height, 360) - height) / 2)
                    width: parent.width
                    visible: panel.matches.length === 0
                    spacing: 14
                    FeatureIcon {
                        iconName: panel.visibleItems.length > 0 ? "search" : panel.iconName
                        iconColor: BrandTheme.colors.muted
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: panel.compact ? 40 : 62
                        Layout.preferredHeight: Layout.preferredWidth
                    }
                    Text {
                        objectName: "mediaEmptyStateMessage"
                        text: panel.visibleItems.length > 0 ? root.tr("media_no_matches")
                            : panel.loading ? root.tr("loading") : panel.loadFailed ? panel.loadErrorText : panel.emptyText
                        textFormat: Text.PlainText
                        color: !panel.visibleItems.length && !panel.loading && panel.loadFailed
                            ? BrandTheme.colors.warning : BrandTheme.colors.muted
                        font.pixelSize: panel.compact ? 20 : 24
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }
                    GlassButton {
                        objectName: "mediaRetry"
                        visible: !panel.visibleItems.length && panel.loadFailed && panel.refreshAvailable
                        text: panel.refreshLabel
                        iconName: "refresh"
                        Layout.alignment: Qt.AlignHCenter
                        onClicked: panel.refreshList()
                    }
                }
            }
            SearchKeyboardDock {
                visible: panel.searching && panel.keyboardOpen
                Layout.fillWidth: true
                backend: djconnect
                target: searchInput
                keyboardName: "mediaSearchKeyboard"
                onSubmitted: panel.keyboardOpen = false
                onDismissed: panel.keyboardOpen = false
            }
        }
    }

    Timer {
        id: idleTimer
        // Restarting the timer briefly stops it during a normal touch.
        property bool expired: false
        interval: Math.max(1000, djconnect.screenTimeoutSeconds * 1000)
        running: djconnect.screenTimeoutSeconds > 0
        repeat: false
        onRunningChanged: if (running) expired = false
        onTriggered: {
            expired = true
            root.hideTransientUi()
        }
    }

    Timer {
        id: forcedWakeTimer
        interval: 10000
        repeat: false
        onTriggered: {
            root.forceScreenAwake = false
            root.forceBrightnessFull = false
        }
    }

    Timer {
        id: djResponseTimer
        interval: 20000
        repeat: false
        onTriggered: djconnect.clearDjResponse()
    }

    Timer {
        objectName: "askDjPollTimer"
        interval: 7000
        running: root.activeScreen === "askdj" && root.active && !root.screenBlanked
            && djconnect.paired && !djconnect.demoMode
        repeat: true
        triggeredOnStart: true
        onTriggered: djconnect.pollAskDjHistory()
    }

    Connections {
        target: djconnect
        function onWakeScreenRequested() {
            root.temporaryWake(10, false)
            root.restartIdleTimer()
        }
        function onTemporaryWakeRequested(seconds) {
            root.temporaryWake(seconds)
        }
        function onPlaybackTrackChanged() {
            if (root.splashVisible || (!djconnect.paired && !djconnect.demoMode) || !djconnect.hasTrackTitle)
                return
            djconnect.wakeDisplay()
            root.temporaryWake(10)
            root.showTrackArtwork(root.sessionArtworkMatchesPlayer && sharedSessionScreen.trackArtworkAvailable, true)
        }
        function onDjResponseChanged() {
            if (djconnect.djResponseVisible) {
                djResponseTimer.restart()
            } else {
                djResponseTimer.stop()
            }
        }
        function onAskDjChanged() {
            if (!djconnect.askDjBusy) root.askDjPendingQuestion = ""
            const panel = askDjLoader.item
            const messages = djconnect.askDjMessages
            if (root.askDjCompletedFavorites.length) {
                root.askDjCompletedFavorites = root.askDjCompletedFavorites.filter(ticket =>
                    messages.some(message => root.matchesAskDjActionRow(ticket, message, ticket.actionIndex,
                        (message.actions || [])[ticket.actionIndex])))
            }
            if (panel && messages.length === 0 && panel.searchOpen)
                panel.closeSearch()
            if (root.askDjClearConfirmOpen
                    && (messages.length === 0 || djconnect.askDjDeliveryKey === "ask_dj_clear_unconfirmed")) {
                root.askDjClearConfirmOpen = false
            }
        }
        function onAskDjUnsentDraft(text) {
            if (!root.active || root.screenBlanked || root.askDjPendingQuestion !== text || root.askDjDraft) return
            const panel = askDjLoader.item
            if (panel && panel.answerContext) return
            root.askDjDraft = text
            if (root.askDjPendingAnswerContext)
                root.askDjDraftAnswerContext = {text: text, context: root.askDjPendingAnswerContext}
            if (panel) panel.restoreUnsentDraft(text)
        }
        function onScreenshotRequested() {
            root.temporaryWake(10, false)
            root.restartIdleTimer()
            root.wakeDisplay()
            brightnessOverlay.beginCapture()
            Qt.callLater(brightnessOverlay.captureWindow)
        }
        function onDebugScreenRequested(screen) {
            if (root.screenBlanked) {
                root.temporaryWake(10, false)
                root.wakeDisplay()
            }
            root.splashVisible = false
            root.aboutOpen = false
            root.resetPairingConfirmOpen = false
            root.rebootConfirmOpen = false
            root.shutdownConfirmOpen = false
            root.askDjClearConfirmOpen = false
            root.closeMusicDnaConfirmation()
            if (screen === "logs") {
                djconnect.showLogs()
                return
            }
            djconnect.hideLogs()
            if (screen === "about") {
                root.activeScreen = "settings"
                root.aboutOpen = true
                return
            }
            if (screen === "queue") {
                root.activeScreen = "queue"
                djconnect.loadQueue()
                return
            }
            if (screen === "playlists") {
                root.activeScreen = "playlists"
                djconnect.loadPlaylists()
                return
            }
            if (screen === "session" || screen === "games" || screen === "settings"
                    || screen === "now" || screen === "control" || screen === "askdj") {
                root.activeScreen = screen
            }
        }
    }

    Timer {
        id: splashTimer
        interval: 1400
        running: true
        repeat: false
        onTriggered: root.splashVisible = false
    }

    Rectangle {
        anchors.fill: parent
        color: root.color
        z: -1000
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        propagateComposedEvents: true
        onPressed: function(mouse) { root.recordActivity(); mouse.accepted = false }
    }

    readonly property bool compactPlaybackActionsAvailable: djconnect.demoMode
        || (djconnect.paired && djconnect.backendAvailable && !djconnect.versionMismatchVisible)
    readonly property bool playbackSeekActionsAvailable: compactPlaybackActionsAvailable
        && djconnect.durationMilliseconds > 0 && !djconnect.busy && !djconnect.pendingOutputChoiceName.length
        && (djconnect.demoMode || (djconnect.musicBackendAvailable && djconnect.playbackSeekOutputKnown))
    Binding {
        target: djconnect
        property: "compactPlaybackProgressVisible"
        value: root.visible && !root.wallProfile && (root.activeScreen === "now" || root.activeScreen === "control")
    }
    readonly property bool playbackModeActionsAvailable: compactPlaybackActionsAvailable
        && !djconnect.busy && !djconnect.playbackModePending && !djconnect.pendingOutputChoiceName.length
        && (djconnect.demoMode || djconnect.musicBackendAvailable)
    readonly property string playbackShuffleLabel: root.tr(djconnect.shuffle ? "shuffle_on" : "shuffle_off")
    readonly property string playbackRepeatLabel: repeatLabel(djconnect.repeat)
    readonly property string playbackRepeatHelp: root.tr("session_repeat_help")
        .replace("%1", playbackRepeatLabel).replace("%2", repeatLabel(djconnect.nextPlaybackRepeatMode))

    function repeatLabel(mode) {
        return root.tr(mode === "track" ? "repeat_one" : mode === "context" ? "repeat_context" : "repeat_off")
    }

    component PlaybackActionButton: GlassButton {
        hoverEnabled: true
        ToolTip.text: Accessible.name
        ToolTip.visible: hovered && !!ToolTip.text
        ToolTip.delay: 500
    }

    component PlaybackSeekStepButton: PlaybackActionButton {
        id: stepButton
        required property int offsetMs
        property bool showInSurface: true
        iconName: offsetMs < 0 ? "seek_back_15" : "seek_forward_15"
        Accessible.name: root.tr(iconName)
        visible: showInSurface && (djconnect.demoMode || djconnect.musicBackendSupportsSeek)
        enabled: root.playbackSeekActionsAvailable
        onClicked: djconnect.seekPlayback(stepButton.offsetMs)
    }

    component PlaybackPositionControl: RowLayout {
        id: playbackPosition
        property bool controlPage: false
        objectName: controlPage ? "controlPlaybackPosition" : "nowPlaybackPosition"
        visible: djconnect.hasTrackTitle && djconnect.durationMilliseconds > 0
        readonly property int previewMs: seekPointer.lease > 0 ? seekPointer.draftMs : djconnect.pendingSeekPositionMilliseconds
        readonly property int displayedPositionMs: previewMs >= 0 ? previewMs : djconnect.compactPlaybackPositionMilliseconds
        function playbackTime(milliseconds) {
            const seconds = Math.floor(milliseconds / 1000)
            return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0")
        }
        spacing: 10
        PlaybackSeekStepButton {
            objectName: "controlSeekBack"
            offsetMs: -15000
            showInSurface: playbackPosition.controlPage
            Layout.preferredWidth: 52
            Layout.preferredHeight: 50
            padding: 0
        }
        Slider {
            id: positionSlider
            objectName: playbackPosition.controlPage ? "controlPlaybackProgress" : "nowPlaybackProgress"
            Layout.fillWidth: true
            Layout.preferredHeight: 44
            from: 0
            to: djconnect.durationMilliseconds
            stepSize: 1000
            enabled: root.playbackSeekActionsAvailable && (djconnect.demoMode || djconnect.musicBackendSupportsSeek)
            Accessible.name: root.tr("session_playback_position")
            onEnabledChanged: if (!enabled && seekPointer && seekPointer.lease) djconnect.cancelPlaybackSeek()
            onToChanged: if (seekPointer && seekPointer.lease) djconnect.cancelPlaybackSeek()
            onMoved: if (!seekPointer.pressed) {
                const lease = djconnect.beginPlaybackSeek()
                seekPointer.commitTarget(lease, Math.round(value))
            }
            Binding {
                target: positionSlider; property: "value"
                value: playbackPosition.displayedPositionMs
                restoreMode: Binding.RestoreNone
            }
            background: Rectangle {
                x: positionSlider.leftPadding
                y: (positionSlider.height - height) / 2
                width: positionSlider.availableWidth
                height: 6; radius: 3
                color: BrandTheme.alpha(BrandTheme.colors.text, "30")
                Rectangle {
                    width: parent.width * positionSlider.visualPosition
                    height: parent.height
                    radius: 3
                    color: BrandTheme.colors.text
                }
            }
            handle: Rectangle {
                width: 16; height: 16; radius: 8
                visible: positionSlider.enabled || playbackPosition.previewMs >= 0
                x: positionSlider.leftPadding + positionSlider.visualPosition * (positionSlider.availableWidth - width)
                y: (positionSlider.height - height) / 2
                color: BrandTheme.colors.text
            }
            MouseArea {
                id: seekPointer
                anchors.fill: parent
                property int lease: 0
                property int draftMs: 0
                Connections {
                    target: djconnect
                    function onPlaybackSeekCancelled() { seekPointer.lease = 0 }
                }
                function targetAt(x) {
                    const inset = positionSlider.leftPadding + positionSlider.handle.width / 2
                    const travel = Math.max(1, positionSlider.availableWidth - positionSlider.handle.width)
                    const fraction = Math.max(0, Math.min(1, (x - inset) / travel))
                    const position = positionSlider.mirrored ? 1 - fraction : fraction
                    // Keep the keyboard step separate from the touch position.
                    return Math.round(positionSlider.from + position * (positionSlider.to - positionSlider.from))
                }
                function commitTarget(ticket, target) {
                    if (!ticket) return
                    if (Math.abs(target - djconnect.compactPlaybackPositionMilliseconds) < 500)
                        djconnect.cancelPlaybackSeek()
                    else djconnect.commitPlaybackSeekMilliseconds(ticket, target)
                }
                onPressed: function(mouse) {
                    root.recordActivity()
                    positionSlider.forceActiveFocus(Qt.MouseFocusReason)
                    lease = djconnect.beginPlaybackSeek()
                    draftMs = targetAt(mouse.x)
                }
                onPositionChanged: function(mouse) {
                    if (lease) {
                        root.recordActivity()
                        draftMs = targetAt(mouse.x)
                    }
                }
                onReleased: function(mouse) {
                    const ticket = lease
                    lease = 0
                    commitTarget(ticket, targetAt(mouse.x))
                }
                onCanceled: {
                    if (lease) djconnect.cancelPlaybackSeek()
                    lease = 0
                }
            }
        }
        Text {
            objectName: playbackPosition.controlPage ? "controlPlaybackTime" : "nowPlaybackTime"
            text: playbackPosition.playbackTime(playbackPosition.displayedPositionMs)
                + " / " + playbackPosition.playbackTime(djconnect.durationMilliseconds)
            color: BrandTheme.colors.muted
            font.pixelSize: 18
        }
        PlaybackSeekStepButton {
            objectName: "controlSeekForward"
            offsetMs: 15000
            showInSurface: playbackPosition.controlPage
            Layout.preferredWidth: 52
            Layout.preferredHeight: 50
            padding: 0
        }
    }

    NavigationPageLoader {
        id: nowLoader
        visible: root.activeScreen === "now"
        z: 5
        onVisibleChanged: if (!visible) djconnect.cancelPlaybackSeek()
        sourceComponent: NowPlayingPage {}
    }

    component NowPlayingPage: Item {
        id: nowPanel
        objectName: "nowPanel"
        readonly property alias artworkTint: nowArtworkPalette.tint
        readonly property bool playbackActionsAvailable: root.compactPlaybackActionsAvailable

        AppBackground {}

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.topMargin: 16
            anchors.rightMargin: 16
            anchors.bottomMargin: root.edge + 96
            spacing: 10

            AppPageToolbar {
                title: root.playbackScreenTitle("now_playing")
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")
                Layout.fillWidth: true

                BrandBusyIndicator {
                    running: visible
                    visible: djconnect.busy && !djconnect.statusRefreshing
                    implicitWidth: 28
                    implicitHeight: 28
                }

                GlassButton {
                    iconName: "control"
                    Accessible.name: root.tr("control")
                    onClicked: root.activeScreen = "control"
                }

                RefreshIconButton {
                    id: nowRefreshButton
                    objectName: "nowRefreshButton"
                    loading: djconnect.statusRefreshing
                    enabled: !loading && !djconnect.busy
                    Layout.rightMargin: 0
                    onClicked: djconnect.manualRefresh()
                }

            }

            Item {
                id: artShell
                objectName: "nowTrackArtwork"
                Layout.fillWidth: true
                Layout.fillHeight: true

                Rectangle {
                    id: artFrame
                    anchors.centerIn: parent
                    width: Math.min(parent.width, parent.height)
                    height: width
                    radius: 8
                    color: BrandTheme.colors.background
                    border.color: BrandTheme.colors.surfaceRaised
                    border.width: 1
                    scale: djconnect.playing ? 1.0 : 0.96
                    clip: true

                    Behavior on scale {
                        NumberAnimation { duration: GlassStyle.reduceMotion ? 0 : 280; easing.type: Easing.OutCubic }
                    }

                    ArtworkPalette {
                        id: nowArtworkPalette
                        backend: djconnect; imageItem: albumArt
                        active: !root.screenBlanked
                        leaseKey: djconnect.activeProfileId + "|" + djconnect.title + "|" + djconnect.artist
                    }
                    VinylPlaceholder {
                        objectName: "nowArtworkPlaceholder"
                        anchors.fill: parent
                        radius: artFrame.radius
                        visible: albumArt.opacity < 1
                        playing: djconnect.hasTrackTitle && djconnect.playing
                    }
                    Image {
                        id: albumArt
                        objectName: "nowArtworkImage"
                        anchors.fill: parent
                        source: djconnect.imageUrl
                        sourceSize.width: width
                        sourceSize.height: height
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        cache: true
                        opacity: status === Image.Ready ? 1 : 0

                        Behavior on opacity { NumberAnimation { duration: 240 } }
                    }

                    Rectangle {
                        objectName: "nowPlaybackTextBackdrop"
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        z: 2
                        height: Math.min(parent.height, Math.max(112, parent.height * 0.34, nowPlaybackText.implicitHeight + 48))
                        gradient: Gradient {
                            orientation: Gradient.Vertical
                            GradientStop { position: 0.0; color: "#00000000" }
                            GradientStop { position: 0.44; color: "#b0000000" }
                            GradientStop { position: 1.0; color: "#e8000000" }
                        }
                    }

                    ColumnLayout {
                        id: nowPlaybackText
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.margins: 18
                        z: 3
                        spacing: 4

                        Text {
                            objectName: "nowPlaybackTitle"
                            text: djconnect.title
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 34
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            maximumLineCount: 2
                            wrapMode: Text.Wrap
                            style: Text.Raised
                            styleColor: "#aa000000"
                            Layout.fillWidth: true
                        }

                        Text {
                            objectName: "nowPlaybackArtist"
                            text: djconnect.artist
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted
                            font.pixelSize: 24
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            maximumLineCount: 2
                            wrapMode: Text.Wrap
                            style: Text.Raised
                            styleColor: "#aa000000"
                            Layout.fillWidth: true
                        }
                    }

                }

                TapHandler {
                    onTapped: {
                        if (root.suppressNextNowPanelTap) {
                            root.suppressNextNowPanelTap = false
                            return
                        }
                        root.activeScreen = "control"
                    }
                }
            }

            PlaybackPositionControl {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: Math.min(parent.width, 416)
            }

            GlassSurface {
                objectName: "nowPlaybackControls"
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: Math.min(parent.width, 416)
                Layout.preferredHeight: 76
                radius: height / 2
                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 10
                    PlaybackSeekStepButton {
                        objectName: "nowSeekBack"
                        Layout.fillWidth: true
                        offsetMs: -15000
                    }
                    PlaybackActionButton {
                        objectName: "nowPreviousTrack"
                        Layout.fillWidth: true
                        iconName: "previous"
                        Accessible.name: root.tr("session_playback_previous_track")
                        enabled: nowPanel.playbackActionsAvailable
                        onClicked: djconnect.previous()
                    }
                    PlaybackActionButton {
                        objectName: "nowTogglePlayback"
                        Layout.fillWidth: true
                        iconName: djconnect.playing ? "pause" : "play"
                        Accessible.name: root.tr(djconnect.playing ? "pause" : "play")
                        primary: true
                        enabled: nowPanel.playbackActionsAvailable
                        onClicked: djconnect.togglePlay()
                    }
                    PlaybackActionButton {
                        objectName: "nowNextTrack"
                        Layout.fillWidth: true
                        iconName: "next"
                        Accessible.name: root.tr("session_playback_next_track")
                        enabled: nowPanel.playbackActionsAvailable
                        onClicked: djconnect.next()
                    }
                    PlaybackSeekStepButton {
                        objectName: "nowSeekForward"
                        Layout.fillWidth: true
                        offsetMs: 15000
                    }
                }
            }

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                visible: djconnect.demoMode || djconnect.musicBackendSupportsShuffle || djconnect.musicBackendSupportsRepeat
                GlassButton {
                    objectName: "nowShuffle"
                    hoverEnabled: true
                    iconName: "shuffle"
                    visible: djconnect.demoMode || djconnect.musicBackendSupportsShuffle
                    checked: djconnect.shuffle
                    enabled: root.playbackModeActionsAvailable
                    Accessible.name: root.tr("shuffle")
                    Accessible.description: root.playbackShuffleLabel
                    ToolTip.text: root.playbackShuffleLabel
                    ToolTip.visible: hovered
                    onClicked: djconnect.toggleShuffle()
                }
                GlassButton {
                    objectName: "nowRepeat"
                    hoverEnabled: true
                    iconName: djconnect.repeat === "track" ? "repeat_one" : "repeat"
                    visible: djconnect.demoMode || djconnect.musicBackendSupportsRepeat
                    checked: djconnect.repeat !== "off"
                    enabled: root.playbackModeActionsAvailable
                    Accessible.name: root.tr("repeat")
                    Accessible.description: root.playbackRepeatLabel
                    ToolTip.text: root.playbackRepeatHelp
                    ToolTip.visible: hovered
                    onClicked: djconnect.cycleRepeat()
                }
            }

            GlassButton {
                objectName: "nowPlaybackOutput"
                readonly property string reportedOutput: root.currentOutputDisplayName
                visible: nowPanel.playbackActionsAvailable || reportedOutput.length > 0 || djconnect.outputDeviceChoices.length > 0
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: Math.min(parent.width, 416)
                Layout.preferredHeight: 52
                readonly property var reportedChoice: djconnect.outputDeviceId
                    ? djconnect.outputDeviceChoices.find(choice => choice.value === djconnect.outputDeviceId && choice.cached !== true)
                    : null
                iconName: "output_device"
                outputType: reportedChoice && typeof reportedChoice.type === "string" ? reportedChoice.type : ""
                text: reportedOutput || root.tr("session_output_choose")
                Accessible.name: reportedOutput ? root.tr("output_device") + ": " + reportedOutput : text
                onClicked: root.activeScreen = "control"
            }

            Text {
                objectName: "nowOutputSwitching"
                visible: djconnect.pendingOutputChoiceName.length > 0 || djconnect.outputChoiceUnconfirmed
                Layout.alignment: Qt.AlignHCenter
                Layout.maximumWidth: parent.width
                text: djconnect.outputChoiceUnconfirmed ? root.tr("session_output_switch_unconfirmed")
                    : root.tr("session_output_switching").replace("%1", () => root.pendingOutputDisplayName)
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 17
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
            }

        }

    }

    NavigationPageLoader {
        visible: root.activeScreen === "control"
        z: 10
        onVisibleChanged: {
            if (visible && !root.wallProfile) djconnect.refreshControlOutputs(false)
            else {
                djconnect.cancelControlVolume()
                djconnect.cancelPlaybackSeek()
            }
        }
        sourceComponent: PlaybackControlPage {}
    }

    component PlaybackControlPage: Rectangle {
        id: controlPanel
        objectName: "controlPanel"
        function adjustVolume(delta) {
            var lease = djconnect.beginControlVolume()
            if (lease > 0)
                djconnect.commitControlVolume(lease, Math.round(djconnect.volume + delta))
        }
        color: BrandTheme.colors.background

        AppBackground {}
        ModalBlocker {}

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.topMargin: 16
            anchors.rightMargin: 16
            anchors.bottomMargin: root.edge + 112
            spacing: 10

            AppPageToolbar {
                title: root.playbackScreenTitle("control")
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")
                Layout.fillWidth: true

                BrandBusyIndicator {
                    running: visible
                    visible: djconnect.busy && !djconnect.statusRefreshing
                    implicitWidth: 30
                    implicitHeight: 30
                }

                RefreshIconButton {
                    objectName: "controlRefreshButton"
                    loading: djconnect.statusRefreshing
                    enabled: !loading && !djconnect.busy
                    onClicked: djconnect.manualRefresh()
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                objectName: "controlTrackMetadata"
                Layout.preferredHeight: 72
                spacing: 2

                Text {
                    text: djconnect.title
                    color: BrandTheme.colors.text
                    font.pixelSize: 30
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    Layout.fillWidth: true
                }

                Text {
                    text: djconnect.artist
                    color: BrandTheme.colors.muted
                    font.pixelSize: 28
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    Layout.fillWidth: true
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.preferredHeight: 178
                enabled: root.compactPlaybackActionsAvailable
                opacity: enabled ? 1 : 0.55
                spacing: 18

                IconButton {
                    objectName: "controlPreviousTrack"
                    iconName: "previous"
                    Accessible.name: root.tr("session_playback_previous_track")
                    onClicked: djconnect.previous()
                }

                IconButton {
                    objectName: "controlTogglePlayback"
                    iconName: djconnect.playing ? "pause" : "play"
                    Accessible.name: root.tr(djconnect.playing ? "pause" : "play")
                    primary: true
                    onClicked: djconnect.togglePlay()
                }

                IconButton {
                    objectName: "controlNextTrack"
                    iconName: "next"
                    Accessible.name: root.tr("session_playback_next_track")
                    onClicked: djconnect.next()
                }
            }

            PlaybackPositionControl {
                controlPage: true
                Layout.fillWidth: true
                Layout.preferredHeight: 54
            }

            RowLayout {
                id: controlVolumeRow
                Layout.fillWidth: true
                Layout.preferredHeight: 74
                spacing: 14
                visible: !djconnect.controlVolumeRejected
                readonly property int previewPercent: controlVolumePointer.lease > 0
                    && controlVolumePointer.lease === djconnect.controlVolumeIntentLease
                    ? controlVolumePointer.draft : djconnect.pendingControlVolumePercent
                readonly property bool aboveLimit: djconnect.controlVolumeKnown && djconnect.volume > 60

                Text {
                    text: root.tr("vol")
                    color: BrandTheme.colors.muted
                    font.pixelSize: 24
                    Layout.preferredWidth: 46
                }

                PurpleButton {
                    objectName: "controlVolumeDecrease"
                    text: "-"
                    font.pixelSize: 30
                    Layout.preferredWidth: 54
                    Layout.preferredHeight: 54
                    visible: !controlVolumeRow.aboveLimit
                    enabled: djconnect.controlVolumeAvailable && djconnect.volume > 0
                    onClicked: controlPanel.adjustVolume(-10)
                }

                Slider {
                    id: controlVolumeSlider
                    objectName: "controlVolumeSlider"
                    from: 0
                    to: 60
                    visible: !controlVolumeRow.aboveLimit
                    enabled: djconnect.controlVolumeAvailable
                    stepSize: 1
                    Layout.fillWidth: true
                    Accessible.name: root.tr("vol")
                    onMoved: {
                        if (!controlVolumePointer.pressed) {
                            const target = Math.round(value)
                            const lease = djconnect.beginControlVolume()
                            if (lease > 0) djconnect.commitControlVolume(lease, target)
                        }
                    }
                    MouseArea {
                        id: controlVolumePointer
                        anchors.fill: parent
                        acceptedButtons: Qt.LeftButton
                        property int lease: 0
                        property int draft: 0

                        function valueAt(x) {
                            var slider = controlVolumeSlider
                            var halfHandle = slider.handle.width / 2
                            var travel = Math.max(1, slider.availableWidth - 2 * halfHandle)
                            var position = Math.max(0, Math.min(1, (x - slider.leftPadding - halfHandle) / travel))
                            return Math.round(slider.valueAt(slider.mirrored ? 1 - position : position))
                        }

                        onPressed: function(mouse) {
                            root.recordActivity()
                            controlVolumeSlider.forceActiveFocus(Qt.MouseFocusReason)
                            lease = djconnect.beginControlVolume()
                            draft = valueAt(mouse.x)
                        }
                        onPositionChanged: function(mouse) {
                            if (pressed && lease > 0) {
                                root.recordActivity()
                                draft = valueAt(mouse.x)
                            }
                        }
                        onReleased: function(mouse) {
                            var captured = lease
                            lease = 0
                            if (captured > 0) djconnect.commitControlVolume(captured, valueAt(mouse.x))
                        }
                        onCanceled: {
                            const captured = lease
                            lease = 0
                            if (captured > 0) djconnect.cancelControlVolume(captured)
                        }
                    }
                    Binding {
                        target: controlVolumeSlider; property: "value"
                        value: controlVolumeRow.previewPercent >= 0 ? controlVolumeRow.previewPercent : Math.min(60, djconnect.volume)
                        restoreMode: Binding.RestoreNone
                    }
                    background: Rectangle {
                        x: controlVolumeSlider.leftPadding
                        y: controlVolumeSlider.topPadding + controlVolumeSlider.availableHeight / 2 - height / 2
                        width: controlVolumeSlider.availableWidth
                        height: 10
                        radius: 5
                        color: root.moodColor("chip")

                        Rectangle {
                            width: controlVolumeSlider.visualPosition * parent.width
                            height: parent.height
                            radius: parent.radius
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: root.moodColor("sliderStart") }
                                GradientStop { position: 1.0; color: root.moodColor("sliderEnd") }
                            }
                        }
                    }
                    handle: Rectangle {
                        x: controlVolumeSlider.leftPadding + controlVolumeSlider.visualPosition * (controlVolumeSlider.availableWidth - width)
                        y: controlVolumeSlider.topPadding + controlVolumeSlider.availableHeight / 2 - height / 2
                        width: 34
                        height: 34
                        radius: 17
                        color: BrandTheme.colors.text
                        border.color: BrandTheme.colors.muted
                        border.width: 1
                    }
                }

                PurpleButton {
                    objectName: "controlVolumeIncrease"
                    text: "+"
                    font.pixelSize: 30
                    Layout.preferredWidth: 54
                    Layout.preferredHeight: 54
                    visible: !controlVolumeRow.aboveLimit
                    enabled: djconnect.controlVolumeAvailable && djconnect.volume < 60
                    onClicked: controlPanel.adjustVolume(10)
                }

                PurpleButton {
                    objectName: "controlVolumeReduceToLimit"
                    visible: controlVolumeRow.aboveLimit
                    enabled: djconnect.controlVolumeAvailable
                    Layout.fillWidth: true
                    Layout.preferredHeight: 54
                    font.pixelSize: 18
                    text: root.tr("session_volume_reduce")
                    onClicked: {
                        const lease = djconnect.beginControlVolume()
                        if (lease > 0) djconnect.commitControlVolume(lease, 60)
                    }
                }

                Text {
                    objectName: "controlVolumePercent"
                    text: controlVolumeRow.previewPercent >= 0 ? controlVolumeRow.previewPercent + "%"
                        : djconnect.controlVolumeKnown && (djconnect.demoMode || djconnect.backendAvailable)
                            ? djconnect.volume + "%" : "–"
                    color: BrandTheme.colors.text
                    font.pixelSize: 26
                    font.bold: true
                    horizontalAlignment: Text.AlignRight
                    Layout.preferredWidth: 54
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.preferredHeight: 76
                spacing: 12

                BrandComboBox {
                    id: controlOutputDeviceCombo
                    objectName: "controlOutputDeviceCombo"
                    property string noOutputDeviceLabel: root.tr("none")
                    readonly property int confirmedOutputIndex: selectedIndex()
                    property var deviceChoices: {
                        root.trVersion
                        const choices = djconnect.outputDeviceChoices
                        const selected = djconnect.outputDevice
                        return [{ "name": noOutputDeviceLabel, "value": "" }].concat(choices.length > 0 ? choices
                            : selected.length > 0 ? [{ "name": selected, "value": selected }] : [])
                    }
                    function choiceName(choice) {
                        if (typeof choice === "string") return choice
                        return ((choice && choice.name) || (choice && choice.value) || "").toString()
                    }
                    function choiceValue(choice) {
                        if (typeof choice === "string") return choice
                        return ((choice && choice.value) || (choice && choice.name) || "").toString()
                    }
                    function visibleChoiceName(choice) {
                        return root.outputDisplayName(choiceName(choice), true, choice && choice.name_from_id === true)
                    }
                    function displayName(index) {
                        if (index <= 0) return choiceName(deviceChoices[index])
                        const name = visibleChoiceName(deviceChoices[index])
                        let count = 0
                        let ordinal = 0
                        for (let i = 1; i < deviceChoices.length; i++) {
                            if (visibleChoiceName(deviceChoices[i]) !== name) continue
                            count++
                            if (i === index) ordinal = count
                        }
                        return count > 1 ? name + " (" + ordinal + ")" : name
                    }
                    function selectedIndex() {
                        const selectedId = djconnect.outputDeviceId
                        var selected = (djconnect.outputDevice || "").trim()
                        if (selected.length === 0) return 0
                        if (selectedId) {
                            for (var index = 1; index < deviceChoices.length; index++) {
                                if (choiceValue(deviceChoices[index]) === selectedId) return index
                            }
                            return 0
                        }
                        let match = 0
                        for (var i = 0; i < deviceChoices.length; i++) {
                            if (choiceName(deviceChoices[i]).trim() !== selected) continue
                            if (match > 0) return 0
                            match = i
                        }
                        return match
                    }
                    model: deviceChoices.map((choice, index) => ({
                        name: index === 0 ? noOutputDeviceLabel : visibleChoiceName(choice)
                    }))
                    textRole: "name"
                    displayText: confirmedOutputIndex > 0 ? displayName(confirmedOutputIndex)
                        : root.currentOutputDisplayName || noOutputDeviceLabel
                    Accessible.name: displayText
                    enabled: djconnect.controlAudioAvailable && djconnect.pendingOutputChoiceName.length === 0
                        && !djconnect.controlOutputsRefreshing
                    onEnabledChanged: if (!enabled && popup && popup.visible) popup.close()
                    visible: djconnect.outputDeviceChoices.length > 0
                    TapHandler {
                        parent: controlOutputDeviceCombo.popup ? controlOutputDeviceCombo.popup.contentItem : null
                        onPressedChanged: if (pressed) root.recordActivity()
                    }
                    Connections {
                        target: controlOutputDeviceCombo.popup ? controlOutputDeviceCombo.popup.contentItem : null
                        function onDraggingChanged() {
                            if (target.dragging) root.recordActivity()
                        }
                        function onContentYChanged() {
                            if (target.dragging) root.recordActivity()
                        }
                    }
                    function restoreConfirmedIndex() {
                        currentIndex = confirmedOutputIndex
                    }
                    // ComboBox resets currentIndex during model replacement.
                    onModelChanged: Qt.callLater(restoreConfirmedIndex)
                    onConfirmedOutputIndexChanged: Qt.callLater(restoreConfirmedIndex)
                    Component.onCompleted: Qt.callLater(restoreConfirmedIndex)
                    font.pixelSize: 26
                    delegate: ItemDelegate {
                        id: controlOutputRow
                        required property int index
                        readonly property var choice: controlOutputDeviceCombo.deviceChoices[index]
                        readonly property bool confirmedOutput: index > 0 && index === controlOutputDeviceCombo.confirmedOutputIndex
                        readonly property bool cached: !!choice && choice.cached === true
                        readonly property var percent: choice && choice.volume_percent
                        readonly property bool volumeRejected: confirmedOutput && !!djconnect.outputDeviceId
                            && controlOutputDeviceCombo.choiceValue(choice) === djconnect.outputDeviceId
                            && djconnect.activeOutputVolumeRejected
                        readonly property string statusLabel: cached ? root.tr("playback_output_recently_seen")
                            : typeof percent === "number" && !volumeRejected ? percent + "%" : "–"
                        width: controlOutputDeviceCombo.width
                        text: controlOutputDeviceCombo.displayName(index)
                        Accessible.description: index > 0 && statusLabel !== "–" ? statusLabel : ""
                        font.pixelSize: 28
                        highlighted: confirmedOutput || index === controlOutputDeviceCombo.highlightedIndex
                        contentItem: RowLayout {
                            spacing: 12
                            FeatureIcon {
                                objectName: "controlOutputChoiceIcon"
                                visible: controlOutputRow.index > 0
                                iconName: "output_device"
                                outputType: controlOutputRow.choice && typeof controlOutputRow.choice.type === "string"
                                    ? controlOutputRow.choice.type : ""
                                Layout.preferredWidth: 24
                                Layout.preferredHeight: 24
                            }
                            Text {
                                objectName: "controlOutputChoiceName"
                                text: controlOutputRow.text
                                textFormat: Text.PlainText
                                font: controlOutputRow.font
                                color: BrandTheme.colors.text
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                            }
                            Text {
                                objectName: "controlOutputChoiceStatus"
                                visible: controlOutputRow.index > 0
                                text: controlOutputRow.statusLabel
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 18
                                elide: Text.ElideRight
                                Layout.maximumWidth: controlOutputRow.width * 0.45
                                Accessible.ignored: true
                            }
                            Text {
                                objectName: "controlOutputChoiceCurrent"
                                visible: controlOutputRow.confirmedOutput
                                text: "✓"
                                color: BrandTheme.colors.actionAccent
                                font.pixelSize: 22
                            }
                        }
                    }
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    onActivated: function(index) {
                        if (!enabled) return
                        if (index === 0) djconnect.setOutputDevice("")
                        else if (index !== confirmedOutputIndex)
                            djconnect.setOutputChoice(choiceValue(deviceChoices[index]))
                        Qt.callLater(restoreConfirmedIndex)
                    }
                }

                Text {
                    objectName: "controlOutputInventoryState"
                    text: djconnect.controlOutputsRefreshing ? root.tr("loading")
                        : djconnect.controlOutputsStatus === "unavailable" ? root.tr("session_output_unavailable")
                        : djconnect.controlOutputsStatus === "ready" ? root.tr(djconnect.outputDeviceReported
                            ? "session_output_empty" : "playback_outputs_none_found")
                        : root.currentOutputDisplayName || root.tr("output_device")
                    visible: !controlOutputDeviceCombo.visible
                    color: BrandTheme.colors.muted
                    font.pixelSize: 24
                    wrapMode: Text.Wrap
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                }

                GlassButton {
                    id: controlRefreshOutputs
                    objectName: "controlRefreshOutputs"
                    iconName: djconnect.controlOutputsRefreshing ? "" : "refresh"
                    Accessible.name: root.tr("session_output_refresh")
                    enabled: djconnect.controlAudioAvailable
                        && !djconnect.controlOutputsRefreshing && djconnect.pendingOutputChoiceName.length === 0
                    opacity: enabled || djconnect.controlOutputsRefreshing ? 1 : 0.4
                    onClicked: djconnect.refreshControlOutputs()
                    BrandBusyIndicator {
                        anchors.centerIn: parent
                        width: 26; height: 26
                        visible: djconnect.controlOutputsRefreshing
                        running: visible
                    }
                }
            }

            Text {
                objectName: "controlOutputSwitching"
                visible: djconnect.pendingOutputChoiceName.length > 0 || djconnect.outputChoiceUnconfirmed
                Layout.fillWidth: true
                text: djconnect.outputChoiceUnconfirmed ? root.tr("session_output_switch_unconfirmed")
                    : root.tr("session_output_switching").replace("%1", () => root.pendingOutputDisplayName)
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                font.pixelSize: 17
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.preferredHeight: 126
                enabled: root.compactPlaybackActionsAvailable
                opacity: enabled ? 1 : 0.55
                spacing: 18

                IconButton {
                    objectName: "playbackControlShuffle"
                    iconName: "shuffle"
                    active: djconnect.shuffle
                    Accessible.name: root.tr("shuffle")
                    Accessible.description: root.playbackShuffleLabel
                    ToolTip.text: root.playbackShuffleLabel
                    enabled: root.playbackModeActionsAvailable && (djconnect.demoMode || djconnect.musicBackendSupportsShuffle)
                    onClicked: djconnect.toggleShuffle()
                }

                IconButton {
                    id: controlFavorite
                    objectName: "playbackControlFavorite"
                    property bool favoritePressCurrent: false
                    iconName: djconnect.currentTrackFavorite ? "heartFilled" : "heart"
                    active: djconnect.currentTrackFavorite
                    Accessible.name: root.tr(djconnect.currentTrackFavorite ? "session_favorite_remove" : "session_favorite_add")
                    enabled: djconnect.favoriteAvailable && !djconnect.favoriteBusy
                        && (!djconnect.currentTrackFavorite || djconnect.favoriteRemovalAvailable)
                    waiting: djconnect.favoriteAvailable && djconnect.favoriteBusy
                    opacity: djconnect.favoriteAvailable ? 1.0 : 0.0
                    onPressed: favoritePressCurrent = enabled
                    onCanceled: favoritePressCurrent = false
                    onEnabledChanged: if (!enabled) favoritePressCurrent = false
                    onClicked: {
                        if (!favoritePressCurrent) return
                        favoritePressCurrent = false
                        if (djconnect.currentTrackFavorite) djconnect.removeCurrentTrackFavorite()
                        else djconnect.saveCurrentTrack()
                    }
                    Connections {
                        target: djconnect
                        function onFavoriteChanged() { controlFavorite.favoritePressCurrent = false }
                    }
                }

                IconButton {
                    objectName: "playbackControlRepeat"
                    iconName: djconnect.repeat === "track" ? "repeatOne" : djconnect.repeat === "context" ? "repeat" : "repeatOff"
                    active: djconnect.repeat !== "off"
                    Accessible.name: root.tr("repeat")
                    Accessible.description: root.playbackRepeatLabel
                    ToolTip.text: root.playbackRepeatHelp
                    enabled: root.playbackModeActionsAvailable && (djconnect.demoMode || djconnect.musicBackendSupportsRepeat)
                    onClicked: djconnect.cycleRepeat()
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.preferredHeight: 24
                spacing: 9

                Rectangle {
                    width: 14
                    height: 14
                    radius: 7
                    color: djconnect.paired ? (djconnect.backendAvailable ? BrandTheme.colors.success : BrandTheme.colors.danger) : BrandTheme.colors.warning
                    Layout.alignment: Qt.AlignVCenter
                }

                Text {
                    text: djconnect.statusText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 16
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                    }
                }
            }

        }

    property string askDjExportStatus: ""
    property string musicDnaExportStatus: ""
    readonly property int exportProfileRevision: djconnect.musicDnaContextRevision
    readonly property bool canTransferProfileData: djconnect.paired && djconnect.personalProfileExportAllowed
        && djconnect.backendAvailable && !djconnect.demoMode && !djconnect.versionMismatchVisible
    onExportProfileRevisionChanged: clearExportStatus()
    onCanTransferProfileDataChanged: if (!canTransferProfileData) clearExportStatus()

    function clearExportStatus() {
        askDjExportStatus = ""
        musicDnaExportStatus = ""
    }
    Connections {
        target: djconnect
        function onProfileExportProgress(revision, musicDna, status) {
            if (revision !== root.exportProfileRevision || !root.canTransferProfileData) return
            if (musicDna) root.musicDnaExportStatus = status
            else root.askDjExportStatus = status
        }
    }

    NavigationPageLoader {
        visible: root.settingsOpen && (djconnect.paired || djconnect.demoMode)
        z: 10
        sourceComponent: SettingsPage {}
    }

    component AnswerLinkRow: AbstractButton {
        id: answerLink
        required property var modelData
        objectName: "askDjAnswerLink"
        readonly property string destination: modelData.url || ""
        readonly property string sourceDescription: modelData.isSource && modelData.source === "spotify_playback_context"
            ? root.tr("ask_dj_source_current_playback") : ""
        readonly property string linkSubtitle: sourceDescription || modelData.host || ""
        readonly property string linkTitle: modelData.title || ""
        Layout.fillWidth: true
        Layout.preferredHeight: Math.max(44, contentItem.implicitHeight + 8)
        text: {
            if (modelData.isSource && linkTitle === "spotify_playback_context")
                return root.tr("ask_dj_source_current_playback")
            if (linkTitle && linkTitle !== destination) return linkTitle
            return sourceDescription || modelData.host || destination
        }
        enabled: destination.length > 0 && !/^djconnect-source:/i.test(destination)
        Accessible.role: enabled ? Accessible.Link : Accessible.StaticText
        Accessible.description: linkSubtitle === text || destination === text ? "" : linkSubtitle
        onClicked: if (enabled) Qt.openUrlExternally(destination)

        contentItem: ColumnLayout {
            spacing: 2
            Text {
                text: answerLink.text
                textFormat: Text.PlainText
                color: answerLink.enabled ? BrandTheme.colors.cyan : BrandTheme.colors.muted
                font.pixelSize: 17
                wrapMode: Text.Wrap
                verticalAlignment: Text.AlignVCenter
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
            Text {
                visible: text.length > 0 && text !== answerLink.text && answerLink.destination !== answerLink.text
                text: answerLink.linkSubtitle
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 15
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
        }

        background: GlassSurface {
            visible: answerLink.enabled && (answerLink.activeFocus || answerLink.down)
            radius: 8
            focused: answerLink.activeFocus
            pressed: answerLink.down
        }
    }

    component AboutTextAction: Button {
        id: action
        Accessible.name: text
        property int textAlignment: Text.AlignLeft
        property bool wrapText: true
        activeFocusOnTab: true
        focusPolicy: Qt.StrongFocus
        padding: 4
        implicitWidth: Math.max(48, implicitContentWidth + leftPadding + rightPadding)
        implicitHeight: Math.max(48, implicitContentHeight + topPadding + bottomPadding)
        background: null
        Keys.onReturnPressed: { if (enabled) clicked() }
        Keys.onEnterPressed: { if (enabled) clicked() }
        contentItem: Text {
            text: action.text
            textFormat: Text.PlainText
            color: action.enabled ? BrandTheme.colors.text : BrandTheme.colors.muted
            font.pixelSize: root.wallProfile ? 20 : 16
            font.underline: action.enabled
            font.bold: action.visualFocus || action.hovered || action.down
            horizontalAlignment: action.textAlignment
            verticalAlignment: Text.AlignVCenter
            wrapMode: action.wrapText ? Text.Wrap : Text.NoWrap
            Accessible.ignored: true
        }
    }

    component AboutFieldGrid: GridLayout {
        columns: root.width < 900 ? 1 : 2
        columnSpacing: 18
        rowSpacing: columns === 1 ? 5 : 10
        Layout.fillWidth: true
    }

    component AboutReadout: Text {
        Accessible.role: Accessible.StaticText
        Accessible.name: text
    }

    component AboutHeading: AboutReadout {
        Accessible.role: Accessible.Heading
    }

    component AboutFieldLabel: AboutReadout {
        readonly property bool stacked: root.width < 900
        color: BrandTheme.colors.muted
        font.pixelSize: 20
        font.bold: true
        textFormat: Text.PlainText
        horizontalAlignment: stacked ? Text.AlignLeft : Text.AlignRight
        Layout.fillWidth: stacked
        Layout.preferredWidth: stacked ? -1 : 260
        Layout.topMargin: stacked ? 6 : 0
        wrapMode: Text.Wrap
    }

    component AboutValue: TextEdit {
        Accessible.name: text
        property color valueColor: BrandTheme.colors.text
        textFormat: TextEdit.PlainText
        color: valueColor
        font.pixelSize: 20
        wrapMode: TextEdit.Wrap
        readOnly: true
        selectByMouse: true
        verticalAlignment: TextEdit.AlignVCenter
        Layout.fillWidth: true
    }

    component ProfileExportStatusLabel: Text {
        required property string status
        required property string keyPrefix
        readonly property bool sharedStatus: status === "saving" || status === "read_failed"
        text: !status ? "" : root.tr((sharedStatus ? "profile_export" : keyPrefix) + "_" + status)
        textFormat: Text.PlainText
        color: status === "failed" || status === "read_failed" ? BrandTheme.colors.danger
            : (status === "saved" ? BrandTheme.colors.success : BrandTheme.colors.muted)
        visible: status.length > 0
        font.pixelSize: 17
        wrapMode: Text.WordWrap
        Layout.fillWidth: true
    }

    component SettingsPage: Rectangle {
        id: settingsPanel
        objectName: "settingsPanel"
        property bool logDisableFailed: false
        color: "transparent"
        readonly property bool musicDnaConsentAvailable: djconnect.musicDnaLoaded && djconnect.musicDnaConsentKnown
        readonly property bool canReadMusicDna: djconnect.paired && djconnect.backendAvailable
            && !djconnect.demoMode && !djconnect.versionMismatchVisible
        readonly property bool canChangeMusicDna: musicDnaConsentAvailable && !djconnect.musicDnaBusy
            && (djconnect.paired || djconnect.demoMode)
        readonly property bool canTransferMusicDna: root.canTransferProfileData && canChangeMusicDna && djconnect.musicDnaEnabled
        readonly property bool canExportAskDj: root.canTransferProfileData && !djconnect.askDjBusy

        GlassPopup {
            id: disableLoggingPopup
            anchors.centerIn: parent
            width: Math.min(parent.width - 40, 520)
            padding: 24
            modal: true
            readonly property bool canDisable: settingsPanel.visible && djconnect.logLevel !== "OFF"
            onCanDisableChanged: if (!canDisable) close()

            contentItem: ColumnLayout {
                spacing: 16
                Text {
                    objectName: "disableLoggingTitle"
                    text: root.tr("disable_logging_title")
                    color: BrandTheme.colors.text
                    font.bold: true
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                Text {
                    text: root.tr("disable_logging_message")
                    color: BrandTheme.colors.muted
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                DangerButton {
                    objectName: "disableLoggingConfirm"
                    text: root.tr("disable_logging_confirm")
                    enabled: disableLoggingPopup.canDisable
                    Layout.fillWidth: true
                    onClicked: {
                        disableLoggingPopup.close()
                        settingsPanel.logDisableFailed = !djconnect.setLogLevel("OFF")
                    }
                }
                GlassButton {
                    objectName: "disableLoggingCancel"
                    text: root.tr("cancel")
                    Layout.fillWidth: true
                    onClicked: disableLoggingPopup.close()
                }
            }
        }

        GlassPopup {
            id: profileExportPreview
            objectName: "profileExportPreview"
            anchors.centerIn: parent
            width: Math.min(parent.width - 40, 560)
            padding: 24
            modal: true
            property int profileRevision: 0
            property bool musicDna: false
            property url proposedDestination: ""
            readonly property bool isCurrent: settingsPanel.visible && profileRevision === djconnect.musicDnaContextRevision
                && root.canTransferProfileData && (!musicDna || djconnect.musicDnaEnabled)
            onIsCurrentChanged: if (!isCurrent) close()
            onClosed: proposedDestination = ""
            function review(exportMusicDna) {
                musicDna = exportMusicDna
                profileRevision = djconnect.musicDnaContextRevision
                if (!isCurrent) return
                proposedDestination = djconnect.profileExportDestination(profileExportDialog.currentFolder, musicDna)
                open()
            }
            contentItem: ColumnLayout {
                spacing: 16
                Text {
                    text: root.tr(profileExportPreview.musicDna ? "music_dna_export" : "ask_dj_export")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.text
                    font.bold: true
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "profileExportDescription"
                    text: root.tr(profileExportPreview.musicDna ? "music_dna_export_review" : "ask_dj_export_review")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 18
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                TextEdit {
                    objectName: "profileExportFilename"
                    text: String(profileExportPreview.proposedDestination).split("/").pop()
                    visible: text.length > 0
                    textFormat: TextEdit.PlainText
                    color: BrandTheme.colors.text
                    font.pixelSize: 18
                    wrapMode: TextEdit.Wrap
                    Layout.fillWidth: true
                    readOnly: true
                    selectByMouse: true
                    selectByKeyboard: true
                    onTextChanged: deselect()
                    onVisibleChanged: if (!visible) deselect()
                }
                GlassButton {
                    objectName: "profileExportChooseFile"
                    text: root.tr("profile_export_choose_file")
                    Layout.fillWidth: true
                    primary: true
                    enabled: profileExportPreview.isCurrent && (profileExportPreview.musicDna
                        ? settingsPanel.canTransferMusicDna : settingsPanel.canExportAskDj)
                    onClicked: {
                        if (!enabled) return
                        profileExportDialog.musicDna = profileExportPreview.musicDna
                        profileExportDialog.profileRevision = profileExportPreview.profileRevision
                        profileExportDialog.selectedFile = profileExportPreview.proposedDestination
                        profileExportPreview.close()
                        profileExportDialog.open()
                    }
                }
                GlassButton {
                    objectName: "profileExportCancel"
                    text: root.tr("cancel")
                    Layout.fillWidth: true
                    onClicked: profileExportPreview.close()
                }
            }
        }

        FileDialog {
            id: profileExportDialog
            objectName: "profileExportDialog"
            property int profileRevision: 0
            property bool musicDna: false
            readonly property bool isCurrent: settingsPanel.visible && profileRevision === root.exportProfileRevision
                && root.canTransferProfileData && (!musicDna || djconnect.musicDnaEnabled)
            onIsCurrentChanged: if (!isCurrent && visible) close()
            title: root.tr(musicDna ? "music_dna_export" : "ask_dj_export")
            fileMode: FileDialog.SaveFile
            options: FileDialog.DontUseNativeDialog
            defaultSuffix: "json"
            nameFilters: ["JSON (*.json)"]
            onAccepted: {
                if (!isCurrent) return
                if (musicDna) djconnect.exportMusicDna(selectedFile, profileRevision)
                else djconnect.exportAskDjHistory(selectedFile, profileRevision)
            }
        }

        FileDialog {
            id: musicDnaImportDialog
            objectName: "musicDnaImportDialog"
            property int profileRevision: 0
            readonly property bool isCurrent: settingsPanel.visible && profileRevision === root.exportProfileRevision
                && root.canTransferProfileData && djconnect.musicDnaLoaded && djconnect.musicDnaEnabled
            onIsCurrentChanged: if (!isCurrent && visible) close()
            title: root.tr("music_dna_import")
            options: FileDialog.DontUseNativeDialog
            nameFilters: ["JSON (*.json)"]
            onAccepted: if (isCurrent) djconnect.prepareMusicDnaImport(selectedFile, profileRevision)
        }

        GlassPopup {
            id: musicDnaImportPreview
            objectName: "musicDnaImportPreview"
            readonly property bool finished: djconnect.musicDnaImportSaved || djconnect.musicDnaImportFailureKey.length > 0
            anchors.centerIn: parent
            width: Math.min(parent.width - 40, 560)
            padding: 24
            modal: true
            closePolicy: Popup.NoAutoClose
            visible: settingsPanel.visible && !!djconnect.musicDnaImportPreview.filename
            contentItem: ColumnLayout {
                spacing: 16
                Text {
                    text: djconnect.musicDnaImportPreview.filename || ""
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "musicDnaImportUpdatedAt"
                    readonly property string updatedTime: {
                        root.trVersion
                        return djconnect.djSession.formatTimestamp(djconnect.musicDnaImportPreview.updatedAt || "", true)
                    }
                    visible: updatedTime.length > 0
                    text: root.tr("music_dna_updated_at").replace("%1", updatedTime)
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 18
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "musicDnaImportExportedAt"
                    readonly property string exportedTime: {
                        root.trVersion
                        return djconnect.djSession.formatTimestamp(djconnect.musicDnaImportPreview.exportedAt || "", true)
                    }
                    visible: exportedTime.length > 0
                    text: root.tr("music_dna_exported_at").replace("%1", exportedTime)
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 18
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "musicDnaImportExportOrigin"
                    readonly property string clientLabel: djconnect.musicDnaImportPreview.exportClientLabel || ""
                    visible: clientLabel.length > 0
                    text: visible ? root.tr("music_dna_export_origin").replace("%1", root.tr(clientLabel)) : ""
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 18
                    Layout.fillWidth: true
                }
                GridLayout {
                    id: importCounts
                    objectName: "musicDnaImportCounts"
                    readonly property var counts: djconnect.musicDnaImportPreview.counts || []
                    columns: 2
                    rowSpacing: 8
                    columnSpacing: 10
                    Layout.fillWidth: true

                    Repeater {
                        model: ["music_dna_card_tracks", "music_dna_card_artists",
                            "music_dna_card_genres", "music_dna_import_generation"]
                        delegate: Rectangle {
                            objectName: "musicDnaImportStat"
                            required property string modelData
                            readonly property var value: {
                                if (modelData === "music_dna_import_generation")
                                    return djconnect.musicDnaImportPreview.generation
                                return importCounts.counts.find(count => count.label === modelData)?.value
                            }
                            radius: 7
                            color: BrandTheme.alpha(BrandTheme.colors.text, "14")
                            implicitHeight: importStatLabels.implicitHeight + 12
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            Layout.preferredWidth: 1
                            ColumnLayout {
                                id: importStatLabels
                                anchors.fill: parent
                                anchors.margins: 6
                                spacing: 2
                                Text {
                                    objectName: "musicDnaImportCountLabel"
                                    text: root.tr(modelData)
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 16
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }
                                Text {
                                    objectName: "musicDnaImportCountValue"
                                    text: typeof value === "number" ? value.toLocaleString(Qt.locale(djconnect.language), "f", 0) : "–"
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.text
                                    font.bold: true
                                    font.pixelSize: 22
                                    wrapMode: Text.WrapAnywhere
                                    Layout.fillWidth: true
                                }
                            }
                        }
                    }
                }
                Text {
                    objectName: "musicDnaImportMessage"
                    readonly property string failureKey: djconnect.musicDnaImportFailureKey
                    text: {
                        if (failureKey) return root.tr(failureKey)
                        if (djconnect.musicDnaImportSaved) return root.tr("music_dna_import_saved")
                        if (djconnect.musicDnaImportUploading) return root.tr("music_dna_import_uploading")
                        if (!djconnect.backendAvailable) return root.tr("music_dna_import_requires_connection")
                        return root.tr("music_dna_import_confirm")
                    }
                    color: failureKey ? BrandTheme.colors.danger
                                      : (djconnect.musicDnaImportSaved ? BrandTheme.colors.success : BrandTheme.colors.muted)
                    textFormat: Text.PlainText
                    font.pixelSize: 20
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    id: importConfirm
                    objectName: "musicDnaImportConfirm"
                    readonly property bool uploading: djconnect.musicDnaImportUploading
                    text: root.tr("music_dna_import_upload")
                    wrapText: true
                    leftPadding: uploading ? 50 : padding
                    primary: true
                    visible: !musicDnaImportPreview.finished
                    enabled: visible && settingsPanel.canTransferMusicDna
                    opacity: enabled || uploading ? 1 : 0.5
                    Layout.fillWidth: true
                    onClicked: djconnect.confirmMusicDnaImport()
                    BrandBusyIndicator {
                        objectName: "musicDnaImportSpinner"
                        anchors.left: parent.left
                        anchors.leftMargin: 14
                        anchors.verticalCenter: parent.verticalCenter
                        width: 26
                        height: width
                        visible: importConfirm.uploading
                        running: visible
                    }
                }
                GlassButton {
                    objectName: "musicDnaImportClose"
                    text: root.tr(djconnect.musicDnaImportSaved ? "done"
                        : (musicDnaImportPreview.finished ? "close" : "cancel"))
                    primary: musicDnaImportPreview.finished
                    enabled: musicDnaImportPreview.finished || !djconnect.musicDnaBusy
                    Layout.fillWidth: true
                    onClicked: djconnect.cancelMusicDnaImport()
                }
            }
        }

        ProfileReadOnOpen {
            surfaceVisible: settingsPanel.visible && settingsPanel.canReadMusicDna
            busy: djconnect.musicDnaBusy
            loaded: djconnect.musicDnaLoaded
            onRequested: djconnect.loadMusicDna()
        }

        onVisibleChanged: {
            if (visible && settingsScroll.contentItem) {
                settingsScroll.insetBounds.rewind()
            } else if (!visible) djconnect.cancelMusicDnaImport()
        }

        function languageIndex() {
            const selected = djconnect.languageFollowsSystem ? "system" : djconnect.language
            for (var i = 0; i < languageBox.model.length; i++) {
                if (languageBox.model[i].code === selected) return i
            }
            return 0
        }


        PageToolbar {
            id: settingsToolbar
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 22
            anchors.leftMargin: root.detailSideInset + anchors.margins
            anchors.rightMargin: anchors.leftMargin
            title: root.tr("setup_title")
            leading: [ GlassButton { objectName: "settingsBack"; iconName: "back"; tertiary: true; implicitWidth: 52; Accessible.name: root.tr("more"); onClicked: root.activeScreen = "more" } ]
        }

        PageScrollView {
            id: settingsScroll
            objectName: "settingsScroll"
            readonly property int gutter: settingsPanel.width < 900 ? 18 : 24
            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
            anchors.top: settingsToolbar.bottom
            anchors.topMargin: gutter
            anchors.leftMargin: root.detailSideInset + gutter
            anchors.rightMargin: anchors.leftMargin
            bottomOverlay: root.navigationBottomInset + 18
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            contentWidth: availableWidth
            contentHeight: settingsGroups.height
            TapHandler {
                onPressedChanged: if (pressed) root.recordActivity()
            }
            Connections {
                target: settingsScroll.insetBounds.viewport
                function onDraggingChanged() {
                    if (target.dragging) root.recordActivity()
                }
                function onContentYChanged() {
                    if (target.dragging) root.recordActivity()
                }
            }

            function revealKeyboardFocus() {
                const item = root.activeFocusItem
                if (!visible || !item || item.visualFocus !== true || !contentItem) return
                let current = item
                while (current && current !== settingsGroups) current = current.parent
                if (!current) return
                const flick = contentItem
                const position = item.mapToItem(flick.contentItem, 0, 0).y
                const y = flick.contentY
                const leading = 12
                const trailing = settingsScroll.bottomOverlay + 12
                const targetY = position < y + leading ? position - leading
                    : position + item.height > y + flick.height - trailing ? position + item.height + trailing - flick.height : y
                flick.contentY = settingsScroll.insetBounds.clamp(targetY)
            }

            Connections {
                target: root
                enabled: settingsScroll.visible
                function onActiveFocusItemChanged() {
                    Qt.callLater(settingsScroll.revealKeyboardFocus)
                }
            }

            ColumnLayout {
                id: settingsGroups
                objectName: "settingsGroups"
                width: settingsScroll.availableWidth
                height: implicitHeight
                spacing: 16

                SettingsGroup {
                    objectName: "settingsAppGroup"
                    title: root.tr("about_app_heading")
                    iconName: "settings"

                    SettingsRow {
                        title: root.tr("settings_app_language")
                        SettingsChoice {
                            id: languageBox
                            objectName: "settingsLanguage"
                            Accessible.name: root.tr("settings_app_language")
                            model: [
                                { code: "system", label: root.tr("system_language") },
                                { code: "en", label: "English" },
                                { code: "nl", label: "Nederlands" },
                                { code: "de", label: "Deutsch" },
                                { code: "fr", label: "Français" },
                                { code: "es", label: "Español" }
                            ]
                            textRole: "label"
                            valueRole: "code"
                            currentIndex: settingsPanel.languageIndex()
                            displayText: currentValue === "system" ? currentText + " (" + djconnect.languageName + ")" : currentText
                            onActivated: djconnect.setLanguage(currentValue)
                        }
                    }
                    SettingsRow {
                        id: glassPreference
                        title: root.tr("glass_title")
                        caption: root.tr("glass_description")
                        additionalCaption: root.liquidGlassEnabled && !GlassStyle.hardware ? root.tr("glass_fallback") : ""
                        BrandSwitch {
                            objectName: "glassAppearanceToggle"
                            Layout.minimumHeight: 48
                            checked: djconnect.glassEnabled
                            onToggled: djconnect.setGlassEnabled(checked)
                            Accessible.name: glassPreference.title
                            Accessible.description: [glassPreference.caption, glassPreference.additionalCaption].filter(Boolean).join(" ")
                        }
                    }
                    SettingsActionRow {
                        objectName: "settingsDemoMode"
                        destructive: djconnect.demoMode
                        fieldLabel: root.tr("demo_mode")
                        iconName: "play_circle"
                        text: djconnect.demoMode ? root.tr("exit_demo") : root.tr("start_demo_mode")
                        enabled: djconnect.demoMode || (!djconnect.busy && !djconnect.statusRefreshing
                            && !djconnect.askDjBusy && !djconnect.sharedSettingsBusy
                            && !djconnect.djSession.busy && !djconnect.djSession.questionBusy)
                        onClicked: {
                            if (djconnect.demoMode) {
                                root.leaveDemoMode()
                            } else if (djconnect.enterDemoMode()) {
                                root.activeScreen = "session"
                            }
                        }
                    }
                    SettingsActionRow {
                        objectName: "settingsPairAgain"
                        fieldLabel: root.tr("settings_pairing")
                        iconName: "refresh"
                        visible: !djconnect.demoMode
                        text: root.tr("settings_pair_app_again")
                        destructive: true
                        onClicked: root.resetPairingConfirmOpen = true
                    }
                    SettingsRow {
                        title: root.tr("log_level")
                        SettingsChoice {
                            id: logLevelBox
                            objectName: "settingsLogLevel"
                            model: ["OFF", "DEBUG", "INFO", "WARNING", "ERROR"]
                            currentIndex: model.indexOf(djconnect.logLevel)
                            displayText: currentText ? root.tr("log_level_" + currentText.toLowerCase()) : ""
                            formatOption: (value) => root.tr("log_level_" + value.toLowerCase())
                            Accessible.name: root.tr("log_level")
                            onActivated: function(index) {
                                settingsPanel.logDisableFailed = false
                                const level = model[index]
                                if (level === "OFF" && disableLoggingPopup.canDisable) {
                                    currentIndex = Qt.binding(() => model.indexOf(djconnect.logLevel))
                                    disableLoggingPopup.open()
                                } else {
                                    djconnect.setLogLevel(level)
                                }
                            }
                        }
                    }
                    Text {
                        objectName: "settingsLogDisableFailed"
                        visible: settingsPanel.logDisableFailed && djconnect.logLevel !== "OFF"
                        text: root.tr("disable_logging_failed")
                        color: BrandTheme.colors.danger
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        font.pixelSize: 17
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Accessible.role: Accessible.AlertMessage
                    }
                }

                SettingsGroup {
                    objectName: "settingsProfileHeading"
                    title: root.tr("settings_profile")
                    iconName: "persona"

                    SettingsActionRow {
                        objectName: "askDjExportButton"
                        fieldLabel: root.tr("settings_chat_history")
                        iconName: "chat"
                        text: root.tr("settings_export")
                        enabled: settingsPanel.canExportAskDj
                        onClicked: profileExportPreview.review(false)
                    }
                    ProfileExportStatusLabel {
                        objectName: "askDjExportStatus"
                        status: root.askDjExportStatus
                        keyPrefix: "ask_dj_export"
                    }
                }

                SettingsGroup {
                    objectName: "settingsMusicDnaGroup"
                    title: root.tr("music_dna")
                    iconName: "musicdna"
                    Text {
                        objectName: "musicDnaSettingsStatusText"
                        text: {
                            if (!settingsPanel.musicDnaConsentAvailable) {
                                return djconnect.musicDnaBusy ? root.tr("music_dna_loading_profile")
                                    : djconnect.musicDnaError || root.tr("music_dna_profile_unavailable")
                            }
                            return djconnect.musicDnaEnabled ? root.tr("music_dna_settings_enabled_description")
                                : root.tr("music_dna_settings_disabled_description")
                        }
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                    }
                    SettingsActionRow {
                        objectName: "musicDnaSettingsToggle"
                        visible: settingsPanel.musicDnaConsentAvailable
                        fieldLabel: root.tr("music_dna")
                        iconName: "heart"
                        text: djconnect.musicDnaEnabled ? root.tr("music_dna_disable") : root.tr("music_dna_enable")
                        enabled: settingsPanel.canChangeMusicDna
                        onClicked: {
                            if (djconnect.musicDnaEnabled) {
                                root.musicDnaConfirmationRevision = djconnect.musicDnaContextRevision
                                root.musicDnaDisableConfirmOpen = true
                            } else {
                                root.openMusicDnaPrompt(false)
                            }
                        }
                    }
                    SettingsActionRow {
                        objectName: "musicDnaSettingsRetry"
                        fieldLabel: root.tr("music_dna")
                        iconName: "refresh"
                        text: root.tr("retry")
                        visible: !settingsPanel.musicDnaConsentAvailable && settingsPanel.canReadMusicDna
                            && !djconnect.musicDnaBusy && djconnect.musicDnaError.length > 0
                        enabled: visible && root.active && !root.screenBlanked
                        onClicked: djconnect.refreshMusicDna()
                    }
                    SettingsActionRow {
                        objectName: "musicDnaSettingsClear"
                        fieldLabel: root.tr("settings_listening_profile")
                        iconName: "trash"
                        text: root.tr("settings_clear")
                        visible: settingsPanel.musicDnaConsentAvailable && djconnect.musicDnaEnabled
                        enabled: djconnect.musicDnaEnabled && settingsPanel.canChangeMusicDna
                        destructive: true
                        onClicked: {
                            root.musicDnaConfirmationRevision = djconnect.musicDnaContextRevision
                            root.musicDnaClearConfirmOpen = true
                        }
                    }
                    SettingsActionRow {
                        objectName: "musicDnaExportButton"
                        fieldLabel: root.tr("settings_listening_profile")
                        iconName: "share"
                        text: root.tr("settings_export")
                        enabled: settingsPanel.canTransferMusicDna
                        onClicked: profileExportPreview.review(true)
                    }
                    ProfileExportStatusLabel {
                        objectName: "musicDnaExportStatus"
                        status: root.musicDnaExportStatus
                        keyPrefix: "music_dna_export"
                    }
                    SettingsActionRow {
                        objectName: "musicDnaImportButton"
                        fieldLabel: root.tr("settings_listening_profile")
                        iconName: "document"
                        text: root.tr("settings_import")
                        enabled: settingsPanel.canTransferMusicDna
                        onClicked: {
                            if (!enabled) return
                            musicDnaImportDialog.profileRevision = djconnect.musicDnaContextRevision
                            musicDnaImportDialog.open()
                        }
                    }
                    Text {
                        objectName: "musicDnaImportFileError"
                        visible: !!djconnect.musicDnaImportFailureKey && !djconnect.musicDnaImportPreview.filename
                        text: visible ? root.tr(djconnect.musicDnaImportFailureKey) : ""
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.danger
                        font.pixelSize: 17
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Accessible.role: Accessible.AlertMessage
                    }
                }

                SettingsGroup {
                    objectName: "settingsDisplayGroup"
                    title: root.tr("settings_display_group")
                    iconName: "control"

                    SettingsRow {
                        title: root.tr("settings_reduce_motion")
                        BrandSwitch {
                            objectName: "settingsReduceMotion"
                            Layout.minimumHeight: 48
                            Accessible.name: root.tr("settings_reduce_motion")
                            checked: djconnect.reduceMotion
                            onToggled: djconnect.setReduceMotion(checked)
                        }
                    }

                    SettingsRow {
                        title: root.tr("screen_off")
                        SettingsChoice {
                            objectName: "settingsScreenTimeout"
                            readonly property var timeoutChoices: [30, 60, 90, 120, 180, 240, 300, 600]
                            model: timeoutChoices.map(seconds => root.tr("session_refresh_seconds").replace("%1", seconds))
                            currentIndex: Math.max(0, timeoutChoices.indexOf(djconnect.screenTimeoutSeconds))
                            Accessible.name: root.tr("screen_off")
                            onActivated: function(index) { djconnect.setScreenTimeoutSeconds(timeoutChoices[index]) }
                        }
                    }
                    SettingsRow {
                        title: root.tr("brightness")
                        Slider {
                            id: brightnessSlider
                            objectName: "settingsBrightness"
                            Accessible.name: root.tr("brightness")
                            Accessible.description: Math.round(value) + "%"
                            Layout.minimumWidth: 72
                            Layout.minimumHeight: 48
                            from: 10
                            to: 100
                            stepSize: 1
                            value: djconnect.screenBrightnessPercent
                            Layout.fillWidth: true
                            onMoved: {
                                const percent = Math.round(value)
                                if (pressed) root.brightnessPreviewPercent = percent
                                else djconnect.setScreenBrightnessPercent(percent)
                            }
                            onPressedChanged: {
                                if (pressed || root.brightnessPreviewPercent < 0) return
                                if (visible && root.activeScreen === "settings" && !root.aboutOpen)
                                    djconnect.setScreenBrightnessPercent(root.brightnessPreviewPercent)
                                root.brightnessPreviewPercent = -1
                            }
                            onVisibleChanged: if (!visible) root.brightnessPreviewPercent = -1
                            background: Rectangle {
                                x: brightnessSlider.leftPadding
                                y: brightnessSlider.topPadding + brightnessSlider.availableHeight / 2 - height / 2
                                width: brightnessSlider.availableWidth
                                height: 10
                                radius: 5
                                color: root.moodColor("chip")

                                Rectangle {
                                    width: brightnessSlider.visualPosition * parent.width
                                    height: parent.height
                                    radius: parent.radius
                                    gradient: Gradient {
                                        orientation: Gradient.Horizontal
                                        GradientStop { position: 0.0; color: root.moodColor("sliderStart") }
                                        GradientStop { position: 1.0; color: root.moodColor("sliderEnd") }
                                    }
                                }
                            }
                            handle: Rectangle {
                                x: brightnessSlider.leftPadding + brightnessSlider.visualPosition * (brightnessSlider.availableWidth - width)
                                y: brightnessSlider.topPadding + brightnessSlider.availableHeight / 2 - height / 2
                                width: 30
                                height: 30
                                radius: 15
                                color: BrandTheme.colors.text
                                border.color: brightnessSlider.visualFocus ? BrandTheme.colors.focus : BrandTheme.colors.muted
                                border.width: brightnessSlider.visualFocus ? 2 : 1
                            }
                        }

                        Text {
                            text: Math.round(brightnessSlider.value) + "%"
                            color: BrandTheme.colors.text
                            font.pixelSize: 20
                            horizontalAlignment: Text.AlignRight
                            Layout.preferredWidth: 48
                        }
                    }
                }

                SettingsGroup {
                    objectName: "settingsConnectionGroup"
                    title: root.tr("settings_connection_group")
                    iconName: "globe"

                    SettingsRow {
                        title: root.tr("websocket_fast_path")
                        BrandSwitch {
                            objectName: "settingsWebSocketFastPath"
                            Layout.minimumHeight: 48
                            checked: djconnect.websocketFastPathEnabled
                            Accessible.name: root.tr("websocket_fast_path")
                            onToggled: djconnect.setWebSocketFastPathEnabled(checked)
                        }
                    }
                    SettingsRow {
                        title: root.tr("session_refresh_interval")
                        SettingsChoice {
                            objectName: "sessionRefreshInterval"
                            readonly property var choices: [1, 5, 10, 15, 30, 60]
                            model: choices.map(function(seconds) {
                                return root.tr("session_refresh_seconds").replace("%1", seconds)
                            })
                            currentIndex: choices.indexOf(djconnect.sessionRefreshSeconds)
                            Accessible.name: root.tr("session_refresh_interval")
                            onActivated: function(index) { djconnect.setSessionRefreshSeconds(choices[index]) }
                        }
                    }
                }

                SettingsGroup {
                    objectName: "settingsMaintenanceGroup"
                    title: root.tr("settings_maintenance_group")
                    iconName: "refresh"

                    SettingsRow {
                        title: root.tr("updates")
                        SettingsChoice {
                            objectName: "settingsUpdateChannel"
                            model: ["stable", "beta"]
                            currentIndex: djconnect.updateChannel === "beta" ? 1 : 0
                            Accessible.name: root.tr("updates")
                            onActivated: djconnect.setUpdateChannel(currentText)
                        }
                    }
                    SettingsActionRow {
                        objectName: "settingsCheckUpdates"
                        iconName: "refresh"
                        text: djconnect.updateCheckRunning ? root.tr("checking_updates") : root.tr("check_updates")
                        busy: djconnect.updateCheckRunning
                        enabled: !djconnect.updateCheckRunning
                        onClicked: djconnect.checkForUpdates()
                    }
                    SettingsActionRow {
                        objectName: "settingsOpenLocalTerminal"
                        iconName: "text_cursor"
                        text: root.tr("local_terminal")
                        enabled: djconnect.localTerminalAvailable && !djconnect.busy
                        Accessible.description: !djconnect.localTerminalAvailable ? root.tr("local_terminal_disabled") : ""
                        onClicked: djconnect.openLocalTerminal()
                    }
                    Text {
                        visible: !djconnect.localTerminalAvailable
                        text: root.tr("local_terminal_disabled")
                        color: BrandTheme.colors.muted
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        font.pixelSize: 17
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                    }
                }

                SettingsGroup {
                    objectName: "settingsDeviceGroup"
                    title: root.tr("settings_device_group")
                    iconName: "lock"
                    destructive: true

                    SettingsActionRow {
                        objectName: "settingsRebootDevice"
                        iconName: "refresh"
                        text: root.tr("reboot_device")
                        caution: true
                        onClicked: root.rebootConfirmOpen = true
                    }
                    SettingsActionRow {
                        objectName: "settingsShutdownDevice"
                        iconName: "end"
                        text: root.tr("shutdown_device")
                        destructive: true
                        onClicked: root.shutdownConfirmOpen = true
                    }
                }
            }
        }
    }

    NavigationPageLoader {
        id: queuePanelLoader
        objectName: "queuePanelLoader"
        visible: root.activeScreen === "queue"
        z: 16
        sourceComponent: MediaListPanel {
            objectName: "queuePanel"
            heading: root.playbackScreenTitle("queue")
            emptyText: root.tr("empty_queue")
            loadErrorText: root.tr("queue_update_failed")
            loadFailed: djconnect.queueLoadFailed
            searchLabel: root.tr("media_search_queue")
            refreshLabel: root.tr("refresh_queue")
            playCommand: "play_context_at"
            items: djconnect.queueItems
            loading: djconnect.queueLoading
            onRefreshRequested: djconnect.loadQueue(true)
            onProfileReloadRequested: djconnect.loadQueue()
        }
    }

    NavigationPageLoader {
        id: playlistsPanelLoader
        objectName: "playlistsPanelLoader"
        visible: root.activeScreen === "playlists"
        z: 16
        sourceComponent: MediaListPanel {
            objectName: "playlistsPanel"
            heading: root.playbackScreenTitle("playlists")
            emptyText: root.tr("empty_playlists")
            loadErrorText: root.tr("playlists_update_failed")
            loadFailed: djconnect.playlistsLoadFailed
            searchLabel: root.tr("media_search_playlists")
            refreshLabel: root.tr("refresh_playlists")
            iconName: "playlists"
            playCommand: "start_playlist"
            items: djconnect.playlistItems
            loading: djconnect.playlistsLoading
            onRefreshRequested: djconnect.loadPlaylists(true)
            onProfileReloadRequested: djconnect.loadPlaylists()
        }
    }

    Rectangle {
        id: morePanel
        anchors.fill: parent
        color: "transparent"
        visible: !root.aboutOpen && (root.activeScreen === "more" || root.activeScreen === "feedback")
        z: 16
        property bool hasOpened: false
        property real scrollOffset: 0
        onVisibleChanged: if (visible) hasOpened = true

        ModalBlocker {}

        Loader {
            anchors.fill: parent
            // Keep native focus when returning from a More subpage.
            active: !root.lowMemoryProfile || morePanel.visible || (root.moreRouteOpen && morePanel.hasOpened)
            sourceComponent: ColumnLayout {
                anchors.fill: parent
                anchors.leftMargin: 24
                anchors.topMargin: 24
                anchors.rightMargin: 24
                anchors.bottomMargin: root.navigationBottomInset + 20
                spacing: 16

                PageToolbar { id: moreToolbar; title: root.tr("more") }

                PageScrollView {
                    id: moreMenuScroll
                    bottomOverlay: parent.anchors.bottomMargin
                    objectName: "moreMenuScroll"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    contentWidth: availableWidth
                    clip: true
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    property bool restoringOffset: root.lowMemoryProfile && morePanel.scrollOffset > 0
                    function scheduleRestore() {
                        if (restoringOffset) restoreMorePosition.restart()
                    }
                    Component.onCompleted: scheduleRestore()
                    Connections {
                        target: moreMenuScroll.insetBounds
                        function onEndChanged() { moreMenuScroll.scheduleRestore() }
                        function onAppliedViewportChanged() { moreMenuScroll.scheduleRestore() }
                    }
                    Timer {
                        id: restoreMorePosition
                        interval: 0
                        onTriggered: {
                            const bounds = moreMenuScroll.insetBounds
                            if (!bounds.viewport || bounds.appliedViewport !== bounds.viewport || bounds.end <= bounds.start)
                                return
                            bounds.viewport.contentY = bounds.clamp(bounds.start + morePanel.scrollOffset)
                            moreMenuScroll.restoringOffset = false
                        }
                    }
                    TapHandler {
                        onPressedChanged: if (pressed) root.recordActivity()
                    }
                    Connections {
                        target: moreMenuScroll.insetBounds.viewport
                        function onDraggingChanged() {
                            if (target.dragging) root.recordActivity()
                        }
                        function onContentYChanged() {
                            if (target.dragging) root.recordActivity()
                            if (root.lowMemoryProfile && morePanel.visible && !moreMenuScroll.restoringOffset) {
                                const bounds = moreMenuScroll.insetBounds
                                morePanel.scrollOffset = bounds.clamp(target.contentY) - bounds.start
                            }
                        }
                    }
                    GridLayout {
                        width: parent.width
                        columns: root.width < 900 ? 1 : Math.max(2, Math.floor(width / 420))
                        columnSpacing: root.wallProfile ? 22 : 16
                        rowSpacing: columnSpacing
                        MoreMenuButton {
                            text: root.tr("ask_dj"); iconName: "chat"
                            onClicked: { root.activeScreen = "askdj"; djconnect.loadAskDjHistory() }
                        }
                        MoreMenuButton {
                            text: root.tr("session_history"); iconName: "headphones"
                            objectName: "openSessionArchive"
                            onClicked: sharedSessionScreen.openArchive()
                        }
                        MoreMenuButton {
                            text: root.tr("music_dna"); iconName: "heart"
                            onClicked: root.activeScreen = "musicdna"
                        }
                        MoreMenuButton {
                            text: root.tr("playlists"); iconName: "playlists"
                            onClicked: { root.activeScreen = "playlists"; djconnect.loadPlaylists() }
                        }
                        MoreMenuButton {
                            objectName: "openGamesMenuItem"
                            text: root.tr("games"); iconName: "gamepad"
                            onClicked: root.activeScreen = "games"
                        }
                        MoreMenuButton {
                            text: root.tr("settings"); iconName: "settings"
                            onClicked: root.activeScreen = "settings"
                        }
                        MoreMenuButton {
                            objectName: "openLogsMenuItem"
                            visible: djconnect.logLevel !== "OFF"
                            text: root.tr("logs"); iconName: "logs"
                            onClicked: djconnect.showLogs()
                        }
                        MoreMenuButton {
                            id: moreAbout
                            text: root.tr("about"); iconName: "info"
                            onClicked: root.openAboutFrom(moreAbout)
                        }
                        MoreMenuButton {
                            objectName: "openLegal"
                            text: root.tr("legal"); iconName: "document"
                            onClicked: root.activeScreen = "legal"
                        }
                        MoreMenuButton {
                            objectName: "openPrivacy"
                            text: root.tr("privacy"); iconName: "privacy"
                            onClicked: root.activeScreen = "privacy"
                        }
                        MoreMenuButton {
                            objectName: "openFeedback"
                            text: root.tr("feedback_share"); iconName: "chat"
                            onClicked: root.activeScreen = "feedback"
                        }
                    }
                }
            }
        }
    }

    Rectangle {
        id: informationLayer
        anchors.fill: parent
        visible: !root.aboutOpen && (root.activeScreen === "legal" || root.activeScreen === "privacy" || root.activeScreen === "feedback")
        color: "transparent"
        z: 17
        ModalBlocker {}
        Loader {
            anchors.fill: parent
            // The Information page's transient reader and feedback controls
            // are unnecessary until one of their routes is shown on compact.
            active: !root.lowMemoryProfile || informationLayer.visible
            sourceComponent: InformationPage {
                objectName: "informationPage"
                detailSideInset: root.detailSideInset
                privacy: root.activeScreen === "privacy"
                feedback: root.activeScreen === "feedback"
                navigationBottomInset: root.navigationBottomInset
                backend: djconnect
                onBack: root.activeScreen = "more"
                onInputActivity: root.recordActivity()
            }
        }
    }

    NavigationPageLoader {
        id: trackInsightLoader
        objectName: "trackInsightLoader"
        visible: root.activeScreen === "trackinsight"
        z: 17
        sourceComponent: TrackInsightPage {}
    }

    component TrackInsightPage: Rectangle {
        id: trackInsightPanel
        objectName: "trackInsightPanel"
        readonly property string visualMood: root.trackInsightVisualMood
        // Insight hero material is mood-owned, not album-pixel-owned.
        readonly property string artworkTint: ""
        readonly property bool hasLiveSession: root.trackInsightHasLiveSession
        readonly property bool hasAnalysis: djconnect.trackInsightText.length > 0
            || djconnect.trackInsightItems.length > 0 || djconnect.trackInsightSections.length > 0
        readonly property bool showCompactInitialProgress: root.width < 900 && djconnect.trackInsightLoading
            && !hasAnalysis && trackInsightSubject.hasPlaybackSubject
        readonly property bool canRequestAnalysis: visible && root.active && !root.screenBlanked && !root.splashVisible
            && (djconnect.trackInsightPlaybackAvailable || (djconnect.demoMode && hasAnalysis))
            && !djconnect.trackInsightLoading
        readonly property bool canChooseVisualMood: visible && root.active && !root.screenBlanked && !hasLiveSession
        readonly property bool canChooseSessionMood: visible && root.active && !root.screenBlanked
            && !root.splashVisible && !djconnect.logsVisible && !djconnect.versionMismatchVisible
            && root.sessionHeader.runtime_state === "active" && !!root.sessionHeader.session_id
            && (djconnect.demoMode || (djconnect.paired && !root.sessionHeader.profile_confirmation_required
                && !root.sessionHeader.owner_read_only))
        onCanChooseVisualMoodChanged: if (!canChooseVisualMood) trackInsightMoodPopup.close()
        readonly property bool autoInsightSurfaceActive: visible && root.active && !root.screenBlanked && !root.splashVisible
            && (djconnect.paired || djconnect.demoMode)
        readonly property bool canShareInsight: visible && (root.active || insightSaveDialog.visible)
            && !root.screenBlanked && !root.splashVisible && !djconnect.versionMismatchVisible
            && (djconnect.demoMode || djconnect.backendAvailable) && !!djconnect.trackInsightShareText
        onCanShareInsightChanged: {
            if (canShareInsight) djconnect.prepareTrackInsightClip()
            else if (insightSharePopup) insightSharePopup.close()
        }
        readonly property bool canAutoRequestAnalysis: autoInsightSurfaceActive
            && (djconnect.demoMode || (canRequestAnalysis && djconnect.playing))
        readonly property string autoInsightKey: (djconnect.demoMode ? djconnect.hasTrackTitle
            : djconnect.trackInsightPlaybackAvailable && (djconnect.trackInsightPlaybackItemId || djconnect.hasTrackTitle))
            ? JSON.stringify([djconnect.activeProfileId, djconnect.demoMode ? "" : djconnect.language,
                djconnect.trackInsightPlaybackItemId || [djconnect.title, djconnect.artist],
                djconnect.demoMode ? null : (djconnect.outputDeviceId
                    ? ["id", djconnect.outputDeviceId] : ["label", djconnect.outputDevice])]) : ""
        property string requestedInsightKey: ""
        property int renewalDelay: 3000
        readonly property bool shouldRetryRenewal: canAutoRequestAnalysis && djconnect.trackInsightRenewalNeeded
            && requestedInsightKey === autoInsightKey
        color: "transparent"
        Component.onCompleted: Qt.callLater(requestInsightIfVisible)
        onCanAutoRequestAnalysisChanged: if (canAutoRequestAnalysis) Qt.callLater(requestInsightIfVisible)
        onAutoInsightKeyChanged: {
            if (insightSharePopup) insightSharePopup.close()
            requestedInsightKey = ""
            renewalDelay = 3000
            Qt.callLater(requestInsightIfVisible)
        }
        onAutoInsightSurfaceActiveChanged: if (!autoInsightSurfaceActive) requestedInsightKey = ""
        onShouldRetryRenewalChanged: {
            if (shouldRetryRenewal) trackInsightRenewalRetry.restart()
            else trackInsightRenewalRetry.stop()
        }

        Timer {
            id: trackInsightRenewalRetry
            objectName: "trackInsightRenewalRetry"
            interval: trackInsightPanel.renewalDelay
            onTriggered: {
                if (!trackInsightPanel.shouldRetryRenewal) return
                trackInsightPanel.renewalDelay = Math.min(trackInsightPanel.renewalDelay * 2, 30000)
                djconnect.renewTrackInsight()
            }
        }

        Connections {
            target: djconnect
            function onTrackInsightObservationChanged() {
                if (djconnect.trackInsightRenewalNeeded
                        && trackInsightPanel.requestedInsightKey === trackInsightPanel.autoInsightKey) {
                    Qt.callLater(function() {
                        if (trackInsightPanel.shouldRetryRenewal) djconnect.renewTrackInsight()
                    })
                    return
                }
                trackInsightPanel.requestedInsightKey = ""
                trackInsightPanel.renewalDelay = 3000
                Qt.callLater(trackInsightPanel.requestInsightIfVisible)
            }
        }

        function requestInsightIfVisible() {
            if (!canAutoRequestAnalysis || !autoInsightKey || autoInsightKey === requestedInsightKey) return
            requestedInsightKey = autoInsightKey
            djconnect.openTrackInsight()
        }

        ModalBlocker {}

        GlassPopup {
            id: insightSharePopup
            objectName: "trackInsightSharePopup"
            anchors.centerIn: Overlay.overlay
            width: Math.min(trackInsightPanel.width - 40, 740)
            height: Math.min(implicitHeight, Overlay.overlay.height - 24)
            modal: true
            padding: 20
            property bool storyCard: true
            property bool animatedPreview: false
            property bool clipSelected: false
            property bool renderingCard: false
            readonly property bool clipRunning: djconnect.trackInsightClipRunning
            readonly property bool exportBusy: renderingCard || clipRunning
            readonly property bool canSave: trackInsightPanel.canShareInsight && !exportBusy && !shareCard.artworkLoading
            readonly property bool exportClip: clipSelected && djconnect.trackInsightClipSupported
            property real clipProgress: 0
            property int exportGeneration: 0
            property string exportNoticeKey: ""
            property color exportNoticeColor: BrandTheme.colors.muted
            property bool copiedShareText: false
            property string saveIntent: ""
            property url exportFile: ""
            property url savedFile: ""
            readonly property string savedFileName: String(savedFile)
                ? decodeURIComponent(String(savedFile).split("/").pop()) : ""
            readonly property string exportSelection: JSON.stringify([trackInsightPanel.autoInsightKey,
                djconnect.trackInsightShareText, djconnect.trackInsightImageUrl, djconnect.trackInsightShareDescriptors,
                djconnect.trackInsightShareMeters, djconnect.language, djconnect.demoMode, storyCard, exportClip])
            onExportSelectionChanged: {
                exportFile = ""
                savedFile = ""
                if ((saveIntent && saveIntent !== exportSelection) || exportBusy) {
                    saveIntent = ""
                    exportGeneration += 1
                    renderingCard = false
                    djconnect.cancelTrackInsightClip()
                    if (insightSaveDialog && insightSaveDialog.visible) insightSaveDialog.close()
                    if (opened && trackInsightPanel.canShareInsight) {
                        exportNoticeKey = "track_insight_export_preview_changed"
                        exportNoticeColor = BrandTheme.colors.muted
                    }
                } else if (exportNoticeKey !== "track_insight_export_preview_changed") exportNoticeKey = ""
            }
            onAboutToShow: {
                storyCard = true
                animatedPreview = false
                clipSelected = false
                exportNoticeKey = ""
                copiedShareText = false
                const flickable = insightShareScroll.contentItem
                flickable.cancelFlick()
                flickable.contentY = flickable.originY
            }
            onAboutToHide: {
                saveIntent = ""
                exportFile = ""
                savedFile = ""
                exportGeneration += 1
                renderingCard = false
                djconnect.cancelTrackInsightClip()
                if (insightSaveDialog.visible) insightSaveDialog.close()
            }
            function selectPreset(story, clip) {
                if (storyCard === story && clipSelected === clip) return
                const cancelled = exportBusy
                storyCard = story
                clipSelected = clip
                exportNoticeKey = cancelled ? "track_insight_export_cancelled" : ""
                exportNoticeColor = BrandTheme.colors.muted
            }
            Connections {
                target: djconnect
                function onTrackInsightChanged() {
                    insightSharePopup.copiedShareText = false
                }
                function onTrackInsightExportFinished(key, saved) {
                    if (!insightSharePopup.opened || !trackInsightPanel.canShareInsight) return
                    const popup = insightSharePopup
                    popup.exportNoticeKey = key
                    popup.exportNoticeColor = saved ? BrandTheme.colors.success : BrandTheme.colors.danger
                    popup.savedFile = saved ? popup.exportFile : ""
                    popup.exportFile = ""
                }
                function onTrackInsightClipFrameRequested(phase) {
                    if (!insightSharePopup.opened || !trackInsightPanel.canShareInsight) {
                        djconnect.cancelTrackInsightClip()
                        return
                    }
                    const popup = insightSharePopup
                    const generation = popup.exportGeneration
                    popup.clipProgress = phase
                    shareCard.motionPhase = phase
                    if (!shareCard.grabToImage(function(result) {
                        if (popup && popup.opened && popup.exportGeneration === generation && popup.clipRunning)
                            djconnect.supplyTrackInsightClipFrame(result.image)
                    }, Qt.size(1080, popup.storyCard ? 1920 : 1080)))
                        djconnect.cancelTrackInsightClip()
                }
            }

            function saveCard(destination) {
                if (!canSave) return
                exportNoticeKey = ""
                savedFile = ""
                exportFile = destination
                if (exportClip) {
                    exportGeneration += 1
                    clipProgress = 0
                    djconnect.startTrackInsightClip(destination, storyCard, djconnect.trackInsightShareText)
                    return
                }
                const key = exportSelection
                const text = djconnect.trackInsightShareText
                const story = storyCard
                const popup = insightSharePopup
                const generation = ++exportGeneration
                renderingCard = true
                const accepted = shareCard.grabToImage(function(result) {
                    if (!popup || popup.exportGeneration !== generation) return
                    popup.renderingCard = false
                    if (popup.opened && trackInsightPanel.canShareInsight && popup.storyCard === story
                            && popup.exportSelection === key)
                        djconnect.saveTrackInsightCard(result.image, destination, text)
                }, Qt.size(1080, story ? 1920 : 1080))
                if (!accepted) {
                    renderingCard = false
                    exportFile = ""
                    exportNoticeKey = "track_insight_card_save_failed"
                    exportNoticeColor = BrandTheme.colors.danger
                }
            }

            FileDialog {
                id: insightSaveDialog
                objectName: "trackInsightSaveDialog"
                title: root.tr(insightSharePopup.exportClip ? "track_insight_save_clip" : "track_insight_save_card")
                fileMode: FileDialog.SaveFile
                defaultSuffix: insightSharePopup.exportClip ? "mp4" : "png"
                nameFilters: insightSharePopup.exportClip ? [root.tr("track_insight_mp4_files") + " (*.mp4)"]
                    : [root.tr("track_insight_png_files") + " (*.png)"]
                options: FileDialog.DontUseNativeDialog
                onAccepted: {
                    const intent = insightSharePopup.saveIntent
                    insightSharePopup.saveIntent = ""
                    if (intent && intent === insightSharePopup.exportSelection)
                        insightSharePopup.saveCard(selectedFile)
                }
                onRejected: insightSharePopup.saveIntent = ""
            }

            contentItem: ColumnLayout {
                spacing: 12
                Text {
                    text: root.tr("track_insight_share")
                    textFormat: Text.PlainText; color: BrandTheme.colors.text
                    font.pixelSize: 24; font.bold: true
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    GlassButton {
                        objectName: "trackInsightShareStory"
                        text: root.tr("track_insight_share_story")
                        checked: insightSharePopup.storyCard
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        onClicked: insightSharePopup.selectPreset(true, insightSharePopup.clipSelected)
                    }
                    GlassButton {
                        objectName: "trackInsightShareSquare"
                        text: root.tr("track_insight_share_square")
                        checked: !insightSharePopup.storyCard
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        onClicked: insightSharePopup.selectPreset(false, insightSharePopup.clipSelected)
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: djconnect.trackInsightClipSupported
                    GlassButton {
                        objectName: "trackInsightShareImage"
                        text: root.tr("track_insight_share_image_type")
                        checked: !insightSharePopup.exportClip
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        onClicked: insightSharePopup.selectPreset(insightSharePopup.storyCard, false)
                    }
                    GlassButton {
                        objectName: "trackInsightShareClip"
                        text: root.tr("track_insight_share_clip_type")
                        checked: insightSharePopup.exportClip
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        onClicked: insightSharePopup.selectPreset(insightSharePopup.storyCard, true)
                    }
                }
                GlassButton {
                    objectName: "trackInsightShareAnimate"
                    text: root.tr("track_insight_share_animate")
                    checked: insightSharePopup.animatedPreview
                    visible: !djconnect.trackInsightClipSupported
                    enabled: !GlassStyle.reduceMotion && !insightSharePopup.renderingCard
                    Layout.fillWidth: true
                    onClicked: insightSharePopup.animatedPreview = !insightSharePopup.animatedPreview
                }
                Text {
                    objectName: "trackInsightClipUnavailable"
                    visible: !djconnect.trackInsightClipSupported
                    text: root.tr("track_insight_clip_unavailable")
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    color: BrandTheme.colors.muted
                    font.pixelSize: 17
                    Layout.fillWidth: true
                }
                ScrollView {
                    id: insightShareScroll
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumHeight: Math.min(insightShareContent.implicitHeight, 72)
                    Layout.preferredHeight: Math.min(insightShareContent.implicitHeight, trackInsightPanel.height <= 760
                        ? (insightSharePopup.exportBusy ? 250 : 320) : 380)
                    contentWidth: availableWidth; clip: true
                    TapHandler {
                        onPressedChanged: if (pressed) root.recordActivity()
                    }
                    Connections {
                        target: insightShareScroll.contentItem
                        function onDraggingChanged() {
                            if (target.dragging) root.recordActivity()
                        }
                        function onContentYChanged() {
                            if (target.dragging) root.recordActivity()
                        }
                    }
                    ColumnLayout {
                        id: insightShareContent
                        width: insightShareScroll.availableWidth
                        spacing: 16
                        TrackInsightShareCard {
                            id: shareCard
                            objectName: "trackInsightShareCard"
                            visible: trackInsightPanel.canShareInsight
                            story: insightSharePopup.storyCard
                            animate: visible && (insightSharePopup.animatedPreview || insightSharePopup.exportClip) && insightSharePopup.opened
                                && root.active && GlassStyle.awake && !GlassStyle.reduceMotion
                                && !insightSharePopup.renderingCard && !insightSharePopup.clipRunning && !insightSaveDialog.visible
                            Layout.alignment: Qt.AlignHCenter
                            Layout.preferredWidth: Math.min(insightShareContent.width, story ? 190 : 280)
                            Layout.preferredHeight: Layout.preferredWidth * (story ? 16 / 9 : 1)
                            trackTitle: visible ? djconnect.trackInsightTitle : ""
                            artist: visible ? djconnect.trackInsightArtist : ""
                            summary: visible ? djconnect.trackInsightText : ""
                            genre: visible ? djconnect.trackInsightShareDescriptors.genre || "" : ""
                            vibe: visible ? djconnect.trackInsightShareDescriptors.vibe || "" : ""
                            meters: visible ? djconnect.trackInsightShareMeters.map(item => ({
                                label: root.trackInsightLabel(item.title), fraction: item.shareFraction
                            })) : []
                            artworkUrl: visible ? djconnect.trackInsightImageUrl : ""
                            badge: root.tr(djconnect.demoMode ? "demo_mode" : "track_insight")
                            creditLabel: visible && djconnect.trackInsightVerifiedCredit.url
                                ? [djconnect.trackInsightVerifiedCredit.provider, djconnect.trackInsightVerifiedCredit.license,
                                   djconnect.trackInsightVerifiedCredit.url].filter(Boolean).join(" · ") : ""
                        }
                        Text {
                            objectName: "trackInsightShareSummary"
                            Layout.fillWidth: true
                            text: trackInsightPanel.canShareInsight ? djconnect.trackInsightShareText : ""
                            textFormat: Text.PlainText; wrapMode: Text.Wrap
                            color: BrandTheme.colors.text; font.pixelSize: 20
                        }
                    }
                }
                RowLayout {
                    visible: insightSharePopup.clipRunning
                    Layout.fillWidth: true
                    ColumnLayout {
                        spacing: 6
                        Layout.fillWidth: true
                        Text {
                            objectName: "trackInsightClipProgressLabel"
                            text: root.tr("track_insight_clip_progress").replace("%1",
                                Math.floor(insightSharePopup.clipProgress * 100).toLocaleString(Qt.locale(djconnect.language), "f", 0))
                            color: BrandTheme.colors.muted
                            font.pixelSize: 18
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                        ProgressBar {
                            value: insightSharePopup.clipProgress
                            Layout.fillWidth: true
                        }
                    }
                    GlassButton {
                        objectName: "trackInsightClipCancel"
                        text: root.tr("track_insight_cancel_export")
                        tertiary: true
                        onClicked: {
                            insightSharePopup.exportGeneration += 1
                            insightSharePopup.exportFile = ""
                            djconnect.cancelTrackInsightClip()
                            insightSharePopup.exportNoticeKey = "track_insight_clip_cancelled"
                            insightSharePopup.exportNoticeColor = BrandTheme.colors.muted
                        }
                    }
                }
                RowLayout {
                    objectName: "trackInsightCardExportProgress"
                    visible: insightSharePopup.renderingCard
                    Layout.fillWidth: true
                    BrandBusyIndicator {
                        running: parent.visible
                        Layout.preferredWidth: 26
                        Layout.preferredHeight: 26
                    }
                    Text {
                        objectName: "trackInsightCardExportProgressLabel"
                        text: root.tr("track_insight_preparing_card")
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: BrandTheme.colors.muted
                        font.pixelSize: 18
                        Layout.fillWidth: true
                    }
                }
                Text {
                    objectName: "trackInsightExportNotice"
                    visible: insightSharePopup.exportNoticeKey.length > 0
                    text: {
                        if (!visible) return ""
                        const notice = root.tr(insightSharePopup.exportNoticeKey)
                        return insightSharePopup.savedFileName ? notice + "\n" + insightSharePopup.savedFileName : notice
                    }
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: insightSharePopup.exportNoticeColor
                    font.pixelSize: 18
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    GlassButton {
                        objectName: "trackInsightCopyShareText"
                        text: root.tr("track_insight_copy_share_text"); iconName: "copy"
                        Layout.fillWidth: true; enabled: trackInsightPanel.canShareInsight
                        onClicked: insightSharePopup.copiedShareText = djconnect.copyTrackInsight()
                    }
                    GlassButton {
                        objectName: "trackInsightSaveCard"
                        text: root.tr(shareCard.artworkLoading ? "session_artwork_loading"
                            : (insightSharePopup.exportClip ? "track_insight_save_clip" : "track_insight_save_card"))
                        iconName: "document"
                        busy: shareCard.artworkLoading
                        Layout.fillWidth: true
                        enabled: insightSharePopup.canSave
                        onClicked: {
                            insightSharePopup.exportNoticeKey = ""
                            insightSharePopup.saveIntent = insightSharePopup.exportSelection
                            insightSaveDialog.selectedFile = djconnect.trackInsightExportDestination(
                                insightSaveDialog.currentFolder, insightSharePopup.storyCard, insightSharePopup.exportClip)
                            insightSaveDialog.open()
                        }
                    }
                }
                Text {
                    objectName: "trackInsightShareCopied"
                    visible: insightSharePopup.copiedShareText
                    text: root.tr("copied")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.success
                    font.pixelSize: 18
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    GlassButton {
                        objectName: "trackInsightOpenSavedFile"
                        visible: !!insightSharePopup.savedFileName
                        enabled: trackInsightPanel.canShareInsight && !insightSharePopup.exportBusy
                        text: root.tr("track_insight_open_saved_file")
                        Layout.fillWidth: true
                        onClicked: {
                            if (Qt.openUrlExternally(insightSharePopup.savedFile)) {
                                insightSharePopup.exportNoticeKey = insightSharePopup.exportClip
                                    ? "track_insight_clip_saved" : "track_insight_card_saved"
                                insightSharePopup.exportNoticeColor = BrandTheme.colors.success
                            } else {
                                insightSharePopup.exportNoticeKey = "track_insight_open_saved_file_failed"
                                insightSharePopup.exportNoticeColor = BrandTheme.colors.danger
                            }
                        }
                    }
                    GlassButton {
                        text: root.tr("close"); tertiary: true; Layout.fillWidth: true
                        onClicked: insightSharePopup.close()
                    }
                }
            }
        }

        ColumnLayout {
            id: trackInsightLayout
            anchors.fill: parent
            anchors.leftMargin: root.width > root.height ? root.mediaPageHorizontalInset : 20
            anchors.topMargin: 20
            anchors.rightMargin: anchors.leftMargin
            anchors.bottomMargin: root.navigationBottomInset + 20
            spacing: 12

            AppPageToolbar {
                id: trackInsightToolbar
                title: root.playbackScreenTitle("track_insight")
                readonly property bool showsMoodControl: !trackInsightPanel.hasLiveSession || trackInsightPanel.canChooseSessionMood
                showLeading: trackInsightPanel.canShareInsight || showsMoodControl
                leading: [
                    GlassButton {
                        objectName: "trackInsightShareOpen"
                        iconName: "share"; tertiary: true; implicitWidth: 52
                        visible: trackInsightPanel.canShareInsight
                        Accessible.name: root.tr("track_insight_share")
                        ToolTip.text: Accessible.name
                        ToolTip.visible: hovered
                        hoverEnabled: true
                        onClicked: insightSharePopup.open()
                    },
                    GlassButton {
                        id: trackInsightMoodButton
                        objectName: trackInsightPanel.hasLiveSession ? "trackInsightSessionMoodToggle" : "trackInsightVisualMoodToggle"
                        iconName: trackInsightPanel.hasLiveSession ? sharedSessionScreen.toolbarIcon("mood")
                            : "mood_" + trackInsightPanel.visualMood
                        tertiary: true
                        implicitWidth: 52
                        visible: trackInsightToolbar.showsMoodControl
                        enabled: trackInsightPanel.canChooseVisualMood || trackInsightPanel.canChooseSessionMood
                        Accessible.name: trackInsightPanel.hasLiveSession ? sharedSessionScreen.toolbarChoiceLabel("mood")
                            : root.tr("shared_field_mood")
                        Accessible.description: trackInsightPanel.hasLiveSession ? ""
                            : root.tr("shared_mood_" + trackInsightPanel.visualMood)
                        onClicked: {
                            if (trackInsightPanel.canChooseSessionMood) {
                                sharedSessionScreen.openChoice("mood", trackInsightMoodButton, trackInsightPanel)
                                return
                            }
                            if (!trackInsightPanel.canChooseVisualMood)
                                return
                            trackInsightMoodPopup.openFrom(trackInsightMoodButton)
                        }
                    }
                ]
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")
                Layout.fillWidth: true

                RefreshIconButton {
                    objectName: "trackInsightRefresh"
                    text: root.tr("refresh_track_insight")
                    loading: djconnect.trackInsightLoading
                    Accessible.name: loading ? root.tr("loading") : text
                    enabled: trackInsightPanel.canRequestAnalysis
                    onClicked: djconnect.refreshTrackInsight()
                }
            }

            PageScrollView {
                id: trackInsightScroll
                bottomOverlay: parent.anchors.bottomMargin
                objectName: "trackInsightScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                contentWidth: availableWidth
                TapHandler {
                    onPressedChanged: if (pressed) root.recordActivity()
                }
                Connections {
                    target: trackInsightScroll.insetBounds.viewport
                    function onDraggingChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                }
                PullToRefresh {
                    objectName: "trackInsightPullToRefresh"
                    flickable: trackInsightScroll.contentItem
                    canRefresh: trackInsightPanel.canRequestAnalysis && trackInsightPanel.hasAnalysis
                    onRefreshRequested: djconnect.refreshTrackInsight()
                }

                ColumnLayout {
                    width: Math.max(0, trackInsightScroll.availableWidth)
                    spacing: root.wallProfile ? 18 : 10

                    GlassCard {
                        visible: djconnect.trackInsightError.length > 0
                        Layout.fillWidth: true
                        Text {
                            text: djconnect.trackInsightError
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted
                            font.pixelSize: 20
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                        GlassButton {
                            objectName: "trackInsightRetry"
                            visible: djconnect.hasTrackTitle && djconnect.paired && !djconnect.demoMode
                            enabled: trackInsightPanel.canRequestAnalysis
                            text: root.tr("track_insight_retry_action")
                            iconName: "refresh"
                            Layout.alignment: Qt.AlignLeft
                            onClicked: djconnect.refreshTrackInsight()
                        }
                    }

                    IntroductionCard {
                        id: trackInsightEmptyHero
                        objectName: "trackInsightEmptyHero"
                        compact: root.width < 900
                        iconName: "trackInsight"
                        title: root.tr("track_insight")
                        message: root.tr("track_insight_empty")
                        visible: djconnect.trackInsightError.length === 0 && !trackInsightPanel.hasAnalysis
                                 && !trackInsightSubject.visible && !trackInsightVisualizer.visible

                        GlassButton {
                            objectName: "trackInsightEmptyAnalyze"
                            text: root.tr(djconnect.trackInsightLoading ? "loading" : "track_insight_analyze")
                            iconName: "sparkles"
                            busy: djconnect.trackInsightLoading
                            primary: true
                            wrapText: true
                            Layout.alignment: Qt.AlignHCenter
                            Layout.maximumWidth: trackInsightEmptyHero.availableWidth
                            enabled: trackInsightPanel.canRequestAnalysis
                            onClicked: djconnect.refreshTrackInsight()
                        }
                    }

                    GlassCard {
                        id: trackInsightSubject
                        objectName: "trackInsightSubjectHero"
                        readonly property bool hasInsightSubject: djconnect.trackInsightTitle.length > 0
                            || djconnect.trackInsightArtist.length > 0 || djconnect.trackInsightImageUrl.length > 0
                        readonly property bool hasPlaybackSubject: djconnect.hasTrackTitle
                            && (djconnect.trackInsightPlaybackAvailable || djconnect.demoMode)
                        readonly property string subjectTitle: hasInsightSubject ? djconnect.trackInsightTitle : djconnect.title
                        readonly property string subjectArtist: hasInsightSubject ? djconnect.trackInsightArtist : djconnect.artist
                        readonly property string subjectAlbum: hasInsightSubject && djconnect.trackInsightAlbum.length > 0
                            ? djconnect.trackInsightAlbum
                            : (hasPlaybackSubject && (!hasInsightSubject || djconnect.trackInsightMatchesPlayback) ? djconnect.album : "")
                        readonly property string artworkUrl: hasInsightSubject && djconnect.trackInsightImageUrl.length > 0
                            ? djconnect.trackInsightImageUrl : (usesCurrentPlayback ? djconnect.imageUrl : "")
                        readonly property bool usesCurrentPlayback: hasPlaybackSubject
                            && (!hasInsightSubject || djconnect.trackInsightMatchesPlayback)
                        readonly property bool heroExposed: {
                            const viewport = trackInsightScroll.contentItem
                            if (!visible || !viewport || !trackInsightPanel.autoInsightSurfaceActive
                                    || root.activeScreen !== "trackinsight" || djconnect.logsVisible
                                    || djconnect.versionMismatchVisible) return false
                            const position = viewport.contentY + y + height + viewport.height
                            if (!Number.isFinite(position)) return false
                            const top = mapToItem(viewport, 0, 0).y
                            return top < viewport.height && top + height > 0
                        }
                        readonly property bool motionActive: heroExposed && usesCurrentPlayback
                            && djconnect.trackInsightPlaybackAvailable && djconnect.playing
                            && !GlassStyle.reduceMotion
                        hero: true
                        visible: hasInsightSubject || hasPlaybackSubject
                        Layout.fillWidth: true
                        // The content cannot size itself from the ScrollView's layout output:
                        // its own implicit height feeds that same outer layout.
                        readonly property real compactUsableHeight: Math.max(0,
                            trackInsightPanel.height - trackInsightLayout.anchors.topMargin
                            - trackInsightToolbar.height - trackInsightLayout.spacing
                            - trackInsightLayout.anchors.bottomMargin)
                        Layout.minimumHeight: root.wallProfile ? implicitHeight : compactUsableHeight
                        padding: root.wallProfile ? 32 : 18
                        background: GlassSurface {
                            hero: true
                            border.color: MoodTheme.moodColor(root.appearanceMood, "focus")
                            radius: root.wallProfile ? 44 : 28
                            // Dark base, brighter mood centre, dark landing:
                            // parity with the iPad hero without a blur layer.
                            gradient: Gradient {
                                GradientStop { position: 0; color: MoodTheme.mix("#070b16",
                                    MoodTheme.moodColor(root.appearanceMood, "gradientStart"), 0.24) }
                                GradientStop { position: 0.46; color: MoodTheme.mix("#080b20",
                                    MoodTheme.moodColor(root.appearanceMood, "gradientMid"), 0.42) }
                                GradientStop { position: 1; color: MoodTheme.mix("#070b16",
                                    MoodTheme.moodColor(root.appearanceMood, "gradientEnd"), 0.13) }
                            }
                            Loader {
                                objectName: "trackInsightAmbientLoader"
                                // Match the iPad light field behind the artwork and title.
                                // The bottom row still owns only the real progress indicator.
                                anchors.fill: parent
                                anchors.margins: trackInsightSubject.padding
                                opacity: 0.75
                                active: trackInsightSubject.heroExposed
                                sourceComponent: TrackInsightAmbient {
                                    compact: !root.wallProfile
                                    motionActive: trackInsightSubject.motionActive
                                    tint: MoodTheme.moodColor(root.appearanceMood, "gradientMid")
                                    highlight: MoodTheme.moodColor(root.appearanceMood, "gradientEnd")
                                }
                            }
                        }

                        GridLayout {
                            Layout.fillWidth: true
                            Layout.fillHeight: !root.wallProfile
                            columns: 1
                            rowSpacing: root.wallProfile ? 18 : 14

                            TrackInsightHeroArtwork {
                                id: trackInsightArtworkFrame
                                objectName: "trackInsightArtworkFrame"
                                backend: djconnect
                                compact: root.lowMemoryProfile
                                originalSource: trackInsightSubject.artworkUrl
                                active: trackInsightSubject.heroExposed
                                leaseKey: [djconnect.activeProfileId, djconnect.trackInsightPlaybackItemId,
                                    trackInsightSubject.subjectTitle, trackInsightSubject.subjectArtist].join("|")
                                Layout.alignment: Qt.AlignHCenter
                                Layout.preferredWidth: root.wallProfile ? 228 : Math.min(148, Math.max(100, trackInsightSubject.compactUsableHeight * 0.30))
                                Layout.preferredHeight: Layout.preferredWidth
                                radius: root.wallProfile ? 32 : 16
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4

                                Text {
                                    objectName: "trackInsightSubjectTitle"
                                    text: trackInsightSubject.subjectTitle
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.text
                                    font.pixelSize: root.wallProfile ? 32 : 22
                                    font.bold: true
                                    horizontalAlignment: Text.AlignHCenter
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }

                                Text {
                                    objectName: "trackInsightSubjectMetadata"
                                    text: [trackInsightSubject.subjectArtist, trackInsightSubject.subjectAlbum]
                                        .filter(function(v) { return v && v.length > 0 }).join(" · ")
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: root.wallProfile ? 21 : 17
                                    textFormat: Text.PlainText
                                    horizontalAlignment: Text.AlignHCenter
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                            }

                            RowLayout {
                                objectName: "trackInsightHeroPending"
                                visible: trackInsightPanel.showCompactInitialProgress
                                Layout.alignment: Qt.AlignHCenter
                                spacing: 8
                                BrandBusyIndicator {
                                    Layout.preferredWidth: 20
                                    Layout.preferredHeight: 20
                                    running: parent.visible
                                    Accessible.ignored: true
                                }
                                Text {
                                    text: root.tr("loading")
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 16
                                    Accessible.role: Accessible.StaticText
                                }
                            }

                            Item {
                                objectName: "trackInsightHeroMotionArea"
                                Layout.fillWidth: true
                                Layout.fillHeight: !root.wallProfile
                                Layout.minimumHeight: root.wallProfile ? 76 : 108
                                Layout.preferredHeight: root.wallProfile ? 76 : 124
                                Rectangle {
                                    objectName: "trackInsightProgress"
                                    visible: trackInsightSubject.usesCurrentPlayback && djconnect.durationMilliseconds > 0
                                    anchors.bottom: parent.bottom
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    width: parent.width * (root.wallProfile ? 0.76 : 0.84)
                                    height: root.wallProfile ? 4 : 3
                                    radius: height / 2
                                    color: "#40ffffff"
                                    Accessible.ignored: true
                                    Rectangle {
                                        objectName: "trackInsightProgressFill"
                                        width: parent.width * Math.min(1, Math.max(0, djconnect.positionMilliseconds
                                            / Math.max(1, djconnect.durationMilliseconds)))
                                        height: parent.height
                                        radius: parent.radius
                                        color: MoodTheme.moodColor(root.appearanceMood, "gradientEnd")
                                    }
                                }
                            }
                        }
                    }

                    GlassButton {
                        objectName: "trackInsightAnalyze"
                        text: root.tr(djconnect.trackInsightLoading ? "loading" : "track_insight_analyze")
                        iconName: "sparkles"
                        busy: djconnect.trackInsightLoading
                        primary: true
                        Layout.alignment: Qt.AlignHCenter
                        visible: trackInsightSubject.hasPlaybackSubject && !djconnect.demoMode
                            && !trackInsightPanel.hasAnalysis && djconnect.trackInsightError.length === 0
                            && !trackInsightPanel.showCompactInitialProgress
                        enabled: trackInsightPanel.canRequestAnalysis
                        onClicked: djconnect.refreshTrackInsight()
                    }

                    GlassSurface {
                        border.color: root.moodColor("focus")
                        id: trackInsightVisualizer
                        objectName: "trackInsightVisualizer"
                        visible: djconnect.trackInsightVisualizer.available === true
                        Layout.fillWidth: true
                        Layout.preferredHeight: 164
                        radius: root.standardButtonRadius
                        clip: true

                        property var visualizerData: djconnect.trackInsightVisualizer
                        property real phase: 0

                        onVisibleChanged: trackInsightVisualizerCanvas.requestPaint()
                        onVisualizerDataChanged: {
                            phase = 0
                            trackInsightVisualizerCanvas.requestPaint()
                        }

                        Timer {
                            interval: 180
                            repeat: true
                            running: root.wallProfile && trackInsightVisualizer.visible && root.activeScreen === "trackinsight"
                                     && djconnect.playing && root.active && !root.screenBlanked && !GlassStyle.reduceMotion
                            onTriggered: {
                                trackInsightVisualizer.phase = (trackInsightVisualizer.phase + 0.08) % 6.28
                                trackInsightVisualizerCanvas.requestPaint()
                            }
                        }

                        Canvas {
                            id: trackInsightVisualizerCanvas
                            anchors.fill: parent
                            antialiasing: true
                            onPaint: {
                                var ctx = getContext("2d")
                                ctx.clearRect(0, 0, width, height)
                                var data = trackInsightVisualizer.visualizerData || {}
                                var bars = data.bars || []
                                var colors = data.colors || []
                                var c0 = colors.length > 0 ? colors[0] : root.moodColor("gradientStart")
                                var c1 = colors.length > 1 ? colors[1] : root.moodColor("gradientMid")
                                var c2 = colors.length > 2 ? colors[2] : root.moodColor("gradientEnd")
                                var bg = ctx.createLinearGradient(0, 0, width, height)
                                bg.addColorStop(0.0, c0)
                                bg.addColorStop(0.58, c1)
                                bg.addColorStop(1.0, c2)
                                ctx.globalAlpha = 0.28
                                ctx.fillStyle = bg
                                ctx.fillRect(0, 0, width, height)
                                ctx.globalAlpha = 1

                                ctx.fillStyle = "rgba(5, 8, 18, 0.34)"
                                ctx.fillRect(0, 0, width, height)

                                var orbGradient = ctx.createRadialGradient(width * 0.55, height * 0.45, 4, width * 0.55, height * 0.45, Math.max(width, height) * 0.56)
                                orbGradient.addColorStop(0, c1)
                                orbGradient.addColorStop(0.42, "rgba(255,255,255,0.16)")
                                orbGradient.addColorStop(1, "rgba(0,0,0,0)")
                                ctx.globalAlpha = 0.42
                                ctx.fillStyle = orbGradient
                                ctx.fillRect(0, 0, width, height)
                                ctx.globalAlpha = 1

                                ctx.strokeStyle = "rgba(255,255,255,0.16)"
                                ctx.lineWidth = 1
                                for (var line = 0; line < 5; line++) {
                                    var y = height * (0.22 + line * 0.13)
                                    ctx.beginPath()
                                    ctx.moveTo(width * 0.08, y)
                                    ctx.bezierCurveTo(width * 0.28, y - 20, width * 0.52, y + 20, width * 0.92, y - 8)
                                    ctx.stroke()
                                }

                                if (bars.length === 0) {
                                    return
                                }
                                var baseY = height - 18
                                var topY = 28
                                var availableHeight = Math.max(28, baseY - topY)
                                var count = Math.min(48, bars.length)
                                var gap = Math.max(3, width * 0.008)
                                var barWidth = Math.max(4, (width - 34 - gap * (count - 1)) / count)
                                var startX = (width - (barWidth * count + gap * (count - 1))) / 2
                                var barGradient = ctx.createLinearGradient(0, topY, 0, baseY)
                                barGradient.addColorStop(0.0, c2)
                                barGradient.addColorStop(0.52, c1)
                                barGradient.addColorStop(1.0, c0)
                                ctx.fillStyle = barGradient
                                for (var i = 0; i < count; i++) {
                                    var value = Math.max(0.08, Math.min(1, Number(bars[i]) || 0.1))
                                    var pulse = 0.88 + Math.sin(trackInsightVisualizer.phase + i * 0.45) * 0.08
                                    var h = Math.max(10, availableHeight * value * pulse)
                                    var x = startX + i * (barWidth + gap)
                                    var yBar = baseY - h
                                    ctx.fillRect(x, yBar, barWidth, h)
                                }
                                ctx.fillStyle = c2
                                ctx.shadowColor = c2
                                ctx.shadowBlur = 16
                                ctx.beginPath()
                                ctx.arc(width * 0.5, baseY, 8, 0, Math.PI * 2)
                                ctx.fill()
                                ctx.shadowBlur = 0
                            }
                        }
                    }

                    GlassCard {
                        id: verifiedCreditsCard
                        objectName: "trackInsightVerifiedCredits"
                        readonly property var credit: djconnect.trackInsightVerifiedCredit
                        visible: !!credit.context
                        Layout.fillWidth: true
                        Text {
                            text: root.tr("track_insight_verified_credits")
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text
                            font.bold: true
                            font.pixelSize: 21
                            Layout.fillWidth: true
                            Accessible.role: Accessible.Heading
                        }
                        Text {
                            objectName: "trackInsightVerifiedContext"
                            text: verifiedCreditsCard.credit.context || ""
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 21
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                        SessionAttribution {
                            sources: verifiedCreditsCard.credit.url ? [{
                                provider: verifiedCreditsCard.credit.provider,
                                links: [verifiedCreditsCard.credit.url],
                                license: verifiedCreditsCard.credit.license
                            }] : []
                            Layout.fillWidth: true
                        }
                        Text {
                            visible: djconnect.trackInsightAudioNotice
                                && djconnect.trackInsightText === djconnect.trackInsightVerifiedCredit.context
                            text: root.tr("track_insight_unmeasured_audio")
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted
                            font.pixelSize: 17
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }
                    GlassCard {
                        id: trackAnalysisCard
                        objectName: "trackInsightAnalysisCard"
                        readonly property bool accompaniesCredit: !!verifiedCreditsCard.credit.context
                        visible: djconnect.trackInsightText.length > 0
                            && djconnect.trackInsightText !== djconnect.trackInsightVerifiedCredit.context
                        Layout.fillWidth: true

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            FeatureIcon {
                                iconName: trackAnalysisCard.accompaniesCredit ? "chat" : "trackInsight"
                                Layout.preferredWidth: 24
                                Layout.preferredHeight: 24
                                Accessible.ignored: true
                            }
                            Text {
                                objectName: "trackInsightAnalysisHeading"
                                text: root.tr(trackAnalysisCard.accompaniesCredit
                                    ? "track_insight_interpretation" : "track_insight_analysis_heading")
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: 21
                                font.bold: true
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                                Accessible.role: Accessible.Heading
                            }
                        }
                        Text {
                            objectName: "trackInsightAnalysisText"
                            text: djconnect.trackInsightText
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 21
                            wrapMode: Text.Wrap
                            Layout.fillWidth: true
                        }
                        Text {
                            objectName: "trackInsightUnmeasuredNotice"
                            visible: djconnect.trackInsightAudioNotice
                            text: root.tr("track_insight_unmeasured_audio")
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted
                            font.pixelSize: 17
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }

                    GridLayout {
                        id: trackInsightMetricsGrid
                        objectName: "trackInsightMetricsGrid"
                        readonly property var cards: djconnect.trackInsightItems.concat(djconnect.trackInsightBodyDescriptors)
                        visible: cards.length > 0
                        columns: Math.max(1, Math.min(3, cards.length,
                            Math.floor((trackInsightScroll.availableWidth + columnSpacing) / (172 + columnSpacing))))
                        rowSpacing: 8
                        columnSpacing: 8
                        Layout.fillWidth: true

                        Repeater {
                            model: trackInsightMetricsGrid.cards

                            GlassSurface {
                                required property var modelData
                                required property int index
                                objectName: modelData.id ? "trackInsightDescriptor-" + modelData.id : "trackInsightMetric-" + index
                                border.color: root.moodColor("focus")
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                Layout.minimumWidth: 0
                                Layout.preferredHeight: Math.max(64, trackMetricContent.implicitHeight + 16)
                                Layout.alignment: Qt.AlignTop
                                radius: root.standardButtonRadius

                                ColumnLayout {
                                    id: trackMetricContent
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    spacing: 1

                                    Text {
                                        text: root.trackInsightLabel(modelData.title || modelData.kind || "")
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                        color: BrandTheme.colors.text
                                        font.pixelSize: 15
                                        font.bold: true
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                    }

                                    Text {
                                        text: modelData.value || ""
                                        visible: text.length > 0
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 19
                                        font.bold: true
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                    }
                                }
                            }
                        }
                    }

                    Repeater {
                        model: djconnect.trackInsightSections

                        GlassSurface {
                            required property var modelData
                            required property int index
                            objectName: "trackInsightSection-" + index
                            border.color: root.moodColor("focus")
                            Layout.fillWidth: true
                            Layout.preferredHeight: trackSectionContent.implicitHeight + 18
                            radius: root.standardButtonRadius

                            ColumnLayout {
                                id: trackSectionContent
                                anchors.fill: parent
                                anchors.margins: 9
                                spacing: 5

                                Text {
                                    text: root.trackInsightLabel(modelData.title || modelData.kind || modelData.id || "")
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 18
                                    font.bold: true
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }

                                Text {
                                    visible: modelData.body && modelData.body.length > 0
                                    text: modelData.body || ""
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.text
                                    font.pixelSize: 17
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }

                                Repeater {
                                    model: modelData.details || []
                                    Text {
                                        text: "- " + modelData
                                        textFormat: Text.PlainText
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 16
                                        wrapMode: Text.WordWrap
                                        Layout.fillWidth: true
                                    }
                                }
                                Text {
                                    objectName: "trackInsightSectionSource"
                                    readonly property string sourceLabel: modelData.source || ""
                                    visible: sourceLabel.length > 0
                                    text: root.tr("sources") + " · " + sourceLabel
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 15
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }
                            }
                        }
                    }
                }
            }
        }
        GlassPopup {
            id: trackInsightMoodPopup
            objectName: "trackInsightVisualMoodPopup"
            parent: trackInsightPanel
            property point invoker: Qt.point(-1, -1)
            function openFrom(button) {
                invoker = button.mapToItem(trackInsightPanel, button.width / 2, button.height)
                open()
            }
            x: Math.max(12, Math.min(invoker.x - width / 2, trackInsightPanel.width - width - 12))
            y: invoker.y + 12
            width: Math.min(trackInsightPanel.width - 24, 440)
            padding: 18
            modal: true
            dim: false
            focus: true
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
            onClosed: invoker = Qt.point(-1, -1)
            background: GlassSurface {
                id: visualMoodSurface
                popover: true
                elevated: true
                GlassPopoutPointer {
                    objectName: "trackInsightVisualMoodPointer"
                    edge: trackInsightMoodPopup.invoker.x < 0 ? "" : "top"
                    anchorX: trackInsightMoodPopup.invoker.x - trackInsightMoodPopup.x
                    fillColor: visualMoodSurface.glassEnabled ? visualMoodSurface.surfaceFill : visualMoodSurface.resolvedTint
                    strokeColor: visualMoodSurface.border.color
                }
            }

            contentItem: ColumnLayout {
                spacing: 12
                Text {
                    text: root.tr("shared_field_mood")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    font.bold: true
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 8
                    rowSpacing: 8
                    Repeater {
                        model: ["chill", "groove", "energy", "party"]
                        GlassButton {
                            required property string modelData
                            objectName: "trackInsightVisualMood-" + modelData
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            iconName: "mood_" + modelData
                            text: root.tr("shared_mood_" + modelData)
                            checked: trackInsightPanel.visualMood === modelData
                            enabled: trackInsightPanel.canChooseVisualMood
                            onClicked: {
                                if (!trackInsightPanel.canChooseVisualMood)
                                    return
                                root.trackInsightVisualMood = modelData
                                trackInsightMoodPopup.close()
                            }
                        }
                    }
                }
            }
        }
    }

    component DiscoveryArtwork: GlassArtworkFrame {
        id: artwork
        required property var recommendation
        backend: djconnect
        imageItem: roundTrackCover ? roundedCover : cover
        active: visible && (root.activeScreen === "discover" || root.activeScreen === "musicdna") && !root.screenBlanked
        leaseKey: djconnect.activeProfileId + "|" + (recommendation.payload || "")
        property string displayIcon: djconnect.demoMode ? "music" : "discover"
        property bool playbackPending: false
        property Item horizontalViewport: null
        property Item verticalViewport: null
        property bool roundArtistCover: false
        property bool roundDetailCover: false
        property bool roundTrackTile: false
        readonly property bool roundTrackCover: !!verticalViewport
            && (recommendation.kind === "track" || roundArtistCover || roundDetailCover || roundTrackTile)
        property string roundedArtworkOwner: ""
        readonly property bool roundOwnerCurrent: roundedArtworkOwner === djconnect.activeProfileId
        readonly property bool wantsRoundedCover: active && roundTrackCover && roundOwnerCurrent && !expired
            && intersects(horizontalViewport) && intersects(verticalViewport)
        property int roundedGeneration: 0
        property int attemptedRound: -1
        property bool rounding: false
        property url roundedSource: ""
        function intersects(viewport) {
            if (!viewport) return true
            // Depend on viewport movement as well as our delegate/shelf geometry.
            const geometry = viewport.contentX + viewport.contentY + x + y + width + height
            if (!Number.isFinite(geometry) || !viewport.visible) return false
            const origin = mapToItem(viewport, 0, 0)
            return origin.x < viewport.width && origin.x + width > 0
                && origin.y < viewport.height && origin.y + height > 0
        }
        function invalidateRoundedCover() {
            roundedGeneration++
            roundedSource = ""
            roundLater.restart()
        }
        function tryRounding() {
            if (!wantsRoundedCover || rounding || attemptedRound === roundedGeneration
                    || cover.status !== Image.Ready || cover.width <= 0 || cover.height <= 0)
                return
            if (!GlassStyle.claimPalette(artwork)) return
            const generation = roundedGeneration
            const target = artwork
            const ratio = Math.min(1, 224 / Math.max(cover.width, cover.height))
            const size = Qt.size(Math.max(1, Math.floor(cover.width * ratio)), Math.max(1, Math.floor(cover.height * ratio)))
            const fraction = roundArtistCover ? 0.5
                : Math.min(0.4, Math.max(0, radius - contentInset) / Math.min(cover.width, cover.height))
            attemptedRound = generation
            rounding = true
            if (!cover.grabToImage(function(result) {
                if (!target) return
                target.rounding = false
                if (target.roundedGeneration === generation && target.wantsRoundedCover)
                    target.roundedSource = target.backend.roundVisibleArtwork(result.image, fraction)
                GlassStyle.releasePalette(target)
                if (target.roundedGeneration !== generation) target.scheduleRound()
            }, size)) {
                rounding = false
                GlassStyle.releasePalette(artwork)
            }
        }
        function scheduleRound() { roundLater.restart() }
        // Recommendation metadata can change while the cover URL and lease
        // stay the same. Their own bindings invalidate pixels when necessary.
        onRecommendationChanged: roundedArtworkOwner = djconnect.activeProfileId
        onWantsRoundedCoverChanged: invalidateRoundedCover()
        onLeaseKeyChanged: invalidateRoundedCover()
        onWidthChanged: invalidateRoundedCover()
        onHeightChanged: invalidateRoundedCover()
        Timer { id: roundLater; interval: 0; onTriggered: artwork.tryRounding() }
        Connections {
            target: GlassStyle
            function onPaletteOwnerChanged() {
                if (!GlassStyle.paletteOwner && artwork.wantsRoundedCover && artwork.attemptedRound !== artwork.roundedGeneration)
                    artwork.scheduleRound()
            }
        }
        Component.onDestruction: GlassStyle.releasePalette(artwork)
        readonly property real expiresAt: recommendation.imageExpiresAt || 0
        property bool expired: false
        function checkImageExpiry() {
            expiryTimer.stop()
            expired = expiresAt > 0 && expiresAt <= Date.now()
            if (active && expiresAt > 0 && !expired) {
                expiryTimer.interval = Math.max(1, Math.ceil(expiresAt - Date.now()))
                expiryTimer.start()
            }
        }
        onExpiresAtChanged: checkImageExpiry()
        onActiveChanged: checkImageExpiry()
        Component.onCompleted: {
            roundedArtworkOwner = djconnect.activeProfileId
            checkImageExpiry()
        }
        Timer { id: expiryTimer; onTriggered: artwork.checkImageExpiry() }
        radius: 20
        clip: true

        FeatureIcon {
            objectName: "discoveryArtworkFallback"
            anchors.centerIn: parent
            width: Math.min(42, parent.width * 0.7); height: width
            iconName: artwork.displayIcon
            visible: artwork.roundTrackCover ? roundedCover.status !== Image.Ready
                : cover.status === Image.Null || cover.status === Image.Error
        }
        Image {
            id: cover
            objectName: "discoveryArtworkImage"
            anchors.fill: parent
            source: artwork.active && !artwork.expired && (!artwork.roundTrackCover || artwork.roundOwnerCurrent)
                ? artwork.recommendation.imageUrl || "" : ""
            cache: false
            sourceSize: root.lowMemoryProfile
                ? Qt.size(Math.min(224, Math.ceil(width)), Math.min(224, Math.ceil(height)))
                : Qt.size(Math.ceil(width), Math.ceil(height))
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            visible: status === Image.Ready
            opacity: artwork.roundTrackCover ? 0 : 1
            onSourceChanged: artwork.invalidateRoundedCover()
            onStatusChanged: if (status === Image.Ready) artwork.scheduleRound()
        }
        Image {
            id: roundedCover
            objectName: "discoveryRoundedTrackCover"
            anchors.fill: parent
            source: artwork.wantsRoundedCover ? artwork.roundedSource : ""
            cache: false
            asynchronous: true
            fillMode: Image.Stretch // Input is the original rendered aspect-crop.
            visible: status === Image.Ready
        }
        Image {
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.margins: 4
            width: Math.min(56, parent.width * 0.8); height: width * 0.54
            fillMode: Image.PreserveAspectFit
            source: "spotify-attribution.png"
            visible: artwork.imageItem.visible && !!artwork.recommendation.imageSourceUrl
            Accessible.name: "Spotify"
            TapHandler { onTapped: Qt.openUrlExternally(artwork.recommendation.imageSourceUrl) }
        }
        Rectangle {
            anchors.fill: parent
            radius: Math.max(0, artwork.radius - artwork.contentInset)
            color: "#5c000000"
            visible: artwork.active && artwork.playbackPending
        }
        Loader {
            anchors.centerIn: parent
            active: artwork.active && (artwork.playbackPending || cover.status === Image.Loading)
            sourceComponent: LoadingSpinner {
                objectName: "discoveryArtworkSpinner"
            }
        }
    }

    component DiscoveryFeedbackOption: MenuItem {
        implicitHeight: Math.max(48, implicitBackgroundHeight + topInset + bottomInset,
                                 implicitContentHeight + topPadding + bottomPadding)
    }

    component DiscoveryChipStrip: Flickable {
        id: strip
        property var values: []
        property string accessibleLabel: ""
        visible: values.length > 0
        activeFocusOnTab: visible && contentWidth > width
        Accessible.role: Accessible.Pane
        Accessible.name: accessibleLabel
        implicitHeight: chips.implicitHeight + 8
        contentWidth: chips.implicitWidth
        contentHeight: height
        flickableDirection: Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        Keys.onLeftPressed: strip.scrollLabels(-1)
        Keys.onRightPressed: strip.scrollLabels(1)
        ScrollBar.horizontal: ScrollBar {
            policy: strip.activeFocus ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
        }

        function scrollLabels(direction) {
            cancelFlick()
            contentX = Math.max(originX, Math.min(contentX + direction * width / 2,
                                                 originX + Math.max(0, contentWidth - width)))
        }
        function resetLabelScroll() {
            cancelFlick()
            contentX = originX
        }

        RowLayout {
            id: chips
            y: 4
            width: implicitWidth
            height: implicitHeight
            spacing: 6
            Repeater {
                model: strip.values
                delegate: GlassSurface {
                    required property string modelData
                    radius: 14
                    implicitWidth: chipText.implicitWidth + 16
                    implicitHeight: chipText.implicitHeight + 10
                    Text {
                        id: chipText
                        anchors.centerIn: parent
                        text: parent.modelData
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: 15
                    }
                }
            }
        }
    }

    function closeDiscoveryDetail() {
        if (musicDiscoveryLoader.item) musicDiscoveryLoader.item.closeDetail()
    }

    NavigationPageLoader {
        id: musicDiscoveryLoader
        objectName: "musicDiscoveryLoader"
        visible: root.activeScreen === "discover"
        z: 17
        sourceComponent: Component { MusicDiscoveryPage {} }
    }

    component MusicDiscoveryPage: Rectangle {
        id: musicDiscoveryPanel
        objectName: "musicDiscoveryPanel"
        readonly property alias detailVisible: discoveryDetail.visible
        function closeDetail() { discoveryDetail.close() }
        color: "transparent"

        readonly property bool requiresMusicDna: djconnect.musicDnaConsentKnown ? !djconnect.musicDnaEnabled
            : djconnect.musicDiscoveryDnaDisabled
        readonly property bool canOfferOptIn: visible && djconnect.musicDnaConsentKnown && requiresMusicDna
            && !djconnect.musicDnaBusy && !djconnect.musicDiscoveryBusy
        onCanOfferOptInChanged: if (canOfferOptIn) Qt.callLater(root.offerMusicDnaOptIn, "discover")
        readonly property bool showEmptyFeed: sections.length === 0 && !djconnect.musicDiscoveryBusy
        readonly property int profileRevision: djconnect.musicDnaContextRevision
        property var shelfReading: new Map()
        property var feedReading: null
        onProfileRevisionChanged: {
            closeDetail()
            renewedArtworkThrough = 0
            retriedExpiredArtwork = false
            clearDiscoveryReading()
        }
        onRequiresMusicDnaChanged: if (requiresMusicDna) clearDiscoveryReading()
        Connections {
            target: djconnect
            function onDemoModeChanged() { musicDiscoveryPanel.clearDiscoveryReading() }
        }
        readonly property bool canRenewArtwork: visible && root.active && !root.screenBlanked
            && !root.splashVisible && djconnect.paired && !djconnect.demoMode
            && !djconnect.versionMismatchVisible && !djconnect.musicDiscoveryBusy
            && !requiresMusicDna
        property real renewedArtworkThrough: 0
        property bool retriedExpiredArtwork: false
        readonly property var visibleRecommendations: requiresMusicDna ? [] : djconnect.musicDiscoveryItems.filter(function(item) {
            return item.sectionId && item.sectionTitle && item.discoveryItemId && item.title
        })
        onVisibleRecommendationsChanged: {
            if (!visibleRecommendations.some(item => !item.imageUrl && item.imageExpiresAt > 0))
                retriedExpiredArtwork = false
        }
        readonly property real nextArtworkExpiry: {
            let deadline = 0
            for (const item of visibleRecommendations) {
                if ((item.imageUrl || !retriedExpiredArtwork) && item.imageExpiresAt > renewedArtworkThrough
                        && (deadline === 0 || item.imageExpiresAt < deadline))
                    deadline = item.imageExpiresAt
            }
            return deadline
        }
        onCanRenewArtworkChanged: Qt.callLater(scheduleArtworkRenewal)
        onNextArtworkExpiryChanged: Qt.callLater(scheduleArtworkRenewal)
        Component.onCompleted: {
            syncShelfLayout()
            Qt.callLater(scheduleArtworkRenewal)
        }

        function scheduleArtworkRenewal() {
            artworkRenewalTimer.stop()
            if (!canRenewArtwork || nextArtworkExpiry === 0) return
            artworkRenewalTimer.interval = Math.max(1000, Math.ceil(nextArtworkExpiry - Date.now() + 200))
            artworkRenewalTimer.start()
        }

        Timer {
            id: artworkRenewalTimer
            onTriggered: {
                if (!musicDiscoveryPanel.canRenewArtwork || musicDiscoveryPanel.nextArtworkExpiry === 0) return
                const now = Date.now()
                if (now < musicDiscoveryPanel.nextArtworkExpiry) {
                    musicDiscoveryPanel.scheduleArtworkRenewal()
                    return
                }
                // A failed read can leave the same leases in the feed.
                if (musicDiscoveryPanel.visibleRecommendations.some(item => !item.imageUrl
                        && item.imageExpiresAt === musicDiscoveryPanel.nextArtworkExpiry))
                    musicDiscoveryPanel.retriedExpiredArtwork = true
                musicDiscoveryPanel.renewedArtworkThrough = now
                djconnect.loadMusicDiscovery()
            }
        }

        ProfileReadOnOpen {
            id: discoveryProfileRead
            surfaceVisible: musicDiscoveryPanel.visible && !(djconnect.musicDnaConsentKnown && !djconnect.musicDnaEnabled)
            busy: djconnect.musicDiscoveryBusy
            loaded: djconnect.musicDiscoveryLoaded
            onRequested: if (!djconnect.musicDiscoveryNeedsRecovery) djconnect.openMusicDiscovery()
        }

        Timer {
            readonly property bool recoveryNeeded: djconnect.musicDiscoveryNeedsRecovery
            readonly property var retryDelays: [3000, 8000, 30000]
            property int attempt: 0
            interval: retryDelays[attempt]
            running: recoveryNeeded && discoveryProfileRead.canLoadProfile
            onRecoveryNeededChanged: if (!recoveryNeeded) attempt = 0
            repeat: true
            onTriggered: {
                if (!recoveryNeeded || !discoveryProfileRead.canLoadProfile) return
                attempt = Math.min(attempt + 1, retryDelays.length - 1)
                djconnect.loadMusicDiscovery()
            }
        }

        readonly property var sections: {
            const groups = []
            for (const item of visibleRecommendations) {
                const last = groups[groups.length - 1]
                if (last && last.id === item.sectionId)
                    last.items.push(item)
                else
                    groups.push({id: item.sectionId, title: item.sectionTitle, items: [item]})
            }
            return groups
        }
        // Keep model identity separate from hydrated recommendation fields.
        // A metadata-only read updates the existing tiles without remounting artwork.
        property var shelfLayout: []
        property string shelfLayoutKey: ""
        function recommendationKey(recommendation) {
            return JSON.stringify([recommendation.kind, recommendation._media_key
                || [recommendation.id, recommendation.title, recommendation.subtitle]])
        }
        function syncShelfLayout() {
            const next = sections.map(section => ({id: section.id, items: section.items.map(item => ({
                discoveryItemId: item.discoveryItemId, key: musicDiscoveryPanel.recommendationKey(item)
            }))}))
            const key = JSON.stringify(next)
            if (shelfLayoutKey === key) return
            shelfLayoutKey = key
            shelfLayout = next
            const visibleIds = new Set(next.map(section => section.id))
            for (const id of shelfReading.keys())
                if (!visibleIds.has(id)) shelfReading.delete(id)
            if (feedReading && feedReadingRestore) feedReadingRestore.restart()
        }
        onSectionsChanged: syncShelfLayout()

        function clearDiscoveryReading() {
            shelfReading.clear()
            feedReading = null
            if (feedReadingRestore) feedReadingRestore.stop()
            if (discoveryFlick) discoveryScroll.insetBounds.rewind()
        }

        function rememberFeedReading() {
            if (!visible || !discoveryShelves || !feedReadingRestore || feedReadingRestore.running) return
            const y = discoveryFlick.contentY
            feedReading = null
            if (y <= discoveryScroll.insetBounds.start + 1) return
            for (let index = 0; index < discoveryShelves.count; ++index) {
                const row = discoveryShelves.itemAt(index)
                if (row && row.y + row.height > y && row.y < y + discoveryFlick.height) {
                    feedReading = {id: row.modelData.id, offset: y - row.y, index: index}
                    return
                }
            }
        }

        Timer {
            id: feedReadingRestore
            interval: 32
            onTriggered: {
                const anchor = musicDiscoveryPanel.feedReading
                if (!anchor || !musicDiscoveryPanel.visible || discoveryFlick.moving || !discoveryShelves.count) return
                discoveryContent.ensurePolished()
                const found = musicDiscoveryPanel.sections.findIndex(section => section.id === anchor.id)
                const index = found >= 0 ? found : Math.min(anchor.index, discoveryShelves.count - 1)
                const row = discoveryShelves.itemAt(index)
                if (row) discoveryFlick.contentY = discoveryScroll.insetBounds.clamp(row.y + anchor.offset)
            }
        }

        function rememberShelfReading(view, sectionId, userMovement) {
            const x = view.contentX
            if (x <= view.originX + 1) {
                if (userMovement) shelfReading.delete(sectionId)
                return
            }
            let index = view.indexAt(x + 1, 1)
            if (index < 0) index = view.indexAt(x + view.spacing + 1, 1)
            const card = view.itemAtIndex(index)
            if (card) shelfReading.set(sectionId, {id: card.modelData.discoveryItemId, offset: x - card.x, index: index})
        }

        function restoreShelfReading(view, sectionId) {
            const anchor = shelfReading.get(sectionId)
            if (!anchor || !visible || !view || view.moving || !view.count) return
            const found = view.model.findIndex(candidate => candidate.discoveryItemId === anchor.id)
            const index = found >= 0 ? found : Math.min(anchor.index, view.count - 1)
            view.positionViewAtIndex(index, ListView.Beginning)
            view.forceLayout()
            const card = view.itemAtIndex(index)
            if (card) view.contentX = Math.max(view.originX,
                Math.min(card.x + anchor.offset, view.originX + Math.max(0, view.contentWidth - view.width)))
        }

        function recommendationStarting(recommendation) {
            return !!recommendation && djconnect.musicDiscoveryPlayingId.length > 0
                && djconnect.musicDiscoveryPlayingId === recommendation.discoveryItemId
                && djconnect.musicDiscoveryPlayingSectionId === recommendation.sectionId
                && (!djconnect.musicDiscoveryPlayingMediaKey
                    || djconnect.musicDiscoveryPlayingMediaKey === recommendation._media_key)
        }

        function kindLabel(kind) {
            switch (kind) {
            case "track": return root.tr("music_discovery_kind_track")
            case "album": return root.tr("music_discovery_kind_album")
            case "artist": return root.tr("music_discovery_kind_artist")
            case "playlist": return root.tr("music_discovery_kind_playlist")
            default: return ""
            }
        }

        onVisibleChanged: if (!visible) discoveryDetail.close()

        ModalBlocker {}

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: root.width > root.height ? root.mediaPageHorizontalInset : 20
            anchors.topMargin: root.wallProfile ? 32 : 10
            anchors.rightMargin: anchors.leftMargin
            anchors.bottomMargin: root.navigationBottomInset + 20
            spacing: root.wallProfile ? 22 : 10

            AppPageToolbar {
                title: root.playbackScreenTitle("music_discovery")
                Layout.preferredHeight: compact ? implicitHeight : 140
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")
                Layout.fillWidth: true

                RefreshIconButton {
                    id: discoveryRefreshButton
                    objectName: "discoveryRefreshButton"
                    text: root.tr("refresh_discovery")
                    loading: djconnect.musicDiscoveryBusy || (musicDiscoveryPanel.requiresMusicDna && djconnect.musicDnaBusy)
                    enabled: !loading
                    onClicked: djconnect.refreshMusicDiscovery()
                }
            }

            PageScrollView {
                id: discoveryScroll
                bottomOverlay: parent.anchors.bottomMargin
                objectName: "discoveryFeed"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                Flickable {
                    id: discoveryFlick
                    contentWidth: width
                    contentHeight: discoveryContent.implicitHeight
                    boundsBehavior: Flickable.DragOverBounds
                    flickableDirection: Flickable.VerticalFlick
                    onContentYChanged: musicDiscoveryPanel.rememberFeedReading()

                    PullToRefresh {
                        objectName: "discoveryPullToRefresh"
                        flickable: discoveryFlick
                        canRefresh: musicDiscoveryPanel.visible && root.active && !root.screenBlanked
                            && !musicDiscoveryPanel.detailVisible && (djconnect.paired || djconnect.demoMode)
                            && !musicDiscoveryPanel.requiresMusicDna
                            && !djconnect.musicDiscoveryBusy && musicDiscoveryPanel.sections.length > 0
                        onRefreshRequested: djconnect.refreshMusicDiscovery()
                    }

                    ColumnLayout {
                        id: discoveryContent
                        width: discoveryFlick.width
                        spacing: root.wallProfile ? 20 : 12

                        IntroductionCard {
                            objectName: "discoveryIntroduction"
                            compact: root.width < 900
                            animationVisible: y + height > discoveryFlick.contentY
                                && y < discoveryFlick.contentY + discoveryFlick.height
                            iconName: "discover"
                            title: root.tr("music_discovery")
                            message: root.tr("music_discovery_introduction")
                        }

                        GlassSurface {
                            objectName: "discoveryMusicDnaGate"
                            hero: true
                            visible: musicDiscoveryPanel.requiresMusicDna && djconnect.musicDiscoveryError.length === 0
                            Layout.fillWidth: true
                            Layout.preferredHeight: discoveryMusicDnaDisabledColumn.implicitHeight + 28
                            radius: root.standardButtonRadius

                            ColumnLayout {
                                id: discoveryMusicDnaDisabledColumn
                                anchors.fill: parent
                                anchors.margins: 14
                                spacing: 10

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    FeatureIcon {
                                        objectName: "discoveryMusicDnaLock"
                                        iconName: "lock"
                                        iconColor: BrandTheme.colors.actionAccent
                                        Layout.preferredWidth: 28
                                        Layout.preferredHeight: 28
                                    }
                                    Text {
                                        text: root.tr("music_dna_disabled")
                                        color: BrandTheme.colors.text
                                        font.pixelSize: 21
                                        font.bold: true
                                        wrapMode: Text.WordWrap
                                        Layout.fillWidth: true
                                    }
                                }

                                Text {
                                    text: root.tr("music_discovery_requires_music_dna")
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 19
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }

                                GlassButton {
                                    objectName: "discoveryEnableMusicDna"
                                    text: root.tr("music_discovery_enable")
                                    iconName: "sparkles"
                                    wrapText: true
                                    primary: true
                                    enabled: !djconnect.musicDnaBusy && !djconnect.musicDiscoveryBusy
                                    font.pixelSize: 19
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 52
                                    onClicked: root.openMusicDnaPrompt(true)
                                }
                            }
                        }

                        Text {
                            objectName: "discoveryEmptyFeedText"
                            visible: !djconnect.musicDiscoveryBusy && (djconnect.musicDiscoveryError.length > 0
                                || (musicDiscoveryPanel.showEmptyFeed && !musicDiscoveryPanel.requiresMusicDna))
                            textFormat: Text.PlainText
                            text: {
                                if (djconnect.musicDiscoveryError.length > 0) return djconnect.musicDiscoveryError
                                if (!djconnect.musicDiscoveryDnaDisabled && djconnect.musicDiscoveryEmptyText.length > 0)
                                    return djconnect.musicDiscoveryEmptyText
                                return root.tr("music_discovery_empty")
                            }
                            color: BrandTheme.colors.muted
                            font.pixelSize: 20
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.WordWrap
                            Layout.topMargin: root.wallProfile ? 12 : 4
                            Layout.fillWidth: true
                        }

                        Repeater {
                            id: discoveryShelves
                            model: musicDiscoveryPanel.shelfLayout

                            delegate: GlassSurface {
                                id: shelf
                                required property var modelData
                                required property int index
                                readonly property var liveSection: {
                                    const section = musicDiscoveryPanel.sections[index]
                                    return section && section.id === modelData.id ? section : ({})
                                }
                                objectName: "discoveryShelf-" + shelf.modelData.id
                                Layout.fillWidth: true
                                implicitHeight: shelfContent.implicitHeight + 2 * inset
                                radius: root.standardButtonRadius
                                property int inset: root.wallProfile ? 20 : 12

                                ColumnLayout {
                                    id: shelfContent
                                    anchors.fill: parent
                                    anchors.margins: shelf.inset
                                    spacing: 10

                                    Text {
                                        visible: text.length > 0
                                        text: shelf.liveSection.title || ""
                                        textFormat: Text.PlainText
                                        color: BrandTheme.colors.text
                                        font.pixelSize: root.wallProfile ? 24 : 20
                                        font.bold: true
                                        wrapMode: Text.WordWrap
                                        Layout.fillWidth: true
                                    }

                                    ListView {
                                        id: shelfItems
                                        objectName: "discoveryShelfItems"
                                        readonly property int tileWidth: root.wallProfile ? 192 : 142
                                        readonly property int textSpacing: 4
                                        property bool readingReady: false
                                        function scheduleReadingRestore() {
                                            readingReady = false
                                            if (shelfReadingRestore) shelfReadingRestore.restart()
                                        }
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: tileWidth
                                            + 2 * Math.ceil(Math.max(titleMetrics.height, titleMetrics.lineSpacing))
                                            + 3 * Math.ceil(Math.max(captionMetrics.height, captionMetrics.lineSpacing))
                                            + Math.ceil(kindMetrics.height) + 4 * textSpacing
                                        orientation: ListView.Horizontal
                                        boundsBehavior: Flickable.StopAtBounds
                                        clip: true
                                        spacing: 12
                                        model: shelf.modelData.items
                                        Component.onCompleted: scheduleReadingRestore()
                                        onModelChanged: scheduleReadingRestore()
                                        onContentXChanged: if (readingReady)
                                            musicDiscoveryPanel.rememberShelfReading(shelfItems, shelf.modelData.id,
                                                                                    moving || shelfScrollBar.pressed)
                                        ScrollBar.horizontal: ScrollBar { id: shelfScrollBar }
                                        Timer {
                                            id: shelfReadingRestore
                                            interval: 32
                                            onTriggered: {
                                                musicDiscoveryPanel.restoreShelfReading(shelfItems, shelf.modelData.id)
                                                shelfItems.readingReady = true
                                            }
                                        }
                                        FontMetrics { id: titleMetrics; font.pixelSize: 18; font.bold: true }
                                        FontMetrics { id: captionMetrics; font.pixelSize: 15 }
                                        FontMetrics {
                                            id: kindMetrics
                                            font.pixelSize: 14
                                            font.bold: true
                                            font.capitalization: Font.AllUppercase
                                        }

                                        delegate: Button {
                                            id: recommendationCard
                                            required property var modelData
                                            readonly property var recommendation: (shelf.liveSection.items || []).find(item =>
                                                item.discoveryItemId === modelData.discoveryItemId
                                                && musicDiscoveryPanel.recommendationKey(item) === modelData.key) || ({})
                                            objectName: "discoveryRecommendation"
                                            enabled: !!recommendation.discoveryItemId
                                            width: shelfItems.tileWidth
                                            height: Math.min(shelfItems.height, recommendationContent.implicitHeight)
                                            padding: 0
                                            Accessible.name: recommendation.title || ""
                                            onClicked: discoveryDetail.showRecommendation(recommendation, recommendationArtwork)
                                            background: Item {}

                                            contentItem: ColumnLayout {
                                                id: recommendationContent
                                                spacing: shelfItems.textSpacing
                                                DiscoveryArtwork {
                                                    id: recommendationArtwork
                                                    objectName: "discoveryCardArtwork"
                                                    horizontalViewport: shelfItems
                                                    verticalViewport: discoveryFlick
                                                    recommendation: recommendationCard.recommendation
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: shelfItems.tileWidth
                                                    playbackPending: musicDiscoveryPanel.recommendationStarting(recommendationCard.recommendation)
                                                }
                                                Text {
                                                    text: recommendationCard.recommendation.title || ""
                                                    textFormat: Text.PlainText
                                                    color: BrandTheme.colors.text
                                                    font: titleMetrics.font
                                                    maximumLineCount: 2
                                                    wrapMode: Text.Wrap
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                                Text {
                                                    text: recommendationCard.recommendation.subtitle || ""
                                                    visible: text.length > 0 && !(recommendationCard.recommendation.kind === "artist"
                                                        && text.trim().toLowerCase() === "artist")
                                                    textFormat: Text.PlainText
                                                    color: BrandTheme.colors.muted
                                                    font: captionMetrics.font
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                                Text {
                                                    text: recommendationCard.recommendation.reason || ""
                                                    visible: text.length > 0
                                                    textFormat: Text.PlainText
                                                    color: BrandTheme.colors.muted
                                                    font: captionMetrics.font
                                                    maximumLineCount: 2
                                                    wrapMode: Text.Wrap
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                                Text {
                                                    objectName: "discoveryCardKind"
                                                    text: musicDiscoveryPanel.kindLabel(recommendationCard.recommendation.kind)
                                                    visible: text.length > 0 && recommendationCard.recommendation.kind !== "artist"
                                                        && !(recommendationCard.recommendation.sectionId === "rediscover"
                                                            && recommendationCard.recommendation.kind === "track")
                                                    color: BrandTheme.colors.text
                                                    font: kindMetrics.font
                                                    Layout.fillWidth: true
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        GlassPopup {
            id: discoveryDetail
            objectName: "discoveryDetail"
            property var selected: null
            property rect sourceRect: Qt.rect(0, 0, 0, 0)
            readonly property int popoutMargin: 16
            readonly property int pointingGap: 12
            // Point to the tapped artwork only where the card fits without covering it.
            readonly property string sourceEdge: {
                if (sourceRect.width <= 0 || !parent) return ""
                if (sourceRect.x >= width + popoutMargin + pointingGap) return "right"
                if (parent.width - sourceRect.x - sourceRect.width >= width + popoutMargin + pointingGap)
                    return "left"
                if (parent.height - sourceRect.y - sourceRect.height >= height + popoutMargin + pointingGap)
                    return "top"
                if (sourceRect.y >= height + popoutMargin + pointingGap) return "bottom"
                return ""
            }
            function boundedPosition(target, extent, viewport) {
                return Math.max(popoutMargin, Math.min(target, viewport - extent - popoutMargin))
            }
            readonly property var item: selected ? musicDiscoveryPanel.visibleRecommendations.find(function(candidate) {
                return candidate.sectionId === selected.sectionId && candidate.discoveryItemId === selected.discoveryItemId
                    && musicDiscoveryPanel.recommendationKey(candidate) === selected.key
            }) : null
            readonly property bool actionBusy: djconnect.musicDiscoveryBusy || djconnect.musicDiscoveryPlayingId.length > 0
            readonly property string actionError: {
                const error = djconnect.musicDiscoveryActionError || ({})
                return item && error.sectionId === item.sectionId && error.itemId === item.discoveryItemId
                    && (!error.mediaKey || error.mediaKey === item._media_key) ? root.tr(error.key) : ""
            }
            readonly property var qualityChips: {
                if (!item) return []
                const chips = []
                const score = item.qualityScore
                if (typeof score === "number" && Number.isInteger(score) && score >= 0 && score <= 100)
                    chips.push(score + "/100")
                return chips.concat(labelsForCodes(item.qualityFactors, "music_discovery_quality_"))
            }
            readonly property var sourceChips: item ? labelsForCodes(item.reasonSources, "music_discovery_source_") : []

            function labelsForCodes(codes, prefix) {
                const labels = []
                for (const code of Array.from(codes || [])) {
                    if (typeof code !== "string" || !/^[a-z_]+$/.test(code)) continue
                    const key = prefix + code
                    const label = root.tr(key)
                    if (label !== key) labels.push(label)
                }
                return labels
            }
            parent: Overlay.overlay
            x: {
                if (!parent) return 0
                if (sourceEdge === "right") return sourceRect.x - width - pointingGap
                if (sourceEdge === "left") return sourceRect.x + sourceRect.width + pointingGap
                if (sourceEdge) return boundedPosition(sourceRect.x + (sourceRect.width - width) / 2, width, parent.width)
                return (parent.width - width) / 2
            }
            y: {
                if (!parent) return 0
                if (sourceEdge === "bottom") return sourceRect.y - height - pointingGap
                if (sourceEdge === "top") return sourceRect.y + sourceRect.height + pointingGap
                if (sourceEdge) return boundedPosition(sourceRect.y + (sourceRect.height - height) / 2, height, parent.height)
                return (parent.height - height) / 2
            }
            width: Math.min(root.width - 40, 520)
            height: Math.min(root.height - 56, detailContent.implicitHeight + topPadding + bottomPadding)
            modal: true
            focus: true
            padding: 16
            topPadding: closeRecommendationButton.height + 16
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
            background: GlassSurface {
                id: discoveryDetailSurface
                popover: true
                elevated: true
                GlassPopoutPointer {
                    objectName: "discoveryDetailPointer"
                    edge: discoveryDetail.sourceEdge
                    anchorX: discoveryDetail.sourceRect.x + discoveryDetail.sourceRect.width / 2 - discoveryDetail.x
                    anchorY: discoveryDetail.sourceRect.y + discoveryDetail.sourceRect.height / 2 - discoveryDetail.y
                    fillColor: discoveryDetailSurface.glassEnabled ? discoveryDetailSurface.surfaceFill : discoveryDetailSurface.resolvedTint
                    strokeColor: discoveryDetailSurface.border.color
                }
                GlassButton {
                    id: closeRecommendationButton
                    objectName: "closeDiscoveryDetail"
                    anchors.top: parent.top
                    anchors.right: parent.right
                    anchors.topMargin: 8
                    anchors.rightMargin: discoveryDetail.rightPadding
                    iconName: "close"
                    Accessible.name: root.tr("close")
                    onClicked: discoveryDetail.close()
                }
            }
            onItemChanged: if (!item) Qt.callLater(closeUnavailableRecommendation)
            onOpened: {
                const flick = detailScroll.contentItem
                flick.cancelFlick()
                flick.contentY = flick.originY
                recommendationQualityStrip.resetLabelScroll()
                recommendationSourceStrip.resetLabelScroll()
                closeRecommendationButton.forceActiveFocus(Qt.PopupFocusReason)
            }
            onClosed: {
                selected = null
                sourceRect = Qt.rect(0, 0, 0, 0)
            }

            function closeUnavailableRecommendation() {
                if (!item) close()
            }

            function closeCompletedRecommendation(sectionId, itemId, mediaKey) {
                if (selected && selected.sectionId === sectionId && selected.discoveryItemId === itemId
                        && (!mediaKey || selected.mediaKey === mediaKey))
                    close()
            }

            function showRecommendation(recommendation, source) {
                if (source && parent) {
                    const top = source.mapToItem(parent, 0, 0)
                    const bottom = source.mapToItem(parent, source.width, source.height)
                    sourceRect = Qt.rect(top.x, top.y, bottom.x - top.x, bottom.y - top.y)
                }
                selected = {sectionId: recommendation.sectionId, discoveryItemId: recommendation.discoveryItemId,
                    key: musicDiscoveryPanel.recommendationKey(recommendation), mediaKey: recommendation._media_key || ""}
                if (item) open()
            }

            function revealFocusedControl(control) {
                if (!control.activeFocus) return
                const flick = detailScroll.contentItem
                const top = control.mapToItem(flick.contentItem, 0, 0).y
                const bottom = top + control.height
                if (top < flick.contentY)
                    flick.contentY = Math.max(flick.originY, top)
                else if (bottom > flick.contentY + flick.height)
                    flick.contentY = Math.min(bottom - flick.height,
                                              flick.originY + Math.max(0, flick.contentHeight - flick.height))
            }

            Connections {
                target: djconnect
                function onDemoModeChanged() { discoveryDetail.close() }
                function onMusicDiscoveryPlayed(sectionId, itemId, mediaKey) {
                    discoveryDetail.closeCompletedRecommendation(sectionId, itemId, mediaKey)
                }
                function onMusicDiscoveryFeedbackConfirmed(sectionId, itemId, mediaKey) {
                    discoveryDetail.closeCompletedRecommendation(sectionId, itemId, mediaKey)
                }
            }

            contentItem: ScrollView {
                id: detailScroll
                objectName: "discoveryDetailScroll"
                clip: true
                contentWidth: availableWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                TapHandler {
                    onPressedChanged: if (pressed) root.recordActivity()
                }
                Connections {
                    target: detailScroll.contentItem
                    function onDraggingChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                }

                ColumnLayout {
                    id: detailContent
                    width: detailScroll.availableWidth
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        DiscoveryArtwork {
                            objectName: "discoveryDetailArtwork"
                            roundDetailCover: true
                            verticalViewport: detailScroll.contentItem
                            recommendation: discoveryDetail.item || ({})
                            playbackPending: musicDiscoveryPanel.recommendationStarting(discoveryDetail.item)
                            Layout.preferredWidth: root.wallProfile ? 92 : 96
                            Layout.preferredHeight: Layout.preferredWidth
                            Layout.alignment: Qt.AlignTop
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            Text {
                                objectName: "discoveryDetailTitle"
                                text: discoveryDetail.item ? discoveryDetail.item.title : ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: 24
                                font.bold: true
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                            Text {
                                objectName: "discoveryDetailSubtitle"
                                text: discoveryDetail.item ? discoveryDetail.item.subtitle : ""
                                visible: text.length > 0
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 17
                                wrapMode: Text.Wrap
                                Layout.fillWidth: true
                            }
                            Text {
                                objectName: "discoveryDetailKind"
                                text: discoveryDetail.item ? musicDiscoveryPanel.kindLabel(discoveryDetail.item.kind) : ""
                                visible: text.length > 0
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: 16
                                font.bold: true
                                Layout.fillWidth: true
                            }
                        }
                    }

                    Text {
                        text: discoveryDetail.item ? discoveryDetail.item.reason : ""
                        visible: text.length > 0
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.text
                        font.pixelSize: 18
                        wrapMode: Text.Wrap
                        Layout.fillWidth: true
                    }

                    DiscoveryChipStrip {
                        id: recommendationQualityStrip
                        objectName: "discoveryQualityStrip"
                        values: discoveryDetail.qualityChips
                        accessibleLabel: root.tr("music_discovery_quality_labels")
                        Layout.fillWidth: true
                        onActiveFocusChanged: discoveryDetail.revealFocusedControl(recommendationQualityStrip)
                    }

                    DiscoveryChipStrip {
                        id: recommendationSourceStrip
                        objectName: "discoverySourceStrip"
                        values: discoveryDetail.sourceChips
                        accessibleLabel: root.tr("music_discovery_source_labels")
                        Layout.fillWidth: true
                        onActiveFocusChanged: discoveryDetail.revealFocusedControl(recommendationSourceStrip)
                    }

                    GlassButton {
                        id: playRecommendationButton
                        objectName: "discoveryDetailPlay"
                        text: root.tr("play_now")
                        iconName: "play"
                        primary: true
                        visible: !!discoveryDetail.item && discoveryDetail.item.playable
                        enabled: !discoveryDetail.actionBusy
                        font.pixelSize: 18
                        Layout.fillWidth: true
                        Layout.preferredHeight: 52
                        onActiveFocusChanged: discoveryDetail.revealFocusedControl(playRecommendationButton)
                        onClicked: if (discoveryDetail.item)
                            djconnect.playMusicDiscoveryItem(discoveryDetail.item.payload, discoveryDetail.item._media_key || "")
                    }

                    Text {
                        objectName: "discoveryDetailError"
                        visible: text.length > 0
                        text: discoveryDetail.actionError
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.text
                        font.pixelSize: 17
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    GlassButton {
                        id: feedbackRecommendationButton
                        objectName: "discoveryDetailFeedback"
                        text: root.tr("feedback")
                        iconName: "thumbs_down"
                        cornerRadius: root.standardButtonRadius
                        visible: djconnect.musicDiscoveryFeedbackSupported
                        enabled: !discoveryDetail.actionBusy
                        font.pixelSize: 18
                        Layout.fillWidth: true
                        Layout.preferredHeight: 48
                        onActiveFocusChanged: discoveryDetail.revealFocusedControl(feedbackRecommendationButton)
                        onClicked: discoveryFeedbackMenu.open()

                        Menu {
                            id: discoveryFeedbackMenu
                            objectName: "discoveryFeedbackMenu"
                            margins: 8
                            onAboutToShow: {
                                const button = feedbackRecommendationButton
                                const bottom = button.mapToItem(root.contentItem, 0, button.height).y
                                y = bottom + implicitHeight + margins <= root.contentItem.height
                                    ? button.height : -implicitHeight
                            }
                            onOpened: currentIndex = 0
                            DiscoveryFeedbackOption {
                                objectName: "discoveryFeedbackFirstOption"
                                text: root.tr("music_discovery_not_for_me")
                                onTriggered: discoveryDetail.sendFeedback("not_for_me")
                            }
                            DiscoveryFeedbackOption {
                                objectName: "discoveryFeedbackMiddleOption"
                                text: root.tr("music_discovery_less_like_this")
                                onTriggered: discoveryDetail.sendFeedback("less_like_this")
                            }
                            DiscoveryFeedbackOption {
                                objectName: "discoveryFeedbackLastOption"
                                text: root.tr("music_discovery_hide_artist")
                                onTriggered: discoveryDetail.sendFeedback("hide_artist")
                            }
                        }
                    }
                }
            }

            function sendFeedback(value) {
                if (item && !actionBusy && djconnect.musicDiscoveryFeedbackSupported)
                    djconnect.sendMusicDiscoveryFeedback(item.payload, value, item._media_key || "")
            }
        }
    }

    NavigationPageLoader {
        id: musicDnaLoader
        objectName: "musicDnaLoader"
        visible: root.activeScreen === "musicdna"
        z: 17
        sourceComponent: MusicDnaPage {}
    }

    function musicDnaPercent(value) {
        const rounded = Math.round(value * 10) / 10
        return rounded.toLocaleString(Qt.locale(djconnect.language), "f", Number.isInteger(rounded) ? 0 : 1) + "%"
    }

    component MusicDnaMeter: ColumnLayout {
        id: meter
        required property real value
        property string label: ""
        property color tint: BrandTheme.colors.actionAccent
        spacing: 5
        RowLayout {
            Layout.fillWidth: true
            Text {
                text: meter.label
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 16
                Layout.fillWidth: true
                wrapMode: Text.Wrap
            }
            Text {
                text: root.musicDnaPercent(meter.value)
                color: BrandTheme.colors.text; font.bold: true; font.pixelSize: 17
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 7; radius: 4
            color: "#30FFFFFF"
            Rectangle {
                objectName: "musicDnaMeterFill"
                width: parent.width * meter.value / 100
                height: parent.height
                radius: 4
                color: meter.tint
            }
        }
    }

    component MusicDnaRow: RowLayout {
        id: dnaRow
        required property var entry
        property bool trackArtwork: false
        property Item artworkViewport: null
        readonly property string title: entry.labelKey ? root.tr(entry.labelKey) : entry.title || ""
        readonly property string value: entry.valueKey ? root.tr(entry.valueKey)
            : entry.value || (typeof entry.count === "number"
                ? root.tr("music_dna_card_plays").replace("%1", entry.count) : "")
        readonly property bool percentage: typeof entry.percent === "number"
        readonly property string moodZone: (entry.labelKey || "").startsWith("mood_")
            ? MoodTheme.key(entry.labelKey.slice(5)) : "default"
        Layout.fillWidth: true
        spacing: 10
        Text {
            visible: typeof dnaRow.entry.rank === "number"
            text: visible ? dnaRow.entry.rank + "." : ""
            color: BrandTheme.colors.actionAccent
            font.pixelSize: 16; font.bold: true
            Layout.preferredWidth: 20
            Layout.alignment: Qt.AlignTop
        }
        DiscoveryArtwork {
            objectName: "musicDnaTrackArtwork"
            visible: dnaRow.trackArtwork || !!dnaRow.entry.imageUrl
            recommendation: dnaRow.entry
            roundTrackTile: dnaRow.trackArtwork
            verticalViewport: dnaRow.trackArtwork ? dnaRow.artworkViewport : null
            displayIcon: "music"
            padding: 0; radius: 12
            Layout.preferredWidth: 52; Layout.preferredHeight: 52
        }
        MusicDnaMeter {
            visible: dnaRow.percentage
            Layout.fillWidth: true
            value: dnaRow.percentage ? dnaRow.entry.percent : 0
            label: dnaRow.title
            tint: dnaRow.moodZone === "default" ? BrandTheme.colors.actionAccent
                : MoodTheme.moodColor(dnaRow.moodZone, "gradientStart")
        }
        ColumnLayout {
            visible: !dnaRow.percentage
            Layout.fillWidth: true
            spacing: 3
            Text {
                visible: text.length > 0
                text: dnaRow.title || dnaRow.value
                textFormat: Text.PlainText
                color: BrandTheme.colors.text; font.pixelSize: 17; font.bold: true
                Layout.fillWidth: true; wrapMode: Text.Wrap
            }
            Text {
                visible: text.length > 0
                text: dnaRow.entry.subtitleKey ? root.tr(dnaRow.entry.subtitleKey)
                    : dnaRow.entry.labelKey ? dnaRow.entry.title || dnaRow.value : dnaRow.entry.subtitle || ""
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted; font.pixelSize: 15
                Layout.fillWidth: true; wrapMode: Text.Wrap
            }
        }
        Text {
            visible: !dnaRow.percentage && !dnaRow.entry.labelKey && !!dnaRow.title && !!dnaRow.value
            text: dnaRow.value
            textFormat: Text.PlainText
            color: BrandTheme.colors.muted; font.pixelSize: 15
        }
    }

    component ProfileReadOnOpen: QtObject {
        required property bool surfaceVisible
        required property bool busy
        required property bool loaded
        signal requested()

        readonly property bool profileViewActive: surfaceVisible && root.active && !root.screenBlanked
            && !root.splashVisible && djconnect.paired && !djconnect.demoMode && !djconnect.versionMismatchVisible
        readonly property bool canLoadProfile: profileViewActive && !busy
        readonly property int profileRevision: djconnect.musicDnaContextRevision
        property int requestedProfileRevision: -1
        onProfileViewActiveChanged: if (!profileViewActive) requestedProfileRevision = -1
        onCanLoadProfileChanged: if (canLoadProfile) Qt.callLater(loadProfileIfCurrent)
        onProfileRevisionChanged: Qt.callLater(loadProfileIfCurrent)
        Component.onCompleted: Qt.callLater(loadProfileIfCurrent)

        function loadProfileIfCurrent() {
            if (!canLoadProfile || requestedProfileRevision === profileRevision) return
            const alreadyLoaded = requestedProfileRevision >= 0 && loaded
            requestedProfileRevision = profileRevision
            if (!alreadyLoaded) requested()
        }
    }

    component MusicDnaPage: Rectangle {
        id: musicDnaPanel
        objectName: "musicDnaPanel"
        color: "transparent"
        readonly property bool hasProfileState: djconnect.musicDnaLoaded
            && (djconnect.musicDnaError.length === 0 || djconnect.musicDnaNeedsRecovery)
        readonly property bool showProfile: hasProfileState && djconnect.musicDnaEnabled
        readonly property bool hasProfileContent: djconnect.musicDnaSections.length > 0
            || djconnect.musicDnaSummary.length > 0
        readonly property bool canOfferOptIn: visible && root.activeScreen === "musicdna"
            && root.active && !root.screenBlanked && !root.splashVisible
            && (djconnect.demoMode || (djconnect.paired && !djconnect.versionMismatchVisible))
            && djconnect.musicDnaLoaded && djconnect.musicDnaConsentKnown
            && !djconnect.musicDnaBusy && !djconnect.musicDiscoveryBusy && !djconnect.musicDnaError
        onCanOfferOptInChanged: if (canOfferOptIn) Qt.callLater(root.offerMusicDnaOptIn, "musicdna")
        Component.onCompleted: if (canOfferOptIn) Qt.callLater(root.offerMusicDnaOptIn, "musicdna")

        function refreshProfile() {
            musicDnaRecovery.attempt = 0
            djconnect.refreshMusicDna()
        }

        ProfileReadOnOpen {
            id: musicDnaProfileRead
            surfaceVisible: musicDnaPanel.visible
            busy: djconnect.musicDnaBusy
            loaded: djconnect.musicDnaLoaded
            onRequested: if (!djconnect.musicDnaNeedsRecovery) djconnect.loadMusicDna()
            onProfileRevisionChanged: musicDnaRecovery.attempt = 0
            onProfileViewActiveChanged: if (!profileViewActive) musicDnaRecovery.attempt = 0
        }

        Timer {
            id: musicDnaRecovery
            objectName: "musicDnaRecoveryTimer"
            readonly property var retryDelays: [1000, 3000, 8000, 30000]
            readonly property bool recoveryNeeded: djconnect.musicDnaNeedsRecovery
            property int attempt: 0
            onRecoveryNeededChanged: if (!recoveryNeeded) attempt = 0
            interval: retryDelays[attempt]
            running: musicDnaProfileRead.canLoadProfile && recoveryNeeded
            repeat: true
            onTriggered: {
                if (!musicDnaProfileRead.canLoadProfile || !recoveryNeeded) return
                attempt = Math.min(attempt + 1, retryDelays.length - 1)
                djconnect.loadMusicDna()
            }
        }

        ModalBlocker {}

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: root.detailSideInset + 24
            anchors.topMargin: 22
            anchors.rightMargin: anchors.leftMargin
            anchors.bottomMargin: root.navigationBottomInset + 20
            spacing: 14

            AppPageToolbar {
                title: root.playbackScreenTitle("music_dna")
                leading: [ GlassButton { iconName: "back"; tertiary: true; implicitWidth: 52; Accessible.name: root.tr("more"); onClicked: root.activeScreen = "more" } ]
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")
                Layout.fillWidth: true

                RefreshIconButton {
                    id: musicDnaRefreshButton
                    objectName: "musicDnaRefreshButton"
                    text: root.tr("refresh_music_dna")
                    loading: djconnect.musicDnaBusy
                    enabled: !loading && (djconnect.demoMode || (djconnect.paired && !djconnect.versionMismatchVisible))
                    onClicked: musicDnaPanel.refreshProfile()
                }
            }

            GlassCard {
                objectName: "musicDnaErrorCard"
                visible: !djconnect.musicDnaNeedsRecovery && !djconnect.musicDnaBusy
                    && (djconnect.musicDnaError.length > 0 || !djconnect.musicDnaLoaded)
                Layout.fillWidth: true
                Text {
                    objectName: "musicDnaUnavailableText"
                    text: djconnect.musicDnaError || root.tr("music_dna_profile_unavailable")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.text
                    font.pixelSize: 22
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "musicDnaReloadProfile"
                    text: root.tr("music_dna_reload_profile")
                    iconName: "refresh"
                    enabled: musicDnaRefreshButton.enabled
                    Layout.alignment: Qt.AlignLeft
                    onClicked: musicDnaPanel.refreshProfile()
                }
            }

            GlassCard {
                objectName: "musicDnaLoadingCard"
                visible: !djconnect.musicDnaLoaded && (djconnect.musicDnaBusy || djconnect.musicDnaNeedsRecovery)
                Layout.fillWidth: true
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    BrandBusyIndicator {
                        running: visible
                        Layout.preferredWidth: 36
                        Layout.preferredHeight: 36
                        Accessible.ignored: true
                    }
                    Text {
                        objectName: "musicDnaLoadingText"
                        text: root.tr("music_dna_loading_profile")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.text
                        font.pixelSize: 20
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }

            IntroductionCard {
                objectName: "musicDnaOptInHero"
                compact: root.width < 900
                iconName: "lock"
                title: root.tr("music_dna_disabled")
                message: root.tr("music_dna_opt_in")
                visible: !djconnect.musicDnaEnabled && musicDnaPanel.hasProfileState

                GlassButton {
                    objectName: "musicDnaEnableFromPage"
                    text: root.tr("music_dna_enable")
                    iconName: "sparkles"
                    wrapText: true
                    primary: true
                    enabled: !djconnect.musicDnaBusy
                    font.pixelSize: 22
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: root.openMusicDnaPrompt(false)
                }
            }

            PageScrollView {
                id: musicDnaScroll
                bottomOverlay: parent.anchors.bottomMargin
                objectName: "musicDnaScroll"
                visible: musicDnaPanel.showProfile
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                contentWidth: availableWidth
                TapHandler {
                    onPressedChanged: if (pressed) root.recordActivity()
                }
                Connections {
                    target: musicDnaScroll.insetBounds.viewport
                    function onDraggingChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                }

                PullToRefresh {
                    objectName: "musicDnaPullToRefresh"
                    flickable: musicDnaScroll.contentItem
                    canRefresh: musicDnaScroll.visible && root.active && !root.screenBlanked
                        && musicDnaRefreshButton.enabled
                        && musicDnaPanel.hasProfileContent
                    onRefreshRequested: musicDnaPanel.refreshProfile()
                }

                GridLayout {
                    id: musicDnaGrid
                    width: Math.max(0, musicDnaScroll.availableWidth)
                    columns: Math.max(1, Math.floor((width + columnSpacing) / (310 + columnSpacing)))
                    columnSpacing: 14
                    rowSpacing: 14

                    MusicDnaProfileHero {
                        objectName: "musicDnaActiveHero"
                        Layout.columnSpan: musicDnaGrid.columns
                        Layout.fillWidth: true
                        compact: root.width < 900
                        mood: root.appearanceMood
                        description: root.tr("music_dna_hero_description")
                        animate: musicDnaScroll.visible && root.active && GlassStyle.awake && !GlassStyle.reduceMotion
                            && y + illustrationBottom > musicDnaScroll.contentItem.contentY
                    }

                    GlassCard {
                        objectName: "musicDnaNoProfile"
                        visible: !musicDnaPanel.hasProfileContent
                        Layout.columnSpan: musicDnaGrid.columns
                        Layout.fillWidth: true
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            FeatureIcon {
                                iconName: "waveform"
                                Layout.preferredWidth: 24
                                Layout.preferredHeight: 24
                                Accessible.ignored: true
                            }
                            Text {
                                objectName: "musicDnaNoProfileHeading"
                                text: root.tr("music_dna_no_profile_yet")
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: 22
                                font.bold: true
                                wrapMode: Text.WordWrap
                                Accessible.role: Accessible.Heading
                                Layout.fillWidth: true
                            }
                        }
                        Text {
                            objectName: "musicDnaNoProfileDetail"
                            text: root.tr("music_dna_building_profile")
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.muted
                            font.pixelSize: 18
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            FeatureIcon {
                                iconName: "history"
                                Layout.preferredWidth: 20
                                Layout.preferredHeight: 20
                                Layout.alignment: Qt.AlignTop
                                Accessible.ignored: true
                            }
                            Text {
                                objectName: "musicDnaNoProfileSignals"
                                text: root.tr("music_dna_profile_signals_hint")
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 16
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                            }
                        }
                    }

                    Repeater {
                        model: {
                            const sections = djconnect.musicDnaSections
                            const summary = djconnect.musicDnaSummary
                            if (!summary || sections.some(section => section.key === "music_dna_card_summary"))
                                return sections
                            return [{key: "music_dna_card_summary", icon: "waveform", value: summary}].concat(sections)
                        }

                        GlassCard {
                            id: dnaCard
                            required property var modelData
                            readonly property bool showsTrackArtwork: [
                                "music_dna_card_recent_tracks", "music_dna_card_recent_favorites", "music_dna_card_top_tracks"
                            ].includes(modelData.key)
                            objectName: modelData.key
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.alignment: Qt.AlignTop
                            padding: 18
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                FeatureIcon {
                                    iconName: dnaCard.modelData.icon
                                    iconColor: BrandTheme.colors.actionAccent
                                    Layout.preferredWidth: 22; Layout.preferredHeight: 22
                                }
                                Text {
                                    text: root.tr(dnaCard.modelData.key)
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 18; font.bold: true
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                }
                            }
                            Text {
                                visible: text.length > 0
                                text: dnaCard.modelData.valueKey ? root.tr(dnaCard.modelData.valueKey)
                                    : dnaCard.modelData.value || ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: 23; font.bold: true
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                            }
                            RowLayout {
                                visible: typeof dnaCard.modelData.metric === "number"
                                Layout.fillWidth: true
                                spacing: 14
                                Item {
                                    Layout.preferredWidth: 92
                                    Layout.preferredHeight: 92
                                    Canvas {
                                        id: energyRing
                                        anchors.fill: parent
                                        readonly property real fraction: (dnaCard.modelData.metric || 0) / 100
                                        readonly property color accent: BrandTheme.colors.actionAccent
                                        onFractionChanged: requestPaint()
                                        onAccentChanged: requestPaint()
                                        onPaint: {
                                            const context = getContext("2d")
                                            context.clearRect(0, 0, width, height)
                                            context.lineWidth = 9
                                            context.lineCap = "round"
                                            context.strokeStyle = "#30FFFFFF"
                                            context.beginPath()
                                            context.arc(width / 2, height / 2, width / 2 - 7, 0, 2 * Math.PI)
                                            context.stroke()
                                            if (fraction <= 0) return
                                            context.strokeStyle = accent
                                            context.beginPath()
                                            context.arc(width / 2, height / 2, width / 2 - 7,
                                                        -Math.PI / 2, (fraction * 2 - 0.5) * Math.PI)
                                            context.stroke()
                                        }
                                    }
                                    Text {
                                        anchors.centerIn: parent
                                        text: (dnaCard.modelData.metric || 0) + "%"
                                        color: BrandTheme.colors.text
                                        font.pixelSize: 23; font.bold: true
                                    }
                                }
                                Text {
                                    visible: typeof dnaCard.modelData.count === "number"
                                    text: visible ? root.tr(dnaCard.modelData.key === "music_dna_card_energy"
                                        ? "music_dna_card_analyses" : "music_dna_card_signals").replace("%1", dnaCard.modelData.count) : ""
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 17
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                }
                            }
                            Text {
                                visible: typeof dnaCard.modelData.average === "number"
                                text: visible ? root.tr("music_dna_card_average").replace("%1", dnaCard.modelData.average) : ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 17
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                            }
                            Repeater {
                                model: dnaCard.modelData.rows || []
                                MusicDnaRow {
                                    required property var modelData
                                    entry: modelData
                                    trackArtwork: dnaCard.showsTrackArtwork || !!modelData.trackArtwork
                                    artworkViewport: musicDnaScroll.contentItem
                                }
                            }
                            Repeater {
                                model: dnaCard.modelData.groups || []
                                ColumnLayout {
                                    id: dnaGroup
                                    required property var modelData
                                    readonly property bool weekdays: modelData.key === "music_dna_card_weekdays"
                                    readonly property bool tiles: weekdays || modelData.key === "music_dna_card_genres"
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        visible: dnaGroup.modelData.key !== "music_dna_card_"
                                        text: visible ? root.tr(dnaGroup.modelData.key) : ""
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 17; font.bold: true
                                        Layout.fillWidth: true
                                        wrapMode: Text.Wrap
                                    }
                                    ListView {
                                        id: dnaArtistShelf
                                        visible: dnaGroup.modelData.shelf && dnaGroup.modelData.rows.length > 0
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 118
                                        orientation: ListView.Horizontal
                                        clip: true; spacing: 12
                                        model: visible ? dnaGroup.modelData.rows : []
                                        boundsBehavior: Flickable.StopAtBounds
                                        ScrollBar.horizontal: ScrollBar {}
                                        delegate: ColumnLayout {
                                            id: artistTile
                                            required property var modelData
                                            width: 96
                                            DiscoveryArtwork {
                                                objectName: dnaCard.modelData.key === "music_dna_card_favorite_artists"
                                                    ? "musicDnaFavoriteArtistArtwork" : "musicDnaPeriodArtistArtwork"
                                                recommendation: artistTile.modelData
                                                roundArtistCover: ["music_dna_card_favorite_artists", "music_dna_card_top_artists"]
                                                    .includes(dnaCard.modelData.key)
                                                horizontalViewport: roundArtistCover ? dnaArtistShelf : null
                                                verticalViewport: roundArtistCover ? musicDnaScroll.contentItem : null
                                                displayIcon: "session_persona"
                                                padding: 0
                                                radius: 34
                                                Layout.alignment: Qt.AlignHCenter
                                                Layout.preferredWidth: 68; Layout.preferredHeight: 68
                                            }
                                            Text {
                                                text: artistTile.modelData.title
                                                textFormat: Text.PlainText
                                                color: BrandTheme.colors.text
                                                font.pixelSize: 15; font.bold: true
                                                horizontalAlignment: Text.AlignHCenter
                                                elide: Text.ElideRight; Layout.fillWidth: true
                                            }
                                        }
                                    }
                                    Text {
                                        objectName: "musicDnaArtistPeriodEmpty"
                                        visible: dnaGroup.modelData.shelf && dnaGroup.modelData.rows.length === 0
                                        text: visible ? root.tr("music_dna_not_enough_signals") : ""
                                        textFormat: Text.PlainText
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 16
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                    }
                                    GridLayout {
                                        objectName: dnaGroup.weekdays ? "musicDnaWeekdayGrid"
                                            : dnaGroup.tiles ? "musicDnaGenreGrid" : ""
                                        visible: dnaGroup.tiles
                                        Layout.fillWidth: true
                                        columns: Math.max(1, Math.floor((width + columnSpacing) / (118 + columnSpacing)))
                                        columnSpacing: 8
                                        rowSpacing: 8
                                        Repeater {
                                            model: dnaGroup.tiles ? dnaGroup.modelData.rows : []
                                            Rectangle {
                                                objectName: dnaGroup.weekdays ? "musicDnaWeekdayTile" : "musicDnaGenreTile"
                                                required property var modelData
                                                radius: 7
                                                color: BrandTheme.alpha(BrandTheme.colors.text, "14")
                                                implicitHeight: tileLabels.implicitHeight + 16
                                                Layout.alignment: Qt.AlignTop
                                                Layout.fillWidth: true
                                                Layout.preferredWidth: 1
                                                ColumnLayout {
                                                    id: tileLabels
                                                    anchors.fill: parent
                                                    anchors.leftMargin: 10
                                                    anchors.rightMargin: 10
                                                    anchors.topMargin: 8
                                                    anchors.bottomMargin: 8
                                                    spacing: 2
                                                    Text {
                                                        text: modelData.labelKey ? root.tr(modelData.labelKey) : modelData.title
                                                        textFormat: Text.PlainText
                                                        color: BrandTheme.colors.text
                                                        font.pixelSize: 16
                                                        font.bold: true
                                                        Layout.fillWidth: true
                                                        wrapMode: Text.Wrap
                                                    }
                                                    Text {
                                                        visible: text.length > 0
                                                        text: typeof modelData.percent === "number" ? root.musicDnaPercent(modelData.percent)
                                                            : modelData.value || (typeof modelData.count === "number"
                                                                ? root.tr("music_dna_card_plays").replace("%1", modelData.count) : "")
                                                        textFormat: Text.PlainText
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 15
                                                        Layout.fillWidth: true
                                                    }
                                                }
                                            }
                                        }
                                    }
                                    Repeater {
                                        model: dnaGroup.modelData.shelf || dnaGroup.tiles ? [] : dnaGroup.modelData.rows
                                        MusicDnaRow {
                                            required property var modelData
                                            entry: modelData
                                            trackArtwork: dnaCard.showsTrackArtwork
                                            artworkViewport: musicDnaScroll.contentItem
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Text {
                        objectName: "musicDnaUpdatedFooter"
                        readonly property string updatedTime: {
                            root.trVersion
                            return djconnect.djSession.formatTimestamp(djconnect.musicDnaUpdatedAt, true)
                        }
                        visible: updatedTime.length > 0
                        text: root.tr("music_dna_updated_at").replace("%1", updatedTime)
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        horizontalAlignment: Text.AlignHCenter
                        font.pixelSize: 15
                        wrapMode: Text.WordWrap
                        Layout.columnSpan: musicDnaGrid.columns
                        Layout.fillWidth: true
                        Layout.bottomMargin: 8
                    }
                }
            }
            Item {
                visible: !musicDnaPanel.showProfile
                Layout.fillWidth: true; Layout.fillHeight: true
            }
        }
    }

    NavigationPageLoader {
        id: askDjLoader
        objectName: "askDjLoader"
        visible: root.activeScreen === "askdj"
        z: 17
        sourceComponent: Component { AskDjPage {} }
        onLoaded: {
            item.consumeSavedContext()
            item.restoreDraftAnswerContext()
        }
    }

    component AskDjPage: Rectangle {
        id: askDjPanel
        objectName: "askDjPanel"
        color: "transparent"
        property bool chatKeyboardOpen: false
        property bool helpOpen: false
        property int draftEditRevision: 0
        property string feedbackMessageId: ""
        readonly property var deleteOwner: djconnect.djSession
        readonly property var contentDeletion: deleteOwner.screenState.content_delete || ({})
        readonly property bool messageDeletionVisible: visible && historyForeground && !historyOffline
            && !root.aboutOpen && !djconnect.logsVisible
        property var revealedFlowAction: null
        onMessageDeletionVisibleChanged: {
            deleteOwner.setAskDjContentDeleteVisible(messageDeletionVisible)
            if (!messageDeletionVisible) askDjContentDeletePanel.close()
        }
        onContentDeletionChanged: {
            if (askDjContentDeletePanel.opened && (!contentDeletion.status
                    || (!contentDeletion.available && !contentDeletion.status_available)))
                askDjContentDeletePanel.close()
        }
        Component.onDestruction: deleteOwner.setAskDjContentDeleteVisible(false)
        ContentDeletePanel {
            id: askDjContentDeletePanel
            objectName: "askDjContentDeletePanel"
            owner: askDjPanel.deleteOwner
            translate: root.tr
            deletion: askDjPanel.contentDeletion
            compact: root.width < 900
        }
        readonly property var feedbackAnswer: feedbackMessageId && !historyOffline ? djconnect.askDjMessages.find(message =>
            message.id === feedbackMessageId && message.role === "assistant" && message.text) : null
        onFeedbackAnswerChanged: if (!feedbackAnswer) Qt.callLater(function() {
            if (!askDjPanel.feedbackAnswer && feedbackLoader.popupVisible) feedbackLoader.item.close()
        })
        readonly property int profileContextRevision: djconnect.musicDnaContextRevision
        onProfileContextRevisionChanged: {
            historyRecoveryPending = false
            clearQuestionUi(false)
        }
        readonly property bool historyOffline: !djconnect.demoMode
            && (!djconnect.paired || !djconnect.backendAvailable || djconnect.versionMismatchVisible)
        readonly property bool waitingForHistoryConnection: visible && djconnect.paired && !djconnect.demoMode
            && !djconnect.versionMismatchVisible && !djconnect.backendAvailable
        property bool historyRecoveryPending: false
        onWaitingForHistoryConnectionChanged: if (waitingForHistoryConnection) historyRecoveryPending = true
        readonly property bool historyForeground: root.active && !root.screenBlanked
        onHistoryForegroundChanged: {
            if (historyForeground) return
            pendingStructuredAction = null
            answerContext = null
            feedbackMessageId = ""
            closeHelp()
            if (!visible || !djconnect.paired || djconnect.demoMode) return
            historyRecoveryPending = true
            djconnect.cancelAskDjHistoryOpen()
        }
        readonly property bool structuredActionsReady: !historyOffline && !djconnect.demoMode && !djconnect.askDjHistoryDenied
            && !djconnect.askDjBusy && root.active && !root.screenBlanked
        readonly property bool questionActionsReady: !historyOffline && !djconnect.askDjBusy && !djconnect.askDjHistoryDenied
            && !djconnect.askDjDestinationLoading && !djconnect.askDjDestinationUnavailable

        Timer {
            // Wait for any interrupted read to finish before reloading the history and its session destination.
            running: askDjPanel.historyRecoveryPending && askDjPanel.visible && askDjPanel.historyForeground
                && !askDjPanel.historyOffline && !djconnect.demoMode
                && !djconnect.askDjBusy && !djconnect.askDjDestinationLoading
            interval: 1
            onTriggered: {
                askDjPanel.historyRecoveryPending = false
                djconnect.loadAskDjHistory()
            }
        }

        Loader {
            id: feedbackLoader
            objectName: "askDjFeedbackLoader"
            property bool requested: false
            readonly property bool popupVisible: !!item && item.visible
            active: !root.lowMemoryProfile || requested
            sourceComponent: AskDjFeedbackPopup {
                parent: askDjPanel
                objectName: "askDjFeedbackPopup"
                width: Math.min(askDjPanel.width - 40, 620)
                backend: djconnect
                translate: root.tr
                answer: askDjPanel.feedbackAnswer ? askDjPanel.feedbackAnswer.text : ""
                onClosed: {
                    askDjPanel.feedbackMessageId = ""
                    Qt.callLater(() => {
                        if (!feedbackLoader.popupVisible) feedbackLoader.requested = false
                    })
                }
                onActivity: root.recordActivity()
                onCopyRequested: (note, editedAnswer) =>
                    djconnect.copyAskDjFeedbackAnswer(askDjPanel.feedbackMessageId, note, editedAnswer)
                onIssueRequested: {
                    if (!djconnect.openFeedbackIssue("ask_dj"))
                        djconnect.showToastForContext(root.tr("feedback_unavailable"), "connectivity")
                }
            }
        }

        function useMessageAsDraft(messageText) {
            const draft = (messageText || "").trim()
            if (!draft || historyOffline || !visible || !askDjChatInput.enabled) return
            closeHelp()
            if (searchOpen) closeSearch(false)
            askDjChatInput.text = draft
            askDjChatInput.forceActiveFocus()
            askDjChatInput.cursorPosition = askDjChatInput.text.length
            chatKeyboardOpen = true
        }

        function openMessageFeedback(messageId) {
            if (!visible || !historyForeground || historyOffline || djconnect.askDjHistoryDenied) return
            chatKeyboardOpen = false
            feedbackMessageId = messageId
            if (!feedbackAnswer) return
            feedbackLoader.requested = true
            if (feedbackLoader.item) feedbackLoader.item.open()
        }

        function clearChatDraft() {
            root.askDjDraft = ""
            chatKeyboardOpen = false
            askDjChatInput.clear()
            askDjChatInput.focus = false
        }

        function restoreUnsentDraft(text) {
            if (askDjChatInput.text && askDjChatInput.text !== text) return
            askDjChatInput.text = text
            askDjChatInput.cursorPosition = text.length
            restoreDraftAnswerContext()
        }

        function rememberDraftAnswerContext(text) {
            if (visible && root.active && !root.screenBlanked && answerContext && text.trim())
                root.askDjDraftAnswerContext = {text: text, context: answerContext}
        }

        function restoreDraftAnswerContext() {
            const draft = root.askDjDraftAnswerContext
            if (!visible || !draft || askDjChatInput.text !== draft.text || answerContext) return
            answerContext = draft.context
        }

        function sendQuestion() {
            const question = askDjChatInput.text.trim()
            if (!askDjSend.enabled) return
            restoreDraftAnswerContext()
            const accepted = answerContext
                ? (answerContext.saved
                    ? djconnect.sendAskDjSavedQuestion(question, answerContext.reference.session_id, answerContext.reference.entry_id)
                    : djconnect.sendAskDjQuestion(question, answerContext.messageId,
                        answerContext.reference.session_id, answerContext.reference.entry_id))
                : djconnect.sendAskDjQuestion(question)
            if (accepted) {
                if (djconnect.askDjBusy) {
                    root.askDjPendingQuestion = question
                    root.askDjPendingAnswerContext = answerContext
                }
                answerContext = null
                clearChatDraft()
                Qt.callLater(scrollToTop)
            }
        }

        function selectAnswerContext(messageId, reference) {
            const fresh = djconnect.askDjContextEntry(messageId)
            if (fresh.session_id !== reference.session_id || fresh.entry_id !== reference.entry_id) return
            root.askDjDraftAnswerContext = null
            answerContext = {messageId: messageId, reference: fresh}
            closeSearch(false)
            closeHelp()
            askDjChatInput.forceActiveFocus()
        }

        function consumeSavedContext() {
            const reference = root.pendingAskDjSavedContext
            if (!reference || !visible) return
            root.pendingAskDjSavedContext = null
            if (!djconnect.canAskAboutSavedEntry(reference.session_id, reference.entry_id)) return
            root.askDjDraftAnswerContext = null
            answerContext = {saved: true, reference: reference}
            closeSearch(false)
            closeHelp()
            askDjChatInput.forceActiveFocus()
        }

        function clearQuestionUi(clearDraft) {
            root.askDjClearConfirmOpen = false
            pendingStructuredAction = null
            feedbackMessageId = ""
            answerContext = null
            readingAnchor = null
            closeHelp()
            if (clearDraft) clearChatDraft()
            else chatKeyboardOpen = false
        }

        function closeHelp() {
            if (!helpOpen) return
            helpOpen = false
            djconnect.closeAskDjHelp()
        }

        Connections {
            target: djconnect
            function onProfileChanged() { askDjPanel.clearQuestionUi(true) }
            function onPairedChanged() { askDjPanel.clearQuestionUi(true) }
            function onDemoModeChanged() { askDjPanel.clearQuestionUi(true) }
            function onAskDjChanged() {
                askDjPanel.updateMessages()
                askDjPanel.answerContextRevision += 1
            }
            function onAskDjFavoriteConfirmed(payload, statusKey) {
                const pending = askDjPanel.pendingStructuredAction
                if (!askDjPanel.visible || !root.active || root.screenBlanked || !djconnect.askDjBusy
                        || !pending || pending.payload !== payload || !askDjPanel.hasStructuredAction(pending)) return
                root.askDjCompletedFavorites = root.askDjCompletedFavorites.concat(Object.assign({status: statusKey}, pending))
                djconnect.showToastForContext(root.tr(statusKey), "askdj")
            }
            function onAskDjHelpSelected(text, placeholder, revision) {
                if (!askDjPanel.helpOpen || revision !== askDjPanel.draftEditRevision
                        || askDjChatInput.text !== "" || !askDjChatInput.enabled) return
                askDjPanel.closeHelp()
                askDjChatInput.text = text
                if (!placeholder) {
                    askDjPanel.sendQuestion()
                    return
                }
                const start = text.indexOf(placeholder)
                askDjPanel.chatKeyboardOpen = true
                askDjChatInput.forceActiveFocus()
                askDjChatInput.select(start, start + placeholder.length)
            }
            function onAskDjSuggestionSelected(text, revision) {
                if (!askDjPanel.helpOpen || revision !== askDjPanel.draftEditRevision
                        || askDjChatInput.text !== "" || !askDjChatInput.enabled) return
                askDjPanel.closeHelp()
                askDjChatInput.text = text
                askDjChatInput.forceActiveFocus()
                askDjChatInput.cursorPosition = text.length
            }
        }
        Connections {
            target: djconnect.djSession
            function onChanged() { askDjPanel.answerContextRevision += 1 }
        }

        property bool searchOpen: false
        property bool searchKeyboardOpen: false
        property bool returnFocusToChat: false
        property int selectedMatch: -1
        property string selectedMessageId: ""
        property var displayedMessages: []
        property var pendingStructuredAction: null
        property var answerContext: null
        onAnswerContextChanged: if (askDjChatInput) rememberDraftAnswerContext(askDjChatInput.text)
        property int answerContextRevision: 0
        property var readingAnchor: null
        readonly property string searchQuery: searchOpen ? askDjSearchInput.text.trim() : ""
        function localizedMessageText(message) {
            const key = message.noticeKey || message.trackInsightSummaryKey
            return key ? root.tr(key) : ""
        }
        function displayedMessageText(message) {
            return localizedMessageText(message) || (message.displayText ?? message.text ?? "")
        }
        function plainMessageText(message) {
            return localizedMessageText(message) || message.text || ""
        }
        readonly property bool hasSavedMessages: displayedMessages.some(message => !message.privateCatalogue)
        property real messageClock: Date.now()
        Timer {
            interval: 60000
            running: askDjPanel.visible && root.active && !root.screenBlanked
            repeat: true
            triggeredOnStart: true
            onTriggered: askDjPanel.messageClock = Date.now()
        }
        Component.onCompleted: {
            deleteOwner.setAskDjContentDeleteVisible(messageDeletionVisible)
            updateMessages()
            if (visible && root.askDjHistoryReturnReading) historyReturnRestore.restart()
        }
        Timer {
            id: historyReturnRestore
            interval: 75
            onTriggered: askDjPanel.restoreHistoryReturnReading()
        }
        readonly property var searchableMessages: {
            if (!searchOpen) return []
            const results = []
            for (let row = 0; row < displayedMessages.length; row++) {
                const message = displayedMessages[row]
                if (!message.privateCatalogue) {
                    results.push({row: row, messageId: message.id || "", text: searchText(plainMessageText(message))})
                }
            }
            return results
        }
        readonly property var matches: {
            const query = searchText(searchQuery)
            return query ? searchableMessages.filter(message => message.text.includes(query)) : []
        }
        readonly property int selectedRow: matches[selectedMatch] ? matches[selectedMatch].row : -1

        PageFindShortcut {
            pageReady: askDjPanel.visible && askDjSearchToggle.enabled && !root.askDjClearConfirmOpen
            onActivated: askDjPanel.openSearch(false)
        }

        onVisibleChanged: {
            if (visible) {
                if (root.pendingAskDjSavedContext) Qt.callLater(consumeSavedContext)
                if (root.askDjDraftAnswerContext) Qt.callLater(restoreDraftAnswerContext)
                if (root.askDjHistoryReturnReading) historyReturnRestore.restart()
            } else {
                historyRecoveryPending = false
                historyReturnRestore.stop()
                djconnect.cancelAskDjHistoryOpen()
                closeSearch()
                clearQuestionUi(false)
            }
        }
        onMatchesChanged: {
            if (!searchOpen)
                return
            const previous = selectedMessageId
                ? matches.findIndex(match => match.messageId === selectedMessageId) : -1
            selectMatch(previous >= 0 ? previous : Math.max(0, Math.min(selectedMatch, matches.length - 1)))
            Qt.callLater(centerSelectedMatch)
        }

        function scrollToTop() {
            readingAnchor = null
            searchKeyboardOpen = false
            askDjScroll.insetBounds.rewind()
        }

        function currentReadingAnchor() {
            const view = askDjMessagesView
            // The top of the viewport can fall in the spacing between message rows.
            let index = view.indexAt(view.width / 2, view.contentY)
            if (index < 0) index = view.indexAt(view.width / 2, view.contentY + view.spacing + 1)
            const row = view.itemAtIndex(index)
            const message = displayedMessages[index]
            return row && message && message.id ? {id: message.id, offset: view.contentY - row.y} : null
        }

        function restoreHistoryReturnReading() {
            if (!visible || !root.askDjHistoryReturnReading) return
            readingAnchor = root.askDjHistoryReturnReading
            root.askDjHistoryReturnReading = null
            restoreReadingAnchor()
        }

        function updateMessages() {
            const view = askDjMessagesView
            if (visible && !searchOpen && !readingAnchor && !view.atYBeginning && !view.moving)
                readingAnchor = currentReadingAnchor()
            displayedMessages = djconnect.askDjMessages
            const pending = pendingStructuredAction
            if (pending && (!djconnect.askDjBusy || !hasStructuredAction(pending))) pendingStructuredAction = null
            if (readingAnchor) Qt.callLater(restoreReadingAnchor)
        }

        function structuredActionMatches(pending, message, actionIndex, action, itemIndex) {
            return message && root.matchesAskDjActionRow(pending, message, actionIndex, action)
                && pending.itemIndex === itemIndex
                && (action.isMedia || (action.isOutput && !action.outputActive)
                    || (action.isFavorite && !action.favoriteActive) || !!action.followupText)
        }

        function hasStructuredAction(pending) {
            return displayedMessages.some(message => {
                const items = message.items || []
                const item = items[pending.itemIndex]
                const hasTarget = pending.itemIndex >= 0 ? item && item.playbackActionIndex === pending.actionIndex
                    : !items.some(candidate => candidate.playbackActionIndex === pending.actionIndex)
                return hasTarget && structuredActionMatches(pending, message,
                    pending.actionIndex, (message.actions || [])[pending.actionIndex], pending.itemIndex)
            })
        }

        function contextOnlyFollowup(action) {
            if (!action || !action.isFollowup) return false
            const label = String(action.followupLabel || "").trim().toLowerCase()
            return !label || label === root.tr("ask_dj_tell_more").trim().toLowerCase()
                || label === "vertel meer" || label === "tell me more"
        }

        function sendTrackedAction(message, actionIndex, payload, itemIndex) {
            const pending = {
                messageKey: root.askDjActionMessageKey(message), actionIndex: actionIndex, payload: payload, itemIndex: itemIndex
            }
            const revision = profileContextRevision
            const action = message.actions[actionIndex]
            const accepted = action.isFollowup
                ? djconnect.sendAskDjFollowupAction(pending.messageKey, actionIndex, payload)
                : message.liveCatalogue ? djconnect.playAskDjCatalogueChoice(pending.messageKey, actionIndex, payload)
                : djconnect.sendAskDjAction(payload)
            if (!accepted || !djconnect.askDjBusy || revision !== profileContextRevision
                    || !visible || root.screenBlanked || !hasStructuredAction(pending)) return
            pendingStructuredAction = pending
            if (action.isFollowup && !askDjChatInput.text.trim())
                root.askDjPendingQuestion = action.followupText
        }

        function restoreReadingAnchor() {
            const anchor = readingAnchor
            readingAnchor = null
            if (!anchor || !visible || searchOpen || askDjMessagesView.moving) return
            const index = displayedMessages.findIndex(message => message.id === anchor.id)
            if (index < 0) return
            const view = askDjMessagesView
            view.positionViewAtIndex(index, ListView.Beginning)
            view.forceLayout()
            const row = view.itemAtIndex(index)
            if (row) view.contentY = row.y + anchor.offset
            view.returnToBounds()
        }

        function searchText(value) {
            return String(value).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
        }

        function openSearch(showKeyboard) {
            closeHelp()
            if (!searchOpen) returnFocusToChat = !showKeyboard && askDjChatInput.activeFocus
            chatKeyboardOpen = false
            searchOpen = true
            searchKeyboardOpen = showKeyboard
            askDjSearchInput.forceActiveFocus()
        }

        function closeSearch(restoreFocus) {
            searchOpen = false
            searchKeyboardOpen = false
            selectedMatch = -1
            selectedMessageId = ""
            askDjSearchInput.clear()
            if (restoreFocus) {
                if (returnFocusToChat && askDjChatInput.enabled) askDjChatInput.forceActiveFocus()
                else if (askDjSearchToggle.enabled) askDjSearchToggle.forceActiveFocus()
            }
            returnFocusToChat = false
        }

        function selectMatch(position) {
            const match = matches[position]
            selectedMatch = match ? position : -1
            selectedMessageId = match ? match.messageId : ""
        }

        function centerSelectedMatch() {
            if (searchOpen && selectedRow >= 0)
                askDjMessagesView.positionViewAtIndex(selectedRow, ListView.Center)
        }

        function startSearchAtFirstMatch() {
            selectMatch(0)
            Qt.callLater(centerSelectedMatch)
        }

        function dismissSearchKeyboard() {
            searchKeyboardOpen = false
            Qt.callLater(centerSelectedMatch)
        }

        function submitSearch() {
            searchKeyboardOpen = false
            moveMatch(1)
        }

        readonly property bool canRefreshHistory: djconnect.paired && !djconnect.demoMode
            && !djconnect.versionMismatchVisible && !djconnect.askDjBusy

        function refreshHistory() {
            if (!canRefreshHistory) return
            chatKeyboardOpen = false
            if (searchKeyboardOpen) dismissSearchKeyboard()
            if (helpOpen) djconnect.openAskDjHelp()
            djconnect.refreshAskDjHistory()
        }

        function moveMatch(offset) {
            if (!matches.length)
                return false
            selectMatch((selectedMatch + offset + matches.length) % matches.length)
            centerSelectedMatch()
            return true
        }

        ModalBlocker {}

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            anchors.leftMargin: root.mediaPageHorizontalInset
            anchors.rightMargin: root.mediaPageHorizontalInset
            anchors.bottomMargin: root.navigationBottomInset + 18
            spacing: 10

            AppPageToolbar {
                title: root.playbackScreenTitle("ask_dj")
                showConnection: true
                connectionLabel: root.tr("ha_connection_status")
                Layout.fillWidth: true

                GlassButton {
                    id: askDjSearchToggle
                    objectName: "askDjSearchToggle"
                    readonly property string actionLabel: askDjPanel.searchOpen ? root.tr("close_search") : root.tr("ask_dj_search_history")
                    iconName: "search"
                    tertiary: true
                    checkable: true
                    checked: askDjPanel.searchOpen
                    Accessible.name: actionLabel
                    ToolTip.visible: hovered
                    ToolTip.text: actionLabel
                    onClicked: askDjPanel.searchOpen ? askDjPanel.closeSearch(true) : askDjPanel.openSearch(true)
                }

                RefreshIconButton {
                    id: askDjRefreshButton
                    objectName: "askDjRefreshButton"
                    text: root.tr("refresh_ask_dj")
                    loading: djconnect.askDjHistoryLoading
                    enabled: askDjPanel.canRefreshHistory
                    onClicked: askDjPanel.refreshHistory()
                }

                leading: [
                GlassButton { iconName: "back"; tertiary: true; implicitWidth: 52; Accessible.name: root.tr("more"); onClicked: root.activeScreen = "more" },
                Button {
                    id: askDjClearButton
                    objectName: "askDjClearButton"
                    visible: askDjPanel.hasSavedMessages
                    enabled: visible && !askDjPanel.historyOffline && !djconnect.askDjBusy
                        && djconnect.askDjDeliveryKey !== "ask_dj_clear_unconfirmed"
                    ToolTip.visible: hovered
                    ToolTip.text: root.tr("ask_dj_clear_chat")
                    Accessible.name: root.tr("ask_dj_clear_chat")
                    Layout.preferredWidth: 48
                    Layout.preferredHeight: 48
                    onClicked: {
                        root.askDjClearConfirmationRevision = askDjPanel.profileContextRevision
                        root.askDjClearConfirmOpen = true
                    }
                    contentItem: MenuIcon {
                        iconName: "trash"
                        iconColor: askDjClearButton.enabled ? BrandTheme.colors.text : BrandTheme.colors.disabledText
                        strokeWidth: 2.5
                        anchors.centerIn: parent
                        width: 28
                        height: 28
                    }
                    background: Rectangle {
                        radius: root.standardButtonRadius
                        color: askDjClearButton.down ? BrandTheme.colors.dangerPressed : (askDjClearButton.enabled ? BrandTheme.colors.dangerSurface : root.moodDisabledColor("start"))
                        border.color: askDjClearButton.hovered ? BrandTheme.colors.danger : (askDjClearButton.enabled ? BrandTheme.colors.danger : root.moodDisabledColor("mid"))
                        border.width: 1
                        opacity: askDjClearButton.enabled ? 1.0 : 0.62
                    }
                }
                ]

            }

            Control {
                z: 2
                visible: askDjPanel.searchOpen
                Layout.fillWidth: true
                padding: 5
                background: GlassSurface { radius: 24; interactive: true; focused: askDjSearchInput.activeFocus }
                contentItem: RowLayout {
                    spacing: 4
                    TextField {
                        id: askDjSearchInput
                        objectName: "askDjSearchInput"
                        Layout.fillWidth: true
                        Layout.minimumHeight: 48
                        background: Item {}
                        placeholderText: root.tr("ask_dj_search_history")
                        Accessible.name: placeholderText
                        font.pixelSize: root.width < 900 ? 18 : 22
                        maximumLength: 120
                        selectByMouse: true
                        TapHandler { onTapped: askDjPanel.searchKeyboardOpen = true }
                        onTextEdited: askDjPanel.startSearchAtFirstMatch()
                        onAccepted: askDjPanel.submitSearch()
                        Keys.onUpPressed: function(event) { event.accepted = askDjPanel.moveMatch(-1) }
                        Keys.onDownPressed: function(event) { event.accepted = askDjPanel.moveMatch(1) }
                        Keys.onEscapePressed: {
                            if (askDjPanel.searchKeyboardOpen)
                                askDjPanel.dismissSearchKeyboard()
                            else
                                askDjPanel.closeSearch(true)
                        }
                    }
                    Text {
                        objectName: "askDjSearchCount"
                        visible: askDjSearchInput.text.trim().length > 0
                        text: askDjPanel.matches.length === 0 ? "0"
                            : (askDjPanel.selectedMatch + 1) + "/" + askDjPanel.matches.length
                        Accessible.role: Accessible.StaticText
                        Accessible.name: askDjPanel.matches.length === 0 ? root.tr("media_no_matches") : text
                        color: BrandTheme.colors.muted
                        font.pixelSize: root.width < 900 ? 14 : 18
                    }
                    GlassButton {
                        objectName: "askDjPreviousMatch"
                        iconName: "arrow_up"; tertiary: true
                        Accessible.name: root.tr("logs_previous_match")
                        enabled: askDjPanel.matches.length > 0
                        onClicked: askDjPanel.moveMatch(-1)
                    }
                    GlassButton {
                        objectName: "askDjNextMatch"
                        iconName: "arrow_down"; tertiary: true
                        Accessible.name: root.tr("logs_next_match")
                        enabled: askDjPanel.matches.length > 0
                        onClicked: askDjPanel.moveMatch(1)
                    }
                    GlassButton {
                        objectName: "askDjSearchClose"
                        iconName: "close"; tertiary: true; Accessible.name: root.tr("close_search")
                        onClicked: askDjPanel.closeSearch(true)
                    }
                }
            }

            PageScrollView {
                id: askDjScroll
                bottomOverlay: askDjPanel.chatKeyboardOpen || askDjPanel.searchKeyboardOpen
                    || askDjPanel.helpOpen ? 0 : parent.anchors.bottomMargin
                        + (chatOverlayBar.visible ? chatOverlayBar.height + parent.spacing : 0)
                objectName: "askDjScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                contentWidth: availableWidth

                ListView {
                    id: askDjMessagesView
                    objectName: "askDjMessagesView"
                    model: askDjPanel.displayedMessages
                    spacing: 10
                    cacheBuffer: root.lowMemoryProfile ? 160 : 320
                    TapHandler {
                        onPressedChanged: if (pressed) root.recordActivity()
                    }
                    onDragStarted: {
                        root.recordActivity()
                        askDjPanel.chatKeyboardOpen = false
                        askDjPanel.searchKeyboardOpen = false
                    }
                    onContentYChanged: if (dragging) root.recordActivity()

                    PullToRefresh {
                        objectName: "askDjPullToRefresh"
                        flickable: askDjMessagesView
                        canRefresh: askDjPanel.visible && root.active && !root.screenBlanked
                            && askDjPanel.canRefreshHistory
                            && askDjPanel.hasSavedMessages
                        onRefreshRequested: askDjPanel.refreshHistory()
                    }

                    header: ColumnLayout {
                        width: askDjMessagesView.width
                        spacing: 10

                        IntroductionCard {
                            objectName: "askDjIntroduction"
                            visible: !askDjPanel.searchOpen && !askDjPanel.displayedMessages.length
                                && !djconnect.askDjHistoryLoading && !djconnect.askDjHistoryDenied
                            compact: root.width < 900
                            iconName: "chat"
                            title: root.tr("ask_dj")
                            message: root.tr("ask_dj_introduction")
                        }

                        BrandBusyIndicator {
                            objectName: "askDjInitialHistoryProgress"
                            running: askDjPanel.visible && !root.screenBlanked
                                && djconnect.askDjMessages.length === 0 && djconnect.askDjHistoryLoading
                            visible: running
                            Layout.alignment: Qt.AlignHCenter
                            Layout.topMargin: 36
                            Layout.preferredWidth: 42
                            Layout.preferredHeight: 42
                            Accessible.name: root.tr("loading")
                        }
                        Text {
                            objectName: "askDjEmptyHistory"
                            text: root.tr("ask_dj_empty")
                            visible: djconnect.askDjMessages.length === 0 && !djconnect.askDjHistoryLoading
                                && !djconnect.askDjHistoryDenied
                            color: BrandTheme.colors.muted
                            font.pixelSize: 24
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                            Layout.topMargin: 36
                        }
                    }

                    delegate: Item {
                        id: askDjMessage
                        required property var modelData
                        required property int index
                        readonly property var inlineActionIndices: (modelData.items || []).map(item => item.playbackActionIndex)
                        width: ListView.view.width
                        height: bubble.implicitHeight
                        onModelDataChanged: if (askDjDeleteMessage) askDjDeleteMessage.dismiss()

                        GlassSurface {
                            id: bubble
                            border.color: root.moodColor("focus")
                            focused: askDjPanel.searchOpen && askDjPanel.selectedRow === index
                            property bool userBubble: modelData.role === "user"
                            readonly property string messageId: modelData.id || ""
                            property bool systemBubble: !!modelData.noticeKey || modelData.role === "system" || modelData.role === "status"
                                || modelData.messageKind === "system" || modelData.messageKind === "status"
                            readonly property bool canUseDraft: visible && askDjPanel.historyForeground
                                && !askDjPanel.historyOffline && !djconnect.askDjHistoryDenied
                                && !systemBubble && !modelData.privateCatalogue && !!(modelData.text || "").trim()
                                && askDjChatInput.enabled
                            readonly property string draftActionLabel: root.tr(askDjChatInput.text.trim().length
                                ? "ask_dj_replace_draft" : "ask_dj_use_as_draft")
                            readonly property bool canOpenFeedback: canUseDraft && modelData.role === "assistant" && !!messageId
                            readonly property bool canExploreAnswer: visible && !askDjPanel.historyOffline && !systemBubble
                                && !!askDjAnswerContextButton.reference.entry_id && djconnect.askDjContributionQuestion.length > 0
                                && askDjChatInput.enabled && askDjPanel.questionActionsReady
                            readonly property var contextFollowups: {
                                if (!visible || systemBubble || modelData.role !== "assistant" || !askDjPanel.structuredActionsReady
                                        || !askDjPanel.questionActionsReady || askDjPanel.historyOffline) return []
                                const offers = []
                                const actions = modelData.actions || []
                                for (let index = 0; index < actions.length; ++index) {
                                    const action = actions[index]
                                    if (askDjPanel.contextOnlyFollowup(action) && action.followupText && action.payload
                                            && !askDjMessage.inlineActionIndices.includes(index)) {
                                        offers.push({name: "followup-" + index, index, payload: action.payload,
                                            label: canExploreAnswer ? action.followupText : root.tr("ask_dj_tell_more")})
                                    }
                                }
                                return offers
                            }
                            readonly property bool canOpenExploreMenu: canExploreAnswer || contextFollowups.length > 0
                            function runContextFollowup(name) {
                                const current = contextFollowups.find(action => action.name === name)
                                if (current) askDjPanel.sendTrackedAction(modelData, current.index, current.payload, -1)
                            }
                            function exploreAnswer() {
                                if (!canExploreAnswer) return
                                const ref = askDjAnswerContextButton.reference
                                if (!djconnect.exploreAskDjAnswer(messageId, ref.session_id, ref.entry_id)) return
                                root.askDjPendingQuestion = djconnect.askDjContributionQuestion
                                askDjPanel.closeSearch(false)
                                askDjPanel.chatKeyboardOpen = false
                                Qt.callLater(askDjPanel.scrollToTop)
                            }

                            width: bubble.userBubble ? Math.min(parent.width * 0.78, 520) : parent.width
                            anchors.right: parent.right
                            height: implicitHeight
                            property int bubblePadding: root.wallProfile ? 24 : 14
                            implicitHeight: askDjBubbleContent.implicitHeight + 2 * bubble.bubblePadding
                            radius: root.wallProfile ? 34 : 22
                            introduction: !bubble.userBubble

                            selected: bubble.userBubble

                            SessionFlowDelete {
                                id: askDjDeleteMessage
                                objectName: "askDjDeleteMessage"
                                card: bubble
                                dismissalSurface: askDjPanel
                                scope: askDjPanel.profileContextRevision + "|" + bubble.messageId
                                    + "|" + (modelData.deletionSessionId || "")
                                allowed: askDjPanel.messageDeletionVisible && !!askDjPanel.contentDeletion.available
                                    && !djconnect.askDjUnrelatedDeletionBlocked
                                    && !askDjPanel.contentDeletion.flow_request_blocks_deletion
                                    && !bubble.systemBubble && typeof modelData.deletionSessionId === "string"
                                enabled: !djconnect.askDjBusy && !askDjPanel.deleteOwner.busy
                                actionLabel: root.tr("session_content_delete_action")
                                contextActions: (bubble.canUseDraft ? [{name: "draft", label: bubble.draftActionLabel}] : [])
                                    .concat(bubble.canOpenFeedback ? [{name: "feedback", label: root.tr("ask_dj_feedback_title")}] : [])
                                    .concat(bubble.canExploreAnswer ? [{name: "explore", label: root.tr("ask_dj_tell_more")}] : [])
                                    .concat(bubble.contextFollowups)
                                onContextActionRequested: name => {
                                    if (name === "draft") askDjPanel.useMessageAsDraft(askDjPanel.plainMessageText(modelData))
                                    else if (name === "feedback") askDjPanel.openMessageFeedback(bubble.messageId)
                                    else if (name === "explore") bubble.exploreAnswer()
                                    else bubble.runContextFollowup(name)
                                }
                                onDeleteRequested: {
                                    if (askDjPanel.deleteOwner.beginContentDelete("message", modelData.deletionSessionId, bubble.messageId))
                                        askDjContentDeletePanel.open()
                                }
                            }

                            ColumnLayout {
                                id: askDjBubbleContent
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                anchors.margins: bubble.bubblePadding
                                anchors.rightMargin: bubble.bubblePadding + askDjDeleteMessage.revealWidth
                                spacing: 8

                                Text {
                                    objectName: "askDjMessageTime"
                                    text: {
                                        root.trVersion
                                        return djconnect.formatAskDjTimestamp(modelData.created_at || "", askDjPanel.messageClock)
                                            || modelData.displayTime || ""
                                    }
                                    visible: text.length > 0
                                    color: bubble.systemBubble ? BrandTheme.colors.muted : (bubble.userBubble ? BrandTheme.colors.muted : BrandTheme.colors.purple)
                                    opacity: 0.82
                                    font.pixelSize: 14
                                    font.bold: false
                                    horizontalAlignment: bubble.userBubble ? Text.AlignRight : Text.AlignLeft
                                    Layout.fillWidth: true
                                }

                                RowLayout {
                                    visible: answerBody.body.length > 0 && (!modelData.privateCatalogue || catalogueAttribution.ready)
                                    Layout.fillWidth: true
                                    spacing: 7
                                    GeneratedAnswerIcon {
                                        objectName: "askDjGeneratedTextIcon"
                                        visible: modelData.showGeneratedText === true
                                        label: root.tr("ask_dj_generated_text")
                                    }
                                    Text {
                                        id: answerBody
                                        objectName: "askDjMessageBody"
                                        readonly property string body: askDjPanel.displayedMessageText(modelData)
                                        readonly property string formatted: {
                                            if (modelData.privateCatalogue) return ""
                                            if (!bubble.userBubble && !bubble.systemBubble)
                                                return djconnect.formatAskDjAnswer(body, askDjPanel.searchQuery)
                                            return djconnect.highlightAskDjMessage(body, askDjPanel.searchQuery)
                                        }
                                        Accessible.role: Accessible.StaticText
                                        Accessible.name: visible ? body : ""
                                        text: formatted || body
                                        textFormat: formatted ? Text.StyledText : Text.PlainText
                                        color: BrandTheme.colors.text
                                        font.pixelSize: bubble.systemBubble ? 19 : 22
                                        wrapMode: Text.Wrap
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        activeFocusOnTab: bubble.canOpenExploreMenu
                                        Keys.onMenuPressed: askDjDeleteMessage.openContext(answerBody, Qt.point(0, answerBody.height))
                                        Keys.onReturnPressed: if (bubble.canExploreAnswer) bubble.exploreAnswer()
                                            else askDjDeleteMessage.openContext(answerBody, Qt.point(0, answerBody.height))
                                        TapHandler {
                                            enabled: bubble.canExploreAnswer
                                            onTapped: bubble.exploreAnswer()
                                        }
                                    }
                                }

                                SessionAttribution {
                                    id: catalogueAttribution
                                    visible: !!modelData.privateCatalogue
                                    sources: modelData.catalogueSources || []
                                    requiresSpotify: modelData.requiresSpotifyAttribution === true
                                    spotifyURL: modelData.spotifySourceUrl || ""
                                    Layout.fillWidth: true
                                }
                                Text {
                                    objectName: "askDjForecastQueueNotice"
                                    visible: catalogueAttribution.ready && !!modelData.queueNoticeKey
                                    text: modelData.queueNoticeKey ? root.tr(modelData.queueNoticeKey) : ""
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 18
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                                Text {
                                    objectName: "askDjForecastQueue"
                                    visible: modelData.showQueueHeading === true && queueAttribution.visible && queueAttribution.ready
                                    text: root.tr("session_forecast_reply_queue")
                                    textFormat: Text.PlainText
                                    color: BrandTheme.colors.muted
                                    font.pixelSize: 18
                                    Layout.fillWidth: true
                                }
                                SessionAttribution {
                                    id: queueAttribution
                                    visible: catalogueAttribution.ready && !!modelData.queueSourceUrl
                                    requiresSpotify: visible
                                    spotifyURL: modelData.queueSourceUrl || ""
                                    Layout.fillWidth: true
                                }

                                RowLayout {
                                    visible: !askDjPanel.historyOffline && !bubble.systemBubble
                                        && !modelData.privateCatalogue && !!(modelData.text || "").trim()
                                    Layout.alignment: Qt.AlignRight
                                    GlassButton {
                                        objectName: "askDjOpenCurrentTrackInsight"
                                        visible: modelData.role === "assistant"
                                            && String(modelData.origin || "").trim().toLowerCase() === "play_now"
                                        enabled: !djconnect.askDjBusy && (djconnect.demoMode || djconnect.paired)
                                        iconName: "trackInsight"
                                        text: root.tr("track_insight")
                                        tertiary: true
                                        onClicked: {
                                            if (!visible || !enabled || askDjPanel.historyOffline) return
                                            askDjPanel.chatKeyboardOpen = false
                                            root.activeScreen = "trackinsight"
                                            djconnect.openTrackInsight(true)
                                        }
                                    }
                                    GlassButton {
                                        id: askDjAnswerContextButton
                                        objectName: "askDjSelectAnswerContext"
                                        readonly property var reference: {
                                            void askDjPanel.answerContextRevision
                                            return modelData.contextEligible ? djconnect.askDjContextEntry(modelData.id) : ({})
                                        }
                                        visible: !!reference.entry_id
                                        enabled: askDjChatInput.enabled
                                        iconName: "chat"
                                        tertiary: true
                                        checked: !!askDjPanel.answerContext
                                            && askDjPanel.answerContext.messageId === modelData.id
                                        Accessible.name: root.tr("session_ask_about")
                                        ToolTip.text: Accessible.name
                                        ToolTip.visible: hovered
                                        onClicked: askDjPanel.selectAnswerContext(modelData.id, reference)
                                    }
                                    GlassButton {
                                        objectName: "askDjUseMessageAsDraft"
                                        enabled: bubble.canUseDraft
                                        iconName: "text_cursor"; tertiary: true
                                        Accessible.name: bubble.draftActionLabel
                                        ToolTip.text: bubble.draftActionLabel
                                        ToolTip.visible: hovered
                                        onClicked: askDjPanel.useMessageAsDraft(askDjPanel.plainMessageText(modelData))
                                    }
                                    GlassButton {
                                        objectName: "askDjAnswerFeedback"
                                        visible: bubble.canOpenFeedback
                                        iconName: "chat"; tertiary: true
                                        Accessible.name: root.tr("ask_dj_feedback_title")
                                        ToolTip.text: Accessible.name
                                        ToolTip.visible: hovered
                                        onClicked: askDjPanel.openMessageFeedback(bubble.messageId)
                                    }
                                }

                                Repeater {
                                    model: modelData.historicalMatches || []
                                    GlassCard {
                                        id: historicalMatch
                                        objectName: "askDjHistoryMatch"
                                        required property var modelData
                                        property bool expired: true
                                        Layout.fillWidth: true
                                        visible: !expired && !askDjPanel.historyOffline && historyMatchSource.ready
                                        padding: 12
                                        onModelDataChanged: Qt.callLater(checkExpiry)
                                        Component.onCompleted: checkExpiry()

                                        function checkExpiry() {
                                            const remaining = modelData.expires_at - djconnect.askDjHistoryClock()
                                            expired = !(remaining > 0)
                                            if (expired) historyMatchExpiry.stop()
                                            else {
                                                historyMatchExpiry.interval = Math.max(1, Math.ceil(Math.min(remaining, 86400) * 1000))
                                                historyMatchExpiry.restart()
                                            }
                                        }
                                        Timer {
                                            id: historyMatchExpiry
                                            onTriggered: historicalMatch.checkExpiry()
                                        }
                                        Text {
                                            objectName: "askDjHistoryMatchTitle"
                                            text: historicalMatch.expired ? "" : (historicalMatch.modelData.title || "")
                                            textFormat: Text.PlainText
                                            color: BrandTheme.colors.text
                                            font.pixelSize: 20; font.bold: true
                                            wrapMode: Text.Wrap
                                            Layout.fillWidth: true
                                        }
                                        Text {
                                            visible: text.length > 0
                                            text: historicalMatch.expired ? "" : [historicalMatch.modelData.artist, historicalMatch.modelData.album]
                                                .filter(value => !!value).join(" · ")
                                            textFormat: Text.PlainText
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 17
                                            wrapMode: Text.Wrap
                                            Layout.fillWidth: true
                                        }
                                        Text {
                                            text: {
                                                djconnect.translationVersion
                                                return historicalMatch.expired ? "" : djconnect.djSession.formatTimestamp(historicalMatch.modelData.occurred_at)
                                            }
                                            textFormat: Text.PlainText
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 16
                                            Layout.fillWidth: true
                                        }
                                        Text {
                                            objectName: "askDjHistoryMatchCoverage"
                                            text: root.tr("session_search_playback_coverage")
                                            textFormat: Text.PlainText
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 16
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                        }
                                        SessionAttribution {
                                            id: historyMatchSource
                                            objectName: "askDjHistoryMatchSource"
                                            Layout.fillWidth: true
                                            requiresSpotify: historicalMatch.modelData.requires_spotify_attribution === true
                                            spotifyURL: historicalMatch.expired ? "" : historicalMatch.modelData.spotify_source_url || ""
                                        }
                                        GlassButton {
                                            objectName: "askDjOpenHistoryMatch"
                                            visible: historicalMatch.modelData.can_open === true
                                            enabled: !djconnect.djSession.busy
                                            text: root.tr("ask_dj_open_saved_session")
                                            tertiary: true
                                            Layout.alignment: Qt.AlignLeft
                                            onClicked: {
                                                if (historicalMatch.visible && !historicalMatch.expired)
                                                    djconnect.openAskDjHistoryMatch(bubble.messageId,
                                                        historicalMatch.modelData.session_id, historicalMatch.modelData.entry_id)
                                            }
                                        }
                                    }
                                }

                                Flow {
                                    visible: modelData.trackInsight && modelData.musicDnaMatch && modelData.musicDnaMatch.length > 0
                                    spacing: 8
                                    Layout.fillWidth: true

                                    Rectangle {
                                        width: trackInsightModeLabel.implicitWidth + 24
                                        height: 30
                                        radius: 8
                                        color: BrandTheme.alpha(BrandTheme.colors.surface, "33")
                                        border.color: root.moodColor("focus")
                                        border.width: 1

                                        Text {
                                            id: trackInsightModeLabel
                                            anchors.centerIn: parent
                                            text: root.tr("music_dna_match") + " " + (modelData.musicDnaMatch || "")
                                            color: BrandTheme.colors.cyan
                                            font.pixelSize: 15
                                            font.bold: true
                                            elide: Text.ElideRight
                                        }
                                    }
                                }

                                Flickable {
                                    id: attachmentStrip
                                    objectName: "askDjImageStrip"
                                    readonly property var images: askDjMessage.modelData.images || []
                                    visible: images.length > 0
                                    Layout.fillWidth: true
                                    Layout.maximumWidth: 520
                                    implicitHeight: imageRow.implicitHeight
                                    contentWidth: imageRow.implicitWidth
                                    contentHeight: height
                                    flickableDirection: Flickable.HorizontalFlick
                                    boundsBehavior: Flickable.StopAtBounds
                                    interactive: contentWidth > width
                                    activeFocusOnTab: interactive
                                    Accessible.role: Accessible.Pane
                                    Accessible.name: root.tr("ask_dj_response_images")
                                    clip: true

                                    Keys.onLeftPressed: scrollImages(-1)
                                    Keys.onRightPressed: scrollImages(1)
                                    onImagesChanged: {
                                        cancelFlick()
                                        contentX = originX
                                    }
                                    function scrollImages(direction) {
                                        cancelFlick()
                                        contentX = Math.max(originX, Math.min(contentX + direction * width / 2,
                                                                             originX + Math.max(0, contentWidth - width)))
                                    }

                                    Row {
                                        id: imageRow
                                        spacing: 8

                                        Repeater {
                                            model: attachmentStrip.images
                                            ColumnLayout {
                                                id: attachmentCard
                                                required property var modelData
                                                width: 112
                                                spacing: 3

                                                Rectangle {
                                                    Layout.fillWidth: true
                                                    Layout.preferredHeight: 112
                                                    radius: 8
                                                    color: BrandTheme.colors.surface
                                                    clip: true

                                                    Image {
                                                        id: attachedImage
                                                        anchors.fill: parent
                                                        source: attachmentCard.modelData.url || ""
                                                        fillMode: Image.PreserveAspectCrop
                                                        sourceSize.width: 112
                                                        sourceSize.height: 112
                                                        asynchronous: true
                                                        cache: false
                                                    }
                                                    FeatureIcon {
                                                        objectName: "askDjImagePlaceholder"
                                                        anchors.centerIn: parent
                                                        visible: attachedImage.status !== Image.Ready
                                                        width: 30
                                                        height: 30
                                                        iconName: "image"
                                                        iconColor: BrandTheme.colors.muted
                                                        Accessible.ignored: true
                                                    }
                                                }
                                                Text {
                                                    objectName: "askDjImageTitle"
                                                    visible: text.length > 0
                                                    text: attachmentCard.modelData.title || ""
                                                    textFormat: Text.PlainText
                                                    color: BrandTheme.colors.text
                                                    font.pixelSize: 15
                                                    font.bold: true
                                                    wrapMode: Text.Wrap
                                                    maximumLineCount: 2
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                                Text {
                                                    objectName: "askDjImageSubtitle"
                                                    visible: text.length > 0
                                                    text: attachmentCard.modelData.subtitle || ""
                                                    textFormat: Text.PlainText
                                                    color: BrandTheme.colors.muted
                                                    font.pixelSize: 14
                                                    wrapMode: Text.Wrap
                                                    maximumLineCount: 2
                                                    elide: Text.ElideRight
                                                    Layout.fillWidth: true
                                                }
                                            }
                                        }
                                    }
                                }

                                Flow {
                                    visible: modelData.trackInsight && modelData.items && modelData.items.length > 0
                                    spacing: 8
                                    Layout.fillWidth: true

                                    Repeater {
                                        model: modelData.items || []

                                        GlassSurface {
                                            border.color: root.moodColor("focus")
                                            width: Math.min(askDjScroll.availableWidth, Math.max(132, trackInsightMetricContent.implicitWidth + 24))
                                            height: 58
                                            radius: 8
                                            clip: true

                                            ColumnLayout {
                                                id: trackInsightMetricContent
                                                anchors.fill: parent
                                                anchors.margins: 8
                                                spacing: 1

                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    spacing: 6

                                                    Text {
                                                        text: root.trackInsightLabel(modelData.title || modelData.kind || "")
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 14
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        maximumLineCount: 1
                                                        Layout.fillWidth: true
                                                    }

                                                    Text {
                                                        text: modelData.value || ""
                                                        color: BrandTheme.colors.text
                                                        font.pixelSize: 18
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        maximumLineCount: 1
                                                    }
                                                }

                                                Text {
                                                    text: [modelData.source || "", modelData.confidence || ""].filter(function(value) { return value.length > 0 }).join(" · ")
                                                    color: BrandTheme.colors.muted
                                                    font.pixelSize: 12
                                                    font.bold: true
                                                    elide: Text.ElideRight
                                                    maximumLineCount: 1
                                                    visible: text.length > 0
                                                    Layout.fillWidth: true
                                                }
                                            }
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: !!modelData.trackInsightDetailSections && modelData.trackInsightDetailSections.length > 0
                                    Layout.fillWidth: true
                                    spacing: 6

                                    Repeater {
                                        model: modelData.trackInsightDetailSections || []

                                        GlassSurface {
                                            objectName: "askDjTrackInsightSection-" + index
                                            border.color: root.moodColor("focus")
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: trackInsightSectionContent.implicitHeight + 16
                                            radius: 8

                                            ColumnLayout {
                                                id: trackInsightSectionContent
                                                anchors.left: parent.left
                                                anchors.right: parent.right
                                                anchors.top: parent.top
                                                anchors.margins: 8
                                                spacing: 3

                                                Text {
                                                    text: root.trackInsightLabel(modelData.title || modelData.id || modelData.kind || "")
                                                    color: modelData.metadataContext ? BrandTheme.colors.cyan : BrandTheme.colors.text
                                                    font.pixelSize: 16
                                                    font.bold: true
                                                    elide: Text.ElideRight
                                                    maximumLineCount: 1
                                                    Layout.fillWidth: true
                                                }

                                                Text {
                                                    text: modelData.body || ""
                                                    color: BrandTheme.colors.muted
                                                    font.pixelSize: 14
                                                    wrapMode: Text.WordWrap
                                                    visible: text.length > 0
                                                    Layout.fillWidth: true
                                                }

                                                Repeater {
                                                    model: modelData.details || []

                                                    Text {
                                                        text: "• " + modelData
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 13
                                                        wrapMode: Text.WordWrap
                                                        Layout.fillWidth: true
                                                    }
                                                }

                                                Text {
                                                    text: [modelData.source || "", modelData.confidence || ""].filter(function(value) { return value.length > 0 }).join(" · ")
                                                    color: BrandTheme.colors.muted
                                                    font.pixelSize: 12
                                                    font.bold: true
                                                    visible: text.length > 0
                                                    Layout.fillWidth: true
                                                }
                                            }
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: modelData.trackInsight && modelData.analysis && modelData.analysis.timeline && modelData.analysis.timeline.length > 0
                                    Layout.fillWidth: true
                                    spacing: 4

                                    Repeater {
                                        model: modelData.analysis && modelData.analysis.timeline ? modelData.analysis.timeline : []

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8

                                            Text {
                                                text: [modelData.start || "", modelData.end || ""].filter(function(value) { return value.length > 0 }).join("–")
                                                color: BrandTheme.colors.cyan
                                                font.pixelSize: 13
                                                font.bold: true
                                                Layout.preferredWidth: 86
                                                visible: text.length > 0
                                            }

                                            Text {
                                                text: modelData.label || modelData.kind || modelData.id || ""
                                                color: BrandTheme.colors.text
                                                font.pixelSize: 14
                                                elide: Text.ElideRight
                                                maximumLineCount: 1
                                                Layout.fillWidth: true
                                            }

                                            Text {
                                                text: [modelData.source || "", modelData.confidence || ""].filter(function(value) { return value.length > 0 }).join(" · ")
                                                color: BrandTheme.colors.muted
                                                font.pixelSize: 11
                                                elide: Text.ElideRight
                                                maximumLineCount: 1
                                                visible: text.length > 0
                                                Layout.preferredWidth: 118
                                            }
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: modelData.trackInsight && modelData.analysis && modelData.analysis.metadata && modelData.analysis.metadata.details && modelData.analysis.metadata.details.length > 0
                                    Layout.fillWidth: true
                                    spacing: 3

                                    Text {
                                        text: root.tr("analysis_context")
                                        color: BrandTheme.colors.cyan
                                        font.pixelSize: 13
                                        font.bold: true
                                        Layout.fillWidth: true
                                    }

                                    Repeater {
                                        model: modelData.analysis && modelData.analysis.metadata && modelData.analysis.metadata.details ? modelData.analysis.metadata.details : []

                                        Text {
                                            text: "• " + modelData
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 13
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: modelData.trackInsight && modelData.analysis && modelData.analysis.djTips && modelData.analysis.djTips.length > 0
                                    Layout.fillWidth: true
                                    spacing: 4

                                    Repeater {
                                        model: modelData.analysis && modelData.analysis.djTips ? modelData.analysis.djTips : []

                                        Text {
                                            text: "• " + [modelData.title || modelData.kind || "", modelData.text || ""].filter(function(value) { return value.length > 0 }).join(": ")
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 14
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: !modelData.trackInsight && modelData.items && modelData.items.length > 0
                                    Layout.fillWidth: true
                                    spacing: 8

                                    Repeater {
                                        model: modelData.items || []

                                        GlassSurface {
                                            id: askDjItemRow
                                            required property var modelData
                                            required property int index
                                            readonly property int actionIndex: modelData.playbackActionIndex ?? -1
                                            readonly property var action: (askDjMessage.modelData.actions || [])[actionIndex]
                                            readonly property bool playable: !!action && action.isMedia
                                            readonly property bool starting: playable && djconnect.askDjBusy
                                                && !!askDjPanel.structuredActionMatches(askDjPanel.pendingStructuredAction,
                                                    askDjMessage.modelData, actionIndex, action, index)
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: Math.max(70, askDjItemContent.implicitHeight + 16)
                                            radius: 8
                                            clip: true
                                            focused: askDjItemPlay.activeFocus
                                            pressed: askDjItemPlay.down

                                            RowLayout {
                                                id: askDjItemContent
                                                anchors.fill: parent
                                                anchors.margins: 8
                                                spacing: 10

                                                Rectangle {
                                                    Layout.preferredWidth: 54
                                                    Layout.preferredHeight: 54
                                                    radius: 8
                                                    color: BrandTheme.colors.surface
                                                    clip: true

                                                    Image {
                                                        id: itemArtwork
                                                        visible: status === Image.Ready
                                                        anchors.fill: parent
                                                        source: modelData.imageUrl || ""
                                                        fillMode: Image.PreserveAspectCrop
                                                        sourceSize.width: 54
                                                        sourceSize.height: 54
                                                        asynchronous: true
                                                        cache: false
                                                    }

                                                    Text {
                                                        anchors.centerIn: parent
                                                        objectName: "askDjItemArtworkFallback"
                                                        visible: itemArtwork.status !== Image.Ready
                                                        text: "♪"
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 24
                                                        font.bold: true
                                                    }
                                                }

                                                ColumnLayout {
                                                    Accessible.role: Accessible.StaticText
                                                    Accessible.ignored: askDjItemRow.playable
                                                    Accessible.name: [modelData.title, modelData.subtitle, modelData.time]
                                                        .filter(Boolean).join(" · ")
                                                    Layout.fillWidth: true
                                                    spacing: 2

                                                    Text {
                                                        text: modelData.title || ""
                                                        color: BrandTheme.colors.text
                                                        font.pixelSize: 17
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        maximumLineCount: 1
                                                        Layout.fillWidth: true
                                                    }

                                                    Text {
                                                        text: modelData.subtitle || ""
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 15
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        maximumLineCount: 1
                                                        visible: text.length > 0
                                                        Layout.fillWidth: true
                                                    }

                                                    Text {
                                                        objectName: "askDjItemPlayedAt"
                                                        text: modelData.time || ""
                                                        textFormat: Text.PlainText
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 14
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        maximumLineCount: 1
                                                        visible: text.length > 0
                                                        Layout.fillWidth: true
                                                    }
                                                }

                                                Item {
                                                    visible: askDjItemRow.playable
                                                    Layout.preferredWidth: 44
                                                    Layout.preferredHeight: 44
                                                    Accessible.ignored: true

                                                    FeatureIcon {
                                                        anchors.centerIn: parent
                                                        width: 26
                                                        height: 26
                                                        iconName: "play"
                                                        visible: !askDjItemRow.starting
                                                    }
                                                    BrandBusyIndicator {
                                                        objectName: "askDjInlineMediaSpinner"
                                                        anchors.centerIn: parent
                                                        width: 22
                                                        height: 22
                                                        visible: askDjItemRow.starting
                                                        running: visible
                                                    }
                                                }
                                            }

                                            Button {
                                                id: askDjItemPlay
                                                objectName: "askDjInlineMediaAction"
                                                anchors.fill: parent
                                                visible: askDjItemRow.playable
                                                enabled: visible && askDjPanel.structuredActionsReady
                                                background: null
                                                contentItem: null
                                                Accessible.name: root.tr("play_now") + " · " + askDjItemRow.modelData.title
                                                Accessible.description: askDjItemRow.starting ? root.tr("loading") : ""
                                                onClicked: if (enabled) askDjPanel.sendTrackedAction(askDjMessage.modelData,
                                                    askDjItemRow.actionIndex, askDjItemRow.action.payload, askDjItemRow.index)
                                            }
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: modelData.trackInsight && modelData.analysis && modelData.analysis.limitations && modelData.analysis.limitations.length > 0
                                    Layout.fillWidth: true
                                    spacing: 3

                                    Text {
                                        text: root.tr("analysis_limitations")
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 13
                                        font.bold: true
                                        Layout.fillWidth: true
                                    }

                                    Repeater {
                                        model: modelData.analysis && modelData.analysis.limitations ? modelData.analysis.limitations : []

                                        Text {
                                            text: "• " + (modelData.text || modelData)
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 13
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                ColumnLayout {
                                    visible: modelData.trackInsight && modelData.analysis && modelData.analysis.providers && modelData.analysis.providers.length > 0
                                    Layout.fillWidth: true
                                    spacing: 3

                                    Text {
                                        text: root.tr("analysis_diagnostics")
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 13
                                        font.bold: true
                                        Layout.fillWidth: true
                                    }

                                    Repeater {
                                        model: modelData.analysis && modelData.analysis.providers ? modelData.analysis.providers : []

                                        Text {
                                            text: "• " + [modelData.label || modelData.providerId || root.tr("unknown"), modelData.status || root.tr("unknown"), modelData.reason || ""].filter(function(value) { return value.length > 0 }).join(" · ")
                                            color: BrandTheme.colors.muted
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                        }
                                    }
                                }

                                ColumnLayout {
                                    id: askDjLinkGroups
                                    readonly property var links: askDjMessage.modelData.links || []
                                    readonly property var sourceLinks: links.filter(link => link.isSource)
                                    visible: links.length > 0
                                    Layout.fillWidth: true
                                    spacing: 4

                                    Repeater {
                                        model: askDjLinkGroups.links.filter(link => !link.isSource)
                                        AnswerLinkRow {}
                                    }

                                    Text {
                                        objectName: "askDjCitationHeading"
                                        visible: askDjLinkGroups.sourceLinks.length > 0
                                        text: root.tr("sources")
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 16
                                        font.bold: true
                                        Layout.fillWidth: true
                                    }

                                    Repeater {
                                        model: askDjLinkGroups.sourceLinks
                                        AnswerLinkRow {}
                                    }
                                }

                                Text {
                                    visible: modelData.announcementDelivery && modelData.announcementDelivery.length > 0
                                    text: modelData.announcementDelivery === "ha_speaker"
                                        ? root.tr("dj_announcement_delivered_ha_speaker") + " " + (modelData.announcementTargetName || root.tr("home_assistant"))
                                        : root.tr("dj_announcement_text_only")
                                    color: BrandTheme.colors.cyan
                                    font.pixelSize: 14
                                    font.bold: true
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }

                                Repeater {
                                    model: modelData.announcementWarnings || []

                                    Text {
                                        text: modelData
                                        color: BrandTheme.colors.warning
                                        font.pixelSize: 13
                                        wrapMode: Text.WordWrap
                                        Layout.fillWidth: true
                                    }
                                }

                                ColumnLayout {
                                    visible: (!modelData.privateCatalogue || catalogueAttribution.ready) && queueAttribution.ready
                                        && (modelData.actions || []).some((action, index) =>
                                        !askDjMessage.inlineActionIndices.includes(index) && !askDjPanel.contextOnlyFollowup(action))
                                    Layout.fillWidth: true
                                    spacing: 8

                                    Repeater {
                                        model: modelData.actions || []

                                        GlassSurface {
                                            id: askDjActionRow
                                            required property var modelData
                                            required property int index
                                            objectName: modelData.isMedia ? "askDjMediaCard" : ""
                                            readonly property bool starting: djconnect.askDjBusy
                                                && !!askDjPanel.structuredActionMatches(askDjPanel.pendingStructuredAction,
                                                    askDjMessage.modelData, index, modelData, -1)
                                            readonly property string favoriteStatus: {
                                                if (!modelData.isFavorite) return ""
                                                if (modelData.favoriteActive)
                                                    return modelData.favoriteRemoves ? "favorite_removed" : "favorite_saved"
                                                const completed = root.askDjCompletedFavorites.find(ticket =>
                                                    root.matchesAskDjActionRow(ticket, askDjMessage.modelData, index, modelData))
                                                return completed ? completed.status : ""
                                            }
                                            readonly property string outputName: modelData.outputName || root.tr("ask_dj_output_speaker")
                                            readonly property var mediaType: root.askDjMediaTypes[modelData.mediaType] || root.askDjMediaTypes.track
                                            Layout.fillWidth: true
                                            visible: !askDjMessage.inlineActionIndices.includes(index)
                                                && !askDjPanel.contextOnlyFollowup(modelData)
                                            implicitHeight: modelData.isMedia
                                                ? Math.max(88, actionRowContent.implicitHeight + 2 * actionRowContent.anchors.margins)
                                                : modelData.isOutput ? 88 : 50
                                            radius: 8
                                            clip: true

                                            tertiary: !modelData.isMedia && !modelData.isOutput
                                            pressed: mediaCardTap.pressed

                                            TapHandler {
                                                id: mediaCardTap
                                                enabled: modelData.isMedia && askDjActionButton.enabled
                                                gesturePolicy: TapHandler.DragThreshold
                                                onTapped: (eventPoint) => {
                                                    // Let the regular button handle taps inside its own bounds.
                                                    const buttonPoint = askDjActionButton.mapFromItem(askDjActionRow, eventPoint.position)
                                                    if (!askDjActionButton.contains(buttonPoint)) askDjActionButton.activateAction()
                                                }
                                            }

                                            RowLayout {
                                                id: actionRowContent
                                                anchors.fill: parent
                                                anchors.margins: (modelData.isMedia || modelData.isOutput) ? 10 : 0
                                                spacing: 12

                                                Rectangle {
                                                    visible: modelData.isMedia || modelData.isOutput
                                                    Layout.preferredWidth: 68
                                                    Layout.preferredHeight: 68
                                                    radius: 8
                                                    color: BrandTheme.colors.surface
                                                    clip: true

                                                    Image {
                                                        id: askDjActionArtwork
                                                        visible: modelData.isMedia && status === Image.Ready
                                                        anchors.fill: parent
                                                        source: modelData.imageUrl && modelData.imageUrl.length > 0 ? modelData.imageUrl : ""
                                                        fillMode: Image.PreserveAspectCrop
                                                        sourceSize.width: 68
                                                        sourceSize.height: 68
                                                        asynchronous: true
                                                        cache: false
                                                    }

                                                    FeatureIcon {
                                                        anchors.centerIn: parent
                                                        visible: modelData.isOutput
                                                        width: 34
                                                        height: 34
                                                        iconName: "output_device"
                                                        iconColor: BrandTheme.colors.muted
                                                        Accessible.ignored: true
                                                    }

                                                    FeatureIcon {
                                                        objectName: "askDjMediaFallbackIcon"
                                                        anchors.centerIn: parent
                                                        visible: modelData.isMedia && askDjActionArtwork.status !== Image.Ready
                                                        width: 34
                                                        height: 34
                                                        iconName: askDjActionRow.mediaType.icon
                                                        iconColor: BrandTheme.colors.muted
                                                        Accessible.ignored: true
                                                    }
                                                }

                                                ColumnLayout {
                                                    visible: modelData.isMedia || modelData.isOutput
                                                    Layout.fillWidth: true
                                                    spacing: 3

                                                    Text {
                                                        objectName: modelData.isOutput ? "askDjOutputName" : ""
                                                        text: modelData.isOutput ? askDjActionRow.outputName : (modelData.title || root.tr("start"))
                                                        textFormat: Text.PlainText
                                                        color: BrandTheme.colors.text
                                                        font.pixelSize: 18
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        maximumLineCount: 1
                                                        Layout.fillWidth: true
                                                    }

                                                    Text {
                                                        objectName: modelData.isOutput ? "askDjOutputKind" : modelData.isMedia ? "askDjMediaSubtitle" : ""
                                                        text: modelData.isOutput ? root.tr("ask_dj_output_speaker") : (modelData.subtitle || "")
                                                        textFormat: modelData.isMedia ? Text.PlainText : Text.AutoText
                                                        color: BrandTheme.colors.muted
                                                        font.pixelSize: 16
                                                        font.bold: true
                                                        elide: Text.ElideRight
                                                        wrapMode: modelData.isMedia ? Text.Wrap : Text.NoWrap
                                                        maximumLineCount: modelData.isMedia ? 2 : 1
                                                        visible: modelData.isOutput ? !!modelData.outputName : text.length > 0
                                                        Layout.fillWidth: true
                                                    }

                                                    Rectangle {
                                                        visible: modelData.isMedia
                                                        Layout.preferredHeight: 24
                                                        Layout.preferredWidth: Math.max(78, actionKindBadge.implicitWidth + 20)
                                                        radius: 12
                                                        color: "#33ffffff"

                                                        RowLayout {
                                                            id: actionKindBadge
                                                            anchors.centerIn: parent
                                                            spacing: 4
                                                            FeatureIcon {
                                                                Layout.preferredWidth: 15
                                                                Layout.preferredHeight: 15
                                                                iconName: askDjActionRow.mediaType.icon
                                                                iconColor: BrandTheme.colors.text
                                                                Accessible.ignored: true
                                                            }
                                                            Text {
                                                                objectName: "askDjMediaTypeLabel"
                                                                text: root.tr(askDjActionRow.mediaType.label)
                                                                color: BrandTheme.colors.text
                                                                font.pixelSize: 14
                                                                font.bold: true
                                                                elide: Text.ElideRight
                                                            }
                                                        }
                                                    }
                                                }

                                                AskDjGradientButton {
                                                    id: askDjActionButton
                                                    objectName: modelData.isOutput ? "askDjOutputAction" : modelData.isMedia ? "askDjMediaAction"
                                                        : modelData.isFavorite ? "askDjFavoriteAction"
                                                        : modelData.isFollowup ? "askDjFollowupAction" : ""
                                                    text: modelData.isOutput ? root.tr(modelData.outputActive ? "ask_dj_output_active" : "activate")
                                                        : modelData.isMedia ? root.tr("play_now")
                                                        : modelData.isFavorite ? (askDjActionRow.favoriteStatus ? root.tr(askDjActionRow.favoriteStatus)
                                                            : modelData.favoriteLabel || root.tr(modelData.favoriteRemoves ? "session_favorite_remove" : "favorite_action"))
                                                        : modelData.isFollowup ? modelData.followupLabel
                                                        : modelData.title || root.tr("start")
                                                    enabled: askDjPanel.structuredActionsReady
                                                        && (!modelData.isOutput || !modelData.outputActive)
                                                        && (!modelData.isFavorite || !askDjActionRow.favoriteStatus)
                                                        && (!modelData.isFollowup || (askDjMessage.modelData.role === "assistant"
                                                            && !!modelData.followupText && askDjPanel.questionActionsReady))
                                                    Accessible.name: modelData.isOutput ? text + " · " + askDjActionRow.outputName
                                                        : modelData.isMedia && modelData.title ? text + " · " + modelData.title : text
                                                    Accessible.description: askDjActionRow.starting ? root.tr("loading") : ""
                                                    font.pixelSize: (modelData.isMedia || modelData.isOutput) ? 16 : 18
                                                    Layout.fillWidth: !(modelData.isMedia || modelData.isOutput)
                                                    Layout.preferredWidth: (modelData.isMedia || modelData.isOutput) ? 118 : 0
                                                    Layout.preferredHeight: (modelData.isMedia || modelData.isOutput) ? 44 : 50
                                                    contentItem: RowLayout {
                                                        spacing: 8

                                                        Item { visible: !!modelData.isFavorite; Layout.fillWidth: true }

                                                        Canvas {
                                                            visible: modelData.isMedia && !askDjActionRow.starting
                                                            Layout.preferredWidth: 18
                                                            Layout.preferredHeight: 18
                                                            antialiasing: true
                                                            onPaint: {
                                                                var ctx = getContext("2d")
                                                                ctx.clearRect(0, 0, width, height)
                                                                ctx.fillStyle = BrandTheme.colors.text
                                                                ctx.beginPath()
                                                                ctx.moveTo(width * 0.33, height * 0.22)
                                                                ctx.lineTo(width * 0.33, height * 0.78)
                                                                ctx.lineTo(width * 0.78, height * 0.5)
                                                                ctx.closePath()
                                                                ctx.fill()
                                                            }
                                                        }

                                                        BrandBusyIndicator {
                                                            objectName: modelData.isFavorite ? "askDjFavoriteSpinner"
                                                                : modelData.isFollowup ? "askDjFollowupSpinner"
                                                                : modelData.isOutput ? "askDjOutputSpinner" : "askDjMediaSpinner"
                                                            visible: askDjActionRow.starting
                                                            running: visible
                                                            Accessible.ignored: true
                                                            Layout.preferredWidth: 18
                                                            Layout.preferredHeight: 18
                                                        }

                                                        FeatureIcon {
                                                            objectName: "askDjFavoriteIcon"
                                                            visible: !!modelData.isFavorite && !askDjActionRow.starting
                                                            iconName: askDjActionRow.favoriteStatus ? "checkmark" : "heart_filled"
                                                            Accessible.ignored: true
                                                            Layout.preferredWidth: 18
                                                            Layout.preferredHeight: 18
                                                        }

                                                        Text {
                                                            id: actionLabel
                                                            text: askDjActionButton.text
                                                            font: askDjActionButton.font
                                                            color: BrandTheme.colors.text
                                                            horizontalAlignment: Text.AlignHCenter
                                                            verticalAlignment: Text.AlignVCenter
                                                            elide: Text.ElideRight
                                                            maximumLineCount: 1
                                                            Layout.fillWidth: !modelData.isFavorite
                                                            Layout.maximumWidth: modelData.isFavorite
                                                                ? Math.max(0, askDjActionButton.availableWidth - 42) : Infinity
                                                        }
                                                        Item { visible: !!modelData.isFavorite; Layout.fillWidth: true }
                                                    }
                                                    onClicked: activateAction()
                                                    function activateAction() {
                                                        if (!enabled) return
                                                        const payload = modelData.payload || "{}"
                                                        if (modelData.isMedia || modelData.isOutput || modelData.isFavorite || modelData.isFollowup)
                                                            askDjPanel.sendTrackedAction(askDjMessage.modelData, askDjActionRow.index, payload, -1)
                                                        else djconnect.sendAskDjAction(payload)
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }

                            }
                        }
                    }
                }
            }

            GlassButton {
                parent: askDjScroll
                objectName: "askDjJumpTop"
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.rightMargin: 12
                anchors.bottomMargin: askDjScroll.bottomOverlay + 12
                z: 2
                width: 52
                height: width
                iconName: "arrow_up"
                visible: askDjMessagesView.count > 0 && !askDjMessagesView.atYBeginning
                    && !askDjPanel.chatKeyboardOpen
                Accessible.name: root.tr("session_back_top")
                ToolTip.visible: hovered
                ToolTip.text: root.tr("session_back_top")
                onClicked: askDjPanel.scrollToTop()
            }

            GlassSurface {
                objectName: "askDjOfflineNotice"
                visible: askDjPanel.historyOffline
                Layout.fillWidth: true
                implicitHeight: offlineNoticeContent.implicitHeight + 20
                radius: 22

                RowLayout {
                    id: offlineNoticeContent
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 10

                    FeatureIcon {
                        iconName: "info"
                        Layout.preferredWidth: 24
                        Layout.preferredHeight: 24
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            text: root.tr("ask_dj_offline_title")
                            color: BrandTheme.colors.text
                            font.pixelSize: 17
                            font.bold: true
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                        Text {
                            objectName: "askDjOfflineHistory"
                            visible: djconnect.askDjMessages.length > 0
                            text: root.tr("ask_dj_offline_history")
                            color: BrandTheme.colors.muted
                            font.pixelSize: 15
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            GlassCard {
                objectName: "askDjSelectedAnswerContext"
                visible: !askDjPanel.searchOpen && askDjPanel.answerContext !== null
                Layout.fillWidth: true
                padding: 8
                ContributionSelection {
                    id: askDjSelection
                    Layout.fillWidth: true
                    property int expiryRevision: 0
                    previewObjectName: "askDjSelectedContributionPreview"
                    translate: root.tr
                    onInputActivity: root.recordActivity()
                    preview: {
                        void askDjPanel.answerContextRevision
                        void expiryRevision
                        const selected = askDjPanel.answerContext
                        return selected ? djconnect.askDjSelectedContributionPreview(selected.messageId || "",
                            selected.reference.session_id, selected.reference.entry_id) : ({})
                    }
                    onCleared: {
                        root.askDjDraftAnswerContext = null
                        askDjPanel.answerContext = null
                    }
                    Timer {
                        running: askDjSelection.visible && !!askDjSelection.preview.expires_at
                        interval: askDjSelection.preview.expires_at ? Math.max(1, Math.min(2147483647, Math.ceil(
                            (askDjSelection.preview.expires_at - djconnect.askDjHistoryClock()) * 1000))) : 1
                        onTriggered: askDjSelection.expiryRevision += 1
                    }
                }
            }

            GlassSurface {
                objectName: "askDjPendingQuestion"
                visible: !askDjPanel.searchOpen && root.askDjPendingQuestion.length > 0
                Layout.fillWidth: true
                implicitHeight: pendingQuestionContent.implicitHeight + 20
                radius: 22

                ColumnLayout {
                    id: pendingQuestionContent
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 4
                    Text {
                        objectName: "askDjPendingQuestionText"
                        text: root.askDjPendingQuestion
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.text
                        font.pixelSize: 18
                        maximumLineCount: 3
                        wrapMode: Text.Wrap
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                    Text {
                        text: root.tr("session_question_sending")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 15
                        Layout.fillWidth: true
                    }
                }
            }

            GlassCard {
                id: askDjDeliveryNotice
                objectName: "askDjDeliveryNotice"
                readonly property string statusKey: djconnect.askDjDestinationUnavailable && !djconnect.askDjHistoryDenied
                    ? "ask_dj_destination_unavailable" : djconnect.askDjDeliveryKey
                visible: statusKey.length > 0 && !askDjPanel.searchOpen
                    && (!askDjPanel.chatKeyboardOpen || djconnect.askDjDestinationUnavailable || djconnect.askDjHistoryDenied)
                Layout.fillWidth: true
                padding: 12
                spacing: 8
                Text {
                    objectName: "askDjUnconfirmedQuestionText"
                    visible: root.active && !root.screenBlanked && !root.askDjPendingQuestion.length
                        && djconnect.askDjUnconfirmedQuestion.length > 0
                    text: visible ? djconnect.askDjUnconfirmedQuestion : ""
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.text
                    font.pixelSize: 18
                    maximumLineCount: 3
                    wrapMode: Text.Wrap
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "askDjDeliveryStatus"
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                    text: visible && askDjDeliveryNotice.statusKey ? root.tr(askDjDeliveryNotice.statusKey) : ""
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 17
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "askDjDeleteBlockedReason"
                    visible: askDjDeleteUnconfirmedQuestion.visible
                        || (!!askDjPanel.contentDeletion.status_blocked
                            && !!djconnect.askDjUnconfirmedDeleteTarget.request_id)
                    text: visible ? root.tr("session_content_delete_blocked_request") : ""
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    font.pixelSize: 16
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "askDjDeliveryRefresh"
                    visible: askDjDeliveryNotice.statusKey !== "session_question_accepted"
                    iconName: "refresh"
                    readonly property bool retryQuestion: askDjDeliveryNotice.statusKey === "session_question_busy"
                    text: root.tr(retryQuestion ? "track_insight_retry_action" : "refresh_ask_dj")
                    busy: djconnect.askDjHistoryLoading
                    enabled: askDjPanel.canRefreshHistory && (!retryQuestion || !djconnect.askDjDestinationUnavailable)
                    Layout.fillWidth: true
                    onClicked: {
                        if (!retryQuestion) {
                            askDjPanel.refreshHistory()
                            return
                        }
                        const text = djconnect.retryBusyAskDjQuestion()
                        if (text && djconnect.askDjBusy)
                            root.askDjPendingQuestion = text
                    }
                }
                GlassButton {
                    id: askDjDeleteUnconfirmedQuestion
                    objectName: "askDjDeleteUnconfirmedQuestion"
                    readonly property var target: djconnect.askDjUnconfirmedDeleteTarget
                    visible: askDjPanel.messageDeletionVisible && !!askDjPanel.contentDeletion.available && !!target.request_id
                    enabled: !askDjPanel.deleteOwner.busy
                    text: root.tr("session_content_delete_action")
                    iconName: "trash"
                    tint: BrandTheme.colors.danger
                    Layout.fillWidth: true
                    onClicked: {
                        if (askDjPanel.deleteOwner.beginContentDelete("request", target.session_id, target.request_id))
                            askDjContentDeletePanel.open()
                    }
                }
            }

            GlassCard {
                visible: askDjPanel.messageDeletionVisible && !!askDjPanel.contentDeletion.status_available
                Layout.fillWidth: true
                Text {
                    objectName: "askDjContentDeleteNotice"
                    text: askDjContentDeletePanel.statusText()
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.warning
                    font.pixelSize: 16
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                GlassButton {
                    objectName: "askDjContentDeleteStatus"
                    enabled: !djconnect.askDjBusy && !askDjPanel.deleteOwner.busy && !askDjPanel.contentDeletion.status_blocked
                    text: root.tr("session_delete_status_action")
                    Layout.fillWidth: true
                    onClicked: if (askDjPanel.deleteOwner.checkContentDeleteStatus()) askDjContentDeletePanel.open()
                }
            }

            Loader {
                visible: askDjPanel.helpOpen
                active: !root.lowMemoryProfile || askDjPanel.helpOpen
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(340, askDjPanel.height * 0.36)
                sourceComponent: AskDjExamples {
                    objectName: "askDjHelpPanel"
                    refreshContext: visible && askDjPanel.historyForeground && !askDjPanel.historyOffline
                        && (djconnect.demoMode || djconnect.musicBackendAvailable)
                        ? JSON.stringify([djconnect.language, djconnect.musicBackendId]) : ""
                    backend: djconnect
                    canChoose: askDjChatInput.enabled && askDjPanel.questionActionsReady && askDjChatInput.text === ""
                    onActivity: root.recordActivity()
                    onRefreshRequested: djconnect.openAskDjHelp()
                    onCloseRequested: askDjPanel.closeHelp()
                    onExampleChosen: entryId => djconnect.selectAskDjHelp(entryId, askDjPanel.draftEditRevision)
                    onSuggestionChosen: entryId => djconnect.selectAskDjSuggestion(entryId, askDjPanel.draftEditRevision)
                }
            }

            GlassSurface {
                id: chatOverlayBar
                objectName: "askDjChatBar"
                z: 2
                overlayChrome: true
                visible: !askDjPanel.searchOpen
                Layout.fillWidth: true
                Layout.preferredHeight: Math.max(66, Math.min(146, askDjChatInput.implicitHeight + 16))
                radius: 30; elevated: true

                RowLayout {
                    anchors.fill: parent; anchors.margins: 8
                    spacing: 8
                    ScrollView {
                        id: askDjComposeScroll
                        Layout.fillWidth: true; Layout.fillHeight: true
                        clip: true
                        contentWidth: availableWidth
                        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        ScrollBar.vertical: ScrollBar {
                            objectName: "askDjDraftScrollBar"
                            policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                            orientation: Qt.Vertical
                            interactive: true
                            width: 36
                            height: askDjComposeScroll.availableHeight
                            minimumSize: Math.min(1, 32 / height)
                            leftPadding: 13
                            rightPadding: 13
                            onPressedChanged: if (pressed) root.recordActivity()
                            onPositionChanged: if (pressed) root.recordActivity()
                        }
                        TextArea {
                            id: askDjChatInput
                            objectName: "askDjChatInput"
                            readonly property int maximumLength: 4000
                            property bool draftReady: false
                            width: askDjComposeScroll.availableWidth
                            rightPadding: Math.max(leftPadding, askDjComposeScroll.effectiveScrollBarWidth)
                            text: root.askDjDraft
                            textFormat: TextEdit.PlainText
                            wrapMode: TextEdit.Wrap
                            onTextChanged: {
                                if (text.length > maximumLength) {
                                    // Preserve the existing suffix when an insertion exceeds the limit.
                                    const next = text
                                    const previous = root.askDjDraft === next ? "" : root.askDjDraft
                                    let suffix = 0
                                    while (suffix < Math.min(previous.length, maximumLength)
                                            && next[next.length - suffix - 1] === previous[previous.length - suffix - 1])
                                        ++suffix
                                    let start = maximumLength - suffix
                                    let end = next.length - suffix
                                    const high = next.charCodeAt(start - 1)
                                    const low = next.charCodeAt(end)
                                    if (high >= 0xd800 && high <= 0xdbff) --start
                                    if (low >= 0xdc00 && low <= 0xdfff) ++end
                                    remove(start, end)
                                    return
                                }
                                if (!draftReady) return
                                askDjPanel.draftEditRevision += 1
                                askDjPanel.rememberDraftAnswerContext(text)
                                if (text !== root.askDjDraft) root.askDjDraft = text
                            }
                            Component.onCompleted: draftReady = true
                            enabled: djconnect.paired || djconnect.demoMode
                            placeholderText: root.tr("session_question_placeholder")
                            Accessible.name: placeholderText
                            font.pixelSize: 21
                            selectByMouse: true
                            background: GlassSurface { radius: 24; interactive: true; focused: askDjChatInput.activeFocus }
                            TapHandler { onTapped: askDjPanel.chatKeyboardOpen = true }
                            Keys.onPressed: function(event) {
                                if (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter) return
                                const modifiers = event.modifiers & (Qt.ControlModifier | Qt.MetaModifier | Qt.AltModifier | Qt.ShiftModifier)
                                if (modifiers && modifiers !== Qt.ControlModifier) return
                                event.accepted = true
                                if (!event.isAutoRepeat) askDjPanel.sendQuestion()
                            }
                        }
                    }
                    GlassButton {
                        objectName: "askDjHelpToggle"
                        iconName: "info"; tertiary: true
                        Accessible.name: root.tr("ask_dj_example_questions")
                        Layout.preferredWidth: 48; Layout.fillHeight: true
                        enabled: djconnect.paired || djconnect.demoMode
                        onClicked: {
                            if (askDjPanel.helpOpen) {
                                askDjPanel.closeHelp()
                            } else {
                                askDjPanel.chatKeyboardOpen = false
                                askDjPanel.helpOpen = true
                            }
                        }
                    }
                    GlassButton {
                        id: askDjSend
                        objectName: "askDjSend"
                        readonly property bool waiting: djconnect.askDjDestinationLoading
                            || (djconnect.askDjBusy && root.askDjPendingQuestion.length > 0)
                        iconName: waiting ? "" : "send"
                        Accessible.name: root.tr(waiting ? "loading" : "session_send")
                        primary: true
                        Layout.preferredWidth: 52; Layout.fillHeight: true
                        enabled: askDjPanel.questionActionsReady
                            && askDjChatInput.enabled && askDjChatInput.text.trim().length > 0
                        BrandBusyIndicator {
                            objectName: "askDjSendSpinner"
                            anchors.centerIn: parent
                            width: 26
                            height: 26
                            visible: running
                            running: askDjSend.waiting
                        }
                        onClicked: askDjPanel.sendQuestion()
                    }
                }
            }

            SearchKeyboardDock {
                visible: !askDjPanel.searchOpen && askDjPanel.chatKeyboardOpen
                Layout.fillWidth: true
                backend: djconnect
                target: askDjChatInput
                keyboardName: "askDjChatKeyboard"
                allowLineBreak: true
                submitIcon: "send"
                submitLabel: root.tr("session_send")
                onSubmitted: askDjPanel.sendQuestion()
                onDismissed: askDjPanel.chatKeyboardOpen = false
            }

            SearchKeyboardDock {
                visible: askDjPanel.searchOpen && askDjPanel.searchKeyboardOpen
                Layout.fillWidth: true
                backend: djconnect
                target: askDjSearchInput
                keyboardName: "askDjHistorySearchKeyboard"
                onEdited: askDjPanel.startSearchAtFirstMatch()
                onSubmitted: askDjPanel.submitSearch()
                onDismissed: askDjPanel.dismissSearchKeyboard()
            }
        }

    }

    Item {
        id: sessionPage
        anchors.fill: parent
        readonly property bool routeOpen: parent.visible && !root.aboutOpen
            && (root.activeScreen === "session" || root.activeScreen === "history" || root.activeScreen === "session-history")
        visible: routeOpen && !vibeScapeLoader.active
        z: 17
        AppBackground { visible: !root.usesPageBackdrop }
        SessionScreen {
            id: sharedSessionScreen
            anchors.fill: parent
            anchors.leftMargin: root.activeScreen === "history" && root.detailSideInset > 0 ? root.detailSideInset + 4 : 0
            anchors.rightMargin: anchors.leftMargin
            backend: djconnect
            routeOpen: sessionPage.routeOpen
            introductionNavigationTarget: bottomNav
            navigationBottomInset: root.navigationBottomInset
            trackInsightMoodSurface: trackInsightLoader.item && trackInsightLoader.item.canChooseSessionMood
                ? trackInsightLoader.item : null
            pollingAllowed: root.active && !root.screenBlanked && !root.splashVisible && !vibeScapeLoader.active
                && !djconnect.logsVisible && !djconnect.versionMismatchVisible
            vibeScapeActive: vibeScapeLoader.active
            vibeScapeAvailable: root.vibeScapeAllowed
            trackArtworkOverlayOpen: root.trackArtworkOpen
            historical: root.activeScreen === "history" || root.activeScreen === "session-history"
            currentHistory: root.activeScreen === "session-history"
            onExpandTrackArtwork: function(source) { root.openTrackArtwork(source) }
            onArtworkTransportActivated: if (root.trackArtworkControlsOpen) trackArtworkControlsTimer.restart()
            onPopupInputActivity: root.recordActivity()
            onOpenVibeScape: function(pickerTop) { root.openVibeScape(pickerTop) }
            onPairingRecoveryRequested: root.resetPairingConfirmOpen = true
            onStopDemoRequested: root.leaveDemoMode()
            onAskAboutSavedInChat: function(sessionId, entryId) {
                if (!djconnect.canAskAboutSavedEntry(sessionId, entryId)) return
                root.pendingAskDjSavedContext = {session_id: sessionId, entry_id: entryId}
                root.activeScreen = "askdj"
            }
            onNavigate: function(destination) {
                if (destination === "session-history" && root.activeScreen === "askdj"
                        && sharedSessionScreen.returnToAskDj && askDjLoader.item)
                    root.askDjHistoryReturnReading = askDjLoader.item.currentReadingAnchor()
                if (destination === "about") root.openAboutFrom(sharedSessionScreen.connectionControl)
                else if (destination === "about-ai-costs") root.openAboutAiCosts(sharedSessionScreen.connectionControl)
                else root.activeScreen = destination
            }
        }
    }

    Loader {
        id: gamesPinLoader
        objectName: "gamesPinLoader"
        readonly property bool needsPin: root.gamesOpen && !root.gamesUnlocked && !root.aboutOpen && !root.screenBlanked
            && !root.splashVisible && !djconnect.versionMismatchVisible && !djconnect.logsVisible
        property bool requested: false
        active: !root.lowMemoryProfile || requested
        onNeedsPinChanged: if (needsPin) requested = true
        sourceComponent: GamePinPopup {
            parent: root.contentItem
            translate: root.tr
            visible: gamesPinLoader.needsPin
            onUnlocked: root.gamesUnlocked = true
            onCancelled: root.activeScreen = "more"
            onActivity: root.recordActivity()
            onClosed: Qt.callLater(() => {
                if (!gamesPinLoader.needsPin) gamesPinLoader.requested = false
            })
        }
    }

    Loader {
        id: gamesLoader
        objectName: "gamesLoader"
        anchors.fill: parent
        z: 18
        readonly property bool visiting: root.gamesOpen
        property bool mounted: false
        property int selectedGame: 0
        active: !root.lowMemoryProfile || mounted
        onVisitingChanged: {
            if (visiting) mounted = true
            // Let the game stop its round and audio before releasing its scene.
            else Qt.callLater(() => {
                if (!visiting) mounted = false
            })
        }
        sourceComponent: GamesPanel {
            gameIndex: gamesLoader.selectedGame
            onGameIndexChanged: gamesLoader.selectedGame = gameIndex
            routeOpen: root.gamesOpen && root.gamesUnlocked && !root.aboutOpen
            foreground: root.active && !root.screenBlanked && !root.splashVisible
                && !djconnect.versionMismatchVisible && !djconnect.logsVisible
            onCloseRequested: root.activeScreen = "more"
            onActivity: root.recordActivity()
        }
    }

    GlassSurface {
        id: bottomNav
        objectName: "bottomNavigationOverlay"
        overlayChrome: true
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 20
        width: Math.min(parent.width - 40, 760)
        height: 92
        radius: height / 2
        border.color: BrandTheme.colors.surfaceRaised
        border.width: 1
        visible: routeVisible && !vibeScapeLoader.active
        readonly property bool routeVisible: !root.splashVisible && (djconnect.paired || djconnect.demoMode) && !djconnect.logsVisible && !djconnect.versionMismatchVisible
            && !(queuePanelLoader.item && queuePanelLoader.item.keyboardOpen)
            && !(playlistsPanelLoader.item && playlistsPanelLoader.item.keyboardOpen)
        z: 25

        RowLayout {
            anchors.fill: parent
            anchors.margins: 6
            spacing: 2
            Repeater {
                model: [
                    {screen: "session", key: "session_title", icon: "session"},
                    {screen: "queue", key: "queue", icon: "queue"},
                    {screen: "trackinsight", key: "track_insight", icon: "trackInsight"},
                    {screen: "discover", key: "music_discovery", icon: "discover"},
                    {screen: "more", key: "more", icon: "more"}
                ]
                NavButton {
                    required property var modelData
                    text: root.tr(modelData.key)
                    objectName: "appTab-" + modelData.screen
                    iconName: modelData.icon
                    currentTab: root.aboutOpen ? modelData.screen === "more" : root.activeScreen === modelData.screen
                        || (modelData.screen === "session" && root.activeScreen === "session-history")
                        || (modelData.screen === "more" && root.moreRouteOpen)
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    onClicked: {
                        if (currentTab) return
                        root.aboutOpen = false
                        root.activeScreen = modelData.screen
                        if (modelData.screen === "queue") djconnect.loadQueue()
                    }
                }
            }
        }
    }

    CompactPageLoader {
        visible: !root.splashVisible && !djconnect.paired && !djconnect.demoMode
        asynchronous: false
        z: 30
        sourceComponent: PairingPage {}
    }

    component PairingPage: Rectangle {
        id: pairingPanel
        objectName: "pairingPanel"
        color: BrandTheme.colors.background

        AppBackground {}
        ModalBlocker {}

        Flickable {
            id: pairingScroll
            objectName: "pairingScroll"
            anchors.fill: parent
            clip: true
            contentWidth: width
            contentHeight: Math.max(height, pairingContent.implicitHeight + 40)
            flickableDirection: Flickable.VerticalFlick
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
        }

        ColumnLayout {
            id: pairingContent
            parent: pairingScroll.contentItem
            anchors.centerIn: parent
            width: Math.min(parent.width - 40, 640)
            spacing: 14

            AppBanner { detailText: root.tr("tagline") }

            Text {
                text: root.tr("pairing_screen_title")
                color: BrandTheme.colors.muted
                font.pixelSize: 38
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                Layout.fillWidth: true
            }

            Text {
                text: root.tr("pairing_hint")
                color: BrandTheme.colors.muted
                font.pixelSize: 20
                font.bold: true
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                Layout.fillWidth: true
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 76
                radius: root.liquidGlassEnabled ? 16 : 8
                color: root.liquidGlassEnabled ? BrandTheme.alpha(BrandTheme.colors.surface, "70") : BrandTheme.alpha(BrandTheme.colors.surface, "55")
                border.width: root.liquidGlassEnabled ? 1 : 0
                border.color: "#48ffffff"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 3

                    Text {
                        text: root.tr("home_assistant")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17
                        font.bold: true
                        Layout.fillWidth: true
                    }

                    Text {
                        text: djconnect.haUrl.length ? djconnect.haUrl : "http://homeassistant.local:8123"
                        color: BrandTheme.colors.text
                        font.pixelSize: 22
                        font.bold: true
                        font.family: "monospace"
                        elide: Text.ElideMiddle
                        Layout.fillWidth: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 98
                radius: root.liquidGlassEnabled ? 16 : 8
                color: root.liquidGlassEnabled ? BrandTheme.alpha(BrandTheme.colors.surface, "70") : BrandTheme.alpha(BrandTheme.colors.surface, "55")
                border.width: root.liquidGlassEnabled ? 1 : 0
                border.color: "#48ffffff"

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 12

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4

                        Text {
                            text: root.tr("pairing_code")
                            color: BrandTheme.colors.muted
                            font.pixelSize: 18
                            font.bold: true
                            Layout.fillWidth: true
                        }

                        Text {
                            text: djconnect.pairingCode
                            textFormat: Text.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 36
                            font.bold: true
                            Layout.fillWidth: true
                        }
                    }

                    GlassButton {
                        objectName: "copyPairingCode"
                        readonly property string copyLabel: root.tr("copy_pairing_code")
                        iconName: "copy"; tertiary: true
                        Layout.preferredWidth: 56
                        Layout.preferredHeight: 56
                        Accessible.name: copyLabel
                        ToolTip.text: copyLabel
                        ToolTip.visible: hovered
                        enabled: djconnect.pairingCode.length > 0
                        onClicked: djconnect.copyPairingCode()
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 76
                radius: root.liquidGlassEnabled ? 16 : 8
                color: root.liquidGlassEnabled ? BrandTheme.alpha(BrandTheme.colors.surface, "70") : BrandTheme.alpha(BrandTheme.colors.surface, "55")
                border.width: root.liquidGlassEnabled ? 1 : 0
                border.color: "#48ffffff"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 3

                    Text {
                        text: root.tr("client_api_url")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 17
                        font.bold: true
                        Layout.fillWidth: true
                    }

                    Text {
                        text: djconnect.localApiUrl
                        color: BrandTheme.colors.text
                        font.pixelSize: 22
                        font.bold: true
                        font.family: "monospace"
                        elide: Text.ElideMiddle
                        Layout.fillWidth: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 72
                radius: root.liquidGlassEnabled ? 16 : 8
                color: root.liquidGlassEnabled ? BrandTheme.alpha(BrandTheme.colors.surface, "70") : root.moodColor("chip")
                border.width: root.liquidGlassEnabled ? 1 : 0
                border.color: "#48ffffff"

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 18
                    spacing: 18

                    LoadingSpinner {
                        running: pairingPanel.visible
                        implicitWidth: 38
                        implicitHeight: 38
                    }

                    Text {
                        text: root.tr("waiting_for_ha")
                        color: BrandTheme.colors.text
                        font.pixelSize: 22
                        font.bold: true
                        Layout.fillWidth: true
                    }
                }
            }

            GlassButton {
                id: startDemoButton
                objectName: "pairingStartDemo"
                text: root.tr("start_demo_mode")
                iconName: "play_circle"
                font.pixelSize: 22
                wrapText: true
                Layout.fillWidth: true
                Layout.minimumHeight: 54
                onClicked: djconnect.enterDemoMode()
            }

        }
    }

    CompactPageLoader {
        visible: !root.splashVisible && djconnect.pairingSuccessVisible
        asynchronous: false
        z: 34
        sourceComponent: PairingSuccessPage {}
    }

    component PairingSuccessPage: Rectangle {
        id: pairingSuccessPanel
        objectName: "pairingSuccessPanel"
        color: BrandTheme.colors.background

        AppBackground {}
        ModalBlocker {}

        ColumnLayout {
            anchors.centerIn: parent
            width: Math.min(parent.width - 40, 640)
            spacing: 28

            AppBanner { detailText: root.tr("tagline") }

            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 132
                Layout.preferredHeight: 132
                radius: 66
                color: BrandTheme.colors.success

                Canvas {
                    anchors.fill: parent
                    antialiasing: true
                    onPaint: {
                        var ctx = getContext("2d")
                        ctx.clearRect(0, 0, width, height)
                        ctx.strokeStyle = BrandTheme.colors.surface
                        ctx.lineWidth = 14
                        ctx.lineCap = "round"
                        ctx.lineJoin = "round"
                        ctx.beginPath()
                        ctx.moveTo(width * 0.28, height * 0.52)
                        ctx.lineTo(width * 0.44, height * 0.68)
                        ctx.lineTo(width * 0.72, height * 0.32)
                        ctx.stroke()
                    }
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 10

                Text {
                    text: root.tr("pairing_success_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 38
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    Layout.fillWidth: true
                }

                Text {
                    text: root.tr("pairing_success_message")
                    color: BrandTheme.colors.muted
                    font.pixelSize: 20
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    Layout.fillWidth: true
                }
            }

            PurpleButton {
                text: root.tr("start")
                primary: true
                font.pixelSize: 24
                Layout.fillWidth: true
                Layout.preferredHeight: 58
                onClicked: {
                    root.activeScreen = "session"
                    djconnect.startAfterPairing()
                }
            }
        }
    }

    Item {
        id: splashPanel
        objectName: "launchSplash"
        anchors.fill: parent
        opacity: root.splashVisible ? 1 : 0
        visible: opacity > 0
        z: 40
        readonly property bool animate: root.splashVisible && root.active && GlassStyle.awake && !GlassStyle.reduceMotion

        Behavior on opacity {
            NumberAnimation { duration: GlassStyle.reduceMotion ? 0 : root.motionStandard; easing.type: Easing.OutCubic }
        }

        Loader {
            anchors.fill: parent
            // Preserve the fade and input blocker. Compact only releases the
            // hidden startup artwork and controls after the fade completes.
            active: !root.lowMemoryProfile || root.splashVisible || splashPanel.opacity > 0
            sourceComponent: Item {
                SessionMoodCanvas { anchors.fill: parent; mood: ""; activeSession: false }
                ModalBlocker {}

                GlassCard {
                    id: launchCard
                    objectName: "launchCard"
                    anchors.centerIn: parent
                    width: Math.min(parent.width - 48, root.wallProfile ? 560 : 430)
                    height: implicitHeight
                    padding: root.wallProfile ? 30 : 23
                    spacing: root.wallProfile ? 24 : 17
                    background: GlassSurface { introduction: true; radius: root.wallProfile ? 48 : 34 }

                    AppBanner {
                        detailText: root.tr("tagline")
                        showCardBackground: false
                        compact: !root.wallProfile
                    }
                    SessionWelcomeArtwork {
                        objectName: "launchVinylArtwork"
                        Layout.alignment: Qt.AlignHCenter
                        Layout.preferredWidth: Math.min(launchCard.availableWidth, root.wallProfile ? 360 : 240)
                        Layout.preferredHeight: Layout.preferredWidth
                        animate: splashPanel.animate
                    }
                    Text {
                        objectName: "launchVersion"
                        text: "v" + djconnect.version
                        color: BrandTheme.colors.muted
                        font.pixelSize: root.wallProfile ? 19 : 15
                        font.weight: Font.DemiBold
                        horizontalAlignment: Text.AlignHCenter
                        Layout.fillWidth: true
                    }
                    LoadingSpinner {
                        objectName: "launchSpinner"
                        spokes: true
                        running: splashPanel.animate
                        implicitWidth: root.wallProfile ? 31 : 27
                        implicitHeight: implicitWidth
                        Layout.alignment: Qt.AlignHCenter
                        Accessible.role: Accessible.Indicator
                        Accessible.name: root.tr("startup_message")
                    }
                }
            }
        }
    }

    Rectangle {
        id: toast
        objectName: "appToast"
        anchors.top: parent.top
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.topMargin: 32
        width: Math.min(parent.width - 58, Math.max(300, toastText.implicitWidth + 112))
        height: Math.max(64, toastText.implicitHeight + 26)
        radius: height / 2
        border.color: "#b8ffffff"
        border.width: 2
        opacity: djconnect.toastVisible ? 1 : 0
        visible: opacity > 0
        z: djconnect.logsVisible && djconnect.toastIcon === "logs" ? logsPanel.z + 1 : 70
        y: djconnect.toastVisible ? 0 : -16
        scale: djconnect.toastVisible ? 1 : 0.94
        transformOrigin: Item.Top
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: root.liquidGlassEnabled ? "#bd" + root.moodColor("toastStart").slice(1) : root.moodColor("toastStart") }
            GradientStop { position: 0.52; color: root.liquidGlassEnabled ? "#a8" + root.moodColor("toastMid").slice(1) : root.moodColor("toastMid") }
            GradientStop { position: 1.0; color: root.liquidGlassEnabled ? "#ba" + root.moodColor("toastEnd").slice(1) : root.moodColor("toastEnd") }
        }

        Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 2
            height: 2
            radius: 2
            color: "#bfffffff"
            opacity: root.liquidGlassEnabled ? 0.72 : 0
        }

        Behavior on opacity { NumberAnimation { duration: root.motionFast; easing.type: Easing.OutCubic } }
        Behavior on y { NumberAnimation { duration: root.motionStandard; easing.type: Easing.OutBack } }
        Behavior on scale { NumberAnimation { duration: root.motionStandard; easing.type: Easing.OutBack } }

        SequentialAnimation on border.color {
            running: djconnect.toastVisible && root.wallProfile
            loops: Animation.Infinite
            ColorAnimation { to: BrandTheme.colors.muted; duration: 1200; easing.type: Easing.InOutSine }
            ColorAnimation { to: "#b8ffffff"; duration: 1200; easing.type: Easing.InOutSine }
        }

        Row {
            anchors.centerIn: parent
            spacing: 16

            MenuIcon {
                width: 28
                height: 28
                iconName: djconnect.toastIcon
                iconColor: BrandTheme.colors.text
                strokeWidth: 2.8
                anchors.verticalCenter: parent.verticalCenter
            }

            Text {
                id: toastText
                objectName: "appToastText"
                width: Math.min(root.width - 188, implicitWidth)
                anchors.verticalCenter: parent.verticalCenter
                text: djconnect.toastText
                color: BrandTheme.colors.text
                font.pixelSize: 24
                font.bold: true
                wrapMode: Text.NoWrap
                horizontalAlignment: Text.AlignLeft
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }
    }

    Loader {
        anchors.fill: parent
        readonly property bool updateRequired: !root.splashVisible && djconnect.versionMismatchVisible
        active: !root.lowMemoryProfile || updateRequired
        visible: updateRequired && !djconnect.logsVisible
        z: 60
        sourceComponent: VersionMismatchPage {}
        onLoaded: if (visible) item.focusUpdateControls()
    }

    component VersionMismatchPage: Rectangle {
        id: versionMismatchPanel
        objectName: "versionMismatchPanel"
        color: BrandTheme.alpha(BrandTheme.colors.background, "f2")
        onVisibleChanged: if (visible) focusUpdateControls()

        Shortcut {
            sequences: ["Tab", "Shift+Tab"]
            enabled: versionMismatchPanel.visible
            onActivated: versionMismatchPanel.focusUpdateControls()
        }

        function focusUpdateControls() {
            if (updateLogsButton.visible) updateLogsButton.forceActiveFocus()
            else forceActiveFocus()
        }

        ModalBlocker {}

        ColumnLayout {
            anchors.centerIn: parent
            width: Math.min(parent.width - 72, 560)
            spacing: 18

            Text {
                text: root.tr("version_mismatch_title")
                color: BrandTheme.colors.text
                font.pixelSize: 40
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                Layout.fillWidth: true
            }

            Text {
                text: djconnect.versionMismatchText
                color: BrandTheme.colors.muted
                font.pixelSize: 20
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                Layout.fillWidth: true
            }

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 12

                BrandBusyIndicator {
                    running: versionMismatchPanel.visible
                    implicitWidth: 34
                    implicitHeight: 34
                }

                Text {
                    text: root.tr("update_trying")
                    color: BrandTheme.colors.disabledText
                    font.pixelSize: 17
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 12

                PurpleButton {
                    id: updateLogsButton
                    visible: djconnect.logLevel !== "OFF"
                    text: root.tr("view_logs")
                    font.pixelSize: 18
                    Layout.fillWidth: true
                    onClicked: djconnect.showLogs()
                }
            }
        }
    }

    Rectangle {
        id: logsPanel
        anchors.fill: parent
        color: BrandTheme.colors.background
        visible: djconnect.logsVisible
        z: 80

        AppBackground { sessionCanvas: true }
        ModalBlocker {}
        Loader {
            anchors.fill: parent
            // Closed Logs has no retained selection or search; keep the outer
            // shell and blocker, but instantiate its controls only when needed.
            anchors.leftMargin: root.detailSideInset
            anchors.rightMargin: anchors.leftMargin
            active: !root.lowMemoryProfile || logsPanel.visible
            sourceComponent: LogsView {
                backend: djconnect
                confirmationOpen: root.clearLogsConfirmOpen
                findShortcutEnabled: root.active && !root.screenBlanked && !root.splashVisible
                onClearRequested: root.clearLogsConfirmOpen = true
                onInputActivity: root.recordActivity()
            }
        }
    }

    GlassSheet {
        id: musicDnaOptIn
        objectName: "musicDnaOptInSheet"
        property bool discoveryConsent: false
        property int profileRevision: -1
        readonly property bool currentProfile: profileRevision === djconnect.musicDnaContextRevision
        readonly property bool requestBusy: discoveryConsent ? djconnect.musicDiscoveryBusy : djconnect.musicDnaBusy
        readonly property bool verifyActivation: !discoveryConsent
            && djconnect.musicDnaConsentKnown && djconnect.musicDnaEnabled
        property bool activationPending: false
        property string activationError: ""
        z: 86
        onRequestBusyChanged: finishActivation()
        onClosed: {
            profileRevision = -1
            activationPending = false
            activationError = ""
        }

        function finishActivation() {
            if (!activationPending || requestBusy || !currentProfile) return
            activationPending = false
            const error = discoveryConsent ? djconnect.musicDiscoveryError : djconnect.musicDnaError
            if (djconnect.musicDnaConsentKnown && djconnect.musicDnaEnabled && !error
                    && (discoveryConsent || djconnect.musicDnaLoaded)) {
                if (!discoveryConsent) djconnect.rememberMusicDnaOptIn(profileRevision)
                close()
            } else activationError = error || root.tr("music_dna_profile_unavailable")
        }

        contentItem: ScrollView {
            id: optInScroll
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: optInScroll.availableWidth
                spacing: 22
                Item { Layout.preferredHeight: musicDnaOptIn.compact ? 0 : 22 }
                AppBanner {
                    Layout.fillWidth: true
                    Layout.maximumWidth: musicDnaOptIn.compact ? optInScroll.width - 40 : 900
                    Layout.alignment: Qt.AlignHCenter
                    detailText: root.tr("tagline")
                }
                IntroductionCard {
                    iconName: "heart"
                    title: root.tr("music_dna_opt_in_title")
                    message: root.tr("music_dna_opt_in_description")
                    compact: musicDnaOptIn.compact
                    centeredMessage: false
                    Layout.maximumWidth: musicDnaOptIn.compact ? optInScroll.width - 40 : 900
                    Layout.alignment: Qt.AlignHCenter

                    Text {
                        objectName: "musicDnaOptInDemoNotice"
                        visible: djconnect.demoMode
                        text: root.tr("music_dna_opt_in_demo")
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.muted
                        font.pixelSize: musicDnaOptIn.compact ? 17 : 20
                        font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    Repeater {
                        model: [
                            {icon: "trash", key: "music_dna_opt_in_erase"},
                            {icon: "settings", key: "music_dna_opt_in_turn_off"}
                        ]
                        RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: 12
                            FeatureIcon {
                                iconName: modelData.icon
                                iconColor: modelData.icon === "trash" ? BrandTheme.colors.actionDanger : BrandTheme.colors.text
                                Layout.preferredWidth: 22; Layout.preferredHeight: 22
                            }
                            Text {
                                text: root.tr(modelData.key)
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.text
                                font.pixelSize: musicDnaOptIn.compact ? 17 : 20
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                            }
                        }
                    }
                    Text {
                        objectName: "musicDnaOptInError"
                        visible: musicDnaOptIn.activationError.length > 0
                        text: musicDnaOptIn.activationError
                        textFormat: Text.PlainText
                        color: BrandTheme.colors.danger
                        font.pixelSize: musicDnaOptIn.compact ? 17 : 20
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    GlassButton {
                        objectName: "musicDnaConfirmEnable"
                        primary: true
                        text: root.tr(musicDnaOptIn.verifyActivation && musicDnaOptIn.activationError
                            ? "retry" : "music_dna_opt_in_accept")
                        iconName: "discover"
                        busy: musicDnaOptIn.activationPending
                        Layout.fillWidth: true
                        Layout.preferredHeight: musicDnaOptIn.compact ? 56 : 68
                        enabled: (djconnect.paired || djconnect.demoMode) && !djconnect.musicDnaBusy
                            && !djconnect.musicDiscoveryBusy && musicDnaOptIn.currentProfile && !busy
                        onClicked: {
                            if (!musicDnaOptIn.opened || !enabled) return
                            musicDnaOptIn.activationError = ""
                            musicDnaOptIn.activationPending = true
                            const discoveryConsent = musicDnaOptIn.discoveryConsent
                            const revision = musicDnaOptIn.profileRevision
                            if (discoveryConsent) djconnect.acceptMusicDiscoveryConsent(revision)
                            else if (musicDnaOptIn.verifyActivation) djconnect.loadMusicDna()
                            else djconnect.setMusicDnaEnabled(true, revision)
                            musicDnaOptIn.finishActivation()
                        }
                    }
                    GlassButton {
                        objectName: "musicDnaDeclineEnable"
                        foregroundColor: BrandTheme.colors.muted
                        font.pixelSize: musicDnaOptIn.compact ? 18 : 21
                        text: root.tr("music_dna_opt_in_not_now")
                        enabled: !musicDnaOptIn.activationPending
                        tertiary: true
                        Layout.fillWidth: true
                        onClicked: {
                            if (musicDnaOptIn.currentProfile) {
                                if (musicDnaOptIn.discoveryConsent) djconnect.rejectMusicDiscoveryConsent()
                                else djconnect.rememberMusicDnaOptIn(musicDnaOptIn.profileRevision)
                            }
                            musicDnaOptIn.close()
                        }
                    }
                }
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "clearLogsConfirmLoader"
        showing: root.clearLogsConfirmOpen
        sourceComponent: ClearLogsConfirmation {}
    }
    component ClearLogsConfirmation: GlassSheet {
        id: clearLogsConfirmPanel
        objectName: "clearLogsConfirmSheet"
        visible: root.clearLogsConfirmOpen
        z: 86

        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: clearLogsConfirmContent.implicitHeight + 44

            ColumnLayout {
                id: clearLogsConfirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("clear_logs_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    text: root.tr("clear_logs_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                DangerButton {
                    objectName: "confirmClearLogs"
                    text: root.tr("clear_logs")
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: {
                        root.clearLogsConfirmOpen = false
                        djconnect.clearLogs()
                    }
                }

                PurpleButton {
                    text: root.tr("cancel")
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: root.clearLogsConfirmOpen = false
                }
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "askDjClearConfirmLoader"
        showing: root.askDjClearConfirmOpen
        sourceComponent: AskDjClearConfirmation {}
    }
    component AskDjClearConfirmation: GlassSheet {
        id: askDjClearConfirmPanel
        visible: root.askDjClearConfirmOpen
        z: 86

        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: askDjClearConfirmContent.implicitHeight + 44

            ColumnLayout {
                id: askDjClearConfirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("ask_dj_clear_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    text: root.tr("ask_dj_clear_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                LoadingSpinner {
                    visible: djconnect.askDjBusy
                    running: visible
                    Layout.preferredWidth: 42
                    Layout.preferredHeight: 42
                    Layout.alignment: Qt.AlignHCenter
                }

                DangerButton {
                    objectName: "askDjClearConfirmButton"
                    text: root.tr("clear")
                    enabled: !djconnect.askDjBusy && (djconnect.demoMode || (djconnect.paired
                        && djconnect.backendAvailable && !djconnect.versionMismatchVisible))
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: djconnect.clearAskDjHistory(root.askDjClearConfirmationRevision)
                }

                PurpleButton {
                    text: root.tr("cancel")
                    enabled: !djconnect.askDjBusy
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    objectName: "askDjClearCancel"
                    onClicked: root.askDjClearConfirmOpen = false
                }
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "musicDnaClearConfirmLoader"
        showing: root.musicDnaClearConfirmOpen
        sourceComponent: MusicDnaClearConfirmation {}
    }
    component MusicDnaClearConfirmation: GlassSheet {
        id: musicDnaClearConfirmPanel
        objectName: "musicDnaClearConfirmPanel"
        visible: root.musicDnaClearConfirmOpen
        z: 86

        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: musicDnaClearConfirmContent.implicitHeight + 44

            ColumnLayout {
                id: musicDnaClearConfirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("music_dna_clear_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    objectName: "musicDnaClearConfirmMessage"
                    text: djconnect.demoMode ? root.tr("music_dna_clear_demo_message")
                        : root.tr("music_dna_clear_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                DangerButton {
                    objectName: "musicDnaClearConfirmAction"
                    text: root.tr("music_dna_clear")
                    visible: !djconnect.demoMode
                    enabled: djconnect.musicDnaEnabled && !djconnect.musicDnaBusy
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: {
                        root.musicDnaClearConfirmOpen = false
                        djconnect.clearMusicDna(root.musicDnaConfirmationRevision)
                    }
                }

                GlassButton {
                    objectName: "musicDnaKeepDemoProfile"
                    visible: djconnect.demoMode
                    text: root.tr("music_dna_keep_demo_profile")
                    primary: true
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: root.closeMusicDnaConfirmation()
                }

                PurpleButton {
                    text: root.tr("cancel")
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    objectName: "musicDnaClearCancel"
                    onClicked: root.musicDnaClearConfirmOpen = false
                }
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "musicDnaDisableConfirmLoader"
        showing: root.musicDnaDisableConfirmOpen
        sourceComponent: MusicDnaDisableConfirmation {}
    }
    component MusicDnaDisableConfirmation: GlassSheet {
        id: musicDnaDisableConfirmPanel
        visible: root.musicDnaDisableConfirmOpen
        z: 86

        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: musicDnaDisableConfirmContent.implicitHeight + 44

            ColumnLayout {
                id: musicDnaDisableConfirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("music_dna_disable_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    text: root.tr("music_dna_disable_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                DangerButton {
                    objectName: "musicDnaDisableConfirmAction"
                    text: root.tr("music_dna_disable")
                    enabled: djconnect.musicDnaEnabled && !djconnect.musicDnaBusy
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: {
                        root.musicDnaDisableConfirmOpen = false
                        djconnect.setMusicDnaEnabled(false, root.musicDnaConfirmationRevision)
                    }
                }

                PurpleButton {
                    text: root.tr("cancel")
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    objectName: "musicDnaDisableCancel"
                    onClicked: root.musicDnaDisableConfirmOpen = false
                }
            }
        }
    }

    component CompactConfirmationLoader: Loader {
        id: confirmation
        required property bool showing
        property bool requested: false
        active: !root.lowMemoryProfile || requested
        onShowingChanged: if (showing) requested = true
        Connections {
            target: confirmation.item
            function onClosed() {
                Qt.callLater(() => {
                    if (!confirmation.showing) confirmation.requested = false
                })
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "resetPairingConfirmLoader"
        showing: root.resetPairingConfirmOpen
        sourceComponent: ResetPairingConfirmation {}
    }
    component ResetPairingConfirmation: GlassSheet {
        id: resetPairingConfirmPanel
        objectName: "resetPairingConfirmPanel"
        visible: root.resetPairingConfirmOpen
        z: 84


        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: confirmContent.implicitHeight + 44

            ColumnLayout {
                id: confirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("reset_pairing_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    objectName: "resetPairingConfirmMessage"
                    text: root.tr("reset_pairing_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                DangerButton {
                    objectName: "resetPairingConfirmAction"
                    text: root.tr("reset_pairing")
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: {
                        root.resetPairingConfirmOpen = false
                        root.activeScreen = "session"
                        djconnect.resetPairing()
                    }
                }

                PurpleButton {
                    objectName: "resetPairingCancel"
                    text: root.tr("cancel")
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: root.resetPairingConfirmOpen = false
                }
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "settingsRebootConfirmLoader"
        showing: root.rebootConfirmOpen
        sourceComponent: RebootConfirmation {}
    }
    component RebootConfirmation: GlassSheet {
        id: rebootConfirmPanel
        visible: root.rebootConfirmOpen
        z: 84


        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: rebootConfirmContent.implicitHeight + 44

            ColumnLayout {
                id: rebootConfirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("reboot_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    text: root.tr("reboot_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                WarningButton {
                    text: root.tr("reboot_device")
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: {
                        root.rebootConfirmOpen = false
                        djconnect.rebootDevice()
                    }
                }

                PurpleButton {
                    objectName: "settingsRebootCancel"
                    text: root.tr("cancel")
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: root.rebootConfirmOpen = false
                }
            }
        }
    }

    CompactConfirmationLoader {
        objectName: "settingsShutdownConfirmLoader"
        showing: root.shutdownConfirmOpen
        sourceComponent: ShutdownConfirmation {}
    }
    component ShutdownConfirmation: GlassSheet {
        id: shutdownConfirmPanel
        visible: root.shutdownConfirmOpen
        z: 84


        GlassSurface {
            anchors.centerIn: parent
            width: Math.min(parent.width - 48, 520)
            introduction: true
            radius: 32
            border.width: 1

            implicitHeight: shutdownConfirmContent.implicitHeight + 44

            ColumnLayout {
                id: shutdownConfirmContent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 22
                spacing: 18

                Text {
                    text: root.tr("shutdown_confirm_title")
                    color: BrandTheme.colors.text
                    font.pixelSize: 28
                    font.bold: true
                    Layout.fillWidth: true
                }

                Text {
                    text: root.tr("shutdown_confirm_message")
                    color: BrandTheme.colors.text
                    font.pixelSize: 24
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }

                DangerButton {
                    objectName: "confirmSettingsShutdown"
                    text: root.tr("shutdown_device")
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: {
                        root.shutdownConfirmOpen = false
                        djconnect.shutdownDevice()
                    }
                }

                PurpleButton {
                    objectName: "settingsShutdownCancel"
                    text: root.tr("cancel")
                    font.pixelSize: 24
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    onClicked: root.shutdownConfirmOpen = false
                }
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        color: BrandTheme.colors.background
        visible: root.aboutOpen
        objectName: "aboutPanel"
        Shortcut {
            sequence: "Escape"
            enabled: root.edgeBackRoute === "about"
            onActivated: root.navigateEdgeBack("about")
        }
        z: 22
        readonly property bool aiCostsVisible: visible && root.active && !root.screenBlanked
        onAiCostsVisibleChanged: djconnect.setAboutAiCostsVisible(aiCostsVisible)
        onVisibleChanged: if (visible && aboutScrollLoader.item) aboutScrollLoader.item.scrollToStart()

        AppBackground { sessionCanvas: true }
        ModalBlocker {}

        PageToolbar {
            id: aboutToolbar
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 22
            anchors.leftMargin: root.detailSideInset + anchors.margins
            anchors.rightMargin: anchors.leftMargin
            title: root.tr("about")
            leadingGlass: false
            leading: [ AboutTextAction { id: aboutClose; objectName: "aboutClose"; text: root.tr("close"); Accessible.name: root.tr("close"); onClicked: root.aboutOpen = false } ]
        }

        Loader {
            id: aboutScrollLoader
            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
            anchors.top: aboutToolbar.bottom
            anchors.topMargin: 24
            anchors.leftMargin: root.detailSideInset + 24; anchors.rightMargin: anchors.leftMargin
            active: !root.lowMemoryProfile || root.aboutOpen
            // The outer shell still owns visibility and its existing costs
            // read gate. Only the closed compact scroll contents are released.
            sourceComponent: PageScrollView {
                id: aboutScroll
                bottomOverlay: root.navigationBottomInset + 22
                objectName: "aboutScroll"
                function scrollToStart() {
                    insetBounds.rewind()
                }
                function jumpToCosts() { positionCosts.restart() }
                Timer {
                    id: positionCosts
                    interval: 0
                    onTriggered: {
                        const view = aboutScroll.contentItem
                        if (!root.aboutOpen || !view || !aboutAiCostsCard.visible) return
                        aboutCostsHeading.forceActiveFocus(Qt.TabFocusReason)
                        const top = aboutAiCostsCard.mapToItem(view.contentItem, 0, 0).y
                        view.contentY = aboutScroll.insetBounds.clamp(top)
                    }
                }
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                contentWidth: availableWidth
                TapHandler {
                    onPressedChanged: if (pressed) root.recordActivity()
                }
                Connections {
                    target: aboutScroll.insetBounds.viewport
                    function onDraggingChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                    function onContentYChanged() {
                        if (target.dragging) root.recordActivity()
                    }
                }

                ColumnLayout {
                    width: Math.max(0, aboutScroll.availableWidth)
                    spacing: 18


                    AppBanner {
                        detailText: root.tr("tagline")
                    }

                    GlassCard {
                        Layout.fillWidth: true
                    AboutHeading {
                        text: root.tr("about_app_heading")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 20
                        font.bold: true
                        Layout.fillWidth: true
                    }

                    AboutFieldGrid {

                        AboutFieldLabel { text: root.tr("version") }
                        AboutValue {
                            objectName: "aboutAppVersion"
                            text: djconnect.version
                        }
                        AboutFieldLabel { text: root.tr("device_name") }
                        AboutValue {
                            objectName: "aboutDeviceName"
                            text: djconnect.deviceName
                        }
                        AboutFieldLabel { text: root.tr("website") }
                        AboutTextAction {
                            objectName: "aboutWebsiteLink"
                            text: "https://djconnect.dev"
                            Layout.alignment: Qt.AlignLeft
                            onClicked: Qt.openUrlExternally(text)
                        }
                        AboutFieldLabel { text: root.tr("updates") }
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.maximumWidth: 390
                            AboutTextAction {
                                objectName: "aboutCheckUpdates"
                                text: djconnect.updateCheckRunning ? root.tr("checking_updates") : root.tr("about_check_updates")
                                wrapText: true
                                textAlignment: Text.AlignLeft
                                Layout.fillWidth: true
                                enabled: !djconnect.updateCheckRunning
                                onClicked: djconnect.checkForUpdates()
                            }
                            AboutReadout {
                                objectName: "aboutUpdateCheckStatus"
                                visible: djconnect.updateCheckStatus.length > 0
                                text: visible ? root.tr(djconnect.updateCheckStatus) : ""
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: 17
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                            }
                        }
                        AboutFieldLabel {
                            text: root.tr("web_address")
                            visible: aboutWebPortal.visible
                        }
                        AboutValue {
                            id: aboutWebPortal
                            objectName: "aboutWebPortal"
                            text: djconnect.webPortalUrl
                            visible: text.length > 0
                        }
                        AboutFieldLabel { text: root.tr("about_device_id") }
                        TextEdit {
                            Accessible.name: text
                            objectName: "aboutDeviceId"
                            text: djconnect.deviceId
                            textFormat: TextEdit.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 18
                            Layout.fillWidth: true
                            wrapMode: TextEdit.Wrap
                            readOnly: true
                            selectByMouse: true
                            selectByKeyboard: true
                            onTextChanged: deselect()
                            onVisibleChanged: if (!visible) deselect()
                        }
                    }
                    }

                    GlassCard {
                        id: aboutConnectionCard
                        objectName: "aboutConnectionCard"
                        Layout.fillWidth: true
                    readonly property bool liveConnectionEligible: !djconnect.demoMode && djconnect.paired
                        && djconnect.backendAvailable && !djconnect.versionMismatchVisible
                    readonly property bool hasActiveAddress: djconnect.aboutConnectionOrigin.length > 0
                    readonly property bool hasConfirmedTransport: djconnect.aboutConnectionTransport.length > 0
                    readonly property string connectionFallback: djconnect.demoMode ? "about_connection_demo_type"
                        : !liveConnectionEligible ? "ha_address_inactive"
                        : !hasConfirmedTransport ? "ha_connection_unconfirmed" : ""
                    readonly property string connectionStatus: djconnect.demoMode ? "demo_mode"
                        : !djconnect.paired ? "not_connected_value"
                        : !djconnect.haUrl.trim().length ? "session_connection_address_missing"
                        : djconnect.versionMismatchVisible ? "version_mismatch_title"
                        : !djconnect.backendAvailable ? "ha_connection_unavailable"
                        : hasConfirmedTransport ? "connected" : "ha_connection_unconfirmed"
                    readonly property color connectionColor: connectionStatus === "connected" ? BrandTheme.colors.success
                        : connectionStatus === "ha_connection_unavailable" ? BrandTheme.colors.danger : BrandTheme.colors.muted
                    readonly property color routeColor: liveConnectionEligible && hasConfirmedTransport
                        ? connectionColor : BrandTheme.colors.muted
                    AboutHeading {
                        text: root.tr("about_connection_heading")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 20
                        font.bold: true
                        Layout.fillWidth: true
                    }

                    AboutFieldGrid {

                        AboutFieldLabel { text: root.tr("ha_connection_status") }
                        AboutReadout {
                            objectName: "aboutHaConnectionStatus"
                            readonly property string status: aboutConnectionCard.connectionStatus
                            text: root.tr(status)
                            textFormat: Text.PlainText
                            color: aboutConnectionCard.connectionColor
                            font.pixelSize: 20; Layout.fillWidth: true; wrapMode: Text.Wrap
                        }
                        AboutFieldLabel { text: root.tr("transport") }
                        AboutValue {
                            objectName: "aboutHaConnectionTransport"
                            text: root.tr(djconnect.demoMode ? "about_connection_demo_transport"
                                : aboutConnectionCard.connectionFallback || (djconnect.aboutConnectionTransport === "websocket_fast_path"
                                ? "about_connection_websocket" : djconnect.aboutConnectionTransport === "ha_transport_http"
                                ? "about_connection_http" : djconnect.aboutConnectionTransport))
                            valueColor: aboutConnectionCard.routeColor
                        }
                        AboutFieldLabel { text: root.tr("about_connection_server") }
                        TextEdit {
                            Accessible.name: text
                            objectName: "aboutActiveHaAddress"
                            text: djconnect.aboutConnectionOrigin || root.tr(aboutConnectionCard.liveConnectionEligible
                                ? "about_connection_route_unconfirmed" : "ha_address_inactive")
                            textFormat: TextEdit.PlainText
                            color: BrandTheme.colors.text
                            font.pixelSize: 18
                            Layout.fillWidth: true
                            wrapMode: TextEdit.Wrap
                            readOnly: true
                            selectByMouse: aboutConnectionCard.hasActiveAddress
                            selectByKeyboard: aboutConnectionCard.hasActiveAddress
                            onTextChanged: deselect()
                            onVisibleChanged: if (!visible) deselect()
                        }
                        AboutFieldLabel { text: root.tr("music") }
                        AboutReadout {
                            objectName: "aboutMusicBackendStatus"
                            readonly property string availability: djconnect.aboutMusicAvailability
                            text: {
                                if (availability === "unconfirmed") return root.tr("about_music_unconfirmed")
                                if (availability === "unavailable") return root.tr("music_backend_unavailable_state")
                                switch (djconnect.musicBackendId) {
                                case "spotify_direct": return root.tr("about_music_spotify_active")
                                case "music_assistant": return root.tr("about_music_assistant_active")
                                default: return root.tr("music_backend_available_state")
                                }
                            }
                            color: availability === "available" ? BrandTheme.colors.success
                                : availability === "unavailable" ? BrandTheme.colors.danger : BrandTheme.colors.muted
                            font.pixelSize: 20; font.bold: true; Layout.fillWidth: true; wrapMode: Text.Wrap
                        }
                    }
                    }

                    GlassCard {
                        id: aboutAiCostsCard
                        objectName: "aboutAiCosts"
                        Layout.fillWidth: true
                        readonly property var costs: djconnect.aboutAiCosts

                        AboutHeading {
                            id: aboutCostsHeading
                            text: root.tr("ai_costs_title")
                            color: BrandTheme.colors.muted
                            font.pixelSize: 20
                            font.bold: true
                        }
                        AboutReadout {
                            text: root.tr("ai_costs_period")
                            color: BrandTheme.colors.muted
                            font.pixelSize: 18
                            Layout.fillWidth: true
                            wrapMode: Text.Wrap
                        }
                        RowLayout {
                            visible: aboutAiCostsCard.costs.state !== "ready"
                            Layout.fillWidth: true
                            spacing: 10
                            BrandBusyIndicator {
                                objectName: "aboutAiCostsLoading"
                                visible: aboutAiCostsCard.costs.state === "loading"
                                running: visible
                                Layout.preferredWidth: 32
                                Layout.preferredHeight: 32
                                Accessible.ignored: true
                            }
                            AboutReadout {
                                text: root.tr("ai_costs_" + aboutAiCostsCard.costs.state)
                                color: BrandTheme.colors.text
                                font.pixelSize: 18
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                            }
                        }
                        Repeater {
                            model: aboutAiCostsCard.costs.state === "ready" ? aboutAiCostsCard.costs.rows : []
                            delegate: GridLayout {
                                id: costRow
                                objectName: "aboutAiCostsRow"
                                required property var modelData
                                readonly property bool compact: root.width < 900
                                columns: compact ? 1 : 2
                                columnSpacing: 16
                                rowSpacing: 2
                                Layout.fillWidth: true
                                AboutReadout {
                                    objectName: "aboutAiCostsChannel"
                                    text: root.tr("ai_costs_" + modelData.channel)
                                    color: BrandTheme.colors.text
                                    font.pixelSize: 18
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                }
                                ColumnLayout {
                                    spacing: 2
                                    Layout.fillWidth: true
                                    Layout.maximumWidth: costRow.compact ? Infinity : aboutScroll.availableWidth * 0.4
                                    AboutReadout {
                                        objectName: "aboutAiCostsAmount"
                                        text: typeof modelData.amount === "number"
                                            ? Number(modelData.amount).toLocaleCurrencyString(Qt.locale(djconnect.language), "€")
                                            : root.tr("ai_costs_unknown")
                                        color: BrandTheme.colors.text
                                        font.pixelSize: 18
                                        Layout.fillWidth: true
                                        horizontalAlignment: costRow.compact ? Text.AlignLeft : Text.AlignRight
                                        wrapMode: Text.Wrap
                                    }
                                    AboutReadout {
                                        objectName: "aboutAiCostsPartial"
                                        visible: typeof modelData.amount === "number" && modelData.partial === true
                                        text: root.tr("ai_costs_partial")
                                        color: BrandTheme.colors.muted
                                        font.pixelSize: 16
                                        Layout.fillWidth: true
                                        horizontalAlignment: costRow.compact ? Text.AlignLeft : Text.AlignRight
                                        wrapMode: Text.Wrap
                                    }
                                }
                            }
                        }
                    }

                    GlassCard {
                        Layout.fillWidth: true
                    AboutHeading {
                        text: root.tr("about_notices_heading")
                        color: BrandTheme.colors.muted
                        font.pixelSize: 20
                        font.bold: true
                        Layout.fillWidth: true
                    }

                    AboutFieldGrid {

                        AboutFieldLabel { text: root.tr("copyright") }
                        AboutReadout { text: "2026 Peter van Tol"; color: BrandTheme.colors.text; font.pixelSize: 20; Layout.fillWidth: true }
                        AboutFieldLabel { text: "GitHub" }
                        AboutTextAction {
                            objectName: "aboutSourceRepository"
                            text: "djconnect-music-dj/djconnect"
                            wrapText: true
                            textAlignment: Text.AlignLeft
                            Layout.fillWidth: true
                            Layout.maximumWidth: 390
                            onClicked: Qt.openUrlExternally("https://github.com/djconnect-music-dj/djconnect")
                        }
                    }
                    }
                }
            }
        }
    }

    Timer {
        id: trackArtworkDismissTimer
        interval: 5000
        onTriggered: root.trackArtworkOpen = false
    }
    Timer {
        id: trackArtworkControlsTimer
        interval: 5000
        onTriggered: root.trackArtworkControlsOpen = false
    }

    Loader {
        anchors.fill: parent
        z: 198
        active: root.trackArtworkOpen && root.trackArtworkViewOpen
        focus: active
        onLoaded: item.focusOverlay()
        sourceComponent: FocusScope {
            id: artworkOverlay
            objectName: "trackArtworkOverlay"
            readonly property bool playbackButtonsEnabled: !!sharedSessionScreen.state.playback_control.enabled
            onPlaybackButtonsEnabledChanged: {
                if (!playbackButtonsEnabled) Qt.callLater(restoreControlFocus)
            }
            function focusOverlay() {
                if (root.trackArtworkOpeningControl) closeArtworkButton.forceActiveFocus(Qt.PopupFocusReason)
                else forceActiveFocus()
            }
            function restoreControlFocus() {
                if (!root.trackArtworkOpen || !visible || activeControls().includes(root.activeFocusItem)) return
                const fallback = artworkControlsToggle.enabled ? artworkControlsToggle : closeArtworkButton
                fallback.forceActiveFocus(Qt.PopupFocusReason)
            }
            Connections {
                target: root
                function onTrackArtworkCanControlChanged() {
                    if (!root.trackArtworkCanControl) Qt.callLater(artworkOverlay.restoreControlFocus)
                }
                function onTrackArtworkControlsOpenChanged() {
                    if (!root.trackArtworkControlsOpen) Qt.callLater(artworkOverlay.restoreControlFocus)
                }
            }
            function activeControls() {
                const playback = artworkTransportLoader.item
                return [closeArtworkButton, artworkControlsToggle]
                    .concat(playback ? playback.artworkFocusOrder : [], [expandedSource.spotifyFocusTarget])
                    .filter(control => control.visible && control.enabled && control.activeFocusOnTab)
            }
            function moveControlFocus(backward) {
                const targets = activeControls()
                const index = targets.indexOf(root.activeFocusItem)
                const next = index < 0 ? (backward ? targets.length - 1 : 0)
                    : (index + (backward ? -1 : 1) + targets.length) % targets.length
                if (targets[next]) targets[next].forceActiveFocus(backward ? Qt.BacktabFocusReason : Qt.TabFocusReason)
            }
            Shortcut { sequence: "Tab"; onActivated: moveControlFocus(false) }
            Shortcut { sequence: "Shift+Tab"; onActivated: moveControlFocus(true) }
            Keys.onEscapePressed: {
                if (root.trackArtworkControlsOpen) {
                    root.dismissTrackArtworkControls()
                    artworkControlsToggle.forceActiveFocus(Qt.PopupFocusReason)
                } else {
                    root.trackArtworkOpen = false
                }
            }

            Rectangle {
                anchors.fill: parent
                color: BrandTheme.alpha(BrandTheme.colors.background, "ee")
            }
            ModalBlocker {
                onClicked: function(mouse) {
                    if (mouse.button === Qt.LeftButton && root.trackArtworkControlsOpen)
                        root.dismissTrackArtworkControls()
                }
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 20
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    Item { Layout.fillWidth: true }
                    GlassButton {
                        id: closeArtworkButton
                        objectName: "closeTrackArtwork"
                        iconName: "close"
                        Accessible.name: root.tr("close")
                        onClicked: root.trackArtworkOpen = false
                    }
                }

                Item {
                    id: artworkArea
                    Layout.fillWidth: true
                    Layout.fillHeight: true

                    Column {
                        id: artworkColumn
                        anchors.centerIn: parent
                        width: parent.width
                        spacing: 12

                        GlassSurface {
                            id: expandedArtworkCard
                            readonly property int artworkInset: 10
                            readonly property real artworkRadius: radius - artworkInset
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: Math.max(0, Math.min(artworkArea.width,
                                artworkArea.height - expandedTitle.height - artworkColumn.spacing
                                - (expandedCredits.visible ? expandedCredits.height + artworkColumn.spacing : 0)))
                            height: width
                            radius: 28
                            elevated: true

                            VinylPlaceholder {
                                objectName: "expandedTrackArtworkPlaceholder"
                                anchors.fill: parent
                                anchors.margins: expandedArtworkCard.artworkInset
                                radius: expandedArtworkCard.artworkRadius
                                visible: !roundedArtwork.contentPainted
                            }
                            Image {
                                id: expandedArt
                                objectName: "expandedTrackArtwork"
                                anchors.fill: parent
                                anchors.margins: expandedArtworkCard.artworkInset
                                source: root.sessionTrackArtwork ? sharedSessionScreen.trackArtworkSource : djconnect.imageUrl
                                sourceSize.width: width
                                sourceSize.height: height
                                asynchronous: true
                                retainWhileLoading: false
                                fillMode: Image.PreserveAspectCrop
                                opacity: 0
                                visible: status === Image.Ready
                            }
                            Canvas {
                                id: roundedArtwork
                                objectName: "expandedTrackArtworkCanvas"
                                anchors.fill: expandedArt
                                visible: expandedArt.visible
                                property url artworkSource: expandedArt.source
                                property url loadedSource
                                property bool contentPainted: false
                                function loadArtwork() {
                                    contentPainted = false
                                    if (!available) return
                                    if (loadedSource.toString().length) unloadImage(loadedSource)
                                    loadedSource = artworkSource
                                    if (loadedSource.toString().length) loadImage(loadedSource, Qt.size(width, height))
                                    requestPaint()
                                }
                                onAvailableChanged: loadArtwork()
                                onArtworkSourceChanged: loadArtwork()
                                onImageLoaded: requestPaint()
                                onVisibleChanged: if (visible) requestPaint()
                                onPaint: {
                                    const ctx = getContext("2d")
                                    ctx.clearRect(0, 0, width, height)
                                    if (!expandedArt.visible || !isImageLoaded(loadedSource)) return
                                    const radius = Math.min(expandedArtworkCard.artworkRadius, width / 2, height / 2)
                                    ctx.save()
                                    ctx.beginPath()
                                    ctx.roundedRect(0, 0, width, height, radius, radius)
                                    ctx.clip()
                                    const artWidth = expandedArt.paintedWidth
                                    const artHeight = expandedArt.paintedHeight
                                    ctx.drawImage(loadedSource, (width - artWidth) / 2, (height - artHeight) / 2,
                                                  artWidth, artHeight)
                                    ctx.restore()
                                    contentPainted = true
                                }
                            }
                            Rectangle {
                                objectName: "trackArtworkControlsShade"
                                anchors.fill: parent
                                anchors.margins: expandedArtworkCard.artworkInset
                                radius: expandedArtworkCard.artworkRadius
                                visible: root.trackArtworkCanControl && root.trackArtworkControlsOpen
                                color: "#80000000"
                            }
                            Button {
                                id: artworkControlsToggle
                                objectName: "trackArtworkControlsToggle"
                                anchors.fill: parent
                                enabled: root.trackArtworkCanControl
                                Accessible.name: root.tr("session_playback_controls")
                                contentItem: Item {}
                                background: Rectangle {
                                    color: "transparent"
                                    radius: expandedArtworkCard.radius
                                    border.width: artworkControlsToggle.visualFocus ? 2 : 0
                                    border.color: BrandTheme.colors.focus
                                }
                                onClicked: {
                                    if (root.trackArtworkControlsOpen) root.dismissTrackArtworkControls()
                                    else root.revealTrackArtworkControls()
                                }
                            }
                            Loader {
                                id: artworkTransportLoader
                                anchors.centerIn: parent
                                width: parent.width - 20
                                height: parent.height - 20
                                active: root.trackArtworkCanControl && root.trackArtworkControlsOpen
                                sourceComponent: sharedSessionScreen.artworkTransportControls
                                onLoaded: item.refreshFocusFallback = artworkControlsToggle
                            }
                        }

                        Text {
                            id: expandedTitle
                            objectName: "expandedTrackTitle"
                            width: parent.width
                            text: root.sessionTrackArtwork
                                ? (sharedSessionScreen.state.playback.title || "").trim() || root.tr("session_track_title_unknown")
                                : djconnect.title
                            textFormat: Text.PlainText
                            Accessible.role: Accessible.Heading
                            Accessible.name: text
                            color: BrandTheme.colors.text
                            font.pixelSize: root.wallProfile ? 42 : 32
                            font.bold: true
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.Wrap
                            maximumLineCount: 2
                            elide: Text.ElideRight
                        }

                        RowLayout {
                            id: expandedCredits
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: expandedArtist.visible ? parent.width : expandedSource.implicitWidth
                            visible: expandedArtist.text.length > 0 || expandedSource.visible
                            Item {
                                visible: expandedArtist.visible && expandedSource.visible
                                Layout.preferredWidth: expandedSource.implicitWidth
                            }
                            Text {
                                id: expandedArtist
                                objectName: "expandedTrackArtist"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                visible: text.length > 0
                                text: root.sessionTrackArtwork ? sharedSessionScreen.state.playback.artist || "" : djconnect.artist
                                textFormat: Text.PlainText
                                color: BrandTheme.colors.muted
                                font.pixelSize: root.wallProfile ? 30 : 24
                                horizontalAlignment: Text.AlignHCenter
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                            }
                            SessionAttribution {
                                id: expandedSource
                                objectName: "expandedTrackSource"
                                visible: requiresSpotify && ready
                                requiresSpotify: root.sessionTrackArtwork && !!sharedSessionScreen.state.playback.requires_spotify_attribution
                                spotifyURL: requiresSpotify ? sharedSessionScreen.state.playback.source_url || "" : ""
                            }
                        }
                    }
                }
            }
        }
    }

    Rectangle {
        id: djResponseOverlay
        anchors.centerIn: parent
        width: Math.min(parent.width - 52, 620)
        height: Math.min(parent.height - 120, Math.max(260, djResponseText.implicitHeight + 112))
        radius: 8
        color: BrandTheme.alpha(BrandTheme.colors.surface, "cc")
        border.color: BrandTheme.alpha(BrandTheme.colors.muted, "80")
        border.width: 1
        visible: opacity > 0
        opacity: djconnect.djResponseVisible && !root.splashVisible ? 1 : 0
        z: 190

        Behavior on opacity { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }

        ModalBlocker {}

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 24
            spacing: 16

            AppBanner {
                Layout.fillWidth: true
                detailText: root.tr("dj_response")
                dense: true
            }

            Text {
                id: djResponseText
                text: djconnect.djResponseText
                color: BrandTheme.colors.text
                font.pixelSize: 34
                font.bold: true
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                style: Text.Raised
                styleColor: "#aa000000"
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
        }

        TapHandler {
            onTapped: djconnect.clearDjResponse()
        }
    }

    Component.onCompleted: {
        djconnect.edgeBackGesture.observe(root)
        djconnect.observeWindowKeyboard(root)
    }
    onEdgeBackRouteChanged: djconnect.edgeBackGesture.cancel()
    Connections {
        target: djconnect.edgeBackGesture
        function onBackRequested(route) { root.navigateEdgeBack(route) }
    }
    Connections {
        target: djconnect
        function onKeyboardActivityRequested() {
            if (root.active && !root.screenBlanked && !root.splashVisible)
                root.recordActivity()
        }
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        propagateComposedEvents: true
        z: 199
        enabled: !root.screenBlanked
        onPressed: function(mouse) {
            root.recordActivity()
            mouse.accepted = false
        }
    }

    Rectangle {
        id: brightnessOverlay
        anchors.fill: parent
        color: "#000000"
        opacity: root.screenBlanked ? 1 : root.brightnessOverlayOpacity
        visible: opacity > 0
        z: 200
        property bool capturePending: false
        property int captureAttemptsRemaining: 0

        function beginCapture() {
            captureRetry.stop()
            capturePending = false
            captureAttemptsRemaining = 4
        }

        function captureWindow() {
            if (captureAttemptsRemaining <= 0) return
            if (brightnessFade.running) {
                capturePending = true
                return
            }
            capturePending = false
            captureAttemptsRemaining -= 1
            if (djconnect.saveWindowScreenshot(root)) {
                captureAttemptsRemaining = 0
            } else if (captureAttemptsRemaining > 0) {
                captureRetry.restart()
            }
        }

        Timer {
            id: captureRetry
            interval: 400
            onTriggered: brightnessOverlay.captureWindow()
        }

        Behavior on opacity {
            NumberAnimation {
                id: brightnessFade
                duration: 450
                onRunningChanged: if (!running && brightnessOverlay.capturePending)
                    Qt.callLater(brightnessOverlay.captureWindow)
            }
        }
    }

    Popup {
        id: screenWakeOverlay
        parent: Overlay.overlay
        popupType: Popup.Item
        x: 0; y: 0; z: 1000
        width: parent ? parent.width : 0
        height: parent ? parent.height : 0
        padding: 0
        modal: true
        dim: false
        closePolicy: Popup.NoAutoClose
        visible: root.screenBlanked
        background: Rectangle { color: "#000000" }
        contentItem: MouseArea {
            acceptedButtons: Qt.AllButtons
            onClicked: function(mouse) {
                root.wakeDisplay()
                if (mouse.button === Qt.LeftButton)
                    Qt.callLater(function() {
                        if (!root.screenBlanked)
                            root.showTrackArtwork(sharedSessionScreen.trackArtworkAvailable, true)
                    })
            }
        }
    }
}
