from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Signal
from shiboken6 import delete

from djconnect_pi.music_origin import music_origin
from djconnect_pi.requested_moments import catalogue, confirmed_retention
from djconnect_pi.session_controller import SessionController
from djconnect_pi.session_transport import SessionError


class Backend(QObject):
    demoModeChanged = Signal()
    settingsChanged = Signal()

    def __init__(self):
        super().__init__()
        self.demoMode = False
        self.cfg = SimpleNamespace(paired=True, device_token="fixture-token", ha_url="http://fixture.invalid",
            device_id="fixture-device", explicit_profile_id="profile-a", active_profile_id="profile-a",
            active_profile_type="personal", active_profile_privacy_mode="private", private_session=False, language="nl")
        self.jobs = []
        self._executor = SimpleNamespace(submit=self.jobs.append)
        self._session_executor = self._executor
        self._question_executor = self._executor


@pytest.fixture
def controller():
    _app = QCoreApplication.instance() or QCoreApplication([])
    backend = Backend()
    owner = SessionController(backend)
    owner._deadline_timer.stop()
    owner.transport.private_scope_owner = Mock(return_value=None)
    owner.transport.active = Mock(return_value={"success": True, "session": None})
    owner.transport.capabilities = Mock(return_value={"success": True,
        "capabilities": {"session_conversation_history": True}, "contract_versions": {"session_history_entries": 2}})
    yield owner, backend
    owner.shutdownImages()
    delete(owner)
    delete(backend)


def test_runtime_header_matches_full_state_and_withdraws_old_owner(controller):
    owner, backend = controller
    owner._bootstrap_binding = owner.transport.binding()
    owner._bootstrap_owner = "profile-a"
    owner._bootstrap_private = True
    owner._owner_epoch = 3
    owner._session = {"session_id": "session-a", "runtime_state": "active", "selected_mood": "chill"}

    header = owner.runtimeHeader
    assert header["session_id"] == "session-a" and header["mood"] == "chill"
    assert header["owner_epoch"] == 3
    assert header == {key: owner.state[key] for key in header}

    backend.cfg.active_profile_id = "profile-b"
    header = owner.runtimeHeader
    assert not header["session_id"] and not header["mood"] and not header["owner_epoch"]
    assert not header["forecast_supported"]
    assert header == {key: owner.state[key] for key in header}


def test_retained_impression_targets_are_scoped_to_the_visible_entry_and_audience(controller):
    owner, _ = controller
    owner._caps = {
        "capabilities": {"session_conversation_history": True},
        "contract_versions": {"session_history_entries": 2},
        "session_artwork": {"owner_only": True, "explicit_prepare": True, "image_requires_device_auth": True,
                            "live_impression": {"schema_version": 1, "contract_version": 3}},
    }
    entry = {"session_id": "session-a", "entry_id": "entry-a", "archive_basis": "public_live_impression_v1",
             "live_impression_display": {"lead": "A story"}, "retained_until": "2099-01-01T00:00:00Z",
             "historical_view_only": True, "current_display_allowed": False,
             "live_impression": {"photos": [{"photo_id": "photo-a", "revision": "a" * 64,
                 "license_url": "https://fixture.invalid/license", "source_url": "https://fixture.invalid/source",
                 "credit": "Photo credit", "alt_text": {"nl": "Foto"}, "width": 1024, "height": 768}]}}
    owner._view_active = True
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    owner._timeline = {"session": {"session_id": "session-a", "read_only": False}, "entries": [entry]}
    worker = owner._saved_impression_images
    binding = owner.transport.binding()
    owner.setSavedImpressionView("flow")
    assert worker.reference("session-a", "entry-a", binding) is None
    owner._retained_flow = [entry]
    flow = worker.reference("session-a", "entry-a", binding)
    assert flow["audience"] == "active_flow" and flow["view"] == "flow"

    owner.setSavedImpressionView("timeline")
    owner._view_active = False
    current = worker.reference("session-a", "entry-a", binding)
    assert current["audience"] == "active_flow" and current["view"] == "timeline"
    owner._session = {}
    assert worker.reference("session-a", "entry-a", binding) is None
    owner._timeline["session"].update(read_only=True, lifecycle_status="ENDED")
    assert worker.reference("session-a", "entry-a", binding)["audience"] == "historical"
    original = entry["live_impression"]["photos"][0]
    entry["live_impression"]["photos"].append({**original, "photo_id": "photo-b"})
    assert worker.reference("session-a", "entry-a", binding, "photo-b")["photo"]["photo_id"] == "photo-b"
    assert worker.reference("session-a", "entry-a", binding, "foreign-photo") is None
    entry["state"] = "source_withdrawn"
    assert worker.reference("session-a", "entry-a", binding) is None
    assert worker.reference("session-a", "entry-a", binding, "photo-b") is None


@pytest.mark.parametrize(("retention", "history", "entry", "receipt", "expected"), [
    ("retained", "content_retained", "entry-a", "entry-a", "retained"),
    ("not_retained", "receipt_only", "receipt-a", "receipt-a", "not_retained"),
    ("not_retained", "not_retained", None, None, "not_retained"),
    ("not_retained", "not_retained", "entry-a", None, ""),
    ("retained", "content_retained", "entry-a", "entry-b", ""),
    ("retained", "content_retained", None, None, ""),
    ("retained", "content_retained", " entry-a ", " entry-a ", ""),
    ("retained", "content_retained", "entrée" * 100, "entrée" * 100, ""),
    ("retained", "receipt_only", "entry-a", "entry-a", ""),
    (None, None, "entry-a", "entry-a", ""),
])
def test_requested_moment_retention_requires_matching_confirmation(retention, history, entry, receipt, expected):
    assert confirmed_retention({"retention": retention, "history_state": history, "entry_id": entry}, receipt) == expected


def test_only_the_original_requested_result_is_hidden_in_flow_until_dismissal(controller, monkeypatch):
    from time import monotonic

    owner, _ = controller
    sid, mid, eid = "session-a", "moment-a", "entry-a"
    control = owner.requestedMoments
    owner._session = {"session_id": sid, "runtime_state": "active"}
    scope = (owner.transport.binding(), sid, 1)
    monkeypatch.setattr(control, "_current_scope", lambda: scope)
    owner.refresh = Mock()
    control._scope = scope
    control._operation = "operation-a"
    control._selection = {"type_id": "recording_story", "moment_type": "track", "subject_ref": "original-track"}
    provenance = {"contract_version": 1, "operation_id": "operation-a", "type_id": "recording_story",
                  "subject_ref": "original-track"}
    moment = {"session_id": sid, "moment_id": mid, "type": "track", "content": "Original story",
              "user_requested": provenance}
    retained = {"session_id": sid, "entry_id": eid, "moment_id": mid, "kind": "dj_moment", "user_requested": provenance}
    other = {**retained, "session_id": "other-session"}
    owner._retained_flow = [retained, other]
    owner._timeline = {"entries": [retained]}
    response = {"success": True, "contract_version": 1, "session_id": sid, "operation_id": "operation-a",
                "type_id": "recording_story", "state": "accepted", "moment_id": mid, "entry_id": eid,
                "result": {"moment": moment, "entry_id": eid, "retention": "retained", "history_state": "content_retained",
                           "presentation_admission": {
                    "contract_version": 1, "moment_id": mid, "owner_only": True, "display_allowed": True,
                    "expires_at": "2099-01-01T00:00:00Z", "requires_spotify_attribution": False,
                }}}
    control._apply_request(sid, "request", response)
    assert control.presentation["card"]["retention"] == "retained"
    assert [item["contribution"] for item in owner.flowRows] == [other]
    assert owner.screenState["timeline"]["entries"] == [retained]
    control.close()
    assert retained in [item["contribution"] for item in owner.flowRows]

    # A different receipt alias cannot hide an unrelated retained entry.
    control._scope = scope
    control._operation = "operation-a"
    control._selection = {"type_id": "recording_story", "moment_type": "track", "subject_ref": "original-track"}
    control._apply_request(sid, "request", {**response, "entry_id": "other-entry"})
    assert "retention" not in control.presentation["card"]
    assert retained in [item["contribution"] for item in owner.flowRows]
    control.close()

    for different_provenance in (
        None,
        {**provenance, "operation_id": "another-operation"},
        {**provenance, "type_id": "album_story"},
        {**provenance, "subject_ref": "another-track"},
    ):
        control._scope = scope
        control._operation = "operation-a"
        control._selection = {"type_id": "recording_story", "moment_type": "track", "subject_ref": "original-track"}
        control._deadline = monotonic() + 300
        invalid = {**response, "message": "Content for another request", "result": {
            **response["result"], "moment": {**moment, "user_requested": different_provenance},
        }}
        control._apply_request(sid, "request", invalid)
        assert control.presentation["state"] == "pending"
        assert control.presentation["can_check_status"] and not control.presentation["can_reload_choices"]
        assert not control.presentation["card"] and not control.presentation["message"]
        assert not control.flow_reference(sid) and not control.photo
        assert retained in [item["contribution"] for item in owner.flowRows]
        control._apply_request(sid, "status", response)
        assert control.presentation["card"]["moment_id"] == mid
        control.close()


@pytest.mark.parametrize("authority_denied", [False, True])
def test_accepted_moment_watches_only_the_original_operation_until_withdrawn(controller, monkeypatch, authority_denied):
    owner, backend = controller
    control = owner.requestedMoments
    sid, mid, eid, operation = "session-a", "moment-a", "entry-a", "operation-a"
    scope = (owner.transport.binding(), sid, 1)
    elapsed = 0.0
    monkeypatch.setattr(control, "_current_scope", lambda: scope)
    monkeypatch.setattr("djconnect_pi.requested_moments.monotonic", lambda: elapsed)
    owner.refresh = Mock()
    owner.transport.moments_action = Mock()
    control._scope = scope
    control._operation = operation
    control._selection = {"type_id": "recording_story", "moment_type": "track", "subject_ref": "original-track"}
    receipt = {"success": True, "contract_version": 1, "session_id": sid, "operation_id": operation,
               "type_id": "recording_story", "moment_id": mid, "entry_id": eid}
    accepted = {**receipt, "state": "accepted", "result": {
        "moment": {"session_id": sid, "moment_id": mid, "type": "track", "content": "Original story",
                   "user_requested": {"contract_version": 1, "operation_id": operation,
                                      "type_id": "recording_story", "subject_ref": "original-track"}},
        "entry_id": eid, "presentation_admission": {"contract_version": 1, "moment_id": mid,
            "owner_only": True, "display_allowed": True, "expires_at": "2099-01-01T00:00:00Z",
            "requires_spotify_attribution": False},
    }}
    withdrawn = {**receipt, "state": "accepted_result_unavailable", "result": None}
    owner.transport.moments_read = Mock(side_effect=[
        SessionError("offline"), {**withdrawn, "entry_id": "other-entry"}, accepted,
        SessionError("denied") if authority_denied else withdrawn,
    ])
    control._apply_request(sid, "request", accepted)
    assert not backend.jobs
    original_deadline = control._deadline
    for moment in (2, 4, 6):
        elapsed = moment
        control._tick()
        control._tick()
        assert len(backend.jobs) == 1
        backend.jobs.pop(0)()
        QCoreApplication.processEvents()
        assert control.presentation["card"]["moment_id"] == mid
        assert control._deadline == original_deadline
    elapsed = 8
    control._tick()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert not control.presentation and not control.photo
    assert [call.args for call in owner.transport.moments_read.call_args_list] == [(scope[0], sid, operation)] * 4
    owner.transport.moments_action.assert_not_called()


def test_original_moment_can_be_accepted_while_cancellation_is_pending(controller, monkeypatch):
    owner, _ = controller
    control = owner.requestedMoments
    sid, mid, eid, operation = "session-a", "moment-a", "entry-a", "operation-a"
    scope = (owner.transport.binding(), sid, 1)
    monkeypatch.setattr(control, "_current_scope", lambda: scope)
    monkeypatch.setattr("djconnect_pi.requested_moments.monotonic", lambda: 10.0)
    owner.refresh = Mock()
    control._scope = scope
    control._operation = operation
    control._selection = {"type_id": "recording_story", "moment_type": "track", "subject_ref": "original-track"}
    control._state = "cancelling"
    control._deadline = 300.0
    receipt = {"success": True, "contract_version": 1, "session_id": sid, "operation_id": operation,
               "type_id": "recording_story", "moment_id": mid, "entry_id": eid}
    moment = {"session_id": sid, "moment_id": mid, "type": "track", "content": "Original story"}
    grant = {"contract_version": 1, "moment_id": mid, "owner_only": True, "display_allowed": True,
             "expires_at": "2099-01-01T00:00:00Z", "requires_spotify_attribution": False}
    accepted = {**receipt, "state": "accepted",
                "result": {"moment": moment, "entry_id": eid, "presentation_admission": grant}}
    generation = control._generation
    control._apply(scope, generation, "request", accepted)
    assert control.presentation["state"] == "cancelling"
    assert not control.presentation["card"]
    moment["user_requested"] = {"contract_version": 1, "operation_id": operation,
                                "type_id": "recording_story", "subject_ref": "original-track"}
    control._apply(scope, generation, "request", accepted)
    assert control.presentation["card"]["moment_id"] == mid
    deadline = control._deadline
    control._apply(scope, generation, "cancel", SessionError("uncertain"))
    withdrawn = {**receipt, "state": "accepted_result_unavailable", "result": None}
    control._apply(scope, generation, "cancel", {**withdrawn, "operation_id": "other-operation"})
    assert control.presentation["card"]["moment_id"] == mid
    assert control._deadline == deadline
    control._apply(scope, generation, "cancel", withdrawn)
    assert not control.presentation and not control.photo
    assert not control._timer.isActive()
    owner.refresh.assert_called_once()


@pytest.mark.parametrize("context, expected", [
    (None, {}),
    ({"subject_ref": "current"}, {}),
    ({"subject_ref": "current", "track_title": "Track", "album": "Album", "artist": " "},
     {"album": "Album", "track_title": "Track"}),
    ({"subject_ref": "other", "track_title": "Verouderd"}, None),
    ({"track_title": "Geen referentie"}, None),
    ({"subject_ref": ["current"]}, None),
    ("ongeldige context", None),
])
def test_requested_moment_context_must_identify_the_same_subject_as_the_entire_catalogue(context, expected):
    row = {"type_id": "recording_story", "moment_type": "track", "order": 0,
           "available": True, "label": {"nl": "Opnameverhaal"}, "subject": {"subject_ref": "current"}}
    hidden = {**row, "type_id": "album_story", "order": 1, "available": False,
              "reason": "subject_evidence_unavailable"}
    data = {"success": True, "contract_version": 1, "session_id": "session-a", "types": [row, hidden]}
    if context is None:
        data["types"] = [row, {**hidden, "subject": {"subject_ref": "other"}}]
    else:
        data["subject_context"] = context
    if expected is None:
        with pytest.raises(SessionError, match="invalid"):
            catalogue(data, "session-a", "nl")
    else:
        choices, subject = catalogue(data, "session-a", "nl")
        assert subject == expected and not choices["album_story"]["visible"]

    if expected:
        hidden["subject"] = {"subject_ref": "other"}
        with pytest.raises(SessionError, match="invalid"):
            catalogue(data, "session-a", "nl")


@pytest.mark.parametrize(("reason_labels", "expected"), [
    ({"nl": "Geen nieuws beschikbaar"}, "Geen nieuws beschikbaar"),
    ({"en": "No news available"}, "Niet beschikbaar voor dit nummer"),
    (None, "Niet beschikbaar voor dit nummer"),
])
def test_requested_moment_keeps_the_available_reason_text(reason_labels, expected):
    row = {"type_id": "dj_bulletin", "moment_type": "bulletin", "order": 0, "available": False,
           "label": {"nl": "DJ Bulletin"}, "subject": {"subject_ref": "current"},
           "reason": "temporary_unavailable", "reason_labels": reason_labels,
           "reason_text": "Niet beschikbaar voor dit nummer"}
    data = {"success": True, "contract_version": 1, "session_id": "session-a", "types": [row]}
    choices, _ = catalogue(data, "session-a", "nl")
    assert choices["dj_bulletin"]["visible"] and not choices["dj_bulletin"]["available"]
    assert choices["dj_bulletin"]["reason"] == expected


@pytest.mark.parametrize(("profile", "offer"), [
    ("household", "legacy"),
    ("personal", "match"),
    ("personal", "mismatch"),
    ("personal", "duplicate"),
    ("personal", "malformed"),
])
def test_requested_moments_checks_the_offered_types_before_sending_one_original_choice(controller, profile, offer):
    owner, backend = controller
    if profile == "household":
        backend.cfg.active_profile_type = "household"
        backend.cfg.active_profile_privacy_mode = "shared"
        owner.transport.private_scope_owner.return_value = "profile-a"
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    capability = {"available": True, "contract_version": 1, "owner_only": True,
                  "client_types": ["ios", "raspberry_pi"]}
    owner._caps = {"ask_dj_moments": capability}
    owner.transport.moments_context = Mock(return_value={
        "success": True, "ask_dj_moments": capability, "operation_epoch": "fixture-epoch",
        "read_operations": ["ask_dj/moments", "ask_dj/moments/status"],
        "http_operations": ["ask_dj/moments/request", "ask_dj/moments/cancel"]})
    row = {"type_id": "recording_story", "moment_type": "track", "order": 0,
           "available": True, "label": {"nl": "Opnameverhaal"},
           "subject": {"subject_ref": "original-recording", "title": "Een opname", "subtitle": "Artiest"},
           "pending_text": "Even zoeken."}
    disabled = {**row, "type_id": "album_story", "order": 1, "available": False,
                "subject": {"subject_ref": "other-subject", "title": "Het album", "subtitle": 42},
                "reason_labels": {"nl": "Geen gegevens."}}
    hidden = [
        {**disabled, "type_id": reason, "order": index, "reason": reason}
        for index, reason in enumerate(
            ("subject_evidence_unavailable", "capability_unavailable", "producer_unavailable"), start=2
        )
    ]
    offered = [choice["type_id"] for choice in reversed([row, disabled, *hidden])]
    if offer in {"mismatch", "duplicate", "malformed"}:
        offered[0] = {"mismatch": "unknown-type", "duplicate": offered[-1], "malformed": {}}[offer]
    if offer != "legacy":
        capability["type_ids"] = offered
    owner.transport.moments_read = Mock(return_value={
        "success": True, "contract_version": 1, "session_id": "session-a", "types": [row, disabled, *hidden]})
    owner.transport.moments_action = Mock(side_effect=SessionError("uncertain"))
    control = owner.requestedMoments
    assert control.open()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    if offer not in {"legacy", "match"}:
        assert control.presentation["state"] == "unavailable"
        assert control.presentation["choices"] == []
        control.choose("recording_story")
        assert not backend.jobs
        owner.transport.moments_action.assert_not_called()
        return
    assert owner.transport.private_scope_owner.call_count == (profile == "household")
    choices = control.presentation["choices"]
    assert [(choice["subject_title"], choice["subject_subtitle"]) for choice in choices] == [
        ("Een opname", "Artiest"), ("Het album", ""),
    ]
    assert choices[1]["reason"] == "Geen gegevens."
    assert all("subject_ref" not in choice for choice in choices)
    control.choose("subject_evidence_unavailable")
    control.choose("album_story")
    assert not backend.jobs
    owner._connection_offline = True
    owner.changed.emit()
    control.choose("recording_story")
    assert not backend.jobs and control.presentation["state"] == "choices"
    owner._connection_offline = False
    owner.changed.emit()
    control.choose("recording_story")
    owner._connection_offline = True
    owner.changed.emit()
    owner._connection_offline = False
    owner.changed.emit()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["state"] == "choices"
    assert not control._timer.isActive()
    owner.transport.moments_action.assert_not_called()
    owner.transport.moments_action.side_effect = SessionError("choice_expired")
    control.choose("recording_story")
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["state"] == "choice_expired"
    assert not control.presentation["outcome_unknown"] and not control._timer.isActive()
    control.checkStatus()
    control.choose("recording_story")
    assert not backend.jobs
    control.reloadChoices()
    assert control.presentation["state"] == "loading"
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["state"] == "choices"
    owner.transport.moments_action.assert_called_once()
    owner.transport.moments_action.reset_mock()
    owner.transport.moments_action.side_effect = SessionError("uncertain")
    control.choose("recording_story")
    control.choose("recording_story")
    assert len(backend.jobs) == 1 and control.presentation["state"] == "pending"
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    submit = owner.transport.moments_action.call_args
    assert submit.args[1:3] == ("session-a", "fixture-epoch")
    assert submit.kwargs["selection"]["subject_ref"] == "original-recording"
    assert submit.kwargs["selection"]["type_id"] == "recording_story"
    assert control.presentation["outcome_unknown"]
    assert not control.presentation["can_reload_choices"]
    control.reloadChoices()
    assert not backend.jobs
    status_deadline = control._deadline
    owner.transport.moments_read.side_effect = SessionError("offline")
    control._tick()  # The first uncertain request is checked automatically.
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["outcome_unknown"] and control._deadline == status_deadline
    assert control._timer.isActive() and control._timer.interval() > 2000
    control._tick()
    assert not backend.jobs
    owner.transport.moments_read.side_effect = None
    owner.transport.moments_read.return_value = {
        "success": True, "contract_version": 1, "state": "pending", "session_id": "session-a",
        "operation_id": submit.args[3], "type_id": "recording_story", "pending_text": "De DJ werkt eraan.",
    }
    control.checkStatus()
    control.checkStatus()
    control._tick()
    assert len(backend.jobs) == 1 and control.presentation["checking_status"]
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert owner.transport.moments_read.call_args.args[1:] == ("session-a", submit.args[3])
    assert not control.presentation["outcome_unknown"] and control.presentation["message"] == "De DJ werkt eraan."
    assert control._timer.interval() == 2000
    owner.transport.moments_action.assert_called_once()
    deadline = control._deadline
    reads = owner.transport.moments_read.call_count
    control._tick()
    owner._connection_offline = True
    owner.changed.emit()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert owner.transport.moments_read.call_count == reads
    assert not control.presentation["checking_status"] and control._deadline == deadline
    owner._connection_offline = False
    owner.changed.emit()
    control.cancel()
    owner._connection_offline = True
    owner.changed.emit()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["state"] == "pending" and control._deadline == deadline
    control.cancel()
    assert not backend.jobs
    owner.transport.moments_action.assert_called_once()
    control._tick()
    assert not backend.jobs and control.presentation["can_check_status"]
    control.checkStatus()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert owner.transport.moments_read.call_args.args[1:] == ("session-a", submit.args[3])
    owner._connection_offline = False
    owner.changed.emit()
    assert control._timer.interval() == 2000
    control.cancel()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert owner.transport.moments_action.call_args.kwargs["cancel_id"] == submit.args[3]
    assert control.presentation["state"] == "pending"
    control._tick()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert owner.transport.moments_read.call_args.args[1:] == ("session-a", submit.args[3])
    assert owner.transport.moments_action.call_count == 2
    owner.transport.moments_action.side_effect = None
    owner.transport.moments_action.return_value = {
        "success": True, "contract_version": 1, "session_id": "session-a", "operation_id": submit.args[3],
        "state": "accepted", "type_id": "recording_story", "moment_id": "moment-a",
        "result": {
            "moment": {"moment_id": "moment-a", "session_id": "session-a", "type": "track", "content": "Het opnameverhaal.",
                       "user_requested": {"contract_version": 1, "operation_id": submit.args[3],
                                          "type_id": "recording_story", "subject_ref": "original-recording"}},
            "presentation_admission": {"contract_version": 1, "moment_id": "moment-a", "owner_only": True,
                                       "display_allowed": True, "expires_at": "2099-01-01T00:00:00Z",
                                       "requires_spotify_attribution": False},
        },
    }
    control.cancel()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["card"]["moment_id"] == "moment-a"
    owner.setViewActive(False)
    assert not control.available and not control.presentation


@pytest.mark.parametrize("terminal", [
    "temporarily_unavailable", "not_found", "denied", "authority_lost", "withdrawn", "unverified_withdrawal",
])
def test_requested_moment_can_load_new_choices_after_only_a_confirmed_terminal_result(controller, terminal):
    owner, backend = controller
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    capability = {"available": True, "contract_version": 1, "owner_only": True, "client_types": ["raspberry_pi"]}
    owner._caps = {"ask_dj_moments": capability}
    owner.transport.moments_context = Mock(return_value={
        "success": True, "ask_dj_moments": capability, "operation_epoch": "fixture-epoch",
        "read_operations": ["ask_dj/moments", "ask_dj/moments/status"],
        "http_operations": ["ask_dj/moments/request", "ask_dj/moments/cancel"],
    })
    owner.transport.moments_read = Mock(return_value={
        "success": True, "contract_version": 1, "session_id": "session-a",
        "types": [{"type_id": "recording_story", "moment_type": "track", "order": 0,
                   "available": True, "label": {"nl": "Opnameverhaal"}, "subject": {"subject_ref": "current"}}],
    })

    def request(_binding, session, _epoch, operation, *, selection):
        if terminal == "authority_lost":
            raise SessionError("denied")
        state = "accepted_result_unavailable" if terminal in {"withdrawn", "unverified_withdrawal"} else terminal
        return {"success": terminal == "withdrawn", "contract_version": 1,
                "session_id": session, "operation_id": operation,
                "type_id": selection["type_id"], "state": state, "result": None}

    owner.transport.moments_action = Mock(side_effect=request)
    owner.refresh = Mock()
    control = owner.requestedMoments
    assert control.open()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    scope, generation = control._scope, control._generation
    control.choose("recording_story")
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    if terminal in {"authority_lost", "withdrawn"}:
        assert not control.presentation
        control.reloadChoices()
        assert not backend.jobs
        assert owner.refresh.call_count == (terminal == "withdrawn")
        return
    if terminal == "unverified_withdrawal":
        assert control.presentation["state"] == "pending"
        assert control.presentation["can_check_status"] and not control.presentation["can_reload_choices"]
        owner.refresh.assert_not_called()
        return

    operation = owner.transport.moments_action.call_args.args[3]
    assert control.presentation["state"] == terminal and control.presentation["can_reload_choices"]
    owner._connection_offline = True
    control.reloadChoices()
    assert not backend.jobs
    owner._connection_offline = False
    control.reloadChoices()
    control.reloadChoices()
    assert len(backend.jobs) == 1 and control.presentation["state"] == "loading"
    assert not control.presentation["choices"]
    control._apply(scope, generation, "status", SessionError("denied"))
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["state"] == "choices"
    owner.transport.moments_action.assert_called_once()
    control.choose("recording_story")
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert owner.transport.moments_action.call_count == 2
    assert owner.transport.moments_action.call_args.args[3] != operation


@pytest.mark.parametrize("direction", ["current_to_related", "related_to_current"])
def test_music_origin_discovery_sends_only_an_active_pinned_information_request(controller, monkeypatch, direction):
    owner, _ = controller
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    owner._retained_flow = [{
        "entry_id": "entry-a", "session_id": "session-a", "retained_until": "2099-01-01T00:00:00Z",
        "music_origin_display": music_origin({
            "schema_version": 1,
            "subject": {"title": "Current song", "artist": "Current artist"},
            "relation": {"kind": "cover", "direction": direction, "uncertainty": "likely",
                         "target": {"kind": "recording", "title": "Original song", "artist": "Original artist"}},
        }),
    }]
    launch = Mock()
    monkeypatch.setattr(owner, "_launch", launch)
    monkeypatch.setattr(owner, "_composer_supported", lambda: True)
    assert not owner.discoverMusicOrigin("other-session", "entry-a", "flow")
    assert not owner.discoverMusicOrigin("session-a", "entry-a", "timeline")
    launch.assert_not_called()
    # Launch is mocked, so the real question-running flag remains false.
    assert not owner.discoverMusicOrigin("session-a", "entry-a", "flow")
    action, request = launch.call_args.args
    assert action == "question"
    assert request["text"] == "Vertel me over de originele opname"
    assert request["selected"] == {"kind": "selected_entry", "session_id": "session-a", "entry_id": "entry-a"}
    assert request["preserve_selection"] is True and request["selection_source"] == "flow"
    launch.reset_mock()
    archived = {**owner._retained_flow[0], "session_id": "saved-session", "entry_id": "saved-entry",
                "kind": "dj_moment", "text": "A retained Music Origin story"}
    owner._timeline = {"session": {"session_id": "saved-session"}, "entries": [archived]}
    owner.discoverMusicOrigin("saved-session", "saved-entry", "timeline")
    action, request = launch.call_args.args
    assert action == "question" and request["session_id"] == "session-a"
    assert request["selected"] == {"kind": "selected_entry", "session_id": "saved-session", "entry_id": "saved-entry"}
    assert request["selection_source"] == "timeline"
    launch.reset_mock()
    archived["state"] = "source_withdrawn"
    assert not owner.discoverMusicOrigin("saved-session", "saved-entry", "timeline")
    owner._retained_flow[0]["state"] = "source_withdrawn"
    assert not owner.discoverMusicOrigin("session-a", "entry-a", "flow")
    launch.assert_not_called()


def test_requested_music_origin_discovery_uses_the_admitted_card_reference(controller, monkeypatch):
    owner, _ = controller
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    launch = Mock()
    monkeypatch.setattr(owner, "_launch", launch)
    monkeypatch.setattr(owner, "_composer_supported", lambda: True)
    card = owner.requestedMoments
    card._scope = ("fixture-binding", "session-a", 1)
    monkeypatch.setattr(card, "_current_scope", lambda: card._scope)
    card._state = "accepted"
    card._deadline = card._card_expires_at = float("inf")
    card._flow_reference = ("session-a", "entry-a", {"fixture": "original-request"})
    card._card = {"moment_id": "moment-a", "music_origin_display": {"can_discover_original": False}}
    selected = {"kind": "selected_moment", "session_id": "session-a", "moment_id": "moment-a"}
    reference = {"selected": selected, "signature": "moment-a-fingerprint"}
    resolve = Mock(return_value=reference)
    monkeypatch.setattr("djconnect_pi.requested_moments.moment_reference", resolve)

    assert not owner.discoverMusicOrigin("session-a", "moment-a", "requested")
    card._card["music_origin_display"]["can_discover_original"] = True
    assert not owner.discoverMusicOrigin("session-a", "other-moment", "requested")
    launch.assert_not_called()
    resolve.assert_not_called()

    owner.discoverMusicOrigin("session-a", "moment-a", "requested")
    action, request = launch.call_args.args
    assert action == "question"
    assert request["text"] == "Vertel me over de originele opname"
    assert request["selected"] == selected and request["live_reference"] == reference
    card._card_expires_at = 0
    assert not owner.discoverMusicOrigin("session-a", "moment-a", "requested")
    launch.assert_called_once()


def test_requested_impression_switches_only_between_current_prepared_photos(controller, monkeypatch):
    owner, _ = controller
    card = owner.requestedMoments
    binding = owner.transport.binding()
    card._scope = (binding, "session-a", 1)
    monkeypatch.setattr(card, "_current_scope", lambda: card._scope)
    card._state = "accepted"
    card._deadline = card._card_expires_at = float("inf")
    card._card = {"moment_id": "moment-a"}
    first = {"photo_id": "first", "deadline": float("inf")}
    second = {"photo_id": "second", "deadline": float("inf")}
    card._photo_leases = (first, second)
    show = Mock()
    monkeypatch.setattr(card._photos, "show", show)
    generation = card._generation

    assert card.presentation["photo_ids"] == ["first", "second"]
    card.selectPhoto("moment-a", generation - 1, "second")
    card.selectPhoto("another-moment", generation, "second")
    card.selectPhoto("moment-a", generation, "foreign-photo")
    show.assert_not_called()
    card.selectPhoto("moment-a", generation, "second")
    show.assert_called_once_with(binding, second, retry=True)
    second["deadline"] = 0
    assert card.presentation["photo_ids"] == ["first"]
    card.selectPhoto("moment-a", generation, "second")
    show.assert_called_once()
    card._photos.desired = second
    card._expire_photos()
    assert card._photo_leases == (first,)
    show.assert_called_with(binding, first)


def test_flow_impression_retains_the_selected_photo_only_while_admitted(controller, monkeypatch):
    owner, _ = controller
    images = owner._flow_impression_images
    owner._clock.now = Mock(return_value=100)
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    first = {"session_id": "session-a", "moment_id": "moment-a", "photo_id": "first", "deadline": 130}
    second = {**first, "photo_id": "second", "deadline": 120}
    options = Mock(return_value=(first, second))
    monkeypatch.setattr("djconnect_pi.session_live_impression_photo.flow_photo_leases", options)
    monkeypatch.setattr("djconnect_pi.session_live_impression_photo.private_scope_allowed", lambda _owner: True)
    monkeypatch.setattr(images, "_start", Mock())
    images.set_visible(True)
    assert owner.flowImpressionPhoto["photo_ids"] == ["first", "second"]
    owner.selectFlowImpressionPhoto("other-session", "moment-a", "second")
    owner.selectFlowImpressionPhoto("session-a", "other-moment", "second")
    assert owner.flowImpressionPhoto["photo_id"] == "first"
    owner.selectFlowImpressionPhoto("session-a", "moment-a", "second")
    images.sync()
    assert owner.flowImpressionPhoto["photo_id"] == "second"
    assert owner.flowImpressionPhoto["status"] == "loading"
    images.attempted = True
    images._finish((images.generation, None))
    assert owner.flowImpressionPhoto["status"] == "unavailable"
    owner.selectFlowImpressionPhoto("session-a", "moment-a", "second")
    assert owner.flowImpressionPhoto["status"] == "loading"

    owner._clock.now.return_value = 120
    options.return_value = (first,)
    images._deadline_tick()
    assert owner.flowImpressionPhoto["photo_id"] == "first"
    assert owner.flowImpressionPhoto["photo_ids"] == ["first"]
    images.set_visible(False)
    assert owner.flowImpressionPhoto == {}


@pytest.mark.parametrize(("grant_seconds", "expires_while_reading"), [(65, False), (30, True), (3_000_000, False)])
def test_requested_moment_reading_pauses_the_visible_budget_but_respects_the_grant(
        controller, monkeypatch, grant_seconds, expires_while_reading):
    owner, _ = controller
    control = owner.requestedMoments
    owner.refresh = Mock()
    elapsed = 0.0
    wall_clock = 2_000_000_000
    scope = ("fixture-binding", "session-a", 1)
    monkeypatch.setattr(control, "_current_scope", lambda: scope)
    monkeypatch.setattr("djconnect_pi.requested_moments.monotonic", lambda: elapsed)
    monkeypatch.setattr("djconnect_pi.requested_moments.time", lambda: wall_clock + elapsed)
    monkeypatch.setattr("djconnect_pi.requested_moments.admitted_card",
                        lambda *args: ({"moment_id": "moment-a"}, wall_clock + grant_seconds))
    control._scope = scope
    control._selection = {"type_id": "live_impression", "moment_type": "live_impression", "subject_ref": "original-recording"}
    control._operation = "original-operation"
    control._apply_request("session-a", "request", {"success": True, "state": "accepted", "contract_version": 1,
        "session_id": "session-a", "operation_id": "original-operation", "type_id": "live_impression",
        "result": {"moment": {"user_requested": {"contract_version": 1, "operation_id": "original-operation",
                    "type_id": "live_impression", "subject_ref": "original-recording"}}}})

    generation = control.presentation["generation"]
    elapsed = 2
    control._tick()
    assert control._held_remaining == 20
    control.setReadingPresentation("moment-a", generation, True, False)
    elapsed = 10
    control.setReadingPresentation("moment-a", generation - 1, False, False)
    control.setReadingPresentation("older-moment", generation, True, True)
    assert control._held_remaining is None
    control.setReadingPresentation("moment-a", generation, True, True)
    assert 0 < control._timer.interval() <= 20_000
    elapsed = 32
    control._tick()
    if expires_while_reading:
        assert not control.presentation["card"] and control.presentation["state"] == "expired"
        return
    assert control.presentation["card"]["moment_id"] == "moment-a"
    control.setReadingPresentation("moment-a", generation, True, False)
    elapsed = 43
    control._tick()
    assert control.presentation["card"]["moment_id"] == "moment-a"
    elapsed = 44
    control._tick()
    assert not control.presentation["card"] and control.presentation["state"] == "expired"


@pytest.mark.parametrize("confirmed_owner", [None, "another-profile"])
def test_requested_moments_requires_confirmed_household_owner(controller, confirmed_owner):
    owner, backend = controller
    backend.cfg.active_profile_type = "household"
    backend.cfg.active_profile_privacy_mode = "shared"
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    capability = {"available": True, "contract_version": 1, "owner_only": True,
                  "client_types": ["raspberry_pi"]}
    owner._caps = {"ask_dj_moments": capability}
    owner.transport.private_scope_owner.return_value = confirmed_owner
    owner.transport.moments_context = Mock(return_value={
        "success": True, "ask_dj_moments": capability, "operation_epoch": "fixture-epoch",
        "read_operations": ["ask_dj/moments", "ask_dj/moments/status"],
        "http_operations": ["ask_dj/moments/request", "ask_dj/moments/cancel"],
    })
    owner.transport.moments_read = Mock()
    control = owner.requestedMoments
    assert control.open()
    backend.jobs.pop(0)()
    QCoreApplication.processEvents()
    assert control.presentation["state"] == "unavailable"
    owner.transport.moments_read.assert_not_called()


def test_moment_insight_offer_requires_capability_and_live_private_session(controller):
    owner, backend = controller
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    owner._clock = Mock()
    owner._clock.now.return_value = 100
    offer = {
        "reference": {"schema_version": 1, "session_id": "session-a", "moment_id": "m1", "action_id": "insight-m1"},
        "expires_at": 200,
    }
    owner._moments = [{"current": True, "display_expires_at": "1970-01-01T00:02:30Z", "insight_navigation": offer}]
    assert not owner.screenState["moment_insight_offer"]
    owner._caps = {
        "capabilities": {"moment_track_insight_navigation_v1": True},
        "contract_versions": {"moment_track_insight_navigation": 1},
    }
    assert owner.screenState["moment_insight_offer"] == offer
    backend.cfg.active_profile_privacy_mode = "shared"
    assert not owner.screenState["moment_insight_offer"]
    backend.cfg.active_profile_privacy_mode = "private"
    owner._clock.now.return_value = 150
    assert not owner.screenState["moment_insight_offer"]


@pytest.mark.parametrize(("source_withdrawn", "retry_first", "mood_changes", "metadata_only"), [
    (False, False, False, False), (False, True, False, False),
    (True, False, False, False), (True, True, False, False),
    (False, False, True, False), (False, False, False, True),
])
def test_moment_insight_keeps_the_original_recording_across_playback_changes(
    controller, source_withdrawn, retry_first, mood_changes, metadata_only,
):
    owner, backend = controller
    owner._clock = Mock()
    owner._clock.now.return_value = 100
    reference = {"schema_version": 1, "session_id": "session-a", "moment_id": "m1", "action_id": "insight-m1"}
    grant = {"moment_id": "m1", "qualification": "qualified", "source_expires_at": "1970-01-01T00:05:00Z"}
    authority = {"schema_version": 1, "session_id": "session-a", "revocation_scope": "session",
                 "current_moment_id": "m1", "admissions": [grant]}
    owner._session = {"session_id": "session-a", "runtime_state": "active",
                      "selected_mood": "chill", "mood_revision": 1,
                      "broadcast": {"native_delivery": authority, "playback": {"item_id": "track-a"}}}
    owner._caps = {"capabilities": {"moment_track_insight_navigation_v1": True},
                   "contract_versions": {"moment_track_insight_navigation": 1}}
    owner._moments = [{"current": True, "display_expires_at": "1970-01-01T00:02:30Z",
                      "insight_navigation": {"reference": reference, "expires_at": 200}}]
    analysis = {"summary": "Original insight"}
    if metadata_only:
        analysis.update(
            basis="unmeasured_metadata_only_v1", measured_audio=False,
            summary=("Er is geen gekwalificeerde muzikale analyse voor deze opname beschikbaar. "
                     "Playbackmetadata staat apart; de audio is niet gemeten."),
        )

    def read(_binding, requested, mood):
        assert requested == reference
        authority["current_moment_id"] = "m2"
        owner._session["broadcast"]["playback"] = {"item_id": "track-b"}
        if source_withdrawn:
            authority["admissions"] = []
        if mood_changes and mood == "chill":
            owner._session.update(selected_mood="energy", mood_revision=2)
        return {"track": {"title": "Original song", "artist": "Original artist"},
                "analysis": analysis, "subject": {"expires_in": 50}}

    calls = []
    def read_attempt(binding, requested, *, mood):
        calls.append((requested, mood))
        if retry_first and len(calls) == 1:
            raise SessionError("uncertain")
        return read(binding, requested, mood)

    owner.transport.moment_track_insight = Mock(side_effect=read_attempt)
    owner.openMomentTrackInsight("insight-m1")
    assert owner.momentTrackInsight == {"status": "loading"}
    owner.openMomentTrackInsight("insight-m1")
    worker, = backend.jobs
    backend.jobs.clear()
    worker()
    if retry_first:
        assert owner.momentTrackInsight == {"status": "unavailable", "retryable": True}
        assert backend.jobs == []
        owner.retryMomentTrackInsight()
        assert owner.momentTrackInsight == {"status": "loading"}
        owner.retryMomentTrackInsight()
        worker, = backend.jobs
        worker()
    if mood_changes:
        assert owner.momentTrackInsight == {"status": "context_changed", "retryable": True}
        owner.retryMomentTrackInsight()
        worker, = backend.jobs
        backend.jobs.clear()
        worker()
        assert calls == [(reference, "chill"), (reference, "energy")]
    else:
        assert calls == [(reference, "chill")] * (2 if retry_first else 1)
    if source_withdrawn:
        assert owner.momentTrackInsight == {"status": "expired"}
        authority["admissions"] = [grant]
        assert owner.momentTrackInsight == {"status": "expired"}
    else:
        assert owner.momentTrackInsight["title"] == "Original song"
        assert owner.momentTrackInsight["summary"] == analysis["summary"]
        if metadata_only:
            assert owner.momentTrackInsight["summary_key"] == "track_insight_analysis_unavailable"
            assert not owner.momentTrackInsight["unmeasured_audio"]
        owner._clock.now.return_value = 150
        owner._reconcile_moment_insight()
        assert owner.momentTrackInsight == {"status": "expired"}
    owner.retryMomentTrackInsight()
    assert len(backend.jobs) == (1 if retry_first else 0)


def test_screen_state_omits_flow_projection_but_keeps_fresh_rows_available(controller, monkeypatch):
    owner, backend = controller
    backend.demoMode = True
    owner.start("chill")
    rows = owner.state["flow_rows"]
    assert rows
    project = Mock(wraps=owner._flow_rows)
    monkeypatch.setattr(owner, "_flow_rows", project)

    assert "flow_rows" not in owner.screenState
    project.assert_not_called()
    assert owner.flowRows == rows
    owner._append_demo_entry("conversation_dj", "New fixture")
    assert len(owner.flowRows) == len(rows) + 1
    owner.end("demo-session")
    assert not owner.flowRows


def test_flow_notification_ignores_unchanged_rows_and_withdraws_on_profile_change(controller):
    owner, backend = controller
    owner._bootstrap_binding = owner.transport.binding()
    owner._bootstrap_owner = "profile-a"
    owner._bootstrap_private = True
    owner._session = {"session_id": "session-a", "runtime_state": "active"}
    owner._retained_flow = [{"entry_id": "first", "session_id": "session-a", "kind": "conversation_dj"}]
    notify = Mock()
    owner.flowRowsChanged.connect(notify)

    owner.changed.emit()
    notify.assert_called_once()
    owner._retained_flow = [dict(row) for row in owner._retained_flow]
    owner._session["position"] = 5
    owner.changed.emit()
    notify.assert_called_once()

    owner._retained_flow = [{**owner._retained_flow[0], "text": "Updated"}]
    owner.changed.emit()
    assert notify.call_count == 2
    assert owner.flowRows[0]["contribution"]["text"] == "Updated"

    backend.cfg.active_profile_id = "profile-b"
    owner.changed.emit()
    assert notify.call_count == 3
    assert not owner.flowRows and owner._flow_notification is None


def test_closing_requested_moment_defers_the_second_state_notification(controller):
    owner, _ = controller
    requested = owner.requestedMoments
    session_id = "session-a"
    owner._session = {"session_id": session_id, "runtime_state": "active"}
    owner._caps = {"ask_dj_moments": {"available": True, "owner_only": True, "contract_version": 1,
                                     "client_types": ["raspberry_pi"]}}
    requested._scope = requested._current_scope()
    assert requested._scope is not None
    requested._set_flow_reference(("moment-a", "entry-a", ("operation-a", "album_story", "album-a")))
    QCoreApplication.processEvents()
    notified = Mock()
    owner.changed.connect(notified)

    owner.setForeground(False)

    assert requested._scope is None
    assert not requested.presentation and not owner.flowRows
    notified.assert_called_once()
    QCoreApplication.processEvents()
    assert notified.call_count == 2


def test_screen_state_omits_archive_and_conversation_but_keeps_separate_scoped_reads(controller, monkeypatch):
    owner, backend = controller
    owner._bootstrap_binding = owner.transport.binding()
    owner._bootstrap_owner = "profile-a"
    owner._bootstrap_private = True
    enable_search(owner)
    owner._archive_binding = owner.transport.binding()
    owner._sessions = [{"session_id": "saved-session"}]
    owner._conversation = [{"text": "Fixture reply"}]
    project = Mock(wraps=owner._archive_view)
    monkeypatch.setattr(owner, "_archive_view", project)

    assert "sessions" not in owner.screenState and "conversation" not in owner.screenState
    project.assert_not_called()
    assert owner.archiveRows == [{"session_id": "saved-session"}]
    assert owner.state["sessions"] == owner.archiveRows
    assert owner.state["conversation"] == [{"text": "Fixture reply"}]
    calls = project.call_count
    backend.cfg.active_profile_id = "profile-b"
    assert not owner.archiveRows
    assert project.call_count == calls


def test_missing_metadata_permits_only_bounded_current_owner_read(controller):
    owner, backend = controller
    backend.cfg.explicit_profile_id = ""
    backend.cfg.active_profile_id = ""
    owner.refresh()
    assert owner.state["profile_confirmation_required"]
    assert len(backend.jobs) == 1
    backend.jobs.pop()()
    assert owner.state["error"] == "profile_required"
    owner.transport.active.assert_called_once()
    assert owner.transport.active.call_args.kwargs == {"isolated": True}
    owner.transport.capabilities.assert_not_called()
    assert backend.cfg.active_profile_id == backend.cfg.explicit_profile_id == ""


def test_invalidating_profile_discards_already_queued_results(controller):
    owner, backend = controller
    owner.refresh()
    old_job = backend.jobs.pop()
    backend.cfg.active_profile_id = "profile-b"
    owner.invalidate()
    old_job()
    assert not owner.state["loaded"] and not owner.state["session_id"]
    assert not owner.busy


def test_saved_summary_requires_a_current_owner_binding_and_coherent_final_metrics(controller):
    import json
    from copy import deepcopy
    from datetime import UTC, datetime
    from pathlib import Path

    owner, backend = controller
    fixture_path = Path(__file__).parent / "fixtures/session_core/retention-v2-touch.json"
    fixture = json.loads(fixture_path.read_text())
    timeline = next(value for value in fixture.values() if isinstance(value, dict)
                    and isinstance(value.get("session"), dict) and "summary" in value["session"])
    header = timeline["session"]
    header.update(lifecycle_status="ENDED", read_only=True)
    summary = header["summary"]
    summary["state"] = "final"
    for key in ("tracks_observed", "moments_published", "mood"):
        summary[key]["state"] = "final"
    summary["moments_published"].update(value=3, coverage="partial")
    summary["mood"].update(value=None, coverage="withdrawn")
    owner._caps = {"capabilities": {"session_conversation_history": True, "session_history_summary": True},
                   "contract_versions": {"session_history_entries": 2, "session_history_summary": 1}}
    owner._timeline = {**timeline, "_session_deadline": 4_000_000_000}
    assert owner.state["saved_summary"] == []
    owner._saved_summary_binding = owner.transport.binding()
    assert [(metric["value"], metric["coverage"]) for metric in owner.state["saved_summary"]] == [
        (0, "complete"), (3, "partial"), (None, "withdrawn")]
    bad = deepcopy(owner._timeline)
    bad["session"]["summary"]["moments_published"]["revision"] = "other"
    owner._timeline = bad
    assert owner.state["saved_summary"] == []
    owner._timeline = {**timeline, "_session_deadline": 4_000_000_000}
    archive_header = deepcopy(header)
    archive_header.update(revision=7, ended_at=datetime.now(UTC).isoformat(),
                          summary_metrics=[{"value": "untrusted"}])
    archive_summary = archive_header["summary"]
    archive_summary["session_revision"] = 7
    for key in ("tracks_observed", "moments_published", "mood"):
        archive_summary[key]["revision"] = 7
    owner.transport.history = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2,
        "retention_days": 90, "retention_revision": 1, "revision": "owner-r1",
        "next_cursor": None, "sessions": [archive_header],
    })
    owner.loadHistory()
    backend.jobs.pop()()
    assert owner.state["sessions"][0]["summary_metrics"][0]["value"] == 0
    backend.cfg.active_profile_id = "different-owner"
    assert owner.state["saved_summary"] == []
    assert owner.state["sessions"] == []


def test_same_context_refresh_marks_empty_only_after_success(controller):
    owner, backend = controller
    owner.refresh()
    assert not owner.state["loaded"] and owner.busy
    backend.jobs.pop()()
    assert owner.state["loaded"] and not owner.busy
    assert owner.state["history_available"] and not owner.state["session_id"]


def test_manual_runtime_refresh_reports_confirmed_outcomes_only(controller):
    owner, backend = controller
    completed = []
    owner.runtimeRefreshFinished.connect(completed.append)
    owner.poll()
    backend.jobs.pop()()
    assert completed == []
    owner.refresh(True)
    assert completed == []
    backend.jobs.pop()()
    assert completed == [True]
    owner.refresh(True)
    owner.clearSearch()
    backend.jobs.pop()()
    assert completed == [True]
    owner.transport.active.side_effect = SessionError("offline")
    owner.refresh(True)
    backend.jobs.pop()()
    assert completed == [True, False]


def test_manual_runtime_refresh_reports_failed_flow_and_allows_retry(controller):
    owner, backend = controller
    owner.transport.active.return_value = {"success": True, "session": {
        "session_id": "session-a", "runtime_state": "active", "owner_profile_id": "profile-a",
        "broadcast": {"session": {"session_id": "session-a"}},
    }}
    owner.transport.timeline = Mock(side_effect=[
        SessionError("offline"),
        {"success": True, "schema_version": 2, "history_contract_version": 2,
         "session": {"session_id": "session-a"}, "revision": "fresh", "entries": [],
         "window": "tail", "coverage": "bounded_saved_entry_window", "window_limit": 20,
         "scan_complete": False, "next_cursor": None},
        {"success": True, "schema_version": 2, "history_contract_version": 2,
         "session": {"session_id": "session-a"}, "revision": "complete", "entries": [],
         "window": "tail", "coverage": "bounded_saved_entry_window", "window_limit": 20,
         "scan_complete": True, "next_cursor": None},
        SessionError("offline"),
    ])
    completed = Mock()
    owner.runtimeRefreshFinished.connect(completed)

    owner.refresh(True)
    backend.jobs.pop()()
    completed.assert_called_once_with(False)
    assert owner.state["session_id"] == "session-a" and not owner.state["error"]
    assert owner.screenState["flow_read_failed"]
    assert not owner.screenState["flow_confirmed_empty"]

    owner.refresh(True)
    backend.jobs.pop()()
    assert [call.args for call in completed.call_args_list] == [(False,), (True,)]
    assert not owner.screenState["flow_read_failed"]
    assert owner.transport.timeline.call_count == 2
    assert not owner.screenState["flow_confirmed_empty"]
    owner.refresh()
    backend.jobs.pop()()
    assert owner.screenState["flow_confirmed_empty"]
    owner.refresh()
    backend.jobs.pop()()
    assert not owner.screenState["flow_confirmed_empty"]


def test_flow_start_time_uses_only_the_current_session_header_as_fallback(controller):
    owner, backend = controller
    active = {"session_id": "session-a", "runtime_state": "active",
              "broadcast": {"session": {"session_id": "session-a"}}}
    owner.transport.active.return_value = {"success": True, "session": active}
    start = "2026-11-09T00:00:00Z"
    owner.transport.timeline = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2,
        "session": {"session_id": "session-a", "started_at": start}, "revision": "confirmed", "entries": [],
    })
    owner.refresh()
    backend.jobs.pop()()
    assert owner.screenState["started_at"] == start

    owner.transport.timeline.side_effect = SessionError("offline")
    owner.refresh()
    backend.jobs.pop()()
    assert owner.screenState["started_at"] == start

    runtime_start = "2026-11-09T01:00:00Z"
    owner.transport.active.return_value = {"success": True, "session": {**active, "started_at": runtime_start}}
    owner.refresh()
    backend.jobs.pop()()
    assert owner.screenState["started_at"] == runtime_start

    owner.transport.active.return_value = {"success": True, "session": {
        "session_id": "session-b", "runtime_state": "active", "broadcast": {"session": {"session_id": "session-b"}},
    }}
    owner.transport.timeline.side_effect = None  # The response still has the first session's header.
    owner.refresh()
    backend.jobs.pop()()
    assert owner.screenState["session_id"] == "session-b"
    assert not owner.screenState["started_at"]


def test_automatic_refresh_keeps_controls_available_and_drops_superseded_read(controller):
    owner, backend = controller
    owner.refresh()
    backend.jobs.pop()()
    owner.transport.active.reset_mock()
    owner.transport.start = Mock()
    owner.poll()
    background_read = backend.jobs.pop()
    assert not owner.busy
    owner.start("chill")
    assert owner.busy
    background_read()
    assert owner.busy
    owner.transport.active.assert_not_called()
    backend.jobs.pop()()
    assert not owner.busy
    owner.transport.start.assert_called_once()


@pytest.mark.parametrize("failed_read", [
    SessionError("offline"), SessionError("unavailable"), SessionError("invalid"),
    {"success": True}, {"success": True, "session": []},
])
def test_temporary_poll_failure_keeps_confirmed_session_until_recovery(controller, failed_read):
    owner, backend = controller
    session = {"session_id": "s1", "runtime_state": "active",
               "broadcast": {"session": {"session_id": "s1"}}}
    owner.transport.capabilities.return_value = {}
    owner.transport.active.side_effect = [
        {"success": True, "session": session}, failed_read,
        {"success": True, "session": session}, {"success": True, "session": None},
    ]
    failed_offline = isinstance(failed_read, SessionError) and failed_read.category == "offline"
    for expected_session, was_offline, remains_offline in (
        ("s1", False, False), ("s1", False, failed_offline), ("s1", failed_offline, False), ("", False, False),
    ):
        owner.poll()
        assert owner.connectionReadInFlight
        assert owner.state["connection_offline"] == was_offline
        backend.jobs.pop()()
        assert not owner.connectionReadInFlight
        assert owner.state["session_id"] == expected_session
        assert owner.state["error"] == ""
        assert owner.state["connection_offline"] == remains_offline
    assert owner.state["loaded"]


@pytest.mark.parametrize(("error", "code", "age"), [
    ("denied", "", 0), ("unavailable", "active_session_not_found", 0), ("offline", "", 90),
    ("invalid", "", 90),
])
def test_poll_withdraws_session_on_denial_explicit_absence_or_expired_read(controller, error, code, age):
    owner, backend = controller
    owner.transport.capabilities.return_value = {}
    owner.transport.active.side_effect = [
        {"success": True, "session": {"session_id": "s1", "runtime_state": "active",
                                     "broadcast": {"session": {"session_id": "s1"}}}},
        SessionError(error, code),
    ]
    owner.refresh()
    backend.jobs.pop()()
    binding, observed_at = owner._last_runtime_read
    owner._last_runtime_read = binding, observed_at - age
    owner.poll()
    backend.jobs.pop()()
    assert not owner.state["session_id"]
    assert owner.state["error"] == error


def test_uncertain_write_never_replays_or_retains_old_current_cards(controller):
    owner, backend = controller
    owner._session = {"session_id": "s1"}
    owner._moments = [{"body": "old current text"}]
    owner.transport.end = Mock(side_effect=SessionError("uncertain"))
    owner.end("s1")
    owner.end("s1")
    assert len(backend.jobs) == 1
    backend.jobs.pop()()
    assert owner.state["error"] == "uncertain"
    assert owner.state["moments"] == [] and not owner.state["session_id"]
    owner.transport.end.assert_called_once()
    owner.transport.active.assert_not_called()


@pytest.mark.parametrize(("session_id", "broadcast_id", "runtime_state", "confirmed"), [
    ("current", "current", "ended", True),
    ("other", "other", "ended", False),
    ("current", "other", "ended", False),
    ("current", "current", "ending", False),
])
def test_end_receipt_withdraws_only_the_exact_confirmed_session(controller, session_id, broadcast_id, runtime_state, confirmed):
    owner, backend = controller
    active = {"session_id": "current", "runtime_state": "active", "broadcast": {"session": {"session_id": "current"}}}
    owner._session = active
    owner.transport.active.return_value = {"success": True, "session": active}
    owner.transport.capabilities.return_value = {"success": True, "capabilities": {}, "contract_versions": {}}
    owner.transport.end = Mock(return_value={"success": True, "session": {
        "session_id": session_id, "runtime_state": runtime_state, "broadcast": {"session": {"session_id": broadcast_id}},
    }})

    owner.end("current")
    backend.jobs.pop()()

    assert owner.state["session_id"] == ("" if confirmed else "current")
    assert not owner.state["error"]
    owner.transport.end.assert_called_once()
    assert owner.transport.active.call_count == (0 if confirmed else 1)
    assert owner.transport.capabilities.call_count == (0 if confirmed else 1)


def test_expired_history_is_removed_without_waiting_for_a_network_read(controller):
    owner, _ = controller
    owner._timeline = {"entries": [{"entry_id": "expired", "retained_until": "2000-01-01T00:00:00Z"},
        {"entry_id": "retained", "retained_until": "9999-01-01T00:00:00Z"}]}
    owner._expire()
    assert [row["entry_id"] for row in owner.state["timeline"]["entries"]] == ["retained"]


def test_demo_session_never_uses_server_or_survives_demo_exit(controller):
    owner, backend = controller
    backend.demoMode = True
    backend.demoModeChanged.emit()
    assert owner.state["loaded"] and not owner.state["session_id"]
    owner.setDemoPreference("persona", "festival_dj")
    owner.setDemoPreference("presence", "occasional")
    owner.start("chill")
    assert owner.state["session_id"] == "demo-session"
    started_at = owner.state["started_at"]
    assert owner.formatTimestamp(started_at)
    assert owner.state["persona"] == "festival_dj"
    assert owner.state["presence"] == "occasional"
    owner.setDemoPreference("mood", "energy")
    assert owner.state["mood"] == "energy"
    assert owner.state["started_at"] == started_at
    positioned = []
    owner.questionConfirmed.connect(positioned.append)
    assert owner.sendQuestion("What should I listen to next?")
    owner._expire()
    assert positioned == [owner.state["flow_rows"][0]["contribution"]["entry_id"]]
    assert [row["contribution"]["kind"] for row in owner.state["flow_rows"]] == [
        "conversation_dj", "conversation_user", "dj_moment",
    ]
    owner.search("demo-session", "LISTEN")
    live_match, = owner.state["search"]["matches"]
    assert "<b><u>listen</u></b>" in live_match["highlighted_text"]
    positions = []
    owner.timelineUpdated.connect(positions.append)
    owner.readCurrentHistory()
    current_timeline = owner.state["timeline"]
    assert current_timeline["session"]["session_id"] == "demo-session"
    assert [entry["kind"] for entry in current_timeline["entries"]] == [
        "dj_moment", "conversation_user", "conversation_dj",
    ]
    owner.refreshSaved(live_match["entry_id"])
    owner.firstEntries()
    assert positions == ["", live_match["entry_id"], ""]
    backend.playback = SimpleNamespace(title="Harbor Lights", artist="Nora Vale", album="Tidal Lines",
                                       uri="demo:track:harbor", position_seconds=0,
                                       duration_seconds=180, is_playing=True)
    owner.demo_playback_changed(track_changed=True)
    owner.demo_playback_changed()
    owner.readCurrentHistory()
    plays = [row for row in owner.state["timeline"]["entries"] if row["kind"] == "playback_observed"]
    assert len(plays) == 1
    assert plays[0]["historical_playback"] == {"title": "Harbor Lights", "artist": "Nora Vale", "album": "Tidal Lines"}
    assert "uri" not in plays[0]["playback"]
    owner.end("demo-session")
    assert not owner.state["flow_rows"] and not owner.sendQuestion("No session")
    assert not owner.state["timeline"]
    assert not owner.state["started_at"]
    assert owner.state["loaded"] and not owner.state["session_id"]
    owner.loadHistory()
    assert len(owner.archiveRows) == 1
    owner.searchArchive("something absent from the session")
    assert owner.archiveSearchState["sessions"] == []
    owner.searchArchive("\u0301")
    assert owner.archiveSearchState["sessions"] == []
    owner.searchArchive("TÍDAL LINES")
    assert owner.archiveSearchState["sessions"] == owner.archiveRows
    owner.searchArchive("LISTEN TO NEXT")
    found = owner.archiveSearchState["sessions"]
    assert found == owner.archiveRows and found[0]["read_only"]
    owner.openArchiveSearchResult(found[0]["session_id"])
    assert owner.state["timeline"]["session"] == found[0]
    assert any(row["text"] == "What should I listen to next?" for row in owner.state["timeline"]["entries"])
    owner.search(found[0]["session_id"], "LISTEN")
    saved_match, = owner.state["search"]["matches"]
    assert saved_match["entry_id"] == live_match["entry_id"]
    owner.openEntry(found[0]["session_id"], saved_match["entry_id"])
    assert owner.state["timeline"]["selected_entry_id"] == saved_match["entry_id"]
    owner.search(found[0]["session_id"], "NORA")
    track_match, = owner.state["search"]["matches"]
    assert track_match["entry_id"] == plays[0]["entry_id"]
    assert "<b><u>Nora</u></b>" in track_match["highlighted_text"]
    owner.closeSaved()
    owner.start("party")
    assert owner.state["mood"] == "party"
    assert not backend.jobs
    owner.transport.active.assert_not_called()
    backend.demoMode = False
    backend.demoModeChanged.emit()
    assert not owner.state["session_id"] and not owner.state["loaded"]
    assert not owner.archiveRows and not owner.archiveSearchState


def enable_search(owner):
    owner._caps = {'capabilities': {'session_conversation_history': True, 'session_flow_text_search': True},
        'contract_versions': {'session_history_entries': 2, 'session_flow_text_search': 1}}


def test_search_requires_advertised_capability(controller):
    owner, backend = controller
    owner.search('saved', 'synthetic')
    assert not backend.jobs
    assert owner.state['error'] == 'unsupported'


def test_leaving_history_discards_delayed_search_without_erasing_active_session(controller):
    from test_session_history_view import search_fixture
    owner, backend = controller
    enable_search(owner)
    data = search_fixture()
    owner._session = {'session_id': 'current-session'}
    owner.transport.search = Mock(return_value=data)
    owner.search(data['session_id'], data['query'])
    work = backend.jobs.pop()
    owner.closeSaved()
    work()
    assert owner.state['search'] == {}
    assert owner.state['session_id'] == 'current-session'
    assert not owner.busy


@pytest.mark.parametrize("from_ask_dj", [False, True])
def test_open_result_uses_navigation_then_anchor_without_mutating_runtime(controller, from_ask_dj):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    row = tail['entries'][0]
    owner._session = {'session_id':'current-session'}
    owner.transport.open_entry = Mock(return_value={
        'success':True,'schema_version':2,'history_contract_version':2,
        'session':tail['session'],'entry':row,'read_only':True,'navigation_only':True})
    owner.transport.timeline = Mock(return_value=tail)
    owner.transport.start = Mock()
    owner.transport.end = Mock()
    signal = Mock()
    owner.entryOpened.connect(signal)
    if from_ask_dj:
        owner._caps = {}
        owner.open_ask_dj_entry(row['session_id'], row['entry_id'], lambda: True)
    else:
        owner.openEntry(row['session_id'], row['entry_id'])
    backend.jobs.pop()()
    assert owner.state['session_id'] == 'current-session'
    assert owner.state['timeline']['selected_entry_id'] == row['entry_id']
    assert owner.state['timeline'].get('_opened_from_ask_dj', False) is from_ask_dj
    assert owner.transport.timeline.call_args.kwargs == {'window':'anchor','anchor_entry_id':row['entry_id']}
    owner.transport.start.assert_not_called()
    owner.transport.end.assert_not_called()
    assert owner.transport.capabilities.call_count == int(from_ask_dj)
    signal.assert_called_once()


def test_unavailable_history_cannot_end_or_replace_current_session(controller):
    owner, backend = controller
    enable_search(owner)
    owner._session = {'session_id':'current-session'}
    owner.transport.search = Mock(side_effect=SessionError('unavailable'))
    owner.search('saved-session', 'some question')
    backend.jobs.pop()()
    assert owner.state['error'] == 'unavailable'
    assert owner.state['session_id'] == 'current-session'


@pytest.mark.parametrize("dismiss", ["", "close", "profile", "foreground"])
def test_retry_saved_open_stays_bound_to_the_failed_read(controller, dismiss):
    from test_session_history_view import timeline_fixture

    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    session_id = tail["session"]["session_id"]
    owner._sessions = [{"session_id": session_id}]
    owner.transport.timeline = Mock(side_effect=[SessionError("offline"), tail])
    owner.openSaved(session_id)
    backend.jobs.pop()()
    assert owner.state["saved_open_retry"] and not owner.state["timeline"]
    assert owner.transport.timeline.call_count == 1

    if dismiss == "close":
        owner.closeSaved()
    elif dismiss == "profile":
        backend.cfg.explicit_profile_id = backend.cfg.active_profile_id = "profile-b"
    elif dismiss == "foreground":
        owner.setForeground(False)
    owner.retrySavedOpen()

    if dismiss:
        assert not backend.jobs
        assert not owner.state["saved_open_retry"]
        assert owner.transport.timeline.call_count == 1
    else:
        assert len(backend.jobs) == 1
        backend.jobs.pop()()
        assert owner.transport.timeline.call_count == 2
        assert owner.transport.timeline.call_args.args[1] == session_id
        assert owner.state["timeline"]["session"]["session_id"] == session_id
        assert not owner.state["saved_open_retry"]


@pytest.mark.parametrize("window", ["anchor", "cursor", "prefix"])
def test_retry_saved_refresh_repeats_the_same_read(controller, window):
    from test_session_history_view import timeline_fixture

    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    session_id = tail["session"]["session_id"]
    anchor = tail["entries"][0]["entry_id"]
    owner._sessions = [{"session_id": session_id}]
    owner._timeline = {**tail}
    if window == "cursor":
        owner._timeline["_page_cursor"] = "server-issued-cursor"
    elif window == "prefix":
        owner._timeline["_prefix_pages"] = 1
    timeline_updated = Mock()
    owner.timelineUpdated.connect(timeline_updated)
    refreshed = []
    owner.savedRefreshFinished.connect(refreshed.append)
    owner.transport.timeline = Mock(side_effect=[SessionError("offline"), tail])
    owner.refreshSaved(anchor, True)
    assert refreshed == []
    backend.jobs.pop()()
    assert refreshed == [False]
    assert not owner.state["timeline"]
    assert owner.state["saved_open_retry"]

    owner.clearSearch()
    owner.retrySavedOpen()
    backend.jobs.pop()()

    first, second = owner.transport.timeline.call_args_list
    assert first == second
    assert second.args[1] == session_id
    assert owner.state["timeline"]["session"]["session_id"] == session_id
    assert not owner.state["saved_open_retry"]
    timeline_updated.assert_called_once_with(anchor)
    assert refreshed == [False]
    owner.transport.timeline = Mock(return_value=tail)
    owner.refreshSaved(anchor, True)
    backend.jobs.pop()()
    assert refreshed == [False, True]


def test_current_history_retry_reports_only_explicit_refresh_results(controller):
    from test_session_history_view import timeline_fixture

    owner, backend = controller
    enable_search(owner)
    page = timeline_fixture()
    owner._session = {"session_id": page["session"]["session_id"], "runtime_state": "active"}
    owner.transport.timeline = Mock(side_effect=[page, SessionError("offline"), page])
    refreshed = []
    owner.savedRefreshFinished.connect(refreshed.append)

    owner.readCurrentHistory()
    backend.jobs.pop()()
    assert not refreshed
    owner.refreshSaved("", True)
    backend.jobs.pop()()
    assert refreshed == [False] and not owner.state["timeline"]
    owner.readCurrentHistory(True)
    backend.jobs.pop()()
    assert refreshed == [False, True] and owner.state["timeline"]["session"]


def test_timeline_pages_replace_window_and_reject_changed_revision(controller):
    from copy import deepcopy

    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    owner._timeline = deepcopy(tail)
    first = deepcopy(tail)
    first['entries'] = first['entries'][:2]
    first['next_cursor'] = 'opaque-page-two'
    owner.transport.timeline = Mock(return_value=first)
    owner.firstEntries()
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window': None, 'cursor': ''}
    assert len(owner.state['timeline']['entries']) == 2
    second = deepcopy(tail)
    second['entries'] = second['entries'][2:]
    owner.transport.timeline.return_value = second
    owner.nextEntries()
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window': None, 'cursor': 'opaque-page-two'}
    assert [row['entry_id'] for row in owner.state['timeline']['entries']] == [row['entry_id'] for row in second['entries']]  # no unvalidated prior-page cache
    owner._timeline['next_cursor'] = 'opaque-page-three'
    second['revision'] = 'changed-revision'
    owner.nextEntries()
    backend.jobs.pop()()
    assert owner.state['error'] == 'conflict'
    assert owner.state['timeline'] == {}


def test_refresh_revalidates_reading_anchor_and_withdraws_old_body_and_search(controller):
    from copy import deepcopy

    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    row = next(row for row in tail['entries'] if row['kind'] == 'dj_moment')
    owner._timeline = deepcopy(tail)
    owner._search = {'matches': [deepcopy(row)]}
    refreshed = deepcopy(tail)
    withdrawn = next(entry for entry in refreshed['entries'] if entry['entry_id'] == row['entry_id'])
    withdrawn.update(kind='dj_publication', text=None, speech_available=False)
    refreshed['revision'] = 'withdrawal-revision'
    owner.transport.timeline = Mock(return_value=refreshed)
    signal = Mock()
    owner.timelineUpdated.connect(signal)
    owner.refreshSaved(row['entry_id'])
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window': 'anchor', 'anchor_entry_id': row['entry_id']}
    updated = next(entry for entry in owner.state['timeline']['entries'] if entry['entry_id'] == row['entry_id'])
    assert updated['kind'] == 'dj_publication' and updated['text'] is None
    assert owner.state['search'] == {}
    signal.assert_called_once_with(row['entry_id'])


def test_history_refresh_failure_clears_stale_prose_but_keeps_runtime(controller):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    owner._timeline = timeline_fixture()
    owner._session = {'session_id': 'active-runtime'}
    owner.transport.timeline = Mock(side_effect=SessionError('unavailable'))
    owner.refreshSaved(owner._timeline['entries'][0]['entry_id'])
    backend.jobs.pop()()
    assert owner.state['timeline'] == {}
    assert owner.state['session_id'] == 'active-runtime'


def test_context_closed_discards_inflight_revalidated_window(controller):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    owner._timeline = tail
    owner.transport.timeline = Mock(return_value=tail)
    owner.refreshSaved(tail['entries'][0]['entry_id'])
    owner.closeSaved()
    backend.jobs.pop()()
    assert owner.state['timeline'] == {}


def test_paged_history_revalidation_keeps_forward_cursor_without_caching_previous_pages(controller):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    tail['_page_cursor'] = 'current-page'
    tail['next_cursor'] = 'next-page'
    owner._timeline = tail
    owner.transport.timeline = Mock(return_value=tail)
    owner.refreshSaved(tail['entries'][0]['entry_id'])
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window': None, 'cursor': 'current-page'}
    assert owner.state['timeline']['next_cursor'] == 'next-page'
    assert owner.state['timeline']['_page_cursor'] == 'current-page'


def test_revoked_page_cursor_falls_back_to_fresh_anchor_without_replaying_actions(controller):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    owner._timeline = {**tail, '_page_cursor': 'old-page'}
    owner.transport.timeline = Mock(side_effect=[SessionError('conflict'), tail])
    anchor = tail['entries'][0]['entry_id']
    owner.refreshSaved(anchor)
    backend.jobs.pop()()
    assert owner.transport.timeline.call_count == 2
    assert owner.transport.timeline.call_args.kwargs == {'window': 'anchor', 'anchor_entry_id': anchor}
    assert '_page_cursor' not in owner.state['timeline']
    assert owner.state['error'] == ''


def test_capability_withdrawal_clears_historical_prose_and_cursor(controller):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    enable_search(owner)
    owner._timeline = timeline_fixture()
    owner._search = {'matches': [{'text': 'private saved query result'}]}
    owner._sessions = [{'session_id': 'saved'}]
    owner._history_cursor = 'old-list-page'
    owner._history_loaded = True
    owner.transport.capabilities.return_value = {'capabilities': {}, 'contract_versions': {}}
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['timeline'] == {} and owner.state['search'] == {}
    assert owner.state['sessions'] == [] and not owner.state['has_more_sessions']
    assert not owner.state['history_loaded']


def clock_fixture(owner):
    from djconnect_pi.expiry_clock import ExpiryClock
    from djconnect_pi.session_projection import timestamp
    host = SimpleNamespace(wall=timestamp('2026-10-20T00:00:00Z'), tick=0)
    owner._clock = ExpiryClock(lambda: host.wall, lambda: host.tick)
    return host


def test_screen_wake_is_only_for_fresh_current_contributions_in_the_same_scope(controller):
    from test_session_projection import live_fixture

    owner, backend = controller
    host = clock_fixture(owner)
    data = live_fixture()
    wire = data["broadcast"]
    wire["session"] = {"session_id": data["session_id"]}
    row = wire["dj_moments"][0]
    grant = wire["native_delivery"]["admissions"][0]
    row["created_at"] = "2026-10-19T23:59:58Z"
    wakes = []
    owner.newCurrentContribution.connect(lambda: wakes.append(True))
    owner.transport.active.return_value = {"success": True, "session": data}

    def refresh():
        owner.refresh()
        backend.jobs.pop()()

    refresh()
    assert wakes == []
    host.tick = 8
    row.update(moment_id="m2", created_at="2026-10-20T00:00:07Z")
    grant["moment_id"] = "m2"
    wire["native_delivery"]["current_moment_id"] = "m2"
    refresh()
    refresh()
    assert wakes == [True]
    wire["native_delivery"]["current_moment_id"] = None
    refresh()
    wire["native_delivery"]["current_moment_id"] = "m2"
    refresh()
    assert wakes == [True]
    host.tick = 80
    row.update(moment_id="m3", created_at="2026-10-20T00:00:09Z")
    grant["moment_id"] = "m3"
    wire["native_delivery"]["current_moment_id"] = "m3"
    refresh()
    owner.invalidate()
    refresh()
    assert wakes == [True]


def test_clock_rollback_cannot_revive_current_or_source_expired_flow_on_refresh(controller):
    from test_session_projection import live_fixture
    owner, backend = controller
    host = clock_fixture(owner)
    data = live_fixture()
    grant = data['broadcast']['native_delivery']['admissions'][0]
    grant.update(display_expires_at='2026-10-20T00:00:03Z', source_expires_at='2026-10-20T00:00:05Z')
    data['broadcast']['dj_moments'][0]['type'] = 'artist'
    data['broadcast']['session'] = {'session_id': data['session_id']}
    owner.transport.active.return_value = {'success': True, 'session': data}
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['moments'][0]['body'] == 'Confirmed body'
    host.tick = 4
    host.wall -= 3600
    owner._expire()
    assert owner.state['moments'][0]['current'] is False  # original source still valid for Flow
    owner.refresh()  # same wire deadline, never a new lease
    backend.jobs.pop()()
    assert owner.state['moments'][0]['current'] is False
    data['broadcast']['native_delivery']['current_moment_id'] = None
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['moments'][0]['current'] is False  # original source still valid for Flow
    host.tick = 6
    owner._expire()
    assert owner.state['moments'] == []
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state['moments'] == []


@pytest.mark.parametrize("reopen", ["anchor", "missing", "denied", "different-profile", "invalidated"])
def test_saved_session_reopens_at_the_last_reading_position(controller, reopen):
    from test_session_history_view import timeline_fixture

    owner, backend = controller
    enable_search(owner)
    page = timeline_fixture()
    page["session"].update(read_only=True, lifecycle_status="ENDED")
    sid = page["session"]["session_id"]
    entry_id = page["entries"][2]["entry_id"]
    owner.transport.timeline = Mock(return_value=page)
    positioned = Mock()
    owner.timelinePositioned.connect(positioned)

    owner.openSaved(sid)
    backend.jobs.pop()()
    owner._timeline["window"] = "anchor"
    owner.closeSaved(entry_id, -28.0)
    assert not owner.state["timeline"]
    owner.transport.timeline.reset_mock()

    if reopen == "missing":
        tail = deepcopy(page)
        del tail["entries"][2]
        owner.transport.timeline.side_effect = [SessionError("unavailable", "history_unavailable"), tail]
    elif reopen == "denied":
        owner.transport.timeline.side_effect = SessionError("denied")
    elif reopen == "different-profile":
        backend.cfg.explicit_profile_id = backend.cfg.active_profile_id = "profile-b"
    elif reopen == "invalidated":
        owner.invalidateArchive()

    owner.openSaved(sid)
    backend.jobs.pop()()
    calls = owner.transport.timeline.call_args_list
    if reopen in {"different-profile", "invalidated"}:
        assert [call.kwargs for call in calls] == [{}]
    else:
        assert calls[0].kwargs == {"window": "anchor", "anchor_entry_id": entry_id}
        assert len(calls) == (2 if reopen == "missing" else 1)
    if reopen == "anchor":
        positioned.assert_called_once_with(entry_id, -28.0)
    else:
        positioned.assert_not_called()
    assert bool(owner.state["timeline"]) is (reopen != "denied")


@pytest.mark.parametrize("operation", ["background", "manual", "reopen"])
def test_saved_recent_window_keeps_its_cards_at_the_newest_entry(controller, operation):
    from test_session_history_view import timeline_fixture

    owner, backend = controller
    enable_search(owner)
    tail = timeline_fixture()
    tail["session"].update(read_only=True, lifecycle_status="ENDED")
    newest = tail["entries"][-1]
    entry_id = newest["entry_id"]
    anchor = {**tail, "window": "anchor", "anchor_entry_id": entry_id,
              "scanned_order_min": newest["order"], "entries": [newest]}
    owner.transport.timeline = Mock(side_effect=lambda *args, **kwargs: deepcopy(
        anchor if kwargs.get("window") == "anchor" else tail))
    owner.openSaved(tail["session"]["session_id"])
    backend.jobs.pop()()
    ids = [row["entry_id"] for row in owner.state["timeline"]["entries"]]
    assert len(ids) > 1
    updated, positioned = Mock(), Mock()
    owner.timelineUpdated.connect(updated)
    owner.timelinePositioned.connect(positioned)

    del tail["entries"][0]
    if operation == "reopen":
        owner.closeSaved(entry_id, -28.0)
        owner.openSaved(tail["session"]["session_id"])
    else:
        owner.refreshSaved(entry_id, operation == "manual")
    backend.jobs.pop()()

    timeline = owner.state["timeline"]
    assert timeline["window"] == "tail"
    assert [row["entry_id"] for row in timeline["entries"]] == ids[1:]
    if operation == "reopen":
        positioned.assert_called_once_with(entry_id, -28.0)
    else:
        updated.assert_called_once_with(entry_id)


def test_rolled_back_clock_rejects_refetched_history_and_search_after_retention(controller):
    from test_session_history_view import search_fixture, timeline_fixture
    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    tail = timeline_fixture()
    for row in tail['entries']:
        row['retained_until'] = '2026-10-20T00:00:05Z'
    owner.transport.timeline = Mock(return_value=tail)
    sid = tail['session']['session_id']
    owner.openSaved(sid)
    backend.jobs.pop()()
    assert owner.state['timeline']['entries']
    query = search_fixture()
    query['matches'][0]['retained_until'] = '2026-10-20T00:00:05Z'
    owner.transport.search = Mock(return_value=query)
    owner.search(sid, query['query'])
    backend.jobs.pop()()
    assert owner.state['search']['matches']
    host.tick = 6
    host.wall -= 3600
    owner._expire()
    assert not owner.state['timeline']['entries'] and not owner.state['search']
    owner.openSaved(sid)
    backend.jobs.pop()()
    assert owner.state['timeline'] == {} and owner.state['error'] == 'unavailable'
    owner.search(sid, query['query'])
    backend.jobs.pop()()
    assert owner.state['search'] == {} and owner.state['error'] == 'unavailable'


def test_gui_queue_delay_cannot_present_expired_historical_response(controller):
    from test_session_history_view import timeline_fixture
    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    tail = timeline_fixture()
    for row in tail['entries']:
        row['retained_until'] = '2026-10-20T00:00:05Z'
    owner.transport.timeline = Mock(return_value=tail)
    pending = []
    owner._ready.disconnect(owner._apply)
    owner._ready.connect(pending.append)
    owner.openSaved(tail['session']['session_id'])
    backend.jobs.pop()()
    assert pending[0]['timeline']['entries']
    host.tick = 6
    host.wall -= 3600
    owner._apply(pending[0])
    assert not owner.state['timeline']['entries']


def test_lean_screen_state_keeps_only_flow_count_and_exact_owner_scoped_anchor(controller):
    owner, _ = controller
    sid = "active-session"
    owner._session = {"session_id": sid, "runtime_state": "active"}
    moment = {"session_id": sid, "entry_id": "moment-entry", "kind": "dj_moment",
              "moment_id": "fallback-moment", "text": "Private text."}
    discussion = {"session_id": sid, "entry_id": "reply-entry", "kind": "conversation_dj",
                  "text": "Private reply."}
    owner._retained_flow = [moment, discussion]
    assert owner.screenState["retained_flow_count"] == 2
    assert "retained_flow" not in owner.screenState
    assert owner.state["retained_flow"] == [moment, discussion]
    assert owner.retainedFlowAnchor(sid, "moment-entry") == {"present": True, "moment_id": "fallback-moment"}
    assert owner.retainedFlowAnchor(sid, "reply-entry") == {"present": True}
    assert owner.retainedFlowAnchor("archive-session", "moment-entry") == {}
    assert owner.retainedFlowAnchor(sid, "missing-entry") == {}
    owner._retained_flow = [moment, dict(moment, moment_id="another-moment"), discussion]
    assert owner.retainedFlowAnchor(sid, "moment-entry") == {"present": True}
    owner.setForeground(False)
    assert owner.screenState["retained_flow_count"] == 0
    assert owner.retainedFlowAnchor(sid, "moment-entry") == {}


def test_background_clears_authority_and_late_results_resume_with_read_only(controller):
    owner, backend = controller
    owner._session = {'session_id': 'server-session'}
    owner._moments = [{'body': 'private live body'}]
    owner._timeline = {'entries': [{'text': 'private retained body'}]}
    owner.refresh()
    old_job = backend.jobs.pop()
    owner.setForeground(False)
    assert not owner.state['session_id'] and not owner.state['moments'] and not owner.state['timeline']
    old_job()
    assert not owner.state['loaded']
    owner.start('party')
    owner.refresh()
    assert not backend.jobs  # no refresh or writes while backgrounded
    owner.setForeground(True)
    assert len(backend.jobs) == 1
    backend.jobs.pop()()
    owner.transport.active.assert_called()  # only fresh current read, no replayed start/end
    assert owner.state['loaded']


@pytest.mark.parametrize("already_in_flight", [False, True])
def test_hidden_session_stops_runtime_reads_and_drops_late_results(controller, already_in_flight):
    owner, backend = controller
    owner.refresh()
    job = backend.jobs.pop()
    if already_in_flight:
        def finish_after_navigation(_binding):
            owner.setViewActive(False)
            return {"success": True, "session": None}
        owner.transport.active.side_effect = finish_after_navigation
    else:
        owner.setViewActive(False)

    job()
    assert owner.transport.active.call_count == int(already_in_flight)
    owner.transport.capabilities.assert_not_called()
    assert not owner.state["loaded"]
    owner.refresh()
    owner.setForeground(False)
    owner.setForeground(True)
    assert not backend.jobs

    owner.transport.active.side_effect = None
    owner.setViewActive(True)
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state["loaded"]
    owner.transport.capabilities.assert_called_once()


@pytest.mark.parametrize('language', ['en', 'nl', 'de', 'fr', 'es'])
def test_history_dates_are_localized_and_equivalent_offsets_show_same_instant(controller, language):
    owner, backend = controller
    backend.cfg.language = language
    formatted = owner.formatTimestamp('2026-10-18T12:34:00Z')
    assert formatted == owner.formatTimestamp('2026-10-18T14:34:00+02:00')
    assert '2026' in formatted and '·' in formatted
    assert '2026-10-18' not in formatted and 'T12:34' not in formatted
    assert owner.formatTimestamp('2026-10-18T12:34:00') == ''  # no guessed timezone
    assert owner.formatTimestamp('not-a-date') == ''


@pytest.mark.parametrize(("session", "expected"), [
    ({"lifecycle_status": "ENDED", "ended_at": "2026-10-18T15:45:59+02:00"}, "1 u 11 min"),
    ({"lifecycle_status": "ENDED", "ended_at": "2026-10-18T13:34:00Z"}, "1 u"),
    ({"lifecycle_status": "INTERRUPTED", "interrupted_at": "2026-10-18T12:41:00Z"}, "7 min"),
    ({"lifecycle_status": "ENDED", "ended_at": "2026-10-18T12:34:59Z"}, "Minder dan 1 min"),
    ({"lifecycle_status": "ENDED", "ended_at": "2026-10-18T12:33:59Z"}, ""),
    ({"lifecycle_status": "ENDED", "interrupted_at": "2026-10-18T12:41:00Z"}, ""),
    ({"lifecycle_status": "ACTIVE", "ended_at": "2026-10-18T13:34:00Z"}, ""),
    ({"lifecycle_status": "ENDED", "ended_at": "2026-10-18T13:34:00"}, ""),
    ({"lifecycle_status": "ENDED", "started_at": "", "ended_at": "2026-10-18T13:34:00Z"}, ""),
])
def test_saved_duration_uses_confirmed_timestamps(controller, session, expected):
    owner, backend = controller
    backend.cfg.language = "nl"
    assert owner.formatSavedDuration({"started_at": "2026-10-18T12:34:00Z", **session}) == expected


def test_archive_timing_labels_unconfirmed_times_and_adds_the_end_date_after_midnight(controller):
    from datetime import datetime

    owner, backend = controller
    interrupted = {
        "lifecycle_status": "INTERRUPTED",
        "created_at": "2026-10-18T12:00:00Z",
        "started_at": "2026-10-18T12:34:00Z",
        "interrupted_at": "2026-10-19T14:35:00Z",
    }
    complete = owner.formatArchiveTiming(interrupted)
    assert "26 uur en 1 minuut" in complete and complete.count("2026") == 2
    local_day = datetime.fromisoformat(interrupted["started_at"]).astimezone().day
    assert owner.archiveTiming(interrupted)["navigation_title"] == f"Sessie {local_day} okt"
    missing_start = owner.formatArchiveTiming({**interrupted, "started_at": ""})
    assert "begintijd onbekend" in missing_start and missing_start.count("2026") == 2
    reversed_order = owner.formatArchiveTiming({**interrupted, "interrupted_at": "2026-10-18T12:33:00Z"})
    assert "eindtijd onbekend" in reversed_order and reversed_order.count("2026") == 1
    backend.cfg.language = "en"
    assert "October" in owner.formatArchiveTiming(interrupted)
    created_day = datetime.fromisoformat(interrupted["created_at"]).astimezone().day
    assert owner.archiveTiming({**interrupted, "started_at": "unknown"})["navigation_title"] == f"Session {created_day} Oct"
    assert not owner.archiveTiming({})
    backend.cfg.language = "nl"
    assert owner.formatArchiveTiming(interrupted) == complete


@pytest.mark.parametrize(("language", "minutes", "expected"), [
    ("nl", 0, "Minder dan 1 minuut"), ("nl", 1, "1 minuut"), ("nl", 15, "15 minuten"),
    ("nl", 60, "1 uur"), ("nl-NL", 607, "10 uur en 7 minuten"),
    ("en", 61, "1 hour and 1 minute"), ("de", 607, "10 Stunden und 7 Minuten"),
    ("fr", 607, "10 heures et 7 minutes"), ("es", 607, "10 horas y 7 minutos"),
])
def test_localized_full_archive_duration(language, minutes, expected):
    from djconnect_pi.i18n import format_archive_duration

    assert format_archive_duration(language, minutes) == expected


def paged_timeline(owner):
    from copy import deepcopy

    from test_session_history_view import timeline_fixture
    enable_search(owner)
    clock_fixture(owner)
    original = timeline_fixture()
    pages = []
    for index in range(3):
        page = deepcopy(original)
        page.pop('window', None)
        page.pop('anchor_entry_id', None)
        page['entries'] = page['entries'][index*2:index*2+2]
        page['next_cursor'] = f'page-{index+1}' if index < 2 else None
        pages.append(page)
    def read(binding, sid, **kwargs):
        cursor = kwargs.get('cursor', '')
        return deepcopy(pages[int(cursor[-1])] if cursor else pages[0])
    owner.transport.timeline = Mock(side_effect=read)
    owner._timeline = deepcopy(original)
    owner.firstEntries()
    return pages


def test_previous_page_is_a_fresh_server_read_with_no_retained_body_cache(controller):
    owner, backend = controller
    pages = paged_timeline(owner)
    backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    assert owner.state['has_previous_entries']
    assert owner._timeline_trail == [{'window':None,'cursor':''},{'window':None,'cursor':'page-1'}]
    owner.previousEntries(); backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window':None,'cursor':'page-1'}
    assert owner.state['timeline']['entries'][0]['entry_id'] == pages[1]['entries'][0]['entry_id']
    owner.previousEntries(); backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window':None,'cursor':''}
    assert not owner.state['has_previous_entries']


def test_reading_from_the_beginning_supersedes_a_passive_history_refresh(controller):
    owner, backend = controller
    pages = paged_timeline(owner)
    backend.jobs.pop()()
    owner.nextEntries()
    backend.jobs.pop()()

    owner.refreshSaved(pages[1]['entries'][0]['entry_id'])
    passive_refresh = backend.jobs.pop()
    assert not owner.busy

    owner.firstEntries()
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window': None, 'cursor': ''}
    passive_refresh()

    assert owner.state['timeline']['entries'][0]['entry_id'] == pages[0]['entries'][0]['entry_id']
    assert not owner.state['has_previous_entries']


@pytest.mark.parametrize('changed_revision', [False, True])
def test_stale_previous_page_uses_fresh_visible_anchor_and_forgets_old_trail(controller, changed_revision):
    from copy import deepcopy
    owner, backend = controller
    pages = paged_timeline(owner)
    backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    anchor = pages[2]['entries'][1]['entry_id']
    fresh = deepcopy(pages[2]); fresh['revision'] = 'new-server-revision'
    fresh.update(window='anchor', anchor_entry_id=anchor)
    old_page = deepcopy(pages[1]); old_page['revision'] = 'different-revision'
    owner.transport.timeline.side_effect = [old_page if changed_revision else SessionError('conflict'), fresh]
    owner.previousEntries(anchor); backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window':'anchor','anchor_entry_id':anchor}
    assert owner.state['timeline']['revision'] == 'new-server-revision'
    assert not owner.state['has_previous_entries']


def test_withdrawn_previous_target_clears_prose_and_old_navigation(controller):
    owner, backend = controller
    paged_timeline(owner); backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    owner.transport.timeline.side_effect = SessionError('unavailable')
    owner.previousEntries(); backend.jobs.pop()()
    assert owner.state['timeline'] == {} and not owner.state['has_previous_entries']


@pytest.mark.parametrize('withdrawal', ['close', 'background', 'profile'])
def test_late_previous_page_cannot_restore_a_closed_or_changed_context(controller, withdrawal):
    owner, backend = controller
    paged_timeline(owner); backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    owner.previousEntries()
    work = backend.jobs.pop()
    if withdrawal == 'close':
        owner.closeSaved()
    elif withdrawal == 'background':
        owner.setForeground(False)
    else:
        backend.cfg.active_profile_id = 'another-owner'
        owner.invalidate()
    work()
    assert owner.state['timeline'] == {} and not owner.state['has_previous_entries']


def test_first_page_and_capability_withdrawal_forget_previous_navigation(controller):
    owner, backend = controller
    paged_timeline(owner); backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    owner.firstEntries(); backend.jobs.pop()()
    assert not owner.state['has_previous_entries']
    owner.nextEntries(); backend.jobs.pop()()
    owner.transport.capabilities.return_value = {'capabilities':{},'contract_versions':{}}
    owner.refresh(); backend.jobs.pop()()
    assert not owner.state['has_previous_entries'] and owner.state['timeline'] == {}


def test_previous_cursor_fallback_refuses_a_missing_visible_anchor(controller):
    from copy import deepcopy
    owner, backend = controller
    pages = paged_timeline(owner); backend.jobs.pop()()
    owner.nextEntries(); backend.jobs.pop()()
    missing = deepcopy(pages[0])
    owner.transport.timeline.side_effect = [SessionError('conflict'), missing]
    owner.previousEntries(); backend.jobs.pop()()
    assert owner.state['timeline'] == {} and not owner.state['has_previous_entries']
    assert owner.state['error'] == 'unavailable'


def test_previous_page_restores_only_a_fresh_retained_reading_identity(controller):
    owner, backend = controller
    pages = paged_timeline(owner); backend.jobs.pop()()
    entry_id = pages[0]['entries'][0]['entry_id']
    positioned = Mock(); owner.timelinePositioned.connect(positioned)
    owner.nextEntries(entry_id, -73.5); backend.jobs.pop()()
    assert owner._timeline_trail[0]['reading'] == {'entry_id': entry_id, 'offset': -73.5}
    owner.previousEntries(); backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {'window': None, 'cursor': ''}
    positioned.assert_called_once_with(entry_id, -73.5)
    assert not owner._timeline_trail


@pytest.mark.parametrize('offset', [float('nan'), float('inf'), True, 1_000_001])
def test_invalid_reading_offsets_are_not_retained(controller, offset):
    owner, backend = controller
    pages = paged_timeline(owner); backend.jobs.pop()()
    owner.nextEntries(pages[0]['entries'][0]['entry_id'], offset); backend.jobs.pop()()
    assert 'reading' not in owner._timeline_trail[0]


def test_missing_previous_reading_entry_is_not_repositioned(controller):
    owner, backend = controller
    pages = paged_timeline(owner); backend.jobs.pop()()
    entry_id = pages[0]['entries'][0]['entry_id']
    owner.nextEntries(entry_id, -50); backend.jobs.pop()()
    pages[0]['entries'] = pages[0]['entries'][1:]
    positioned = Mock(); owner.timelinePositioned.connect(positioned)
    owner.previousEntries(); backend.jobs.pop()()
    positioned.assert_not_called()
    assert all(row['entry_id'] != entry_id for row in owner.state['timeline']['entries'])


def test_previous_revision_fallback_discards_old_pixel_position(controller):
    from copy import deepcopy
    owner, backend = controller
    pages = paged_timeline(owner); backend.jobs.pop()()
    owner.nextEntries(pages[0]['entries'][0]['entry_id'], -50); backend.jobs.pop()()
    anchor = pages[1]['entries'][0]['entry_id']
    fresh = deepcopy(pages[1]); fresh.update(revision='fresh-revision', window='anchor', anchor_entry_id=anchor)
    owner.transport.timeline.side_effect = [SessionError('conflict'), fresh]
    positioned = Mock(); owner.timelinePositioned.connect(positioned)
    owner.previousEntries(anchor); backend.jobs.pop()()
    positioned.assert_not_called()
    assert not owner._timeline_trail


def test_forecast_uses_captured_active_read_and_expires_before_gui_state(controller):
    from test_session_forecast import CAPS, FRAMES, session
    owner, backend = controller
    frame = FRAMES[0]; clock = [frame['now']]
    owner._clock = SimpleNamespace(now=lambda: clock[0])
    owner.transport.capabilities = Mock(return_value=CAPS)
    owner.transport.active = Mock(return_value={'success': True, 'session': session(frame)})
    owner.refresh(); backend.jobs.pop()()
    assert owner.state['forecast_supported'] and owner.state['forecast']['sections']
    notified = Mock(); owner.changed.connect(notified)
    clock[0] += 120
    assert not owner.state['forecast']['sections']
    assert owner.state['forecast']['state'] == 'expired'
    owner._expire()
    notified.assert_called_once()  # A GUI getter must not swallow the timer notification.
    owner.setForeground(False)
    assert not owner.state['forecast_supported'] and not owner.state['forecast']['sections']


@pytest.mark.parametrize("mode", ["missing", "manual", "embedded", "hidden", "closed-during-read", "wrong-track"])
def test_visible_horizon_uses_a_qualified_separate_forecast_read(controller, mode):
    from test_session_forecast import CAPS, FRAMES, session

    owner, backend = controller
    frame = FRAMES[0]
    current = session(frame)
    refreshed = current["broadcast"]["session_forecast"].copy()
    refreshed["revision"] += 1
    if mode in {"missing", "hidden", "closed-during-read", "wrong-track"}:
        del current["broadcast"]["session_forecast"]
    if mode == "wrong-track":
        refreshed["current_anchor"] = {**refreshed["current_anchor"], "item_id": "some-other-track"}
    owner._clock = SimpleNamespace(now=lambda: frame["now"])
    owner.transport.capabilities = Mock(return_value=CAPS)
    owner.transport.active = Mock(return_value={"success": True, "session": current})
    owner.setForecastVisible(mode != "hidden")

    def forecast(_binding, _session_id):
        if mode == "closed-during-read":
            owner.setForecastVisible(False)
        return refreshed

    owner.transport.forecast = Mock(side_effect=forecast)
    owner.refresh(mode == "manual")
    backend.jobs.pop()()
    if mode in {"hidden", "embedded"}:
        owner.transport.forecast.assert_not_called()
    else:
        owner.transport.forecast.assert_called_once_with(owner.transport.binding(), current["session_id"])
    actual = owner.state["forecast"]
    if mode in {"missing", "manual"}:
        assert actual["revision"] == refreshed["revision"] and actual["sections"]
    elif mode == "embedded":
        assert actual["revision"] == refreshed["revision"] - 1 and actual["sections"]
    else:
        assert not actual["sections"]


@pytest.mark.parametrize("terminal", ["empty", "expired", "withdrawn"])
def test_horizon_separate_read_clears_the_same_revision_as_the_active_snapshot(controller, terminal):
    from test_session_forecast import CAPS, FRAMES, session

    owner, backend = controller
    frame = FRAMES[0]
    current = session(frame)
    original = current["broadcast"]["session_forecast"]
    owner._clock = SimpleNamespace(now=lambda: frame["now"])
    owner.transport.capabilities = Mock(return_value=CAPS)
    owner.transport.active = Mock(return_value={"success": True, "session": current})
    owner.transport.forecast = Mock(return_value={**original, "state": terminal})
    owner.setForecastVisible(True)

    owner.refresh()
    backend.jobs.pop()()
    assert owner.state["forecast"]["sections"]
    owner.refresh(True)
    backend.jobs.pop()()
    assert owner.state["forecast"]["state"] == terminal
    assert not owner.state["forecast"]["sections"]
    owner.refresh()
    backend.jobs.pop()()
    assert not owner.state["forecast"]["sections"]


@pytest.mark.parametrize("interval", [5, 60])
def test_visible_forecast_refreshes_near_expiry_only_once_when_polling_is_slow(controller, interval):
    from test_session_forecast import CAPS, FRAMES, session

    owner, backend = controller
    frame = FRAMES[0]
    clock = SimpleNamespace(value=frame["now"])
    owner._clock = SimpleNamespace(now=lambda: clock.value)
    backend.cfg.session_refresh_seconds = interval
    owner.transport.capabilities = Mock(return_value=CAPS)
    owner.transport.active = Mock(return_value={"success": True, "session": session(frame)})
    owner.refresh()
    backend.jobs.pop()()
    deadline = owner._forecast.deadline

    clock.value = deadline - 4
    owner._deadline_timer.timeout.emit()
    assert not backend.jobs  # Flow does not accelerate the regular poll.
    owner.setForecastVisible(True)
    owner._set_running(99, "refresh")
    owner._deadline_timer.timeout.emit()
    assert not backend.jobs  # The in-flight read already owns the Session poll.
    owner._set_running()
    owner._deadline_timer.timeout.emit()
    assert len(backend.jobs) == int(interval == 60)
    if backend.jobs:
        backend.jobs.pop()()
    clock.value = deadline - 1
    owner._deadline_timer.timeout.emit()
    assert not backend.jobs
    clock.value = deadline
    owner._deadline_timer.timeout.emit()
    assert not owner.state["forecast"]["sections"]


@pytest.mark.parametrize("outcome", ["offline", "unavailable", "closed", "changed-mood", "expired"])
def test_horizon_only_preserves_the_original_offer_on_a_scoped_transport_loss(controller, outcome):
    from test_session_forecast import CAPS, FRAMES, session

    owner, backend = controller
    before = session(FRAMES[0])
    clock = SimpleNamespace(value=FRAMES[0]["now"])
    owner._clock = SimpleNamespace(now=lambda: clock.value)
    owner.transport.capabilities = Mock(return_value=CAPS)
    owner.transport.active = Mock(return_value={"success": True, "session": before})
    owner.setForecastVisible(True)
    owner.refresh()
    backend.jobs.pop()()
    original = owner.state["forecast"]
    assert original["sections"]
    deadline = owner._forecast.deadline
    clock.value = deadline if outcome == "expired" else deadline - 1

    after = deepcopy(before)
    del after["broadcast"]["session_forecast"]
    if outcome == "changed-mood":
        after["selected_mood"] = "party"
        after["mood_revision"] += 1
    owner.transport.active.return_value = {"success": True, "session": after}

    def failed_forecast(_binding, _session_id):
        if outcome == "closed":
            owner.setForecastVisible(False)
        raise SessionError("unavailable" if outcome == "unavailable" else "offline")

    owner.transport.forecast = Mock(side_effect=failed_forecast)
    owner.refresh(True)
    backend.jobs.pop()()
    owner.transport.forecast.assert_called_once()
    if outcome == "offline":
        assert owner.state["forecast"]["sections"] == original["sections"]
        assert owner._forecast.deadline == deadline
        clock.value = deadline
    assert not owner.state["forecast"]["sections"]


def test_empty_view_clears_keep_ticket_fence_without_recursive_gui_notification(controller):
    owner, _backend = controller
    notified = Mock(); owner.changed.connect(notified)
    before = owner._view_epoch
    owner.clearSelection(); owner.clearSearch()
    assert owner._view_epoch == before + 1
    notified.assert_not_called()
    owner._search = {'matches': []}
    owner.clearSearch()
    assert owner._search == {} and owner._view_epoch == before + 2
    notified.assert_called_once()


def search_pages(count=2):
    from copy import deepcopy

    from test_session_history_view import search_fixture
    seed = search_fixture()
    pages = []
    for i in range(count):
        page = deepcopy(seed)
        page["matches"][0].update(entry_id=f"synthetic-search-{i}", order=i+1)
        page.update(complete=i==count-1, next_cursor=f"cursor-{i+1}" if i<count-1 else None,
            total_count=None)
        pages.append(page)
    return pages


def test_archive_search_keeps_the_session_lookup_bounded_and_skips_live_headers(controller):
    owner, _ = controller
    clock_fixture(owner)
    saved = {"session_id": "saved", "lifecycle_status": "ENDED", "read_only": True,
             "created_at": "2026-10-19T00:00:00Z", "_history_deadline": owner._clock.now() + 60}
    owner._read_history_window = Mock(return_value={
        "sessions": [saved, {**saved, "session_id": "live", "lifecycle_status": "ACTIVE"}],
        "next_cursor": None,
    })
    def page(binding, sid, query, *, cursor):
        number = int(cursor) if cursor else 0
        return {"success": True, "schema_version": 2, "history_contract_version": 2, "session_id": sid,
                "query": query, "revision": "fixture-search", "complete": False, "next_cursor": str(number + 1),
                "matches": [], "returned_count": 0, "normalization": "NFKC-casefold", "highlight_units": "utf16"}
    owner.transport.search = Mock(side_effect=page)
    binding = owner.transport.binding()
    result = owner._read_archive_search(binding, "contribution", owner._view_epoch)
    assert result == {"query": "contribution", "sessions": [], "complete": False}
    assert owner.transport.search.call_count == 5
    assert all(call.args[1] == "saved" for call in owner.transport.search.call_args_list)
    with pytest.raises(SessionError, match="context_changed"):
        owner._read_archive_search(binding, "contribution", owner._view_epoch - 1)


def test_archive_search_publishes_read_only_headers_and_clears_on_navigation(controller):
    owner, backend = controller
    clock_fixture(owner)
    enable_search(owner)
    owner.transport.history = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2, "revision": "archive",
        "retention_days": 90, "retention_revision": 1, "next_cursor": None, "sessions": [{
            "session_id": "saved", "revision": 1, "created_at": "2026-10-19T00:00:00Z",
            "interrupted_at": "2026-10-19T01:00:00Z", "lifecycle_status": "INTERRUPTED", "read_only": True,
        }],
    })
    owner.transport.search = Mock()
    owner.searchArchive("onderbroken")
    assert owner.searchBusy and owner.archiveSearchState == {"query": "onderbroken"}
    backend.jobs.pop()()
    result = owner.archiveSearchState
    assert not owner.searchBusy and result["complete"]
    assert [row["session_id"] for row in result["sessions"]] == ["saved"]
    owner.transport.search.assert_not_called()
    owner.searchArchive("nieuwe opdracht")
    owner.clearArchiveSearch()
    backend.jobs.pop()()
    assert owner.archiveSearchState == {} and not owner.searchBusy
    owner.transport.history.assert_called_once()


@pytest.mark.parametrize("condition", ["same", "query", "detail", "owner", "epoch", "ttl",
                                       "retention", "offline", "partial", "withdrawn", "oversize", "oversize_field"])
def test_archive_search_back_reuses_only_current_complete_authorized_result(controller, condition):
    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    deadline = owner._clock.now() + (5 if condition == "retention" else 60)
    binding = owner.transport.binding()
    headers = [{"session_id": "saved", "_history_deadline": deadline}]
    if condition == "oversize":
        headers.extend({"session_id": f"extra-{i}", "_history_deadline": deadline} for i in range(24))
    if condition == "oversize_field":
        headers[0]["revision"] = "r" * 513
    owner._read_archive_search = Mock(return_value={
        "query": "zilverviool", "complete": condition != "partial",
        "sessions": [{**row, "thumbnail_blob": b"remove-me", "extra_summary": {}} for row in headers],
    })
    owner.searchArchive("zilverviool")
    backend.jobs.pop()()
    if condition != "partial":
        assert owner._archive_search_context["binding"] == binding
        lease = owner._archive_search_context["deadline"]

    # Real opening is covered by the native Back probe. Drive the controller
    # handoff without adding format-dependent retained timeline fixtures here.
    with patch.object(owner, "openSaved", side_effect=lambda sid: setattr(
            owner, "_timeline", {"session": {"session_id": sid, "read_only": True}})):
        owner.openArchiveSearchResult("saved")
    owner.suspendArchiveSearchForDetail()
    assert owner.archiveSearchState == {}
    owner.closeSaved()
    if condition == "owner":
        backend.cfg.explicit_profile_id = backend.cfg.active_profile_id = "another-owner"
    elif condition == "epoch":
        owner._owner_epoch += 1
    elif condition in {"ttl", "retention"}:
        host.tick += 16 if condition == "ttl" else 6
    elif condition == "offline":
        owner._connection_offline = True
    elif condition == "withdrawn":
        owner.invalidateArchive()

    reused = owner.restoreArchiveSearch("changed" if condition == "query" else " zilverviool ",
                                        "different" if condition == "detail" else "saved")
    assert reused is (condition == "same")
    assert owner.archiveSearchState == ({"query": "zilverviool", "complete": True, "sessions": headers}
                                         if reused else {})
    assert not backend.jobs
    owner._read_archive_search.assert_called_once()
    if reused:
        assert owner._archive_search_context["deadline"] == lease
        assert not owner.restoreArchiveSearch("zilverviool", "saved")  # no second handoff
        owner.searchArchive("zilverviool")  # explicit refresh is always fresh
        backend.jobs.pop()()
        assert owner._read_archive_search.call_count == 2


def test_archive_search_admits_a_content_hit_only_until_its_retention_deadline(controller):
    from test_session_history_view import search_fixture

    owner, backend = controller
    host = clock_fixture(owner)
    enable_search(owner)
    page = search_fixture()
    page["matches"][0]["retained_until"] = "2026-10-20T00:00:10Z"
    owner.transport.search = Mock(return_value=page)
    owner.transport.history = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2, "revision": "archive",
        "retention_days": 90, "retention_revision": 1, "next_cursor": None, "sessions": [{
            "session_id": page["session_id"], "revision": 1, "created_at": "2026-10-19T00:00:00Z",
            "ended_at": "2026-10-19T01:00:00Z", "lifecycle_status": "ENDED", "read_only": True,
        }],
    })
    owner.searchArchive(page["query"])
    backend.jobs.pop()()
    assert owner.archiveSearchState["sessions"][0]["session_id"] == page["session_id"]
    assert "matches" not in owner.archiveSearchState
    host.wall += 11
    host.tick += 11
    assert owner.archiveSearchState == {"query": page["query"], "error": "unavailable"}
    owner.openArchiveSearchResult(page["session_id"])
    assert not backend.jobs


def test_search_more_revalidates_previous_pages_and_refresh_withdraws_old_body(controller):
    from copy import deepcopy
    owner, backend = controller
    enable_search(owner)
    pages = search_pages()
    owner.transport.search = Mock(side_effect=lambda binding,sid,q,**kw: deepcopy(pages[0 if not kw['cursor'] else 1]))
    owner.search(pages[0]['session_id'], pages[0]['query']);backend.jobs.pop()()
    owner.moreSearch();backend.jobs.pop()()
    assert owner.transport.search.call_count == 3  # first page is re-read, never body-appended.
    assert len(owner.state['search']['matches']) == 2 and owner.state['search']['_pages'] == 2
    assert [call.kwargs['cursor'] for call in owner.transport.search.call_args_list] == ['', '', 'cursor-1']
    pages[0]['matches'][0]['text'] = 'Fresh server body retained on revalidation'
    pages[1]['matches'] = [];pages[1]['returned_count'] = 0
    owner.refreshSearch();backend.jobs.pop()()
    assert [row['text'] for row in owner.state['search']['matches']] == ['Fresh server body retained on revalidation']
    assert owner.state['search']['complete'] is True


def test_search_prefetch_fills_one_bounded_window_without_repeating_prefixes(controller):
    owner, backend = controller
    enable_search(owner)
    pages = search_pages(6)
    owner.transport.search = Mock(side_effect=lambda binding, sid, query, *, cursor:
        pages[int(cursor.removeprefix("cursor-")) if cursor else 0])
    owner.search(pages[0]["session_id"], pages[0]["query"])
    backend.jobs.pop()()

    owner.prefetchSearch()
    assert owner.searchBusy and not owner.busy
    backend.jobs.pop()()

    assert [call.kwargs["cursor"] for call in owner.transport.search.call_args_list] == [
        "", "", "cursor-1", "cursor-2", "cursor-3", "cursor-4",
    ]
    assert len(owner.state["search"]["matches"]) == 5
    assert owner.state["search_limit_reached"] and not owner.state["search"]["complete"]
    owner.prefetchSearch()
    assert not backend.jobs


@pytest.mark.parametrize('failure', ['revision','duplicate_id','order','cycle','denied'])
def test_search_revalidation_refuses_mixed_or_revoked_pages(controller, failure):
    owner, backend = controller
    enable_search(owner)
    pages = search_pages()
    owner.transport.search = Mock(return_value=pages[0])
    owner.search(pages[0]['session_id'], pages[0]['query']);backend.jobs.pop()()
    assert owner.state['search']['matches']
    if failure == 'revision': pages[1]['revision'] = 'different-revision'
    if failure == 'duplicate_id': pages[1]['matches'][0]['entry_id'] = pages[0]['matches'][0]['entry_id']
    if failure == 'order': pages[1]['matches'][0]['order'] = pages[0]['matches'][0]['order']
    if failure == 'cycle': pages[1].update(complete=False,next_cursor='cursor-1')
    owner.transport.search = Mock(side_effect=[pages[0], SessionError('denied') if failure=='denied' else pages[1]])
    owner.moreSearch();backend.jobs.pop()()
    assert owner.state['search'] == {}
    assert owner.state['error'] == ('denied' if failure=='denied' else 'conflict' if failure=='revision' else 'invalid')


def test_search_scan_bound_is_partial_and_new_query_resets_budget(controller):
    owner, backend = controller
    enable_search(owner)
    pages = search_pages(6)
    owner.transport.search = Mock(side_effect=lambda binding,sid,q,**kw: pages[int(kw['cursor'].split('-')[-1]) if kw['cursor'] else 0])
    owner.search(pages[0]['session_id'], pages[0]['query']);backend.jobs.pop()()
    for _ in range(4): owner.moreSearch();backend.jobs.pop()()
    assert owner.state['search']['_pages'] == 5 and owner.state['search_limit_reached']
    assert not owner.state['search']['complete'] and len(owner.state['search']['matches']) == 5
    before = owner.transport.search.call_count
    owner.moreSearch()
    assert not backend.jobs and owner.transport.search.call_count == before
    owner.refreshSearch();backend.jobs.pop()()
    assert owner.transport.search.call_count == before+5
    owner.search(pages[0]['session_id'], pages[0]['query']);backend.jobs.pop()()
    assert owner.state['search']['_pages'] == 1 and not owner.state['search_limit_reached']


def test_search_refresh_cancelled_before_dispatch_does_not_send_private_query(controller):
    owner, backend = controller
    enable_search(owner)
    data = search_pages()[0]
    owner.transport.search = Mock(return_value=data)
    owner.search(data['session_id'],data['query']);backend.jobs.pop()()
    owner.refreshSearch();job=backend.jobs.pop()
    owner.clearSearch();before=owner.transport.search.call_count
    job()
    assert owner.transport.search.call_count==before and not owner.state['search']


def test_same_revision_history_poll_keeps_search_but_revision_change_withdraws_it(controller):
    from copy import deepcopy

    from test_session_history_view import search_fixture, timeline_fixture
    owner, backend = controller
    enable_search(owner)
    data, tail = search_fixture(), timeline_fixture()
    owner._timeline = deepcopy(tail)
    owner.transport.search = Mock(return_value=data)
    owner.search(data['session_id'],data['query']);backend.jobs.pop()()
    owner.transport.timeline = Mock(return_value=tail)
    owner.refreshSaved(tail['entries'][0]['entry_id']);backend.jobs.pop()()
    assert owner.state['search']['query']==data['query']
    tail['revision']='new-history-revision'
    owner.refreshSaved(tail['entries'][0]['entry_id']);backend.jobs.pop()()
    assert owner.state['search']=={}


@pytest.mark.parametrize("load_more", ["moreSearch", "prefetchSearch"])
def test_withdrawn_search_between_pages_stops_additional_private_reads(controller, load_more):
    owner, backend = controller
    enable_search(owner)
    pages = search_pages()
    owner.transport.search = Mock(return_value=pages[0])
    owner.search(pages[0]['session_id'],pages[0]['query']);backend.jobs.pop()()
    def withdraw_after_first(*args, **kwargs):
        owner.clearSearch()
        return pages[0]
    owner.transport.search = Mock(side_effect=withdraw_after_first)
    getattr(owner, load_more)()
    backend.jobs.pop()()
    assert owner.transport.search.call_count==1 and not owner.state['search']


@pytest.mark.parametrize('scope',['mood','persona','playback'])
def test_current_reads_with_new_runtime_scope_require_a_new_forecast_revision(controller,scope):
    from copy import deepcopy

    from test_session_forecast import CAPS, FRAMES, session
    owner,backend=controller;frame=FRAMES[0]
    owner._clock=SimpleNamespace(now=lambda:frame['now'])
    current=session(frame)
    owner.transport.capabilities=Mock(return_value=CAPS)
    owner.transport.active=Mock(return_value={'success':True,'session':current})
    owner.refresh();backend.jobs.pop()()
    assert owner.state['forecast']['sections']
    changed=deepcopy(current)
    if scope=='mood': changed.update(selected_mood='party',mood_revision=1)
    if scope=='persona': changed.update(dj_persona='club_dj',persona_revision=1)
    if scope=='playback':
        changed['broadcast']['playback']['item_id']='new-current-item'
        changed['broadcast']['session_forecast']['current_anchor']['item_id']='new-current-item'
    owner.transport.active.return_value={'success':True,'session':changed}
    owner.refresh();backend.jobs.pop()()
    assert not owner.state['forecast']['sections']
    changed['broadcast']['session_forecast']['revision']+=1
    owner.refresh();backend.jobs.pop()()
    assert owner.state['forecast']['sections']


def test_server_mapped_profile_opens_session_without_second_confirmation(controller):
    owner, backend = controller
    backend.cfg.explicit_profile_id = ""
    owner.refresh()
    assert not owner.state["profile_confirmation_required"]
    assert len(backend.jobs) == 1
    backend.jobs.pop()()
    assert owner.state["loaded"] and not owner.state["session_id"]
    owner.transport.active.assert_called_once()
    assert owner.transport.active.call_args.args[0].profile_id == "profile-a"
    assert backend.cfg.explicit_profile_id == ""  # No local mapping/selection write.


def test_conflicting_local_selection_cannot_silently_choose_another_profile(controller):
    owner, backend = controller
    backend.cfg.explicit_profile_id = "different-profile"
    owner.refresh()
    assert owner.state["error"] == "profile_required"
    assert not backend.jobs
    owner.transport.active.assert_not_called()


@pytest.mark.parametrize("active", [None, True, 3, [], {}, " profile-a", "profile-a ", "profile\x00a", "profile\x7fa", "x" * 513])
def test_invalid_server_mapping_cannot_open_session(controller, active):
    owner, backend = controller
    backend.cfg.explicit_profile_id = ""
    backend.cfg.active_profile_id = active
    owner.refresh()
    assert owner.state["error"] == "profile_required"
    assert not backend.jobs
    owner.transport.active.assert_not_called()


def test_mapping_change_rejects_old_automatic_entry_read(controller):
    owner, backend = controller
    backend.cfg.explicit_profile_id = ""
    owner.refresh()
    job = backend.jobs.pop()
    backend.cfg.active_profile_id = "successor"
    job()
    assert not owner.state["loaded"] and not owner.state["session_id"]


def test_automatic_mapping_is_only_read_until_explicit_start(controller):
    owner, backend = controller
    backend.cfg.explicit_profile_id = ""
    owner.transport.start = Mock()
    owner.refresh()
    backend.jobs.pop()()
    owner.transport.start.assert_not_called()
    assert backend.cfg.explicit_profile_id == ""


def test_server_mapped_active_session_is_shown_without_onboarding(controller):
    owner, backend = controller
    backend.cfg.explicit_profile_id = ""
    owner.transport.active.return_value = {"success": True, "session": {"session_id": "already-active", "runtime_state": "active", "broadcast": {"session": {"session_id": "already-active"}}}}
    owner.transport.capabilities.return_value = {"success": True, "capabilities": {}, "contract_versions": {}}
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state["loaded"] and owner.state["session_id"] == "already-active"
    assert not owner.state["profile_confirmation_required"]
    assert not backend.cfg.explicit_profile_id


# Fresh paired clients receive no legacy resolved_profile in current Core status.
# A current Session owner is a read/display witness, not a Profile/privacy grant.
def _missing_metadata(owner, backend, profile="profile-server", sid="active-server"):
    backend.cfg.active_profile_id = backend.cfg.explicit_profile_id = ""
    owner.transport.active.return_value = {"success": True, "session": {
        "session_id": sid, "owner_profile_id": profile, "runtime_state": "active",
        "broadcast": {"session": {"session_id": sid}}}}


def test_paired_current_owner_displays_without_guessing_profile_or_private_rights(controller):
    owner, backend = controller
    _missing_metadata(owner, backend)
    cfg_before = vars(backend.cfg).copy()
    owner.transport.timeline = Mock()
    owner.refresh(); backend.jobs.pop()()
    state = owner.state
    assert state["loaded"] and state["session_id"] == "active-server"
    assert state["owner_profile_id"] == "profile-server" and state["owner_read_only"]
    assert not state["profile_confirmation_required"] and not state["error"]
    assert not state["composer_available"] and not state["history_available"]
    assert not state["playback_control"]["available"]
    assert vars(backend.cfg) == cfg_before
    owner.transport.timeline.assert_not_called()


@pytest.mark.parametrize("bad", [None, True, 3, [], {}, "", " profile-a", "profile-a ", "a\x00b", "a\x7fb", "x" * 513])
def test_bootstrap_rejects_missing_or_malformed_owner(controller, bad):
    owner, backend = controller
    _missing_metadata(owner, backend, bad)
    owner.refresh(); backend.jobs.pop()()
    assert not owner.state["session_id"] and owner.state["profile_confirmation_required"]
    assert owner.state["error"] == "invalid"
    owner.transport.capabilities.assert_not_called()


@pytest.mark.parametrize("action,value", [("start", "groove"), ("end", "active-server"), ("history", ""), ("timeline", "active-server"), ("search", {})])
def test_owner_witness_never_enables_writes_or_archive_intents(controller, action, value):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    owner.transport.start = Mock(); owner.transport.end = Mock()
    owner._launch(action, value)
    assert not backend.jobs
    owner.transport.start.assert_not_called(); owner.transport.end.assert_not_called()
    assert owner.state["error"] == "profile_required"


@pytest.mark.parametrize("field,value", [("device_token", "replacement"), ("ha_url", "http://other.invalid"), ("device_id", "other-device"), ("active_profile_id", "other-profile"), ("explicit_profile_id", "other-profile"), ("paired", False)])
def test_bootstrap_queue_and_display_are_fenced_to_original_binding(controller, field, value):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.refresh(); job = backend.jobs.pop()
    setattr(backend.cfg, field, value)
    job()
    assert not owner.state["session_id"] and not owner.state["moments"]
    owner.transport.active.assert_not_called()


@pytest.mark.parametrize("field,value", [("device_token", "replacement"), ("ha_url", "http://other.invalid"), ("device_id", "other-device"), ("active_profile_id", "other-profile"), ("explicit_profile_id", "other-profile"), ("paired", False)])
def test_bootstrap_visible_data_withdraws_even_before_next_gui_notification(controller, field, value):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    assert owner.state["session_id"]
    setattr(backend.cfg, field, value)
    assert not owner.state["session_id"] and not owner.state["moments"]
    assert not owner.state["playback"] and not owner.state["forecast_supported"]


@pytest.mark.parametrize("category", ["denied", "unpaired", "context_changed"])
def test_bootstrap_capability_denial_withdraws_prior_active_read(controller, category):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.transport.capabilities.side_effect = SessionError(category)
    owner.refresh(); backend.jobs.pop()()
    assert not owner.state["session_id"] and not owner.state["owner_read_only"]


def test_bootstrap_close_revokes_queued_read_without_network(controller):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.refresh(); job = backend.jobs.pop()
    owner.setForeground(False); job()
    owner.transport.active.assert_not_called()
    assert not owner.state["session_id"]


def test_bootstrap_refresh_revalidates_owner_and_empty_session_withdraws(controller):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    cleared = Mock(); owner.contextCleared.connect(cleared)
    _missing_metadata(owner, backend, "successor-profile", "successor-session")
    owner.refresh(); backend.jobs.pop()()
    assert owner.state["owner_profile_id"] == "successor-profile"
    assert owner.state["session_id"] == "successor-session" and cleared.call_count == 1
    owner.transport.active.return_value = {"success": True, "session": None}
    owner.refresh(); backend.jobs.pop()()
    assert not owner.state["session_id"] and not owner.state["owner_read_only"]
    assert backend.cfg.active_profile_id == backend.cfg.explicit_profile_id == ""


# The protected Apple/Core Profile-conversation read supplies actual personal
# admission even when legacy status supplies no Profile type/privacy metadata.
def _personal_owner(owner, backend):
    _missing_metadata(owner, backend)
    backend.cfg.active_profile_type = "household"  # Unknown Config default, not a server claim.
    backend.cfg.active_profile_privacy_mode = "shared"
    owner.transport.private_scope_owner.return_value = "profile-server"
    owner.transport.capabilities.return_value = {"success": True,
        "capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
        "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1}}


@pytest.mark.parametrize("mapped_locally", [False, True])
def test_archive_opens_without_first_loading_live_session(controller, mapped_locally):
    owner, backend = controller
    if not mapped_locally:
        _personal_owner(owner, backend)
    original_config = vars(backend.cfg).copy()
    owner.setViewActive(False)
    owner.transport.history = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2,
        "sessions": [], "next_cursor": None,
    })
    owner.loadHistory()
    if not mapped_locally:
        backend.jobs.pop(0)()
        owner.transport.private_scope_owner.assert_called_once()
        owner.transport.history.assert_not_called()
    backend.jobs.pop(0)()
    assert owner.state["history_loaded"]
    assert owner.state["error"] == ""
    binding = owner.transport.history.call_args.args[0]
    assert binding.resolved_profile_id == ("profile-a" if mapped_locally else "profile-server")
    owner.transport.active.assert_not_called()
    assert vars(backend.cfg) == original_config


def test_cold_archive_without_private_admission_does_not_read_history(controller):
    owner, backend = controller
    _missing_metadata(owner, backend)
    owner.transport.history = Mock()
    owner.loadHistory()
    backend.jobs.pop()()
    assert owner.state["error"] == "profile_required"
    assert not owner.state["history_loaded"]
    owner.transport.history.assert_not_called()


def test_personal_scope_enables_existing_private_functions_without_fake_config(controller):
    from djconnect_pi.session_transport import (
        private_binding_allowed,
        private_scope_allowed,
    )
    owner, backend = controller
    _personal_owner(owner, backend)
    before = vars(backend.cfg).copy()
    owner.refresh(); backend.jobs.pop()()
    state = owner.state
    assert not state["owner_read_only"] and not state["profile_confirmation_required"]
    assert state["owner_profile_id"] == "profile-server" and state["history_available"]
    assert state["composer_available"] and private_scope_allowed(owner)
    binding = owner.transport.binding()
    assert binding.profile_id == binding.resolved_profile_id == "profile-server"
    assert binding.private_authorized and private_binding_allowed(binding)
    assert binding.profile_type == binding.privacy_mode == ""  # No fabricated metadata.
    assert vars(backend.cfg) == before
    owner.transport.private_scope_owner.assert_called_once()


def test_personal_scope_without_runtime_shows_creation_and_binds_explicit_start(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.transport.active.return_value = {"success": True, "session": None}
    owner.transport.start = Mock()
    owner.refresh(); backend.jobs.pop()()
    assert owner.state["loaded"] and not owner.state["session_id"]
    assert not owner.state["profile_confirmation_required"] and owner.state["history_available"]
    owner.transport.start.assert_not_called()
    owner.start("groove"); backend.jobs.pop()()
    owner.transport.start.assert_called_once()
    assert owner.transport.start.call_args.args[0].profile_id == "profile-server"


@pytest.mark.parametrize(("start_error", "read_error", "recovered", "expected_error"), [
    ("", "", True, ""),
    ("uncertain", "", True, ""),
    ("uncertain", "", False, "uncertain"),
    ("uncertain", "offline", False, "uncertain"),
    ("uncertain", "denied", False, "denied"),
    ("denied", "", False, "denied"),
])
def test_session_started_requires_a_confirmed_local_start(controller, start_error, read_error, recovered, expected_error):
    owner, backend = controller
    opened = Mock()
    owner.sessionStarted.connect(opened)
    owner.transport.start = Mock()
    owner.transport.active.return_value = {"success": True, "session": {
        "session_id": "confirmed-start", "runtime_state": "active",
        "broadcast": {"session": {"session_id": "confirmed-start"}},
    }}
    owner.transport.timeline = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2,
        "session": {"session_id": "confirmed-start"}, "revision": "confirmed", "entries": [],
    })
    owner.refresh(); backend.jobs.pop()()
    opened.assert_not_called()
    owner.transport.active.reset_mock()
    if start_error:
        owner.transport.start.side_effect = SessionError(start_error)
    if not recovered:
        owner.transport.active.return_value = {"success": True, "session": None}
    if read_error:
        owner.transport.active.side_effect = SessionError(read_error)
    owner.start("groove"); backend.jobs.pop()()
    owner.transport.start.assert_called_once()
    assert owner.transport.active.call_count == (start_error != "denied")
    assert owner.state["error"] == expected_error
    if not recovered:
        opened.assert_not_called()
        return
    opened.assert_called_once_with("confirmed-start")
    owner.refresh(); backend.jobs.pop()()
    opened.assert_called_once_with("confirmed-start")


def test_current_session_in_start_receipt_does_not_require_a_second_runtime_read(controller):
    owner, backend = controller
    owner.transport.start = Mock(return_value={"success": True, "session": {
        "session_id": "acknowledged-start", "runtime_state": "active",
        "broadcast": {"session": {"session_id": "acknowledged-start"}},
    }})
    owner.transport.capabilities.return_value = {"success": True, "capabilities": {}, "contract_versions": {}}
    started = Mock()
    owner.sessionStarted.connect(started)

    owner.start("groove")
    backend.jobs.pop()()

    assert owner.state["session_id"] == "acknowledged-start"
    started.assert_called_once_with("acknowledged-start")
    owner.transport.active.assert_not_called()


def test_personal_scope_second_read_imports_only_existing_typed_flow(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    owner._read_conversation = Mock(return_value={"conversation": [], "retained_flow": []})
    owner.refresh(); backend.jobs.pop()()
    owner._read_conversation.assert_not_called()
    owner.refresh(); backend.jobs.pop()()
    owner._read_conversation.assert_called_once()
    assert owner._read_conversation.call_args.args[0].private_authorized
    assert owner.transport.private_scope_owner.call_count == 2
    assert owner.state["composer_available"]


def test_personal_scope_polls_keep_accepted_settings_in_flow(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    row = {"entry_id": "settings", "session_id": "active-server", "order": 1, "kind": "dj_moment",
           "moment_type": "session", "text": "Your mood is now Chill.",
           "archive_basis": "runtime_accepted_settings_v1", "historical_view_only": True,
           "current_display_allowed": False, "occurred_at": "2026-11-27T10:00:00Z",
           "retained_until": "2099-01-01T00:00:00Z"}
    owner.transport.timeline = Mock(return_value={
        "success": True, "schema_version": 2, "history_contract_version": 2,
        "session": {"session_id": "active-server"}, "revision": "r", "entries": [row],
    })
    owner.refresh(); backend.jobs.pop()()
    for _ in range(2):
        owner.poll(); backend.jobs.pop()()
        assert not owner.state["error"] and owner.state["session_id"] == "active-server"
        retained, = owner.state["retained_flow"]
        assert retained["text"] == row["text"] and retained["current_display_allowed"] is False

    # Future or malformed retained content must never hide a confirmed Runtime.
    row["archive_basis"] = "unknown_basis"
    owner.poll(); backend.jobs.pop()()
    assert not owner.state["error"] and owner.state["session_id"] == "active-server"
    assert not owner.state["retained_flow"]

    # Access and session-context errors must still withdraw the view.
    owner.transport.timeline.side_effect = SessionError("denied")
    owner.poll(); backend.jobs.pop()()
    assert owner.state["error"] == "denied" and not owner.state["session_id"]


def test_personal_scope_revocation_removes_private_views_and_late_binding(controller):
    from djconnect_pi.session_transport import private_scope_allowed
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    old = owner.transport.binding()
    owner._sessions = [{"session_id": "old-private"}]
    owner.transport.private_scope_owner.return_value = None
    owner.refresh(); backend.jobs.pop()()
    assert not private_scope_allowed(owner) and not owner.state["composer_available"]
    assert not owner.state["history_available"] and not owner.state["sessions"]
    assert owner.state["owner_read_only"] and owner.state["session_id"] == "active-server"
    assert old != owner.transport.binding()


def test_current_and_personal_owner_must_join_exactly(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.transport.private_scope_owner.return_value = "another-owner"
    owner.refresh(); backend.jobs.pop()()
    assert not owner.state["session_id"] and not owner.state["history_available"]
    assert owner.state["error"] == "context_changed"


@pytest.mark.parametrize("category", ["denied", "unpaired", "context_changed", "invalid", "offline"])
def test_failed_scope_read_never_becomes_private_admission(controller, category):
    from djconnect_pi.session_transport import private_scope_allowed
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.transport.private_scope_owner.side_effect = SessionError(category)
    owner.refresh(); backend.jobs.pop()()
    assert not private_scope_allowed(owner) and not owner.state["history_available"]
    assert not owner.state["session_id"]


def test_context_change_inside_scope_read_cannot_grant_successor(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    def changed(binding):
        backend.cfg.device_token = "successor"
        return "profile-server"
    owner.transport.private_scope_owner.side_effect = changed
    owner.refresh(); backend.jobs.pop()()
    assert not owner.state["session_id"] and not owner.state["history_available"]
    assert backend.cfg.active_profile_id == backend.cfg.explicit_profile_id == ""


@pytest.mark.parametrize("kind", ["household", "room", "guest", "kids", "party"])
def test_nonpersonal_legacy_metadata_does_not_grant_private_functions(controller, kind):
    from djconnect_pi.session_transport import private_scope_allowed
    owner, backend = controller
    backend.cfg.active_profile_type = kind
    assert not private_scope_allowed(owner)
    owner._session = {"session_id": "existing", "runtime_state": "active"}
    owner._caps = {"capabilities": {"session_conversation_history": True, "ask_dj_contextual_dialogue": True},
        "contract_versions": {"session_history_entries": 2, "ask_dj_contextual_dialogue": 1}}
    assert not owner.state["composer_available"]



def test_personal_scope_regrant_never_revives_an_older_binding(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    original = owner.transport.binding()
    owner.transport.private_scope_owner.return_value = None
    owner.refresh(); backend.jobs.pop()()
    withdrawn = owner.transport.binding()
    owner.transport.private_scope_owner.return_value = "profile-server"
    owner.refresh(); backend.jobs.pop()()
    successor = owner.transport.binding()
    assert original.profile_id == successor.profile_id and original.private_authorized and successor.private_authorized
    assert original.owner_epoch < withdrawn.owner_epoch < successor.owner_epoch
    assert original != successor


def test_raw_context_revocation_hides_all_private_models_without_gui_tick(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    owner._sessions = [{"session_id": "secret"}]
    owner._timeline = {"session": {"session_id": "secret"}, "entries": [{"text": "private"}]}
    owner._search = {"query": "private"}
    owner._retained_flow = [{"entry_id": "private"}]
    backend.cfg.device_token = "new-context"
    state = owner.state
    assert not state["sessions"] and not state["timeline"] and not state["search"]
    assert not state["retained_flow"] and not state["current_reply"] and not state["pending_question"]
    assert not state["session_id"] and not state["loaded"]



def test_current_idle_changes_at_the_deadline_even_if_the_headline_is_already_hidden(controller):
    from test_session_projection import live_fixture

    owner, backend = controller
    host = clock_fixture(owner)
    owner._session = live_fixture()
    wire = owner._session["broadcast"]
    wire["session"] = {"session_id": "s1", "runtime_state": "active"}
    wire["playback"] = {"state": "playing", "item_id": "different", "title": "Now",
                        "updated_at": "2026-10-20T00:00:00Z"}
    wire["dj_moments"][0]["playback_item_id"] = "previous"
    authority = wire["native_delivery"]
    authority["current_silence_moment_id"] = None
    authority["admissions"][0].update(display_expires_at="2026-10-20T00:00:03Z",
                                      active_flow_display_allowed=False)
    owner._expire()
    events = []
    owner.flowIdleHeaderAboutToChange.connect(lambda: events.append("about"))
    owner.changed.connect(lambda: events.append("changed"))
    assert not owner.screenState["current_moment_idle"] and not owner.screenState["moments"]
    host.tick = 3
    owner._expire()
    assert owner.screenState["current_moment_idle"]
    assert events == ["about", "changed"] and not backend.jobs
    owner._expire()
    assert events == ["about", "changed"]


def test_flow_native_join_falls_back_only_to_independently_retained_original_body(controller):
    from copy import deepcopy

    from test_session_projection import live_fixture
    owner, _ = controller
    host = clock_fixture(owner)
    session = live_fixture()
    grant = session["broadcast"]["native_delivery"]["admissions"][0]
    grant["display_expires_at"] = "2026-10-20T00:00:03Z"
    grant["source_expires_at"] = "2026-10-20T00:00:03Z"
    owner._session = session
    from djconnect_pi.session_history_view import live_presentations
    owner._moments = live_presentations(session, now=host.wall)
    row = {"entry_id": "retained", "session_id": "s1", "kind": "dj_moment", "moment_id": "m1", "text": "independent retained prose", "retained_until": "2026-10-20T00:00:05Z"}
    owner._retained_flow = [row]
    original = deepcopy(row)
    assert owner.state["moments"] and not owner.state["flow_rows"]
    assert owner.state["retained_flow"] == [original]
    host.tick = 4; owner._expire()
    assert not owner.state["moments"]
    assert owner.state["flow_rows"] == [{"bulletin": False, "contribution": original}]
    assert row == original
    host.tick = 6; owner._expire()
    assert not owner.state["moments"] and not owner.state["retained_flow"] and not owner.state["flow_rows"]


def test_raw_scope_withdrawal_masks_joined_presentation_as_well(controller):
    owner, backend = controller
    _personal_owner(owner, backend)
    owner.refresh(); backend.jobs.pop()()
    owner._retained_flow = [{"entry_id": "secret", "kind": "conversation_dj"}]
    assert owner.state["flow_rows"]
    backend.cfg.device_token = "changed"
    assert owner.state["flow_rows"] == []


@pytest.mark.parametrize("source", ["flow", "timeline"])
def test_withdrawn_entry_is_not_a_selected_question_target(controller, source):
    owner, _backend = controller
    owner._session = {"session_id": "s1"}
    row = {"session_id": "s1", "entry_id": "row-a", "retained_until": "9999-01-01T00:00:00Z"}
    owner._retained_flow = [row]
    owner._timeline = {"session": {"session_id": "s1"}, "entries": [row]}
    selected = {"kind": "selected_entry", "session_id": "s1", "entry_id": "row-a"}
    assert owner._entry_selection_valid(selected, source)
    row["state"] = "source_withdrawn"
    assert not owner._entry_selection_valid(selected, source)


def _content_delete_fixture(owner, monkeypatch):
    from test_session_content_delete import CAPS, preview
    from test_session_history_delete import OP

    from djconnect_pi import session_content_delete
    from djconnect_pi.session_projection import timestamp

    stamp = timestamp(preview(owner.transport.binding())["created_at"])
    monkeypatch.setattr(owner._clock, "now", lambda: stamp)
    monkeypatch.setattr(session_content_delete, "operation_id", lambda: OP)
    owner.setContentDeleteVisible(True)
    owner._caps = CAPS
    owner.transport.capabilities.return_value = CAPS
    owner._session = {"session_id": "saved"}
    owner._retained_flow = [{
        "session_id": "saved", "entry_id": "entry-original", "kind": "conversation_dj",
        "retained_until": "9999-01-01T00:00:00Z", "text": "private fixture",
    }]
    owner.transport.prepare_content_delete = Mock(return_value=preview(
        owner.transport.binding(), affected_moments=[{"session_id": "saved", "moment_id": "live"}]))
    owner.transport.delete_content = Mock(side_effect=SessionError("uncertain"))
    owner.transport.content_delete_status = Mock(return_value="completed")


@pytest.mark.parametrize("view_changes", [False, True])
def test_content_erasure_requires_confirmation_and_withdraws_only_after_original_receipt(controller, monkeypatch, view_changes):
    owner, backend = controller
    _content_delete_fixture(owner, monkeypatch)
    assert owner.beginContentDelete("entry", "saved", "entry-original")
    assert not owner.confirmContentDelete(1)
    backend.jobs.pop()()
    scope = owner.state["content_delete"]
    assert scope["status"] == "confirm"
    assert (scope["remove_entries"], scope["unavailable_entries"], scope["moments"]) == (1, 1, 1)
    original = owner._retained_flow.copy()
    assert owner.confirmContentDelete(scope["lease"])
    assert not owner.confirmContentDelete(scope["lease"])
    backend.jobs.pop()()
    assert owner.state["content_delete"]["status"] == "uncertain"
    assert owner._retained_flow == original
    owner.cancelContentDelete()
    assert not owner.beginContentDelete("entry", "saved", "entry-original")
    if view_changes:
        def completed_after_navigation(*_args):
            owner._view_epoch += 1
            return "completed"

        owner.transport.content_delete_status.side_effect = completed_after_navigation
    assert owner.checkContentDeleteStatus()
    backend.jobs.pop()()
    if view_changes:
        assert owner.state["content_delete"]["status"] == "readback"
        assert owner._retained_flow == original
        assert owner.checkContentDeleteStatus()
        assert not backend.jobs
    owner.transport.delete_content.assert_called_once()
    owner.transport.content_delete_status.assert_called_once()
    assert owner.transport.delete_content.call_args.args[1] is owner.transport.content_delete_status.call_args.args[1]
    assert owner.state["content_delete"]["status"] == "deleted"
    assert owner._retained_flow == []
    assert owner._without_withdrawn_entries(original) == []
    session = {"session_id": "saved", "broadcast": {"dj_moments": [{"moment_id": "live"}, {"moment_id": "other"}]}}
    assert owner._without_withdrawn_moments(session)["broadcast"]["dj_moments"] == [{"moment_id": "other"}]


def test_content_erasure_discards_prepared_scope_after_profile_switch(controller, monkeypatch):
    owner, backend = controller
    _content_delete_fixture(owner, monkeypatch)
    assert owner.beginContentDelete("entry", "saved", "entry-original")
    backend.jobs.pop()()
    lease = owner.state["content_delete"]["lease"]
    backend.cfg.active_profile_id = "profile-b"
    backend.cfg.explicit_profile_id = "profile-b"
    owner.invalidate()
    assert not owner.confirmContentDelete(lease)
    owner.transport.delete_content.assert_not_called()


@pytest.mark.parametrize("change", ["none", "expired", "queued_expiry", "withdrawn", "closed", "denied", "unlisted"])
def test_requested_moment_erasure_preserves_the_original_card_authority(controller, monkeypatch, change):
    from test_session_content_delete import preview

    owner, backend = controller
    _content_delete_fixture(owner, monkeypatch)
    owner._session["runtime_state"] = "active"
    owner._caps = {**owner._caps, "ask_dj_moments": {"available": True, "contract_version": 1,
                      "owner_only": True, "client_types": ["raspberry_pi"]}}
    control = owner.requestedMoments
    control._scope = control._current_scope()
    assert control._scope
    control._state = "accepted"
    control._operation = "original-request"
    control._card = {"moment_id": "original-moment"}
    control._deadline = control._card_expires_at = float("inf")
    target = {"kind": "moment", "session_id": "saved", "target_id": "original-moment"}
    owner.transport.prepare_content_delete.return_value = preview(
        owner.transport.binding(), target=target, unit=target, affected_moments=[] if change == "unlisted" else [
            {"session_id": "saved", "moment_id": "original-moment"}])
    assert not owner.beginRequestedMomentDelete("saved", "other-moment")
    assert not owner.beginRequestedMomentDelete("different-session", "original-moment")
    assert owner.beginRequestedMomentDelete("saved", "original-moment")
    if change == "denied":
        owner.transport.prepare_content_delete.side_effect = SessionError("denied")
    backend.jobs.pop()()
    owner.transport.prepare_content_delete.assert_called_once_with(owner.transport.binding(), target)
    review = owner.state["content_delete"]
    owner.transport.delete_content.assert_not_called()
    if change in {"denied", "unlisted"}:
        assert review["status"] == "failed"
        assert not review["lease"]
        return
    assert review["status"] == "confirm"
    if change == "expired":
        control._card_expires_at = 0
    elif change == "withdrawn":
        owner._withdrawn_content_scope = owner._content_withdrawal_scope()
        owner._withdrawn_moments.add(("saved", "original-moment"))
    elif change == "closed":
        # A regular live inventory copy cannot authorize the old card's confirmation.
        owner._moments = [{"moment_id": "original-moment"}]
        control.close()
    if change in {"expired", "withdrawn", "closed"}:
        assert not owner.confirmContentDelete(review["lease"])
        owner.transport.delete_content.assert_not_called()
        return
    assert owner.confirmContentDelete(review["lease"])
    if change == "queued_expiry":
        control._card_expires_at = 0
        backend.jobs.pop()()
        owner.transport.delete_content.assert_not_called()
        assert owner.state["content_delete"]["status"] == "failed"
        return
    backend.jobs.pop()()
    assert control.presentation["card"]["moment_id"] == "original-moment"
    assert owner.checkContentDeleteStatus()
    backend.jobs.pop()()
    assert not control.presentation
    owner.transport.delete_content.assert_called_once()
    assert owner.transport.content_delete_status.call_args.args[1] is owner.transport.delete_content.call_args.args[1]


@pytest.fixture
def vibecast_sender(controller):
    owner, backend = controller
    owner._session = {"session_id": "vibe-session", "runtime_state": "active"}
    owner._caps = {"session_broadcast": {"paired_display_admission": {
        "supported": True, "version": 1, "owner_authentication": "paired_device_bearer",
        "owner_context_path": "/api/djconnect/v1/display/owner/context",
        "entry_path": "/djconnect/vibecast/display", "owner_client_types": ["ios", "macos", "raspberry_pi"],
    }}}
    responses = {
        "context": {"session_id": "vibe-session", "issuer_epoch": "e" * 43,
                    "route_trust": "paired_owner_response",
                    "display_entry_url": "https://display.djconnect.dev/djconnect/vibecast/display"},
        "resolve": {"issuer_epoch": "e" * 43, "claim_id": "c" * 43,
                    "browser_generation": "b" * 43, "expires_in": 120},
        "approve": {"session_id": "vibe-session", "state": "approved", "display_id": "d" * 43,
                    "share_id": "s" * 43, "share_generation": 1, "share_expires_in": 7199},
        "revoke": {},
    }

    def dispatch(_binding, action, _payload, *, timeout=None):
        return {"success": True, "contract_version": 1, **responses[action]}

    owner.transport.display_owner = Mock(side_effect=dispatch)
    owner.transport.end = Mock()
    return owner, backend, responses


def attach_vibecast_observation(responses, *, revision=1, slot="live", expires=100):
    display = {"display_id": "d" * 43, "share_id": "s" * 43, "connection_generation": 1}
    status = {"version": 1, "observation_revision": revision, "displays": [display] if slot == "live" else [],
              "screen_slot": {"version": 1, "state": slot}}
    if slot in ("live", "reserved"):
        status["screen_slot"]["display"] = {**display, "connection_generation": int(slot == "live")}
    responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=expires, live_display_status=status)
    return status


def set_vibecast_runtime_fixture(owner, backend):
    backend.cfg.ha_url = "https://fixture.invalid"
    owner.transport.active.return_value = {"success": True, "session": {
        **owner._session, "broadcast": {"session": {"session_id": owner._session["session_id"]}},
    }}
    owner.transport.capabilities.return_value = {"success": True, **owner._caps}


def test_vibecast_distinguishes_an_unavailable_screen_from_an_expired_status(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses, slot="unavailable")
    assert owner.openVibeCast()
    backend.jobs.pop()()

    before = owner.state["vibecast"]
    assert before["has_share"] and not before["can_select_screen"]
    assert not before["screen_status_unknown"]
    assert owner._vibecast._display_status_timer.isActive()

    clock[0] += 4
    after = owner.state["vibecast"]
    assert after["has_share"] and not after["can_select_screen"]
    assert after["screen_status_unknown"]


def test_vibecast_remote_changes_party_for_the_confirmed_share(vibecast_sender):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    responses["context"].update(live=False, view={"mode": "flow"})
    policy = {"information": False, "requests": "disabled", "max_pending": 4, "screen_focus": False}

    def exchange(binding, action, session_id, share_id, *, timeout=None, **change):
        assert binding == owner.transport.binding()
        assert session_id == owner._session["session_id"] and share_id == "s" * 43
        if action == "configure":
            policy.update(change["policy"])
        return {"success": True, "contract_version": 1, "policy": policy.copy(),
                "view": {"mode": "flow", "dynamics": 0.4}}

    owner.transport.vibecast_owner = Mock(side_effect=exchange)
    assert owner.openVibeCast()
    backend.jobs.pop(0)()
    assert owner.state["vibecast"]["remote"] == {"party": False, "mode": "flow", "dynamics": 0.4}

    assert owner.setVibeCastParty(True)
    backend.jobs.pop(0)()
    assert owner.state["vibecast"]["remote"]["party"] is True
    assert owner.state["vibecast"]["remote_notice"] == ""
    assert [call.args[1] for call in owner.transport.vibecast_owner.call_args_list] == [
        "context", "context", "configure", "context",
    ]
    assert policy == {"information": True, "requests": "auto_queue", "max_pending": 4, "screen_focus": False}


def test_vibecast_remote_writes_view_and_dynamics_only_after_confirming_the_share(vibecast_sender):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    responses["context"].update(live=False, view={"mode": "flow"})
    view = {"mode": "flow", "dynamics": 0.4}

    def exchange(_binding, action, _session_id, _share_id, **change):
        if action == "presentation":
            view.update(change)
        return {"success": True, "contract_version": 1, "view": view.copy(), "policy": {
            "information": False, "requests": "disabled", "max_pending": 3, "screen_focus": False,
        }}

    owner.transport.vibecast_owner = Mock(side_effect=exchange)
    assert owner.openVibeCast()
    backend.jobs.pop(0)()
    assert owner.setVibeCastView("vibescape")
    backend.jobs.pop(0)()
    assert owner.state["vibecast"]["remote"]["mode"] == "vibescape"
    assert owner.setVibeCastDynamics(0.82)
    while backend.jobs:
        backend.jobs.pop(0)()
    assert owner.state["vibecast"]["remote"]["dynamics"] == 0.82
    writes = [call.kwargs for call in owner.transport.vibecast_owner.call_args_list if call.args[1] == "presentation"]
    assert writes == [{"mode": "vibescape"}, {"mode": "vibescape", "dynamics": 0.82}]


@pytest.mark.parametrize("scope_changed", [False, True])
def test_vibecast_remote_uses_dynamics_from_the_same_local_vibescape_visit(vibecast_sender, scope_changed):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    responses["context"].update(live=False, view={"mode": "flow"})
    view = {"mode": "flow", "dynamics": 0.4}

    def exchange(_binding, action, _session_id, _share_id, **change):
        if action == "presentation":
            view.update(change)
        return {"success": True, "contract_version": 1, "view": view.copy(), "policy": {
            "information": False, "requests": "disabled", "max_pending": 3, "screen_focus": False,
        }}

    owner.transport.vibecast_owner = Mock(side_effect=exchange)
    owner.setVibeCastVisit(True)
    backend.jobs.pop(0)()
    owner.commitVibeCastVisitDynamics(0.82)
    assert not backend.jobs and view == {"mode": "flow", "dynamics": 0.4}
    owner.setVibeCastVisit(False)
    if scope_changed:
        owner._owner_epoch += 1
    assert owner.openVibeCast()
    backend.jobs.pop(0)()
    assert owner.setVibeCastView("vibescape")
    while backend.jobs:
        backend.jobs.pop(0)()
    writes = [call.kwargs for call in owner.transport.vibecast_owner.call_args_list if call.args[1] == "presentation"]
    assert writes == [{"mode": "vibescape"} if scope_changed else {"mode": "vibescape", "dynamics": 0.82}]
    assert owner.state["vibecast"]["remote"]["dynamics"] == (0.4 if scope_changed else 0.82)


@pytest.mark.parametrize("failure", ["share_replaced", "timeout"])
def test_vibecast_remote_withdraws_controls_without_replaying_a_write(vibecast_sender, failure):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    responses["context"].update(live=False, view={"mode": "flow"})

    def exchange(_binding, action, _session_id, _share_id, **change):
        if action == "configure":
            raise SessionError("uncertain")
        return {"success": True, "contract_version": 1, "view": {"mode": "flow", "dynamics": 0.4}, "policy": {
            "information": False, "requests": "disabled", "max_pending": 3, "screen_focus": False,
        }}

    owner.transport.vibecast_owner = Mock(side_effect=exchange)
    assert owner.openVibeCast()
    backend.jobs.pop(0)()
    assert owner.setVibeCastParty(True)
    if failure == "share_replaced":
        responses["context"].update(share_id="n" * 43, share_generation=2)
    backend.jobs.pop(0)()
    assert not owner.state["vibecast"]["can_edit_remote"]
    assert owner.state["vibecast"]["remote"] == {}
    expected = "share_changed" if failure == "share_replaced" else "uncertain"
    assert owner.state["vibecast"]["remote_notice"] == expected
    assert not owner.setVibeCastParty(True)
    writes = [call for call in owner.transport.vibecast_owner.call_args_list if call.args[1] == "configure"]
    assert len(writes) == (0 if failure == "share_replaced" else 1)


@pytest.mark.parametrize("transition", ["same_share", "flow_on_tv", "share_replaced", "visit_closed", "offline"])
def test_vibescape_visit_only_changes_dynamics_of_its_confirmed_tv_share(vibecast_sender, transition):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    mode = "flow" if transition == "flow_on_tv" else "vibescape"
    responses["context"].update(live=False, view={"mode": mode})
    view = {"mode": mode, "dynamics": 0.4}

    def exchange(_binding, action, _session_id, share_id, **change):
        assert share_id == "s" * 43
        if action == "presentation":
            view.update(change)
        return {"success": True, "contract_version": 1, "view": view.copy(), "policy": {
            "information": False, "requests": "disabled", "max_pending": 3, "screen_focus": False,
        }}

    owner.transport.vibecast_owner = Mock(side_effect=exchange)
    owner.setVibeCastVisit(True)
    backend.jobs.pop(0)()
    assert owner.vibeCastVisitDynamics == (-1.0 if transition == "flow_on_tv" else 0.4)
    owner.commitVibeCastVisitDynamics(0.82)
    if transition == "share_replaced":
        responses["context"].update(share_id="n" * 43, share_generation=2)
    elif transition == "visit_closed":
        owner.setVibeCastVisit(False)
    elif transition == "offline":
        owner._connection_offline = True
    while backend.jobs:
        backend.jobs.pop(0)()
    expected = transition == "same_share"
    writes = [call.kwargs for call in owner.transport.vibecast_owner.call_args_list if call.args[1] == "presentation"]
    assert writes == ([{"mode": "vibescape", "dynamics": 0.82}] if expected else [])
    assert owner.vibeCastVisitDynamics == (0.82 if expected else -1.0)
    if transition == "offline":
        owner._connection_offline = False
        assert owner.vibeCastVisitDynamics == 0.4 and not owner._vibecast.visit_running
    assert not owner.state["vibecast"]["open"]


@pytest.mark.parametrize("first_outcome", ["confirmed", "uncertain"])
def test_vibescape_visit_sends_the_latest_dynamics_only_after_a_confirmed_write(vibecast_sender, first_outcome):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    responses["context"].update(live=False, view={"mode": "vibescape"})
    view = {"mode": "vibescape", "dynamics": 0.4}
    writes = []

    def exchange(_binding, action, _session_id, _share_id, **change):
        if action == "presentation":
            writes.append(change)
            if first_outcome == "uncertain":
                raise SessionError("uncertain")
            view.update(change)
        return {"success": True, "contract_version": 1, "view": view.copy(), "policy": {
            "information": False, "requests": "disabled", "max_pending": 3, "screen_focus": False,
        }}

    owner.transport.vibecast_owner = Mock(side_effect=exchange)
    owner.setVibeCastVisit(True)
    backend.jobs.pop(0)()
    owner.commitVibeCastVisitDynamics(0.61)
    owner.commitVibeCastVisitDynamics(0.72)
    owner.commitVibeCastVisitDynamics(0.86)
    assert len(backend.jobs) == 1 and owner.vibeCastVisitDynamics == -1
    backend.jobs.pop(0)()
    if first_outcome == "confirmed":
        assert len(backend.jobs) == 1 and owner.vibeCastVisitDynamics == -1
        backend.jobs.pop(0)()
        assert owner.vibeCastVisitDynamics == 0.86
        assert writes == [{"mode": "vibescape", "dynamics": 0.61}, {"mode": "vibescape", "dynamics": 0.86}]
    else:
        assert owner.vibeCastVisitDynamics == 0.4
        assert writes == [{"mode": "vibescape", "dynamics": 0.61}]
    assert not backend.jobs


def test_vibecast_toolbar_reuses_runtime_refresh_and_keeps_readback_out_of_the_dialog(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    finished = Mock()
    owner.runtimeRefreshFinished.connect(finished)
    owner.refresh(True)
    backend.jobs.pop()()
    finished.assert_called_once_with(True)
    assert len(backend.jobs) == 1 and not owner.state["vibecast"]["display_active"]
    owner.refresh()
    backend.jobs.pop()()
    assert len(backend.jobs) == 1
    clock[0] += 1
    backend.jobs.pop()()
    state = owner.state["vibecast"]
    assert state["display_active"] and not state["open"] and not state["has_share"] and not state["can_disconnect_display"]
    assert not owner.disconnectVibeCastDisplay() and not owner.stopVibeCast()
    assert owner.transport.display_owner.call_args.args[1:] == ("context", {"session_id": "vibe-session"})
    assert owner.transport.display_owner.call_args.kwargs == {"timeout": (1, 2)}
    clock[0] += 2
    owner.refresh()
    backend.jobs.pop()()
    assert not backend.jobs
    clock[0] += 1
    assert not owner.state["vibecast"]["display_active"]
    owner.refresh()
    backend.jobs.pop()()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["display_active"]  # Repeated revision never renews it.


@pytest.mark.parametrize("change", ["profile", "device", "session", "visibility", "offline", "open_panel"])
def test_queued_toolbar_read_is_withdrawn_with_its_original_scope(vibecast_sender, change):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    owner.refresh()
    backend.jobs.pop()()
    read = backend.jobs.pop()
    if change == "profile":
        backend.cfg.active_profile_id = "different-profile"
    elif change == "device":
        backend.cfg.device_id = "djconnect-raspberry-pi-other"
    elif change == "session":
        owner._session["session_id"] = "other-session"
    elif change == "visibility":
        owner.setViewActive(False)
        owner.setViewActive(True)
    elif change == "offline":
        owner._connection_offline = True
        owner.changed.emit()
        owner._connection_offline = False
    elif change == "open_panel":
        assert owner.openVibeCast()
        backend.jobs.pop()()
        assert owner.state["vibecast"]["can_stop_screen"]
    read()
    if change == "open_panel":
        owner.transport.display_owner.assert_called_once()
        assert owner.state["vibecast"]["can_stop_screen"]
    else:
        owner.transport.display_owner.assert_not_called()
        assert not owner.state["vibecast"]["display_active"]


@pytest.mark.parametrize("gap", ["pending", "offline_read", "omitted", "stale", "untrusted", "stale_replacement"])
def test_vibecast_keeps_confirmed_code_entry_without_extending_lookup_authority(vibecast_sender, monkeypatch, gap):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, slot="available")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    first = owner.state["vibecast"]
    assert first["can_select_screen"] and first["can_enter_code"]

    clock[0] += 3.2
    owner._vibecast.refresh_dialog_status()
    assert len(backend.jobs) == 1
    pending = owner.state["vibecast"]
    assert pending["open"] and pending["can_enter_code"] and not pending["can_select_screen"]
    assert not owner.resolveVibeCastCode("012345")

    transport = owner.transport.display_owner
    original = transport.side_effect
    if gap == "offline_read":
        transport.side_effect = SessionError("offline")
    elif gap == "omitted":
        responses["context"].pop("live_display_status")
    elif gap == "untrusted":
        responses["context"]["route_trust"] = "untrusted"
    elif gap == "stale_replacement":
        responses["context"].update(share_id="n" * 43, share_generation=2)
    if gap != "pending":
        backend.jobs.pop()()
        view = owner.state["vibecast"]
        assert view["open"] and view["can_enter_code"] and not view["can_select_screen"]
        assert not owner.resolveVibeCastCode("012345")
    transport.side_effect = original
    responses["context"].update(route_trust="paired_owner_response", share_id="s" * 43, share_generation=1)
    attach_vibecast_observation(responses, revision=2, slot="available")
    clock[0] += 3.2
    owner._vibecast.refresh_dialog_status()
    backend.jobs.pop()()
    view = owner.state["vibecast"]
    assert view["can_enter_code"] and view["can_select_screen"]
    assert all(call.args[1] == "context" for call in transport.call_args_list)


@pytest.mark.parametrize("transition", ["unavailable", "owner_epoch", "denied", "switched_share", "expired_share", "offline"])
def test_vibecast_retires_confirmed_code_entry_on_authoritative_withdrawal(vibecast_sender, monkeypatch, transition):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, slot="available", expires=1 if transition == "expired_share" else 60)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["can_enter_code"]
    clock[0] += 3.2
    if transition == "owner_epoch":
        owner._owner_epoch += 1
        owner.changed.emit()
    elif transition == "offline":
        owner._connection_offline = True
        owner.changed.emit()
    elif transition != "expired_share":
        if transition == "denied":
            owner.transport.display_owner.side_effect = SessionError("denied")
        else:
            attach_vibecast_observation(responses, revision=2,
                                        slot="unavailable" if transition == "unavailable" else "available")
            if transition == "switched_share":
                responses["context"].update(share_id="n" * 43, share_generation=2)
        owner._vibecast.refresh_dialog_status()
        backend.jobs.pop()()
    view = owner.state["vibecast"]
    assert not view["can_enter_code"]
    assert view["open"] is (transition in {"unavailable", "expired_share", "offline"})
    assert not owner.resolveVibeCastCode("012345")
    assert all(call.args[1] == "context" for call in owner.transport.display_owner.call_args_list)


def test_vibecast_does_not_show_code_entry_without_initial_authoritative_slot(vibecast_sender):
    owner, backend, responses = vibecast_sender
    observation = attach_vibecast_observation(responses, slot="available")
    observation.pop("screen_slot")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    view = owner.state["vibecast"]
    assert view["screen_status_unknown"] and not view["can_enter_code"] and not view["can_select_screen"]
    assert not owner.resolveVibeCastCode("012345")


def test_vibecast_initial_response_past_observation_deadline_cannot_open_code_entry(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, slot="available")
    original = owner.transport.display_owner.side_effect

    def late_response(*args, **kwargs):
        clock[0] += 3.2
        return original(*args, **kwargs)

    owner.transport.display_owner.side_effect = late_response
    assert owner.openVibeCast()
    backend.jobs.pop()()
    view = owner.state["vibecast"]
    assert view["screen_status_unknown"] and not view["can_enter_code"] and not view["can_select_screen"]
    assert not owner.resolveVibeCastCode("012345")


def test_vibecast_toolbar_read_failure_preserves_runtime_refresh_and_never_retries(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    owner.refresh()
    backend.jobs.pop()()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["display_active"]
    clock[0] += 3
    finished = Mock()
    owner.runtimeRefreshFinished.connect(finished)
    owner.transport.display_owner.side_effect = SessionError("uncertain")
    owner.refresh(True)
    backend.jobs.pop()()
    finished.assert_called_once_with(True)
    backend.jobs.pop()()
    assert owner.state["session_id"] == "vibe-session" and not owner.state["vibecast"]["display_active"]
    assert not owner.state["error"] and not backend.jobs
    assert owner.transport.display_owner.call_count == 2


def test_vibecast_toolbar_read_cannot_resurrect_the_confirmed_stop_after_dialog_close(vibecast_sender):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    attach_vibecast_observation(responses)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, revision=2)
    responses["revoke"]["observation_revision"] = 3
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "display_stopped"
    owner.closeVibeCast()
    owner.refresh()
    backend.jobs.pop()()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["display_active"]


@pytest.mark.parametrize("change", [None, "reserved", "missing", "foreign_share", "contradiction", "duplicate"])
def test_vibecast_toolbar_requires_a_consistent_live_display_readback(vibecast_sender, change):
    owner, backend, responses = vibecast_sender
    observation = attach_vibecast_observation(responses, slot="reserved" if change == "reserved" else "live")
    if change == "missing":
        responses["context"].pop("live_display_status")
    elif change == "foreign_share":
        observation["displays"][0]["share_id"] = "x" * 43
        observation["screen_slot"]["display"]["share_id"] = "x" * 43
    elif change == "contradiction":
        observation["screen_slot"]["display"]["connection_generation"] = 2
    elif change == "duplicate":
        observation["displays"].append(observation["displays"][0].copy())
    assert owner.openVibeCast()
    backend.jobs.pop()()
    state = owner.state["vibecast"]
    assert state["has_share"] and not state["has_display"]
    assert state["display_active"] is (change is None)
    owner.transport.display_owner.assert_called_once()


def test_vibecast_toolbar_expires_and_rejects_old_readback(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, expires=1)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["display_active"]
    clock[0] += 1
    assert not owner.state["vibecast"]["display_active"]
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["display_active"]
    attach_vibecast_observation(responses, revision=2)
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["display_active"]
    clock[0] += 3
    assert not owner.state["vibecast"]["display_active"]


@pytest.mark.parametrize("change", ["close", "profile", "session", "offline", "read_error", "no_display", "stop"])
def test_vibecast_toolbar_withdraws_the_active_state(vibecast_sender, change):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["display_active"]
    if change == "close":
        owner.closeVibeCast()
    elif change == "profile":
        backend.cfg.active_profile_id = "profile-b"
    elif change == "session":
        owner._session["session_id"] = "other-session"
    elif change == "offline":
        owner._connection_offline = True
        owner.changed.emit()
        owner._connection_offline = False
    elif change == "read_error":
        owner.transport.display_owner.side_effect = SessionError("https_required")
        owner.refreshVibeCast()
        backend.jobs.pop()()
    elif change == "no_display":
        attach_vibecast_observation(responses, revision=2, slot="available")
        owner.refreshVibeCast()
        backend.jobs.pop()()
    elif change == "stop":
        attach_vibecast_observation(responses, revision=2)
        assert owner.stopVibeCast()
        backend.jobs.pop()()
    assert not owner.state["vibecast"]["display_active"]


def test_vibecast_disconnect_live_display_uses_exact_fresh_generation_and_confirmed_revision(vibecast_sender):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    state = owner.state["vibecast"]
    assert state["can_stop_screen"] and state["can_disconnect_display"] and not state["has_display"]
    assert owner.disconnectVibeCastDisplay()
    assert not owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, revision=2)
    responses["revoke"]["observation_revision"] = 3
    backend.jobs.pop()()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context", "revoke"]
    assert owner.transport.display_owner.call_args.args[2] == {
        "session_id": "vibe-session", "share_id": "s" * 43, "display_id": "d" * 43,
        "issuer_epoch": "e" * 43, "connection_generation": 1,
    }
    state = owner.state["vibecast"]
    assert state["status"] == "display_stopped" and state["has_share"] and not state["can_disconnect_display"]
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_disconnect_display"]
    owner.transport.end.assert_not_called()


def test_vibecast_disconnects_a_reservation_and_waits_for_paired_screen_availability(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, slot="reserved")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    state = owner.state["vibecast"]
    assert state["can_stop_screen"] and not state["display_active"]
    assert owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, revision=2, slot="reserved")
    responses["revoke"]["observation_revision"] = 3
    backend.jobs.pop()()
    assert owner.transport.display_owner.call_args.args[1:] == ("revoke", {
        "session_id": "vibe-session", "share_id": "s" * 43, "display_id": "d" * 43,
        "issuer_epoch": "e" * 43, "connection_generation": 0,
    })
    assert owner.state["vibecast"]["has_share"] and not owner.state["vibecast"]["can_select_screen"]
    attach_vibecast_observation(responses, revision=3, slot="available")
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_select_screen"]
    attach_vibecast_observation(responses, revision=4, slot="available")
    clock[0] += 3
    owner._vibecast.refresh_dialog_status()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["can_select_screen"] and not owner.state["vibecast"]["can_stop_screen"]
    owner.transport.end.assert_not_called()


@pytest.mark.parametrize("status_in_flight", [False, True])
def test_vibecast_checks_the_screen_immediately_after_a_confirmed_disconnect(vibecast_sender, monkeypatch, status_in_flight):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: 10.0)
    attach_vibecast_observation(responses)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    attach_vibecast_observation(responses, revision=2)
    owner._vibecast.refresh_dialog_status()
    status_read = backend.jobs.pop()
    if not status_in_flight:
        status_read()

    assert owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, revision=3)
    responses["revoke"]["observation_revision"] = 4
    backend.jobs.pop()()
    if status_in_flight:
        assert not backend.jobs
        status_read()
    assert len(backend.jobs) == 1
    assert not owner.state["vibecast"]["can_select_screen"]

    attach_vibecast_observation(responses, revision=5, slot="available")
    last_call_count = owner.transport.display_owner.call_count
    backend.jobs.pop()()
    assert owner.state["vibecast"]["can_select_screen"]
    assert owner.transport.display_owner.call_count == last_call_count + 1
    assert owner.transport.display_owner.call_args.args[1] == "context"
    assert not backend.jobs


def test_vibecast_does_not_stop_a_reservation_that_connected_since_the_user_selected_it(vibecast_sender):
    owner, backend, responses = vibecast_sender
    observed = attach_vibecast_observation(responses, slot="reserved")
    observed["screen_slot"]["display"]["connection_generation"] = 1
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, revision=2, slot="live")
    backend.jobs.pop()()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context"]


@pytest.mark.parametrize("change", ["expiry", "profile", "issuer", "share", "generation", "disappeared", "old_revision"])
def test_vibecast_disconnect_live_target_has_no_fallback_after_revalidation_changes(vibecast_sender, monkeypatch, change):
    owner, backend, responses = vibecast_sender
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, revision=3)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.disconnectVibeCastDisplay()
    rechecked = attach_vibecast_observation(responses, revision=4)
    if change == "expiry":
        clock[0] += 3
    elif change == "profile":
        backend.cfg.active_profile_id = "different-profile"
    elif change == "issuer":
        responses["context"]["issuer_epoch"] = "x" * 43
    elif change == "share":
        responses["context"]["share_generation"] = 2
    elif change == "generation":
        rechecked["displays"][0]["connection_generation"] = 2
        rechecked["screen_slot"]["display"]["connection_generation"] = 2
    elif change == "disappeared":
        attach_vibecast_observation(responses, revision=4, slot="available")
    elif change == "old_revision":
        rechecked["observation_revision"] = 2
    backend.jobs.pop()()
    assert all(call.args[1] == "context" for call in owner.transport.display_owner.call_args_list)
    assert not owner.state["vibecast"]["can_disconnect_display"]


@pytest.mark.parametrize("ack", [{}, {"observation_revision": 2}, {"observation_revision": "3"}])
def test_vibecast_disconnect_live_requires_a_newer_ack_before_reporting_success(vibecast_sender, ack):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, revision=2)
    responses["revoke"] = ack
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "uncertain"
    assert not owner.disconnectVibeCastDisplay()
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_disconnect_display"]
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == [
        "context", "context", "revoke", "context",
    ]


def test_vibecast_legacy_receipt_cannot_disconnect_when_readback_upgrades_to_live_status(vibecast_sender):
    owner, backend, responses = vibecast_sender
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["can_select_screen"]
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    assert owner.approveVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["can_disconnect_display"]
    assert owner.disconnectVibeCastDisplay()
    attach_vibecast_observation(responses, slot="reserved")
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_disconnect_display"]
    assert all(call.args[1] != "revoke" for call in owner.transport.display_owner.call_args_list)


@pytest.mark.parametrize("language", ["en", "nl", "de", "fr", "es"])
@pytest.mark.parametrize("live", [False, True])
def test_vibecast_lookup_approve_and_stop_are_distinct_from_session_end(vibecast_sender, language, live):
    owner, backend, responses = vibecast_sender
    backend.cfg.language = language
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert not owner.resolveVibeCastCode("12345")
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context", "resolve"]
    assert owner.state["vibecast"]["status"] == "confirm"
    assert "012345" not in str(owner.state["vibecast"])
    responses["approve"]["share_expires_in"] = 14399
    assert owner.approveVibeCast(live)
    assert not owner.approveVibeCast()
    backend.jobs.pop()()
    approved = owner.transport.display_owner.call_args.args
    assert not owner.state["vibecast"]["display_active"]
    assert approved[1] == "approve"
    assert approved[2] == {
        "session_id": "vibe-session", "issuer_epoch": "e" * 43, "claim_id": "c" * 43,
        "browser_generation": "b" * 43, "code": "012345",
        "share": {"mode": "create", "consent": True, "lifetime_seconds": 14400, "language": language, "live": live},
    }
    responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=14399)
    assert owner.stopVibeCast()
    backend.jobs.pop()()
    assert owner.transport.display_owner.call_args.args[1:] == (
        "revoke", {"session_id": "vibe-session", "share_id": "s" * 43},
    )
    assert owner.state["vibecast"]["status"] == "stopped"
    assert owner.state["session_id"] == "vibe-session"
    owner.transport.end.assert_not_called()


@pytest.mark.parametrize("slot", ["live", "reserved", "unavailable", "missing"])
def test_vibecast_does_not_offer_code_without_an_available_screen(vibecast_sender, slot):
    owner, backend, responses = vibecast_sender
    observation = attach_vibecast_observation(responses, slot="unavailable" if slot == "missing" else slot)
    if slot == "missing":
        del observation["screen_slot"]
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_select_screen"]
    assert not owner.resolveVibeCastCode("012345")
    assert not backend.jobs


@pytest.mark.parametrize("step", ["resolve", "approve"])
def test_vibecast_revalidates_screen_availability_before_an_action(vibecast_sender, step):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses, slot="available")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["can_select_screen"]
    assert owner.resolveVibeCastCode("012345")
    if step == "approve":
        attach_vibecast_observation(responses, revision=2, slot="available")
        backend.jobs.pop()()
        assert owner.approveVibeCast()
    calls = owner.transport.display_owner.call_count
    attach_vibecast_observation(responses, revision=3, slot="reserved")
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "screen_unavailable"
    assert not owner.state["vibecast"]["can_select_screen"]
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list[calls:]] == ["context"]


def test_vibecast_old_screen_observation_cannot_restore_selection_after_reopen(vibecast_sender):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses, revision=3, slot="reserved")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_select_screen"]
    owner.closeVibeCast()
    attach_vibecast_observation(responses, revision=3, slot="available")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["can_select_screen"]
    assert not owner.resolveVibeCastCode("012345")


@pytest.mark.parametrize("step", ["resolve", "approve"])
def test_vibecast_does_not_dispatch_against_an_older_available_observation(vibecast_sender, step):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses, revision=2, slot="available")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.resolveVibeCastCode("012345")
    if step == "approve":
        attach_vibecast_observation(responses, revision=3, slot="available")
        backend.jobs.pop()()
        assert owner.approveVibeCast()
    calls = owner.transport.display_owner.call_count
    attach_vibecast_observation(responses, revision=1, slot="available")
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "screen_unavailable"
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list[calls:]] == ["context"]


@pytest.mark.parametrize("transition", ["profile", "foreground", "session", "closed", "expired", "capability", "offline"])
def test_vibecast_never_dispatches_approval_after_losing_original_scope(vibecast_sender, transition):
    owner, backend, _ = vibecast_sender
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    if transition == "expired":
        owner._vibecast.expire_claim()
        assert not owner.approveVibeCast()
    else:
        assert owner.approveVibeCast()
        approve = backend.jobs.pop()
        if transition == "profile":
            backend.cfg.active_profile_id = "other"
        elif transition == "foreground":
            owner.setForeground(False)
        elif transition == "session":
            owner._session["session_id"] = "different"
        elif transition == "closed":
            owner.closeVibeCast()
        elif transition == "capability":
            owner._caps = {}
        elif transition == "offline":
            owner._connection_offline = True
            owner.changed.emit()
        approve()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context", "resolve"]


def test_vibecast_offline_allows_status_read_but_blocks_lookup_and_stop(vibecast_sender):
    owner, backend, responses = vibecast_sender
    attach_vibecast_observation(responses)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    owner._connection_offline = True
    owner.changed.emit()

    assert not owner.resolveVibeCastCode("012345")
    assert not owner.stopVibeCast()
    assert not owner.disconnectVibeCastDisplay()
    assert not backend.jobs

    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context"]
    assert not owner.state["vibecast"]["display_active"]


def test_open_vibecast_passively_updates_live_display_without_consuming_confirmation(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    set_vibecast_runtime_fixture(owner, backend)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    attach_vibecast_observation(responses, slot="available")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.resolveVibeCastCode("012345")
    attach_vibecast_observation(responses, revision=2, slot="available")
    backend.jobs.pop()()
    sender = owner._vibecast
    confirmation = sender.claim
    assert confirmation and sender.status == "confirm"
    assert sender._dialog_status_timer.isActive()

    attach_vibecast_observation(responses, revision=3)
    clock[0] += 3
    sender.refresh_dialog_status()
    sender.refresh_dialog_status()
    assert len(backend.jobs) == 1 and not sender.running
    backend.jobs.pop()()
    assert owner.state["vibecast"]["display_active"]
    assert not owner.state["vibecast"]["can_select_screen"]
    assert sender.claim is confirmation and sender.status == "confirm"
    assert owner.transport.display_owner.call_args.args[1] == "context"
    assert owner.transport.display_owner.call_args.kwargs == {"timeout": (1, 2)}

    attach_vibecast_observation(responses, revision=4, slot="available")
    clock[0] += 3
    sender.refresh_dialog_status()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["display_active"]
    assert owner.state["vibecast"]["can_select_screen"]
    assert sender.claim is confirmation and sender.status == "confirm"

    clock[0] += 3
    sender.refresh_dialog_status()
    before = owner.transport.display_owner.call_count
    owner.closeVibeCast()
    backend.jobs.pop()()
    assert not sender._dialog_status_timer.isActive()
    assert owner.transport.display_owner.call_count == before


@pytest.mark.parametrize("pending_confirmation", [False, True])
def test_vibecast_can_stop_all_from_sender_without_local_display_receipt(vibecast_sender, pending_confirmation):
    owner, backend, responses = vibecast_sender
    responses["context"].update(share_id="s" * 43, share_generation=2, expires_in=240)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["has_share"]
    assert not owner.state["vibecast"]["has_display"]

    if pending_confirmation:
        assert owner.resolveVibeCastCode("012345")
        backend.jobs.pop()()
        assert owner.state["vibecast"]["status"] == "confirm"

    assert owner.stopVibeCast()
    assert not owner.approveVibeCast()
    backend.jobs.pop()()
    assert owner.transport.display_owner.call_args.args[1:] == (
        "revoke", {"session_id": "vibe-session", "share_id": "s" * 43},
    )
    assert owner.state["vibecast"]["status"] == "stopped"
    assert not owner.state["vibecast"]["has_share"]
    assert not owner.approveVibeCast()
    owner.transport.end.assert_not_called()


@pytest.mark.parametrize("replacement", [False, True])
def test_vibecast_stop_reads_new_share_without_replaying(vibecast_sender, replacement):
    owner, backend, responses = vibecast_sender
    context = responses["context"]
    context.update(share_id="s" * 43, share_generation=1, expires_in=240)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    if replacement:
        context.update(share_id="r" * 43, share_generation=2)
    else:
        for field in ("share_id", "share_generation", "expires_in"):
            context.pop(field)

    assert owner.stopVibeCast()
    backend.jobs.pop()()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context"]
    assert owner.state["vibecast"]["status"] == "share_changed"
    assert owner.state["vibecast"]["has_share"] is replacement
    assert owner.stopVibeCast() is replacement
    if replacement:
        backend.jobs.pop()()
        assert owner.transport.display_owner.call_args.args[1:] == (
            "revoke", {"session_id": "vibe-session", "share_id": "r" * 43},
        )
    owner.transport.end.assert_not_called()


@pytest.mark.parametrize("code_found", [False, True])
def test_vibecast_lookup_notices_share_started_by_another_sender(vibecast_sender, code_found):
    owner, backend, responses = vibecast_sender
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert not owner.state["vibecast"]["has_share"]
    responses["context"].update(share_id="s" * 43, share_generation=2, expires_in=240)
    responses["resolve"]["success"] = code_found

    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    assert owner.state["vibecast"]["has_share"]
    assert owner.state["vibecast"]["status"] == ("confirm" if code_found else "lookup_failed")
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context", "context", "resolve"]
    if code_found:
        responses["approve"].update(share_generation=2, share_expires_in=239)
        assert owner.approveVibeCast(True)
        backend.jobs.pop()()
        assert owner.transport.display_owner.call_args.args[2]["share"] == {
            "mode": "existing", "share_id": "s" * 43, "share_generation": 2,
        }


@pytest.mark.parametrize("change", [None, "expired", "generation"])
def test_vibecast_disconnect_targets_only_last_approved_display(vibecast_sender, monkeypatch, change):
    owner, backend, responses = vibecast_sender
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert not owner.disconnectVibeCastDisplay()
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    assert owner.approveVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["has_display"]

    responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=7199)
    assert owner.disconnectVibeCastDisplay()
    if change == "generation":
        responses["context"]["share_generation"] = 2
    elif change == "expired":
        deadline = owner._vibecast.context.display_receipt[1]
        monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: deadline)
    backend.jobs.pop()()
    writes = [call.args[2] for call in owner.transport.display_owner.call_args_list if call.args[1] == "revoke"]
    if change is None:
        assert writes == [{"session_id": "vibe-session", "share_id": "s" * 43, "display_id": "d" * 43}]
        assert owner.state["vibecast"]["status"] == "display_stopped"
        assert owner.state["vibecast"]["has_share"]
    else:
        assert writes == []
    assert not owner.state["vibecast"]["has_display"]
    assert not owner.disconnectVibeCastDisplay()
    owner.transport.end.assert_not_called()


@pytest.mark.parametrize("entry_url", [
    None,
    "http://display.djconnect.dev/djconnect/vibecast/display",
    "https://display.djconnect.dev:443/djconnect/vibecast/display",
    "https://display.djconnect.dev/djconnect/vibecast/display?redirect=other",
    "https://display.djconnect.dev/djconnect/vibecast",
    "https://display.local/djconnect/vibecast/display",
    "https://127.0.0.1/djconnect/vibecast/display",
])
def test_vibecast_requires_canonical_external_display_route(vibecast_sender, entry_url):
    owner, backend, responses = vibecast_sender
    responses["context"]["display_entry_url"] = entry_url
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "failed"
    assert not owner.resolveVibeCastCode("012345")
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == ["context"]


@pytest.mark.parametrize("action", ["approve", "revoke"])
def test_vibecast_refuses_mutation_when_display_origin_changes(vibecast_sender, action):
    owner, backend, responses = vibecast_sender
    if action == "revoke":
        responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=7199)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    if action == "approve":
        assert owner.resolveVibeCastCode("012345")
        backend.jobs.pop()()
        assert owner.approveVibeCast()
    else:
        assert owner.stopVibeCast()

    responses["context"]["display_entry_url"] = "https://other.djconnect.dev/djconnect/vibecast/display"
    backend.jobs.pop()()
    calls = [call.args[1] for call in owner.transport.display_owner.call_args_list]
    assert calls == (["context", "context", "resolve", "context"] if action == "approve" else ["context", "context"])
    assert owner.state["vibecast"]["status"] == "failed"


def test_vibecast_explains_missing_https_without_starting_a_share(vibecast_sender):
    owner, backend, _ = vibecast_sender
    owner.transport.display_owner.side_effect = SessionError("https_required")
    assert owner.openVibeCast()
    backend.jobs.pop()()
    state = owner.state["vibecast"]
    assert state["status"] == "https_required"
    assert state["open"] and not state["has_share"] and not state["has_display"]
    assert not owner.resolveVibeCastCode("012345")
    owner.transport.display_owner.assert_called_once()


def test_vibecast_lookup_can_retry_after_rejection_or_expiry(vibecast_sender):
    owner, backend, responses = vibecast_sender
    assert owner.openVibeCast()
    backend.jobs.pop()()
    responses["resolve"]["success"] = False
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "lookup_failed"
    assert not owner.approveVibeCast()

    responses["resolve"]["success"] = True
    assert owner.resolveVibeCastCode("123456")
    backend.jobs.pop()()
    owner._vibecast.expire_claim()
    assert owner.state["vibecast"]["status"] == "expired"
    assert not owner.approveVibeCast()
    assert owner.resolveVibeCastCode("234567")
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "confirm"
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == [
        "context", "context", "resolve", "context", "resolve", "context", "resolve",
    ]


def test_vibecast_uncertain_revoke_uses_status_read_instead_of_replay(vibecast_sender):
    owner, backend, responses = vibecast_sender
    responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=7199)
    assert owner.openVibeCast()
    backend.jobs.pop()()
    dispatch = owner.transport.display_owner.side_effect

    def lost_reply(binding, action, payload):
        if action == "revoke":
            for field in ("share_id", "share_generation", "expires_in"):
                responses["context"].pop(field)
            raise SessionError("uncertain")
        return dispatch(binding, action, payload)

    owner.transport.display_owner.side_effect = lost_reply
    assert owner.stopVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "uncertain"
    assert not owner.stopVibeCast()
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "ready"
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == [
        "context", "context", "revoke", "context",
    ]
    owner.transport.end.assert_not_called()


@pytest.mark.parametrize("phase", ["context", "approve"])
def test_vibecast_approval_respects_original_code_deadline(vibecast_sender, monkeypatch, phase):
    owner, backend, _ = vibecast_sender
    clock = [100.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    dispatch = owner.transport.display_owner.side_effect

    def delayed_reply(binding, action, payload):
        if action == phase:
            clock[0] = 220.0
        return dispatch(binding, action, payload)

    owner.transport.display_owner.side_effect = delayed_reply
    assert owner.approveVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == ("expired" if phase == "context" else "uncertain")
    assert not owner.state["vibecast"]["has_display"]
    assert not owner.approveVibeCast()
    calls = [call.args[1] for call in owner.transport.display_owner.call_args_list]
    assert calls.count("approve") == (0 if phase == "context" else 1)


def test_vibecast_approval_does_not_extend_original_share_deadline(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=1)
    clock = [100.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    clock[0] = 101.0
    responses["context"]["expires_in"] = 5
    assert owner.approveVibeCast()
    backend.jobs.pop()()
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == [
        "context", "context", "resolve", "context",
    ]
    assert owner.state["vibecast"]["status"] == "failed"


def test_vibecast_sharing_countdown_updates_locally_without_extending_the_share(vibecast_sender, monkeypatch):
    owner, backend, responses = vibecast_sender
    backend.cfg.language = "nl"
    responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=3661)
    clock = [10.0]
    monkeypatch.setattr("djconnect_pi.session_vibecast.time.monotonic", lambda: clock[0])
    sender = owner._vibecast
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["share_remaining"] == "1 u 1 min"
    assert sender._share_timer.isActive() and sender._share_timer.interval() == 1001

    clock[0] += 2
    calls = owner.transport.display_owner.call_count
    sender.refresh_share_countdown()
    assert owner.state["vibecast"]["share_remaining"] == "1 u"
    assert owner.transport.display_owner.call_count == calls and not backend.jobs

    responses["context"]["expires_in"] = 7200
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["share_remaining"] == "1 u"
    clock[0] += 3600
    sender.refresh_share_countdown()
    assert owner.state["vibecast"]["share_remaining"] == "Minder dan 1 min"
    clock[0] += 59
    sender.refresh_share_countdown()
    state = owner.state["vibecast"]
    assert state["share_remaining"] == "" and not sender._share_timer.isActive()
    assert not state["has_share"] and state["status"] == "stopped"
    assert not owner.stopVibeCast()


def test_vibecast_uncertain_approval_uses_status_read_instead_of_replay(vibecast_sender):
    owner, backend, responses = vibecast_sender
    assert owner.openVibeCast()
    backend.jobs.pop()()
    assert owner.resolveVibeCastCode("012345")
    backend.jobs.pop()()
    dispatch = owner.transport.display_owner.side_effect

    def lost_reply(binding, action, payload):
        if action == "approve":
            responses["context"].update(share_id="s" * 43, share_generation=1, expires_in=7199)
            raise SessionError("uncertain")
        return dispatch(binding, action, payload)

    owner.transport.display_owner.side_effect = lost_reply
    assert owner.approveVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "uncertain"
    assert not owner.approveVibeCast()
    owner.refreshVibeCast()
    backend.jobs.pop()()
    assert owner.state["vibecast"]["status"] == "active"
    assert [call.args[1] for call in owner.transport.display_owner.call_args_list] == [
        "context", "context", "resolve", "context", "approve", "context",
    ]


@pytest.mark.parametrize(("entry_count", "different_revision"), [(30, False), (61, False), (61, True), (420, False)])
def test_flow_loads_a_larger_authorized_tail_without_opening_saved_history(controller, entry_count, different_revision):
    owner, backend = controller
    clock = SimpleNamespace(now=1893455999)  # One second before the newest row expires.
    owner._clock = SimpleNamespace(now=lambda: clock.now)
    session = {"session_id": "s", "runtime_state": "active", "broadcast": {"session": {"session_id": "s"}}}
    owner.transport.active.return_value = {"success": True, "session": session}

    def tail(binding, sid, *, limit=20, window="tail", cursor=""):
        assert sid == "s"
        start = max(1, entry_count + 1 - limit) if window == "tail" else int(cursor or 1)
        stop = min(entry_count + 1, start + limit)
        next_cursor = str(stop) if window is None and stop <= entry_count else None
        return {"success": True, "schema_version": 2, "history_contract_version": 2,
                "session": {"session_id": sid}, "revision": "different" if window is None and different_revision else "r",
                "next_cursor": next_cursor,
                "window": window, "coverage": "bounded_saved_entry_window" if window else "saved_entries_only",
                "window_limit": limit,
                "scan_complete": limit >= entry_count, "entries": [
                    {"entry_id": f"entry-{i}", "session_id": sid, "order": i, "kind": "dj_silence",
                     "text": None, "speech_available": False, "historical_view_only": True,
                     "current_display_allowed": False, "occurred_at": "2026-11-09T00:00:00Z",
                     "retained_until": "2030-01-01T00:00:00Z" if i == entry_count else "2099-01-01T00:00:00Z"}
                    for i in range(start, stop)]}

    owner.transport.timeline = Mock(side_effect=tail)
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state["flow_more"] and len(owner.state["flow_rows"]) == 20
    assert not owner.state["flow_history_hint"]
    owner.expandFlow("wrong-session")
    assert not backend.jobs
    owner.expandFlow("s")
    backend.jobs.pop()()
    assert len(owner.state["flow_rows"]) == min(50, entry_count)
    assert owner.state["flow_more"] == (entry_count > 50)
    assert not owner.state["timeline"]
    assert owner.state["flow_history_hint"] == (entry_count > 50)
    with patch.object(owner, "openEntry", side_effect=lambda *_: owner._set_running(99, "open_entry")) as open_entry:
        assert not owner.continueFlowHistory("wrong-session")
        assert owner.continueFlowHistory("s") == (entry_count > 50)
        if entry_count > 50:
            open_entry.assert_called_once_with("s", f"entry-{entry_count + 1 - 50}")
        else:
            open_entry.assert_not_called()
    owner._set_running()
    owner.expandFlow("s")
    if entry_count > 50:
        backend.jobs.pop()()
    full_flow = 50 < entry_count <= 250 and not different_revision
    expected_count = entry_count if full_flow else min(50, entry_count)
    assert len(owner.state["flow_rows"]) == expected_count
    assert owner.state["flow_more"] == different_revision
    assert owner.state["flow_retry_earlier"] == different_revision
    assert not owner.state["timeline"]
    assert not backend.jobs
    owner.refresh()
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {"limit": 50}
    assert len(owner.state["flow_rows"]) == expected_count
    assert owner.state["flow_retry_earlier"] == different_revision
    expected_rows = owner.state["flow_rows"]
    expected_window = owner._flow_window
    owner.transport.timeline.side_effect = SessionError("offline")
    owner.refresh()
    backend.jobs.pop()()
    assert owner.state["flow_read_failed"] and owner.state["flow_rows"] == expected_rows
    assert owner._flow_window == expected_window
    owner.transport.timeline.side_effect = tail
    owner.refresh()
    backend.jobs.pop()()
    assert not owner.state["flow_read_failed"] and owner.state["flow_rows"] == expected_rows
    clock.now += 2
    owner.transport.timeline.side_effect = SessionError("offline")
    owner.refresh()
    backend.jobs.pop()()
    assert len(owner.state["flow_rows"]) == expected_count - 1
    assert not any(row["entry_id"] == f"entry-{entry_count}" for row in owner.state["retained_flow"])

    new_session = {"session_id": "new", "runtime_state": "active",
                   "broadcast": {"session": {"session_id": "new"}}}
    owner.transport.active.return_value = {"success": True, "session": new_session}
    owner.transport.timeline.side_effect = SessionError("offline")
    owner.refresh()
    backend.jobs.pop()()
    assert owner.transport.timeline.call_args.kwargs == {}
    assert owner.state["session_id"] == "new" and not owner.state["flow_rows"]
    assert owner.state["flow_read_failed"] and owner._flow_window is None
    assert not owner.state["flow_history_hint"]
    assert not owner.state["flow_retry_earlier"]
