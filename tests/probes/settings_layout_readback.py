"""Render both production Settings layouts without real HA or device writes."""

import itertools
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMetaObject, QPointF, Qt, QTimer
from PySide6.QtGui import QAccessible, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QSignalSpy, QTest
from requests import Timeout
from shiboken6 import delete

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config


def wait_for(predicate):
    for _ in range(120):
        if predicate():
            return
        QTest.qWait(30)
    raise AssertionError("Settings did not reach expected state")


def descendants(item):
    yield item
    for child in item.childItems():
        # PySide can return an accessibility wrapper while a compact page unloads.
        if isinstance(child, QQuickItem):
            yield from descendants(child)


def scene_position(item):
    return item.mapToScene(item.boundingRect().topLeft())


QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
language = sys.argv[3] if len(sys.argv) > 3 else "nl"
save_config(config_path, Config(
    language=language, paired=True, device_token="fixture-token", ha_url="https://fixture.invalid",
    active_profile_type="personal", active_profile_id="fixture-profile",
    release_profile="pi5-arm64" if width == 1200 else "pi-zero-2w-arm64",
    log_level="INFO", log_file=str(config_path.with_suffix(".log")),
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._music_dna_loaded = True
backend._music_dna_consent_known = True
backend._backend_available = True

backend._music_dna_enabled = True
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 1920 if width == 1200 else 720)
window.setProperty("splashVisible", False)
window.setProperty("activeScreen", "settings")
window.requestActivate()


def item(name):
    def lookup():
        return next((child for child in descendants(window.contentItem()) if child.objectName() == name), None)
    wait_for(lambda: lookup() is not None)
    return lookup()


def screenshot(suffix):
    if len(sys.argv) > 4:
        assert window.grabWindow().save(str(Path(sys.argv[4]) / f"settings-{language}-{width}-{suffix}.png"))


try:
    scroll = item("settingsScroll")
    groups = item("settingsGroups")
    good = item("settingsAppGroup")
    wait_for(lambda: good.width() > 0 and not item("launchSplash").isVisible())
    QTest.qWait(160)
    assert abs(groups.width() - scroll.property("availableWidth")) <= 1
    cards = [item(name) for name in (
        "settingsAppGroup", "settingsProfileHeading",
        "settingsDisplayGroup", "settingsConnectionGroup", "settingsMaintenanceGroup", "settingsDeviceGroup",
    )]
    positions = [scene_position(card) for card in cards]
    assert len({round(position.x()) for position in positions}) == 1
    assert all(abs(card.width() - good.width()) <= 1 for card in cards)
    assert all(scene_position(left).y() + left.height() <= scene_position(right).y()
               for left, right in itertools.pairwise(cards))
    action = item("settingsPairAgain")
    field = next(part for part in descendants(action) if part.property("text") == backend.t("settings_pairing"))
    value = next(part for part in descendants(action) if part != action and part.property("text") == action.property("text"))
    assert scene_position(field).x() + field.width() <= scene_position(value).x()
    surface = next(child for child in descendants(action) if child.objectName() == "settingsActionSurface")
    assert surface.isVisible() and surface.height() >= 44 and surface.width() >= 44
    assert scene_position(field).x() + field.width() <= scene_position(surface).x()
    right = value.mapToScene(QPointF(value.width(), 0)).x()
    assert abs(surface.mapToScene(QPointF(surface.width(), 0)).x() - right) <= 1
    assert not any(child.objectName() in {"askDjExportButton"}
                   for child in descendants(window.contentItem()))
    assert scroll.property("contentHeight") > cards[-1].height()
    for control_name in (
        "settingsLanguage", "glassAppearanceToggle", "settingsScreenTimeout", "settingsBrightness",
        "settingsWebSocketFastPath", "sessionRefreshInterval", "profileExportButton",
        "musicDnaSettingsToggle", "musicDnaSettingsClear",
        "settingsUpdateChannel", "settingsCheckUpdates", "settingsLogLevel", "settingsOpenLocalTerminal",
        "settingsDemoMode", "settingsPairAgain", "settingsRebootDevice", "settingsShutdownDevice",
    ):
        control = item(control_name)
        assert control.height() >= 44, (control_name, control.width(), control.height())
        assert control.width() >= 48, control_name
    expected_app_order = ["settingsLanguage", "glassAppearanceToggle", "settingsDemoMode",
                          "settingsPairAgain", "settingsLogLevel"]
    app_children = {child.objectName(): child for child in descendants(good)}
    app_y = [scene_position(app_children[name]).y() for name in expected_app_order]
    assert all(a < b for a, b in itertools.pairwise(app_y)), app_y
    assert "settingsBrightness" not in app_children
    assert "settingsRebootDevice" not in app_children
    glass_ax = QAccessible.queryAccessibleInterface(item("glassAppearanceToggle"))
    assert glass_ax.text(QAccessible.Text.Name) == backend.t("glass_title")
    assert glass_ax.text(QAccessible.Text.Description).startswith(backend.t("glass_description"))
    assert item("settingsLanguage").property("currentValue") == language
    assert not item("settingsOpenLocalTerminal").isEnabled()
    # Complete the synthetic on-open profile read without a real request.
    backend._music_dna_busy = False
    backend.musicDnaChanged.emit()
    export_actions = [item("profileExportButton")]
    assert all(action.isEnabled() for action in export_actions), (
        backend.paired, backend.personalProfileExportAllowed, backend.backendAvailable,
        backend.musicDnaLoaded, backend.musicDnaEnabled, backend.musicDnaBusy,
        item("settingsPanel").property("canExportProfile"),
    )
    profile = item("settingsProfileHeading")
    dna, clear_dna, export_profile = (
        item("musicDnaSettingsToggle"), item("musicDnaSettingsClear"), item("profileExportButton")
    )
    profile_children = list(descendants(profile))
    assert all(control in profile_children for control in (dna, clear_dna, export_profile))
    assert scene_position(dna).y() < scene_position(clear_dna).y() < scene_position(export_profile).y()
    assert dna.property("fieldDescription") == backend.t("music_dna_settings_enabled_description")
    dna_action_label = next(part for part in descendants(dna)
                            if part != dna and part.property("text") == dna.property("text"))
    assert dna_action_label.property("lineCount") == 1, (width, language, dna_action_label.width())
    for action, field, label, name in (
        (clear_dna, "settings_listening_profile", "settings_clear", "profile_clear_listening_action"),
        (export_profile, "profile_export", "settings_export", "profile_export_action"),
    ):
        assert action.property("fieldLabel") == backend.t(field)
        assert action.property("text") == backend.t(label)
        assert QAccessible.queryAccessibleInterface(action).text(QAccessible.Text.Name) == backend.t(name)
    assert item("musicDnaSettingsClear").property("destructive")
    assert item("settingsRebootDevice").property("caution")
    assert all(item(name).property("destructive") for name in ("settingsPairAgain", "settingsShutdownDevice"))

    revision = backend.musicDnaContextRevision
    spinner = next(child for child in descendants(export_profile)
                   if child.metaObject().className().startswith("BrandBusyIndicator"))
    backend.profileExportProgress.emit(revision, "saving")
    wait_for(lambda: export_profile.property("busy"))
    assert not export_profile.isEnabled() and spinner.isVisible() and spinner.property("running")
    status = item("profileExportStatus")
    assert status.isVisible() and status.property("text") == backend.t("profile_export_saving")
    backend.profileExportProgress.emit(revision, "saved")
    wait_for(lambda: export_profile.isEnabled() and not export_profile.property("busy"))
    assert not spinner.isVisible() and not spinner.property("running")
    assert status.property("text") == backend.t("profile_export_saved")
    backend.profileExportProgress.emit(revision, "")

    backend.cfg.active_profile_type = "household"
    backend.cfg.active_profile_id = ""
    backend.profileChanged.emit()
    assert not backend.personalProfileExportAllowed
    assert export_profile.isEnabled()
    backend.cfg.private_session = True
    backend.profileChanged.emit()
    assert not export_profile.isEnabled()
    backend.cfg.private_session = False
    backend.cfg.active_profile_type = "personal"
    backend.cfg.active_profile_id = "fixture-profile"
    backend.profileChanged.emit()
    assert export_profile.isEnabled()

    for action in [*export_actions, item("settingsPairAgain"), item("settingsShutdownDevice")]:
        label = next(child for child in descendants(action) if child.property("text") == action.property("text") and child != action)
        assert label.property("truncated") is False
        assert label.height() >= label.property("contentHeight") - 1
    screenshot("normal")

    backend._music_dna_busy = True
    backend.musicDnaChanged.emit()
    wait_for(lambda: all(action.isEnabled() for action in export_actions))
    assert not item("musicDnaSettingsToggle").isEnabled()
    assert not item("musicDnaSettingsClear").isEnabled()
    backend._music_dna_busy = False
    backend.musicDnaChanged.emit()

    # Real focus and actual confirmation surfaces; never confirm any operation.
    for target_name, panel_property, cancel_name, loader_name in (
        ("settingsPairAgain", "resetPairingConfirmOpen", "resetPairingCancel", "resetPairingConfirmLoader"),
        ("settingsRebootDevice", "rebootConfirmOpen", "settingsRebootCancel", "settingsRebootConfirmLoader"),
        ("settingsShutdownDevice", "shutdownConfirmOpen", "settingsShutdownCancel",
         "settingsShutdownConfirmLoader"),
        ("musicDnaSettingsClear", "musicDnaClearConfirmOpen", "musicDnaClearCancel", "musicDnaClearConfirmLoader"),
        ("musicDnaSettingsToggle", "musicDnaDisableConfirmOpen", "musicDnaDisableCancel",
         "musicDnaDisableConfirmLoader"),
    ):
        loader = item(loader_name)
        assert (loader.property("item") is not None) == (width == 1200)
        target = item(target_name)
        target.forceActiveFocus(Qt.TabFocusReason)
        wait_for(lambda target=target: target.property("visualFocus"))
        QTest.qWait(180)
        target_y = scene_position(target).y()
        scroll_y = scene_position(scroll).y()
        assert scroll_y <= target_y and target_y + target.height() <= scroll_y + scroll.height() + 1
        if target_name == "settingsPairAgain":
            screenshot("focus")
        QTest.keyClick(window, Qt.Key.Key_Space)
        wait_for(lambda panel_property=panel_property: window.property(panel_property))
        cancel = item(cancel_name)
        wait_for(lambda cancel=cancel: cancel.isVisible())
        if target_name == "settingsPairAgain":
            screenshot("confirm")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, cancel.mapToScene(cancel.boundingRect().center()).toPoint())
        wait_for(lambda panel_property=panel_property: not window.property(panel_property))
        wait_for(lambda loader=loader: (loader.property("item") is not None) == (width == 1200))
    assert backend.paired and backend.musicDnaEnabled
    backend._music_dna_enabled = False
    backend.musicDnaChanged.emit()
    wait_for(lambda: not item("musicDnaSettingsClear").isVisible())
    assert all(action.isEnabled() for action in export_actions)
    assert item("musicDnaSettingsToggle").isEnabled()

    language_picker = item("settingsLanguage")
    language_picker.forceActiveFocus(Qt.TabFocusReason)
    wait_for(lambda: language_picker.property("visualFocus"))
    QTest.keyClick(window, Qt.Key.Key_Space)
    def visible_options():
        return [option for option in descendants(window.contentItem())
                if option.objectName() == "settingsChoiceOption" and option.isVisible()]
    wait_for(lambda: len(visible_options()) >= 2)
    assert language_picker.property("count") == 6
    assert all(option.property("text") for option in visible_options())
    screenshot("picker")
    QTest.keyClick(window, Qt.Key.Key_Escape)
    wait_for(lambda: not visible_options())
    assert language_picker.property("currentValue") == language

    dna_status = item("musicDnaSettingsStatusText")
    backend._music_dna_loaded = False
    backend._music_dna_consent_known = False
    backend._music_dna_busy = True
    backend._music_dna_error = ""
    backend.musicDnaChanged.emit()
    wait_for(lambda: dna_status.property("text") == backend.t("music_dna_loading_profile"))
    assert all(action.isEnabled() for action in export_actions)
    backend._music_dna_busy = False
    backend.musicDnaChanged.emit()
    wait_for(lambda: dna_status.property("text") == backend.t("music_dna_profile_unavailable"))
    backend._music_dna_error = "Fixture: could not read profile"
    backend.musicDnaChanged.emit()
    wait_for(lambda: dna_status.property("text") == "Fixture: could not read profile")
    retry = item("musicDnaSettingsRetry")
    assert retry.isVisible() and not item("musicDnaSettingsToggle").isVisible()
    backend.client.music_dna_profile = Mock(return_value={"success": True, "enabled": False, "profile": {}})
    backend._executor.submit.reset_mock()
    retry.forceActiveFocus(Qt.TabFocusReason)
    wait_for(lambda: retry.property("visualFocus"))
    QTest.keyClick(window, Qt.Key.Key_Space)
    wait_for(lambda: backend.musicDnaBusy)
    backend._executor.submit.assert_called_once()
    backend.client.music_dna_profile.assert_not_called()
    assert not retry.isVisible() and not item("musicDnaSettingsToggle").isVisible()
    backend._executor.submit.call_args.args[0]()
    wait_for(lambda: item("musicDnaSettingsToggle").isVisible() and not backend.musicDnaBusy)
    backend.client.music_dna_profile.assert_called_once()
    assert backend.musicDnaConsentKnown and not backend.musicDnaEnabled

    backend._executor.submit.reset_mock()
    backend.client.music_dna_profile.return_value = {"success": False, "error": "music_dna_unavailable"}
    backend._set_backend_available(False)
    QTest.qWait(120)
    backend._executor.submit.assert_not_called()
    backend._set_backend_available(True)
    wait_for(lambda: backend.musicDnaBusy)
    backend._executor.submit.assert_called_once()
    backend._executor.submit.call_args.args[0]()
    wait_for(lambda: not backend.musicDnaBusy)
    assert backend.musicDnaConsentKnown and backend.musicDnaLoaded
    assert dna_status.isVisible() and dna_status.property("text") == backend.musicDnaError
    assert retry.isVisible() and retry.isEnabled() and not item("musicDnaSettingsToggle").isVisible()

    backend.client.music_dna_profile.return_value = {"success": True, "enabled": True, "profile": {}}
    export_profile.forceActiveFocus(Qt.TabFocusReason)
    retry.forceActiveFocus(Qt.TabFocusReason)
    wait_for(lambda: retry.property("visualFocus"))
    QTest.keyClick(window, Qt.Key.Key_Space)
    wait_for(lambda: backend.musicDnaBusy)
    backend._executor.submit.call_args.args[0]()
    wait_for(lambda: item("musicDnaSettingsToggle").isEnabled())
    assert backend.musicDnaEnabled and not retry.isVisible()

    backend.client.music_dna_profile.side_effect = [
        Timeout(), {"success": True, "enabled": True, "profile": {}},
    ]
    backend._executor.submit.reset_mock()
    backend.refreshMusicDna()
    backend._executor.submit.call_args.args[0]()
    wait_for(lambda: backend.musicDnaNeedsRecovery and not backend.musicDnaBusy)
    assert not item("musicDnaSettingsToggle").isVisible()
    wait_for(lambda: backend.musicDnaBusy and backend._executor.submit.call_count == 2)
    backend._executor.submit.call_args.args[0]()
    wait_for(lambda: item("musicDnaSettingsToggle").isEnabled() and not backend.musicDnaNeedsRecovery)
    assert backend.musicDnaEnabled and backend._executor.submit.call_count == 2

    backend.client.music_dna_profile.side_effect = Timeout()
    backend._executor.submit.reset_mock()
    backend.refreshMusicDna()
    backend._executor.submit.call_args.args[0]()
    wait_for(lambda: backend.musicDnaNeedsRecovery and not backend.musicDnaBusy)
    back = item("settingsBack")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, back.mapToScene(back.boundingRect().center()).toPoint())
    wait_for(lambda: window.property("activeScreen") == "more")
    QTest.qWait(1200)
    backend._executor.submit.assert_called_once()

    window.setProperty("activeScreen", "queue")

    def shown(name):
        return next((child for child in descendants(window.contentItem())
                     if child.objectName() == name and child.isVisible()), None)

    def click_center(control):
        frames = QSignalSpy(window.frameSwapped)
        window.update()
        wait_for(lambda: frames.count() > 0)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         control.mapToScene(control.boundingRect().center()).toPoint())

    wait_for(lambda: shown("pageToolbarConnection") is not None)
    connection = shown("pageToolbarConnection")
    assert QQmlExpression(QQmlEngine.contextForObject(connection), connection, "Accessible.name").evaluate() == (backend.t("ha_connection_status"), False)
    click_center(connection)
    wait_for(lambda: shown("pageToolbarConnectionAbout") is not None)
    info = shown("pageToolbarConnectionAbout")
    glyph = shown("connectionAboutGlyph")
    status = shown("connectionAboutStatus")
    assert glyph.property("iconName") == "info" and info.height() >= 48
    assert scene_position(glyph).x() > scene_position(status).x()
    assert shown("pageToolbarConnectionAiCosts") is None
    click_center(glyph)
    about = item("aboutPanel")
    wait_for(about.isVisible)
    close = item("aboutClose")
    wait_for(lambda: window.activeFocusItem() is close)
    queue = item("queuePanel")
    wait_for(lambda: not queue.isVisible())
    connection_ax = QAccessible.queryAccessibleInterface(connection)
    assert connection_ax.state().invisible
    for _ in range(12):
        QTest.keyClick(window, Qt.Key_Tab)
        assert window.activeFocusItem() not in set(descendants(queue))
    close.forceActiveFocus()
    assert item("aboutAppVersion").property("text") == backend.version
    assert item("aboutDeviceName").property("text") == backend.deviceName
    banner_items = tuple(descendants(about))
    mark = next(child for child in banner_items if child.objectName() == "appBannerMark")
    name = next(child for child in banner_items if child.objectName() == "appBannerName")
    tagline = next(child for child in banner_items if child.objectName() == "appBannerDetail")
    assert mark.isVisible()
    assert QQmlExpression(QQmlEngine.contextForObject(mark), mark, "status === Image.Ready").evaluate() == (True, False)
    assert mark.property("source").fileName() == "djconnect-in-app-avatar.svg"
    assert scene_position(mark).x() < scene_position(name).x()
    assert tagline.property("text") == backend.t("tagline")
    screenshot("about")

    def accessible_names(node):
        yield node.text(QAccessible.Text.Name)
        for index in range(node.childCount()):
            child = node.child(index)
            if child and not child.state().invisible:
                yield from accessible_names(child)

    names = set(accessible_names(QAccessible.queryAccessibleInterface(window)))
    expected = {backend.t(key) for key in ("about_app_heading", "version", "device_name",
                                            "website", "about_check_updates", "ha_connection_status")}
    expected.update((backend.version, backend.deviceName, "https://djconnect.dev"))
    assert expected <= names, expected - names

    texts = {child.property("text") for child in descendants(about)}
    assert backend.t("client_type") not in texts
    assert backend.t("backend_name") not in texts
    assert backend.clientType not in texts
    for key in ("about_app_heading", "version", "device_name", "website", "updates", "about_device_id",
                "about_notices_heading", "copyright", "ai_costs_title", "ai_costs_period"):
        assert backend.t(key) in texts
    assert "GitHub" in texts
    chrome = next(child for child in descendants(about) if child.objectName() == "pageToolbarLeading")
    assert not chrome.property("tertiary")
    card = item("aboutConnectionCard")
    connection_texts = {child.property("text") for child in descendants(card)}
    for key in ("ha_connection_status", "transport", "about_connection_server", "music"):
        assert backend.t(key) in connection_texts
    for key in ("about_connection_type", "client_api_url_label", "backend_error", "backend_name", "music_backend"):
        assert backend.t(key) not in connection_texts
    address = item("aboutActiveHaAddress")
    transport = item("aboutHaConnectionTransport")
    status = item("aboutHaConnectionStatus")
    music = item("aboutMusicBackendStatus")
    for section, label_text, value in (
        (about, backend.t("version"), item("aboutAppVersion")),
        (card, backend.t("about_connection_server"), address),
        (about, "GitHub", item("aboutSourceRepository")),
    ):
        label = next(child for child in descendants(section)
                     if child.property("text") == label_text)
        label_position, value_position = label.mapToScene(QPointF()), value.mapToScene(QPointF())
        if width < 900:
            assert abs(label_position.x() - value_position.x()) <= 1
            assert value_position.y() >= label_position.y() + label.height()
        else:
            assert value_position.x() > label_position.x() + label.width() - 1, (label_text, label_position, label.width(), value_position)
            assert label_position.y() < value_position.y() + value.height()
            assert value_position.y() < label_position.y() + label.height()
    if width == 1200:
        labels = [child for child in descendants(card) if child.property("stacked") is False]
        assert len(labels) == 4
        assert all(label.property("lineCount") == 1 for label in labels), [(label.property("text"), label.property("lineCount")) for label in labels]
        right_edges = [label.mapToScene(QPointF(label.width(), 0)).x() for label in labels]
        assert max(right_edges) - min(right_edges) <= 1, right_edges
    portal = item("aboutWebPortal")
    portal_label, = (child for child in descendants(about) if child.property("text") == backend.t("web_address"))
    assert not portal.isVisible() and not portal_label.isVisible()
    backend.cfg.local_url = "http://192.0.2.1:8765"
    backend.localApiUrlChanged.emit()
    wait_for(lambda: portal_label.isVisible() and portal.isVisible())
    assert portal.property("text") == backend.cfg.local_url and portal.property("readOnly")
    backend.cfg.local_url = ""
    backend.localApiUrlChanged.emit()
    wait_for(lambda: not portal.isVisible() and not portal_label.isVisible())
    assert address.property("text") == backend.t("about_connection_route_unconfirmed")
    assert music.property("text") == backend.t("about_music_unconfirmed")
    for provider, key in (("spotify_direct", "about_music_spotify_active"),
                          ("music_assistant", "about_music_assistant_active"),
                          ("example_provider", "music_backend_available_state")):
        backend.cfg.music_backend = provider
        backend.settingsChanged.emit()
        backend._reconcile_about_status()
        assert music.property("text") == backend.t("about_music_unconfirmed")
        scope = backend._about_music_scope()
        backend._apply_about_music_availability(scope, True, backend._about_music_request_time + 1)
        assert music.property("text") == backend.t(key)
        backend._apply_about_music_availability(scope, False, backend._about_music_request_time + 1)
        assert music.property("text") == backend.t("music_backend_unavailable_state")
    backend._about_connection_origin = (backend._private_read_context(), "https://remote.example", False)
    backend.aboutConnectionOriginChanged.emit()
    wait_for(lambda: transport.property("text") == "HTTPS · TLS")
    assert address.property("text") == "https://remote.example"
    assert status.property("color") == transport.property("valueColor")
    assert address.property("color") != status.property("color")
    assert not any(child.objectName() in ("aboutCopyValueAction", "aboutCopyDeviceId", "aboutCopyActiveHaAddress")
                   for child in descendants(about))
    backend._backend_available = False
    backend.backendAvailableChanged.emit()
    wait_for(lambda: address.property("text") == backend.t("ha_address_inactive"))
    assert transport.property("text") == backend.t("ha_address_inactive")
    assert status.property("color") != transport.property("valueColor")
    for action_name in ("aboutWebsiteLink", "aboutCheckUpdates", "aboutSourceRepository"):
        action = item(action_name)
        assert action.property("background") is None
        assert action.width() >= 48 and action.height() >= 48
    close = item("aboutClose")
    assert close.property("iconName") == "back" and not close.property("text")
    assert QAccessible.queryAccessibleInterface(close).text(QAccessible.Text.Name) == backend.t("back")
    assert close.width() >= 48 and close.height() >= 48
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, close.mapToScene(close.boundingRect().center()).toPoint())
    wait_for(lambda: not about.isVisible())
    wait_for(lambda: window.activeFocusItem() is connection)
    assert queue.isVisible() and not connection_ax.state().invisible
    click_center(connection)
    wait_for(lambda: shown("pageToolbarConnectionAbout") is not None)
    click_center(shown("connectionAboutGlyph"))
    wait_for(lambda: window.activeFocusItem() is close)
    QTest.keyClick(window, Qt.Key_Escape)
    wait_for(lambda: not about.isVisible() and window.activeFocusItem() is connection)
    print(f"PASS width {width}: About omits client type, retains plain values without copy links, and uses the back arrow")
    window.setProperty("activeScreen", "settings")
    demo_action = item("settingsDemoMode")
    assert not demo_action.property("destructive")
    # Present the demo state independently of the held profile and refresh jobs above.
    backend._demo_mode = True
    backend.demoModeChanged.emit()
    wait_for(lambda: demo_action.property("text") == backend.t("exit_demo"))
    assert demo_action.property("destructive") and demo_action.property("foreground").name() == "#ff453a"
    assert not item("settingsPairAgain").isVisible()
    # Setting demoMode changes the rows synchronously, but Qt only lays
    # them out on the next frame. Hit-test once at the rendered position.
    frames = QSignalSpy(window.frameSwapped)
    window.update()
    wait_for(lambda: frames.count() > 0)
    assert demo_action.isVisible() and demo_action.isEnabled()
    click_center(demo_action)
    wait_for(lambda: not backend.demoMode and window.property("activeScreen") == "session")

    owner = backend.djSession
    owner._loaded = True
    owner.changed.emit()
    shared = {
        "available": True, "edit_token": "fixture",
        "values": {"presence": "presenter", "persona": "festival_dj"},
        "options": {"presence": ["presenter"], "persona": ["festival_dj"]},
    }

    def show_shared_settings(**state):
        backend._shared_settings_state = {**shared, **state}
        backend.sharedSettingsChanged.emit()

    show_shared_settings()
    wait_for(lambda: item("sessionStartCard").isVisible())
    review = item("sessionStartSettingsReview")
    assert not review.isVisible()
    assert item("sessionStartChoice-presence-presenter").isVisible()
    assert item("sessionStartChoice-persona-festival_dj").isVisible()
    show_shared_settings(selection_required=True)
    assert review.isVisible() and review.property("text") == backend.t("shared_speech_preferences")
    assert QMetaObject.invokeMethod(review, "click")
    wait_for(lambda: shown("sharedApply") is not None)
    show_shared_settings()
    wait_for(lambda: not review.isVisible() and shown("sharedApply") is None)
    show_shared_settings(operation_unknown=True)
    assert review.isVisible() and review.property("text") == backend.t("shared_check_outcome")
    assert QMetaObject.invokeMethod(review, "click")
    wait_for(lambda: shown("sharedUseConfirmed") is not None)
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
    delete(backend)
