from io import BytesIO
from unittest.mock import Mock

import pytest

from djconnect_pi import health_watchdog


@pytest.mark.parametrize(("status", "body", "healthy"), [
    (200, b'{"success": true, "client_type": "raspberry_pi"}', True),
    (200, b'{"success": true, "client_type": "apple"}', False),
    (200, b'{"success": false, "client_type": "raspberry_pi"}', False),
    (201, b'{"success": true, "client_type": "raspberry_pi"}', False),
    (302, b'{"success": true, "client_type": "raspberry_pi"}', False),
    (503, b'{"success": true, "client_type": "raspberry_pi"}', False),
])
def test_watchdog_api_probe_requires_a_healthy_pi_response(monkeypatch, status, body, healthy):
    with BytesIO(body) as response:
        response.status = status
        connection = Mock()
        connection.getresponse.return_value = response
        http_connection = Mock(return_value=connection)
        monkeypatch.setattr(health_watchdog, "HTTPConnection", http_connection)

        assert health_watchdog.api_healthy("http://localhost:18080/", 4) is healthy
        http_connection.assert_called_once_with("localhost", 18080, timeout=4)
        connection.request.assert_called_once_with("GET", "/api/device/info")
        connection.close.assert_called_once()
        assert response.closed


def test_healthy_watchdog_keeps_state_file_until_health_changes(tmp_path, monkeypatch):
    state = tmp_path / "watchdog-state.json"
    api_healthy = Mock(side_effect=[True, True, False, True, True])
    monkeypatch.setattr(health_watchdog, "update_in_progress", Mock(return_value=False))
    systemd_active = Mock(return_value=True)
    monkeypatch.setattr(health_watchdog, "api_healthy", api_healthy)
    monkeypatch.setattr(health_watchdog, "systemd_active", systemd_active)
    args = {"local_url": "http://127.0.0.1:18080", "state_file": state, "threshold": 5, "timeout": 4, "reboot": False}

    assert health_watchdog.run_check(**args) == "healthy"
    original = state.stat()
    assert health_watchdog.run_check(**args) == "healthy"
    assert state.stat().st_ino == original.st_ino
    assert state.stat().st_mtime_ns == original.st_mtime_ns

    assert health_watchdog.run_check(**args) == "unhealthy 1/5"
    assert health_watchdog.load_failures(state) == 1
    assert health_watchdog.run_check(**args) == "healthy"
    assert health_watchdog.load_failures(state) == 0
    recovered = state.stat()
    assert health_watchdog.run_check(**args) == "healthy"
    assert state.stat().st_ino == recovered.st_ino
    assert state.stat().st_mtime_ns == recovered.st_mtime_ns
    assert api_healthy.call_count == 5
    assert systemd_active.call_count == 10


def test_watchdog_still_requests_reboot_at_threshold(tmp_path, monkeypatch):
    state = tmp_path / "watchdog-state.json"
    monkeypatch.setattr(health_watchdog, "api_healthy", Mock(return_value=True))
    monkeypatch.setattr(health_watchdog, "systemd_active", lambda unit: unit == "djconnect-api.service")
    reboot = Mock()
    monkeypatch.setattr(health_watchdog.subprocess, "run", reboot)
    args = {"local_url": "http://127.0.0.1:18080", "state_file": state, "threshold": 5, "timeout": 4, "reboot": True}
    monkeypatch.setattr(health_watchdog, "update_in_progress", Mock(return_value=False))
    health_watchdog.save_failures(state, 3)

    assert health_watchdog.run_check(**args) == "unhealthy 4/5"
    reboot.assert_not_called()
    assert health_watchdog.run_check(**args) == "reboot requested"
    reboot.assert_called_once_with(["/usr/bin/systemctl", "reboot"], check=True, timeout=10)
    assert health_watchdog.load_failures(state) == 5


def test_slow_update_resets_streak_then_requires_five_new_failures(tmp_path, monkeypatch):
    state = tmp_path / "watchdog-state.json"
    health_watchdog.save_failures(state, 4)
    monkeypatch.setattr(health_watchdog, "api_healthy", Mock(side_effect=TimeoutError))
    monkeypatch.setattr(health_watchdog, "systemd_active", Mock(return_value=True))
    updater = Mock(return_value=True)
    monkeypatch.setattr(health_watchdog, "update_in_progress", updater)
    reboot = Mock()
    monkeypatch.setattr(health_watchdog.subprocess, "run", reboot)
    args = {"local_url": "http://localhost", "state_file": state, "threshold": 5, "timeout": 4, "reboot": True}

    for _ in range(6):
        assert health_watchdog.run_check(**args) == "deferred during update"
    assert health_watchdog.load_failures(state) == 0
    updater.return_value = False
    for n in range(1, 5):
        assert health_watchdog.run_check(**args) == f"unhealthy {n}/5"
    reboot.assert_not_called()
    assert health_watchdog.run_check(**args) == "reboot requested"
    reboot.assert_called_once_with(["/usr/bin/systemctl", "reboot"], check=True, timeout=10)


def test_update_window_uses_systemd_activation_and_expires(monkeypatch):
    show = Mock()
    monkeypatch.setattr(health_watchdog.subprocess, "run", show)
    monkeypatch.setattr(health_watchdog.time, "monotonic_ns", lambda: 3000 * 10**9)
    for status, start, expected in (
        ("activating", 2999, True),  # Type=oneshot while installing
        ("active", 301, True),
        ("activating", 300, False),
        ("activating", 3001, False),
        ("activating", 0, False),
        ("inactive", 2999, False),
        ("failed", 2999, False),
    ):
        show.return_value.stdout = f"ActiveState={status}\nInactiveExitTimestampMonotonic={start * 10**6}\n"
        assert health_watchdog.update_in_progress() is expected
    show.return_value.stdout = "ActiveState=activating\nInactiveExitTimestampMonotonic=bad"
    assert not health_watchdog.update_in_progress()
    show.side_effect = health_watchdog.subprocess.TimeoutExpired("systemctl", 5)
    assert not health_watchdog.update_in_progress()


def test_service_switch_during_probe_does_not_trigger_reboot(tmp_path, monkeypatch):
    state = tmp_path / "watchdog-state.json"
    health_watchdog.save_failures(state, 4)
    monkeypatch.setattr(health_watchdog.time, "monotonic_ns", lambda: 10**12)
    monkeypatch.setattr(health_watchdog, "api_healthy", Mock(side_effect=ConnectionError))
    run = Mock(side_effect=[
        Mock(returncode=3),
        Mock(returncode=3),
        Mock(stdout="ActiveState=activating\nInactiveExitTimestampMonotonic=999000000\n"),
    ])
    monkeypatch.setattr(health_watchdog.subprocess, "run", run)
    result = health_watchdog.run_check(
        local_url="http://localhost", state_file=state, threshold=5, timeout=4, reboot=True
    )
    assert run.call_args.args[0][:3] == ["systemctl", "show", "djconnect-updater.service"]
    assert result == "deferred during update"
    assert health_watchdog.load_failures(state) == 0
