from concurrent.futures import Future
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
        "per_screen_matte_size": True, "frame_matching_matte": True, "image_generation_available": True,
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
        self._connection_offline = False
        self._owner_epoch = 3
        self._session = {"session_id": "session"}
        self.tasks = []
        self.calls = []
        self.document = snapshot()
        self.failed_write = False
        self.transport = SimpleNamespace(binding=lambda: BINDING, music_canvas=self.call)
        self.backend = SimpleNamespace(
            demoMode=False, _session_executor=SimpleNamespace(submit=self.submit),
        )

    def submit(self, worker):
        future = Future()

        def run():
            if future.set_running_or_notify_cancel():
                future.set_result(worker())

        self.tasks.append(run)
        return future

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


def test_toolbar_observes_canvas_only_for_the_visible_session(canvas):
    panel, owner = canvas
    panel.setToolbarVisible(True)
    assert not panel.activeOnToolbar and not panel.toolbar_poll.isActive()
    panel.refresh()
    owner.flush()
    assert panel.activeOnToolbar

    panel.close()
    assert panel.toolbar_poll.isActive()
    owner.document["preferences"]["enabled"] = False
    owner.flush()
    assert not panel.activeOnToolbar

    owner.document["preferences"]["enabled"] = True
    panel.refresh_toolbar()
    assert len(owner.tasks) == 1
    panel.setToolbarVisible(False)
    count = len(owner.calls)
    owner.flush()
    assert not panel.activeOnToolbar and not panel.toolbar_poll.isActive()
    assert len(owner.calls) == count

    panel.setToolbarVisible(True)
    owner.flush()
    assert panel.activeOnToolbar
    owner._owner_epoch += 1
    owner.changed.emit()
    assert not panel.activeOnToolbar
    owner._connection_offline = True
    owner.changed.emit()
    owner.flush()
    assert not panel.activeOnToolbar and not panel.toolbar_poll.isActive()


@pytest.mark.parametrize(("observed", "presented", "adapter"), [
    ("canvas_switchbot_album_full", "canvas_switchbot_album_full", "switchbot"),
    ("canvas_switchbot_offline", "canvas_switchbot_offline", "switchbot"),
    ("canvas_switchbot_cloud_error", "canvas_switchbot_cloud_error", "switchbot"),
    ("canvas_switchbot_access_denied", "canvas_switchbot_access_denied", "switchbot"),
    ("canvas_switchbot_rate_limited", "canvas_switchbot_rate_limited", "switchbot"),
    ("canvas_switchbot_timeout", "canvas_switchbot_timeout", "switchbot"),
    ("canvas_switchbot_uploading", "canvas_switchbot_uploading", "switchbot"),
    ("canvas_asset_lease_busy", "canvas_asset_lease_busy", "switchbot"),
    ("waiting_screen", "waiting_screen", "switchbot"),
    ("canvas_upload_unknown", "canvas_upload_unknown", "samsung"),
    ("canvas_switchbot_setup_required", "canvas_switchbot_setup_required", "switchbot"),
    ("canvas_context_changed", "canvas_context_changed", "switchbot"),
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
        if presented in {"waiting_screen", "canvas_upload_unknown", "canvas_switchbot_setup_required",
                         "canvas_context_changed"}:
            assert translate(language, key + "_help") != key + "_help"


def test_canvas_projects_missing_screen_geometry_independently_of_screen_status(canvas):
    panel, owner = canvas
    ready, frame = owner.document["targets"]
    frame["screen"] = {**ready["screen"], "orientation": None}
    panel.refresh()
    owner.flush()

    assert [row["needs_geometry"] for row in panel.state["targets"]] == [False, True]

    frame["screen"]["orientation"] = "landscape"
    panel.refresh()
    owner.flush()

    assert panel.state["targets"][1]["status"] == "needs_setup"
    assert not panel.state["targets"][1]["needs_geometry"]


def test_canvas_can_change_pages_during_a_passive_read_without_a_stale_preview(canvas, monkeypatch):
    panel, owner = canvas
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    for index, target in enumerate(owner.document["targets"]):
        target.update(preview_available=True, preview_revision=str(index + 1) * 64)
    assert panel.select("tv")
    owner.tasks.pop(0)()  # The first target's preview is queued.
    panel.refresh()
    assert panel.state["busy"] and panel.state["can_navigate"] and not panel.state["can_edit"]
    assert panel.state["can_edit_geometry"]
    assert panel.select("")
    assert panel.select("frame")
    assert not panel.select("unknown-target")
    assert panel.state["target"]["id"] == "frame" and panel.previewSource.isEmpty()
    panel.setChoice("matte", "frame")
    assert len(owner.tasks) == 2  # Stale preview plus the already pending snapshot.
    owner.flush()
    assert panel.state["target"]["id"] == "frame" and panel.previewSource == image
    assert [(kind, payload) for kind, payload in owner.calls if kind != "read"] == [
        ("preview", {"target_id": "frame"}),
    ]


def test_canvas_navigation_stays_locked_during_change_and_after_scope_loss(canvas):
    panel, owner = canvas
    panel.toggleTarget("tv")
    assert panel.state["busy"] and not panel.state["can_navigate"]
    assert not panel.state["can_edit_geometry"]
    assert not panel.select("frame")
    owner.flush()
    assert panel.state["can_navigate"]
    panel.refresh()
    owner._owner_epoch += 1
    assert not panel.state["can_navigate"]
    assert not panel.state["can_edit_geometry"]
    assert not panel.select("frame")
    owner.changed.emit()
    owner.flush()
    assert not panel.opened and not panel.state["can_navigate"]


@pytest.mark.parametrize("offer", [True, False, None, 1, "true"])
def test_canvas_reserves_preview_only_for_an_explicit_offer_on_the_selected_target(canvas, offer):
    panel, owner = canvas
    owner.document["targets"][0]["preview_available"] = offer
    owner.document["targets"][1]["preview_available"] = False
    assert panel.select("tv")
    owner.tasks.pop(0)()
    assert panel.state["target"]["preview_available"] is (offer is True)
    assert panel.previewSource.isEmpty()
    assert panel.select("frame")
    owner.flush()
    assert not panel.state["target"]["preview_available"]
    assert panel.previewSource.isEmpty()
    assert all(kind != "preview" for kind, _ in owner.calls)


@pytest.mark.parametrize("waiting_for", ["none", "revision", "server_request", "local_request"])
def test_preview_failure_only_preserves_the_previous_image_during_replacement(canvas, monkeypatch, waiting_for):
    panel, owner = canvas
    clock = [100.0]
    monkeypatch.setattr("djconnect_pi.music_canvas.monotonic", lambda: clock[0])
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    owner.document["manual_artwork_refresh"] = True
    target = owner.document["targets"][0]
    target.update(preview_available=True, can_request_artwork=True)
    assert panel.select("tv")
    owner.flush()
    assert panel.previewSource == image

    def fail_preview(binding, action, payload):
        if action == "preview":
            raise SessionError("unavailable")
        return owner.call(binding, action, payload)

    owner.transport.music_canvas = fail_preview
    if waiting_for == "server_request":
        target["artwork_request_pending"] = True
    elif waiting_for == "local_request":
        panel.newArtwork()
        target.update(artwork_request_pending=True, artwork_preview_revision="a" * 64)
        owner.flush()
        target["artwork_request_pending"] = False
    elif waiting_for == "revision":
        target["artwork_preview_revision"] = "a" * 64
    clock[0] += 15
    panel.refresh()
    owner.flush()

    assert panel.state["target"]["preview_available"]
    assert panel.previewSource.isEmpty() is (waiting_for == "none")
    assert panel.state["target"]["can_request_artwork"] is (waiting_for == "none")

    owner.transport.music_canvas = owner.call
    target["artwork_request_pending"] = False
    clock[0] += 15
    panel.refresh()
    owner.flush()
    panel.reportPreviewRendered(panel.previewSource, True)
    assert not panel.previewSource.isEmpty() and panel.state["target"]["can_request_artwork"]
    assert [kind for kind, _ in owner.calls].count("new_artwork") == (waiting_for == "local_request")


def test_idle_canvas_preview_without_a_revision_uses_a_slower_poll(canvas, monkeypatch):
    panel, owner = canvas
    clock = [100.0]
    monkeypatch.setattr("djconnect_pi.music_canvas.monotonic", lambda: clock[0])
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    target = owner.document["targets"][0]
    target["preview_available"] = True
    assert panel.select("tv")
    owner.flush()
    assert panel.previewSource == image

    clock[0] += 6
    panel.refresh()
    owner.flush()
    assert owner.calls[-1] == ("read", {})
    assert panel.previewSource == image

    clock[0] += 9
    panel.refresh()
    owner.flush()
    assert owner.calls[-1] == ("preview", {"target_id": "tv"})

    target["artwork_preview_revision"] = "a" * 64
    panel.refresh()
    owner.flush()
    assert owner.calls[-1] == ("preview", {"target_id": "tv", "preview_revision": "a" * 64})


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
    assert owner.document["preferences"]["presentation_overrides"]["frame"] == {
        "matte": "matching", "show_track_title": False, "match_frame": True, "cadence": "900",
    }
    panel.toggleTarget("frame")
    owner.flush()
    assert panel.state["selected"] == ["tv", "frame"]
    assert panel.state["target"]["style"]["cadence"] == "900"


@pytest.mark.parametrize("supports_per_screen", [True, False])
def test_canvas_deselect_preserves_precedence_without_rewriting_other_screens(canvas, supports_per_screen):
    panel, owner = canvas
    owner.document["per_screen_composition_and_cadence"] = supports_per_screen
    prefs = owner.document["preferences"]
    prefs["cadence_overrides"]["tv"] = "1800"
    prefs["presentation_overrides"]["frame"] = {"matte": "off", "show_track_title": False, "cadence": "3600"}
    original_styles = deepcopy(prefs["presentation_overrides"])
    panel.refresh()
    owner.flush()
    panel.toggleTarget("frame")
    owner.flush()

    update, = [payload for kind, payload in owner.calls if kind == "update"]
    assert update["patch"] == {"enabled": True, "selected_targets": ["tv"], "cadence_overrides": {"tv": "1800"}}
    assert owner.document["preferences"]["presentation_overrides"] == original_styles


def test_canvas_older_snapshot_uses_the_original_deselect_patch(canvas):
    panel, owner = canvas
    owner.document.pop("per_screen_composition_and_cadence")
    owner.document["preferences"].pop("presentation_overrides")
    panel.refresh()
    owner.flush()
    panel.toggleTarget("frame")
    owner.flush()
    update, = [payload for kind, payload in owner.calls if kind == "update"]
    assert update["patch"] == {"enabled": True, "selected_targets": ["tv"], "cadence_overrides": {}}
    assert "presentation_overrides" not in owner.document["preferences"]


def test_canvas_capacity_keeps_selected_screens_editable(canvas):
    panel, owner = canvas
    for index in range(15):
        target = f"screen-{index}"
        owner.document["targets"].append({"id": target, "name": target, "adapter": "samsung",
                                           "state": "ready", "screen": {}})
    selected = owner.document["preferences"]["selected_targets"]
    selected.extend(f"screen-{index}" for index in range(14))
    panel.refresh()
    owner.flush()
    assert panel.state["selection_full"]

    panel.toggleTarget("screen-14")
    assert not any(kind == "update" for kind, _ in owner.calls)
    panel.toggleTarget("screen-0")
    owner.flush()
    assert not panel.state["selection_full"]
    panel.toggleTarget("screen-14")
    owner.flush()
    assert panel.state["selection_full"] and "screen-14" in panel.state["selected"]


def test_canvas_saves_legacy_intervals_atomically_for_all_screens_leaving_the_selection(canvas):
    panel, owner = canvas
    prefs = owner.document["preferences"]
    prefs["enabled"] = False
    prefs["cadence_overrides"]["tv"] = "track"
    owner.document["targets"].append({"id": "third", "name": "Third", "adapter": "samsung",
                                       "state": "ready", "screen": {}})
    panel.refresh()
    owner.flush()
    owner.failed_write = True
    panel.toggleTarget("third")
    owner.flush()

    update, = [payload for kind, payload in owner.calls if kind == "update"]
    receipt, = [payload for kind, payload in owner.calls if kind == "operation"]
    assert receipt["operation_id"] == update["operation_id"]
    assert update["expected_revision"] == 4
    assert update["patch"]["selected_targets"] == ["third"]
    assert update["patch"]["cadence_overrides"] == {}
    assert update["patch"]["presentation_overrides"] == {
        "tv": {"matte": "matching", "show_track_title": True, "frame_finish": "walnut", "match_frame": True, "cadence": "track"},
        "frame": {"matte": "off", "show_track_title": False, "cadence": "900"},
    }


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


def test_canvas_keeps_confirmed_settings_until_the_original_operation_is_read_after_reconnect(canvas):
    panel, owner = canvas
    reads = []

    def transport(binding, action, payload):
        if action == "update":
            owner.failed_write = True
            owner._connection_offline = True
            owner.changed.emit()
            return owner.call(binding, action, payload)
        reads.append((action, deepcopy(payload)))
        if owner._connection_offline:
            raise SessionError("uncertain")
        return owner.call(binding, action, payload)

    owner.transport.music_canvas = transport
    panel.toggleTarget("tv")
    owner.flush()
    assert panel.state["loaded"] and panel.state["offline"] and not panel.state["can_edit"]
    assert panel.state["selected"] == ["tv", "frame"]
    update = next(payload for action, payload in owner.calls if action == "update")
    assert reads == [
        ("operation", {"binding": update["binding"], "operation_id": update["operation_id"]}),
        ("read", {}),
    ]

    owner._connection_offline = False
    owner.changed.emit()
    assert not panel.state["can_edit"]
    owner.flush()
    assert reads[2:] == reads[:2]
    assert panel.state["can_edit"] and panel.state["selected"] == ["frame"]
    assert [action for action, _ in owner.calls].count("update") == 1


@pytest.mark.parametrize("failure", ["conflict", "change_failed"])
@pytest.mark.parametrize("retry_read_fails", [False, True])
def test_canvas_explicit_retry_clears_a_resolved_change_warning_without_replaying(canvas, failure, retry_read_fails):
    panel, owner = canvas
    edits = []
    fail_read = False

    def transport(binding, action, payload):
        if action == "update":
            edits.append(deepcopy(payload))
            if failure == "conflict":
                raise SessionError("conflict")
            return {"success": True, "contract_version": 1, "state": "rejected",
                    "binding": payload["binding"], "operation_id": payload["operation_id"]}
        assert action == "read"
        if fail_read:
            raise SessionError("offline")
        return owner.call(binding, action, payload)

    owner.transport.music_canvas = transport
    panel.toggleTarget("tv")
    owner.flush()
    assert panel.state["notice"] == failure and panel.state["selected"] == ["tv", "frame"]
    panel.refresh()
    owner.flush()
    assert panel.state["notice"] == failure
    fail_read = retry_read_fails
    panel.refresh(True)
    owner.flush()
    if retry_read_fails:
        assert panel.state["notice"] == "read_failed" and not panel.state["can_edit"]
        fail_read = False
        panel.refresh(True)
        owner.flush()
    assert not panel.state["notice"] and panel.state["can_edit"]
    assert panel.state["selected"] == ["tv", "frame"] and len(edits) == 1


def test_canvas_requires_a_fresh_snapshot_after_connection_changes_during_a_read(canvas):
    panel, owner = canvas
    reads = 0

    def transport(binding, action, payload):
        nonlocal reads
        assert action == "read"
        result = owner.call(binding, action, payload)
        reads += 1
        if reads == 1:
            owner._connection_offline = True
            owner.changed.emit()
            owner._connection_offline = False
            owner.changed.emit()
            owner.document["preferences"]["selected_targets"] = ["frame"]
        return result

    owner.transport.music_canvas = transport
    panel.refresh()
    owner.tasks.pop(0)()
    assert panel.state["selected"] == ["tv", "frame"] and not panel.state["can_edit"]
    assert len(owner.tasks) == 1
    owner.flush()
    assert reads == 2 and panel.state["can_edit"] and panel.state["selected"] == ["frame"]


@pytest.mark.parametrize("status", [429, 503, 403, 404])
def test_canvas_withdraws_details_and_grants_when_a_read_fails(canvas, monkeypatch, status):
    panel, owner = canvas
    panel.setToolbarVisible(True)
    panel.refresh()
    owner.flush()
    assert panel.activeOnToolbar
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    owner.document["targets"][1].update(preview_available=True)
    assert panel.select("frame")
    owner.flush()
    assert panel.state["can_manage"] and panel.previewSource == image

    class HTTPSession:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def request(self, method, url, **options):
            assert url.endswith("/music_canvas/read")
            return SimpleNamespace(status_code=status, close=lambda: None)

    monkeypatch.setattr("djconnect_pi.session_transport.requests.Session", HTTPSession)
    transport = SessionTransport(lambda: None)
    monkeypatch.setattr(transport, "binding", lambda: BINDING)
    owner.transport.music_canvas = transport.music_canvas
    panel.refresh()
    owner.flush()

    transient = status in {429, 503}
    assert panel.activeOnToolbar == transient
    assert panel.state["loaded"] == transient
    assert bool(panel.state.get("detail_open")) == transient
    assert panel.state.get("detail_target_id", "") == ("frame" if transient else "")
    assert panel.state["notice"] == ("read_failed" if transient else "unavailable")
    assert not panel.state.get("can_manage") and not panel.state.get("can_edit")
    assert not panel.state.get("target") and panel.previewSource.isEmpty()
    assert not panel.select("tv")
    panel.setup("1200", "1600", "portrait")
    panel.forget(False)
    assert not owner.tasks
    if transient:
        assert [row["id"] for row in panel.state["targets"]] == ["tv", "frame"]
        assert panel.state["selected"] == ["tv", "frame"]

    owner.transport.music_canvas = owner.call
    owner.document["can_manage_devices"] = False
    panel.refresh()
    owner.flush()
    assert panel.activeOnToolbar
    assert not panel.state["notice"] and not panel.state["can_manage"]
    assert panel.state["can_open_screen"] and panel.state["can_edit"]
    assert panel.state["detail_target_id"] == ("frame" if transient else "")
    assert panel.state.get("target", {}).get("id", "") == ("frame" if transient else "")


def test_new_artwork_requires_an_offered_provider_available_screen_without_a_pending_request(canvas):
    panel, owner = canvas
    target = owner.document["targets"][0]
    target.update(can_request_artwork=True, artwork_request_pending=False)
    owner.document["image_generation_available"] = False
    assert panel.select("tv")
    owner.flush()
    assert not panel.state["target"]["artwork_available"]
    panel.newArtwork()

    owner.document["manual_artwork_refresh"] = True
    panel.refresh()
    owner.flush()
    assert panel.state["target"]["artwork_available"] and not panel.state["target"]["can_request_artwork"]
    panel.newArtwork()

    owner.document["image_generation_available"] = True
    target["can_request_artwork"] = False
    panel.refresh()
    owner.flush()
    assert not panel.state["target"]["can_request_artwork"]
    panel.newArtwork()

    target.update(can_request_artwork=True, artwork_request_pending=True)
    panel.refresh()
    owner.flush()
    assert panel.state["target"]["artwork_pending"] and not panel.state["target"]["can_request_artwork"]
    panel.newArtwork()
    assert all(kind == "read" for kind, _ in owner.calls)

    target["artwork_request_pending"] = False
    panel.refresh()
    owner.flush()
    assert panel.state["target"]["can_request_artwork"]
    panel.newArtwork()
    panel.newArtwork()
    assert len(owner.tasks) == 1
    owner.flush()
    assert [kind for kind, _ in owner.calls].count("new_artwork") == 1


@pytest.mark.parametrize("target_id", ["tv", "frame"])
def test_new_artwork_waits_for_the_latest_visible_revision_from_another_client(canvas, monkeypatch, target_id):
    panel, owner = canvas
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    owner.document["manual_artwork_refresh"] = True
    target = next(row for row in owner.document["targets"] if row["id"] == target_id)
    target.update(preview_available=True, can_request_artwork=True, artwork_preview_revision="a" * 64)
    if target_id == "frame":
        target["preview_revision"] = "0" * 64
    assert panel.select(target_id)
    owner.flush()
    initial = QUrl(panel.previewSource)
    assert owner.calls[-1] == ("preview", {"target_id": target_id, "preview_revision": "a" * 64})
    assert panel.state["target"]["artwork_pending"]
    panel.newArtwork()
    assert not owner.tasks
    panel.reportPreviewRendered(initial, True)
    assert panel.state["target"]["can_request_artwork"]

    target["artwork_preview_revision"] = "b" * 64
    panel.refresh()
    owner.flush()
    successor = QUrl(panel.previewSource)
    assert successor != initial
    assert owner.calls[-1] == ("preview", {"target_id": target_id, "preview_revision": "b" * 64})
    panel.reportPreviewRendered(initial, True)
    assert not panel.state["target"]["can_request_artwork"]
    panel.reportPreviewRendered(successor, False)
    assert not panel.state["target"]["can_request_artwork"] and panel.previewSource.isEmpty()
    panel.refresh()
    owner.flush()
    retry = QUrl(panel.previewSource)
    assert retry != successor
    panel.reportPreviewRendered(retry, True)
    assert panel.state["target"]["can_request_artwork"]
    assert all(kind in {"read", "preview"} for kind, _ in owner.calls)


def test_canvas_ignores_a_preview_after_the_screen_returns_to_its_original_revision(canvas, monkeypatch):
    panel, owner = canvas
    before = QUrl("data:image/jpeg;base64,AAAA")
    delayed = QUrl("data:image/jpeg;base64,BBBB")
    images = iter((before, delayed))
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: next(images))
    target = owner.document["targets"][0]
    target.update(preview_available=True, preview_revision="a" * 64)
    assert panel.select("tv")
    owner.flush()
    assert panel.previewSource == before

    target["preview_revision"] = "b" * 64
    panel.refresh()
    owner.tasks.pop(0)()  # Queue the replacement preview without completing it.
    target["preview_revision"] = "a" * 64
    panel.refresh()
    owner.tasks.pop(1)()  # The latest snapshot arrives before the replacement.
    owner.flush()

    assert panel.previewSource == before


def test_replacement_waits_for_its_exact_rendered_preview_and_only_retries_reads(canvas, monkeypatch):
    panel, owner = canvas
    image = QUrl("data:image/jpeg;base64,AAAA")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: image)
    owner.document["manual_artwork_refresh"] = True
    target = owner.document["targets"][0]
    target.update(can_request_artwork=True, preview_available=True, artwork_preview_revision="a" * 64)
    panel.select("tv")
    owner.flush()
    original = QUrl(panel.previewSource)
    panel.reportPreviewRendered(original, True)
    assert panel.state["target"]["can_request_artwork"]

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
    panel.reportPreviewRendered(original, True)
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


def test_canvas_keeps_each_artwork_request_across_navigation_and_reconnect(canvas, monkeypatch):
    panel, owner = canvas
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: QUrl("data:image/jpeg;base64,AAAA"))
    owner.document["manual_artwork_refresh"] = True
    tv, frame = owner.document["targets"]
    tv.update(state="displayed", can_request_artwork=True, preview_available=True, artwork_preview_revision="a" * 64)
    frame["can_request_artwork"] = True
    assert panel.select("tv")
    owner.flush()
    original = QUrl(panel.previewSource)
    panel.reportPreviewRendered(original, True)
    panel.newArtwork()
    owner.flush()

    assert panel.select("")
    owner.flush()
    assert panel.select("frame")
    owner.flush()
    assert panel.state["target"]["can_request_artwork"]
    owner._connection_offline = True
    owner.changed.emit()
    owner._connection_offline = False
    owner.changed.emit()
    owner.flush()
    assert panel.select("tv")
    owner.flush()
    assert panel.state["target"]["artwork_pending"]
    assert panel.previewSource.isEmpty()
    panel.reportPreviewRendered(original, True)
    panel.newArtwork()
    assert [kind for kind, _ in owner.calls].count("new_artwork") == 1

    tv["artwork_preview_revision"] = "b" * 64
    panel.refresh()
    owner.flush()
    assert not panel.state["target"]["can_request_artwork"]
    replacement = QUrl(panel.previewSource)
    assert replacement != original
    panel.reportPreviewRendered(replacement, True)
    assert panel.state["target"]["can_request_artwork"]


@pytest.mark.parametrize("change", ["none", "owner", "session", "canvas_binding"])
def test_closed_canvas_only_keeps_pending_artwork_in_the_same_scope(canvas, monkeypatch, change):
    panel, owner = canvas
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: QUrl("data:image/jpeg;base64,AAAA"))
    owner.document["manual_artwork_refresh"] = True
    target = owner.document["targets"][0]
    target.update(state="displayed", can_request_artwork=True, preview_available=True, artwork_preview_revision="a" * 64)
    assert panel.select("tv")
    owner.flush()
    original = QUrl(panel.previewSource)
    panel.reportPreviewRendered(original, True)
    panel.newArtwork()
    owner.flush()
    panel.close()
    panel.reportPreviewRendered(original, True)
    assert not panel.state["loaded"] and panel.previewSource.isEmpty()
    if change == "owner":
        owner._owner_epoch += 1
        owner.changed.emit()
    elif change == "session":
        owner._session = {"session_id": "successor"}
        owner.changed.emit()
    elif change == "canvas_binding":
        owner.document["binding"] = "b" * 64
    assert panel.open()
    assert not panel.state.get("can_edit")
    owner.flush()
    assert panel.select("tv")
    owner.flush()
    if change == "none":
        assert panel.state["target"]["artwork_pending"] and panel.previewSource.isEmpty()
        panel.newArtwork()
        assert [kind for kind, _ in owner.calls].count("new_artwork") == 1
        target["artwork_preview_revision"] = "c" * 64
        panel.refresh()
        owner.flush()
    else:
        assert not panel.requested_previews
    replacement = QUrl(panel.previewSource)
    assert replacement != original
    panel.reportPreviewRendered(original, True)
    assert not panel.state["target"]["can_request_artwork"]
    panel.reportPreviewRendered(replacement, True)
    assert panel.state["target"]["can_request_artwork"]


@pytest.mark.parametrize("already_sent", [False, True])
def test_closing_canvas_cancels_only_queued_artwork(canvas, monkeypatch, already_sent):
    panel, owner = canvas
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _content: QUrl("data:image/jpeg;base64,AAAA"))
    owner.document["manual_artwork_refresh"] = True
    target = owner.document["targets"][0]
    target.update(state="displayed", can_request_artwork=True, preview_available=True, artwork_preview_revision="a" * 64)
    assert panel.select("tv")
    owner.flush()
    panel.reportPreviewRendered(panel.previewSource, True)

    def transport(binding, action, payload):
        if action == "new_artwork":
            panel.close()
            assert panel.open()
        if action == "operation":
            owner.calls.append((action, deepcopy(payload)))
            raise SessionError("unavailable")
        return owner.call(binding, action, payload)

    owner.transport.music_canvas = transport
    panel.newArtwork()
    if not already_sent:
        panel.close()
        assert panel.open()
    owner.flush()
    assert panel.select("tv")
    owner.flush()
    if not already_sent:
        assert not [kind for kind, _ in owner.calls if kind in {"new_artwork", "operation"}]
        assert not panel.previewSource.isEmpty()
        panel.reportPreviewRendered(panel.previewSource, True)
        assert panel.state["target"]["can_request_artwork"]
    else:
        assert panel.previewSource.isEmpty()
        assert panel.state["target"]["artwork_pending"]
        panel.newArtwork()
        write, lookup = [(kind, payload) for kind, payload in owner.calls if kind in {"new_artwork", "operation"}]
        assert write[0] == "new_artwork"
        assert lookup == ("operation", {key: write[1][key] for key in ("binding", "operation_id")})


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


def test_setup_accepts_null_geometry_fields_but_preserves_known_dimensions(canvas):
    panel, owner = canvas
    target = owner.document["targets"][1]
    target.update(state="ready", screen={"width": 1200, "height": None, "orientation": None})
    panel.refresh()
    owner.flush()
    assert panel.select("frame")
    owner.flush()
    assert panel.state["target"]["needs_setup"]
    assert panel.state["target"]["screen"] == {"width": 1200}

    panel.setup("900", "1600", "portrait")
    owner.flush()
    payload, = [payload for kind, payload in owner.calls if kind == "setup"]
    assert payload["screen"] == {"height": 1600, "orientation": "portrait"}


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


def test_last_confirmed_samsung_preview_tracks_the_read_offer_and_clears_stale_images(canvas, monkeypatch):
    panel, owner = canvas
    target = owner.document["targets"][0]
    target.update(preview_available=True, last_confirmed_preview_revision="a" * 64)
    image = QUrl("data:image/jpeg;base64,ZmFrZQ==")
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _: image)
    assert panel.select("tv")
    owner.flush()
    assert owner.calls[-1] == ("preview", {"target_id": "tv", "last_confirmed_preview_revision": "a" * 64})
    assert panel.previewSource == image and panel.state["target"]["last_confirmed_artwork"]
    panel.refresh()
    owner.flush()
    assert owner.calls[-1][0] == "read"

    target["last_confirmed_preview_revision"] = "b" * 64
    panel.refresh()
    owner.tasks.pop(0)()
    assert panel.previewSource.isEmpty() and not panel.state["target"]["last_confirmed_artwork"]
    old_read = panel.preview_read
    target.pop("last_confirmed_preview_revision")
    target["preview_revision"] = "c" * 64
    panel.refresh()
    # Finish the newer snapshot ahead of the outstanding thumbnail.
    owner.tasks.pop()()
    panel.finish_preview((old_read, panel.scope, image))
    assert panel.previewSource.isEmpty()
    owner.flush()
    assert owner.calls[-1] == ("preview", {"target_id": "tv"})
    assert panel.previewSource == image and not panel.state["target"]["last_confirmed_artwork"]


@pytest.mark.parametrize("change", ["switchbot", "unselected", "unavailable", "live", "requested", "malformed"])
def test_last_confirmed_artwork_requires_an_unambiguous_selected_samsung(change):
    document = snapshot()
    target = document["targets"][0]
    target.update(preview_available=True, last_confirmed_preview_revision="a" * 64)
    if change == "switchbot":
        target["adapter"] = "switchbot"
    elif change == "unselected":
        document["preferences"]["selected_targets"].remove("tv")
    elif change == "unavailable":
        target["preview_available"] = False
    elif change == "live":
        target["preview_revision"] = "b" * 64
    elif change == "requested":
        target["artwork_preview_revision"] = "c" * 64
    else:
        target["last_confirmed_preview_revision"] = "A" * 64
    with pytest.raises(SessionError):
        validate_snapshot(document)


def test_preview_transport_passes_one_revision_selector(monkeypatch):
    transport = SessionTransport(lambda: None)
    sent = []
    monkeypatch.setattr(transport, "_request", lambda *args, **kwargs: sent.append(args[3]))
    payload = {"target_id": "tv", "last_confirmed_preview_revision": "a" * 64}
    transport.music_canvas(BINDING, "preview", payload)
    assert sent == [{"contract_version": 1, **payload}]
    with pytest.raises(SessionError):
        transport.music_canvas(BINDING, "preview", {**payload, "preview_revision": "b" * 64})
    assert len(sent) == 1


def test_return_from_confirmed_artwork_reads_an_unversioned_live_image_immediately(canvas, monkeypatch):
    panel, owner = canvas
    monkeypatch.setattr("djconnect_pi.music_canvas.monotonic", lambda: 10.0)
    monkeypatch.setattr("djconnect_pi.music_canvas.preview_url", lambda _: QUrl("data:image/jpeg;base64,ZmFrZQ=="))
    target = owner.document["targets"][0]
    target["preview_available"] = True
    assert panel.select("tv")
    owner.flush()
    assert not panel.previewSource.isEmpty()
    target["last_confirmed_preview_revision"] = "b" * 64
    panel.refresh()
    owner.flush()
    assert panel.state["target"]["last_confirmed_artwork"]
    target.pop("last_confirmed_preview_revision")
    panel.refresh()
    owner.flush()
    assert owner.calls[-1] == ("preview", {"target_id": "tv"})
    assert not panel.previewSource.isEmpty() and not panel.state["target"]["last_confirmed_artwork"]
    # Repeated observation of this same unversioned image is throttled normally.
    panel.refresh()
    owner.flush()
    assert owner.calls[-1][0] == "read"
