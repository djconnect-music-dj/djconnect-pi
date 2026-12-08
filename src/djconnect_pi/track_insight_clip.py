"""Encode one bounded Track Insight clip from successive QML card captures."""
import os
import re
import shutil
import subprocess
from functools import cache

from PySide6.QtCore import (
    QIODevice,
    QObject,
    QProcess,
    QSaveFile,
    QSize,
    Qt,
    QTemporaryFile,
    QTimer,
    Signal,
)
from PySide6.QtGui import QImage

FRAME_RATE = 24
FRAME_COUNT = 6 * FRAME_RATE


def clip_format():
    try:
        from PySide6 import QtMultimedia
    except ImportError:
        return None
    if not all(hasattr(QtMultimedia, name) for name in (
            "QMediaFormat", "QMediaCaptureSession", "QMediaRecorder", "QVideoFrame", "QVideoFrameInput")):
        return None
    QMediaFormat = QtMultimedia.QMediaFormat
    fmt = QMediaFormat(QMediaFormat.FileFormat.MPEG4)
    fmt.setVideoCodec(QMediaFormat.VideoCodec.H264)
    return fmt if fmt.isSupported(QMediaFormat.ConversionMode.Encode) else None


@cache
def ffmpeg_clip_encoder() -> str | None:
    executable = shutil.which("ffmpeg")
    if not executable:
        return None
    try:
        result = subprocess.run(
            [executable, "-hide_banner", "-encoders"], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=12, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0 and re.search(rb"(?m)^\s*V\S*\s+libx264\s", result.stdout):
        return executable
    return None


class TrackInsightClip(QObject):
    frameRequested = Signal(float)
    finished = Signal(str)

    def __init__(self, path, height, fmt, current, parent=None):
        from PySide6.QtMultimedia import (
            QMediaCaptureSession,
            QMediaRecorder,
            QVideoFrame,
            QVideoFrameInput,
        )

        super().__init__(parent)
        self._current = current
        self._video_frame = QVideoFrame
        self._stopped_state = QMediaRecorder.RecorderState.StoppedState
        self._size = QSize(1080, height)
        self._target = QSaveFile(path, self)
        self._session = QMediaCaptureSession(self)
        self._recorder = QMediaRecorder(self)
        self._input = QVideoFrameInput(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(15_000)
        self._timer.timeout.connect(lambda: self.stop("failed"))
        self._index = 0
        self._pending_frame = None
        self._waiting_for_image = False
        self._end_sent = False
        self._outcome = ""
        self._finished = False

        self._session.setRecorder(self._recorder)
        self._session.setVideoFrameInput(self._input)
        self._recorder.setVideoFrameRate(FRAME_RATE)
        self._recorder.setVideoResolution(self._size)
        self._recorder.setMediaFormat(fmt)
        self._recorder.setAutoStop(True)
        self._recorder.errorOccurred.connect(lambda *_: self.stop("encoding_failed"))
        self._recorder.recorderStateChanged.connect(self._state_changed)
        self._input.readyToSendVideoFrame.connect(self._request_or_send, Qt.ConnectionType.QueuedConnection)

    def start(self):
        if not self._current():
            self._finish("cancelled")
            return
        if not self._target.open(QIODevice.OpenModeFlag.WriteOnly):
            self._finish("failed")
            return
        self._recorder.setOutputDevice(self._target)
        if self._recorder.outputDevice() is not self._target:
            self._finish("failed")
            return
        self._timer.start()
        self._recorder.record()

    def supply(self, image: QImage):
        if not self._waiting_for_image or self._outcome:
            return
        self._waiting_for_image = False
        if image.size() != self._size:
            self.stop("failed")
            return
        frame = self._video_frame(image)
        frame.setStartTime(self._index * 1_000_000 // FRAME_RATE)
        frame.setEndTime((self._index + 1) * 1_000_000 // FRAME_RATE)
        self._pending_frame = frame
        self._request_or_send()

    def _request_or_send(self):
        if self._finished or self._outcome or self._waiting_for_image or self._end_sent:
            return
        if not self._current():
            self.stop()
            return
        if self._pending_frame is not None:
            if not self._input.sendVideoFrame(self._pending_frame):
                return
            self._pending_frame = None
            self._index += 1
            self._timer.start()
        if self._index == FRAME_COUNT:
            self._end_sent = True
            if not self._input.sendVideoFrame(self._video_frame()):
                self._end_sent = False
            return
        self._waiting_for_image = True
        self.frameRequested.emit(self._index / FRAME_COUNT)

    def stop(self, outcome="cancelled"):
        if self._finished or self._outcome:
            return
        self._outcome = outcome
        if self._recorder.recorderState() != self._stopped_state:
            self._recorder.stop()
        else:
            self._finish(outcome)

    def _state_changed(self, state):
        if state != self._stopped_state:
            return
        outcome = self._outcome or ("saved" if self._end_sent else "encoding_failed")
        self._finish(outcome)

    def _finish(self, outcome):
        if self._finished:
            return
        self._finished = True
        self._timer.stop()
        if outcome == "saved":
            outcome = "cancelled" if not self._current() else "saved" if self._target.commit() else "failed"
        if outcome != "saved" and self._target.isOpen():
            self._target.cancelWriting()
            self._target.commit()
        self.finished.emit(outcome)


class FfmpegTrackInsightClip(QObject):
    frameRequested = Signal(float)
    finished = Signal(str)

    def __init__(self, path, height, executable, current, parent=None):
        super().__init__(parent)
        self._path = path
        self._current = current
        self._size = QSize(1080, height)
        self._temporary = QTemporaryFile(path + ".XXXXXX", self)
        self._process = QProcess(self)
        self._process.setProgram(executable)
        self._process.setStandardOutputFile(QProcess.nullDevice())
        self._process.setStandardErrorFile(QProcess.nullDevice())
        self._process.started.connect(self._process_started)
        self._process.bytesWritten.connect(self._request_frame)
        self._process.errorOccurred.connect(self._process_error)
        self._process.finished.connect(self._process_finished)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(15_000)
        self._timer.timeout.connect(lambda: self.stop("failed"))
        self._index = 0
        self._waiting_for_image = False
        self._input_complete = False
        self._outcome = ""
        self._finished = False

    def start(self):
        if not self._current():
            self._finish("cancelled")
            return
        if not self._temporary.open():
            self._finish("failed")
            return
        self._temporary.close()
        self._process.setArguments([
            "-nostdin", "-loglevel", "error", "-filter_threads", "1",
            "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{self._size.width()}x{self._size.height()}", "-framerate", str(FRAME_RATE),
            "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-threads", "1", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-f", "mp4", "-y", self._temporary.fileName(),
        ])
        self._timer.start()
        self._process.start()

    def _process_started(self):
        if self._outcome:
            self._process.kill()
        else:
            self._request_frame()

    def supply(self, image: QImage):
        if not self._waiting_for_image or self._outcome or self._finished:
            return
        self._waiting_for_image = False
        if not self._current():
            self.stop()
            return
        if image.size() != self._size:
            self.stop("failed")
            return
        # A 1080-pixel RGB row is four-byte aligned, so QImage adds no padding.
        rgb = image.convertToFormat(QImage.Format.Format_RGB888)
        data = bytes(rgb.constBits())
        self._index += 1
        if self._process.write(data) != len(data):
            self.stop("encoding_failed")

    def _request_frame(self):
        if (self._finished or self._outcome or self._waiting_for_image or self._input_complete
                or self._process.bytesToWrite()):
            return
        if not self._current():
            self.stop()
            return
        self._timer.start()
        if self._index == FRAME_COUNT:
            self._input_complete = True
            self._process.closeWriteChannel()
            return
        self._waiting_for_image = True
        self.frameRequested.emit(self._index / FRAME_COUNT)

    def stop(self, outcome="cancelled"):
        if self._finished or self._outcome:
            return
        self._outcome = outcome
        state = self._process.state()
        if state == QProcess.ProcessState.NotRunning:
            self._finish(outcome)
        elif state == QProcess.ProcessState.Running:
            self._process.kill()

    def _process_error(self, _error):
        outcome = self._outcome or "encoding_failed"
        if self._process.state() == QProcess.ProcessState.NotRunning:
            self._finish(outcome)
        else:
            self.stop(outcome)

    def _process_finished(self, code, status):
        succeeded = code == 0 and status == QProcess.ExitStatus.NormalExit and self._input_complete
        self._finish(self._outcome or ("saved" if succeeded else "encoding_failed"))

    def _finish(self, outcome):
        if self._finished:
            return
        self._finished = True
        self._timer.stop()
        if outcome == "saved" and not self._current():
            outcome = "cancelled"
        temporary_path = self._temporary.fileName()
        if outcome == "saved":
            try:
                if not os.path.getsize(temporary_path):
                    outcome = "encoding_failed"
                else:
                    os.replace(temporary_path, self._path)
            except OSError:
                outcome = "failed"
        if temporary_path and outcome != "saved":
            self._temporary.remove()
        self.finished.emit(outcome)
