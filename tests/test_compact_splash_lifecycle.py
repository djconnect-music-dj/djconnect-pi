import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("width", (720, 1200))
def test_native_splash_releases_only_compact_content_after_fade(width, tmp_path):
    probe = Path(__file__).parent / "probes" / "compact_splash_lifecycle.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "fixture.json")],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
