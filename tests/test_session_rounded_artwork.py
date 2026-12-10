"""Native inline cover shape, scope/motion and bounded decoded rendition."""
import os
import subprocess
import sys
from base64 import b64decode
from pathlib import Path

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from djconnect_pi.session_forecast_image import decode_pixels
from djconnect_pi.session_playback_artwork import rounded_inline_cover


@pytest.mark.parametrize(("compact", "side"), [(True, 128), (False, 480)])
def test_rounds_only_inline_and_keeps_existing_aspect_fit(compact, side):
    original = QImage(800, 400, QImage.Format.Format_RGB32)
    original.fill(QColor("#27bc47"))
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert original.save(buffer, "PNG")
    raw = bytes(buffer.data())
    calls = []

    def render(image):
        calls.append(image.size())
        return rounded_inline_cover(image, compact=compact)

    source, rendition = decode_pixels(raw, "image/png", lambda: True, rendition=render)
    assert calls == [original.size()]
    assert b64decode(source.split(",", 1)[1]) == raw  # Fullscreen keeps original bytes.
    image = QImage.fromData(b64decode(rendition.split(",", 1)[1]))
    assert (image.width(), image.height()) == (side, side // 2)
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(side - 1, side // 2 - 1).alpha() == 0
    assert image.pixelColor(side // 2, side // 4).name() == "#27bc47"

    still_admitted = [True]

    def withdraw(_):
        still_admitted[0] = False
        return rendition

    assert not decode_pixels(raw, "image/png", lambda: still_admitted[0], rendition=withdraw)


@pytest.mark.parametrize("width", [720, 1200])
def test_qml_rounded_session_cover_only_breathes_on_fresh_confirmed_play(width, tmp_path):
    probe = Path(__file__).parent / "probes/track_artwork_readback.py"
    result = subprocess.run(
        [sys.executable, str(probe), str(width), str(tmp_path / "fixture.json"), "--rounded-cover-only"],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        capture_output=True, text=True, timeout=18, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
