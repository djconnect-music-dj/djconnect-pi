import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_flow_delegates_release_only_on_low_memory_horizon(width, tmp_path):
    probe = Path(__file__).parent / "probes" / "compact_flow_lifecycle_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not any("ConnectionStatusPopup.qml" in line and "TypeError" in line
                   for line in result.stderr.splitlines()), result.stderr


@pytest.mark.parametrize("count", (20, 72))
def test_compact_flow_only_loads_viewport_cards(tmp_path, count):
    probe = Path(__file__).parent / "probes" / "compact_flow_lifecycle_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), "720", str(tmp_path / "fixture.json"), "candidate", str(count)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Binding loop detected' not in result.stderr, result.stderr
