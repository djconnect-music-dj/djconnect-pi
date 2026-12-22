from __future__ import annotations

import argparse
import base64
import json
import logging
import signal
import subprocess
import threading
import time
from pathlib import Path

import requests

from .client_api import ClientAPI, ClientAPIState
from .config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_LOG_LEVEL,
    Config,
    generate_pairing_code,
    load_config,
    save_config,
)
from .ha import (
    AuthenticationError,
    BackendUnavailable,
    DJConnectError,
    HAClient,
    Playback,
    StatusObservation,
    playlist_command_target,
)
from .i18n import translate
from .local_command_lock import command_event_lock
from .logging_config import setup_logging
from .queue_projection import (
    compact_adjacent_tracks,
    queue_artist_and_album,
    queue_context_uri,
    queue_duration_ms,
    queue_items_and_context,
    queue_track_uri,
)
from .session_transport import SessionBinding, SessionError
from .system_info import log_raspberry_pi_system_info

_LOGGER = logging.getLogger(__name__)
SCREENSHOT_TIMEOUT_SECONDS = 8.0
DIAGNOSTIC_UNITS = (
    ("Client API", "djconnect-api.service"),
    ("Touch UI", "djconnect-client.service"),
    ("Update progress UI", "djconnect-update-ui.service"),
    ("Updater", "djconnect-updater.timer"),
    ("OS maintenance", "djconnect-maintenance.timer"),
    ("Watchdog", "djconnect-watchdog.timer"),
    ("Screen off", "djconnect-screen-off.timer"),
    ("Screen on", "djconnect-screen-on.timer"),
    ("Nightly reboot", "djconnect-nightly-reboot.timer"),
)


class ClientAPIDaemon:
    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self.cfg: Config = load_config(config_path)
        self._stopped = threading.Event()
        self._screenshot_lock = threading.Lock()
        self._api = ClientAPI(
            ClientAPIState(
                cfg=self.cfg,
                config_path=self.config_path,
                playback_provider=self._playback,
                command_handler=self._command,
                screenshot_handler=self._screenshot,
                pair_handler=self._paired,
                forget_handler=self._forgotten,
                portal_state_provider=self._portal_state,
                portal_media_provider=self._portal_media,
                portal_logs_provider=self._portal_logs,
            )
        )

    def start(self) -> None:
        self._api.start()
        _LOGGER.info("DJConnect Pi Client API daemon listening on %s", self.cfg.local_url)

    def stop(self) -> None:
        _LOGGER.info("Stopping DJConnect Pi Client API daemon")
        self._api.stop()
        self._stopped.set()

    def wait(self) -> None:
        self._stopped.wait()

    def _playback(self) -> dict[str, object]:
        return _playback_payload(
            Playback(
                title="",
                artist="",
                image_url="",
                is_playing=False,
                volume=50,
                shuffle=False,
                repeat="off",
            )
        )

    def _portal_media(self, kind: str) -> dict[str, object]:
        cfg = load_config(self.config_path)
        if not (cfg.paired and cfg.device_token and cfg.ha_url):
            return {"success": False, "error": "media_unavailable"}

        def media_scope(config: Config) -> tuple[SessionBinding, str, int, str]:
            return (SessionBinding.capture(config), config.music_backend, config.music_backend_revision,
                    config.music_target_player.get("id", ""))

        binding = media_scope(cfg)

        def scope_current() -> bool:
            try:
                return binding == media_scope(load_config(self.config_path))
            except SessionError:
                return False

        try:
            data = HAClient(cfg).command(kind, limit=100, scope_current=scope_current)
        except (DJConnectError, requests.RequestException):
            return {"success": False, "error": "media_unavailable"}
        if data.get("success") is False or not scope_current():
            return {"success": False, "error": "media_unavailable"}
        parse_items = _parse_queue_items if kind == "queue" else _parse_playlist_items
        return {"success": True, "items": parse_items(data)}

    def _portal_logs(self) -> dict[str, object]:
        cfg = load_config(self.config_path)
        enabled = cfg.log_level != DEFAULT_LOG_LEVEL
        logs = _read_tail_text(Path(cfg.log_file), 48_000) if enabled else ""
        return {"success": True, "enabled": enabled, "logs": logs}

    def _portal_state(self, include: set[str]) -> dict[str, object]:
        self.cfg = load_config(self.config_path)
        playback = Playback()
        portal_volume: int | None = None
        queue: list[dict[str, object]] = []
        playlists: list[dict[str, object]] = []
        logs = ""
        backend_available = bool(self.cfg.paired and self.cfg.device_token)
        status_text = translate(self.cfg.language, "connected" if backend_available else "not_paired")
        fast_path_diagnostics: dict[str, object] = {}
        observed_status_websocket = False
        if self.cfg.paired and self.cfg.device_token and self.cfg.ha_url:
            client = HAClient(self.cfg)
            try:
                status = client.command("status")
                observed_status_websocket = (isinstance(status, StatusObservation)
                                             and status.via_websocket and bool(status.authenticated_origin))
                # Other portal reads may use a different transport from status.
                fast_path_diagnostics = client.diagnostics()
                backend_available = status.get("success") is not False and status.get("backend_available") is not False
                status_text = translate(self.cfg.language, "connected" if backend_available else "backend_unavailable")
                playback = client.playback_from_status(status)
                raw_playback = status.get("playback")
                if not isinstance(raw_playback, dict):
                    raw_playback = status
                if (
                    backend_available and 0 <= playback.volume <= 100
                    and (playback.volume_output_id or any(
                        raw_playback.get(key) or raw_playback.get(key) == 0
                        for key in ("volume", "volume_percent")
                    ))
                ):
                    portal_volume = playback.volume
                if not playback.output_devices:
                    try:
                        devices_playback = client.playback_from_status(client.command("devices"))
                        if devices_playback.output_devices:
                            playback.output_devices = devices_playback.output_devices
                            playback.output_device_details = devices_playback.output_device_details
                    except DJConnectError as exc:
                        _LOGGER.warning("Portal output devices refresh failed: %s", exc)
                if "queue" in include:
                    queue = _parse_queue_items(client.command("queue", limit=100))
                if "playlists" in include:
                    playlists = _parse_playlist_items(client.command("playlists", limit=100))
            except AuthenticationError:
                backend_available = False
                status_text = translate(self.cfg.language, "ha_auth_failed")
            except BackendUnavailable:
                backend_available = False
                status_text = translate(self.cfg.language, "backend_unavailable")
            except DJConnectError as exc:
                backend_available = False
                status_text = str(exc)
            except Exception as exc:  # noqa: BLE001 - portal refresh degrades to an explicit unavailable state for every transport failure
                backend_available = False
                status_text = f"Portal status mislukt: {exc}"
                _LOGGER.warning("Portal state refresh failed: %s", exc)
            finally:
                if not fast_path_diagnostics:
                    fast_path_diagnostics = client.diagnostics()
        if "logs" in include:
            logs = self._portal_logs()["logs"]
        return {
            "success": True,
            "paired": self.cfg.paired,
            "backend_available": backend_available,
            "status_text": status_text,
            "playback": {
                **_playback_payload(playback),
                "volume": portal_volume,
                "output_device_id": playback.output_device_id,
                "output_choices": [
                    {"name": output["name"], "value": output["value"]}
                    for output in playback.output_device_details
                ],
            },
            "queue": queue,
            "playlists": playlists,
            "logs": logs,
            "settings": {
                "language": self.cfg.language,
                "language_follows_system": self.cfg.language_follows_system,
                "log_level": self.cfg.log_level,
                "screen_brightness_percent": self.cfg.screen_brightness_percent,
                "screen_timeout_seconds": self.cfg.screen_timeout_seconds,
                "update_channel": self.cfg.update_channel,
                "mood": self.cfg.mood,
                "websocket_fast_path_enabled": self.cfg.websocket_fast_path_enabled,
            },
            "about": {
                translate(self.cfg.language, "version"): self.cfg.version,
                translate(self.cfg.language, "device_name"): self.cfg.device_name,
                translate(self.cfg.language, "device_id"): self.cfg.device_id,
                translate(self.cfg.language, "client_api_url_label"): self.cfg.local_url,
                translate(self.cfg.language, "home_assistant"): translate(self.cfg.language, "paired" if self.cfg.paired else "not_paired"),
                translate(self.cfg.language, "ha_local_url"): self.cfg.ha_url,
            },
            "diagnostics": self._diagnostics(backend_available=backend_available, fast_path=fast_path_diagnostics,
                                             observed_status_websocket=observed_status_websocket),
        }

    def _fallback_playback(self) -> dict[str, object]:
        return {
            "title": "",
            "artist": "",
            "image_url": "",
            "is_playing": False,
            "volume": 50,
            "shuffle": False,
            "repeat_state": "off",
        }

    def _command(self, command: str, payload: dict[str, object]) -> dict[str, object]:
        if command == "status":
            return {"success": True, "playback": self._playback()}
        if command == "dj_response":
            return self._dj_response(payload)
        if not command:
            return {"success": False, "error": "missing_command"}
        if command in {"reboot", "shutdown", "check_updates"}:
            self._write_command_event({"command": command, "payload": payload})
            return {"success": True, "queued": True, "command": command}
        self._write_command_event({"command": command, "payload": payload})
        _LOGGER.info("Queued Client API command for touch UI: %s", command)
        return {"success": True, "queued": True, "command": command}

    def _dj_response(self, payload: dict[str, object]) -> dict[str, object]:
        text = str(payload.get("dj_text") or payload.get("text") or payload.get("message") or "").strip()
        if not text:
            return {"success": False, "error": "missing_text"}
        self._write_dj_response_event({"text": text})
        _LOGGER.info("Received DJ response text through Client API daemon")
        return {"success": True, "displayed": True, "audio_played": False, "text": text}

    def _screenshot(self) -> dict[str, object]:
        if not self._screenshot_lock.acquire(blocking=False):
            return {"success": False, "error": "screenshot_busy"}
        try:
            cfg = load_config(self.config_path)
            target = Path(cfg.screenshot_file)
            request_time = time.time()
            target.unlink(missing_ok=True)
            self._write_event_file(
                Path(cfg.screenshot_event_file),
                {"requested_at": request_time, "target": str(target)},
            )
            _LOGGER.info("Requested touch UI debug screenshot at %s", target)
            deadline = request_time + SCREENSHOT_TIMEOUT_SECONDS
            while time.time() < deadline:
                if target.exists() and target.stat().st_size > 0 and target.stat().st_mtime >= request_time:
                    content = target.read_bytes()
                    return {
                        "success": True,
                        "path": str(target),
                        "content_type": "image/png",
                        "size": len(content),
                        "content_base64": base64.b64encode(content).decode("ascii"),
                    }
                time.sleep(0.2)
            return {"success": False, "error": "screenshot_timeout", "path": str(target)}
        finally:
            self._screenshot_lock.release()

    def _diagnostics(self, *, backend_available: bool, fast_path: dict[str, object] | None = None,
                     observed_status_websocket: bool = False) -> list[dict[str, object]]:
        diagnostics = [
            {
                "name": "Home Assistant API",
                "status": "running" if backend_available else "failed",
                "detail": self.cfg.ha_url or "not configured",
            },
            {
                "name": "Local Client API",
                "status": "running",
                "detail": self.cfg.local_url,
            },
            {
                "name": "Pairing",
                "status": "running" if self.cfg.paired else "stopped",
                "detail": "paired" if self.cfg.paired else "waiting for pairing",
            },
        ]
        if fast_path:
            transport = str(fast_path.get("fastPathTransport") or "http")
            enabled = bool(fast_path.get("websocketEnabled"))
            available = observed_status_websocket or bool(fast_path.get("websocketConnected"))
            commands = fast_path.get("websocketCommands")
            command_count = len(commands) if isinstance(commands, list) else 0
            error = str(fast_path.get("lastWebSocketError") or "")
            failure_code = str(fast_path.get("lastWebSocketFailureCode") or "")
            detail_parts = [f"enabled={str(enabled).lower()}", f"transport={transport}", f"commands={command_count}"]
            if error:
                detail_parts.append(f"last_error={error}")
            if failure_code:
                detail_parts.append(f"failure_code={failure_code}")
            diagnostics.append(
                {
                    "name": "HA WebSocket fast path",
                    "status": "running" if available else "stopped",
                    "detail": ", ".join(detail_parts),
                }
            )
        diagnostics.extend(_systemd_unit_status(label, unit) for label, unit in DIAGNOSTIC_UNITS)
        return diagnostics

    def _paired(self) -> None:
        self.cfg = load_config(self.config_path)
        _LOGGER.info("Client API pairing stored for %s", self.cfg.device_id)

    def _forgotten(self) -> None:
        self.cfg = load_config(self.config_path)
        self.cfg.device_token = ""
        self.cfg.paired = False
        self.cfg.pairing_code = generate_pairing_code()
        save_config(self.config_path, self.cfg)
        _LOGGER.info("Client API pairing reset for %s", self.cfg.device_id)

    def _write_dj_response_event(self, payload: dict[str, object]) -> None:
        path = Path(self.cfg.dj_response_file)
        self._write_event_file(path, payload)

    def _write_command_event(self, payload: dict[str, object]) -> None:
        path = Path(self.cfg.command_event_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        with command_event_lock(path, blocking=True):
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = []
            if isinstance(existing, dict) and isinstance(existing.get("events"), list):
                events = existing["events"]
            else:
                events = existing if isinstance(existing, list) else [existing]
            events.append(payload)
            self._write_event_file(path, {"events": events[-20:]})

    @staticmethod
    def _write_event_file(path: Path, payload: dict[str, object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f".{path.name}.tmp")
        tmp_path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        tmp_path.chmod(0o600)
        tmp_path.replace(path)
        path.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--log-file", default="")
    parser.add_argument("--log-level", default="")
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.log_level:
        cfg.log_level = args.log_level.upper()
        save_config(args.config, cfg)

    setup_logging(args.log_file or cfg.log_file, cfg.log_level)
    _LOGGER.info("Starting DJConnect Pi Client API daemon")
    if _LOGGER.isEnabledFor(logging.INFO):
        log_raspberry_pi_system_info()
    daemon = ClientAPIDaemon(args.config)

    def handle_stop(signum: int, _frame: object) -> None:
        _LOGGER.info("Received signal %s", signum)
        daemon.stop()

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)
    daemon.start()
    daemon.wait()
    raise SystemExit(0)


def _playback_payload(playback: Playback) -> dict[str, object]:
    return {
        "title": playback.title,
        "artist": playback.artist,
        "image_url": playback.image_url,
        "is_playing": playback.is_playing,
        "volume": playback.volume,
        "shuffle": playback.shuffle,
        "repeat_state": playback.repeat,
        "position_seconds": playback.position_seconds,
        "duration_seconds": playback.duration_seconds,
        "output_device": playback.output_device,
        "output_devices": list(playback.output_devices),
    }


def _parse_queue_items(data: dict[str, object]) -> list[dict[str, object]]:
    raw_items, context_uri = queue_items_and_context(data) or (None, "")
    if not isinstance(raw_items, list):
        return []
    return compact_adjacent_tracks([
        {**parsed, "sourceIndex": source_index}
        for source_index, item in enumerate(raw_items[:100])
        if isinstance(item, dict) and (parsed := _queue_item(item, context_uri))
    ])


def _parse_playlist_items(data: dict[str, object]) -> list[dict[str, object]]:
    raw_items = _first_present(data, ("playlists", "items"))
    if not isinstance(raw_items, list):
        return []
    return [parsed for item in raw_items[:100] if isinstance(item, dict) and (parsed := _media_item(item, playlist=True))]


def _media_item(item: dict[str, object], playlist: bool = False) -> dict[str, object] | None:
    title = _media_item_value(item, "name", "title", "display_title", "track_name")
    subtitle = _media_item_value(item, "artist", "artist_name", "artists", "subtitle", "album")
    uri = playlist_command_target(item)
    context_uri = _media_item_value(item, "context_uri", "contextUri", "queue_context", "queueContext")
    index = item.get("index")
    image_url = _media_item_value(
        item,
        "image_url",
        "imageUrl",
        "album_image_url",
        "albumImageUrl",
        "album_art_url",
        "media_image_url",
        "entity_picture",
        "thumbnail_url",
    )
    if playlist:
        subtitle = _media_item_value(item, "owner", "owner_name", "description") or subtitle
        if not title or not uri:
            return None
    result: dict[str, object] = {
        "title": title,
        "subtitle": subtitle,
        "uri": uri,
        "imageUrl": image_url,
        "tint": "#8b5cf6" if playlist else "#38bdf8",
    }
    if not playlist:
        result["contextUri"] = context_uri
        result["index"] = index if isinstance(index, int) else None
    return result


def _media_item_value(item: dict[str, object], *keys: str) -> str:
    for key in keys:
        value = item.get(key)
        if value:
            return str(value)
    return ""


def _queue_item(item: dict[str, object], fallback_context: str = "") -> dict[str, object] | None:
    title = str(item.get("title") or item.get("name") or item.get("display_title") or item.get("track_name") or "")
    artist, album = queue_artist_and_album(item)
    uri = queue_track_uri(item)
    context_uri = queue_context_uri(item) or fallback_context
    index = item.get("index")
    image_url = str(item.get("album_image_url") or item.get("image_url") or item.get("thumbnail_url") or item.get("imageUrl") or "")
    duration = queue_duration_ms(item)
    return {
        "title": title,
        "subtitle": artist,
        "artist": artist,
        "album": album,
        "uri": uri,
        "imageUrl": image_url,
        "tint": "#38bdf8",
        "contextUri": context_uri,
        "index": index if type(index) is int and index >= 0 else None,
        **({"duration_ms": duration} if duration is not None else {}),
    }


def _first_present(data: dict[str, object], keys: tuple[str, ...]) -> object:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    for container_key in ("data", "result"):
        container = data.get(container_key)
        if isinstance(container, dict):
            value = _first_present(container, keys)
            if value is not None:
                return value
    return None


def _read_tail_text(path: Path, max_bytes: int) -> str:
    try:
        with path.open("rb") as handle:
            end = handle.seek(0, 2)
            start = max(0, end - max_bytes)
            handle.seek(start)
            data = handle.read(end - start)
    except FileNotFoundError:
        return ""
    return data.decode("utf-8", errors="replace")


def _systemd_unit_status(label: str, unit: str) -> dict[str, object]:
    try:
        result = subprocess.run(
            ["systemctl", "is-active", unit],
            check=False,
            capture_output=True,
            text=True,
            timeout=1.5,
        )
    except FileNotFoundError:
        return {"name": label, "status": "unknown", "detail": f"{unit}: systemctl unavailable"}
    except subprocess.TimeoutExpired:
        return {"name": label, "status": "unknown", "detail": f"{unit}: status timeout"}
    status = (result.stdout or result.stderr or "unknown").strip().splitlines()[0]
    normalized = {
        "active": "running",
        "inactive": "stopped",
        "failed": "failed",
        "activating": "starting",
        "deactivating": "stopping",
    }.get(status, "unknown")
    return {"name": label, "status": normalized, "detail": f"{unit}: {status}"}


if __name__ == "__main__":
    main()
