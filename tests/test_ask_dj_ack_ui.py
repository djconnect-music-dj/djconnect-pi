import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_qml_ask_dj_sent_ack_expires_without_touching_pending_request(tmp_path: Path, width: int) -> None:
    result = subprocess.run(
        [sys.executable, str(Path(__file__).parent / "probes" / "ask_dj_ack_readback.py"),
         str(width), str(tmp_path / "ask-dj-ack.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True, capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
