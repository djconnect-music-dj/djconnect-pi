import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_native_information_lifecycle_preserves_reading_and_feedback_focus(width, tmp_path):
    probe = Path(__file__).parent / "probes" / "compact_information_lifecycle.py"
    screen = tmp_path / "qt-touch-screen.json"
    screen.write_text(json.dumps({"screens": [{
        "name": "Pi test screen", "width": 1280, "height": 2048,
        "logicalDpi": 96, "logicalBaseDpi": 96,
    }]}))
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={screen}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
