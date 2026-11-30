from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QObject, QUrl, Signal

from djconnect_pi.i18n import SUPPORTED_LANGUAGES, translate
from djconnect_pi.music_canvas import MusicCanvas, validate_snapshot
from djconnect_pi.session_transport import (
    SessionBinding,
    SessionError,
    SessionTransport,
)

BINDING = SessionBinding(
    "http://homeassistant.local:8123", "djconnect-raspberry-pi-ABCDEF123456", "test-token",
    "owner", "owner", False, "personal", "private", "nl",
)


def snapshot():
    return {
        "success": True, "contract_version": 1, "binding": "a" * 64, "revision": 4,
        "can_manage_devices": True, "per_screen_composition_and_cadence": True,
        "per_screen_matte_size": True, "frame_matching_matte": True,
        "preferences": {
            "enabled": True, "selected_targets": ["tv", "frame"], "composition": "central",
            "matte": "matching", "cadence": "1800", "cadence_overrides": {"frame": "900"},
            "presentation_overrides": {"tv": {"matte": "matching", "show_track_title": True,
                                               "frame_finish": "walnut", "match_frame": True}},
        },
        "targets": [
            {"id": "tv", "name": "Television", "adapter": "samsung", "state": "ready",
             "screen": {"width": 1920, "height": 1080, "orientation": "landscape"}},
            {"id": "frame", "name": "Hall frame", "adapter": "switchbot", "state": "needs_setup", "screen": {}},
        ],
    }


class Owner(QObject):
    changed = Signal()
    contextCleared = Signal()

    def __init__(self):
        super().__init__()
        self._foreground = self._view_active = True
        self._owner_epoch = 3
        self._session = {"session_id": "session"}
        self.tasks = []
        self.calls = []
        self.document = snapshot()
        self.failed_write = False
        self.transport = SimpleNamespace(binding=lambda: BINDING, music_canvas=self.call)
        self.backend = SimpleNamespace(
            demoMode=False, _session_executor=SimpleNamespace(submit=self.tasks.append),
        )

    def call(self, binding, action, payload):
        assert binding == BINDING
        self.calls.append((action, deepcopy(payload)))
        if action == "read":
            return deepcopy(self.document)
        if action == "preview":
            return b"synthetic-jpeg"
        if action == "update":
            self.document["preferences"].update(payload["patch"])
            self.document["revision"] += 1
            if self.failed_write:
                raise SessionError("uncertain")
        return {**self.document, "operation_id": payload["operation_id"]}

    def flush(self):
        while self.tasks:
            self.tasks.pop(0)()


@pytest.fixture
def canvas():
    app = QCoreApplication.instance() or QCoreApplication([])
    owner = Owner()
    panel = MusicCanvas(owner)
    assert panel.open()
    owner.flush()
    yield panel, owner
    panel.shutdown()
    app.processEvents()


@pytest.mark.parametrize(("observed", "presented", "adapter"), [
    ("waiting_screen", "waiting_screen", "switchbot"),
    ("canvas_upload_unknown", "canvas_upload_unknown", "samsung"),
    ("canvas_switchbot_setup_required", "canvas_switchbot_setup_required", "switchbot"),
    ("unexpected_provider_detail", "unavailable", "samsung"),
])
def test_canvas_displays_only_known_screen_states_without_triggering_effects(canvas, observed, presented, adapter):
    panel, owner = canvas
    owner.document["targets"][0].update(state=observed, adapter=adapter)
    panel.select("tv")
    owner.flush()

    assert panel.state["targets"][0]["status"] == presented
    assert panel.state["target"]["status"] == presented
    assert not panel.state["target"]["needs_setup"]
    assert not panel.state["target"]["can_request_artwork"]
    panel.newArtwork()
    assert owner.calls == [("read", {}), ("read", {})]
    key = "canvas_state_" + presented
    for language in SUPPORTED_LANGUAGES:
        assert translate(language, key) != key
        if presented != "unavailable":
            assert translate(language, key + "_help") != key + "_help"


def test_per_screen_patch_preserves_other_screen_styles_and_selected_cadence(canvas):
    panel, owner = canvas
    panel.select("frame")
    owner.flush()
    assert panel.state["target"]["style"]["cadence"] == "900"
    assert panel.state["target"]["style"]["matte"] == "off"

    panel.setChoice("matte", "frame")
    assert panel.state["target"]["style"]["matte"] == "off"
    owner.flush()
    params = next(payload for kind, payload in owner.calls if kind == "update")
    assert params["expected_revision"] == 4
    assert params["patch"]["presentation_overrides"] == {
        "tv": {"matte": "matching", "show_track_title": True, "frame_finish": "walnut", "match_frame": True},
        "frame": {"matte": "matching", "show_track_title": False, "match_frame": True},
    }
    assert panel.state["target"]["style"]["matte"] == "frame"

    panel.toggleTarget("frame")
    owner.flush()
    assert panel.state["selected"] == ["tv"]
    assert owner.document["preferences"]["cadence_overrides"] == {}
    assert "frame" in owner.document["preferences"]["presentation_overrides"]


def test_lost_update_looks_up_original_operation_and_does_not_replay(canvas):
    panel, owner = canvas
    owner.failed_write = True
    panel.toggleTarget("tv")
    owner.flush()
    read, update, operation, refresh = owner.calls
    assert read == refresh == ("read", {})
    assert update[0] == "update"
    assert operation == ("operation", {key: update[1][key] for key in ("binding", "operation_id")})
    assert panel.state["selected"] == ["frame"]


def test_replacement_waits_for_its_exact_rendered_preview_and_only_retries_reads(canvas, monkeypatch):
    panel, owner = canvas
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    owner.document["manual_artwork_refresh"] = True
    target = owner.document["targets"][0]
    target.update(can_request_artwork=True, preview_available=True, artwork_preview_revision="a" * 64)
    panel.select("tv")
    owner.flush()
    assert panel.state["target"]["can_request_artwork"]
    assert panel.previewSource == image

    panel.newArtwork()
    target["artwork_request_pending"] = True
    owner.flush()
    target.update(artwork_request_pending=False, artwork_preview_revision="b" * 64)
    panel.refresh()
    owner.flush()
    first_load = QUrl(panel.previewSource)
    assert first_load.hasFragment() and first_load != image
    assert owner.calls[-1] == ("preview", {"target_id": "tv", "preview_revision": "b" * 64})
    assert panel.state["target"]["artwork_pending"]
    assert not panel.state["target"]["can_request_artwork"]
    panel.reportPreviewRendered(image, True)
    panel.refresh()
    owner.flush()
    assert owner.calls[-1] == ("read", {})
    assert panel.previewSource == first_load

    panel.reportPreviewRendered(first_load, False)
    assert panel.previewSource.isEmpty()
    assert not panel.state["target"]["can_request_artwork"]
    panel.newArtwork()
    panel.refresh()
    owner.flush()
    retry_load = QUrl(panel.previewSource)
    assert retry_load.hasFragment() and retry_load != first_load
    panel.reportPreviewRendered(first_load, True)
    assert panel.state["target"]["artwork_pending"]

    target["artwork_preview_revision"] = "c" * 64
    panel.refresh()
    owner.flush()
    successor_load = panel.previewSource
    panel.reportPreviewRendered(retry_load, True)
    assert not panel.state["target"]["can_request_artwork"]
    panel.reportPreviewRendered(successor_load, True)
    assert panel.state["target"]["can_request_artwork"]
    assert not panel.state["target"]["artwork_pending"]
    assert [kind for kind, _ in owner.calls].count("new_artwork") == 1


def test_canvas_ignores_render_from_a_closed_session(canvas, monkeypatch):
    panel, owner = canvas
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: QUrl("data:image/jpeg;base64,AAAA"))
    owner.document["manual_artwork_refresh"] = True
    target = owner.document["targets"][0]
    target["can_request_artwork"] = True
    panel.select("tv")
    owner.flush()
    assert panel.state["target"]["can_request_artwork"]
    panel.newArtwork()
    target.update(preview_available=True, artwork_preview_revision="a" * 64)
    owner.flush()
    assert panel.state["target"]["artwork_pending"]
    previous = QUrl(panel.previewSource)
    owner._session = {"session_id": "successor"}
    owner.changed.emit()
    panel.reportPreviewRendered(previous, True)
    assert not panel.opened and panel.previewSource.isEmpty()


def test_session_switch_withdraws_snapshot_and_cancels_queued_effect(canvas):
    panel, owner = canvas
    panel.toggleTarget("tv")
    owner._session = {"session_id": "different-session"}
    owner.changed.emit()
    owner.flush()
    assert not panel.opened and not panel.state["loaded"]
    assert owner.calls == [("read", {})]


def test_setup_sends_only_missing_fields_and_requires_core_admin(canvas):
    panel, owner = canvas
    panel.select("frame")
    owner.flush()
    panel.setup("300", "A1", "portrait")
    assert panel.state["notice"] == "geometry_invalid"
    panel.setup("1200", "1600", "portrait")
    owner.flush()
    payload = next(payload for kind, payload in owner.calls if kind == "setup")
    assert payload["screen"] == {"width": 1200, "height": 1600, "orientation": "portrait"}
    owner.document["can_manage_devices"] = False
    panel.refresh()
    owner.flush()
    panel.forget(True)
    assert all(kind != "forget" for kind, _ in owner.calls)


def test_canvas_transport_sends_exact_paired_identity_and_never_follows_a_redirect(monkeypatch):
    records = []
    response = SimpleNamespace(status_code=307, headers={}, close=lambda: None)

    class HTTPSession:
        trust_env = True

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def request(self, method, url, **kwargs):
            assert not self.trust_env
            records.append((method, url, kwargs))
            return response

    monkeypatch.setattr("djconnect_pi.session_transport.requests.Session", HTTPSession)
    transport = SessionTransport(lambda: None)
    monkeypatch.setattr(transport, "binding", lambda: BINDING)
    with pytest.raises(SessionError):
        transport.music_canvas(BINDING, "read", {})
    method, url, options = records[0]
    assert method == "POST"
    assert url == BINDING.ha_url + "/api/djconnect/v1/music_canvas/read"
    assert options["allow_redirects"] is False
    assert options["json"] == {"contract_version": 1, "device_id": BINDING.device_id, "client_type": "raspberry_pi"}
    assert "X-DJConnect-Profile-ID" not in options["headers"]
    assert options["headers"]["Authorization"] == "Bearer test-token"


def test_invalid_snapshot_cannot_expose_other_target_selection():
    document = snapshot()
    document["preferences"]["selected_targets"].append("unknown")
    with pytest.raises(SessionError):
        validate_snapshot(document)
