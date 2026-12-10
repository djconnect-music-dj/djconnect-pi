import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (1200, 720))
def test_active_flow_search_stays_inline(width, tmp_path):
    probe = Path(__file__).parent / "probes" / "inline_active_search_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=25, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
