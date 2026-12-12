"""Actual QML admission/withdrawal, isolated from the shared Qt test process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("width", "slow_splash"), [(720, False), (1200, False), (1200, True)]
)
def test_native_visit_is_context_bound_on_both_profiles(width, slow_splash):
    probe = Path(__file__).parent / "probes/vibescape_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), *(["--slow-splash"] if slow_splash else [])],
        capture_output=True,
        text=True,
        timeout=35,
        check=False,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS:" in result.stdout
