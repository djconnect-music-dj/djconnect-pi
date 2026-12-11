"""Offscreen Qt verifies glass coordinate rebinding, not GPU speed."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

_DRIVER = """
import sys
from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

fixture, material, width = sys.argv[1:]
source = Path(fixture).read_text(encoding="utf-8")
source = source.replace("__MATERIAL__", Path(material).as_uri()).replace("__WIDTH__", width)
app = QGuiApplication([])
engine = QQmlEngine()
component = QQmlComponent(engine)
component.setData(source.encode("utf-8"), QUrl.fromLocalFile(fixture))
item = component.create()
assert item is not None, [error.toString() for error in component.errors()]
assert item.property("result") is True
"""


@pytest.mark.parametrize("width", (720, 1200))
def test_visible_glass_refreshes_while_ineligible_surfaces_skip_mapping(width):
    pytest.importorskip("PySide6")
    source_root = Path(__file__).resolve().parents[1]
    fixture = source_root / "tests/probes/glass_backdrop_geometry.qml"
    material = source_root / "src/djconnect_pi/qml"
    result = subprocess.run(
        [sys.executable, "-c", _DRIVER, str(fixture), str(material), str(width)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        check=False,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
