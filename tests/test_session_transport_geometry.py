import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_session_and_artwork_transport_grids(width: int, tmp_path: Path) -> None:
    probe = Path(__file__).parent / "probes/session_popover_pair_geometry.py"
    display = tmp_path / "offscreen.json"
    display.write_text(json.dumps({"screens": [{"width": 1200, "height": 1920}]}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "transport.json")],
        env={
            **os.environ,
            "QT_QPA_PLATFORM": f"offscreen:configfile={display}",
            "QT_QUICK_BACKEND": "software",
        },
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
