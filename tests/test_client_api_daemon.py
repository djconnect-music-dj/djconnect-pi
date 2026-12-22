from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from djconnect_pi import client_api_daemon
from djconnect_pi.client_api_daemon import ClientAPIDaemon, _systemd_unit_status
from djconnect_pi.config import Config, save_config
from djconnect_pi.ha import HAClient, StatusObservation
from djconnect_pi.local_command_lock import command_event_lock


def test_client_api_daemon_compacts_playable_repeats_and_keeps_original_positions() -> None:
    queue = client_api_daemon._parse_queue_items(
        {
            "queue": [
                {
                    "title": "Mind Games",
                    "artist": "HAEVN",
                    "uri": "spotify:track:mind-games",
                    "image_url": "https://example.test/mind-games.jpg",
                }
                for _ in range(5)
            ]
        }
    )

    assert len(queue) == 1
    assert queue[0]["uri"] == "spotify:track:mind-games" and queue[0]["sourceIndex"] == 0
    positioned = client_api_daemon._parse_queue_items({"queue": [
        {"title": "Mind Games", "uri": "spotify:track:mind-games", "index": 9},
    ] * 5})
    assert [item["index"] for item in positioned] == [9]


def test_client_api_daemon_queue_treats_duration_as_an_identity_difference():
    track = {"title": "Track", "uri": "spotify:track:Track", "duration_ms": 120000}
    entries = client_api_daemon._parse_queue_items({"queue": [track, track, {**track, "duration_ms": 120001}]})
    assert [(row["sourceIndex"], row["duration_ms"]) for row in entries] == [(0, 120000), (2, 120001)]


def test_client_api_daemon_queue_keeps_opaque_placeholders_unplayable():
    entries = client_api_daemon._parse_queue_items({"queue": [
        {"title": "Current playback", "uri": "", "id": f"provider-{index}"} for index in range(4)
    ]})
    assert entries == []


def test_portal_queue_read_preserves_source_position_after_compaction(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    save_config(path, Config(ha_url="https://fixture.invalid", paired=True, device_token="synthetic"))
    track = {"title": "Track", "uri": "spotify:track:fixture"}
    client = Mock(spec=HAClient)
    client.command.side_effect = lambda command, **_: {"queue": [None, track, track]} if command == "queue" else {}
    client.playback_from_status.side_effect = HAClient(Config()).playback_from_status
    client.diagnostics.return_value = {}
    monkeypatch.setattr(client_api_daemon, "HAClient", Mock(return_value=client))
    monkeypatch.setattr(client_api_daemon, "_systemd_unit_status", lambda *_: {})
    state = ClientAPIDaemon(path)._portal_state({"queue"})
    assert [(row["uri"], row["sourceIndex"]) for row in state["queue"]] == [("spotify:track:fixture", 1)]


def test_portal_media_reads_only_the_requested_list(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    save_config(path, Config(ha_url="https://fixture.invalid", paired=True, device_token="synthetic"))
    track = {"title": "Track", "uri": "spotify:track:fixture"}
    client = Mock(spec=HAClient)
    client.command.return_value = {"success": True, "queue": [None, track]}
    monkeypatch.setattr(client_api_daemon, "HAClient", Mock(return_value=client))

    result = ClientAPIDaemon(path)._portal_media("queue")

    assert result["success"] is True
    assert [(row["uri"], row["sourceIndex"]) for row in result["items"]] == [("spotify:track:fixture", 1)]
    client.command.assert_called_once()
    assert client.command.call_args.args == ("queue",)
    assert client.command.call_args.kwargs["scope_current"]()


@pytest.mark.parametrize("updated", [
    {"device_token": "new"},
    {"active_profile_id": "different", "explicit_profile_id": "different"},
    {"paired": False},
    {"music_backend": "music_assistant", "music_backend_revision": 2},
    {"music_target_player": {"id": "different"}},
])
def test_portal_media_discards_results_when_read_scope_changes(tmp_path, monkeypatch, updated):
    path = tmp_path / "config.json"
    settings = {
        "ha_url": "https://fixture.invalid",
        "paired": True,
        "device_token": "old",
        "active_profile_id": "owner",
        "explicit_profile_id": "owner",
        "music_backend": "spotify_direct",
        "music_backend_revision": 1,
    }
    save_config(path, Config(**settings))
    client = Mock(spec=HAClient)

    def command(_kind, **kwargs):
        assert kwargs["scope_current"]()
        save_config(path, Config(**(settings | updated)))
        assert not kwargs["scope_current"]()
        return {"success": True, "playlists": [{"name": "Old", "uri": "spotify:playlist:fixture"}]}

    client.command.side_effect = command
    monkeypatch.setattr(client_api_daemon, "HAClient", Mock(return_value=client))

    assert ClientAPIDaemon(path)._portal_media("playlists") == {"success": False, "error": "media_unavailable"}


def test_client_api_daemon_queue_parser_accepts_nested_artist_contract() -> None:
    queue = client_api_daemon._parse_queue_items(
        {
            "queue": {
                "context_uri": "spotify:playlist:context",
                "items": [
                    {
                        "title": "Nothing Else Matters",
                        "artist": "Scala & Kolacny Brothers",
                        "album_name": "Scala On The Rocks",
                        "id": "spotify:track:nothing-else",
                        "album_image_url": "https://example.test/album.jpg",
                    }
                ],
            }
        }
    )

    assert queue[0]["title"] == "Nothing Else Matters"
    assert queue[0]["subtitle"] == "Scala & Kolacny Brothers"
    assert queue[0]["artist"] == "Scala & Kolacny Brothers"
    assert queue[0]["album"] == "Scala On The Rocks"
    assert queue[0]["uri"] == "spotify:track:nothing-else"
    assert queue[0]["contextUri"] == "spotify:playlist:context"
    assert queue[0]["imageUrl"] == "https://example.test/album.jpg"


def test_client_api_daemon_playlist_parser_preserves_owner_aliases() -> None:
    playlists = client_api_daemon._parse_playlist_items(
        {
            "playlists": [
                {
                    "display_title": "Night Drive",
                    "playlist_uri": "spotify:playlist:night-drive",
                    "id": "catalog-row-night-drive",
                    "owner_name": "DJConnect",
                    "albumImageUrl": "https://example.test/cover.jpg",
                }
            ]
        }
    )

    assert playlists == [
        {
            "title": "Night Drive",
            "subtitle": "DJConnect",
            "uri": "spotify:playlist:night-drive",
            "imageUrl": "https://example.test/cover.jpg",
            "tint": "#8b5cf6",
        }
    ]


def test_client_api_daemon_writes_dj_response_event(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    event_file = tmp_path / "dj-response.json"
    save_config(config_path, Config(dj_response_file=str(event_file)))
    daemon = ClientAPIDaemon(config_path)

    result = daemon._dj_response({"text": "Hallo"})

    assert result["success"] is True
    assert result["displayed"] is True
    assert result["audio_played"] is False
    assert json.loads(event_file.read_text(encoding="utf-8")) == {"text": "Hallo"}


def test_client_api_daemon_queues_command_events(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    event_file = tmp_path / "command-event.json"
    save_config(config_path, Config(command_event_file=str(event_file)))
    daemon = ClientAPIDaemon(config_path)
    write_event = daemon._write_event_file

    def write_under_lock(path, payload):
        with command_event_lock(path, blocking=False) as acquired:
            assert not acquired
        write_event(path, payload)

    monkeypatch.setattr(daemon, "_write_event_file", write_under_lock)

    first = daemon._command("next", {"command": "next"})
    second = daemon._command("previous", {"command": "previous"})

    events = json.loads(event_file.read_text(encoding="utf-8"))["events"]
    assert first["success"] is True
    assert second["success"] is True
    assert [event["command"] for event in events] == ["next", "previous"]


def test_client_api_daemon_keeps_overlapping_command_events(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    event_file = tmp_path / "command-event.json"
    save_config(config_path, Config(command_event_file=str(event_file)))
    daemon = ClientAPIDaemon(config_path)
    numbers = range(16)

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda number: daemon._command("next", {"index": number}), numbers))

    events = json.loads(event_file.read_text(encoding="utf-8"))["events"]
    assert all(response["queued"] for response in responses)
    assert sorted(event["payload"]["index"] for event in events) == list(numbers)


def test_client_api_daemon_requests_debug_screenshot(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    event_file = tmp_path / "screenshot-request.json"
    screenshot_file = tmp_path / "screenshot.png"
    save_config(
        config_path,
        Config(screenshot_event_file=str(event_file), screenshot_file=str(screenshot_file)),
    )
    daemon = ClientAPIDaemon(config_path)
    monkeypatch.setattr(client_api_daemon, "SCREENSHOT_TIMEOUT_SECONDS", 0.01)

    result = daemon._screenshot()

    assert result["success"] is False
    assert result["error"] == "screenshot_timeout"
    assert result["path"] == str(screenshot_file)
    assert json.loads(event_file.read_text(encoding="utf-8"))["target"] == str(screenshot_file)


def test_client_api_daemon_keeps_the_first_screenshot_request_when_busy(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    event_file = tmp_path / "screenshot-request.json"
    screenshot_file = tmp_path / "screenshot.png"
    save_config(config_path, Config(screenshot_event_file=str(event_file), screenshot_file=str(screenshot_file)))
    daemon = ClientAPIDaemon(config_path)
    write_event = daemon._write_event_file
    requested = Event()
    complete = Event()

    def capture(path, payload):
        write_event(path, payload)
        requested.set()
        assert complete.wait(3)
        screenshot_file.write_bytes(b"fixture-png")

    monkeypatch.setattr(daemon, "_write_event_file", capture)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(daemon._screenshot)
        assert requested.wait(3)
        original_event = event_file.read_bytes()
        try:
            assert daemon._screenshot() == {"success": False, "error": "screenshot_busy"}
            assert event_file.read_bytes() == original_event
        finally:
            complete.set()
        assert first.result(timeout=3)["size"] == len(b"fixture-png")

    assert daemon._screenshot()["success"] is True


def test_portal_logs_do_not_read_disk_when_logging_is_off(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    log_file = tmp_path / "client.log"
    cfg = Config(local_url="http://127.0.0.1:18080", log_file=str(log_file))
    save_config(config_path, cfg)
    daemon = ClientAPIDaemon(config_path)
    read = Mock(return_value="fixture diagnostics")
    monkeypatch.setattr(client_api_daemon, "_read_tail_text", read)
    monkeypatch.setattr(daemon, "_diagnostics", lambda **_: [])

    assert daemon._portal_state({"logs"})["logs"] == ""
    read.assert_not_called()

    cfg.log_level = "INFO"
    save_config(config_path, cfg)
    assert daemon._portal_state({"logs"})["logs"] == "fixture diagnostics"
    read.assert_called_once_with(log_file, 48_000)


def test_portal_logs_are_local_even_when_paired(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    log = tmp_path / "client.log"
    log.write_text("fixture diagnostic line\n", encoding="utf-8")
    save_config(path, Config(ha_url="https://fixture.invalid", paired=True, device_token="synthetic",
                             log_file=str(log), log_level="INFO"))
    client = Mock(side_effect=AssertionError("local logs should not construct an HA client"))
    monkeypatch.setattr(client_api_daemon, "HAClient", client)

    daemon = ClientAPIDaemon(path)
    assert daemon._portal_logs() == {"success": True, "enabled": True, "logs": "fixture diagnostic line\n"}
    save_config(path, Config(log_file=str(log), log_level="OFF"))
    assert daemon._portal_logs() == {"success": True, "enabled": False, "logs": ""}
    client.assert_not_called()


def test_portal_log_tail_keeps_its_size_when_records_are_appended(tmp_path, monkeypatch):
    log = tmp_path / "client.log"
    original = b"old line\nlast line\n"
    log.write_bytes(original)

    class GrowingLog(BytesIO):
        def read(self, size=-1):
            position = self.tell()
            self.seek(0, 2)
            self.write(b"more records\n")
            self.seek(position)
            return super().read(size)

    monkeypatch.setattr(Path, "open", lambda *_args, **_kwargs: GrowingLog(original))
    assert client_api_daemon._read_tail_text(log, len(b"last line\n")) == "last line\n"


def test_portal_log_tail_handles_rotation_before_open(tmp_path, monkeypatch):
    log = tmp_path / "client.log"
    log.write_text("before rotation", encoding="utf-8")
    monkeypatch.setattr(Path, "open", Mock(side_effect=FileNotFoundError))
    assert client_api_daemon._read_tail_text(log, 16) == ""


def test_client_api_daemon_portal_state_includes_diagnostics(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(local_url="http://127.0.0.1:18080", ha_url="http://ha:8123", paired=False, device_token="", mood=65))
    daemon = ClientAPIDaemon(config_path)
    monkeypatch.setattr(
        client_api_daemon,
        "_systemd_unit_status",
        lambda label, unit: {"name": label, "status": "running", "detail": f"{unit}: active"},
    )

    state = daemon._portal_state(set())

    assert state["settings"]["mood"] == 65
    diagnostics = state["diagnostics"]
    assert {"name": "Local Client API", "status": "running", "detail": "http://127.0.0.1:18080"} in diagnostics
    assert any(item["name"] == "Touch UI" and item["status"] == "running" for item in diagnostics)
    assert any(item["name"] == "Update progress UI" and "djconnect-update-ui.service" in item["detail"] for item in diagnostics)
    assert any(item["name"] == "Updater" and "djconnect-updater.timer" in item["detail"] for item in diagnostics)
    assert any(item["name"] == "Nightly reboot" and "djconnect-nightly-reboot.timer" in item["detail"] for item in diagnostics)


def test_client_api_daemon_portal_state_loads_output_devices_when_status_omits_them(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(ha_url="http://ha:8123", paired=True, device_token="token"))
    daemon = ClientAPIDaemon(config_path)
    parser = HAClient(Config())
    calls: list[str] = []

    class FakeHAClient:
        def __init__(self, cfg: Config) -> None:
            self.cfg = cfg

        def command(self, command: str, **payload: object) -> dict[str, object]:
            calls.append(command)
            if command == "status":
                return {"playback": {"title": "Song"}}
            if command == "devices":
                return {"devices": [{"name": "Woonkamer", "id": "speaker-1"}, {"name": "Keuken"}]}
            return {}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return parser.playback_from_status(data)

        def diagnostics(self) -> dict[str, object]:
            return {"fastPathTransport": "http", "websocketConnected": False, "websocketCommands": [], "lastWebSocketError": ""}

    monkeypatch.setattr(client_api_daemon, "HAClient", FakeHAClient)
    monkeypatch.setattr(
        client_api_daemon,
        "_systemd_unit_status",
        lambda label, unit: {"name": label, "status": "running", "detail": f"{unit}: active"},
    )

    state = daemon._portal_state(set())

    assert calls == ["status", "devices"]
    assert state["backend_available"] is True
    assert state["playback"]["output_devices"] == ["Woonkamer", "Keuken"]
    assert state["playback"]["output_choices"] == [
        {"name": "Woonkamer", "value": "speaker-1"}, {"name": "Keuken", "value": "Keuken"},
    ]
    assert state["playback"]["output_device"] == ""
    assert state["playback"]["volume"] is None


def test_client_api_daemon_portal_state_reports_system_language_mode(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    monkeypatch.setattr("djconnect_pi.config.locale.getlocale", lambda: ("fr_FR", "UTF-8"))
    monkeypatch.setattr(client_api_daemon, "_systemd_unit_status", lambda *_: {})
    save_config(config_path, Config(language_follows_system=True))
    daemon = ClientAPIDaemon(config_path)

    settings = daemon._portal_state(set())["settings"]
    assert settings["language_follows_system"] is True
    assert settings["language"] == "fr"

    save_config(config_path, Config(language="de", language_follows_system=False))
    settings = daemon._portal_state(set())["settings"]
    assert settings["language_follows_system"] is False
    assert settings["language"] == "de"


def test_client_api_daemon_portal_state_includes_active_output_id(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(ha_url="http://ha:8123", paired=True, device_token="token"))

    def command(_client, command: str) -> dict[str, object]:
        assert command == "status"
        return {"playback": {"device": {"id": "speaker-1", "name": "Woonkamer", "active": True}, "volume": 0}}

    monkeypatch.setattr(HAClient, "command", command)
    monkeypatch.setattr(client_api_daemon, "_systemd_unit_status", lambda label, unit: {})

    playback = ClientAPIDaemon(config_path)._portal_state(set())["playback"]

    assert playback["output_device"] == "Woonkamer"
    assert playback["output_device_id"] == "speaker-1"
    assert playback["volume"] == 0


@pytest.mark.parametrize("connected", (True, False))
def test_client_api_daemon_portal_state_includes_fast_path_diagnostics(tmp_path: Path, monkeypatch, connected) -> None:
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(ha_url="http://ha:8123", paired=True, device_token="token"))
    daemon = ClientAPIDaemon(config_path)
    parser = HAClient(Config())

    class FakeHAClient:
        def __init__(self, cfg: Config) -> None:
            self.cfg = cfg

        def command(self, command: str, **payload: object) -> dict[str, object]:
            return {"playback": {"title": "Song"}}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return parser.playback_from_status(data)

        def diagnostics(self) -> dict[str, object]:
            return {
                "fastPathTransport": "websocket" if connected else "http",
                "websocketEnabled": True,
                "websocketConnected": connected,
                "websocketCommands": ["play", "djconnect/track_insight"] if connected else [],
                "lastWebSocketError": "" if connected else "WebSocketFastPathError",
                "lastWebSocketFailureCode": "" if connected else "capabilities_disabled",
            }

    monkeypatch.setattr(client_api_daemon, "HAClient", FakeHAClient)
    monkeypatch.setattr(
        client_api_daemon,
        "_systemd_unit_status",
        lambda label, unit: {"name": label, "status": "running", "detail": f"{unit}: active"},
    )

    state = daemon._portal_state(set())

    fast_path = next(item for item in state["diagnostics"] if item["name"] == "HA WebSocket fast path")
    if connected:
        assert fast_path["status"] == "running"
        assert fast_path["detail"] == "enabled=true, transport=websocket, commands=2"
    else:
        assert fast_path["status"] == "stopped"
        assert fast_path["detail"] == ("enabled=true, transport=http, commands=0, "
                                       "last_error=WebSocketFastPathError, failure_code=capabilities_disabled")
    assert "token" not in fast_path["detail"]


def test_portal_reports_observed_cloudflare_websocket_status_after_other_reads(tmp_path: Path, monkeypatch) -> None:
    origin = "https://ha.example.test"
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(ha_url=origin, paired=True, device_token="token"))
    daemon = ClientAPIDaemon(config_path)
    client = Mock()
    client.command.side_effect = lambda command, **_: (
        StatusObservation({"success": True, "playback": {"title": "Song"}}, origin, via_websocket=True)
        if command == "status" else {"success": True, "queue": []}
    )
    client.playback_from_status.side_effect = HAClient(Config()).playback_from_status
    client.diagnostics.side_effect = lambda: {
        "fastPathTransport": "websocket" if client.command.call_args.args[0] == "status" else "http",
        "websocketEnabled": True,
        "websocketConnected": False,
    }
    monkeypatch.setattr(client_api_daemon, "HAClient", lambda _: client)
    monkeypatch.setattr(client_api_daemon, "_systemd_unit_status", lambda *_: {})

    state = daemon._portal_state({"queue"})

    assert client.command.call_args.args == ("queue",)
    fast_path = next(item for item in state["diagnostics"] if item.get("name") == "HA WebSocket fast path")
    assert fast_path["status"] == "running"
    assert fast_path["detail"] == "enabled=true, transport=websocket, commands=0"


def test_portal_status_uses_current_language_and_explicit_backend_availability(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(language="fr", ha_url="https://ha.example.test", paired=True, device_token="token"))
    daemon = ClientAPIDaemon(config_path)
    client = Mock()
    client.command.return_value = {"success": True, "backend_available": True}
    client.playback_from_status.side_effect = HAClient(Config()).playback_from_status
    client.diagnostics.return_value = {}
    monkeypatch.setattr(client_api_daemon, "HAClient", lambda _: client)
    monkeypatch.setattr(client_api_daemon, "_systemd_unit_status", lambda *_: {})

    online = daemon._portal_state(set())
    assert online["backend_available"] is True and online["status_text"] == "Connecté"
    client.command.return_value = {"success": True, "backend_available": False}
    unavailable = daemon._portal_state(set())
    assert unavailable["backend_available"] is False
    assert unavailable["status_text"] == "Backend musique Home Assistant indisponible."


def test_client_api_daemon_portal_state_requests_playlists_with_safe_limit(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    save_config(config_path, Config(ha_url="http://ha:8123", paired=True, device_token="token"))
    daemon = ClientAPIDaemon(config_path)
    parser = HAClient(Config())
    calls: list[tuple[str, dict[str, object]]] = []

    class FakeHAClient:
        def __init__(self, cfg: Config) -> None:
            self.cfg = cfg

        def command(self, command: str, **payload: object) -> dict[str, object]:
            calls.append((command, payload))
            if command == "status":
                return {"playback": {"title": "Song"}}
            if command == "playlists":
                return {"playlists": [{"name": "Friday", "value": "spotify:playlist:1", "id": "catalog-row-friday"}]}
            return {}

        def playback_from_status(self, data: dict[str, object]) -> object:
            return parser.playback_from_status(data)

        def diagnostics(self) -> dict[str, object]:
            return {"fastPathTransport": "http", "websocketConnected": False, "websocketCommands": [], "lastWebSocketError": ""}

    monkeypatch.setattr(client_api_daemon, "HAClient", FakeHAClient)
    monkeypatch.setattr(
        client_api_daemon,
        "_systemd_unit_status",
        lambda label, unit: {"name": label, "status": "running", "detail": f"{unit}: active"},
    )

    state = daemon._portal_state({"playlists"})

    assert calls == [("status", {}), ("devices", {}), ("playlists", {"limit": 100})]
    assert state["playlists"][0]["title"] == "Friday"
    assert state["playlists"][0]["uri"] == "spotify:playlist:1"


def test_systemd_unit_status_normalizes_systemctl_output(monkeypatch) -> None:
    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="active\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert _systemd_unit_status("Touch UI", "djconnect-client.service") == {
        "name": "Touch UI",
        "status": "running",
        "detail": "djconnect-client.service: active",
    }
