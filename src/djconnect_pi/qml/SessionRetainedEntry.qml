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
    readonly property bool hasNarrativeTitle: !!musicOrigin.relation_key || entry.archive_basis === "public_live_impression_v1"
    property string expandedImpressionId: ""
    readonly property bool impressionExpanded: expandedImpressionId.length > 0
        && expandedImpressionId === entry.entry_id
    readonly property bool canAsk: !sourceWithdrawn && selectionAvailable && historySources.ready
    function askAboutEntry() {
        if (canAsk && !selectionBusy) askAbout(entry.session_id, entry.entry_id)
    }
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
    Layout.fillWidth: true
    SessionContributionHeading {
        visible: !historyCard.sourceWithdrawn && historySources.ready && entry.music_announcement_display === true
        iconName: "megaphone"
        label: historyCard.translate("session_music_announcement")
    }
    RowLayout {
        visible: historySources.ready
        Layout.fillWidth: true
        spacing: 8
        SessionContributionHeading {
            visible: historyCard.settingsConfirmation
            label: historyCard.translate("session_dj_contribution")
        }
        Text {
            visible: !historyCard.settingsConfirmation
            text: historyCard.sourceWithdrawn ? historyCard.translate("session_unavailable_contribution") : entry.kind === "playback_observed" ? historyCard.translate("session_history_playback") : entry.kind === "conversation_user" ? historyCard.translate("session_you") : entry.kind === "conversation_dj" ? historyCard.translate("session_dj") : entry.kind === "dj_silence" ? historyCard.translate("session_silence") : entry.kind === "dj_publication" ? historyCard.translate("session_unavailable_contribution") : (historyCard.hasNarrativeTitle ? entry.title : entry.summary) || historyCard.translate("session_title")
            color: BrandTheme.colors.text; font.pixelSize: 24; font.bold: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; Layout.fillWidth: true
        }
        GlassButton {
            objectName: "sessionRetainedAskAbout"
            visible: historyCard.canAsk
            enabled: !historyCard.selectionBusy
            iconName: "chat"
            tertiary: true
            padding: 0
            Layout.preferredWidth: 44; Layout.preferredHeight: 44
            Layout.alignment: Qt.AlignTop
            Accessible.name: historyCard.translate("session_ask_about")
            ToolTip.text: Accessible.name
            ToolTip.visible: hovered
            onClicked: historyCard.askAboutEntry()
        }
        GlassButton {
            id: useAsDraft
            objectName: "sessionRetainedConversationUseAsDraft"
            readonly property string body: retainedBody.text
            visible: historyCard.draftAvailable && !historyCard.sourceWithdrawn && retainedBody.hasBody
                && ((entry.kind === "conversation_user" && entry.role === "user")
                    || (entry.kind === "conversation_dj" && entry.role === "assistant"))
                && (entry.input_type === "text" || entry.input_type === "voice") && !!entry.turn_id
                && body.trim().length > 0 && body.trim().length <= 4000
            enabled: historyCard.draftEnabled
            iconName: "text_cursor"
            tertiary: true
            padding: 0
            Layout.preferredWidth: 44
            Layout.preferredHeight: 44
            Layout.alignment: Qt.AlignTop
            Accessible.name: historyCard.translate("ask_dj_use_as_draft")
            ToolTip.text: Accessible.name
            ToolTip.visible: hovered
            onClicked: if (visible && enabled) historyCard.draftRequested(entry.session_id, entry.entry_id, entry.turn_id, body)
        }
        GlassButton {
            id: reportReply
            objectName: "sessionReplyFeedback"
            visible: historyCard.feedbackAvailable && historySources.ready && !historyCard.sourceWithdrawn
                && entry.kind === "conversation_dj" && entry.role === "assistant" && !!entry.turn_id
                && !!String(entry.text || "").trim()
            iconName: "chat"
            tertiary: true
            padding: 0
            Layout.preferredWidth: 44
            Layout.preferredHeight: 44
            Layout.alignment: Qt.AlignTop
            Accessible.name: historyCard.translate("ask_dj_feedback_title")
            ToolTip.text: Accessible.name
            ToolTip.visible: hovered
            onClicked: historyCard.feedbackRequested(entry.session_id, entry.entry_id)
        }
    }
    // Ordinary Flow replies do not need the optional provenance widgets or
    // photo controls. Instantiate them only when their original gates are true.
    Loader {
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
            LiveImpressionEvent {
                visible: historySources.ready && !historyCard.sourceWithdrawn && !!historyCard.impression.lead
                impression: historyCard.impression
                translate: historyCard.translate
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
                    useCardMenu: historyCard.conversationMenu
                    onCardMenuRequested: position => deleteAction.openContext(retainedBody, position)
                    copyScope: historyCard.copyScope
                    text: historyCard.impressionExpanded ? (entry.text || "") : (historyCard.impression.lead || entry.text || "")
                    readonly property bool hasBody: historySources.ready && text.length > 0 && !historyCard.played.title
                        && !historyCard.played.artist && !historyCard.played.album
                    visible: hasBody
                    Layout.alignment: Qt.AlignTop
                    font.pixelSize: 22
                    ContributionTap {}
                }
            }
            GlassButton {
                objectName: "sessionRetainedImpressionExpand"
                visible: retainedBody.hasBody && !!historyCard.impression.lead && historyCard.impression.lead !== entry.text
                text: historyCard.translate(historyCard.impressionExpanded ? "live_impression_read_less" : "live_impression_read_more")
                wrapText: true
                tertiary: true
                onClicked: historyCard.expandedImpressionId = historyCard.impressionExpanded ? "" : entry.entry_id
            }
        }
    }
    RowLayout {
        objectName: "sessionRetainedVoiceOrigin"
        visible: retainedBody.hasBody && !historyCard.sourceWithdrawn && entry.input_type === "voice"
            && (entry.kind === "conversation_user" || entry.kind === "conversation_dj")
        Layout.fillWidth: true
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
    SessionAttribution {
        id: playbackQueueSource
        objectName: "sessionRetainedQueueAttribution"
        visible: historySources.ready && !historyCard.sourceWithdrawn && historyCard.playbackChoices.length > 0
            && !!historyCard.playbackQueueSourceUrl
        requiresSpotify: visible
        spotifyURL: historyCard.playbackQueueSourceUrl
        Layout.fillWidth: true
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
    RowLayout {
        visible: historySources.ready && !!(historyCard.played.title || historyCard.played.artist || historyCard.played.album)
        Layout.fillWidth: true
        spacing: 14
        Image {
            objectName: "sessionRetainedPlaybackCover"
            sourceSize: historyCard.thumbnailDecodeSize
            readonly property bool authorized: historyCard.visible && !historyCard.sourceWithdrawn && historySources.ready
                && historyCard.entryArtwork.role === "playback_thumbnail"
                && !!historyCard.entryArtwork.source && historyCard.entryArtwork.source_url === entry.spotify_source_url
            visible: authorized && status === Image.Ready
            source: authorized ? historyCard.entryArtwork.source : ""
            cache: false
            smooth: true
            fillMode: Image.PreserveAspectFit
            Layout.preferredWidth: 100
            Layout.preferredHeight: 100
            Layout.alignment: Qt.AlignTop
            Accessible.name: visible ? historyCard.entryArtwork.alt : ""
            Accessible.role: Accessible.Graphic
        }
        ColumnLayout {
            Layout.fillWidth: true
            PlaybackField {
                objectName: "sessionRetainedTrackTitle"
                text: historyCard.played.title || ""
                color: BrandTheme.colors.text; font.pixelSize: 26; font.bold: true
            }
            PlaybackField {
                objectName: "sessionRetainedTrackArtist"
                text: historyCard.played.artist || ""; font.pixelSize: 23
            }
            PlaybackField {
                objectName: "sessionRetainedTrackAlbum"
                text: historyCard.played.album || ""; font.pixelSize: 19
            }
        }
    }
    ColumnLayout {
        visible: replyArtwork.status === Image.Ready && replyArtworkAttribution.ready
        Layout.fillWidth: true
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
    GlassButton {
        objectName: "sessionRetainedEntryArtworkLoad"
        visible: historySources.ready && !historyCard.sourceWithdrawn && historyCard.entryArtwork.can_prepare === true
        enabled: !historyCard.entryArtwork.prepare_busy
        text: historyCard.translate(historyCard.entryArtwork.status === "loading" ? "session_artwork_loading" : "session_artwork_load")
        wrapText: true
        tertiary: true
        onClicked: historyCard.entryArtworkRequested(entry.session_id, entry.entry_id)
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
    GlassButton {
        objectName: "sessionRetainedMusicOriginDiscover"
        visible: historyCard.canAsk && historyCard.musicOriginDiscoveryAvailable && !!historyCard.musicOrigin.can_discover_original
        enabled: !historyCard.selectionBusy
        text: historyCard.translate("music_origin_discover")
        wrapText: true
        Layout.fillWidth: true
        tertiary: true
        onClicked: historyCard.discoverOriginal(entry.session_id, entry.entry_id)
    }
    GlassButton {
        objectName: "sessionRetainedTellMore"
        visible: historyCard.canExplore
        enabled: !historyCard.selectionBusy
        text: historyCard.translate("ask_dj_tell_more")
        tertiary: true
        onClicked: historyCard.tellMore(entry.session_id, entry.entry_id)
    }
    SessionAttribution {
        id: historySources
        sources: entry.display_sources || []
        sourceHeading: !historyCard.sourceWithdrawn && entry.moment_type === "live_impression"
            ? historyCard.translate("sources") : ""
        requiresSpotify: entry.requires_spotify_attribution || false
        spotifyURL: entry.spotify_source_url || ""
        Layout.fillWidth: true
    }
    SessionFlowDelete {
        id: deleteAction
        objectName: "sessionDeleteRetainedEntry"
        card: historyCard
        contextText: historyCard.conversationMenu && retainedBody.copyAllowed ? retainedBody : null
        scope: historyCard.flowDeletionScope
        dismissalSurface: historyCard.flowSurface
        gesturesOnly: scope.length > 0
        allowed: historyCard.deletionAvailable && !historyCard.sourceWithdrawn
            && ["dj_moment", "conversation_user", "conversation_dj"].includes(entry.kind)
        enabled: !historyCard.selectionBusy
        actionLabel: historyCard.translate("session_content_delete_action")
        contextActions: !historyCard.conversationMenu ? [] :
            (retainedBody.copyAllowed ? [{name: "copy", label: historyCard.translate("copy_notice")}] : [])
            .concat(useAsDraft.visible && useAsDraft.enabled
                ? [{name: "draft", label: historyCard.translate("ask_dj_use_as_draft")}] : [])
            .concat(reportReply.visible && reportReply.enabled
                ? [{name: "feedback", label: historyCard.translate("ask_dj_feedback_title")}] : [])
        onContextActionRequested: name => {
            if (name === "draft") useAsDraft.clicked()
            else if (name === "feedback") reportReply.clicked()
            else if (name === "copy" && retainedBody.copyAllowed) {
                retainedBody.selectAll()
                retainedBody.copy()
                retainedBody.deselect()
            }
        }
        onDeleteRequested: historyCard.deleteEntry(entry.session_id, entry.entry_id)
    }
    Text { objectName: "sessionHistoryEntryDate"; text: historyCard.dateText; color: BrandTheme.colors.muted; font.pixelSize: 16; textFormat: Text.PlainText }
}
