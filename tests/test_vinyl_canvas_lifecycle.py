import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("size", (320, 520))
def test_vinyl_tonearm_surface_is_released_and_repainted(size):
    probe = Path(__file__).parent / "probes" / "vinyl_canvas_lifecycle_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(size)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
