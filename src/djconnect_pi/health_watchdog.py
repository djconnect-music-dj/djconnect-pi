from __future__ import annotations

import argparse
import json
import logging
import subprocess
import time
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from .config import DEFAULT_CONFIG_PATH, DEFAULT_LOG_LEVEL, load_config
from .logging_config import setup_logging

_LOGGER = logging.getLogger(__name__)
UPDATE_GRACE_SECONDS = 45 * 60
DEFAULT_STATE_FILE = Path("/opt/djconnect/config/watchdog-state.json")


def api_healthy(local_url: str, timeout: float) -> bool:
    endpoint = urlsplit(local_url)
    if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
            or endpoint.username is not None or endpoint.query or endpoint.fragment):
        return False
    connection_type = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
    with closing(connection_type(endpoint.hostname, endpoint.port, timeout=timeout)) as connection:
        connection.request("GET", f"{endpoint.path.rstrip('/')}/api/device/info")
        with connection.getresponse() as response:
            if response.status != 200:
                _LOGGER.warning("Watchdog API health returned HTTP %s", response.status)
                return False
            data = json.load(response)
    return bool(data.get("success") and data.get("client_type") == "raspberry_pi")


def systemd_active(service_name: str) -> bool:
    result = subprocess.run(
        ["systemctl", "is-active", "--quiet", service_name],
        check=False,
        timeout=5,
    )
    return result.returncode == 0


def update_in_progress() -> bool:
    """Bound the exception to the current systemd updater invocation."""
    try:
        result = subprocess.run(
            [
                "systemctl",
                "show",
                "djconnect-updater.service",
                "--property=ActiveState,InactiveExitTimestampMonotonic",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        fields = dict(line.split("=", 1) for line in result.stdout.splitlines())
        # Type=oneshot stays "activating" until the installer exits.
        if fields.get("ActiveState") not in {"activating", "active"}:
            return False
        started_us = int(fields["InactiveExitTimestampMonotonic"])
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        _LOGGER.warning("Cannot verify updater activity, keeping normal watchdog checks")
        return False

    age_us = time.monotonic_ns() // 1000 - started_us
    return started_us > 0 and 0 <= age_us < UPDATE_GRACE_SECONDS * 1_000_000


def load_failures(path: Path) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    return max(0, int(data.get("failures") or 0)) if isinstance(data, dict) else 0


def save_failures(path: Path, failures: int) -> None:
    payload = (json.dumps({"failures": max(0, failures)}, sort_keys=True) + "\n").encode("utf-8")
    if failures == 0:
        try:
            if path.read_bytes() == payload:
                return
        except FileNotFoundError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)


def run_check(
    *,
    local_url: str,
    state_file: Path,
    threshold: int,
    timeout: float,
    reboot: bool,
) -> str:
    checks = {
        "api": False,
        "api_service": systemd_active("djconnect-api.service"),
        "client_service": systemd_active("djconnect-client.service"),
    }
    try:
        checks["api"] = api_healthy(local_url, timeout)
    except Exception as exc:  # noqa: BLE001 - the watchdog records every API probe failure as unhealthy
        _LOGGER.warning("Watchdog API health failed: %s", exc)

    healthy = all(checks.values())
    if healthy:
        save_failures(state_file, 0)
        return "healthy"

    # Check after probing so an update starting during an API timeout is covered.
    if update_in_progress():
        save_failures(state_file, 0)
        _LOGGER.warning("Watchdog failure deferred during DJConnect update: %s", checks)
        return "deferred during update"

    failures = load_failures(state_file) + 1
    save_failures(state_file, failures)
    _LOGGER.warning("DJConnect watchdog failure %s/%s: %s", failures, threshold, checks)
    if failures < threshold:
        return f"unhealthy {failures}/{threshold}"

    _LOGGER.error("DJConnect watchdog threshold reached; reboot=%s", reboot)
    if reboot:
        subprocess.run(["/usr/bin/systemctl", "reboot"], check=True, timeout=10)
    return "reboot requested"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE_FILE)
    parser.add_argument("--threshold", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=4.0)
    parser.add_argument("--no-reboot", action="store_true")
    parser.add_argument("--log-file", default="")
    args = parser.parse_args()

    cfg = load_config(args.config)
    level = "WARNING" if cfg.log_level == DEFAULT_LOG_LEVEL and args.log_file else cfg.log_level
    setup_logging(args.log_file or cfg.log_file, level)
    result = run_check(
        local_url=cfg.local_url,
        state_file=args.state_file,
        threshold=max(1, args.threshold),
        timeout=max(0.5, args.timeout),
        reboot=not args.no_reboot,
    )
    print(result)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
