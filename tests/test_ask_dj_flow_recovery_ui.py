import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_uncertain_flow_question_recovers_in_context(width, tmp_path):
    probe = Path(__file__).parent / "probes" / "ask_dj_flow_recovery_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "config.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=18, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
