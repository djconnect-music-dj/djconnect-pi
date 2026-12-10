"""Album pixels from the current Runtime's renderer-safe playback proxy."""
import base64
import re

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath

from .session_forecast_image import ForecastImages, fetch_proxy_pixels
from .session_projection import session_playback
from .session_transport import SessionError, private_scope_allowed

PROXY_PATH = re.compile(r"/api/djconnect/v1/image_proxy/[A-Za-z0-9_-]{24}")


def rounded_inline_cover(image, *, compact):
    """One bounded private rendition, derived from the existing validated decode."""
    limit, fraction = (128, 0.095) if compact else (480, 0.05)
    return rounded_rendition(image, limit=limit, fraction=fraction)


def rounded_rendition(image, *, limit, fraction):
    limit = min(limit, max(image.width(), image.height()))
    if limit <= 0:
        return ""
    scaled = image.scaled(limit, limit, Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
    rounded = QImage(scaled.size(), QImage.Format.Format_ARGB32_Premultiplied)
    if rounded.isNull():
        return ""
    rounded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(rounded)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        radius = min(rounded.width(), rounded.height()) * fraction
        path = QPainterPath()
        path.addRoundedRect(QRectF(rounded.rect()), radius, radius)
        # Draw through antialiased coverage, not aliased QPainter clip edges.
        painter.fillPath(path, Qt.GlobalColor.white)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.drawImage(0, 0, scaled)
    finally:
        painter.end()
    data = QBuffer()
    if not data.open(QIODevice.OpenModeFlag.WriteOnly) or not rounded.save(data, "PNG"):
        return ""
    payload = bytes(data.data())
    if len(payload) > limit * limit * 5 + 1024:
        return ""
    return "data:image/png;base64," + base64.b64encode(payload).decode("ascii")


class PlaybackArtwork(ForecastImages):
    def sync(self):
        if self.closed:
            return
        owner = self.owner
        session = owner._session
        lease = binding = None
        if (self.visible and owner._foreground and owner._running_action not in {"start", "end"}
                and private_scope_allowed(owner)):
            playback = session_playback(session)
            if playback:
                path = session["broadcast"]["playback"].get("artwork_url")
                if isinstance(path, str) and PROXY_PATH.fullmatch(path):
                    try:
                        binding = owner.transport.binding()
                    except SessionError:
                        pass
                    else:
                        lease = {"session_id": session["session_id"], "item_id": playback["item_id"],
                                 "path": path, "deadline": None,
                                 "compact": owner.backend.cfg.release_profile == "pi-zero-2w-arm64"}
        self._set_lease(binding, lease)

    def _attempt_bucket(self):
        return self.desired["session_id"], self.desired["item_id"]

    def fetch(self, binding, lease, allowed):
        path = lease["path"]
        if not PROXY_PATH.fullmatch(path):
            return ""
        return fetch_proxy_pixels(binding, path, allowed,
                                  rendition=lambda image: rounded_inline_cover(image, compact=lease["compact"]))

    def public_pixels(self, pixels):
        source, inline = pixels
        return {"source": source, "inline_source": inline, "session_id": self.desired["session_id"],
                "item_id": self.desired["item_id"]}
