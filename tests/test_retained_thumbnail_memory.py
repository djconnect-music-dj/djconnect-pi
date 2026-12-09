import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (1200, 720))
def test_retained_thumbnails_bound_decode_and_release_when_page_hides(width: int) -> None:
    probe = Path(__file__).parent / "probes" / "retained_thumbnail_memory_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
