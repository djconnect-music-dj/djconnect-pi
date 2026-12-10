"""Drive the active-session Flow reader through two real Qt viewport profiles."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_active_flow_scrolls_through_bounded_history_without_leaving_session(tmp_path: Path, width: int) -> None:
    pytest.importorskip("PySide6")
    probe = Path(__file__).parent / "probes/active_flow_reader_readback.py"
    display = tmp_path / "qt-flow-reader-screen.json"
    display.write_text(json.dumps({"screens": [{"width": 1280, "height": 2048}]}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "flow-reader.json")],
        env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={display}",
             "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True,
        capture_output=True,
        timeout=150,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
