import subprocess
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QDeadlineTimer
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtTest import QTest

from djconnect_pi import app as pi_app
from djconnect_pi import track_insight_clip


@pytest.mark.parametrize(("encoders", "available"), [
    (b" V....D libx264  libx264 H.264\n", True),
    (b" V....D libx264rgb  libx264 H.264 RGB\n", False),
])
def test_ffmpeg_clip_requires_libx264(monkeypatch, encoders, available):
    executable = "/usr/bin/ffmpeg"
    monkeypatch.setattr(track_insight_clip.shutil, "which", lambda name: executable)
    monkeypatch.setattr(track_insight_clip.subprocess, "run", Mock(
        return_value=subprocess.CompletedProcess([executable], 0, stdout=encoders),
    ))
    assert track_insight_clip.ffmpeg_clip_encoder() == (executable if available else None)


@pytest.mark.parametrize("encoder", ["/usr/bin/ffmpeg", None])
def test_track_insight_probes_external_encoder_without_blocking_the_ui(tmp_path, monkeypatch, encoder):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])
    assert app
    backend = pi_app.DJConnectBackend(tmp_path / "config.json")
    backend._executor.submit = Mock()
    qt_probe = Mock(return_value=None)
    monkeypatch.setattr(pi_app, "clip_format", qt_probe)
    probe = Mock(return_value=encoder)
    monkeypatch.setattr(pi_app, "ffmpeg_clip_encoder", probe)
    changes = Mock()
    backend.trackInsightClipSupportChanged.connect(changes)
    try:
        backend.prepareTrackInsightClip()
        backend.prepareTrackInsightClip()
        assert not backend.trackInsightClipSupported
        assert not backend.trackInsightClipSupportKnown
        probe.assert_not_called()
        backend._executor.submit.assert_called_once()
        backend._executor.submit.call_args.args[0]()
        assert backend.trackInsightClipSupportKnown
        assert backend.trackInsightClipSupported == bool(encoder)
        probe.assert_called_once()
        changes.assert_called_once()
        if encoder is None:
            probe.return_value = "/usr/bin/ffmpeg"
            backend.prepareTrackInsightClip()
            assert not backend.trackInsightClipSupportKnown
            assert backend._executor.submit.call_count == 2
            backend._executor.submit.call_args.args[0]()
            assert backend.trackInsightClipSupportKnown
            assert backend.trackInsightClipSupported
        submissions = backend._executor.submit.call_count
        backend.prepareTrackInsightClip()
        assert backend._executor.submit.call_count == submissions
        qt_probe.assert_called_once()
    finally:
        backend.shutdown()
        backend.deleteLater()


def test_ffmpeg_clip_recovers_after_the_encoder_is_installed(monkeypatch):
    executable = "/usr/bin/ffmpeg"
    which = Mock(side_effect=[None, executable])
    monkeypatch.setattr(track_insight_clip.shutil, "which", which)
    monkeypatch.setattr(track_insight_clip.subprocess, "run", Mock(return_value=subprocess.CompletedProcess(
        [executable], 0, stdout=b" V....D libx264  libx264 H.264\n",
    )))
    assert track_insight_clip.ffmpeg_clip_encoder() is None
    assert track_insight_clip.ffmpeg_clip_encoder() == executable


@pytest.mark.parametrize("scope_changes", [False, True])
def test_ffmpeg_clip_publishes_only_while_export_scope_is_current(tmp_path, monkeypatch, scope_changes):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])
    monkeypatch.setattr(track_insight_clip, "FRAME_COUNT", 2)
    encoder = tmp_path / "encoder"
    encoder.write_text(
        "#!/bin/sh\n"
        "for target do :; done\n"
        "cat >/dev/null\n"
        "sleep 0.3\n"
        "printf encoded >\"$target\"\n",
        encoding="utf-8",
    )
    encoder.chmod(0o700)
    destination = tmp_path / "clip.mp4"
    destination.write_bytes(b"previous")
    current = True
    clip = track_insight_clip.FfmpegTrackInsightClip(
        str(destination), 2, str(encoder), lambda: current, app,
    )
    image = QImage(1080, 2, QImage.Format.Format_RGBA8888)
    image.fill(0)
    statuses = []
    clip.frameRequested.connect(lambda _: clip.supply(image))
    clip.finished.connect(statuses.append)
    try:
        clip.start()
        deadline = QDeadlineTimer(3000)
        while not clip._input_complete and not statuses and not deadline.hasExpired():
            QTest.qWait(5)
        assert clip._input_complete and not statuses
        assert destination.read_bytes() == b"previous"
        if scope_changes:
            current = False
        while not statuses and not deadline.hasExpired():
            QTest.qWait(5)
        assert statuses == (["cancelled"] if scope_changes else ["saved"])
        assert destination.read_bytes() == (b"previous" if scope_changes else b"encoded")
        assert not list(tmp_path.glob("clip.mp4.*"))
    finally:
        clip.stop()
        clip.deleteLater()


@pytest.mark.parametrize("cancel", [False, True])
def test_ffmpeg_clip_finishes_when_encoder_cannot_start(tmp_path, monkeypatch, cancel):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])
    destination = tmp_path / "clip.mp4"
    clip = track_insight_clip.FfmpegTrackInsightClip(
        str(destination), 1080, str(tmp_path / "missing-encoder"), lambda: True, app,
    )
    statuses = []
    clip.finished.connect(statuses.append)
    try:
        clip.start()
        if cancel:
            clip.stop()
        deadline = QDeadlineTimer(3000)
        while not statuses and not deadline.hasExpired():
            QTest.qWait(5)
        assert statuses == (["cancelled"] if cancel else ["encoding_failed"])
        assert not list(tmp_path.iterdir())
    finally:
        clip.stop()
        clip.deleteLater()
