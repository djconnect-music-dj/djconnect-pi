import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import "BrandTheme.js" as BrandTheme

GlassCard {
    id: historyCard
    required property var entry
    required property var translate
    property string dateText: ""
    property string confirmationMood: ""
    property bool selectionAvailable: false
    property bool selectionBusy: false
    property bool explorationAvailable: false
    property bool feedbackAvailable: false
    property bool draftAvailable: false
    property bool draftEnabled: false
    property var playbackChoices: []
    property bool playbackChoiceEnabled: false
    property string playbackChoiceSending: ""
    property bool playbackChoiceIsOutput: false
    property string playbackQueueSourceUrl: ""
    function firstPlaybackChoice() { return retainedPlaybackChoices.itemAt(0) }
    property bool musicOriginDiscoveryAvailable: false
    property bool savedPhotoAvailable: false
    property var savedPhoto: ({})
    property bool compactPhoto: false
    property bool lowMemoryPhoto: false
    property var entryArtwork: ({})
    property bool deletionAvailable: false
    property Item copyHost
    property Menu copyMenu
    property bool copyAllowed: false
    property string copyScope: ""
    property string flowDeletionScope: ""
    property Item flowSurface: null
    trailingRevealWidth: deleteAction.revealWidth
    background: GlassSurface {
        border.color: "#38FFFFFF"
        transform: Translate { x: -historyCard.trailingRevealWidth }
    }
    signal deleteEntry(string sessionId, string entryId)
    readonly property bool attributionReady: historySources.ready
    property alias bodyItem: retainedBody
    signal askAbout(string sessionId, string entryId)
    signal tellMore(string sessionId, string entryId)
    signal discoverOriginal(string sessionId, string entryId)
    signal savedPhotoRequested(string sessionId, string entryId, string photoId)
    signal savedPhotoDetailsRequested(Item frame)
    signal entryArtworkRequested(string sessionId, string entryId)
    signal feedbackRequested(string sessionId, string entryId)
    signal draftRequested(string sessionId, string entryId, string turnId, string displayedText)
    signal playbackChoiceRequested(string entryId, string actionId)
    // Retained artwork is displayed in a box of at most 100 logical pixels.
    // Request just enough decoded pixels for the display, not the full cover.
    readonly property int thumbnailDecodePixels: Math.min(256, Math.ceil(128 * Math.max(1, Screen.devicePixelRatio)))
    readonly property size thumbnailDecodeSize: {
        const w = historyCard.entryArtwork.width
        const h = historyCard.entryArtwork.height
        if (!(w > 0 && h > 0)) return Qt.size(0, 0)
        const scale = Math.min(1, historyCard.thumbnailDecodePixels / Math.max(w, h))
        return Qt.size(Math.max(1, Math.floor(w * scale)), Math.max(1, Math.floor(h * scale)))
    }
    readonly property bool sourceWithdrawn: entry.state === "source_withdrawn"
    readonly property bool conversationMenu: !!flowDeletionScope
        && ["conversation_user", "conversation_dj"].includes(entry.kind)
    onEntryChanged: if (deleteAction) deleteAction.dismiss()
    readonly property var musicOrigin: entry.music_origin_display || ({})
    readonly property var impression: entry.live_impression_display || ({})
    property string expandedImpressionId: ""
    readonly property bool impressionExpanded: expandedImpressionId.length > 0
        && expandedImpressionId === entry.entry_id
    readonly property bool canAsk: !sourceWithdrawn && selectionAvailable && historySources.ready
    function askAboutEntry() {
        if (canAsk && !selectionBusy) askAbout(entry.session_id, entry.entry_id)
    }
    readonly property bool contributionArtworkAvailable: visible && !sourceWithdrawn && entry.kind === "dj_moment"
        && ["cover", "contextual_artist"].includes(entryArtwork.role) && !!entryArtwork.source && !!entryArtwork.source_url
    readonly property bool settingsConfirmation: !sourceWithdrawn && entry.kind === "dj_moment"
        && entry.archive_basis === "runtime_accepted_settings_v1"
    readonly property var played: entry.historical_playback || {}
    readonly property bool canExplore: !sourceWithdrawn && historySources.ready && explorationAvailable
        && ["dj_moment", "playback_observed", "conversation_dj"].includes(entry.kind)
        && [entry.text, played.title, played.artist, played.album].some(value => !!String(value || "").trim())
    component ContributionTap: TapHandler {
        enabled: (historyCard.canAsk || historyCard.canExplore) && !historyCard.selectionBusy
            && ["dj_moment", "playback_observed", "conversation_dj"].includes(historyCard.entry.kind)
        onTapped: historyCard.canExplore
            ? historyCard.tellMore(historyCard.entry.session_id, historyCard.entry.entry_id) : historyCard.askAboutEntry()
    }
    component PlaybackField: SessionCopyableText {
        visible: text.length > 0
        copyHost: historyCard.copyHost
        copyMenu: historyCard.copyMenu
        copyAllowed: visible && historyCard.copyAllowed && !historyCard.sourceWithdrawn && historySources.ready
        copyScope: historyCard.copyScope
        color: BrandTheme.colors.muted
        wrapMode: TextEdit.WordWrap
        ContributionTap {}
    }
    component RetainedCover: Loader {
        id: coverLoader
        required property string frameName
        required property string imageName
        required property bool admitted
        visible: active && admitted && item && item.ready
        sourceComponent: GlassArtworkFrame {
            objectName: coverLoader.frameName
            readonly property bool ready: coverImage.status === Image.Ready
            Image {
                id: coverImage
                objectName: coverLoader.imageName
                anchors.fill: parent
                sourceSize: historyCard.thumbnailDecodeSize
                source: coverLoader.admitted ? historyCard.entryArtwork.source : ""
                cache: false
                asynchronous: true
                retainWhileLoading: false
                smooth: true
                fillMode: Image.PreserveAspectFit
                Accessible.name: visible ? (historyCard.entryArtwork.alt || "") : ""
                Accessible.role: Accessible.Graphic
            }
        }
    }
    component RetainedAction: Loader {
        id: actionLoader
        required property string buttonName
        required property string labelKey
        property string actionIcon: "chat"
        signal requested()
        visible: active
        Layout.preferredWidth: 44; Layout.preferredHeight: 44
        Layout.alignment: Qt.AlignTop
        function trigger() {
            if (visible && enabled && item) requested()
        }
        sourceComponent: GlassButton {
            objectName: actionLoader.buttonName
            iconName: actionLoader.actionIcon
            tertiary: true
            padding: 0
            Accessible.name: historyCard.translate(actionLoader.labelKey)
            ToolTip.text: Accessible.name
            ToolTip.visible: hovered
            onClicked: actionLoader.trigger()
        }
    }
    component ScopedEntryButton: GlassButton {
        readonly property string requestScope: JSON.stringify([historyCard.copyScope, historyCard.entry.session_id, historyCard.entry.entry_id])
        property string pressedScope: ""
        signal entryRequested(string sessionId, string entryId)

        onPressed: pressedScope = requestScope
        onRequestScopeChanged: pressedScope = ""
        onEnabledChanged: if (!enabled) pressedScope = ""
        onCanceled: pressedScope = ""
        onClicked: {
            const scope = pressedScope
            pressedScope = ""
            if (scope && scope === requestScope) entryRequested(historyCard.entry.session_id, historyCard.entry.entry_id)
        }
    }
    component RetainedAskButton: RetainedAction {
        active: parent.visible && historyCard.canAsk
        enabled: !historyCard.selectionBusy
        buttonName: "sessionRetainedAskAbout"
        labelKey: "session_ask_about"
        onRequested: historyCard.askAboutEntry()
    }
    readonly property bool playbackRow: entry.kind === "playback_observed" && !sourceWithdrawn
    Layout.fillWidth: true
    RowLayout {
        Layout.fillWidth: true
        visible: !historyCard.playbackRow
        spacing: historyCard.compactPhoto ? 10 : 18
        RetainedCover {
            id: contributionFrame
            active: entry.kind === "dj_moment"
            admitted: historyCard.contributionArtworkAvailable && historySources.ready
            frameName: "sessionRetainedContributionArtworkFrame"
            imageName: "sessionRetainedContributionArtwork"
            Layout.preferredWidth: 104 * (entryArtwork.width || 1) / Math.max(entryArtwork.width || 1, entryArtwork.height || 1)
            Layout.preferredHeight: 104 * (entryArtwork.height || 1) / Math.max(entryArtwork.width || 1, entryArtwork.height || 1)
            Layout.alignment: Qt.AlignLeft
        }
        Loader {
            active: historySources.ready && !historyCard.sourceWithdrawn && !contributionFrame.visible
                && entry.kind === "dj_moment" && !historyCard.settingsConfirmation
                && entry.music_announcement_display !== true
                && !["dj_bulletin", "live_impression"].includes(entry.moment_type)
            visible: active
            Layout.preferredWidth: historyCard.compactPhoto ? 36 : 44
            Layout.preferredHeight: Layout.preferredWidth
            Layout.alignment: Qt.AlignTop
            sourceComponent: Image {
                objectName: "sessionRetainedContributionAvatar"
                source: "djconnect-in-app-avatar.svg"
                sourceSize: Qt.size(64, 64)
                fillMode: Image.PreserveAspectFit
                Accessible.ignored: true
            }
        }
        ColumnLayout {
            id: contributionDetails
            Layout.fillWidth: true
            Layout.minimumWidth: 0
        }
    }
    RowLayout {
        parent: contributionDetails
        visible: historySources.ready && !historyCard.playbackRow
        Layout.fillWidth: true
        spacing: 8
        Loader {
            active: !historyCard.sourceWithdrawn && entry.kind === "dj_moment"
            visible: active
            Layout.fillWidth: true
            sourceComponent: SessionContributionHeading {
                iconName: entry.music_announcement_display === true ? "megaphone" : "sparkles"
                label: historyCard.translate(entry.music_announcement_display === true
                    ? "session_music_announcement" : "session_dj_contribution")
            }
        }
        Text {
            visible: historyCard.sourceWithdrawn || entry.kind !== "dj_moment"
            text: historyCard.sourceWithdrawn ? historyCard.translate("session_unavailable_contribution") : entry.kind === "playback_observed" ? historyCard.translate("session_history_playback") : entry.kind === "conversation_user" ? historyCard.translate("session_you") : entry.kind === "conversation_dj" ? historyCard.translate("session_dj") : entry.kind === "dj_silence" ? historyCard.translate("session_silence") : entry.kind === "dj_publication" ? historyCard.translate("session_unavailable_contribution") : entry.summary || historyCard.translate("session_title")
            color: BrandTheme.colors.text; font.pixelSize: 24; font.bold: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; Layout.fillWidth: true
        }
        RetainedAskButton {}
        RetainedAction {
            id: useAsDraft
            readonly property string body: retainedBody.text
            active: parent.visible && historyCard.draftAvailable && !historyCard.sourceWithdrawn && retainedBody.hasBody
                && ((entry.kind === "conversation_user" && entry.role === "user")
                    || (entry.kind === "conversation_dj" && entry.role === "assistant"))
                && (entry.input_type === "text" || entry.input_type === "voice") && !!entry.turn_id
                && body.trim().length > 0 && body.trim().length <= 4000
            enabled: historyCard.draftEnabled
            buttonName: "sessionRetainedConversationUseAsDraft"
            labelKey: "ask_dj_use_as_draft"
            actionIcon: "text_cursor"
            onRequested: historyCard.draftRequested(entry.session_id, entry.entry_id, entry.turn_id, body)
        }
        RetainedAction {
            id: reportReply
            active: parent.visible && historyCard.feedbackAvailable && historySources.ready && !historyCard.sourceWithdrawn
                && entry.kind === "conversation_dj" && entry.role === "assistant" && !!entry.turn_id
                && !!String(entry.text || "").trim()
            buttonName: "sessionReplyFeedback"
            labelKey: "ask_dj_feedback_title"
            onRequested: historyCard.feedbackRequested(entry.session_id, entry.entry_id)
        }
    }
    // Ordinary Flow replies do not need the optional provenance widgets or
    // photo controls. Instantiate them only when their original gates are true.
    Loader {
        parent: contributionDetails
        active: historySources.ready && !historyCard.sourceWithdrawn && !!historyCard.musicOrigin.relation_key
        visible: active
        Layout.fillWidth: true
        sourceComponent: MusicOriginDetails {
            origin: historyCard.musicOrigin
            translate: historyCard.translate
        }
    }
    LiveImpressionLayout {
        id: savedImpressionLayout
        parent: historyCard.playbackRow ? historyCard.contentItem : contributionDetails
        objectName: "sessionSavedImpressionLayout"
        artwork: savedImpressionArtwork
        Loader {
            id: savedImpressionArtwork
            objectName: "sessionSavedImpressionArtworkColumn"
            readonly property var photoIds: historySources.ready && !historyCard.sourceWithdrawn
                && historyCard.savedPhotoAvailable && !!historyCard.impression.lead
                ? entry.live_impression_photo_ids || [] : []
            active: historySources.ready && !historyCard.sourceWithdrawn && !!historyCard.impression.lead
                && (photoIds.length > 0 || !!historyCard.savedPhoto.status)
            visible: active
            Layout.fillWidth: true
            Layout.maximumWidth: savedImpressionLayout.artworkMaximumWidth
            Layout.alignment: Qt.AlignTop
            sourceComponent: ColumnLayout {
                spacing: 8
                LiveImpressionPhoto {
                    id: savedImpressionFrame
                    photo: historySources.ready && !historyCard.sourceWithdrawn ? historyCard.savedPhoto : ({})
                    namePrefix: "historyLiveImpression"
                    detailsLabel: historyCard.translate("live_impression_view_photo")
                    compact: historyCard.compactPhoto
                    lowMemory: historyCard.lowMemoryPhoto
                    onDetailsRequested: historyCard.savedPhotoDetailsRequested(savedImpressionFrame)
                }
                GlassButton {
                    objectName: "sessionSavedImpressionPhotoAction"
                    visible: historySources.ready && !historyCard.sourceWithdrawn && historyCard.savedPhotoAvailable
                        && !!historyCard.impression.lead && (entry.live_impression_photo_ids || []).length === 1
                        && historyCard.savedPhoto.status !== "withdrawn"
                    enabled: historyCard.savedPhoto.status !== "loading"
                    text: historyCard.translate(historyCard.savedPhoto.status === "ready" ? "close"
                        : historyCard.savedPhoto.status === "loading" ? "loading"
                        : historyCard.savedPhoto.status === "unavailable" ? "live_impression_retry_photo" : "live_impression_view_photo")
                    tertiary: true
                    wrapText: true
                    onClicked: historyCard.savedPhotoRequested(entry.session_id, entry.entry_id, entry.live_impression_photo_ids[0])
                }
                RowLayout {
                    id: savedPhotoChoices
                    objectName: "sessionSavedImpressionPhotos"
                    readonly property var photoIds: savedImpressionArtwork.photoIds
                    visible: photoIds.length > 1
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: savedPhotoChoices.photoIds.length > 1 ? savedPhotoChoices.photoIds : []
                        GlassButton {
                            required property string modelData
                            required property int index
                            objectName: "historyLiveImpressionPhoto-" + index
                            readonly property bool selectedPhoto: modelData === historyCard.savedPhoto.photo_id
                            enabled: historyCard.savedPhoto.status !== "loading"
                                && !(selectedPhoto && historyCard.savedPhoto.status === "withdrawn")
                            primary: selectedPhoto
                            Layout.fillWidth: true
                            wrapText: true
                            text: historyCard.translate("live_impression_photo_choice").replace("%1", index + 1)
                            onClicked: historyCard.savedPhotoRequested(entry.session_id, entry.entry_id, modelData)
                        }
                    }
                }
                Text {
                    objectName: "sessionSavedImpressionPhotoStatus"
                    visible: historyCard.savedPhoto.status === "unavailable" || historyCard.savedPhoto.status === "withdrawn"
                    text: historyCard.translate(historyCard.savedPhoto.status === "withdrawn"
                        ? "live_impression_photo_withdrawn" : "live_impression_photo_unavailable")
                    textFormat: Text.PlainText
                    color: BrandTheme.colors.muted
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
            }
        }
        ColumnLayout {
            objectName: "sessionSavedImpressionNarrativeColumn"
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignTop
            spacing: 8
            Loader {
                active: historySources.ready && !historyCard.sourceWithdrawn && !!historyCard.impression.lead
                visible: active
                Layout.fillWidth: true
                sourceComponent: LiveImpressionEvent {
                    impression: historyCard.impression
                    translate: historyCard.translate
                }
            }
            RowLayout {
                visible: retainedBody.hasBody
                Layout.fillWidth: true
                spacing: 12
                Loader {
                    active: retainedBody.hasBody && historyCard.settingsConfirmation
                    visible: active
                    Layout.alignment: Qt.AlignTop
                    sourceComponent: SessionConfirmationAvatar {
                        mood: historyCard.confirmationMood || entry.mood || ""
                    }
                }
                SessionCopyableText {
                    id: retainedBody
                    objectName: "sessionRetainedBody"
                    copyHost: historyCard.copyHost
                    copyMenu: historyCard.copyMenu
                    copyAllowed: visible && historyCard.copyAllowed && !historyCard.sourceWithdrawn
                    useCardMenu: historyCard.conversationMenu || historyCard.compactContributionActions
                    onCardMenuRequested: position => deleteAction.openContext(retainedBody, position)
                    copyScope: historyCard.copyScope
                    text: historyCard.sourceWithdrawn ? "" : historyCard.impressionExpanded
                        ? (entry.text || "") : (historyCard.impression.lead || entry.text || "")
                    readonly property bool hasBody: historySources.ready && text.length > 0 && !historyCard.played.title
                        && !historyCard.played.artist && !historyCard.played.album
                    visible: hasBody
                    Layout.alignment: Qt.AlignTop
                    font.pixelSize: 22
                    ContributionTap {}
                }
            }
            Loader {
                active: retainedBody.hasBody && !!historyCard.impression.lead && historyCard.impression.lead !== entry.text
                visible: active
                sourceComponent: GlassButton {
                    objectName: "sessionRetainedImpressionExpand"
                    text: historyCard.translate(historyCard.impressionExpanded ? "live_impression_read_less" : "live_impression_read_more")
                    wrapText: true
                    tertiary: true
                    onClicked: historyCard.expandedImpressionId = historyCard.impressionExpanded ? "" : entry.entry_id
                }
            }
        }
    }
    Loader {
        active: retainedBody.hasBody && !historyCard.sourceWithdrawn && entry.input_type === "voice"
            && (entry.kind === "conversation_user" || entry.kind === "conversation_dj")
        visible: active
        Layout.fillWidth: true
        sourceComponent: RowLayout {
            objectName: "sessionRetainedVoiceOrigin"
            spacing: 6
            FeatureIcon {
                iconName: "voice"
                iconColor: BrandTheme.colors.muted
                Layout.preferredWidth: 18
                Layout.preferredHeight: 18
                Accessible.ignored: true
            }
            Text {
                text: historyCard.translate("session_history_voice")
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 16
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
        }
    }
    Text {
        objectName: "sessionReplyChooseOutput"
        visible: historySources.ready && !historyCard.sourceWithdrawn
            && historyCard.playbackChoiceIsOutput && historyCard.playbackChoices.length > 0
        text: historyCard.translate("session_output_choose")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: BrandTheme.colors.muted
        font.pixelSize: 18
        Layout.fillWidth: true
    }
    Loader {
        id: playbackQueueSource
        active: historySources.ready && !historyCard.sourceWithdrawn && historyCard.playbackChoices.length > 0
            && !!historyCard.playbackQueueSourceUrl
        visible: active
        // A queue offer must wait for its own attribution before exposing choices.
        readonly property bool ready: !historyCard.playbackQueueSourceUrl || (!!item && item.ready)
        Layout.fillWidth: true
        sourceComponent: SessionAttribution {
            objectName: "sessionRetainedQueueAttribution"
            requiresSpotify: true
            spotifyURL: historyCard.playbackQueueSourceUrl
        }
    }
    Repeater {
        id: retainedPlaybackChoices
        model: historySources.ready && playbackQueueSource.ready && !historyCard.sourceWithdrawn ? historyCard.playbackChoices : []
        GlassButton {
            id: playbackChoice
            required property var modelData
            objectName: "sessionReplyPlayChoice"
            Layout.fillWidth: true
            iconName: historyCard.playbackChoiceIsOutput ? "speaker" : "play"
            text: modelData.subtitle ? modelData.title + "\n" + modelData.subtitle : modelData.title
            tertiary: true
            topPadding: 10
            bottomPadding: 10
            implicitHeight: Math.max(56, contentItem.implicitHeight + topPadding + bottomPadding)
            Accessible.name: historyCard.translate("play_now") + " · " + text
            busy: historyCard.playbackChoiceSending === modelData.id
            enabled: historyCard.playbackChoiceEnabled && !historyCard.playbackChoiceSending
            opacity: enabled || busy ? 1 : 0.4
            contentItem: RowLayout {
                spacing: 12
                ColumnLayout {
                    spacing: 2
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Text {
                        objectName: "sessionReplyPlayTitle"
                        text: playbackChoice.modelData.title
                        textFormat: Text.PlainText
                        font.pixelSize: playbackChoice.font.pixelSize
                        font.bold: true
                        color: playbackChoice.foregroundColor
                        horizontalAlignment: Text.AlignLeft
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Accessible.ignored: true
                    }
                    Text {
                        objectName: "sessionReplyPlaySubtitle"
                        visible: text.length > 0
                        text: playbackChoice.modelData.subtitle || ""
                        textFormat: Text.PlainText
                        font.pixelSize: 16
                        color: BrandTheme.colors.muted
                        horizontalAlignment: Text.AlignLeft
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Accessible.ignored: true
                    }
                }
                Item {
                    objectName: "sessionReplyPlayTrailing"
                    Layout.preferredWidth: 28
                    Layout.minimumWidth: 28
                    Layout.preferredHeight: 28
                    Layout.alignment: Qt.AlignVCenter
                    FeatureIcon {
                        objectName: "sessionReplyPlayGlyph"
                        visible: !playbackChoice.busy
                        anchors.fill: parent
                        iconName: playbackChoice.iconName
                        iconColor: playbackChoice.foregroundColor
                        Accessible.ignored: true
                    }
                    Loader {
                        anchors.fill: parent
                        active: playbackChoice.busy && playbackChoice.visible
                        sourceComponent: BusyIndicator {
                            objectName: "buttonBusyIndicator"
                            palette.dark: playbackChoice.foregroundColor
                            running: true
                            Accessible.ignored: true
                        }
                    }
                }
            }
            onClicked: historyCard.playbackChoiceRequested(historyCard.entry.entry_id, modelData.id)
        }
    }
    // Keep editors and gesture handlers out of non-playback cards.
    Loader {
        id: playbackLoader
        active: historyCard.entry.kind === "playback_observed"
        visible: active && historySources.ready && historyCard.playbackRow
        Layout.fillWidth: true
        sourceComponent: RowLayout {
            readonly property alias details: playbackDetails
            spacing: historyCard.compactPhoto ? 10 : 18
            RetainedCover {
                active: entry.kind === "playback_observed"
                admitted: historyCard.visible && historyCard.playbackRow && historySources.ready
                    && historyCard.entryArtwork.role === "playback_thumbnail"
                    && !!historyCard.entryArtwork.source && historyCard.entryArtwork.source_url === entry.spotify_source_url
                frameName: "sessionRetainedPlaybackCoverFrame"
                imageName: "sessionRetainedPlaybackCover"
                Layout.preferredWidth: historyCard.compactPhoto ? 84 : 124
                Layout.preferredHeight: Layout.preferredWidth
                Layout.alignment: Qt.AlignTop
            }
            ColumnLayout {
                id: playbackDetails
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 4
                RowLayout {
                    Layout.fillWidth: true
                    SessionContributionHeading {
                        iconName: "music"
                        label: historyCard.translate("session_history_playback")
                    }
                    RetainedAskButton {}
                }
                PlaybackField {
                    id: observedTrackTitle
                    objectName: "sessionRetainedTrackTitle"
                    text: historyCard.played.title || ""
                    color: BrandTheme.colors.text; font.pixelSize: historyCard.compactPhoto ? 21 : 26
                    activeFocusOnTab: visible && historyCard.canExplore && !historyCard.selectionBusy
                    Keys.onReturnPressed: if (activeFocusOnTab) historyCard.tellMore(entry.session_id, entry.entry_id)
                }
                PlaybackField {
                    objectName: "sessionRetainedTrackArtist"
                    text: historyCard.played.artist || ""; font.pixelSize: historyCard.compactPhoto ? 18 : 23
                }
                PlaybackField {
                    objectName: "sessionRetainedTrackAlbum"
                    text: historyCard.played.album || ""; font.pixelSize: historyCard.compactPhoto ? 16 : 19
                }
            }
        }
    }
    Loader {
        active: historyCard.entryArtwork.role === "captured_reply_subject"
        visible: active && item && item.ready
        Layout.fillWidth: true
        sourceComponent: ColumnLayout {
            readonly property bool ready: replyArtwork.status === Image.Ready && replyArtworkAttribution.ready
            Image {
                id: replyArtwork
                objectName: "sessionRetainedReplyArtwork"
                sourceSize: historyCard.thumbnailDecodeSize
                readonly property var asset: historyCard.entryArtwork
                source: historyCard.visible && !historyCard.sourceWithdrawn && historySources.ready && asset.role === "captured_reply_subject"
                    ? (asset.source || "") : ""
                cache: false
                smooth: true
                fillMode: Image.PreserveAspectFit
                Layout.preferredWidth: 100 * (asset.width || 1) / Math.max(asset.width || 1, asset.height || 1)
                Layout.preferredHeight: 100 * (asset.height || 1) / Math.max(asset.width || 1, asset.height || 1)
                Accessible.name: visible ? (asset.alt || "") : ""
                Accessible.role: Accessible.Graphic
            }
            SessionAttribution {
                id: replyArtworkAttribution
                objectName: "sessionRetainedReplyArtworkAttribution"
                requiresSpotify: true
                spotifyURL: replyArtwork.source.toString().length > 0 ? (replyArtwork.asset.source_url || "") : ""
                Layout.fillWidth: true
            }
        }
    }
    Loader {
        active: historySources.ready && !historyCard.sourceWithdrawn && historyCard.entryArtwork.can_prepare === true
        visible: active
        sourceComponent: ScopedEntryButton {
            objectName: "sessionRetainedEntryArtworkLoad"
            enabled: !historyCard.entryArtwork.prepare_busy
            text: historyCard.translate(historyCard.entryArtwork.status === "loading" ? "session_artwork_loading" : "session_artwork_load")
            wrapText: true
            tertiary: true
            onEntryRequested: (sessionId, entryId) => historyCard.entryArtworkRequested(sessionId, entryId)
        }
    }
    Text {
        objectName: "sessionRetainedEntryArtworkStatus"
        visible: historySources.ready && !historyCard.sourceWithdrawn && historyCard.entryArtwork.status === "unavailable"
        text: historyCard.translate("session_artwork_unavailable")
        textFormat: Text.PlainText
        color: BrandTheme.colors.muted
        wrapMode: Text.WordWrap
        Layout.fillWidth: true
    }
    Loader {
        active: historyCard.canAsk && historyCard.musicOriginDiscoveryAvailable && !!historyCard.musicOrigin.can_discover_original
        visible: active
        Layout.fillWidth: true
        sourceComponent: ScopedEntryButton {
            objectName: "sessionRetainedMusicOriginDiscover"
            enabled: !historyCard.selectionBusy
            text: historyCard.translate("music_origin_discover")
            wrapText: true
            tertiary: true
            onEntryRequested: (sessionId, entryId) => historyCard.discoverOriginal(sessionId, entryId)
        }
    }
    ColumnLayout {
        id: attributionRail
        parent: historyCard.playbackRow && playbackLoader.item ? playbackLoader.item.details : historyCard.contentItem
        Layout.fillWidth: true
        spacing: 4
        Text {
            objectName: "sessionHistoryEntryDate"
            text: historyCard.dateText
            visible: text.length > 0
            color: BrandTheme.colors.muted
            font.pixelSize: 16
            textFormat: Text.PlainText
        }
        Loader {
            id: historySources
            readonly property bool needsSpotify: entry.requires_spotify_attribution === true
                || historyCard.contributionArtworkAvailable
            readonly property bool ready: !needsSpotify || (!!item && item.requiresSpotify && item.ready)
            active: needsSpotify || (entry.display_sources || []).length > 0
            // Do not retain the last logo height after the sources disappear.
            Layout.preferredHeight: item ? item.implicitHeight : 0
            Layout.fillWidth: true
            sourceComponent: SessionAttribution {
                compactCredits: entry.kind === "dj_moment" && !["dj_bulletin", "live_impression"].includes(entry.moment_type)
                objectName: "sessionContributionAttribution"
                sources: entry.display_sources || []
                sourceHeading: !historyCard.sourceWithdrawn && entry.moment_type === "live_impression"
                    ? historyCard.translate("sources") : ""
                requiresSpotify: historySources.needsSpotify
                spotifyURL: entry.spotify_source_url || (historyCard.contributionArtworkAvailable ? historyCard.entryArtwork.source_url : "")
            }
        }
    }
    readonly property bool compactContributionActions:
        !historyCard.sourceWithdrawn && ["dj_moment", "playback_observed"].includes(entry.kind)
        && (!!historyCard.flowDeletionScope || !!historyCard.copyScope)
    SessionFlowDelete {
        id: deleteAction
        objectName: "sessionDeleteRetainedEntry"
        compactContributionMenu: entry.kind === "dj_moment"
        card: historyCard
        contextText: retainedBody.useCardMenu && retainedBody.copyAllowed ? retainedBody : null
        scope: historyCard.flowDeletionScope || (historyCard.compactContributionActions ? historyCard.copyScope : "")
        dismissalSurface: historyCard.flowSurface
        gesturesOnly: historyCard.flowDeletionScope.length > 0
        allowed: historyCard.deletionAvailable && !historyCard.sourceWithdrawn
            && ["dj_moment", "conversation_user", "conversation_dj"].includes(entry.kind)
        enabled: !historyCard.selectionBusy
        actionLabel: historyCard.translate("session_content_delete_action")
        contextActions: ((historyCard.conversationMenu || historyCard.compactContributionActions) && retainedBody.copyAllowed
                ? [{name: "copy", label: historyCard.translate("copy_notice")}] : [])
            .concat(historyCard.conversationMenu && useAsDraft.visible && useAsDraft.enabled
                ? [{name: "draft", label: historyCard.translate("ask_dj_use_as_draft")}] : [])
            .concat(historyCard.conversationMenu && reportReply.visible && reportReply.enabled
                ? [{name: "feedback", label: historyCard.translate("ask_dj_feedback_title")}] : [])
            .concat(historyCard.compactContributionActions && historyCard.canExplore && !historyCard.selectionBusy
                ? [{name: "explore", label: historyCard.translate("ask_dj_tell_more")}] : [])
        onContextActionRequested: name => {
            if (name === "draft") useAsDraft.trigger()
            else if (name === "feedback") reportReply.trigger()
            else if (name === "explore" && historyCard.compactContributionActions
                    && historyCard.canExplore && !historyCard.selectionBusy)
                historyCard.tellMore(entry.session_id, entry.entry_id)
            else if (name === "copy" && retainedBody.copyAllowed) {
                retainedBody.selectAll()
                retainedBody.copy()
                retainedBody.deselect()
            }
        }
        onDeleteRequested: historyCard.deleteEntry(entry.session_id, entry.entry_id)
    }
}
