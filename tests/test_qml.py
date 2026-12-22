from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

import pytest


def test_qml_files_are_packaged() -> None:
    qml_root = files("djconnect_pi.qml")

    assert qml_root.joinpath("Main.qml").is_file()
    assert qml_root.joinpath("ControlButton.qml").is_file()
    assert qml_root.joinpath("TogglePill.qml").is_file()
    assert qml_root.joinpath("GamesPanel.qml").is_file()
    assert qml_root.joinpath("MoodTheme.js").is_file()
    assert qml_root.joinpath("app-icon.png").is_file()


def test_compact_page_backdrop_uses_one_canvas_without_visual_changes() -> None:
    pytest.importorskip("PySide6")
    qml_root = files("djconnect_pi.qml")
    main_qml = qml_root.joinpath("Main.qml").read_text(encoding="utf-8")
    assert 'objectName: "persistentPageBackdrop"' in main_qml and "PageMoodBackdrop {" in main_qml
    result = subprocess.run(
        [sys.executable, str(Path(__file__).parent / "probes/compact_page_backdrop_readback.py"), str(qml_root)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(result.stdout) == {
        "pixel_identical_scenes": 9,
        "compact_canvas_count": 1,
        "wide_canvas_count": 2,
    }


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_background_drift_only_on_presented_pages(tmp_path: Path, width: int) -> None:
    pytest.importorskip("PySide6")
    probe = Path(__file__).parent / "probes/page_background_motion_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_has_blocking_pairing_and_splash_views() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")

    assert "id: pairingPanel" in main_qml
    assert "id: pairingSuccessPanel" in main_qml
    assert 'sourceComponent: PairingPage {}' in main_qml
    assert 'sourceComponent: PairingSuccessPage {}' in main_qml
    assert "id: splashPanel" in main_qml
    assert 'AppBanner { detailText: root.tr("tagline") }' in main_qml
    banner = files("djconnect_pi.qml").joinpath("AppBanner.qml").read_text(encoding="utf-8")
    assert "GlassCard {" in banner
    assert "BrandLockup {" in banner
    assert "wordmarkOnly: true" in banner
    assert 'source: "djconnect-in-app-avatar.svg"' in banner
    assert 'text: "v" + djconnect.version' in main_qml
    assert "!djconnect.paired && !djconnect.demoMode" in main_qml
    assert "property int trVersion: djconnect.translationVersion" in main_qml
    assert "function tr(key)" in main_qml
    assert 'root.tr("client_api_url")' in main_qml
    assert "Client API URL" not in main_qml
    assert "component LoadingSpinner" in main_qml
    assert "RotationAnimation on rotation" in main_qml
    assert "LoadingSpinner {\n                        running: pairingPanel.visible" in main_qml
    pairing_panel = main_qml[main_qml.index("id: pairingPanel") : main_qml.index("id: pairingSuccessPanel")]
    assert pairing_panel.index('root.tr("home_assistant")') < pairing_panel.index('root.tr("pairing_code")')
    assert pairing_panel.index('root.tr("pairing_code")') < pairing_panel.index('root.tr("client_api_url")')
    assert "djconnect.pairingCode" in main_qml
    assert "blockingPairCodeField" not in main_qml
    assert "djconnect.pair(djconnect.pairingCode)" not in main_qml
    assert 'root.tr("waiting_for_ha")' in main_qml
    assert 'root.tr("start_demo_mode")' in main_qml
    assert pairing_panel.index('root.tr("waiting_for_ha")') < pairing_panel.index("id: startDemoButton")
    demo_button = pairing_panel[pairing_panel.index("id: startDemoButton"):]
    assert 'iconName: "play_circle"' in demo_button and "primary: true" not in demo_button
    assert "djconnect.pairingSuccessVisible" in main_qml
    assert 'root.tr("pairing_success_title")' in main_qml
    assert "djconnect.startAfterPairing()" in main_qml
    assert 'root.tr("startup_message")' in main_qml


def test_qml_has_touch_games_panel() -> None:
    qml_root = files("djconnect_pi.qml")
    main_qml = qml_root.joinpath("Main.qml").read_text(encoding="utf-8")
    games_qml = qml_root.joinpath("GamesPanel.qml").read_text(encoding="utf-8")

    assert "GamesPanel" in main_qml
    assert 'root.tr("games")' in main_qml
    assert 'id: "pong"' in games_qml
    assert 'id: "asteroids"' in games_qml
    assert 'id: "fly"' in games_qml
    assert 'id: "pacman"' in games_qml
    assert 'titleKey: "game_pong"' in games_qml
    assert "property int trVersion: djconnect.translationVersion" in games_qml
    assert "function tr(key)" in games_qml
    assert "property string gameTitle: root.tr(games[gameIndex].titleKey)" in games_qml
    assert "id: gameSelector" in games_qml
    assert 'objectName: "gameSelect-" + modelData.id' in games_qml
    assert 'objectName: "gameReset"' in games_qml
    assert "GameDirectionPad {" in games_qml
    assert "SessionMoodCanvas {" in games_qml
    assert "root.tr(modelData.titleKey)" in games_qml
    assert "MouseArea" in games_qml
    assert "preventStealing: true" in games_qml
    assert "propagateComposedEvents: false" in games_qml
    assert "onClicked: function(mouse)" in games_qml
    assert "handleTouch" in games_qml
    assert "onPressed: function(mouse) { root.handleTouch(mouse.x, mouse.y) }" in games_qml
    assert "mouthOpen" in games_qml
    assert "ghostX - 4" in games_qml
    assert "pacmanPelletColumns: compact ? 10 : 11" in games_qml
    assert "pacmanPelletRows: compact ? 6 : 10" in games_qml
    assert "powerPellets: [0, pacmanPelletColumns - 1, pelletCount - pacmanPelletColumns, pelletCount - 1]" in games_qml
    assert "function pacmanPelletX(pellet)" in games_qml
    assert "function pacmanPelletY(pellet)" in games_qml
    assert "function pacmanMaxX()" in games_qml
    assert "property int ghostVulnerableTicks" in games_qml
    assert "readonly property int pacmanPowerTicks: 300" in games_qml
    assert "ghostVulnerableTicks = pacmanPowerTicks" in games_qml
    assert "for (var i = 0; i < pelletCount; i++) pellets.push(i)" in games_qml
    assert 'objectName: "gameCanvas"' in games_qml
    assert "Layout.minimumHeight: 120" in games_qml
    assert "setScore(score + 5)" in games_qml
    assert 'root.ghostVulnerableTicks > 0 ? (root.ghostBlinking ? "#e0f2fe" : "#3b82f6")' in games_qml
    assert "property int deathTicks" in games_qml
    assert "function playSfx(kind)" in games_qml
    assert "djconnect.playGameSound(kind, root.gameId)" in games_qml


def test_qml_has_touch_readable_glass_controls_and_scrollable_settings() -> None:
    qml_root = files("djconnect_pi.qml")
    main_qml = qml_root.joinpath("Main.qml").read_text(encoding="utf-8")
    games_qml = qml_root.joinpath("GamesPanel.qml").read_text(encoding="utf-8")

    assert "component PurpleButton" in main_qml
    assert "component DangerButton" in main_qml
    assert "component ModalBlocker" in main_qml
    assert "component AppBackground" in main_qml
    assert "component IconButton" in main_qml
    assert "component MediaListPanel" in main_qml
    media_list_component = main_qml[main_qml.index("component MediaListPanel") : main_qml.index("Timer {\n        id: idleTimer")]
    assert "onMediaRouteOpenChanged:" in media_list_component
    assert "if (mediaRouteOpen) mediaInsets.rewind()" in media_list_component
    assert "profileReloadPending = false\n                closeSearch(true)" in media_list_component
    assert "GlassButton {" in games_qml
    assert 'import "MoodTheme.js" as MoodTheme' in main_qml
    assert 'import "MoodTheme.js" as MoodTheme' in games_qml
    assert 'root.moodColor("chip")' in main_qml
    assert 'MoodTheme.moodColor(gameMood, "gradientStart")' in games_qml
    assert 'MoodTheme.moodColor(root.gameMood, "gradientEnd")' in games_qml
    assert 'color: BrandTheme.colors.text' in main_qml
    assert "id: settingsPanel" in main_qml
    assert "id: settingsScroll" in main_qml
    assert "if (visible && settingsScroll.contentItem)" in main_qml
    assert "settingsScroll.insetBounds.rewind()" in main_qml
    assert "ScrollView" in main_qml
    assert "ScrollBar.horizontal.policy: ScrollBar.AlwaysOff" in main_qml
    assert "contentWidth: availableWidth" in main_qml
    assert 'color: BrandTheme.colors.background' in main_qml
    assert "font.pixelSize: 24" in main_qml
    assert "root.brightnessOverlayOpacity" in main_qml
    assert "z: 200" in main_qml
    now_start = main_qml.index("id: nowPanel")
    now_block = main_qml[now_start : main_qml.index("id: controlPanel", now_start)]
    assert "text: djconnect.statusText" not in now_block
    assert "anchors.leftMargin: 16" in now_block
    assert "anchors.topMargin: 16" in now_block
    assert "anchors.rightMargin: 16" in now_block
    assert "PageToolbar {" in now_block
    assert 'title: root.playbackScreenTitle("now_playing")' in now_block
    assert 'anchors.bottomMargin: root.edge + 96' in now_block
    assert "width: Math.min(parent.width, parent.height)" in now_block
    assert "cache: true" in now_block
    assert 'root.tr("about")' in main_qml
    assert "aboutScroll.availableWidth" in main_qml
    about_block = main_qml[main_qml.index("visible: root.aboutOpen") : main_qml.index("id: trackArtworkDismissTimer")]
    assert "if (visible && aboutScrollLoader.item) aboutScrollLoader.item.scrollToStart()" in about_block
    assert "insetBounds.rewind()" in about_block
    assert 'root.tr("privacy")' not in about_block
    assert 'root.tr("pi_no_spotify_credentials")' not in about_block
    assert 'root.tr("protocol_version")' not in about_block
    assert 'root.tr("client_type")' not in about_block
    assert "djconnect.clientType" not in about_block
    assert 'root.tr("backend_name")' not in about_block
    assert "djconnect.musicBackendName" not in about_block
    about_header, about_content = about_block.split("id: aboutScrollLoader", 1)
    assert 'iconName: "back"' in about_header
    assert "GlassButton {" not in about_content
    assert "component AboutTextAction: Button {" in main_qml
    assert 'root.tr("target_player")' not in about_block
    assert 'root.tr("capabilities")' not in about_block
    assert 'root.tr("about_connection_type")' not in about_block
    assert "djconnect.connectionType" not in main_qml
    assert 'text: "https://djconnect.dev"' in main_qml
    assert 'root.tr("reset_pairing_confirm_title")' in main_qml
    assert 'root.tr("reset_pairing_confirm_message")' in main_qml
    assert 'root.tr("cancel")' in main_qml
    assert "root.resetPairingConfirmOpen = true" in main_qml
    assert "root.rebootConfirmOpen = true" in main_qml
    assert 'root.tr("reboot_confirm_title")' in main_qml
    assert 'root.tr("reboot_confirm_message")' in main_qml
    assert "component WarningButton" in main_qml
    reboot_row = main_qml.split('objectName: "settingsRebootDevice"', 1)[1].split('objectName: "settingsShutdownDevice"', 1)[0]
    assert 'text: root.tr("reboot_device")' in reboot_row
    assert "caution: true" in reboot_row
    assert "root.shutdownConfirmOpen = true" in main_qml
    assert 'root.tr("shutdown_confirm_title")' in main_qml
    assert 'root.tr("shutdown_confirm_message")' in main_qml
    assert "djconnect.shutdownDevice()" in main_qml
    assert "djconnect.checkForUpdates()" in main_qml
    assert 'root.tr("check_updates")' in main_qml
    settings_start = main_qml.index("id: settingsPanel")
    settings_block = main_qml[settings_start : main_qml.index("MediaListPanel {", settings_start)]
    assert 'root.tr("device_id")' not in settings_block
    assert 'root.tr("ha_url")' not in settings_block
    assert 'objectName: "musicDnaSettingsStatusText"' in settings_block
    assert 'root.tr("music_dna_settings_enabled_description")' in settings_block
    assert 'root.tr("music_dna_settings_disabled_description")' in settings_block
    assert 'root.tr("music_dna_disable")' in settings_block
    assert 'root.tr("music_dna_enable")' in settings_block
    assert 'root.tr("profile_clear_listening_action")' in settings_block
    assert 'root.tr("profile_export_action")' in settings_block
    assert "root.musicDnaDisableConfirmOpen = true" in settings_block
    assert "root.openMusicDnaPrompt(false)" in settings_block
    assert "djconnect.setMusicDnaEnabled(false)" not in settings_block
    assert "id: musicDnaDisableConfirmPanel" in main_qml
    assert 'root.tr("music_dna_disable_confirm_title")' in main_qml
    assert 'root.tr("music_dna_disable_confirm_message")' in main_qml
    assert "visible: root.musicDnaDisableConfirmOpen" in main_qml
    assert "djconnect.setMusicDnaEnabled(false, root.musicDnaConfirmationRevision)" in main_qml
    assert "root.musicDnaClearConfirmOpen = true" in settings_block
    assert "djconnect.clearMusicDna()" not in settings_block
    assert "id: musicDnaClearConfirmPanel" in main_qml
    assert 'root.tr("music_dna_clear_confirm_title")' in main_qml
    assert 'root.tr("music_dna_clear_confirm_message")' in main_qml
    assert "visible: root.musicDnaClearConfirmOpen" in main_qml
    assert "djconnect.clearMusicDna(root.musicDnaConfirmationRevision)" in main_qml
    assert 'root.tr("view_logs")' not in settings_block
    assert 'root.tr("about")' not in settings_block
    assert "djconnect.showLogs()" not in settings_block
    assert "root.aboutOpen = true" not in settings_block
    assert "SharedSettingsPanel {" not in settings_block
    assert "setDjAnnouncementOutput" not in settings_block
    start_card = files("djconnect_pi.qml").joinpath("SessionStartCard.qml").read_text(encoding="utf-8")
    assert "SharedSettingsPanel {" in start_card
    assert 'card.tr("shared_title")' not in start_card
    assert "speaker_entity_id" not in settings_block
    assert 'root.tr("save")' not in main_qml
    assert 'text: root.tr("no_voice")' not in main_qml
    assert "placeholderText: root.tr(\"ha_url\")" not in main_qml
    assert "ModalBlocker {}" in main_qml
    assert "onClicked: function(mouse)" in main_qml
    assert "onWheel: function(wheel)" in main_qml
    assert 'root.playbackScreenTitle("queue")' in main_qml
    assert 'root.playbackScreenTitle("playlists")' in main_qml
    assert "djconnect.queueItems" in main_qml
    assert "djconnect.playlistItems" in main_qml
    assert 'emptyText: root.tr("empty_queue")' in main_qml
    assert 'emptyText: root.tr("empty_playlists")' in main_qml
    queue_panel = main_qml[main_qml.index('visible: root.activeScreen === "queue"') : main_qml.index('visible: root.activeScreen === "playlists"')]
    playlists_panel = main_qml[main_qml.index('visible: root.activeScreen === "playlists"') : main_qml.index("Rectangle {\n        id: morePanel")]
    assert 'playCommand: "play_context_at"' in queue_panel
    assert 'playCommand: "start_queue_item"' not in queue_panel
    assert 'playCommand: "start_playlist"' in playlists_panel
    assert "function itemPayload(item)" in main_qml
    assert "JSON.stringify" in main_qml
    assert "artist: item.artist || \"\"" in main_qml
    assert "album: item.album || \"\"" in main_qml
    assert "text: panel.trackQueue ? panel.queueSubtitle(mediaRow.modelData)" in main_qml
    assert "djconnect.playMediaItem(panel.playCommand, panel.itemPayload(modelData), true)" in main_qml
    assert 'onClicked: root.activeScreen = "now"' not in main_qml[main_qml.index('visible: root.activeScreen === "queue"') : main_qml.index('visible: root.activeScreen === "playlists"')]
    assert 'readonly property bool hasPlayableUri: !!panel.playableUri(modelData)' in media_list_component
    assert "enabled: hasPlayableUri && panel.playbackAvailable && !panel.loading" in media_list_component
    assert "&& !panel.modelUpdatePending && !djconnect.mediaPlaybackBusy" in media_list_component
    assert "visible: panel.matches.length === 0" in main_qml
    assert "djconnect.loadQueue()" in main_qml
    assert "djconnect.loadPlaylists()" in main_qml
    assert "onRefreshRequested: djconnect.loadQueue(true)" in main_qml
    assert "onRefreshRequested: djconnect.loadPlaylists(true)" in main_qml
    assert "djconnect.manualRefresh()" in main_qml
    assert "component RefreshIconButton" in main_qml
    assert main_qml.count("RefreshIconButton {") >= 7
    logs_qml = qml_root.joinpath("LogsView.qml").read_text(encoding="utf-8")
    assert 'iconName: "refresh"' in logs_qml and "backend.refreshLogs()" in logs_qml
    assert main_qml.count('text: root.tr("refresh")') == 1
    assert main_qml.count("Layout.preferredHeight: 48") >= 2
    assert "anchors.topMargin: 16" in main_qml
    assert 'djconnect.haUrl.length ? djconnect.haUrl : "http://homeassistant.local:8123"' in main_qml
    assert "djconnect.outputDeviceChoices" in main_qml
    assert 'textRole: "name"' in main_qml
    assert "controlOutputDeviceCombo.displayName(index)" in main_qml
    assert "property var deviceChoices" in main_qml
    assert 'property string noOutputDeviceLabel: root.tr("none")' in main_qml
    assert "djconnect.setOutputDevice" in main_qml
    assert "djconnect.setOutputChoice" in main_qml
    assert "controlPanel.adjustVolume(-10)" in main_qml
    assert "controlPanel.adjustVolume(10)" in main_qml
    assert 'text: "-"' in main_qml
    assert 'text: "+"' in main_qml
    assert "id: nowPanel" in main_qml
    assert 'visible: root.activeScreen === "now"' in main_qml
    # Mood is the server-owned DJ Session setting, not a second local Now Playing control.
    assert "id: nowMoodButton" not in main_qml
    assert "id: moodPopover" not in main_qml
    session_qml = qml_root.joinpath("SessionScreen.qml").read_text(encoding="utf-8")
    assert 'objectName: "sessionToolbarMood"' in session_qml
    assert 'screen.openChoice("mood", moodButton)' in session_qml
    assert "id: controlPanel" in main_qml
    assert 'visible: root.activeScreen === "control"' in main_qml
    assert 'root.tr("control")' in main_qml
    assert "id: controlOutputDeviceCombo" in main_qml
    assert "function selectedIndex()" in main_qml
    assert "readonly property int confirmedOutputIndex: selectedIndex()" in main_qml
    assert "currentIndex = confirmedOutputIndex" in main_qml
    assert "onModelChanged: Qt.callLater(restoreConfirmedIndex)" in main_qml
    assert "displayText: confirmedOutputIndex > 0 ? displayName(confirmedOutputIndex)" in main_qml
    assert 'text: "🔊"' not in main_qml
    assert "wrapMode: Text.Wrap" in logs_qml
    assert 'text: view.tr("log") + ": " + view.backend.logFile' in logs_qml
    assert "djconnect.cachedImageUrl(modelData.imageUrl)" not in main_qml
    assert "sourceSize.width: 68" in main_qml
    assert "sourceSize.height: 68" in main_qml
    assert "sourceSize.width: width" in main_qml
    assert "sourceSize.height: height" in main_qml
    assert main_qml.count("cache: false") >= 1
    assert "height: 92" in main_qml
    assert "color: BrandTheme.alpha(BrandTheme.colors.surface, \"99\")" not in main_qml
    assert "Layout.preferredHeight: 178" in main_qml
    assert "Layout.preferredHeight: 126" in main_qml
    assert "Layout.preferredHeight: 76" in main_qml
    assert 'color: djconnect.paired ? (djconnect.backendAvailable ? BrandTheme.colors.success : BrandTheme.colors.danger) : BrandTheme.colors.warning' in main_qml
    assert "width: 14" in main_qml
    assert "height: 14" in main_qml
    assert "id: ambient" not in main_qml
    assert main_qml.count("AppBackground {}") >= 4
    assert "MediaListArtwork {" in main_qml
    media_artwork_qml = qml_root.joinpath("MediaListArtwork.qml").read_text(encoding="utf-8")
    assert 'objectName: "mediaArtworkRaw"' in media_artwork_qml
    assert 'objectName: "mediaArtworkRounded"' in media_artwork_qml
    assert 'source: tile.cropAllowed ? tile.artworkSource : ""' in media_artwork_qml
    assert "id: mediaText" in main_qml
    assert 'objectName: "mediaPlayIndicator"' in main_qml
    assert 'objectName: "mediaSearchInput"' in main_qml
    assert 'keyboardName: "mediaSearchKeyboard"' in main_qml
    assert "mediaRows.model = matches" in main_qml
    assert "component PlaybackPositionControl: RowLayout" in main_qml
    assert main_qml.count("PlaybackPositionControl {") == 2
    assert "seekPointer.lease > 0 ? seekPointer.draftMs : djconnect.pendingSeekPositionMilliseconds" in main_qml
    assert "previewMs >= 0 ? previewMs : djconnect.compactPlaybackPositionMilliseconds" in main_qml
    assert "value: playbackPosition.displayedPositionMs" in main_qml
    playback_position = main_qml[main_qml.index("component PlaybackPositionControl:") : now_start]
    assert "commitTarget(ticket, targetAt(mouse.x))" in playback_position
    assert "seekPointer.commitTarget(lease, Math.round(value))" in playback_position
    assert "Math.abs(target - djconnect.compactPlaybackPositionMilliseconds) < 500" in playback_position
    assert "djconnect.commitPlaybackSeekMilliseconds(ticket, target)" in playback_position
    assert 'objectName: playbackPosition.controlPage ? "controlPlaybackTime" : "nowPlaybackTime"' in playback_position
    assert "playbackPosition.playbackTime(playbackPosition.displayedPositionMs)" in playback_position
    assert "playbackPosition.playbackTime(djconnect.durationMilliseconds)" in playback_position
    assert 'iconName: djconnect.playing ? "pause" : "play"' in main_qml
    assert 'iconName: "previous"' in main_qml
    assert 'iconName: "next"' in main_qml
    assert 'iconName: "shuffle"' in main_qml
    assert "repeatOne" in main_qml
    assert "repeatOff" in main_qml
    assert "to: 60" in main_qml
    assert 'objectName: "controlVolumePercent"' in main_qml
    assert 'djconnect.volume + "%" : "–"' in main_qml
    assert "property var timeoutChoices: [30, 60, 90, 120, 180, 240, 300, 600]" in main_qml
    assert "returnToNowBox" not in main_qml
    logs = files("djconnect_pi.qml").joinpath("LogsView.qml").read_text(encoding="utf-8")
    assert "LogsView {" in main_qml
    assert "view.backend.copyLogs()" in logs
    assert "view.clearRequested()" in logs
    assert 'iconName: "trash"' in logs
    assert "SearchKeyboardDock {" in logs
    assert 'iconName === "trash"' in files("djconnect_pi.qml").joinpath("FeatureIcon.qml").read_text(encoding="utf-8")
    assert "root.clearLogsConfirmOpen = true" in main_qml
    assert 'root.tr("clear_logs_confirm_title")' in main_qml
    assert 'root.tr("clear_logs_confirm_message")' in main_qml
    assert "djconnect.clearLogs()" in main_qml
    assert "pairCodeField" not in main_qml
    assert "djconnect.pair(pairCodeField.text)" not in main_qml
    assert 'root.tr("pairing_blocked")' not in main_qml
    assert 'root.tr("dismiss")' not in main_qml
    assert 'text: "DJConnect Pi"' not in main_qml
    assert 'text: "DJ"' not in main_qml
    assert "djconnect.quitApp()" not in main_qml


def test_qml_has_bottom_navigation_bar() -> None:
    main = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    icons = files("djconnect_pi.qml").joinpath("FeatureIcon.qml").read_text(encoding="utf-8")
    nav = main[main.index("id: bottomNav"):main.index("id: pairingPanel")]
    more = main[main.index("id: morePanel"):main.index("id: trackInsightPanel")]
    assert "component MenuIcon: FeatureIcon" in main
    for icon in ("trackInsight", "discover", "heart"):
        assert f'iconName === "{icon}"' in icons
    destinations = ['screen: "session"', 'screen: "queue"',
                    'screen: "trackinsight"', 'screen: "discover"', 'screen: "more"']
    offsets = [nav.index(destination) for destination in destinations]
    assert offsets == sorted(offsets)
    assert nav.count("screen:") == 5
    assert "root.activeScreen = modelData.screen" in nav
    assert "radius: height / 2" in nav
    assert "GridLayout" in more and "columns: root.width < 900 ? 1 : Math.max(2, Math.floor(width / 420))" in more
    more_keys = [
        "ask_dj", "session_history", "music_dna", "playlists", "games", "settings",
        "logs", "about", "legal", "privacy", "feedback_share",
    ]
    offsets = [more.index(f'root.tr("{key}")') for key in more_keys]
    assert offsets == sorted(offsets)
    assert 'root.tr("queue")' not in more
    assert 'root.activeScreen = "control"' not in more
    assert "djconnect.showLogs()" in more
    assert "djconnect.loadQueue()" in nav and "djconnect.loadPlaylists()" in more
    assert "djconnect.loadAskDjHistory()" in more and "sharedSessionScreen.openArchive()" in more


def test_qml_ask_dj_screen_keeps_history_actions_and_text_composer() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    ask_dj_block = main_qml[main_qml.index("id: askDjPanel") : main_qml.index("GamesPanel {")]

    assert 'visible: root.activeScreen === "askdj"' in main_qml
    assert "component AskDjGradientButton" in main_qml
    action_button = main_qml[main_qml.index("component AskDjGradientButton"):main_qml.index("component MenuIcon")]
    assert "background: GlassSurface" in action_button
    assert "pressed: askDjButton.down" in action_button
    assert "focused: askDjButton.activeFocus" in action_button
    assert "djconnect.refreshAskDjHistory()" in ask_dj_block
    assert "id: askDjRefreshButton" in ask_dj_block
    assert "loading: djconnect.askDjHistoryLoading" in ask_dj_block
    assert "RefreshIconButton" in ask_dj_block
    assert "onAccepted: askDjPanel.submitSearch()" in ask_dj_block
    assert "onSubmitted: askDjPanel.submitSearch()" in ask_dj_block
    assert "id: askDjClearButton" in ask_dj_block
    assert 'ToolTip.text: root.tr("ask_dj_clear_chat")' in ask_dj_block
    assert 'iconName: "trash"' in ask_dj_block
    assert "visible: askDjPanel.hasSavedMessages" in ask_dj_block
    assert "enabled: visible && !askDjPanel.historyOffline && !djconnect.askDjBusy" in ask_dj_block
    assert "root.askDjClearConfirmOpen = true" in ask_dj_block
    assert "id: askDjClearConfirmPanel" in main_qml
    assert "visible: root.askDjClearConfirmOpen" in main_qml
    assert 'root.tr("ask_dj_clear_confirm_title")' in main_qml
    assert 'root.tr("ask_dj_clear_confirm_message")' in main_qml
    assert "djconnect.clearAskDjHistory(root.askDjClearConfirmationRevision)" in main_qml
    assert "visible: djconnect.askDjBusy" in main_qml
    assert "enabled: !djconnect.askDjBusy" in main_qml
    assert 'messages.length === 0 || djconnect.askDjDeliveryKey === "ask_dj_clear_unconfirmed"' in main_qml
    assert 'djconnect.askDjDeliveryKey !== "ask_dj_clear_unconfirmed"' in ask_dj_block
    assert 'root.tr("ask_dj_readonly_hint")' not in ask_dj_block
    assert "djconnect.sendAskDjAction(payload)" in ask_dj_block
    assert "djconnect.sendAskDjFollowupAction(pending.messageKey, actionIndex, payload)" in ask_dj_block
    assert 'objectName: "askDjChatBar"' in ask_dj_block
    assert "const question = askDjChatInput.text.trim()" in ask_dj_block
    assert "djconnect.sendAskDjQuestion(question)" in ask_dj_block
    assert 'keyboardName: "askDjChatKeyboard"' in ask_dj_block
    assert 'objectName: "askDjSearchInput"' in ask_dj_block
    assert 'root.tr("ask_dj_input_placeholder")' not in ask_dj_block
    assert 'root.tr("send")' not in ask_dj_block
    assert "djconnect.sendAskDjMessage" not in ask_dj_block
    assert "djconnect.clearAskDjHistory" not in ask_dj_block
    assert "component AskDjKeyButton" not in main_qml
    assert "id: askDjKeyboard" not in ask_dj_block
    assert "property bool askDjKeyboardOpen" not in main_qml
    assert "function insertAskDjKey" not in ask_dj_block
    assert "function deleteAskDjText" not in ask_dj_block
    assert 'root.tr("replay_audio")' not in ask_dj_block
    assert "Qt.openUrlExternally(modelData.audioUrl)" not in ask_dj_block
    assert "modelData.announcementDelivery" in ask_dj_block
    assert 'root.tr("dj_announcement_delivered_ha_speaker")' in ask_dj_block
    assert 'objectName: "askDjPollTimer"' in main_qml
    assert "onTriggered: djconnect.pollAskDjHistory()" in main_qml
    assert "function scrollAskDjToTop()" in main_qml
    assert 'if (root.activeScreen === "askdj")' in main_qml
    assert "function onAskDjChanged()" in main_qml
    assert "view.positionViewAtIndex(selectedRow, ListView.Center)" in ask_dj_block
    assert "modelData.displayTime || \"\"" in ask_dj_block
    assert "id: askDjActionButton" in ask_dj_block
    assert "modelData.actions || []" in ask_dj_block
    assert "modelData.isMedia" in ask_dj_block
    assert "modelData.isOutput" in ask_dj_block
    assert "modelData.items || []" in ask_dj_block
    assert "modelData.time ||" in ask_dj_block
    artwork_source = 'source: djconnect.askDjArtworkUrl(modelData.imageUrl || "", djconnect.haUrl)'
    assert ask_dj_block.count(artwork_source) == 2
    assert 'source: djconnect.askDjArtworkUrl(attachmentCard.modelData.url || "", djconnect.haUrl)' in ask_dj_block
    assert 'text: modelData.isOutput ? root.tr(modelData.outputActive ? "ask_dj_output_active" : "activate")' in ask_dj_block
    assert 'modelData.isMedia ? root.tr("play_now")' in ask_dj_block
    assert "onClicked: activateAction()" in ask_dj_block
    assert "requestAskDjIdleSuggestion" not in ask_dj_block
    assert "playAskDjAction" not in ask_dj_block


def test_qml_ask_dj_track_insight_has_compact_readonly_rendering() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    ask_dj_block = main_qml[main_qml.index("id: askDjPanel") : main_qml.index("GamesPanel {")]

    assert "modelData.trackInsight && modelData.musicDnaMatch" in ask_dj_block
    assert 'root.tr("music_dna_match") + " " + (modelData.musicDnaMatch || "")' in ask_dj_block
    metric_block = ask_dj_block[
        ask_dj_block.index("modelData.trackInsight && modelData.items && modelData.items.length > 0")
        : ask_dj_block.index("visible: !!modelData.trackInsightDetailSections")
    ]
    assert "trackInsightMetricContent.implicitWidth" in metric_block
    assert 'modelData.value || ""' in metric_block
    assert "Button {" not in metric_block and "TapHandler {" not in metric_block
    assert "[modelData.source || \"\", modelData.confidence || \"\"].filter" in ask_dj_block
    assert "modelData.trackInsightDetailSections.length > 0" in ask_dj_block
    assert "root.trackInsightLabel(modelData.title || modelData.kind || \"\")" in ask_dj_block
    assert "root.trackInsightLabel(modelData.title || modelData.id || modelData.kind || \"\")" in ask_dj_block
    assert "!modelData.trackInsight && modelData.items && modelData.items.length > 0" in ask_dj_block
    assert ask_dj_block.count('border.color: root.moodColor("focus")') >= 4
    assert 'border.color: systemBubble ? BrandTheme.alpha(BrandTheme.colors.border, "6a") : (userBubble ? "#a5b4fc" : root.moodColor("accent"))' not in ask_dj_block
    assert 'border.color: modelData.musicDna ? BrandTheme.alpha(BrandTheme.colors.border, "6a") : root.moodColor("accent")' not in ask_dj_block
    assert 'border.color: modelData.metadataContext ? BrandTheme.alpha(BrandTheme.colors.border, "6a") : ((modelData.source === "inferred"' not in ask_dj_block


def test_qml_now_playing_hides_favorite_and_track_insight_buttons() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    now_block = main_qml[main_qml.index("id: nowPanel") : main_qml.index("id: controlPanel")]

    assert 'root.tr("add_to_favorites")' not in now_block
    assert "djconnect.saveCurrentTrack()" not in now_block
    assert 'root.tr("track_insight")' not in now_block
    assert 'root.activeScreen = "trackinsight"' not in now_block
    assert "djconnect.openTrackInsight()" not in now_block
    assert "id: nowRefreshButton" in now_block
    assert "RefreshIconButton" in now_block
    assert "onClicked: djconnect.manualRefresh()" in now_block


def test_qml_control_screen_has_favorite_icon_between_shuffle_and_repeat() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    control_block = main_qml[main_qml.index("id: controlPanel") : main_qml.index("id: settingsPanel")]

    assert 'iconName: "shuffle"' in control_block
    assert 'iconName: djconnect.currentTrackFavorite ? "heartFilled" : "heart"' in control_block
    assert 'iconName: djconnect.repeat === "track" ? "repeatOne" : djconnect.repeat === "context" ? "repeat" : "repeatOff"' in control_block
    assert "enabled: djconnect.favoriteAvailable && !djconnect.favoriteBusy" in control_block
    assert "if (djconnect.currentTrackFavorite) djconnect.removeCurrentTrackFavorite()" in control_block
    assert "else djconnect.saveCurrentTrack()" in control_block
    assert control_block.index('iconName: "shuffle"') < control_block.index('iconName: djconnect.currentTrackFavorite ? "heartFilled" : "heart"')
    assert control_block.index('iconName: djconnect.currentTrackFavorite ? "heartFilled" : "heart"') < control_block.index('iconName: djconnect.repeat === "track"')
    assert 'control.iconName === "heart" || control.iconName === "heartFilled"' in main_qml


def test_qml_track_insight_panel_renders_contract_fields() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    panel = main_qml[main_qml.index("id: trackInsightPanel") : main_qml.index("component DiscoveryArtwork")]

    assert 'visible: root.activeScreen === "trackinsight"' in main_qml
    assert 'property string requestedInsightKey: ""' in panel
    assert "onAutoInsightKeyChanged: {" in panel
    assert "Qt.callLater(requestInsightIfVisible)" in panel
    withdrawal = panel.split("onAutoInsightSurfaceActiveChanged:", 1)[1].split("onShouldRetryRenewalChanged:", 1)[0]
    assert "if (!autoInsightSurfaceActive)" in withdrawal
    assert 'requestedInsightKey = ""' in withdrawal and "clearAnalysisReading()" in withdrawal
    assert "autoInsightKey === requestedInsightKey" in panel
    assert "djconnect.openTrackInsight()" in panel
    assert "function trackInsightLabel(value)" in main_qml
    assert '"summary": "track_insight_summary"' in main_qml
    assert '"energy": "track_insight_energy"' in main_qml
    assert "root.trackInsightLabel(modelData.title || modelData.kind || \"\")" in panel
    assert "root.trackInsightLabel(modelData.title || modelData.kind || modelData.id || \"\")" in panel
    # These content cards now use the shared material instead of transparent boxes.
    assert panel.count("GlassSurface {") >= 4
    assert "hero: true" in panel
    assert "TrackInsightHeroArtwork {" in panel
    assert 'color: BrandTheme.colors.surface' not in panel
    assert 'objectName: "trackInsightSubjectHero"' in panel
    assert 'objectName: "trackInsightAnalysisCard"' in panel
    assert 'objectName: "trackInsightHeroMotionArea"' in panel
    assert 'Layout.minimumHeight: root.wallProfile ? 104 : 96' in panel
    assert 'width: Math.max(0, trackInsightScroll.availableWidth)' in panel
    assert "Layout.fillHeight: true" in panel
    assert 'objectName: "trackInsightRefresh"' in panel
    assert "loading: djconnect.trackInsightLoading" in panel
    assert "LoadingSpinner {" not in panel
    assert "djconnect.refreshTrackInsight()" in panel
    assert "canRefresh: trackInsightPanel.canRequestAnalysis && trackInsightPanel.hasAnalysis" in panel
    assert 'root.tr("track_insight_empty")' in panel
    assert "djconnect.trackInsightError" in panel
    assert "djconnect.trackInsightTitle" in panel
    assert "djconnect.trackInsightArtist" in panel
    assert "djconnect.trackInsightAlbum" in panel
    assert "djconnect.trackInsightImageUrl" in panel
    assert "djconnect.trackInsightText" in panel
    assert "djconnect.trackInsightItems" in panel
    assert "djconnect.trackInsightSections" in panel
    assert "TrackInsightAmbient {" in panel
    assert 'objectName: "trackInsightPlaybackTime"' not in panel
    assert 'objectName: "trackInsightProgress"' in panel
    assert "TrackInsightPlaybackBars {" in panel
    assert "djconnect.trackInsightVisualizer.available === true" in panel
    assert "visualizerData: djconnect.trackInsightVisualizer" in panel
    assert "motionActive: trackInsightSubject.motionActive && inViewport" in panel
    assert 'gradientStart: MoodTheme.moodColor(root.appearanceMood, "gradientStart")' in panel
    assert "modelData.value || \"\"" in panel
    assert "modelData.details || []" in panel
    assert panel.count('border.color: root.moodColor("focus")') >= 2
    assert 'border.color: BrandTheme.colors.border' not in panel
    assert 'border.color: modelData.musicDna ? BrandTheme.alpha(BrandTheme.colors.border, "6a") : root.moodColor("accent")' not in panel
    assert 'border.color: modelData.metadataContext ? BrandTheme.alpha(BrandTheme.colors.border, "6a") : BrandTheme.colors.border' not in panel
    assert "bpm" not in panel.casefold()
    assert "key-signature" not in panel.casefold()


def test_qml_music_discovery_nav_and_panel() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    nav_block = main_qml[main_qml.index("id: bottomNav") : main_qml.index("id: pairingPanel")]
    discover_block = main_qml[main_qml.index("id: musicDiscoveryPanel") : main_qml.index("id: musicDnaPanel")]

    assert '{screen: "discover", key: "music_discovery", icon: "discover"}' in nav_block
    assert "root.activeScreen === modelData.screen" in nav_block
    assert "root.activeScreen = modelData.screen" in nav_block
    assert "djconnect.loadMusicDiscovery()" in main_qml
    assert 'root.tr("music_discovery_requires_music_dna")' in discover_block
    assert "root.openMusicDnaPrompt(true)" in discover_block
    assert 'objectName: "discoveryIntroduction"' in discover_block
    assert 'message: root.tr("music_discovery_introduction")' in discover_block
    assert "id: discoveryRefreshButton" in discover_block
    assert "RefreshIconButton" in discover_block
    assert "loading: djconnect.musicDiscoveryBusy" in discover_block
    assert "djconnect.refreshMusicDiscovery()" in discover_block
    assert "id: discoveryMusicDnaDisabledColumn" in discover_block
    assert "djconnect.musicDnaConsentKnown ? !djconnect.musicDnaEnabled" in discover_block
    assert ": djconnect.musicDiscoveryDnaDisabled" in discover_block
    assert "sections.length === 0 && !djconnect.musicDiscoveryBusy" in discover_block
    assert "&& djconnect.musicDiscoveryError.length === 0" in discover_block
    assert 'root.tr("music_dna_disabled")' in discover_block
    assert 'text: root.tr("music_discovery_enable")' in discover_block
    assert "orientation: ListView.Horizontal" in discover_block
    assert "model: shelf.modelData.items" in discover_block
    assert "model: musicDiscoveryPanel.shelfLayout" in discover_block
    assert "onClicked: discoveryDetail.showRecommendation(recommendation, recommendationArtwork)" in discover_block
    detail = discover_block[discover_block.index("id: discoveryDetail"):]
    assert "djconnect.playMusicDiscoveryItem" not in discover_block[:discover_block.index("id: discoveryDetail")]
    assert "djconnect.playMusicDiscoveryItem(discoveryDetail.item.payload, discoveryDetail.item._media_key" in detail
    assert "discoveryDetail.item.playable" in detail
    assert "djconnect.musicDiscoveryFeedbackSupported" in detail
    assert "djconnect.sendMusicDiscoveryFeedback(item.payload, value, item._media_key" in detail
    assert 'labelsForCodes(item.reasonSources, "music_discovery_source_")' in detail
    assert "item.qualityScore" in detail
    assert "modelData.relevance" not in discover_block


@pytest.mark.parametrize("width", (720, 1200))
@pytest.mark.parametrize("surface", ("mood", "artist-covers", "track-covers"))
def test_qml_music_dna_matches_mood_and_library_artwork_pixels(
    tmp_path: Path, width: int, surface: str,
) -> None:
    probe = Path(__file__).parent / "probes/music_dna_mood_readback.py"
    args = [sys.executable, str(probe), str(width), str(tmp_path / "music-dna.json")]
    if surface != "mood":
        args.append(f"--{surface}")
    result = subprocess.run(
        args, env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_music_dna_enable_is_available_in_disabled_screen() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    settings_block = main_qml[main_qml.index("id: settingsPanel") : main_qml.index("MediaListPanel {")]
    music_dna_block = main_qml[main_qml.index("id: musicDnaPanel") : main_qml.index("id: askDjPanel")]

    assert "root.musicDnaDisableConfirmOpen = true" in settings_block
    assert "root.openMusicDnaPrompt(false)" in settings_block
    assert "root.musicDnaClearConfirmOpen = true" in settings_block
    assert "djconnect.clearMusicDna()" not in settings_block
    assert "djconnect.setMusicDnaEnabled(!djconnect.musicDnaEnabled)" not in music_dna_block
    assert "djconnect.clearMusicDna()" not in music_dna_block
    assert "root.openMusicDnaPrompt(false)" in music_dna_block
    assert "musicDnaProfileRead.refreshProfile()" in music_dna_block
    assert "settingsMusicDnaRead.refreshProfile()" in settings_block
    assert "visible: !djconnect.musicDnaEnabled" in music_dna_block
    assert 'objectName: "musicDnaOptInHero"' in music_dna_block
    assert 'iconName: "lock"' in music_dna_block
    assert 'iconName: "sparkles"' in music_dna_block
    assert 'text: root.tr("music_dna_enable")' in music_dna_block
    assert "enabled: !djconnect.musicDnaBusy" in music_dna_block
    assert "Layout.preferredHeight: 56" in music_dna_block
    assert 'root.tr("music_dna_enabled")' not in music_dna_block
    assert "id: musicDnaRefreshButton" in music_dna_block
    assert "loading: djconnect.musicDnaBusy" in music_dna_block
    assert "RefreshIconButton" in music_dna_block


def test_qml_music_dna_opt_in_submits_only_in_confirmation_sheet() -> None:
    main = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    sheet = main[main.index("id: musicDnaOptIn") : main.index("id: clearLogsConfirmPanel")]
    assert main.count("djconnect.setMusicDnaEnabled(true, revision)") == 1
    assert main.count("djconnect.acceptMusicDiscoveryConsent(revision)") == 1
    assert "profileRevision === djconnect.musicDnaContextRevision" in sheet
    assert "if (!musicDnaOptIn.opened || !enabled) return" in sheet
    assert "if (discoveryConsent) djconnect.acceptMusicDiscoveryConsent(revision)" in sheet
    assert "else djconnect.setMusicDnaEnabled(true, revision)" in sheet


def test_qml_demo_changes_return_to_session_or_show_unpaired_setup() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")

    leave_demo = main_qml.split("function leaveDemoMode()", 1)[1].split("component AppPageToolbar", 1)[0]
    assert 'djconnect.exitDemoMode()\n        root.activeScreen = "session"' in leave_demo
    demo_button = main_qml.split('objectName: "settingsDemoMode"', 1)[1].split('objectName: "settingsWebSocketFastPath"', 1)[0]
    assert 'text: djconnect.demoMode ? root.tr("exit_demo") : root.tr("start_demo_mode")' in demo_button
    assert 'if (djconnect.enterDemoMode()) {' in demo_button
    assert 'root.activeScreen = "session"' in demo_button
    assert "visible: !root.splashVisible && !djconnect.paired && !djconnect.demoMode" in main_qml
    assert "onStopDemoRequested: root.leaveDemoMode()" in main_qml.split("id: sharedSessionScreen", 1)[1]


def test_qml_screen_blanking_wakes_on_tap() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")

    assert "property bool forceScreenAwake: false" in main_qml
    assert "property bool forceBrightnessFull: false" in main_qml
    assert "property bool suppressNextNowPanelTap: false" in main_qml
    assert "property double lastWakeDisplayAt: 0" in main_qml
    assert "property int wakeDisplayDebounceMs: 800" in main_qml
    assert "property bool screenBlanked: djconnect.screenTimeoutSeconds > 0 && idleTimer.expired && !root.forceScreenAwake" in main_qml
    assert "root.screenBlanked || root.forceBrightnessFull" in main_qml
    assert "id: forcedWakeTimer" in main_qml
    assert "returnToNowTimer" not in main_qml
    assert "interval: 10000" in main_qml
    temporary_wake = main_qml[main_qml.index("function temporaryWake(") : main_qml.index("component PurpleButton")]
    assert "root.forceScreenAwake = true" in temporary_wake
    assert "activeScreen" not in temporary_wake
    assert "function onTemporaryWakeRequested(seconds)" in main_qml
    assert "id: djResponseOverlay" in main_qml
    assert "id: djResponseTimer" in main_qml
    assert "djconnect.djResponseVisible" in main_qml
    assert "djconnect.djResponseText" in main_qml
    assert "djconnect.clearDjResponse()" in main_qml
    assert 'detailText: root.tr("dj_response")' in main_qml
    assert "id: albumQuickPlay" not in main_qml
    assert "id: albumQuickPlayIcon" not in main_qml
    assert "function onScreenshotRequested()" in main_qml
    assert "function onDebugScreenRequested(screen)" in main_qml
    assert 'screen === "queue"' in main_qml
    assert 'screen === "playlists"' in main_qml
    assert 'screen === "logs"' in main_qml
    assert 'screen === "about"' in main_qml
    assert "function wakeDisplay()" in main_qml
    wake_display = main_qml[main_qml.index("function wakeDisplay()") : main_qml.index("onActiveScreenChanged: {")]
    assert "var now = Date.now()" in wake_display
    assert "now - root.lastWakeDisplayAt < root.wakeDisplayDebounceMs" in wake_display
    assert "root.lastWakeDisplayAt = now" in wake_display
    assert "djconnect.wakeDisplay()" in wake_display
    assert "root.recordActivity()" in wake_display
    record_activity = main_qml[main_qml.index("function recordActivity()") : main_qml.index("function restartIdleTimer()", main_qml.index("function recordActivity()"))]
    assert "var wasBlanked = root.screenBlanked" in record_activity
    assert "root.restartIdleTimer()" in record_activity
    assert "if (root.forceScreenAwake && forcedWakeTimer.running)" in record_activity
    assert "forcedWakeTimer.restart()" in record_activity
    assert "if (wasBlanked)" in record_activity
    assert "activeScreen" not in record_activity
    assert "root.suppressNextNowPanelTap = true" in record_activity
    assert "root.hideTransientUi()" in record_activity
    hide_transient = main_qml[main_qml.index("function hideTransientUi()"):main_qml.index("function restoreSessionFromSleep()")]
    assert "sharedSessionScreen.closeSearchForSleep()" in hide_transient
    session_qml = files("djconnect_pi.qml").joinpath("SessionScreen.qml").read_text(encoding="utf-8")
    close_search = session_qml[session_qml.index("function closeSearchForSleep()"):session_qml.index("function restoreSearchControlFocus()")]
    assert "pendingArchiveSearchReturn = null" in close_search
    assert "if (searchPanel.showing) searchPanel.closeSearch()" in close_search
    assert "djconnect.refresh()" in record_activity
    assert "function restartIdleTimer()" in main_qml
    assert "onActiveScreenChanged: {" in main_qml
    assert "root.restartIdleTimer()" in main_qml
    assert "if (root.suppressNextNowPanelTap)" in main_qml
    assert "root.suppressNextNowPanelTap = false" in main_qml
    assert "root.splashVisible = true" not in record_activity
    assert "splashTimer.restart()" not in record_activity
    screenshot_handler = main_qml[main_qml.index("function onScreenshotRequested()") : main_qml.index("function onDebugScreenRequested(screen)")]
    assert "root.wakeDisplay()" in screenshot_handler
    assert "Qt.callLater(brightnessOverlay.captureWindow)" in screenshot_handler
    assert "grabToImage" not in screenshot_handler
    assert "z: -1000" in main_qml
    blackout = main_qml.index("id: brightnessOverlay")
    assert "djconnect.saveWindowScreenshot(root)" in main_qml[blackout : main_qml.index("id: screenWakeOverlay")]
    activity_catcher = main_qml[main_qml.rindex("MouseArea {", 0, blackout) : blackout]
    assert "z: 199" in activity_catcher
    assert "enabled: !root.screenBlanked" in activity_catcher
    wake_overlay = main_qml[main_qml.index("id: screenWakeOverlay"):]
    assert "parent: Overlay.overlay" in wake_overlay
    assert "visible: root.screenBlanked" in wake_overlay
    assert "closePolicy: Popup.NoAutoClose" in wake_overlay
    assert "root.wakeDisplay()" in wake_overlay
    assert "root.showTrackArtwork(sharedSessionScreen.trackArtworkAvailable, true)" in wake_overlay
    assert "root.recordActivity()" in activity_catcher
    assert "mouse.accepted = false" in activity_catcher
    assert "color: root.color" in main_qml
    assert "function onWakeScreenRequested()" in main_qml
    assert "forcedWakeTimer.restart()" in main_qml
    assert "opacity: root.screenBlanked ? 1 : root.brightnessOverlayOpacity" in main_qml


def test_qml_has_backend_toast_overlay() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")

    assert "id: toast" in main_qml
    assert "id: toastGlow" not in main_qml
    assert "djconnect.toastVisible" in main_qml
    assert "djconnect.toastText" in main_qml
    assert "djconnect.toastIcon" in main_qml
    toast_block = main_qml[main_qml.index("id: toast") : main_qml.index("id: versionMismatchPanel")]
    assert "MenuIcon {" in toast_block
    assert "iconName: djconnect.toastIcon" in toast_block
    assert "Canvas {" not in toast_block
    assert "Behavior on opacity" in main_qml
    assert "scale: djconnect.toastVisible ? 1 : 0.94" in toast_block
    assert "Behavior on scale" in toast_block
    assert "SequentialAnimation on border.color" in toast_block
    assert 'root.moodColor("toastStart")' in main_qml
    assert 'root.moodColor("toastEnd")' in main_qml


def test_qml_has_blocking_version_mismatch_view() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")

    assert "id: versionMismatchPanel" in main_qml
    assert "djconnect.versionMismatchVisible" in main_qml
    assert "djconnect.versionMismatchText" in main_qml


@pytest.mark.parametrize("width", (720, 1200))
def test_required_update_keeps_keyboard_out_of_underlying_search(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/required_update_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=25,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_screenshot_requested_during_sleep_captures_the_awake_screen(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/screenshot_wake_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(tmp_path / "config.json"), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=25,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_startup_card_uses_visible_only_vinyl_and_spinner_motion() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    splash_block = main_qml[main_qml.index("id: splashPanel") : main_qml.index("id: toast")]

    assert "opacity: root.splashVisible ? 1 : 0" in splash_block
    assert "Behavior on opacity" in splash_block
    assert "GlassCard {" in splash_block
    assert "ModalBlocker {}" in splash_block
    assert "showCardBackground: false" in splash_block
    assert 'detailText: root.tr("tagline")' in splash_block
    assert "SessionWelcomeArtwork {" in splash_block
    assert "animate: splashPanel.animate" in splash_block
    assert "LoadingSpinner {" in splash_block
    assert "running: splashPanel.animate" in splash_block
    assert "!GlassStyle.reduceMotion" in splash_block
    assert 'root.tr("update_trying")' in main_qml


def test_qml_has_pi5_ambient_background_drift_contract() -> None:
    main_qml = files("djconnect_pi.qml").joinpath("Main.qml").read_text(encoding="utf-8")
    background = main_qml[main_qml.index("component AppBackground") : main_qml.index("component IconButton")]

    assert background.count("property real driftX: 0") == 2
    assert background.count("property real driftY: 0") == 2
    assert "motionAllowed: root.wallProfile && !root.screenBlanked" in background
    assert "&& !sessionCanvas && presented && !djconnect.reduceMotion" in background
    assert background.count("running: appCanvas.motionAllowed") == 7
    assert "duration: 18000" in background
    assert "duration: 21000" in background
    assert "duration: 20000" in background
    assert "duration: 17000" in background


def test_qml_has_update_progress_view_with_expandable_logs() -> None:
    qml_root = files("djconnect_pi.qml")
    main_qml = qml_root.joinpath("Main.qml").read_text(encoding="utf-8")
    update_qml = qml_root.joinpath("UpdateProgress.qml").read_text(encoding="utf-8")

    assert "id: updateProgressPanel" not in main_qml
    assert "djconnect.updateInProgress" not in main_qml
    assert "id: updateProgressRoot" in update_qml
    assert 'property bool wallProfile: updater.releaseProfile === "pi5-arm64"' in update_qml
    assert "width: wallProfile ? Screen.width : 720" in update_qml
    assert "SequentialAnimation on opacity" in update_qml
    assert "Component.onCompleted: updateEntrance.start()" in update_qml
    assert "id: updateProgressGlow" in update_qml


def test_qml_has_a_dedicated_pi5_wall_canvas_and_premium_banner_scale() -> None:
    qml_root = files("djconnect_pi.qml")
    main_qml = qml_root.joinpath("Main.qml").read_text(encoding="utf-8")
    update_qml = qml_root.joinpath("UpdateProgress.qml").read_text(encoding="utf-8")

    assert 'property bool wallProfile: djconnect.releaseProfile === "pi5-arm64"' in main_qml
    assert "width: wallProfile ? Screen.width : 720" in main_qml
    banner = qml_root.joinpath("AppBanner.qml").read_text(encoding="utf-8")
    assert "property bool compact: width < 900" in banner
    assert "readonly property int logoSize: dense ? 64 : compact ? 84 : 120" in banner
    assert "property int motionStandard: wallProfile ? 360 : 240" in main_qml
    assert "scale: djconnect.toastVisible ? 1 : 0.94" in main_qml
    assert "readonly property bool liquidGlassEnabled: djconnect.glassEnabled" in main_qml
    assert "BusyIndicator" not in update_qml
    assert "component AppBanner" in update_qml
    assert "AppBanner {}" in update_qml
    assert "Layout.preferredWidth: 128" not in update_qml
    assert "Layout.preferredHeight: 128" not in update_qml
    assert "updater.progress" in update_qml
    assert "updater.detailsOpen" in update_qml
    assert "updater.toggleDetails()" in update_qml
    assert "updater.logs" in update_qml
    assert "updater.currentVersion" in update_qml
    assert "updater.targetVersion" in update_qml
    assert 'updater.t("current_version")' in update_qml
    assert 'updater.t("target_version")' in update_qml
    assert 'text: "->"' in update_qml
    assert "id: updateProgressBar" in update_qml
    assert "updateProgressBar.visualPosition" in update_qml
    assert "Behavior on width" in update_qml
    assert "Layout.preferredHeight: updateProgressRoot.wallProfile ? 48 : 36" in update_qml
    assert "font.pixelSize: updateProgressRoot.wallProfile ? 28 : 22" in update_qml
    assert "id: detailsButton" in update_qml
    assert "Layout.preferredHeight: updateProgressRoot.wallProfile ? 72 : 54" in update_qml
    assert "property bool liquidGlassEnabled: true" in update_qml
    assert "#82ffffff" in update_qml
    assert "BrandTheme.colors.buttonEnd" in update_qml
    assert "id: updaterRebootButtonShell" in update_qml
    assert "anchors.bottom: remoteAccessPanel.top" in update_qml
    assert "id: updaterRebootButton" in update_qml
    assert 'text: updater.t("reboot_device")' in update_qml
    assert "updateProgressRoot.rebootConfirmOpen = true" in update_qml
    assert "visible: updateProgressRoot.rebootConfirmOpen" in update_qml
    assert 'updater.t("reboot_confirm_title")' in update_qml
    assert 'updater.t("reboot_confirm_message")' in update_qml
    assert "updater.rebootDevice()" in update_qml
    assert "id: cancelRebootButton" in update_qml
    assert 'updater.t("remote_viewing")' in update_qml
    assert "id: remoteAccessPanel" in update_qml
    assert "visible: !updater.detailsOpen" in update_qml
    assert "anchors.bottom: parent.bottom" in update_qml
    assert "updater.sshCommand" in update_qml
    assert "updater.vncCommand" in update_qml
    assert "updater.vncInstruction" in update_qml
    assert 'updater.tf("vnc_tunnel_label", updater.vncCommand)' in update_qml


def test_qml_uses_dark_djconnect_gradient_theme() -> None:
    qml_root = files("djconnect_pi.qml")
    main_qml = qml_root.joinpath("Main.qml").read_text(encoding="utf-8")
    games_qml = qml_root.joinpath("GamesPanel.qml").read_text(encoding="utf-8")

    assert "Gradient" in main_qml and "MoodTheme" in main_qml
    assert "SessionMoodCanvas {" in games_qml and "MoodTheme" in games_qml
    assert "id: splashPanel" in main_qml
    mood_theme = qml_root.joinpath("MoodTheme.js").read_text(encoding="utf-8")
    assert 'function moodColor(value, token)' in mood_theme
    assert 'function color(value, token)' in mood_theme
    assert 'BrandTheme.colors[aliases[token]]' in mood_theme
    for mood in ("chill", "groove", "energy", "party"):
        assert '"' + mood + '"' in mood_theme


def test_qml_offscreen_smoke_loads() -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    tmpdir = tempfile.gettempdir()
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "djconnect_pi.app",
            "--windowed",
            "--exit-after-ms",
            "1500",
            "--config",
            os.path.join(tmpdir, "djconnect-pi-qml-test.json"),
            "--log-file",
            os.path.join(tmpdir, "djconnect-pi-qml-test.log"),
        ],
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0
    assert "Error:" not in result.stderr


def test_qml_ask_dj_recovers_history_only_on_the_open_page(tmp_path: Path) -> None:
    probe = Path(__file__).parent / "probes/ask_dj_reconnect_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width), str(tmp_path / f"ask-dj-{width}.json")],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


def test_qml_ask_dj_deletes_only_after_confirming_the_exchange(tmp_path: Path) -> None:
    directory = Path(__file__).parent
    probe = directory / "probes/ask_dj_content_delete_readback.py"
    python_paths = [str(directory), *filter(None, [os.environ.get("PYTHONPATH")])]
    # Offscreen Qt normally exposes only an 800×800 screen, even for an
    # oversized Window. Touch routing uses global points; the wall message
    # bubble lies beyond that default screen's right edge.
    platform_config = tmp_path / "qt-touch-screen.json"
    platform_config.write_text(json.dumps({"screens": [{
        "name": "Pi test screen", "width": 1280, "height": 2048,
        "logicalDpi": 96, "logicalBaseDpi": 96,
    }]}))
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width), str(tmp_path / f"ask-dj-delete-{width}.json")],
            env={**os.environ, "PYTHONPATH": os.pathsep.join(python_paths),
                 "QT_QPA_PLATFORM": f"offscreen:configfile={platform_config}",
                 "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
            text=True,
            capture_output=True,
            timeout=40,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width,language", [(720, "nl"), (720, "de"), (1200, "nl"), (1200, "fr")])
def test_qml_settings_groups_preserve_controls_and_confirmations(tmp_path: Path, width: int, language: str) -> None:
    probe = Path(__file__).parent / "probes/settings_layout_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json"), language],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=40,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_session_composer_mood_colors_only_outer_border(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/session_composer_mood_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_saved_session_search_returns_to_results_in_one_tap(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/saved_session_search_back_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_initial_archive_read_has_one_loading_indicator(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/archive_initial_loading_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_saved_entry_opens_session_composer_with_context(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/archive_ask_question_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_session_playback_split_only_on_portrait_wide_profile(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/session_playback_split_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

@pytest.mark.parametrize("width", (720, 1200))
def test_qml_session_introduction_tracks_the_highlighted_control(width: int) -> None:
    probe = Path(__file__).parent / "probes/session_introduction_highlight.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
@pytest.mark.parametrize("playing", (False, True))
def test_qml_session_idle_avatar_offers_moments_with_retained_flow(tmp_path: Path, width: int, playing: bool) -> None:
    probe = Path(__file__).parent / "probes/session_idle_moments.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "session.json"), *(["playing"] if playing else [])],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", [720, 1200])
def test_qml_avatar_native_touch_cadence(width: int) -> None:
    probe = Path(__file__).parent / "probes/avatar_touch_cadence.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_ask_dj_generic_explore_is_context_only(tmp_path: Path, width: int) -> None:
    result = subprocess.run(
        [sys.executable, str(Path(__file__).parent / "probes" / "ask_dj_context_explore_readback.py"),
         str(width), str(tmp_path / "ask-dj-context.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_session_avatar_arbitrates_moments_and_persona_reactions(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/persona_reaction_readback.py"
    # This fixture drives actual platform press/hold/multi-tap timing, including
    # onscreen software-rendered popups. Keep each profile independent.
    result = subprocess.run(
        [sys.executable, "-u", str(probe), str(width), str(tmp_path / f"persona-{width}.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("outcome", ["uncertain", "speaker", "direct"])
def test_qml_session_reply_plays_its_offered_track_once(tmp_path: Path, outcome: str) -> None:
    directory = Path(__file__).parent
    probe = directory / "probes/session_reply_playback_readback.py"
    python_paths = [str(directory), *filter(None, [os.environ.get("PYTHONPATH")])]
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width), str(tmp_path / f"reply-play-{width}.json"), outcome],
            env={**os.environ, "PYTHONPATH": os.pathsep.join(python_paths),
                 "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_session_transport_remains_available_during_passive_poll(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/session_transport_shortcuts_readback.py"
    display = tmp_path / "offscreen.json"
    display.write_text(json.dumps({"screens": [{"width": width, "height": 720 if width == 720 else 1920}]}))
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "transport.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={display}", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=40,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (1200, 720))
def test_qml_playback_notifications_do_not_copy_the_retained_flow(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/flow_projection_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "projection.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_shared_settings_keeps_voice_compatible_with_gender() -> None:
    probe = Path(__file__).parent / "probes/shared_settings_voice_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width)],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


def test_qml_music_canvas_opens_each_screen_with_presentation_settings_collapsed() -> None:
    probe = Path(__file__).parent / "probes/music_canvas_settings_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width)],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_flow_contribution_reveal_and_context_confirm_one_exact_entry(width: int) -> None:
    probe = Path(__file__).parent / "probes/flow_contribution_context_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_flow_delete_swipe_checks_direction_at_release() -> None:
    probe = Path(__file__).parent / "probes/flow_delete_swipe_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width)],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_spotify_attribution_ignores_a_tap_across_track_changes(width: int) -> None:
    probe = Path(__file__).parent / "probes/spotify_attribution_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_horizon_banner_suspends_fully_clipped_motion(tmp_path: Path, width: int) -> None:
    pytest.importorskip("PySide6")
    display = tmp_path / "qt-horizon-screen.json"
    display.write_text(json.dumps({"screens": [{"width": 1280, "height": 2048}]}), encoding="utf-8")
    probe = Path(__file__).parent / "probes/horizon_banner_viewport_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "horizon.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={display}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_vibecast_clears_the_previous_lookup_when_the_display_changes(tmp_path: Path) -> None:
    probe = Path(__file__).parent / "probes/vibecast_lookup_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width), str(tmp_path / f"vibecast-{width}.json")],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=35,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


def test_qml_game_dpad_keeps_playing_when_activity_restarts_timeout(tmp_path: Path) -> None:
    probe = Path(__file__).parent / "probes/game_dpad_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width), str(tmp_path / f"game-{width}.json")],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=35,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_kiosk_pin_settings_and_wake(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/kiosk_pin_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
@pytest.mark.parametrize("surface", ("standalone", "session"))
def test_qml_ask_dj_receipt_expires_without_changing_recovery(tmp_path: Path, width: int, surface: str) -> None:
    probe = Path(__file__).parent / "probes/ask_dj_ack_readback.py"
    args = [sys.executable, str(probe), str(width), str(tmp_path / "receipt.json")]
    if surface == "session":
        args.append("--session")
    result = subprocess.run(
        args, env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_qml_session_track_artwork_reveals_controls_only_after_a_tap(tmp_path: Path) -> None:
    probe = Path(__file__).parent / "probes/track_artwork_readback.py"
    for width in (720, 1200):
        result = subprocess.run(
            [sys.executable, str(probe), str(width), str(tmp_path / f"track-artwork-{width}.json")],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_session_cover_animation_obeys_compact_refresh_and_visibility(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/track_artwork_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "cover.json"), "--rounded-cover-only"],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True, capture_output=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_horizon_preview_preserves_both_rounded_cover_scopes(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/track_artwork_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json"), "--horizon-cover-only"],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_track_insight_explains_playback_under_the_analyze_button(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/track_insight_empty_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_track_insight_keeps_genre_without_inventing_audio_measurements(tmp_path: Path, width: int) -> None:
    probe = Path(__file__).parent / "probes/track_insight_body_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_compact_moment_attribution_preserves_exact_source_destinations(width: int) -> None:
    probe = Path(__file__).parent / "probes/session_attribution_compact_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_page_chrome_is_transparent_above_real_scroll_viewports(tmp_path: Path, width: int) -> None:
    config = tmp_path / "qt-overlay-screen.json"
    config.write_text(json.dumps({"screens": [{
        "name": "Pi overlay screen", "width": 1280, "height": 2048,
        "logicalDpi": 96, "logicalBaseDpi": 96,
    }]}))
    result = subprocess.run(
        [sys.executable, str(Path(__file__).parent / "probes/page_overlay_readback.py"),
         str(width), str(tmp_path / "overlay-test.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={config}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True, capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PlaceholderText: Binding loop" not in result.stderr, result.stderr
