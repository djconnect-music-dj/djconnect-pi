"""Qt adapter for Profile-bound Session state; all private data stays in RAM."""
from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from math import ceil, isfinite
from threading import Event, Thread
from time import monotonic
from unicodedata import combining, normalize
from uuid import uuid4

from PySide6.QtCore import (
    Property,
    QDateTime,
    QLocale,
    QObject,
    Qt,
    QTimer,
    Signal,
    Slot,
)

from .config import effective_session_refresh_seconds, save_config
from .expiry_clock import ExpiryClock
from .i18n import (
    format_archive_duration,
    format_duration_minutes,
    locale_for_language,
    translate,
)
from .moment_speaker import MomentSpeaker
from .music_canvas import MusicCanvas
from .persona_reaction import PersonaReaction
from .requested_moments import RequestedMoments
from .session_artwork import MomentImages
from .session_artwork_prepare import ArtworkPreparation
from .session_content_delete_control import ContentDeleteControl
from .session_current_reply import (
    current_catalogue_reply,
    current_forecast_reply,
    current_previous_track_reply,
    current_queue_reply,
    current_reply,
    forecast_queue_notice,
    frozen_playback_offer,
    moment_reference,
    observed_queue_offer,
    previous_track_observation,
    previous_track_reference,
    refresh_moment_reference,
    reply_playback_offer,
    reply_valid,
)
from .session_flow_before import (
    FLOW_PAGE_LIMIT,
    FlowWindow,
    decode_after,
    decode_before,
    decode_forward_anchor,
    supports_flow_after,
    supports_flow_before,
)
from .session_for_you import (
    ForYouCard,
    decode_for_you,
    for_you_manual_supported,
    for_you_supported,
)
from .session_forecast import ForecastReceiver, forecast_supported
from .session_forecast import projection as forecast_projection
from .session_forecast_image import ForecastImages
from .session_history_delete_control import HistoryDeleteControl
from .session_history_summary import archive_session_summary, saved_session_summary
from .session_history_view import (
    accepted_question,
    ask_dj_context_entry,
    confirmed_question_entry,
    contribution_question,
    conversation_entries,
    demo_search_body,
    demo_search_matches,
    flow_contributions,
    live_presentations,
    opened_entry,
    page_cursor,
    presented_history,
    retained_contribution_preview,
    search_page,
)
from .session_horizon_preview import HorizonPreview, HorizonPreviewArtwork
from .session_live_impression_photo import FlowImpressionImages, SavedImpressionImages
from .session_playback_artwork import PlaybackArtwork
from .session_playback_control import PlaybackControl
from .session_projection import (
    active_session,
    history_page,
    moment_insight_palette,
    requested_moment_provenance,
    session_current_idle,
    session_persona_observation,
    session_playback,
    text,
    timestamp,
    track_insight_summary_key,
    track_insight_verified_credit,
)
from .session_retained_artwork import RetainedEntryArtwork
from .session_transport import (
    ASK_DJ_AGENT_UNAVAILABLE,
    HISTORY_TEMPORARY_UNAVAILABLE,
    SessionBinding,
    SessionError,
    SessionTransport,
    identifier,
    private_binding_allowed,
    private_scope_allowed,
    session_profile_id,
)
from .session_vibecast import VibeCastSender
from .shared_settings import CHOICES

_HISTORY_READ_ACTIONS = frozenset({
    "history", "history_more", "history_refresh", "timeline", "timeline_refresh", "timeline_page",
    "timeline_previous", "timeline_extend", "search", "search_more", "search_refresh", "open_entry",
})
_CONNECTION_READ_ACTIONS = _HISTORY_READ_ACTIONS | {"refresh", "archive_search"}
_FORECAST_REFRESH_LEAD_SECONDS = 5
_ARCHIVE_BACK_REUSE_SECONDS = 15
_ARCHIVE_BACK_REUSE_MAX_ROWS = 24
_ARCHIVE_BACK_HEADER_FIELDS = (
    "session_id", "lifecycle_status", "created_at", "started_at", "ended_at", "interrupted_at",
    "revision", "read_only", "_history_deadline", "_archive_search_deadline",
)


@lru_cache(maxsize=1)
def _session_locale(language: str) -> QLocale:
    return QLocale(locale_for_language(language))


def _saved_end_timestamp(session):
    end_value = session.get("ended_at")
    if not end_value and session.get("lifecycle_status") == "INTERRUPTED":
        end_value = session.get("interrupted_at")
    return timestamp(end_value)


def _archive_search_text(value):
    return "".join(char for char in normalize("NFKD", value.casefold()) if not combining(char))


def _conversation_draft_text(body, displayed_text):
    if not body or displayed_text != body:
        return ""
    prompt = body.strip()
    # Qt TextField's limit is measured in UTF-16 code units.
    return prompt if len(prompt.encode("utf-16-le", errors="surrogatepass")) // 2 <= 4000 else ""


def _conversation_request_observed(rows, request_id):
    return any(row["kind"] in ("conversation_user", "conversation_dj") and row.get("client_message_id") == request_id
               for row in rows)


def _conversation_answer_observed(rows, request_id, now):
    return any(row["role"] == "assistant" and row.get("client_message_id") == request_id
               and row["text"].strip() and (timestamp(row.get("retained_until")) or 0) > now
               for row in rows)


def _conversation_question_entry(rows, request_id, now):
    return next((row["entry_id"] for row in rows if row["role"] == "user" and row.get("input_type") == "text"
                 and row.get("client_message_id") == request_id and row["text"].strip()
                 and (timestamp(row.get("retained_until")) or 0) > now), "")


class SessionController(QObject):
    changed = Signal()
    refreshingChanged = Signal()
    connectionReadChanged = Signal()
    playbackArtworkChanged = Signal()
    artworkPlaybackPresentationChanged = Signal()
    playbackProgressChanged = Signal()
    playbackVolumeRejectionChanged = Signal()
    retainedEntryArtworkChanged = Signal()
    forecastImageChanged = Signal()
    horizonArtworkChanged = Signal()
    forecastImageAboutToChange = Signal()
    artworkChanged = Signal()
    flowImpressionPhotoChanged = Signal()
    savedImpressionPhotoChanged = Signal()
    artworkAboutToChange = Signal()
    flowIdleHeaderAboutToChange = Signal()
    flowExpansionAboutToChange = Signal()
    flowRowsChanged = Signal()
    _olderFlowReady = Signal(object, object, object)
    newCurrentContribution = Signal()
    entryOpened = Signal()
    askDjEntryOpenFailed = Signal(str, str)
    questionConfirmed = Signal(str)
    currentReplyReady = Signal()
    pendingQuestionReady = Signal()
    searchUpdated = Signal()
    historyUpdated = Signal()
    archiveRefreshFinished = Signal(bool)
    runtimeRefreshFinished = Signal(bool)
    sessionStarted = Signal(str)
    savedRefreshFinished = Signal(bool)
    archiveInvalidated = Signal()
    archivePositioned = Signal(str, float)
    timelineUpdated = Signal(str)
    timelinePositioned = Signal(str, float)
    selectionInvalidated = Signal()
    contentWithdrawn = Signal(object)
    contextCleared = Signal()
    ownerScopeChanged = Signal()
    momentInsightChanged = Signal()
    personaReactionChanged = Signal()
    momentSpeakerChanged = Signal()
    forYouChanged = Signal()
    _forYouReady = Signal(object, object, object)
    _forYouOpenReady = Signal(object, object)
    _momentInsightReady = Signal(object, object, object)
    _ready = Signal(object)
    _pairedBroadcast = Signal(object, str)

    def __init__(self, backend, *, view_active=True):
        super().__init__(backend)
        self.backend = backend
        self._demo_preferences = {"mood": "groove", "presence": "balanced", "persona": "home_dj"}
        self._paired_ws = getattr(getattr(backend, "client", None), "paired_websocket", None)
        self.transport = SessionTransport(lambda: backend.cfg, owner_scope=self._owner_scope,
            paired_websocket=self._paired_ws, active_session_id=self.active_session_id)
        self._broadcast_scope = None
        self._broadcast_stop = None
        self._clock = ExpiryClock()
        self._for_you = ForYouCard()
        self._for_you_presentation = {}
        self._for_you_visit = None
        self._for_you_loading = False
        self._for_you_entry = False
        self._foreground = True
        self._view_active = view_active
        self._contribution_wake_scope = None
        self._contribution_wake_at = float("-inf")
        self._session = {}
        self._bootstrap_binding = None
        self._bootstrap_owner = ""
        self._bootstrap_private = False
        self._owner_epoch = 0
        self._forecast = ForecastReceiver()
        self._horizon_preview = HorizonPreview()
        self._forecast_dirty = False
        self._forecast_visible = False
        self._forecast_refresh_attempt = None
        self._forecast_refresh_after = 0.0
        self._moments = []
        self._flow_idle_observation = (None, None)
        self._moment_insight = None
        self._conversation = []
        self._retained_flow = []
        self._flow_read_failed = False
        self._flow_confirmed_empty = False
        self._flow_retry_earlier = False
        self._flow_started_at = ""
        self._flow_window = None
        self._flow_revision = ""
        self._flow_tail_bounds = None
        self._flow_reader_visible = False
        self._flow_reader = None
        self._flow_page_pending = None
        self._incomplete_flow_limit = 0
        self._demo_flow = []
        self._demo_archives = {}
        self._flow_notification = None
        self._pending_question = {}
        self._unconfirmed_question = None
        self._question_review_generation = 0
        self._reply_feedback = None
        self._pending_question_binding = None
        self._current_reply = {}
        self._current_reply_binding = None
        self._current_reply_dirty = False
        self._question_reference = {}
        self._selection = {}
        self._selected_moment_reference = {}
        self._selection_source = "timeline"
        self._question_status = ""
        self._question_receipt = {}
        self._reply_playback = {}
        self._reply_playback_deadlines = {}
        self._reply_playback_busy = ""
        self._sessions = []
        self._archive_binding = None
        self._archive_summary_binding = None
        self._history_dirty = False
        self._history_selection_dirty = False
        self._timeline = {}
        self._saved_timeline_binding = None
        self._saved_summary_binding = None
        self._timeline_trail = []
        self._error = ""
        self._connection_offline = False
        self._saved_open_retry = None
        self._saved_reading_positions = {}
        self._serial = 0
        self._running = 0
        self._running_action = ""
        self._passive_runtime_poll = False
        self._background_refresh = False
        self._question_running = 0
        self._question_epoch = 0
        self._last_current_read = 0
        self._last_runtime_read = None
        self._reconcile_question = False
        self._caps = {}
        self._music_canvas = MusicCanvas(self)
        self._requested_moments = RequestedMoments(self)
        # A scope change can close the Moment while QML is evaluating screenState.
        self._requested_moments.flowVisibilityChanged.connect(self.changed.emit, Qt.ConnectionType.QueuedConnection)
        self._loaded = False
        self._history_loaded = False
        self._history_cursor = ""
        self._history_pages = 1
        self._history_start = ""
        self._history_scope = None
        self._history_before = None
        self._history_trail = []
        self._history_reset = False
        self._search = {}
        self._archive_search = {}
        self._archive_search_context = None
        self._view_epoch = getattr(self, "_view_epoch", 0) + 1
        self._forecast_images = ForecastImages(self)
        self._forecast_images.changed.connect(self.forecastImageChanged.emit)
        self._forecast_images.aboutToChange.connect(self.forecastImageAboutToChange.emit)
        self.changed.connect(self._forecast_images.sync)
        self._moment_images = MomentImages(self)
        self._moment_images.changed.connect(self.artworkChanged.emit)
        self._moment_images.aboutToChange.connect(self.artworkAboutToChange.emit)
        self.changed.connect(self._moment_images.sync)
        self._flow_impression_images = FlowImpressionImages(self)
        self._flow_impression_images.changed.connect(self.flowImpressionPhotoChanged.emit)
        self.changed.connect(self._flow_impression_images.sync)
        self._saved_impression_images = SavedImpressionImages(self)
        self._saved_impression_images.changed.connect(self.savedImpressionPhotoChanged.emit)
        self.changed.connect(self._saved_impression_images.sync)
        self._playback_artwork = PlaybackArtwork(self)
        self._playback_artwork.changed.connect(self.playbackArtworkChanged.emit)
        self.changed.connect(self._playback_artwork.sync)
        self._horizon_artwork = HorizonPreviewArtwork(self)
        self._horizon_artwork.changed.connect(self.horizonArtworkChanged.emit)
        self.changed.connect(self._horizon_artwork.sync)
        self._retained_entry_artwork = RetainedEntryArtwork(self)
        self._retained_entry_artwork.changed.connect(self.retainedEntryArtworkChanged.emit)
        self._retained_entry_artwork.changed.connect(self.artworkChanged.emit)
        self._retained_entry_artwork.aboutToChange.connect(self.artworkAboutToChange.emit)
        self.changed.connect(self._retained_entry_artwork.sync)
        self._artwork_prepare = ArtworkPreparation(self)
        self.changed.connect(self._artwork_prepare.sync)
        self._playback_control = PlaybackControl(self)
        self._playback_control.progressChanged.connect(self.playbackProgressChanged.emit)
        self._playback_control.artworkPresentationChanged.connect(self.artworkPlaybackPresentationChanged.emit)
        self.changed.connect(self._playback_control.sync_progress)
        self.changed.connect(self._playback_control.sync_artwork_presentation)
        for attribute in ("playingChanged", "outputDeviceChanged", "trackInsightPlaybackItemChanged",
                          "backendAvailableChanged", "settingsChanged"):
            signal = getattr(self.backend, attribute, None)
            if signal is not None:
                signal.connect(self._playback_control.sync_progress)
                signal.connect(self._playback_control.sync_artwork_presentation)
        self._playback_control.volumeRejectionChanged.connect(self.playbackVolumeRejectionChanged.emit)
        self.changed.connect(self._playback_control.sync)
        self._archive_delete = HistoryDeleteControl(self)
        self.changed.connect(self._archive_delete.sync)
        self.contextCleared.connect(self._archive_delete.hide)
        self._content_delete = ContentDeleteControl(self)
        self._vibecast = VibeCastSender(self)
        self.changed.connect(self._vibecast.sync)
        self.contextCleared.connect(self._vibecast.hide)
        self._persona_reaction = PersonaReaction(self)
        self._persona_reaction.changed.connect(self.personaReactionChanged.emit)
        self._moment_speaker = MomentSpeaker(self)
        self._moment_speaker.changed.connect(self.momentSpeakerChanged.emit)
        self._requested_moments.changed.connect(self._moment_speaker.changed.emit)
        self._withdrawn_content_scope = None
        self._withdrawn_moments = set()
        self._withdrawn_entries = {}
        self.changed.connect(self._content_delete.sync)
        self.changed.connect(self._reconcile_flow_reader)
        self.changed.connect(self._notify_flow_rows)
        self._olderFlowReady.connect(self._finish_flow_page)
        self.contextCleared.connect(self._content_delete.cancel)
        self._ready.connect(self._apply)
        self._forYouReady.connect(self._finish_for_you)
        self._forYouOpenReady.connect(self._finish_for_you_open)
        self.changed.connect(self._update_for_you_presentation)
        if hasattr(backend, "askDjChanged"):
            backend.askDjChanged.connect(self._update_for_you_presentation)
        self._pairedBroadcast.connect(self._apply_paired_broadcast)
        self.changed.connect(self._sync_paired_broadcast)
        backend.settingsChanged.connect(self._sync_paired_broadcast)
        self._momentInsightReady.connect(self._apply_moment_insight)
        self.changed.connect(self._reconcile_moment_insight)
        self._moment_insight_timer = QTimer(self)
        self._moment_insight_timer.setSingleShot(True)
        self._moment_insight_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._moment_insight_timer.timeout.connect(self._reconcile_moment_insight)
        backend.demoModeChanged.connect(self._demo_changed)
        # Deferred visibility notifications must die with their QObject owner.
        self._visibility_notify = QTimer(self)
        self._visibility_notify.setSingleShot(True)
        self._visibility_notify.setInterval(0)
        self._visibility_notify.timeout.connect(self.changed.emit)
        self._deadline_timer = QTimer(self)
        self._deadline_timer.setInterval(1000)
        self._deadline_timer.timeout.connect(self._on_deadline_tick)
        self._deadline_timer.start()

    def _bootstrap_current(self):
        try:
            return (self._foreground and self._bootstrap_binding is not None
                and self._bootstrap_binding == SessionBinding.capture(self.backend.cfg)
                and bool(self._bootstrap_owner))
        except SessionError:
            return False

    def scope_context(self):
        current = self._bootstrap_current()
        return (self._bootstrap_owner if current else "",
                self._bootstrap_private if current else False, self._owner_epoch)

    def _owner_scope(self):
        if self._bootstrap_current():
            return self._bootstrap_owner, self._bootstrap_private, self._owner_epoch
        return None

    def _runtime_header(self):
        bootstrap = self._bootstrap_current()
        revoked = self._bootstrap_binding is not None and not bootstrap
        session = {} if revoked else self._session
        return {
            "session_id": session.get("session_id", ""),
            "owner_read_only": bootstrap and not self._bootstrap_private,
            "owner_epoch": self._owner_epoch if bootstrap else 0,
            "owner_profile_id": self._bootstrap_owner if bootstrap else session_profile_id(self.backend.cfg),
            "runtime_state": session.get("runtime_state", ""),
            "forecast_supported": (session.get("session_id") == "demo-session" and session.get("runtime_state") == "active")
                if self.backend.demoMode else not revoked and forecast_supported(session, self._caps),
            "mood": session.get("selected_mood", ""),
            "vibescape_persona": session_persona_observation(session, demo=self.backend.demoMode),
            "profile_confirmation_required": not (bool(session_profile_id(self.backend.cfg)) or bootstrap),
        }, session, revoked

    @Property("QVariantMap", notify=changed)
    def runtimeHeader(self):
        return self._runtime_header()[0]

    @Property("QVariantMap", notify=changed)
    def state(self):
        return self._state(full_snapshot=True)

    @Property("QVariantMap", notify=changed)
    def screenState(self):
        return self._state(full_snapshot=False)

    @Property(int, notify=playbackProgressChanged)
    def displayedPlaybackPositionMilliseconds(self):
        return self._playback_control.progress_position()

    @Property(str, notify=artworkPlaybackPresentationChanged)
    def artworkPlaybackFeedback(self):
        return self._playback_control.artwork_feedback()

    @Property(bool, notify=artworkPlaybackPresentationChanged)
    def artworkResumeSuppressed(self):
        return self._playback_control.artwork_resume_suppressed()

    @Property(str, notify=artworkPlaybackPresentationChanged)
    def artworkToggleCommand(self):
        return self._playback_control.artwork_toggle_command()

    @Property(int, notify=artworkPlaybackPresentationChanged)
    def observedSessionVolume(self):
        return self._playback_control.observed_session_volume()

    def artwork_status_ticket(self):
        return self._playback_control.artwork_status_ticket()

    @Slot(object, float, float, object)
    def record_artwork_status(self, ticket, started, observed, status):
        self._playback_control.record_artwork_status(ticket, started, observed, status)

    @Property("QVariantList", notify=changed)
    def archiveRows(self):
        _, _, revoked = self._runtime_header()
        return [] if revoked else self._archive_view()

    @Property("QVariantMap", notify=changed)
    def archiveSearchState(self):
        _, _, revoked = self._runtime_header()
        if revoked or not self._archive_search:
            return {}
        query = self._archive_search["query"]
        if self._archive_search_expired(self._clock.now()):
            return {"query": query, "error": "unavailable"}
        return deepcopy(self._archive_search)

    @Slot(str, str, result="QVariantMap")
    def retainedFlowAnchor(self, session_id, entry_id):
        """Read only the exact retained identity needed to restore a Flow anchor."""
        header, _, revoked = self._runtime_header()
        if revoked or not session_id or session_id != header["session_id"] or not entry_id:
            return {}
        flow = self._presented_flow_entries()
        present = False
        moments = []
        for row in flow:
            if row.get("entry_id") != entry_id or row.get("session_id") != session_id:
                continue
            present = True
            if row.get("kind") == "dj_moment":
                moments.append(row.get("moment_id"))
        if not present:
            return {}
        result = {"present": True}
        if len(moments) == 1 and isinstance(moments[0], str):
            result["moment_id"] = moments[0]
        return result

    @Property("QVariantList", notify=flowRowsChanged)
    def flowRows(self):
        header, _, revoked = self._runtime_header()
        return self._flow_rows(header["session_id"], revoked)

    def _notify_flow_rows(self):
        header, _, revoked = self._runtime_header()
        current = None
        if not revoked:
            demo = self.backend.demoMode
            # Inputs are replaced, never edited in place. Compare the current
            # references by value so a fresh identical Runtime need not redraw.
            current = (header["session_id"], header["owner_profile_id"], header["owner_epoch"],
                       demo, self._presented_flow_entries(), self._moments,
                       self._requested_moments.flow_reference(header["session_id"]))
        changed = current != self._flow_notification
        self._flow_notification = current
        if changed:
            self.flowRowsChanged.emit()

    def _flow_rows(self, session_id, revoked):
        if revoked:
            return []
        flow = self._presented_flow_entries()
        reference = self._requested_moments.flow_reference(session_id)
        if reference and reference[1]:
            moment_id, entry_id, provenance = reference
            flow = [row for row in flow if not (
                row.get("session_id") == session_id and row.get("moment_id") == moment_id
                and row.get("entry_id") == entry_id and row.get("kind") == "dj_moment"
                and requested_moment_provenance(row.get("user_requested")) == provenance)]
        return deepcopy(flow_contributions(flow, self._moments, session_id))

    def _state(self, *, full_snapshot):
        if self._expire_history_headers(self._clock.now()):
            self._history_dirty = True
        if self._pending_question and not self._pending_question_valid():
            self._withdraw_question()
            self._current_reply_dirty = True
            self._question_status = "reference_unavailable"
        if self._current_reply and not self._current_reply_valid():
            self._current_reply = {}
            self._current_reply_binding = None
            self._current_reply_dirty = True
            self._question_status = "reference_unavailable"
        if self._forecast.expire(self._clock.now()):
            self._forecast_dirty = True
        header, session, revoked = self._runtime_header()
        flow = self._demo_flow if self.backend.demoMode else self._retained_flow
        active_history = session.get("runtime_state") == "active" and self._history_supported()
        archive_current = not revoked and (self.backend.demoMode or self._archive_binding_current())
        timeline_current = not revoked and (self._saved_timeline_binding is None
            or self.backend.demoMode or self._history_binding_current(self._saved_timeline_binding))
        playback = self._demo_playback() if self.backend.demoMode else session_playback(session)
        retained_scope = self._retained_conversation_scope()
        started_at = text(session.get("started_at"), 64)
        if timestamp(started_at) is None and not revoked and retained_scope:
            started_at = self._flow_started_at
        return {**header,
            "started_at": started_at,
            "playback": playback,
            "current_moment_idle": self._current_moment_idle(session, self._clock.now()),
            "flow_read_failed": active_history and self._flow_read_failed,
            "flow_confirmed_empty": bool(not revoked and retained_scope and self._flow_confirmed_empty and not flow),
            "retained_conversation_actions_available": retained_scope is not None,
            "current_reply_actions_available": not revoked and bool(self._current_reply.get("reference"))
                and self._active_conversation_scope() is not None,
            "question_recovery": {} if revoked else self._question_recovery(),
            "unconfirmed_question": {} if revoked else self._unconfirmed_question_view(),
            "question_delete_target": {} if revoked else self.question_delete_target(),
            "reply_playback": {} if revoked else self._reply_playback_view(),
            "submitted_question_target": {} if revoked else self._submitted_question_target(header["session_id"]),
            "moment_insight_offer": self.moment_insight_offer(),
            "artwork_prepare": self._artwork_prepare.snapshot(),
            "playback_control": self._playback_control.snapshot(),
            "archive_delete": self._archive_delete.snapshot(),
            "content_delete": self._content_delete.snapshot(),
            "vibecast": self._vibecast.snapshot(),
            "forecast": self._forecast_view(header, revoked, playback),
            "presence": session.get("selected_presence", ""),
            "persona": session.get("dj_persona", ""),
            "composer_available": self._composer_supported(), "pending_question": {} if revoked else deepcopy(self._pending_question), "current_reply": {} if revoked else deepcopy(self._current_reply),
            "retained_flow_count": 0 if revoked else len(flow),
            "contribution_exploration": not revoked and self._composer_supported() and not self.backend.demoMode
                and bool(contribution_question(self._caps, self.backend.cfg.language)),
            "standalone_exploration": not revoked and bool(self._standalone_exploration_question()),
            "standalone_saved_composer": not revoked and self._standalone_saved_composer(),
            "flow_more": active_history and self._can_expand_flow(),
            "flow_retry_earlier": bool(retained_scope and self._can_expand_flow() and self._flow_retry_earlier),
            "flow_history_hint": active_history and self._incomplete_flow_limit == 50,
            **self._flow_reader_flags(),
            "flow_reader_busy": self._flow_page_pending is not None,
            **({
                "retained_flow": [] if revoked else deepcopy(flow),
                "flow_rows": self._flow_rows(header["session_id"], revoked),
                "conversation": [] if revoked else deepcopy(self._conversation),
                "sessions": [] if revoked else self._archive_view(),
            } if full_snapshot else {}),
            "selection": {} if revoked else deepcopy(self._selection), "question_status": self._question_status,
            "selection_preview": {} if revoked else self._selection_preview(),
            "moments": [] if revoked else deepcopy(self._moments),
            "saved_summary": [] if revoked else self._saved_summary(),
            "timeline": deepcopy(self._timeline) if timeline_current else {},
            "search": deepcopy(self._search) if timeline_current else {}, "error": self._error,
            "connection_offline": not revoked and self._connection_offline,
            "saved_open_retry": not revoked and bool(self._saved_open_target()),
            "history_available": self._history_supported(), "search_available": self._search_supported(),
            "loaded": self._loaded and not revoked, "history_loaded": self._history_loaded and archive_current,
            "has_previous_entries": timeline_current and bool(self._timeline_trail),
            "search_limit_reached": timeline_current and bool(self._search.get("next_cursor")) and self._search.get("_pages", 1) >= 5,
            "history_limit_reached": archive_current and bool(self._history_cursor) and self._history_pages >= 5,
            "has_older_sessions": archive_current and bool(self._history_cursor) and self._history_pages >= 5,
            "has_newer_sessions": archive_current and bool(self._history_trail),
            "archive_older_window": archive_current and bool(self._history_start),
            "archive_window_reset": archive_current and self._history_reset,
            "has_more_sessions": archive_current and bool(self._history_cursor) and self._history_pages < 5}

    @Slot(str, result=str)
    @Slot(str, bool, result=str)
    def formatTimestamp(self, value, omit_today_date=False):
        if timestamp(value) is None:
            return ""
        parsed = QDateTime.fromString(value, Qt.DateFormat.ISODateWithMs)
        if not parsed.isValid():
            parsed = QDateTime.fromString(value, Qt.DateFormat.ISODate)
        if not parsed.isValid():
            return ""
        language = self.backend.cfg.language
        local = parsed.toLocalTime()
        date_format = ("HH:mm" if omit_today_date and local.date() == QDateTime.currentDateTime().date()
                       else translate(language, "session_datetime_format"))
        return _session_locale(language).toString(local, date_format)

    @Slot("QVariantMap", result=str)
    def formatSavedDuration(self, session):
        return self._saved_duration(session, format_duration_minutes)

    def _saved_duration(self, session, formatter):
        status = session.get("lifecycle_status")
        if status not in ("ENDED", "INTERRUPTED"):
            return ""
        start = timestamp(session.get("started_at"))
        end = _saved_end_timestamp(session)
        if start is None or end is None or end < start:
            return ""
        return formatter(self.backend.cfg.language, int((end - start) // 60))

    @Slot("QVariantMap", result=str)
    def formatArchiveTiming(self, session):
        timing = self._archive_timing(session, format_archive_duration)
        return "{title} ({start} – {end})".format(**timing) if timing else ""

    @Slot("QVariantMap", result="QVariantMap")
    def archiveTiming(self, session):
        return self._archive_timing(session, format_duration_minutes)

    def _archive_timing(self, session, formatter):
        language = self.backend.cfg.language
        locale = _session_locale(language)
        date_format = translate(language, "session_archive_date_format")
        started = timestamp(session.get("started_at"))
        anchor = started if started is not None else timestamp(session.get("created_at"))
        if anchor is None:
            return {}
        date = QDateTime.fromMSecsSinceEpoch(int(anchor * 1000)).toLocalTime()
        title = locale.toString(date, date_format)
        duration = self._saved_duration(session, formatter)
        if duration:
            title += " – " + duration
        start_label = (locale.toString(date, "HH:mm") if started is not None
                       else translate(language, "session_archive_start_unknown"))
        ended = _saved_end_timestamp(session)
        end_label = translate(language, "session_archive_end_unknown")
        if ended is not None and (started is None or ended >= started):
            end = QDateTime.fromMSecsSinceEpoch(int(ended * 1000)).toLocalTime()
            end_format = "HH:mm" if started is not None and date.date() == end.date() else date_format + " HH:mm"
            end_label = locale.toString(end, end_format)
        navigation_title = translate(language, "session_archive_navigation_title").replace(
            "%1", locale.toString(date, "d MMM")
        )
        return {"title": title, "start": start_label, "end": end_label, "navigation_title": navigation_title}

    @Property("QVariantMap", notify=playbackArtworkChanged)
    def playbackArtwork(self):
        return self._playback_artwork.snapshot()

    @Slot(bool)
    def setPlaybackArtworkVisible(self, visible):
        self._playback_artwork.set_visible(visible)

    @Property("QVariantMap", notify=retainedEntryArtworkChanged)
    def retainedEntryArtwork(self):
        return self._retained_entry_artwork.snapshot()

    @Slot(str, str, "QVariantList")
    def observeRetainedEntryArtwork(self, view, session_id, entry_ids):
        self._retained_entry_artwork.observe(view, session_id, entry_ids)

    @Slot(str, str, "QVariantList", "QVariantList", bool)
    def observeVisibleRetainedEntryArtwork(self, view, session_id, entry_ids, automatic_ids, settled):
        self._retained_entry_artwork.observe(view, session_id, entry_ids, automatic_ids, settled)

    @Slot(str, str, str, result=bool)
    def prepareRetainedEntryArtwork(self, view, session_id, entry_id):
        return self._retained_entry_artwork.prepare((view, session_id, entry_id))

    @Property("QVariantMap", notify=forecastImageChanged)
    def forecastImage(self):
        return self._forecast_images.snapshot()

    @Slot(bool)
    def setForecastImagesVisible(self, visible):
        self._forecast_images.set_visible(visible)

    @Property("QVariantMap", notify=horizonArtworkChanged)
    def horizonArtwork(self):
        return self._horizon_artwork.snapshot()

    @Property("QVariantMap", notify=artworkChanged)
    def momentArtwork(self):
        return self._moment_images.snapshot()

    @Property("QVariantMap", notify=flowImpressionPhotoChanged)
    def flowImpressionPhoto(self):
        return self._flow_impression_images.snapshot()

    @Slot(str, str, str)
    def selectFlowImpressionPhoto(self, session_id, moment_id, photo_id):
        self._flow_impression_images.select(session_id, moment_id, photo_id)

    @Property("QVariantMap", notify=savedImpressionPhotoChanged)
    def savedImpressionPhoto(self):
        return self._saved_impression_images.state()

    @Slot(str)
    def setSavedImpressionView(self, view):
        self._saved_impression_images.set_view(view)
        self._retained_entry_artwork.set_view(view)

    @Slot(str, str, result=bool)
    @Slot(str, str, str, result=bool)
    def showSavedImpressionPhoto(self, session_id, entry_id, photo_id=""):
        return self._saved_impression_images.select(session_id, entry_id, photo_id)

    @Slot(bool)
    def setMomentArtworkVisible(self, visible):
        if not visible:
            self._artwork_prepare.hide()
        self._moment_images.set_visible(visible)
        self._flow_impression_images.set_visible(visible)

    @Slot(bool)
    def setPlaybackControlsVisible(self, visible):
        changed = self._playback_control.visible != bool(visible)
        self._playback_control.set_visible(visible)
        if changed:
            self._visibility_notify.start()

    @Slot(str, str, str, result=bool)
    @Slot(str, str, str, int, result=bool)
    def playbackCommand(self, session_id, item_id, command, transport_epoch=None):
        return self._playback_control.start(session_id, item_id, command, transport_epoch=transport_epoch)

    @Slot(str, str, str, int, str, result=bool)
    def playbackArtworkCommand(self, session_id, item_id, command, transport_epoch, expected_output):
        return self._playback_control.artwork_command(session_id, item_id, command, transport_epoch, expected_output)

    @Slot()
    def clearArtworkPlaybackFeedback(self):
        self._playback_control.clear_artwork_feedback()

    @Slot(str, str, int, result=bool)
    def requestSessionSpeakerChoice(self, session_id, item_id, transport_epoch):
        control = self._playback_control
        scope = control.speaker_scope()
        state = control.snapshot()
        if (scope is None or not state["enabled"] or state["transport_epoch"] != transport_epoch
                or scope[2][:2] != (session_id, item_id)):
            return False
        question = translate(self.backend.cfg.language, "session_playback_speaker_question")
        self._launch("question", {"text": question, "client_message_id": "pi-turn-" + uuid4().hex,
            "session_id": session_id, "preserve_selection": True, "speaker_scope": scope})
        return bool(self._question_running)

    @Slot()
    def cancelSessionSpeakerChoice(self):
        self._playback_control.cancel_speaker_choice()
        self._visibility_notify.start()

    @Slot(str, str, int, int, str, result=bool)
    def setPlaybackPosition(self, session_id, item_id, transport_epoch, target_ms, expected_output):
        return self._playback_control.seek_to(session_id, item_id, transport_epoch, target_ms, expected_output)

    def playback_overlay_observation_changed(self, uri, output_id):
        if self._playback_control.overlay_observation_changed(uri, output_id):
            self.changed.emit()

    def playback_output_changed(self):
        self._playback_control.output_changed()
        self.changed.emit()

    def playback_volume_rejected(self, output):
        return self._playback_control.volume_rejected(output)

    def record_playback_volume_rejection(self, binding, backend_scope, output):
        self._playback_control.record_volume_rejection(binding, backend_scope, output)
        self.changed.emit()

    @Slot(str, str, int, str, result=bool)
    def readPlaybackOverlay(self, session_id, item_id, transport_epoch, expected_output):
        return self._playback_control.read_overlay(session_id, item_id, transport_epoch, expected_output)

    @Slot(str, str, result=bool)
    def readPlaybackVolume(self, session_id, item_id):
        return self._playback_control.read_volume(session_id, item_id)

    @Slot(str, str, int, int, result=bool)
    def setPlaybackVolume(self, session_id, item_id, lease, value):
        return self._playback_control.set_volume(session_id, item_id, lease, value)

    @Slot(str, str, result=bool)
    def readPlaybackFavorite(self, session_id, item_id):
        return self._playback_control.read_favorite(session_id, item_id)

    @Slot(str, str, int, bool, result=bool)
    def setPlaybackFavorite(self, session_id, item_id, lease, value):
        return self._playback_control.set_favorite(session_id, item_id, lease, value)

    @Slot(str, str, result=bool)
    def readPlaybackOutputs(self, session_id, item_id):
        return self._playback_control.read_outputs(session_id, item_id)

    @Slot(str, str, int, str, result=bool)
    def setPlaybackOutput(self, session_id, item_id, lease, target):
        return self._playback_control.set_output(session_id, item_id, lease, target)

    @Slot()
    def cancelPlaybackIntent(self):
        # Revocation is immediate; notification must not re-enter a QML state binding.
        self._playback_control.hide()
        self._visibility_notify.start()

    @Slot()
    def dismissPlaybackVolume(self):
        # The display sample expires independently of the writable volume lease.
        self._playback_control.hide(keep_volume_display=True)
        self._visibility_notify.start()

    @Slot()
    def refreshPlayback(self):
        self._playback_control.refresh()

    @Slot(bool)
    def setArchiveDeleteVisible(self, visible):
        changed = self._archive_delete.visible != bool(visible)
        self._archive_delete.set_visible(visible)
        if changed:
            self._archive_delete.notify()

    @Slot(str, result=bool)
    def beginHistoryDelete(self, session_id):
        return self._archive_delete.read(session_id)

    @Slot(result=bool)
    def checkHistoryDeleteStatus(self):
        return self._archive_delete.read_status()

    @Slot(result=bool)
    def beginBulkHistoryDelete(self):
        return self._archive_delete.read_bulk()

    @Slot(int, result=bool)
    def confirmHistoryDelete(self, lease):
        return self._archive_delete.confirm(lease)

    @Slot()
    def cancelHistoryDelete(self):
        self._archive_delete.hide()
        self._archive_delete.notify()

    @Slot(result=bool)
    def recoverHistoryDelete(self):
        return self._archive_delete.recover()

    @Slot(result=bool)
    def openVibeCast(self):
        return self._vibecast.open()

    @Slot(str, result=bool)
    def resolveVibeCastCode(self, code):
        return self._vibecast.action("resolve", code)

    @Slot(result=bool)
    @Slot(bool, result=bool)
    def approveVibeCast(self, live=False):
        return self._vibecast.action("approve", live)

    @Slot(result=bool)
    def stopVibeCast(self):
        return self._vibecast.action("revoke")

    @Slot(result=bool)
    def disconnectVibeCastDisplay(self):
        return self._vibecast.action("disconnect")

    @Slot(bool, result=bool)
    def setVibeCastParty(self, enabled):
        return self._vibecast.action("remote_party", enabled)

    @Slot(str, result=bool)
    def setVibeCastView(self, mode):
        return mode in ("flow", "vibescape") and self._vibecast.action("remote_mode", mode)

    @Slot(float, result=bool)
    def setVibeCastDynamics(self, value):
        return 0 <= value <= 1 and self._vibecast.action("remote_dynamics", value)

    @Property(float, notify=changed)
    def vibeCastVisitDynamics(self):
        return self._vibecast.visit_dynamics()

    @Slot(bool)
    def setVibeCastVisit(self, active):
        self._vibecast.set_visit(active)

    @Slot(float)
    def commitVibeCastVisitDynamics(self, value):
        self._vibecast.commit_visit_dynamics(value)

    @Slot()
    def refreshVibeCast(self):
        self._vibecast.action("context")

    @Slot()
    def closeVibeCast(self):
        self._vibecast.hide()
        self._visibility_notify.start()

    @Slot(bool)
    def setContentDeleteVisible(self, visible):
        if self._content_delete.visible == visible:
            return
        self._content_delete.visible = visible
        if not visible:
            self._content_delete.cancel()
        self._visibility_notify.start()

    @Slot(bool)
    def setAskDjContentDeleteVisible(self, visible):
        if self._content_delete.ask_dj_visible != visible:
            self._content_delete.ask_dj_visible = visible
            self._content_delete.cancel()
            self._visibility_notify.start()

    @Slot(str, str, str, result=bool)
    def beginContentDelete(self, kind, session_id, identifier):
        return self._content_delete.begin(kind, session_id, identifier)

    @Slot(str, str, result=bool)
    def beginRequestedMomentDelete(self, session_id, moment_id):
        return self._content_delete.begin("moment", session_id, moment_id, from_requested_card=True)

    @Slot(int, result=bool)
    def confirmContentDelete(self, lease):
        return self._content_delete.confirm(lease)

    @Slot(result=bool)
    def checkContentDeleteStatus(self):
        return self._content_delete.check_status()

    @Slot()
    def cancelContentDelete(self):
        self._content_delete.cancel()
        self._visibility_notify.start()

    def _content_withdrawal_scope(self):
        binding = self._content_delete.binding()
        if binding is None:
            return None
        return (binding.ha_url, binding.device_id, binding.token, binding.profile_id,
                binding.profile_selection, binding.private_session)

    def _without_withdrawn_entries(self, entries):
        if self._withdrawn_content_scope != self._content_withdrawal_scope():
            return entries
        visible = []
        for row in entries:
            disposition = self._withdrawn_entries.get((row.get("session_id"), row.get("entry_id")))
            if disposition is None or (disposition == "unavailable" and (
                    row.get("kind") == "dj_publication" or row.get("state") == "source_withdrawn")):
                visible.append(row)
        return visible

    def _without_withdrawn_moments(self, session):
        if not self._withdrawn_moments or self._withdrawn_content_scope != self._content_withdrawal_scope():
            return session
        sid = session.get("session_id")
        broadcast = session.get("broadcast", {})
        moments = broadcast.get("dj_moments")
        if not isinstance(moments, list):
            return session
        rows = [row for row in moments if not isinstance(row, dict) or not isinstance(row.get("moment_id"), str)
                or (sid, row["moment_id"]) not in self._withdrawn_moments]
        return {**session, "broadcast": {**broadcast, "dj_moments": rows}}

    def _filter_withdrawn_history(self, page, field):
        if field in page:
            return {**page, field: self._without_withdrawn_entries(page[field])}
        return page

    def _current_moment_idle(self, session, now):
        snapshot = session.get("broadcast")
        authority = snapshot.get("native_delivery") if isinstance(snapshot, dict) else None
        current_id = text(authority.get("current_moment_id"), 512) if isinstance(authority, dict) else ""
        key = (session.get("session_id"), current_id)
        withdrawn = (key in self._withdrawn_moments
                     and self._withdrawn_content_scope == self._content_withdrawal_scope())
        return session_current_idle(session, now=now, withdrawn=withdrawn)

    def _observe_flow_idle(self, now):
        header, session, _ = self._runtime_header()
        scope = (header["session_id"], header["owner_epoch"])
        state = session_playback(session).get("state") if self._current_moment_idle(session, now) else None
        previous_scope, previous_state = self._flow_idle_observation
        self._flow_idle_observation = (scope, state)
        if previous_scope == scope and previous_state != state:
            self.flowIdleHeaderAboutToChange.emit()
            return True
        return False

    def applyContentWithdrawal(self, preview):
        scope = self._content_withdrawal_scope()
        if self._withdrawn_content_scope != scope:
            self._withdrawn_moments.clear()
            self._withdrawn_entries.clear()
            self._withdrawn_content_scope = scope
        self._withdrawn_moments.update(preview.moments)
        self._withdrawn_entries.update({(sid, entry): disposition for sid, entry, disposition in preview.entries})
        if self._flow_reader and self._without_withdrawn_entries(self._flow_reader.rows) != self._flow_reader.rows:
            self._reset_flow_reader()
        self._clear_question_recovery()
        self._session = self._without_withdrawn_moments(self._session)
        now = self._clock.now()
        self._observe_flow_idle(now)
        self._moments = live_presentations(self._session, now=now)
        self._retained_flow = self._without_withdrawn_entries(self._retained_flow)
        self._conversation = self._without_withdrawn_entries(self._conversation)
        self._timeline = self._filter_withdrawn_history(self._timeline, "entries")
        self._saved_summary_binding = None
        self._archive_summary_binding = None
        self._search = {}
        self._archive_search = {}
        self._archive_search_context = None
        self._timeline_trail = []
        self._view_epoch += 1
        if not self._selection_valid():
            self._withdraw_question()
            self.selectionInvalidated.emit()
        if self._current_reply and not self._current_reply_valid():
            self._current_reply = {}
            self._current_reply_binding = None

    def invalidateArchive(self):
        # Whole archive authority changes on erasure: no old cursor, selection,
        # dependent search/detail or queued archive read may survive the receipt.
        # Active Flow, Session, settings and playback are separate owners.
        self._clear_archive(notify=False)
        self._saved_reading_positions.clear()
        self._timeline = {}
        self._saved_timeline_binding = None
        self._saved_summary_binding = None
        self._timeline_trail = []
        self._search = {}
        if self._selection.get("kind") == "selected_entry" and self._selection_source == "timeline":
            self._selection = {}
            self.selectionInvalidated.emit()
        self.archiveInvalidated.emit()
        self.changed.emit()  # Announce the complete archive withdrawal, never an intermediate detail.

    @Slot(str, str, result=bool)
    def prepareArtwork(self, session_id, moment_id):
        return not self._archive_delete.running and self._artwork_prepare.start(session_id, moment_id)

    @Slot()
    def shutdownImages(self):
        self._stop_paired_broadcast()
        self._persona_reaction.set_surface(False)
        self._visibility_notify.stop()
        self._requested_moments.shutdown()
        self._flow_impression_images.shutdown()
        self._saved_impression_images.shutdown()
        self._forecast_images.shutdown()
        self._moment_images.shutdown()
        self._playback_artwork.shutdown()
        self._horizon_artwork.shutdown()
        self._retained_entry_artwork.shutdown()
        self._artwork_prepare.shutdown()
        self._playback_control.shutdown()
        self._archive_delete.shutdown()
        self._content_delete.shutdown()
        self._vibecast.shutdown()
        self._music_canvas.shutdown()

    def active_session_id(self):
        header, _, revoked = self._runtime_header()
        if (self._loaded and not revoked and not header["owner_read_only"]
                and header["runtime_state"] == "active" and not self.backend.demoMode):
            return header["session_id"]
        return ""

    def _stop_paired_broadcast(self):
        if self._broadcast_stop:
            self._broadcast_stop.set()
        self._broadcast_scope = self._broadcast_stop = None

    def _sync_paired_broadcast(self):
        if self._paired_ws is None or getattr(self.backend, "_shutting_down", False):
            return
        ticket = self._paired_ws.broadcast_ticket()
        session_id = self.active_session_id()
        scope = (ticket, session_id) if ticket and session_id and self._foreground and self._view_active else None
        if scope == self._broadcast_scope:
            return
        self._stop_paired_broadcast()
        if scope is None:
            return
        self._broadcast_scope = scope
        stop = self._broadcast_stop = Event()
        Thread(target=self._paired_ws.watch, args=(ticket, session_id, stop,
            lambda event: self._pairedBroadcast.emit(stop, event)), daemon=True, name="djconnect-paired-broadcast").start()

    @Slot(object, str)
    def _apply_paired_broadcast(self, stop, event):
        if self._broadcast_stop is not stop or stop.is_set():
            return
        if event == "withdraw":
            self.invalidate()
            self._error = "denied"
            self.changed.emit()
        elif not self._running and not self.questionBusy and not self.busy:
            self.refresh(passive_poll=True)

    @Property(bool, notify=changed)
    def busy(self):
        return bool(self._interactive_read_or_write or self._artwork_prepare.running or self._playback_control.running or self._archive_delete.running or self._content_delete.running)

    @property
    def _interactive_read_or_write(self):
        return bool(self._running and not self._background_refresh)

    @Property(bool, notify=refreshingChanged)
    def refreshing(self):
        return bool(self._running and self._running_action == "refresh")

    @Property(bool, notify=connectionReadChanged)
    def connectionReadInFlight(self):
        return bool(self._running and self._running_action in _CONNECTION_READ_ACTIONS)

    @Property(bool, notify=changed)
    def searchBusy(self):
        return bool(self._running and self._running_action in {"search", "search_more", "search_refresh", "archive_search"})

    def _set_running(self, serial=0, action="", *, background=False, passive_poll=False):
        was_refreshing = self.refreshing
        was_reading_connection = self.connectionReadInFlight
        self._running = serial
        self._running_action = action
        self._background_refresh = background
        self._passive_runtime_poll = bool(serial and action == "refresh" and background and passive_poll)
        if was_refreshing != self.refreshing:
            self.refreshingChanged.emit()
        if was_reading_connection != self.connectionReadInFlight:
            self.connectionReadChanged.emit()

    @Property(bool, notify=changed)
    def lifecycleBusy(self):
        return bool(self._running and self._running_action in {"start", "end"})

    @Property(bool, notify=changed)
    def startingSession(self):
        return bool(self._running and self._running_action == "start")

    @Property(bool, notify=changed)
    def questionBusy(self):
        return bool(self._question_running)

    @Property(bool, notify=personaReactionChanged)
    def personaReactionAvailable(self):
        return self._persona_reaction.available

    @Property(int, notify=personaReactionChanged)
    def personaReactionScopeGeneration(self):
        return self._persona_reaction.scope_generation

    @Property(str, notify=personaReactionChanged)
    def personaReactionText(self):
        return self._persona_reaction.text

    @Slot(bool)
    def setPersonaReactionSurface(self, visible):
        self._persona_reaction.set_surface(visible)

    @Slot(str)
    def requestPersonaReaction(self, kind):
        self._persona_reaction.request(kind)

    @Slot()
    def dismissPersonaReaction(self):
        self._persona_reaction.dismiss()

    @Property("QVariantMap", notify=momentSpeakerChanged)
    def momentSpeaker(self):
        return self._moment_speaker.state()

    @Slot(str)
    def setMomentSpeakerSurface(self, surface):
        self._moment_speaker.set_surface(surface)

    @Slot(str)
    def playMomentOnSpeaker(self, moment_id):
        self._moment_speaker.play(moment_id)

    def _withdraw_question(self):
        self._clear_question_recovery()
        self._reply_playback = {}
        self._reply_playback_deadlines.clear()
        self._reply_playback_busy = ""
        self._history_selection_dirty = False
        self._pending_question = {}
        self._pending_question_binding = None
        self._question_reference = {}
        self._current_reply = {}
        self._current_reply_binding = None
        # Revoke display authority without pretending that an in-flight POST was cancelled.
        self._question_epoch += 1
        self._question_receipt = {}
        self._question_status = ""
        self._selection = {}
        self._selected_moment_reference = {}
        self._reconcile_question = False

    def invalidate(self):
        self.closeMomentTrackInsight()
        self._reply_feedback = None
        self._last_runtime_read = None
        self._connection_offline = False
        had_scope = self._bootstrap_binding is not None
        self._contribution_wake_scope = None
        self._owner_epoch += 1
        self._bootstrap_binding = None
        self._bootstrap_owner = ""
        self._bootstrap_private = False
        self._saved_reading_positions.clear()
        self._archive_delete.hide(reset=True)
        self._content_delete.cancel()
        self._playback_control.hide(reset=True)
        self._forecast.reset()
        self._forecast_dirty = False
        self._forecast_refresh_attempt = None
        self._forecast_refresh_after = 0.0
        self._serial += 1
        self._set_running()
        self._question_running = 0
        self._withdraw_question()
        self._session = {}
        self._moments = []
        self._conversation = []
        self._retained_flow = []
        self._flow_read_failed = False
        self._flow_window = None
        self._reset_flow_reader()
        self._flow_revision = ""
        self._flow_tail_bounds = None
        self._incomplete_flow_limit = 0
        self._demo_flow = []
        self._demo_archives = {}
        self._selection = {}
        self._selection_source = "timeline"
        self._question_status = ""
        self._sessions = []
        self._archive_binding = None
        self._archive_summary_binding = None
        self._timeline = {}
        self._saved_timeline_binding = None
        self._saved_summary_binding = None
        self._timeline_trail = []
        self._caps = {}
        self._loaded = False
        self._history_loaded = False
        self._history_cursor = ""
        self._history_pages = 1
        self._history_start = ""
        self._history_scope = None
        self._history_before = None
        self._history_trail = []
        self._history_reset = False
        self._search = {}
        self._archive_search = {}
        self._archive_search_context = None
        self._saved_open_retry = None
        self._view_epoch = getattr(self, "_view_epoch", 0) + 1
        self._error = ""
        if had_scope:
            self.ownerScopeChanged.emit()
        self.changed.emit()
        self.contextCleared.emit()

    @Slot(bool)
    def setViewActive(self, active):
        if self._view_active == active:
            return
        self._view_active = active
        self._sync_paired_broadcast()
        self._playback_control.sync_progress()
        self._playback_control.sync_artwork_presentation()
        self._music_canvas.sync()
        self._requested_moments.scope_changed()
        if not active:
            self._playback_control.clear_artwork_presentation()
            self._playback_control.cancel_speaker_choice()
            self._vibecast.clear_toolbar()
            self._visibility_notify.start()
            if self._clear_question_recovery():
                self.changed.emit()
            self.clearReplyFeedback()
            self.closeMomentTrackInsight()
            self._contribution_wake_scope = None
            if self.refreshing:
                # The queued worker checks its ticket. A response already in flight
                # cannot update the hidden view or block a fresh read on return.
                self._set_running()
                self.changed.emit()

    @Slot(bool)
    def setForecastVisible(self, visible):
        self._forecast_visible = visible
        self._horizon_artwork.set_visible(visible)

    @Slot(bool)
    def setForeground(self, foreground):
        if foreground == self._foreground:
            return
        self._foreground = foreground
        # Unfocused/background app loses ephemeral display authority, not the server Session.
        self.invalidate()
        if foreground:
            self.refresh()

    @Property(QObject, constant=True)
    def musicCanvas(self):
        return self._music_canvas

    @Property(QObject, constant=True)
    def requestedMoments(self):
        return self._requested_moments

    @Property("QVariantMap", notify=changed)
    def demoPreferences(self):
        return self._demo_preferences.copy()

    @Property("QVariantMap", constant=True)
    def demoOptions(self):
        return {field: list(CHOICES[field][:4]) for field in ("mood", "persona", "presence")}

    @Slot(str, str)
    def setDemoPreference(self, field, value):
        if not self.backend.demoMode or not self._foreground or value not in self.demoOptions.get(field, []):
            return
        self._demo_preferences[field] = value
        if self._session:
            self._session.update(selected_mood=self._demo_preferences["mood"],
                                 selected_presence=self._demo_preferences["presence"],
                                 dj_persona=self._demo_preferences["persona"])
        self.changed.emit()

    def _demo_changed(self):
        self.invalidate()
        self._demo_preferences = {"mood": "groove", "presence": "balanced", "persona": "home_dj"}
        if self.backend.demoMode:
            self._loaded = True
        self.changed.emit()

    def _demo_action(self, action, value):
        # Product demo is visibly labelled and never enters the native grant decoder.
        if action == "start":
            if value not in {"chill", "groove", "energy", "party"}:
                return
            if self._session:
                return
            self._demo_preferences["mood"] = value
            self._session = {"session_id": "demo-session", "runtime_state": "active",
                             "started_at": datetime.now(UTC).isoformat(),
                             "selected_mood": value, "selected_presence": self._demo_preferences["presence"],
                             "dj_persona": self._demo_preferences["persona"]}
            self._append_demo_entry("dj_moment", translate(self.backend.cfg.language, "demo_session_welcome"))
        elif action == "end":
            if self._session:
                if self._timeline.get("session", {}).get("session_id") == self._session["session_id"]:
                    self._timeline = {}
                    self._saved_timeline_binding = None
                sid = "demo-archive-" + uuid4().hex
                header = {
                    "session_id": sid, "started_at": self._session["started_at"],
                    "created_at": self._session["started_at"], "ended_at": datetime.now(UTC).isoformat(),
                    "lifecycle_status": "ENDED", "read_only": True,
                }
                self._demo_archives[sid] = {"session": header,
                    "entries": [{**row, "session_id": sid} for row in self._demo_flow]}
                if len(self._demo_archives) > 20:
                    del self._demo_archives[next(iter(self._demo_archives))]
                self._archive_search = {}
                self._archive_search_context = None
            self._session = {}
            self._demo_flow = []
            self._search = {}
        elif action in {"history", "history_more", "history_refresh"}:
            self._sessions = [record["session"] for record in reversed(self._demo_archives.values())]
            self._history_loaded = True
        elif action == "timeline" and value in self._demo_archives:
            self._timeline = deepcopy(self._demo_archives[value])
            self.changed.emit()
            _, reading = self._saved_reading_positions.get(value, (None, {}))
            if any(row["entry_id"] == reading.get("entry_id") for row in self._timeline["entries"]):
                self.timelinePositioned.emit(reading["entry_id"], reading["offset"])
            else:
                self.timelineUpdated.emit("")
            return
        elif action in {"timeline_page", "timeline_refresh"}:
            timeline = self._visible_demo_timeline(value["session_id"])
            if not timeline:
                return
            self._timeline = deepcopy(timeline)
            self._timeline.pop("selected_entry_id", None)
            anchor = value.get("entry_id", "")
            if not any(row["entry_id"] == anchor for row in self._timeline["entries"]):
                anchor = ""
            self.changed.emit()
            self.timelineUpdated.emit(anchor)
            return
        elif action == "search":
            sid, query = value["session_id"], value["query"]
            timeline = self._visible_demo_timeline(sid)
            matches = demo_search_matches(timeline.get("entries", []), query)
            self._search = {"session_id": sid, "query": query, "matches": matches,
                            "complete": True, "returned_count": len(matches), "total_count": len(matches)}
        elif action == "open_entry":
            sid, eid = value["session_id"], value["entry_id"]
            timeline = self._visible_demo_timeline(sid)
            if not any(row["entry_id"] == eid for row in timeline.get("entries", [])):
                return
            self._timeline = {**deepcopy(timeline), "selected_entry_id": eid}
            self.changed.emit()
            self.entryOpened.emit()
            return
        self._loaded = True
        self.changed.emit()
        if action == "start":
            self.sessionStarted.emit(self._session["session_id"])

    def _visible_demo_timeline(self, session_id):
        if self._session.get("session_id") == session_id:
            return {"session": self._session, "entries": self._demo_flow}
        if self._timeline.get("session", {}).get("session_id") == session_id:
            return self._timeline
        return {}

    def _append_demo_entry(self, kind, text, **presentation):
        entry_id = uuid4().hex
        self._demo_flow = [*self._demo_flow[-99:], {
            "entry_id": entry_id, "session_id": self._session["session_id"],
            "kind": kind, "text": text, "occurred_at": datetime.now(UTC).isoformat(), **presentation,
        }]
        return entry_id

    def demo_playback_changed(self, *, track_changed=False):
        if self.backend.demoMode and self._session:
            if track_changed:
                playback = self.backend.playback
                details = {"title": playback.title, "artist": playback.artist, "album": playback.album}
                self._append_demo_entry("playback_observed", "", historical_playback=details,
                                        playback={**details, "coverage": "observed_playing_not_full_listen"})
            self.changed.emit()

    def _demo_playback(self):
        playback = getattr(self.backend, "playback", None)
        if not playback or not self._session or not playback.uri:
            return {}
        position = playback.position_seconds
        duration = playback.duration_seconds
        return {"item_id": playback.uri, "title": playback.title, "artist": playback.artist,
                "state": "playing" if playback.is_playing else "paused",
                "progress": position / duration if duration else 0,
                "time_label": f"{position // 60}:{position % 60:02d} / {duration // 60}:{duration % 60:02d}"}

    def _forecast_view(self, header, revoked, playback):
        empty = {"state": "empty", "sections": []}
        if revoked:
            return empty
        if not self.backend.demoMode:
            now = self._clock.now()
            forecast = self._forecast.snapshot(
                session_id=header["session_id"], playback=playback, owner_scope=self._forecast_owner_scope(), now=now)
            if (any(section["id"] == "current" for section in forecast["sections"])
                    and (preview := self._horizon_preview.snapshot(self._horizon_scope(playback), now))):
                forecast["up_next"] = preview
            return forecast
        if not header["forecast_supported"]:
            return empty
        current = " · ".join(value for value in (playback.get("title"), playback.get("artist")) if value)
        sections = []
        if current:
            sections.append({"id": "current", "claim_type": "current",
                             "title_key": "session_forecast_current", "text": current})
        sections.extend(
            {"id": section_id, "claim_type": claim, "title_key": title, "text_key": body}
            for section_id, claim, title, body in (
                ("guidance", "intention", "demo_horizon_guidance_title", "demo_horizon_guidance"),
                ("aim", "conditional_target", "demo_horizon_aim_title", "demo_horizon_aim"),
            )
        )
        return {"state": "ready", "sections": sections, "demo": True}

    def _for_you_scope(self):
        if (for_you_supported(self._caps) and not self.backend.cfg.private_session
                and (owner := self._active_conversation_scope())):
            return (*owner, self._owner_epoch)

    def _for_you_settings(self):
        return tuple(self._session.get(field) for field in (
            "selected_mood", "mood_revision", "dj_persona", "persona_revision",
            "selected_presence", "presence_revision", "music_backend",
        ))

    def _for_you_available(self):
        return (self._for_you_available_to_open() and not self._for_you_loading
                and self._for_you.offer.get("settings") == self._for_you_settings())

    @Property(bool, notify=forYouChanged)
    def forYouAvailable(self):
        return self._for_you_scope() is not None

    @Property(bool, notify=forYouChanged)
    def forYouDetailOpen(self):
        return self._for_you_visit is not None and self._for_you_visit[1][0] == self._for_you_scope()

    @Property(bool, notify=forYouChanged)
    def forYouLoading(self):
        return self._for_you_loading and self.forYouDetailOpen

    def _for_you_open_scope(self):
        return self._for_you_scope(), self._view_epoch, self._for_you_settings()

    @Slot(result=bool)
    def openForYou(self):
        captured = self._for_you_open_scope()
        if captured[0] is None or self._for_you_visit is not None:
            return False
        self._for_you_visit = visit = (object(), captured)
        if ((self._for_you.scope == captured[0] and self._for_you.pending is not None)
                or not self._for_you_available_to_open()):
            self.forYouChanged.emit()
            return True
        self._for_you_loading = True
        self.forYouChanged.emit()
        binding, session_id, _ = captured[0]
        manual = for_you_manual_supported(self._caps)
        preserve_unresolved = bool(self.forYouOffer.get("awaiting_confirmation"))

        def current():
            return self._for_you_visit is visit and captured == self._for_you_open_scope()

        def execute():
            response = None
            try:
                if current():
                    if manual:
                        response = self.transport.open_for_you(binding, session_id, "pi-for-you-" + uuid4().hex,
                                                               scope_current=current)
                    else:
                        response = self._open_legacy_for_you(binding, session_id, captured[2][1], current, preserve_unresolved)
            except SessionError:
                pass  # Only another user tap can request preparation again.
            self._forYouOpenReady.emit(visit, (response, self._clock.now()))

        try:
            self.backend._question_executor.submit(execute)
        except RuntimeError:
            self.closeForYou()
            return False
        return True

    def _for_you_available_to_open(self):
        return not self._question_running and not getattr(self.backend, "askDjBusy", False)

    def _open_legacy_for_you(self, binding, session_id, mood_revision, current, preserve_unresolved):
        response = self.transport.active(binding, scope_current=current)
        session = active_session(response)
        if session.get("session_id") != session_id or session.get("mood_revision") != mood_revision or not current():
            return
        offer = decode_for_you(response.get("for_you"), session_id, mood_revision)
        if (not preserve_unresolved and offer.get("visible") and offer.get("refresh_prompt")
                and offer.get("state") in ("available", "ready", "unavailable")):
            return self.transport.for_you_action(
                binding, context=offer["context"], operation="refresh", text=offer["refresh_prompt"],
                message_id="pi-for-you-" + uuid4().hex, scope_current=current)
        return response

    @Slot()
    def closeForYou(self):
        if self._for_you_visit is None:
            return
        self._for_you_visit = None
        self._for_you_loading = False
        self.forYouChanged.emit()

    @Slot(object, object)
    def _finish_for_you_open(self, visit, observation):
        if self._for_you_visit is not visit:
            return
        self._for_you_loading = False
        response, observed_at = observation
        if visit[1] == self._for_you_open_scope():
            scope = visit[1][0]
            if isinstance(response, dict) and response.get("success") is True:
                self._receive_for_you(scope, response.get("for_you"), observed_at)
            elif not self.forYouOffer.get("awaiting_confirmation"):
                self._receive_for_you(scope, None, observed_at)
        self.forYouChanged.emit()

    @Property("QVariantMap", notify=forYouChanged)
    def forYouOffer(self):
        if not self.forYouDetailOpen:
            return {}
        return self._for_you.state(self._for_you_scope(), self._clock.now(),
                                   available=self._for_you_available())

    def _update_for_you_presentation(self):
        if self._for_you_visit is not None and not self.forYouDetailOpen:
            self.closeForYou()
        state = self.forYouOffer
        entry = self.forYouAvailable
        if self._for_you_presentation != state or self._for_you_entry != entry:
            self._for_you_presentation = state
            self._for_you_entry = entry
            self.forYouChanged.emit()

    def _receive_for_you(self, scope, value, observed_at):
        if scope is not None:
            value = decode_for_you(value, scope[1], self._session.get("mood_revision"))
            if value.get("visible"):
                value["settings"] = self._for_you_settings()
            self._for_you.observe(scope, value, observed_at)
        self._update_for_you_presentation()

    @Slot(str, str, str)
    def forYouAction(self, offer_id, operation, action_id):
        if not self.forYouDetailOpen or operation != "select":
            return
        scope = self._for_you_scope()
        request = self._for_you.begin(scope, self._clock.now(), offer_id, operation, action_id,
                                      available=self._for_you_available())
        if request is None:
            return
        binding = scope[0]
        action_scope = (scope, self._view_epoch, self._for_you_settings())
        self._update_for_you_presentation()

        def current():
            return (action_scope == (self._for_you_scope(), self._view_epoch, self._for_you_settings())
                    and self._for_you.current(scope, request, self._clock.now()))

        def execute():
            response = None
            try:
                if current():
                    response = self.transport.for_you_action(
                        binding, **request, message_id="pi-for-you-" + uuid4().hex, scope_current=current)
            except SessionError:
                pass  # The sent operation may have succeeded. Refresh the projection without replay.
            self._forYouReady.emit(action_scope, request, (response, self._clock.now()))

        try:
            self.backend._question_executor.submit(execute)
        except RuntimeError:
            self._for_you.finish(request)
            self._update_for_you_presentation()

    @Slot(object, object, object)
    def _finish_for_you(self, action_scope, request, observation):
        if not self._for_you.finish(request):
            return
        scope = self._for_you_scope()
        if action_scope == (scope, self._view_epoch, self._for_you_settings()):
            response, observed_at = observation
            if isinstance(response, dict) and response.get("success") is True and "for_you" in response:
                self._receive_for_you(scope, response["for_you"], observed_at)
            self.refresh()
        self._update_for_you_presentation()

    def _forecast_owner_scope(self):
        if owner := self._active_conversation_scope():
            return (*owner, self._owner_epoch, self._view_epoch)

    def _horizon_scope(self, playback):
        forecast_scope = self._forecast.scope
        if (forecast_scope is None or playback.get("state") != "playing"
                or forecast_scope[-2:] != (playback.get("item_id"), playback.get("source_url"))):
            return None
        if owner := self._forecast_owner_scope():
            return owner, forecast_scope

    def horizon_artwork_lease(self):
        now = self._clock.now()
        if (self._forecast_visible and now < self._forecast.deadline
                and any(section["id"] == "current" for section in self._forecast.value["sections"])):
            scope = self._horizon_scope(session_playback(self._session))
            lease = self._horizon_preview.artwork(scope, now)
            if scope is not None and lease is not None:
                binding, *_ = scope[0]
                lease["scope"] = scope
                lease["deadline"] = min(lease["deadline"], self._forecast.deadline)
                return binding, lease
        return None, None

    def _expire_history_headers(self, now):
        expired = {row["session_id"] for row in self._sessions
            if row.get("_history_deadline") is not None and row["_history_deadline"] <= now}
        deadline = self._timeline.get("_session_deadline")
        if deadline is not None and deadline <= now:
            expired.add(self._timeline.get("session", {}).get("session_id"))
        if not expired:
            return False
        self._sessions = [row for row in self._sessions if row["session_id"] not in expired]
        self._history_cursor = ""
        # Keep the displayed-page budget so the next fresh traversal need not collapse.

        if self._timeline.get("session", {}).get("session_id") in expired:
            self._timeline = {}
            self._saved_timeline_binding = None
            self._saved_summary_binding = None
            self._timeline_trail = []
        if self._search.get("session_id") in expired:
            self._search = {}
        if self._selection.get("kind") == "selected_entry" and self._selection.get("session_id") in expired:
            self._withdraw_question()
            self._history_selection_dirty = True
        return True

    def _on_deadline_tick(self):
        self._expire()
        cfg = self.backend.cfg
        if (not self._forecast_visible or not self._view_active or not self._foreground
                or not cfg.paired or not cfg.device_token or self.backend.demoMode or self._connection_offline
                or self._running or self.busy or self._question_running
                or effective_session_refresh_seconds(cfg) <= _FORECAST_REFRESH_LEAD_SECONDS):
            return
        forecast = self._forecast
        header, _, revoked = self._runtime_header()
        if revoked or not header["forecast_supported"] or forecast.session_id != header["session_id"]:
            return
        now = self._clock.now()
        if forecast.handoff_pending(self._forecast_owner_scope(), now):
            if now >= self._forecast_refresh_after:
                self._forecast_refresh_after = now + _FORECAST_REFRESH_LEAD_SECONDS
                self.refresh()
            return
        if not forecast.value.get("sections"):
            return
        target = (forecast.session_id, forecast.revision)
        if (target == self._forecast_refresh_attempt or now < self._forecast_refresh_after
                or not 0 < forecast.deadline - now <= _FORECAST_REFRESH_LEAD_SECONDS):
            return
        self._forecast_refresh_attempt = target
        self._forecast_refresh_after = now + _FORECAST_REFRESH_LEAD_SECONDS
        self.refresh()

    def _expire(self):
        now = self._clock.now()
        self._update_for_you_presentation()
        self._reconcile_moment_insight()
        headers_expired = self._expire_history_headers(now) or self._history_dirty
        self._history_dirty = False
        if self._history_selection_dirty:
            self._history_selection_dirty = False
            self.selectionInvalidated.emit()
        receipt_expired = self._question_receipt.get("retained_until", float("inf")) <= now
        offer_expired = bool(self._reply_playback and self._reply_playback["deadline"] <= now)
        if offer_expired:
            self._reply_playback = {}
        queue_notice_expired = self._current_reply.get("queue_notice", {}).get("deadline", float("inf")) <= now
        if queue_notice_expired:
            self._current_reply.pop("queue_notice", None)
        if receipt_expired:
            self._question_receipt = {}
            self._question_status = ""
        projected = live_presentations(self._session, now=now)
        idle_changed = self._observe_flow_idle(now)
        forecast_changed = self._forecast.expire(now) or self._forecast_dirty
        self._forecast_dirty = False
        handoff_changed = self._forecast.expire_handoff(self._forecast_owner_scope(), now)
        horizon_changed = self._horizon_preview.expire(self._horizon_scope(session_playback(self._session)), now)
        changed = (headers_expired or forecast_changed or receipt_expired or offer_expired or queue_notice_expired or idle_changed
                   or handoff_changed or horizon_changed or projected != self._moments or self._current_reply_dirty)
        self._current_reply_dirty = False
        if self._pending_question and not self._pending_question_valid():
            self._withdraw_question()
            self._question_status = "reference_unavailable"
            changed = True
        if self._question_reference and self._question_reference != refresh_moment_reference(self._session, self._question_reference, now=now):
            self._withdraw_question()
            changed = True
        self._moments = projected
        if self._timeline:
            retained = [row for row in self._timeline.get("entries", [])
                        if (timestamp(row.get("retained_until")) or 0) > now]
            if retained != self._timeline.get("entries", []):
                self._timeline = {**self._timeline, "entries": retained}
                changed = True
        if self._search:
            retained_matches = [row for row in self._search.get("matches", [])
                                if (timestamp(row.get("retained_until")) or 0) > now]
            if retained_matches != self._search.get("matches", []):
                self._search = {}
                self._error = "unavailable"
                changed = True
        cached = self._archive_search_context
        if cached and (now >= cached["deadline"]
                       or ("result" in cached and self._archive_search_expired(now, cached["result"]))):
            self._archive_search_context = None
        if self._archive_search_expired(now):
            self._archive_search = {"query": self._archive_search["query"], "error": "unavailable"}
            self._archive_search_context = None
            changed = True
        flow_reader = self._flow_reader
        if flow_reader and flow_reader.expired(now):
            self._reset_flow_reader()
            changed = True
        retained_flow = [row for row in self._retained_flow if (timestamp(row.get("retained_until")) or 0) > now]
        if retained_flow != self._retained_flow:
            self._retained_flow = retained_flow
            changed = True
        retained_conversation = [row for row in self._conversation if (timestamp(row.get("retained_until")) or 0) > now]
        if retained_conversation != self._conversation:
            self._conversation = retained_conversation
            changed = True
        if not self._selection_valid():
            self._withdraw_question()
            self._question_status = "reference_unavailable"
            self.selectionInvalidated.emit()
            changed = True
        if self._current_reply and not self._current_reply_valid():
            self._current_reply = {}
            self._current_reply_binding = None
            self._question_status = "reference_unavailable"
            changed = True
        if changed:
            self.changed.emit()

    def _pending_question_valid(self):
        try:
            return (bool(self._question_running) and self._foreground and self._composer_supported()
                and self._pending_question_binding == self.transport.binding()
                and self._pending_question.get("session_id") == self._session.get("session_id")
                and (not self._connection_offline or not self._question_reference.get("requested"))
                and (self._pending_question.get("preserve_selection") or self._selection_valid())
                and (not self._question_reference or self._question_reference == refresh_moment_reference(
                    self._session, self._question_reference, now=self._clock.now())))
        except SessionError:
            return False

    def _current_reply_valid(self):
        try:
            return (self._composer_supported() and self._foreground
                and self._current_reply_binding == self.transport.binding()
                and (self._current_reply.get("reference") or self._active_conversation_scope() is not None)
                and self._observed_reply_valid(self._current_reply))
        except SessionError:
            return False

    def _submitted_question_target(self, session_id):
        if not session_id or not self._foreground or not self._view_active or not self._composer_supported():
            return {}
        pending = self._pending_question
        if pending.get("session_id") == session_id:
            request_id = pending["client_message_id"]
            if self._retained_conversation_scope() == (self._pending_question_binding, session_id):
                entry_id = _conversation_question_entry(self._conversation, request_id, self._clock.now())
                if entry_id:
                    return {"session_id": session_id, "client_message_id": request_id,
                            "kind": "retained", "entry_id": entry_id}
            return {"session_id": session_id, "client_message_id": request_id, "kind": "pending"}
        reply = self._current_reply
        if reply.get("session_id") == session_id and reply.get("client_message_id"):
            return {"session_id": session_id, "client_message_id": reply["client_message_id"], "kind": "current"}
        receipt = self._question_receipt
        if (receipt.get("confirmed") and receipt.get("session_id") == session_id
                and receipt.get("retained_until", 0) > self._clock.now()
                and self._retained_conversation_scope()):
            entry_id = confirmed_question_entry(self._conversation, receipt, role="user")
            if entry_id:
                return {"session_id": session_id, "client_message_id": receipt["client_message_id"],
                        "kind": "retained", "entry_id": entry_id}
        return {}

    def _composer_supported(self):
        if self.backend.demoMode:
            return self._session.get("runtime_state") == "active"
        return (self._history_supported() and self._caps.get("capabilities", {}).get("ask_dj_contextual_dialogue") is True
                and type(self._caps.get("contract_versions", {}).get("ask_dj_contextual_dialogue")) is int
                and self._caps["contract_versions"]["ask_dj_contextual_dialogue"] == 1
                and self._session.get("runtime_state") == "active"
                and private_scope_allowed(self))

    def _selection_valid(self):
        if not self._selection:
            return True
        selected = self._selection
        if selected["kind"] == "selected_moment":
            return (bool(self._selected_moment_reference) and self._selected_moment_reference
                    == moment_reference(self._session, selected, now=self._clock.now()))
        return self._entry_selection_valid(selected, self._selection_source)

    def ask_dj_session_destination(self):
        if self._foreground and self._composer_supported():
            return self.runtimeHeader["session_id"]
        return ""

    def ask_dj_forecast_reply(self, response, receipt, request, *, session=None):
        return current_forecast_reply(response, receipt, request, self._session if session is None else session, self._caps,
                                      now=self._clock.now(), language=self.backend.cfg.language)

    def ask_dj_observed_reply_valid(self, reply):
        return (reply["session_id"] == self.ask_dj_session_destination()
                and self._observed_reply_valid(reply))

    def _observed_reply_valid(self, reply):
        previous = reply.get("previous_track", {})
        return ((not previous.get("entry_id") or bool(self._without_withdrawn_entries([previous])))
                and reply_valid(reply, self._session, now=self._clock.now(), caps=self._caps))

    def ask_dj_playback_anchor(self):
        return session_playback(self._session).get("item_id")

    def read_previous_track_entry(self, binding, response, receipt, session_id):
        observation = previous_track_observation(response, receipt)
        if observation.get("state") == "unknown":
            return {}
        reference = previous_track_reference(observation, session_id)
        if not reference:
            return None
        source_session_id, entry_id = reference
        try:
            opened = self.transport.open_entry(binding, source_session_id, entry_id)
            opened_entry(opened, source_session_id, entry_id, now=self._clock.now())
            return opened["entry"] if opened["read_only"] == (not session_id) else None
        except SessionError as exc:
            if exc.category in {"denied", "unpaired", "context_changed"}:
                raise
            return None

    def ask_dj_context_entry(self, message_id, context_rows):
        if not message_id or not self._foreground:
            return {}
        rows = context_rows
        if (self._bootstrap_current() and self._bootstrap_private
                and self._history_supported() and self._supports_contextual_dialogue(self._caps)):
            rows = rows + self._retained_flow + self._timeline.get("entries", [])
        return ask_dj_context_entry(message_id, self._without_withdrawn_entries(rows), now=self._clock.now())

    def _entry_selection_valid(self, selected, source):
        return self._entry_selection_row(selected, source) is not None

    def _entry_selection_row(self, selected, source):
        if source == "flow":
            session_id, rows = self._session.get("session_id"), self._retained_flow
        else:
            session_id, rows = self._timeline.get("session", {}).get("session_id"), self._timeline.get("entries", [])
        if selected["session_id"] != session_id:
            return None
        now = self._clock.now()
        return next((row for row in rows
                     if row["session_id"] == session_id and row["entry_id"] == selected["entry_id"]
                     and row.get("state") != "source_withdrawn"
                     and (timestamp(row.get("retained_until")) or 0) > now), None)

    def _active_conversation_scope(self, *, question_error=""):
        sid = self._session.get("session_id")
        if (not sid or not self._foreground or not self._view_active or self.backend.demoMode
                or self._session.get("runtime_state") != "active" or not self._loaded
                or (self._error and self._error != question_error)
                or self._connection_offline or self._running_action in ("start", "end")
                or not private_scope_allowed(self)):
            return None
        try:
            binding = self.transport.binding()
            if private_binding_allowed(binding):
                return binding, sid
        except SessionError:
            pass
        return None

    def _clear_question_recovery(self):
        self._question_review_generation += 1
        had_record = self._unconfirmed_question is not None
        self._unconfirmed_question = None
        return had_record

    def _record_question_delivery(self, scope, request_id):
        self._question_status = "accepted_unavailable"
        self._unconfirmed_question = {"scope": scope, "epoch": self._question_epoch,
            "request_id": request_id, "action": "refresh", "error": "", "delivery_confirmed": True}

    def _reply_playback_view(self):
        offer, receipt = self._reply_playback, self._question_receipt
        if not offer or offer["deadline"] <= self._clock.now():
            return {}
        entry_id = offer.get("reply_id")
        if entry_id:
            reply = self._current_reply
            if (self._active_conversation_scope() != (offer["binding"], reply.get("session_id"))
                    or reply.get("reply_id") != entry_id or not self._current_reply_valid()):
                return {}
        else:
            scope = self._retained_conversation_scope()
            if not scope or scope != (offer["binding"], receipt.get("session_id")):
                return {}
            entry_id = confirmed_question_entry(self._conversation, receipt)
            if not entry_id:
                return {}
            entry = self._entry_selection_row({"session_id": scope[1], "entry_id": entry_id}, "flow")
            if (not entry or entry.get("origin_message_id") != offer["origin"]
                    or entry.get("text") not in (offer["text"], offer["caption"])):
                return {}
        return {"entry_id": entry_id, "choices": [dict(choice) for choice in offer["choices"].values()],
                "sending": self._reply_playback_busy, "output": offer["output"],
                **({"queue_source_url": offer["queue_source_url"], "show_queue_heading": offer["show_queue_heading"]}
                   if offer.get("queue_source_url") and not offer["output"] else {})}

    def _remember_reply_playback(self, offer, binding):
        result_id = offer["result_id"]
        deadlines = self._reply_playback_deadlines
        deadline = min(offer["deadline"], deadlines.get(result_id, float("inf")))
        if result_id not in deadlines and len(deadlines) == 32:
            del deadlines[next(iter(deadlines))]
        deadlines[result_id] = deadline
        self._reply_playback = {**offer, "deadline": deadline, "binding": binding}

    @Slot(str, str, result=bool)
    def playReplyChoice(self, entry_id, action_id):
        offer = self._reply_playback
        if (self.busy or self.questionBusy or self._reply_playback_busy
                or self._reply_playback_view().get("entry_id") != entry_id
                or action_id not in offer.get("choices", {})):
            return False
        self._launch("reply_playback", {"entry_id": entry_id, "action_id": action_id,
            "result_id": offer["result_id"], "session_id": self._session["session_id"],
            "client_message_id": "pi-play-" + uuid4().hex})
        return self._reply_playback_busy == action_id

    def _question_recovery(self):
        receipt = self._question_receipt
        if (self._question_status == "accepted_unavailable" and self._foreground and self._view_active
                and self._composer_supported() and receipt.get("session_id") == self._session.get("session_id")
                and len(receipt.get("entry_ids", ())) == 2):
            return {"action": "refresh"}
        record = self._unconfirmed_question
        if not record:
            return {}
        expected_statuses = ({"accepted_unavailable"} if record.get("delivery_confirmed")
                             else {"uncertain", "failed", "busy", "reference_unavailable", "agent_unavailable"})
        if (self._question_status not in expected_statuses or self._question_receipt
                or record["epoch"] != self._question_epoch
                or not self._composer_supported()
                or self._active_conversation_scope(question_error=record["error"]) != record["scope"]):
            self._clear_question_recovery()
            return {}
        retry = record.get("retry")
        if retry:
            selected = retry["selected"]
            if ((selected.get("kind") == "selected_entry"
                    and not self._entry_selection_valid(selected, retry["selection_source"]))
                    or (selected.get("kind") == "selected_moment"
                        and retry["live_reference"] != refresh_moment_reference(
                            self._session, retry["live_reference"], now=self._clock.now()))):
                self._clear_question_recovery()
                self._question_status = "reference_unavailable"
                return {}
        return {"action": record["action"], "request_id": record["request_id"]}

    def question_delete_target(self):
        recovery = self._question_recovery()
        record = self._unconfirmed_question
        if not (recovery and record and record["error"] == "uncertain" and not record.get("delivery_confirmed")):
            return {}
        return {"session_id": record["scope"][1], "request_id": recovery["request_id"]}

    def _unconfirmed_question_view(self):
        recovery = self._question_recovery()
        record = self._unconfirmed_question
        if not (recovery and record and record["error"] == "uncertain" and record.get("text")):
            return {}
        return {"text": record["text"]}

    def withdraw_question_status(self, session_id, request_id):
        if self.question_delete_target() == {"session_id": session_id, "request_id": request_id}:
            self._question_status = ""

    @Slot(str, result=str)
    def reviewUnconfirmedQuestion(self, request_id):
        if self.busy or self.questionBusy or self._selection:
            return ""
        if self._question_recovery() != {"action": "review", "request_id": request_id}:
            return ""
        body = self._unconfirmed_question["text"]
        self._clear_question_recovery()
        self.changed.emit()
        return body

    @Slot(str, result=bool)
    def retryBusyQuestion(self, request_id):
        if self.busy or self.questionBusy or self.refreshing or self._selection:
            return False
        previous_status = self._question_status
        if self._question_recovery() != {"action": "retry", "request_id": request_id}:
            if self._question_status != previous_status:
                self.changed.emit()
            return False
        retry = self._unconfirmed_question["retry"]
        self._launch("question", {**retry, "preserve_selection": True, "retry_attempt": True})
        return bool(self._question_running)

    def _retained_conversation_scope(self):
        if not self._flow_window or not self._history_supported():
            return None
        scope = self._active_conversation_scope()
        return scope if self._flow_window[:2] == scope else None

    def _authorized_retained_conversation(self, session_id, entry_id):
        scope = self._retained_conversation_scope()
        if not scope or scope[1] != session_id:
            return None
        row = self._entry_selection_row({"session_id": session_id, "entry_id": entry_id}, "flow")
        if (not row or (row.get("kind"), row.get("role")) not in (("conversation_user", "user"), ("conversation_dj", "assistant"))
                or row.get("input_type") not in ("text", "voice") or not text(row.get("turn_id"), 128)
                or not text(row.get("text")).strip()):
            return None
        return scope, row

    def _feedback_reference(self, session_id, entry_id):
        authorized = self._authorized_retained_conversation(session_id, entry_id)
        if not authorized:
            return None
        scope, row = authorized
        if row["role"] != "assistant":
            return None
        return (scope, entry_id, row["turn_id"], row["retained_until"], row["text"])

    def _authorized_current_reply(self):
        reply = self._current_reply
        scope = self._active_conversation_scope() if reply.get("reference") else None
        if not scope or not self._current_reply_valid() or self._current_reply_binding != scope[0]:
            return None
        return scope, reply

    def _current_feedback_reference(self):
        authorized = self._authorized_current_reply()
        if not authorized:
            return None
        scope, reply = authorized
        reference = reply["reference"]
        body_digest = sha256(reply["text"].encode("utf-8", errors="surrogatepass")).digest()
        return (scope, reply["reply_id"], reference["signature"], reference["deadline"], body_digest)

    @Slot(str, str, bool, str, result=str)
    def currentConversationDraft(self, session_id, reply_id, question, displayed_text):
        if self.busy or self.questionBusy or self._selection:
            return ""
        authorized = self._authorized_current_reply()
        if not authorized:
            return ""
        (_, active_session_id), reply = authorized
        if session_id != active_session_id or reply_id != reply["reply_id"]:
            return ""
        return _conversation_draft_text(reply["question_text" if question else "text"], displayed_text)

    @Slot(str, str, str, str, result=str)
    def retainedConversationDraft(self, session_id, entry_id, turn_id, displayed_text):
        if self.busy or self.questionBusy or self._selection or not self._composer_supported():
            return ""
        authorized = self._authorized_retained_conversation(session_id, entry_id)
        if not authorized:
            return ""
        _, row = authorized
        return _conversation_draft_text(row["text"], displayed_text) if row["turn_id"] == turn_id else ""

    @Property(str, notify=changed)
    def replyFeedbackAnswer(self):
        if self._reply_feedback is None:
            return ""
        current, selected = self._reply_feedback
        reference = (self._current_feedback_reference() if current
                     else self._feedback_reference(selected[0][1], selected[1]))
        if selected == reference:
            return self._current_reply["text"] if current else selected[-1]
        return ""

    @Slot(str, str, result=bool)
    def beginReplyFeedback(self, session_id, entry_id):
        reference = self._feedback_reference(session_id, entry_id)
        self._reply_feedback = (False, reference) if reference else None
        self.changed.emit()
        return self._reply_feedback is not None

    @Slot(str, str, result=bool)
    def beginCurrentReplyFeedback(self, session_id, reply_id):
        reference = self._current_feedback_reference()
        self._reply_feedback = ((True, reference)
                                if reference and reference[0][1] == session_id and reference[1] == reply_id
                                else None)
        self.changed.emit()
        return self._reply_feedback is not None

    @Slot()
    def clearReplyFeedback(self):
        if self._reply_feedback is not None:
            self._reply_feedback = None
            self.changed.emit()

    @Slot(str, str, result=bool)
    def copyReplyFeedback(self, note, edited_answer):
        return bool(self.replyFeedbackAnswer and self.backend._copy_ask_dj_feedback(note, edited_answer.strip()))

    @Slot(result=bool)
    def openReplyFeedbackIssue(self):
        return bool(self.replyFeedbackAnswer and self.backend.openFeedbackIssue("ask_dj"))

    def _selection_preview(self):
        if (self._selection.get("kind") != "selected_entry"
                or not self._foreground or not self._composer_supported()):
            return {}
        return retained_contribution_preview(self._entry_selection_row(self._selection, self._selection_source))

    def ask_dj_selection_preview(self, selected, context_rows, *, saved):
        if saved:
            return retained_contribution_preview(self._entry_selection_row(selected, "timeline"))
        now = self._clock.now()
        preview = next((row["preview"] for row in context_rows
                        if row.get("session_id") == selected["session_id"] and row.get("entry_id") == selected["entry_id"]
                        and row.get("state") != "source_withdrawn" and row.get("preview")
                        and (timestamp(row.get("retained_until")) or 0) > now), {})
        if preview or not (self._bootstrap_current() and self._bootstrap_private):
            return preview
        row = self._entry_selection_row(selected, "timeline") or self._entry_selection_row(selected, "flow")
        return retained_contribution_preview(row)

    @Slot()
    def clearSelection(self):
        if self._selection:
            self._selection = {}
            self._selected_moment_reference = {}
            self.changed.emit()

    @Slot(str, str, result=bool)
    def selectMoment(self, session_id, moment_id):
        self._history_selection_dirty = False
        selected = {"kind": "selected_moment", "session_id": session_id, "moment_id": moment_id}
        self._selected_moment_reference = moment_reference(self._session, selected, now=self._clock.now())
        self._selection = selected if self._selected_moment_reference else {}
        self.changed.emit()
        return bool(self._selection)

    @Slot(str, str, result=bool)
    def selectEntry(self, session_id, entry_id):
        self._selection_source = "timeline"
        self._history_selection_dirty = False
        self._selection = {"kind": "selected_entry", "session_id": session_id, "entry_id": entry_id}
        valid = self._selection_valid()
        if not valid:
            self._selection = {}
        self.changed.emit()
        return valid

    @Slot(str, str, result=bool)
    def selectFlowEntry(self, session_id, entry_id):
        # A Flow click cannot borrow authority from a separately retained detail page.
        if not self._foreground or self._interactive_read_or_write or self._question_running or not self._composer_supported():
            return False
        selected = {"kind": "selected_entry", "session_id": session_id, "entry_id": entry_id}
        if not self._entry_selection_valid(selected, "flow"):
            return False
        self._history_selection_dirty = False
        self._selection_source = "flow"
        self._selection = selected
        self.changed.emit()
        return True

    @Slot(str, result=bool)
    def sendQuestion(self, body):
        if self.busy or self._question_running or not self._foreground or not self._composer_supported() or not isinstance(body, str) or not 1 <= len(body.strip()) <= 4000:
            return False
        if self.backend.demoMode:
            self._append_demo_entry("conversation_user", body.strip())
            reply_id = self._append_demo_entry("conversation_dj", translate(self.backend.cfg.language, "demo_dj_answer"))
            self.changed.emit()
            self.questionConfirmed.emit(reply_id)
            return True
        if not self._selection_valid():
            self._selection = {}
            self._error = "context_changed"
            self.selectionInvalidated.emit()
            self.changed.emit()
            return False
        request = {"text": body.strip(), "client_message_id": "pi-turn-" + uuid4().hex,
            "session_id": self._session["session_id"], "selected": deepcopy(self._selection)}
        if request["selected"].get("kind") == "selected_moment":
            request["live_reference"] = self._selected_moment_reference
        self._launch("question", request)
        return bool(self._question_running)

    @Slot(str, str, result=bool)
    def exploreMoment(self, session_id, moment_id):
        return self._explore_contribution({"kind": "selected_moment", "session_id": session_id, "moment_id": moment_id})

    @Slot(str, str, result=bool)
    def exploreRequestedMoment(self, session_id, moment_id):
        reference = self._requested_moments.dialogue_reference(session_id, moment_id)
        return bool(reference and self._explore_contribution(reference["selected"], live_reference=reference))

    @Slot(str, str, result=bool)
    def exploreFlowEntry(self, session_id, entry_id):
        return self._explore_entry(session_id, entry_id, "flow")

    @Slot(str, str, result=bool)
    def exploreSavedEntry(self, session_id, entry_id):
        return self._explore_entry(session_id, entry_id, "timeline")

    @Slot(str, str, str, result=bool)
    def discoverMusicOrigin(self, session_id, contribution_id, source):
        if source != "timeline" and session_id != self._session.get("session_id"):
            return False
        question = translate(self.backend.cfg.language, "music_origin_discover_question")
        if source == "requested":
            reference = self._requested_moments.dialogue_reference(session_id, contribution_id, discover_original=True)
            return bool(reference and self._explore_contribution(reference["selected"], question=question,
                                                                 live_reference=reference))
        if source == "moment":
            selected = {"kind": "selected_moment", "session_id": session_id, "moment_id": contribution_id}
            row = next((card for card in live_presentations(self._session, now=self._clock.now())
                        if card["moment_id"] == contribution_id), None)
            selection_source = ""
        elif source in ("flow", "timeline"):
            selected = {"kind": "selected_entry", "session_id": session_id, "entry_id": contribution_id}
            if source == "timeline" and not self._entry_exploration_valid(selected, source):
                return False
            row = self._entry_selection_row(selected, source)
            selection_source = source
        else:
            return False
        origin = (row or {}).get("music_origin_display", {})
        if not origin.get("can_discover_original"):
            return False
        return self._explore_contribution(selected, selection_source=selection_source, question=question)

    def _explore_entry(self, session_id, entry_id, source):
        selected = {"kind": "selected_entry", "session_id": session_id, "entry_id": entry_id}
        if not self._entry_exploration_valid(selected, source):
            return False
        return self._explore_contribution(selected, selection_source=source)

    def saved_exploration_question(self, selected, *, discover_original=False):
        if not self.saved_question_available(selected):
            return ""
        question = self._standalone_exploration_question()
        if not question or not discover_original:
            return question
        row = self._entry_selection_row(selected, "timeline")
        if not row or not row.get("music_origin_display", {}).get("can_discover_original"):
            return ""
        return translate(self.backend.cfg.language, "music_origin_discover_question")

    def _standalone_saved_composer(self):
        return (not self.backend.demoMode and self._foreground
                and not self._session and self._history_supported() and self._supports_contextual_dialogue(self._caps)
                and private_scope_allowed(self))

    def saved_question_available(self, selected):
        return (not self.busy and not self._question_running and self._standalone_saved_composer()
                and self._entry_exploration_valid(selected, "timeline"))

    def _standalone_exploration_question(self):
        return contribution_question(self._caps, self.backend.cfg.language) if self._standalone_saved_composer() else ""

    def _entry_exploration_valid(self, selected, source):
        entry = self._entry_selection_row(selected, source)
        if entry is None:
            return False
        if entry["kind"] not in {"dj_moment", "playback_observed", "conversation_dj"}:
            return False
        playback = entry.get("historical_playback") or {}
        return any(text(value).strip()
                   for value in (entry.get("text"), playback.get("title"), playback.get("artist"), playback.get("album")))

    def _explore_contribution(self, selected, *, selection_source="", question="", live_reference=None):
        if (self.busy or self._question_running or not self._foreground
                or (not self._view_active and selection_source != "timeline")
                or self.backend.demoMode or not self._composer_supported()):
            return False
        question = question or contribution_question(self._caps, self.backend.cfg.language)
        if live_reference is None:
            live_reference = moment_reference(self._session, selected, now=self._clock.now())
        if not question or (selected["kind"] == "selected_moment" and not live_reference):
            return False
        self._launch("question", {"text": question, "client_message_id": "pi-turn-" + uuid4().hex,
            "session_id": self._session["session_id"], "selected": selected, "live_reference": live_reference,
            "preserve_selection": True, "selection_source": selection_source})
        return bool(self._question_running)

    def _search_supported(self):
        features = self._caps.get("capabilities", {})
        versions = self._caps.get("contract_versions", {})
        return (self._history_supported() and isinstance(features, dict) and isinstance(versions, dict)
                and features.get("session_flow_text_search") is True
                and type(versions.get("session_flow_text_search")) is int
                and versions["session_flow_text_search"] == 1)

    def has_capability_snapshot(self) -> bool:
        return bool(self._caps)

    def supports_current_track_insight(self, snapshot: dict | None = None) -> bool:
        caps = self._caps if snapshot is None else snapshot
        features = caps.get("capabilities", {})
        versions = caps.get("contract_versions", {})
        return (isinstance(features, dict) and isinstance(versions, dict)
                and features.get("current_track_insight_subject_v1") is True
                and type(versions.get("current_track_insight_subject")) is int
                and versions["current_track_insight_subject"] == 1)

    def moment_insight_offer(self):
        header, _, revoked = self._runtime_header()
        if (revoked or self.backend.demoMode or not self._foreground or not self._view_active
                or self._connection_offline or header["runtime_state"] != "active"
                or not private_scope_allowed(self) or not self._moment_insight_supported()):
            return {}
        now = self._clock.now()
        for card in self._moments:
            offer = card.get("insight_navigation")
            if not card["current"] or not offer or offer["reference"]["session_id"] != header["session_id"]:
                continue
            display_expiry = timestamp(card["display_expires_at"])
            if display_expiry is not None and now < min(display_expiry, offer["expires_at"]):
                return deepcopy(offer)
        return {}

    def _moment_insight_supported(self):
        features = self._caps.get("capabilities")
        versions = self._caps.get("contract_versions")
        return (isinstance(features, dict) and features.get("moment_track_insight_navigation_v1") is True
                and isinstance(versions, dict) and type(versions.get("moment_track_insight_navigation")) is int
                and versions["moment_track_insight_navigation"] == 1)

    @Property("QVariantMap", notify=momentInsightChanged)
    def momentTrackInsight(self):
        request = self._moment_insight
        if not request or not self._moment_insight_scope_current(request):
            return {}
        if not self._moment_insight_admitted(request):
            return {"status": "expired"}
        if request["style"] != self.track_insight_session_style():
            return {"status": "context_changed", "retryable": True}
        return deepcopy(request["view"])

    @Slot(str)
    def openMomentTrackInsight(self, action_id):
        if self._moment_insight:
            return
        offer = self.moment_insight_offer()
        if not offer or offer["reference"]["action_id"] != action_id:
            return
        try:
            binding = self.transport.binding()
        except SessionError:
            return
        request = {
            "reference": offer["reference"], "deadline": offer["expires_at"], "binding": binding,
            "style": self.track_insight_session_style(), "view": {},
        }
        self._moment_insight = request
        if not self._moment_insight_current(request):
            self._moment_insight = None
            return
        self._fetch_moment_insight(request)

    @Slot()
    def retryMomentTrackInsight(self):
        self._reconcile_moment_insight()
        request = self._moment_insight
        if (request and self._moment_insight_admitted(request)
                and (request["view"].get("retryable") or request["view"].get("status") == "ready")):
            request["style"] = self.track_insight_session_style()
            self._fetch_moment_insight(request, manual=True)

    def _fetch_moment_insight(self, request, *, manual=False):
        attempt = request["attempt"] = object()
        _, _, mood, *_ = request["style"]
        request["view"] = {"status": "loading"}
        self._schedule_moment_insight_expiry(request)
        self.momentInsightChanged.emit()

        def fetch():
            if request["attempt"] is not attempt or not self._moment_insight_current(request):
                return
            started = self._clock.now()
            try:
                data = self.transport.moment_track_insight(request["binding"], request["reference"], mood=mood)
                result = (data, started, "")
            except SessionError as error:
                result = (None, started, error.category)
            self._momentInsightReady.emit(request, attempt, (*result, manual))

        self.backend._executor.submit(fetch)

    @Slot()
    def closeMomentTrackInsight(self):
        if self._moment_insight is not None:
            self._moment_insight_timer.stop()
            self._moment_insight = None
            self.momentInsightChanged.emit()

    def _moment_insight_scope_current(self, request):
        if (self._moment_insight is not request or not self._foreground or not self._view_active
                or self._connection_offline or not private_scope_allowed(self)
                or getattr(self.backend, "versionMismatchVisible", False)
                or not self._moment_insight_supported()
                or self._session.get("runtime_state") != "active"
                or self._session.get("session_id") != request["reference"]["session_id"]):
            return False
        try:
            return request["binding"] == self.transport.binding()
        except SessionError:
            return False

    def _moment_insight_current(self, request):
        return (self._moment_insight_admitted(request)
                and request["style"] == self.track_insight_session_style())

    def _moment_insight_admitted(self, request):
        if (not self._moment_insight_scope_current(request) or request["view"].get("status") == "expired"
                or self._clock.now() >= request["deadline"]):
            return False
        reference = request["reference"]
        authority = (self._session.get("broadcast") or {}).get("native_delivery")
        if (not isinstance(authority, dict) or authority.get("session_id") != reference["session_id"]
                or type(authority.get("schema_version")) is not int or authority["schema_version"] != 1
                or authority.get("revocation_scope") != "session"):
            return False
        admissions = authority.get("admissions")
        if not isinstance(admissions, list):
            return False
        matching = [grant for grant in admissions if isinstance(grant, dict) and grant.get("moment_id") == reference["moment_id"]]
        return (len(matching) == 1 and matching[0].get("qualification") == "qualified"
                and (timestamp(matching[0].get("source_expires_at")) or 0) > self._clock.now())

    def _schedule_moment_insight_expiry(self, request):
        remaining = request["deadline"] - self._clock.now()
        self._moment_insight_timer.start(max(1, ceil(1000 * min(remaining, 600))))

    def _reconcile_moment_insight(self):
        request = self._moment_insight
        if not request:
            return
        if not self._moment_insight_scope_current(request):
            self.closeMomentTrackInsight()
        elif not self._moment_insight_admitted(request):
            self._moment_insight_timer.stop()
            if request["view"].get("status") != "expired":
                request["view"] = {"status": "expired"}
                self.momentInsightChanged.emit()
        else:
            if request["style"] != self.track_insight_session_style() and request["view"].get("status") != "context_changed":
                request["attempt"] = None
                request["view"] = {"status": "context_changed", "retryable": True}
                self.momentInsightChanged.emit()
            if not self._moment_insight_timer.isActive():
                self._schedule_moment_insight_expiry(request)

    @Slot(object, object, object)
    def _apply_moment_insight(self, request, attempt, result):
        if request.get("attempt") is not attempt:
            return
        if not self._moment_insight_current(request):
            if request is self._moment_insight:
                self._reconcile_moment_insight()
            return
        data, started, error, manual = result
        if data is None:
            request["view"] = {
                "status": "expired" if error in {"denied", "expired"} else "unavailable",
                "retryable": error in {"rate_limited", "uncertain"},
            }
        else:
            media_identity = data["subject"].get("media_identity")
            if request.get("media_identity") and media_identity != request["media_identity"]:
                request["view"] = {"status": "unavailable"}
                self.momentInsightChanged.emit()
                return
            request["deadline"] = min(request["deadline"], started + data["subject"]["expires_in"])
            self._schedule_moment_insight_expiry(request)
            if not self._moment_insight_current(request):
                self._reconcile_moment_insight()
                return
            track = data.get("track")
            analysis = data.get("analysis")
            title = text(track.get("title"), 2048).strip() if isinstance(track, dict) else ""
            summary = text(analysis.get("summary")).strip() if isinstance(analysis, dict) else ""
            if title and summary:
                request["media_identity"] = media_identity
                credit = track_insight_verified_credit(analysis)
                summary_key = track_insight_summary_key(summary, analysis.get("basis"), credit)
                cues = analysis.get("listening_cues")
                listening_cues = list(dict.fromkeys(
                    cue for value in cues[:5] if (cue := text(value, 240).strip())
                )) if credit and isinstance(cues, list) else []
                request["view"] = {"status": "ready", "title": title, "summary": summary,
                                   "artist": text(track.get("artist"), 2048).strip(),
                                   "album": text(track.get("album"), 2048).strip(), "credit": credit,
                                   "summary_key": summary_key,
                                   "palette": moment_insight_palette(data.get("visual_profile")),
                                   "listening_cues": listening_cues,
                                   "unmeasured_audio": analysis.get("measured_audio") is False and not summary_key}
                if manual:
                    request["view"]["refreshed"] = True
            else:
                request["view"] = {"status": "unavailable"}
        self.momentInsightChanged.emit()

    def track_insight_session_style(self) -> tuple:
        session = self._session or {}
        if not session.get("session_id"):
            return ()
        broadcast = session.get("broadcast") or {}
        broadcast_session = broadcast.get("session") or {}
        return tuple(session.get(key, broadcast_session.get(key)) for key in (
            "session_id", "runtime_state", "selected_mood", "mood_revision",
            "dj_persona", "persona_revision", "selected_presence", "presence_revision",
        ))

    def ask_dj_help_subject(self):
        header, session, revoked = self._runtime_header()
        if (revoked or not header["session_id"] or header["owner_read_only"]
                or not self._foreground or self._connection_offline or not self._composer_supported()):
            return None
        playback = session_playback(session)
        now = self._clock.now()
        track = ()
        features = {"active_session"}
        if playback:
            updated = timestamp(session["broadcast"]["playback"].get("updated_at"))
            if updated is not None and 0 <= now - updated < 30 and playback["title"] and playback["artist"]:
                track = tuple(playback[key] for key in ("item_id", "state", "title", "artist", "album", "source_url"))
                features.add("current_track")
                if playback["album"]:
                    features.add("current_album")
                forecast = session["broadcast"].get("session_forecast")
                anchor = forecast.get("current_anchor") if isinstance(forecast, dict) else None
                if (isinstance(anchor, dict) and anchor.get("item_id") == track[0]
                        and self._forecast.session_id == header["session_id"] and self._forecast.deadline > now
                        and self._forecast.value.get("state") in {"ready", "limited"}):
                    features.add("forecast_ready")
        return (header["session_id"], self.track_insight_session_style(), track, frozenset(features))

    def _history_supported(self):
        if self._bootstrap_binding is not None and not private_scope_allowed(self):
            return False
        return self._supports_history(self._caps)

    @staticmethod
    def _supports_contextual_dialogue(caps):
        version = caps["contract_versions"].get("ask_dj_contextual_dialogue")
        return (caps["capabilities"].get("ask_dj_contextual_dialogue") is True
                and type(version) is int and version == 1)

    @staticmethod
    def _supports_history(caps):
        features = caps.get("capabilities", {})
        versions = caps.get("contract_versions", {})
        return (isinstance(features, dict) and isinstance(versions, dict)
                and features.get("session_conversation_history") is True
                and type(versions.get("session_history_entries")) is int
                and versions["session_history_entries"] == 2)

    def _summary_supported(self):
        if not (self._foreground and self._history_supported() and private_scope_allowed(self)):
            return False
        features = self._caps["capabilities"]
        version = self._caps["contract_versions"].get("session_history_summary")
        return features.get("session_history_summary") is True and type(version) is int and version == 1

    def _summary_binding_current(self, expected):
        if expected is None or not self._summary_supported():
            return False
        try:
            binding = self.transport.binding()
        except SessionError:
            return False
        return binding == expected and private_binding_allowed(binding)

    def _saved_summary(self):
        if self._timeline.get("_session_deadline") is None or not self._summary_binding_current(self._saved_summary_binding):
            return []
        return saved_session_summary(self._timeline)

    def _archive_view(self):
        if not self.backend.demoMode and not self._archive_binding_current():
            return []
        now = self._clock.now()
        rows = [deepcopy(row) for row in self._sessions
                if row.get("_history_deadline") is None or row["_history_deadline"] > now]
        can_show_summary = self._summary_binding_current(self._archive_summary_binding)
        for row in rows:
            row.pop("summary_metrics", None)
            if can_show_summary and row.get("_history_deadline") is not None:
                row["summary_metrics"] = archive_session_summary(row)
        return rows

    def _archive_binding_current(self):
        return self._history_binding_current(self._archive_binding)

    def _history_binding_current(self, expected):
        if expected is None or not self._history_supported():
            return False
        try:
            return expected == self.transport.binding()
        except SessionError:
            return False

    def _confirmed_saved_timeline(self, session_id, binding):
        return (self._timeline.get("session", {}).get("session_id") == session_id
            and self._timeline.get("_session_deadline", 0) > self._clock.now()
            and self._saved_timeline_binding == binding
            and self._history_supported() and private_binding_allowed(binding))

    @Slot(str)
    def confirmProfile(self, expected_profile_id):
        cfg = self.backend.cfg
        if not cfg.paired or not cfg.device_token or not expected_profile_id or expected_profile_id != cfg.active_profile_id:
            self._error = "context_changed"
            self.changed.emit()
            return
        # Explicit user selection of the current server-resolved mapping; never a name match.
        cfg.explicit_profile_id = expected_profile_id
        save_config(self.backend.config_path, cfg)
        self.backend._clear_profile_scoped_caches()
        self.backend.settingsChanged.emit()
        self.refresh()

    @Slot()
    @Slot(bool)
    def refresh(self, manual=False, *, playback_confirmation=False, seek_confirmation=False, passive_poll=False):
        background = self._loaded or bool(self._error)
        self._launch("refresh", background=background, manual_refresh=manual,
                     playback_confirmation=playback_confirmation, seek_confirmation=seek_confirmation,
                     passive_poll=passive_poll)

    @Slot()
    def poll(self):
        if not self._question_running:
            self.refresh(passive_poll=True)

    @Slot(str)
    def expandFlow(self, session_id):
        if (session_id and session_id == self._session.get("session_id") and self._can_expand_flow()
                and self._session.get("runtime_state") == "active" and self._history_supported()
                and not self.backend.demoMode and not self._question_running):
            self._launch("refresh", session_id)

    def _can_expand_flow(self):
        return (self._incomplete_flow_limit == 20
                or (self._incomplete_flow_limit == 50 and len(self._flow_window or ()) == 3))

    @Slot(str, result=bool)
    def continueFlowHistory(self, session_id):
        scope = self._retained_conversation_scope()
        if not scope or scope[1] != session_id or self._incomplete_flow_limit != 50:
            return False
        now = self._clock.now()
        rows = (item["contribution"] for item in reversed(self._flow_rows(session_id, False)) if not item["bulletin"])
        oldest = next((row for row in rows if row["session_id"] == session_id
                       and row.get("kind") != "dj_publication" and row.get("state") != "source_withdrawn"
                       and (timestamp(row.get("retained_until")) or 0) > now), None)
        if not oldest:
            return False
        self.openEntry(session_id, oldest["entry_id"])
        return self._running_action == "open_entry"

    def _flow_read_scope(self):
        if not supports_flow_before(self._caps) or not self._flow_revision:
            return None
        if not self._flow_confirmed_empty and not self._flow_tail():
            return None
        scope = self._retained_conversation_scope()
        return (*scope, self._flow_revision, self._owner_epoch, self._view_epoch, supports_flow_after(self._caps)) if scope else None

    def _flow_tail(self):
        if not self._flow_tail_bounds:
            return []
        low, high = self._flow_tail_bounds
        return [row for row in self._retained_flow if low <= row["order"] <= high]

    def _flow_reader_flags(self):
        # Resolve the live tail and binding once for these three flags. Never
        # reuse the result across snapshots or asynchronous page reads.
        scope = self._flow_read_scope()
        reader = self._flow_reader if scope and self._flow_reader_current(scope=scope) else None
        return {
            "flow_reader_enabled": bool(scope),
            "flow_reader_older": reader.older if reader else bool(self._incomplete_flow_limit),
            "flow_reader_newer": bool(reader and reader.newer),
        }

    def _flow_reader_current(self, *, scope=None):
        return bool(self._flow_reader_visible and self._flow_reader
                    and self._flow_reader.scope == (scope if scope is not None else self._flow_read_scope()))

    def _reset_flow_reader(self):
        self._flow_reader = self._flow_page_pending = None

    def _reconcile_flow_reader(self):
        if self._flow_reader and not self._flow_reader_current():
            self._reset_flow_reader()

    def _presented_flow_entries(self):
        if self.backend.demoMode:
            return self._demo_flow
        if not self._flow_reader_current() or not self._flow_reader.activated:
            return self._retained_flow
        live_ids = {row["entry_id"] for row in self._retained_flow}
        now = self._clock.now()
        rows = [row if row["entry_id"] in live_ids else {**row, "inline_history_only": True}
                for row in self._flow_reader.rows if (timestamp(row.get("retained_until")) or 0) > now]
        return self._without_withdrawn_entries(rows)

    @Slot(bool)
    def setFlowReaderVisible(self, visible):
        if visible != self._flow_reader_visible:
            self._flow_reader_visible = visible
            if not visible and self._flow_reader:
                self._reset_flow_reader()
                self.changed.emit()

    @Slot(str)
    def readFlowPage(self, direction):
        scope = self._flow_read_scope()
        if (direction not in ("older", "newer") or scope is None or not self._flow_reader_visible
                or self._flow_page_pending is not None or self.busy or self.questionBusy):
            return
        if not self._flow_reader_current():
            tail = self._flow_tail()
            if direction == "newer" or not tail:
                return
            self._flow_reader = FlowWindow(scope, self._flow_revision, tail, bool(self._incomplete_flow_limit))
        reader = self._flow_reader
        edge = reader.edge(direction)
        if edge is None:
            return
        token = self._flow_page_pending = object()
        binding, sid, revision, _, _, after = scope

        def current():
            return (self._flow_page_pending is token and self._flow_reader is reader
                    and self._flow_reader_visible and self._flow_read_scope() == scope)

        def fetch():
            ticket = (reader, direction, edge)
            if not current():
                self._olderFlowReady.emit(token, ticket, SessionError("context_changed"))
                return
            anchor, order, cursor = edge
            try:
                if direction == "older":
                    raw = self.transport.timeline_before(binding, sid, anchor_entry_id=anchor,
                                                         revision=revision, limit=FLOW_PAGE_LIMIT, cursor=cursor,
                                                         scope_current=current)
                    page = decode_before(raw, session_id=sid, anchor=anchor, cutoff=order,
                                         cursor=cursor, revision=revision, now=self._clock.now())
                elif after:
                    raw = self.transport.timeline_after(binding, sid, anchor_entry_id=anchor,
                                                        revision=revision, limit=FLOW_PAGE_LIMIT, cursor=cursor,
                                                        scope_current=current)
                    page = decode_after(raw, session_id=sid, anchor=anchor, cutoff=order,
                                        cursor=cursor, revision=revision, now=self._clock.now())
                else:
                    raw = self.transport.timeline(binding, sid, window="anchor", anchor_entry_id=anchor,
                                                  scope_current=current)
                    page = decode_forward_anchor(raw, session_id=sid, anchor=anchor, order=order,
                                                 revision=revision, now=self._clock.now())
            except SessionError as exc:
                page = exc
            self._olderFlowReady.emit(token, ticket, page)

        try:
            self.backend._session_executor.submit(fetch)
        except RuntimeError:
            self._flow_page_pending = None
        self.changed.emit()

    @Slot(object, object, object)
    def _finish_flow_page(self, token, ticket, page):
        reader, direction, edge = ticket
        if token is not self._flow_page_pending or reader is not self._flow_reader:
            return
        if not self._flow_reader_current():
            self._reset_flow_reader()
            self.changed.emit()
            return
        self._flow_page_pending = None
        if isinstance(page, SessionError):
            if page.category in {"denied", "unpaired", "profile_unavailable", "context_changed"}:
                self.invalidate()
                return
            if page.category in {"conflict", "unavailable"}:
                self._reset_flow_reader()
                self.refresh()
        else:
            try:
                after = direction == "newer" and reader.scope[-1]
                rows = page[0] if direction == "older" or after else page
                now = self._clock.now()
                if reader.expired(now) or any((timestamp(row.get("retained_until")) or 0) <= now for row in rows):
                    raise SessionError("unavailable")
                if rows:
                    self.flowExpansionAboutToChange.emit()
                if direction == "older":
                    reader.add_older(edge, *page)
                elif after:
                    reader.add_after(edge, *page, self._flow_tail())
                else:
                    reader.add_newer(page, self._flow_tail())
            except SessionError:
                self._reset_flow_reader()
        self.changed.emit()

    @Slot(str)
    def start(self, mood):
        self._launch("start", mood)

    @Slot(str)
    def end(self, expected_session_id):
        if expected_session_id != self._session.get("session_id") or not expected_session_id:
            self._error = "context_changed"
            self.changed.emit()
            return
        self._launch("end", expected_session_id)

    @Slot()
    def clearArchive(self):
        self._clear_archive()

    def _clear_archive(self, *, notify=True):
        had = bool(self._sessions or self._history_loaded or self._history_cursor or self._history_trail or self._archive_search)
        self._view_epoch += 1
        self._saved_open_retry = None
        self._sessions = []
        self._archive_binding = None
        self._archive_search = {}
        self._archive_search_context = None
        self._archive_summary_binding = None
        self._history_loaded = False
        self._history_cursor = ""
        self._history_pages = 1
        self._history_start = ""
        self._history_scope = None
        self._history_before = None
        self._history_trail = []
        self._history_reset = False
        if had and notify:
            self.changed.emit()

    def _archive_request(self, pages=None):
        return {"pages": self._history_pages if pages is None else pages, "start": self._history_start,
            "scope": self._history_scope, "before": self._history_before, "trail": deepcopy(self._history_trail)}

    @Slot()
    @Slot(bool)
    def loadHistory(self, manual=False):
        request = {"pages": 1, "window_change": True}
        if manual:
            request["manual_refresh"] = True
        self._launch("history", request)

    @Slot()
    def moreHistory(self):
        if self._history_cursor and self._history_pages < 5:
            self._launch("history_more", self._archive_request(self._history_pages + 1))

    @Slot()
    @Slot(bool)
    def refreshArchive(self, manual=False):
        if self._history_loaded and not self._timeline:
            request = self._archive_request()
            if manual:
                request["manual_refresh"] = True
            self._launch("history_refresh", request)

    @Slot(str, float)
    def olderSessions(self, session_id="", offset=0):
        if self._timeline or not self._history_cursor or self._history_pages < 5:
            return
        previous = self._archive_request()
        previous.pop("trail")
        if (any(row["session_id"] == session_id for row in self._sessions)
                and type(offset) in (int, float) and isfinite(offset) and abs(offset) <= 1_000_000):
            previous["reading"] = {"session_id": session_id, "offset": float(offset)}
        last = self._sessions[-1] if self._sessions else None
        before = (timestamp(last["created_at"]), last["session_id"]) if last else None
        self._launch("history_more", {"pages": 1, "start": self._history_cursor,
            "scope": self._history_scope, "before": before,
            "trail": (self._history_trail + [previous])[-32:], "window_change": True})

    @Slot()
    def newerSessions(self):
        if self._timeline or not self._history_trail:
            return
        self._launch("history_more", {**deepcopy(self._history_trail[-1]),
            "trail": deepcopy(self._history_trail[:-1]), "window_change": True})

    @Slot()
    @Slot(bool)
    def readCurrentHistory(self, manual=False):
        sid = self._session.get("session_id")
        if not sid or self._interactive_read_or_write:
            return
        self._view_epoch += 1
        self._search = {}
        self._launch("timeline_page", {"session_id": sid, "cursor": ""}, manual_refresh=manual)

    @Slot(str)
    def openSaved(self, session_id):
        if self._interactive_read_or_write:
            return
        self._view_epoch += 1
        self._search = {}
        self._launch("timeline", session_id)

    @Slot(str)
    def openArchiveSearchResult(self, session_id):
        if self._interactive_read_or_write:
            return
        if any(row["session_id"] == session_id for row in self.archiveSearchState.get("sessions", [])):
            if self._archive_search_context:
                self._archive_search_context["detail"] = session_id
                self._archive_search_context["closed"] = False
            self.openSaved(session_id)

    def _saved_open_target(self):
        if (not self._saved_open_retry or not self._foreground or not self._history_supported()
                or self._error not in {"offline", "unavailable"}):
            return ""
        retry = self._saved_open_retry
        session_id = retry["session_id"]
        if retry["epoch"] == self._view_epoch and any(row["session_id"] == session_id for row in self._sessions):
            return session_id
        return ""

    @Slot()
    def retrySavedOpen(self):
        self._expire()
        session_id = self._saved_open_target()
        if not session_id or self.busy:
            return
        try:
            current_binding = self.transport.binding()
        except SessionError:
            self.invalidate()
            return
        retry = self._saved_open_retry
        if current_binding != retry["binding"]:
            self.invalidate()
            return
        if retry["action"] == "timeline":
            self.openSaved(session_id)
        else:
            self._launch(retry["action"], retry["value"])

    @Slot(str)
    @Slot(str, bool)
    def refreshSaved(self, anchor_entry_id="", manual=False):
        header = self._timeline.get("session", {})
        sid = header.get("session_id")
        if not sid:
            return
        if self._saved_timeline_binding is not None and not self._history_binding_current(self._saved_timeline_binding):
            self.invalidate()
            return
        if self._timeline.get("_saved_recent_complete"):
            action = "timeline_extend"
            request = {"session_id": sid, "saved_recent": True, "reading_anchor": anchor_entry_id,
                "revalidation": True}
        elif self._timeline.get("_prefix_pages"):
            action = "timeline_extend"
            request = {"session_id": sid, "pages": self._timeline["_prefix_pages"],
                "reading_anchor": anchor_entry_id, "revalidation": True}
        else:
            action = "timeline_refresh"
            request = {"session_id": sid, "entry_id": anchor_entry_id,
                "page_cursor": self._timeline.get("_page_cursor")}
            if header.get("read_only") is True and self._timeline.get("window") == "tail":
                # The visible row sets the scroll position, not the server window.
                request["window"] = "tail"
        if manual:
            self._launch(action, request, manual_refresh=True)
        else:
            self._launch(action, request, background=True)

    @Slot(str, float)
    def extendEntries(self, anchor_entry_id="", offset=0):
        sid = self._timeline.get("session", {}).get("session_id")
        pages = self._timeline.get("_prefix_pages", 1)
        if (sid and self._timeline.get("_page_cursor") == "" and self._timeline.get("next_cursor")
                and type(pages) is int and 1 <= pages < 5):
            value = {"session_id": sid, "pages": pages + 1}
            if (any(row["entry_id"] == anchor_entry_id for row in self._timeline.get("entries", []))
                    and type(offset) in (int, float) and isfinite(offset) and abs(offset) <= 1_000_000):
                value["reading"] = {"entry_id": anchor_entry_id, "offset": float(offset)}
            self._launch("timeline_extend", value)

    @Slot(str, float)
    def extendSavedRecentEntries(self, anchor_entry_id, offset):
        timeline = self._timeline
        header = timeline.get("session", {})
        sid = header.get("session_id")
        if (not sid or header.get("read_only") is not True
                or header.get("lifecycle_status") not in {"ENDED", "INTERRUPTED"}
                or timeline.get("window") != "tail" or timeline.get("scan_complete") is not False
                or timeline.get("_saved_recent_limit")):
            return
        if self._saved_timeline_binding is not None and not self._history_binding_current(self._saved_timeline_binding):
            self.invalidate()
            return
        value = {"session_id": sid, "saved_recent": True, "revalidation": True}
        if (any(row["entry_id"] == anchor_entry_id for row in timeline["entries"])
                and type(offset) in (int, float) and isfinite(offset) and abs(offset) <= 1_000_000):
            value["reading"] = {"entry_id": anchor_entry_id, "offset": float(offset)}
        self._launch("timeline_extend", value)

    def _read_timeline_prefix(self, binding, session_id, pages, view_epoch, serial):
        def check():
            if (not self._foreground or self._view_epoch != view_epoch or self._running != serial
                    or self.transport.binding() != binding):
                raise SessionError("context_changed")
        return self._read_timeline_pages(binding, session_id, pages, check)

    def _read_saved_recent_entries(self, binding, session_id, view_epoch, serial):
        # The archive has a forward cursor only. Publish the expanded list
        # once it is complete so a gap never looks like adjacent history.
        expanded = self._read_timeline_prefix(binding, session_id, 5, view_epoch, serial)
        if (expanded["session"].get("read_only") is not True
                or expanded["session"].get("lifecycle_status") not in {"ENDED", "INTERRUPTED"}):
            raise SessionError("invalid")
        if expanded.get("next_cursor"):
            def current():
                return (self._foreground and view_epoch == self._view_epoch and serial == self._running
                        and self.transport.binding() == binding)

            tail = history_page(self.transport.timeline(binding, session_id, scope_current=current),
                                session_id=session_id, now=self._clock.now())
            if (tail.get("window") != "tail" or tail["revision"] != expanded["revision"]
                    or tail["session"].get("read_only") is not True
                    or tail["session"].get("lifecycle_status") != expanded["session"]["lifecycle_status"]):
                raise SessionError("conflict")
            tail.pop("_saved_recent_complete", None)
            return {**presented_history(tail), "_saved_recent_limit": True}
        expanded.pop("_page_cursor", None)
        expanded.pop("_saved_recent_limit", None)
        return {**expanded, "window": "tail", "scan_complete": True, "_saved_recent_complete": True}

    def _read_timeline_pages(self, binding, session_id, pages, check, *, limit=20):
        if type(pages) is not int or not 1 <= pages <= 5:
            raise SessionError("invalid")
        cursor, revision, rows, seen_ids, seen_cursors = "", None, [], set(), set()
        for number in range(pages):
            check()
            request = {"window": None, "cursor": cursor}
            if limit != 20:
                request["limit"] = limit
            page = history_page(self.transport.timeline(binding, session_id, **request), session_id=session_id,
                                now=self._clock.now())
            check()
            if len(page["entries"]) > limit or (revision is not None and page["revision"] != revision):
                raise SessionError("invalid")
            revision = page["revision"]
            for row in page["entries"]:
                if row["entry_id"] in seen_ids or (rows and rows[-1]["order"] >= row["order"]):
                    raise SessionError("invalid")
                seen_ids.add(row["entry_id"])
                rows.append(row)
            cursor = page.get("next_cursor")
            if cursor and cursor in seen_cursors:
                raise SessionError("invalid")
            if cursor: seen_cursors.add(cursor)
            if not cursor: break
        return presented_history({**page, "entries": rows, "_page_cursor": "", "_prefix_pages": number + 1})

    @Slot()
    def firstEntries(self):
        sid = self._timeline.get("session", {}).get("session_id")
        if sid:
            self._launch("timeline_page", {"session_id": sid, "cursor": ""})

    @Slot()
    @Slot(str, float)
    def nextEntries(self, anchor_entry_id="", offset=0):
        sid = self._timeline.get("session", {}).get("session_id")
        cursor = self._timeline.get("next_cursor")
        if sid and cursor:
            self._launch("timeline_page", {"session_id": sid, "cursor": cursor,
                "revision": self._timeline["revision"],
                "trail": (self._timeline_trail + [self._timeline_descriptor(anchor_entry_id, offset)])[-32:]})

    def _timeline_descriptor(self, anchor_entry_id="", offset=0):
        if self._timeline.get("_prefix_pages"):
            target = {"prefix_pages": self._timeline["_prefix_pages"]}
        elif "_page_cursor" in self._timeline:
            target = {"window": None, "cursor": self._timeline["_page_cursor"]}
        elif self._timeline.get("window") == "anchor":
            target = {"window": "anchor", "anchor_entry_id": self._timeline["anchor_entry_id"]}
        else:
            target = {"window": "tail"}
        if (any(row["entry_id"] == anchor_entry_id for row in self._timeline.get("entries", []))
                and type(offset) in (int, float) and isfinite(offset) and abs(offset) <= 1_000_000):
            target["reading"] = {"entry_id": anchor_entry_id, "offset": float(offset)}
        return target

    @Slot()
    @Slot(str)
    def previousEntries(self, anchor_entry_id=""):
        sid = self._timeline.get("session", {}).get("session_id")
        if sid and self._timeline_trail:
            self._launch("timeline_previous", {"session_id": sid, "target": deepcopy(self._timeline_trail[-1]),
                "trail": deepcopy(self._timeline_trail[:-1]), "revision": self._timeline["revision"],
                "visible_anchor": anchor_entry_id if any(row["entry_id"] == anchor_entry_id for row in self._timeline.get("entries", []))
                    else next((row["entry_id"] for row in self._timeline.get("entries", [])), "")})

    @Slot()
    @Slot(str, float)
    def closeSaved(self, entry_id="", offset=0):
        header = self._timeline.get("session", {})
        sid = header.get("session_id")
        demo = self.backend.demoMode
        if self._archive_search_context and sid == self._archive_search_context.get("detail"):
            self._archive_search_context["closed"] = True
        if (sid and (demo or (private_scope_allowed(self) and header.get("read_only") is True))
                and isfinite(offset) and abs(offset) <= 1_000_000
                and any(row["entry_id"] == entry_id and row.get("state") != "source_withdrawn"
                        for row in self.screenState.get("timeline", {}).get("entries", []))):
            try:
                binding = None if demo else self.transport.binding()
            except SessionError:
                pass
            else:
                self._saved_reading_positions.pop(sid, None)
                self._saved_reading_positions[sid] = (binding, {
                    "entry_id": entry_id,
                    "offset": offset,
                    "prefer_tail": self._timeline.get("window") == "tail"
                        and not self._timeline.get("_saved_recent_complete"),
                })
                if len(self._saved_reading_positions) > 20:
                    self._saved_reading_positions.pop(next(iter(self._saved_reading_positions)))
        self._view_epoch += 1
        self._saved_open_retry = None
        self._timeline = {}
        self._saved_timeline_binding = None
        self._saved_summary_binding = None
        self._timeline_trail = []
        self._search = {}
        self.changed.emit()

    @Slot()
    def clearSearch(self):
        # Closing search when a failed timeline disappears must not cancel its retry.
        if not self._search and self._saved_open_target():
            return
        self._view_epoch += 1
        had_search = bool(self._search)
        self._search = {}
        if had_search:
            self.changed.emit()

    @Slot(str, str)
    def search(self, session_id, query):
        self._start_text_search(session_id, query)

    @Slot(str, str)
    def searchInline(self, session_id, query):
        scope = None if self.backend.demoMode else self._active_conversation_scope()
        if self.backend.demoMode or (scope and scope[1] == session_id and self._search_supported()):
            self._start_text_search(session_id, query, inline_flow=True)

    def _start_text_search(self, session_id, query, *, inline_flow=False):
        if self._interactive_read_or_write:
            return
        query = query.strip()
        if not session_id or not 1 <= len(query) <= 200:
            return
        self._view_epoch += 1
        self._search = {}
        self._launch("search", {"session_id": session_id, "query": query, "cursor": "", "inline_flow": inline_flow})

    @Slot()
    def clearArchiveSearch(self):
        self._archive_search_context = None
        if not self._archive_search:
            return
        self._view_epoch += 1
        self._archive_search = {}
        self.changed.emit()

    @Slot()
    def suspendArchiveSearchForDetail(self):
        # The detail view's own search must not consume or expose archive rows.
        cached = self._archive_search_context
        sid = self._timeline.get("session", {}).get("session_id")
        rows = self._archive_search.get("sessions", [])
        now = self._clock.now()
        if (not cached or not sid or sid != cached["detail"]
                or self._archive_search.get("complete") is not True or self._archive_search.get("error")
                or not 1 <= len(rows) <= _ARCHIVE_BACK_REUSE_MAX_ROWS or now >= cached["deadline"]
                or self._archive_search_expired(now) or not any(row["session_id"] == sid for row in rows)):
            self.clearArchiveSearch()
            return
        headers = [{key: row[key] for key in _ARCHIVE_BACK_HEADER_FIELDS if key in row} for row in rows]
        if any(value is not None and type(value) not in (str, bool, int, float)
               or isinstance(value, str) and len(value) > 512 for header in headers for value in header.values()):
            self.clearArchiveSearch()
            return
        # Retain only small navigation headers; the list model and any result
        # payload fields not needed by those rows are released while in detail.
        cached["result"] = {"query": cached["query"], "complete": True, "sessions": headers}
        self._archive_search = {}
        self.changed.emit()

    @Slot(str, str, result=bool)
    def restoreArchiveSearch(self, query, session_id):
        """Revalidate the original result on Back, never on a manual refresh."""
        cached, self._archive_search_context = self._archive_search_context, None
        if not cached or not cached.get("closed") or "result" not in cached:
            return False
        now = self._clock.now()
        result = cached["result"]
        if (not self._foreground or self.busy or self._connection_offline or self._timeline.get("session")
                or cached["detail"] != session_id or cached["query"] != query.strip()
                or cached["owner_epoch"] != self._owner_epoch or now >= cached["deadline"]
                or result.get("query") != cached["query"] or result.get("complete") is not True or result.get("error")
                or self._archive_search_expired(now, result)):
            return False
        if self.backend.demoMode:
            if cached["binding"] is not None:
                return False
        elif (cached["binding"] is None or not self._search_supported()
                or not private_binding_allowed(cached["binding"])
                or not self._history_binding_current(cached["binding"])):
            return False
        self._archive_search = result
        self._record_archive_search_context(cached["binding"], cached["deadline"])
        self.changed.emit()
        return True

    def _record_archive_search_context(self, binding, deadline):
        self._archive_search_context = None
        if self._archive_search.get("complete") is True and not self._archive_search.get("error"):
            self._archive_search_context = {
                "binding": binding, "owner_epoch": self._owner_epoch, "query": self._archive_search["query"],
                "deadline": deadline, "detail": "", "closed": False,
            }

    @Slot(str)
    def searchArchive(self, query):
        query = query.strip()
        if (not self._foreground or self.busy or self._timeline.get("session")
                or not 1 <= len(query) <= 200):
            return
        self._archive_search_context = None
        if self.backend.demoMode:
            deadline = self._clock.now() + _ARCHIVE_BACK_REUSE_SECONDS
            needle = _archive_search_text(query)
            matches = []
            for record in reversed(self._demo_archives.values()):
                header = record["session"]
                if needle and (needle in _archive_search_text(self.formatArchiveTiming(header))
                        or any(needle in _archive_search_text(demo_search_body(row)) for row in record["entries"])):
                    matches.append(header)
            self._archive_search = {"query": query, "sessions": matches, "complete": True}
            self._record_archive_search_context(None, deadline)
            self.changed.emit()
            return
        if not self._search_supported():
            return
        self._view_epoch += 1
        self._archive_search = {"query": query}
        self._launch("archive_search", query)

    @Slot()
    def moreSearch(self):
        if self._search.get("next_cursor") and self._search.get("_pages", 1) < 5:
            self._launch("search_more", {"session_id": self._search["session_id"],
                "query": self._search["query"], "pages": self._search.get("_pages", 1) + 1,
                "inline_flow": self._search.get("_inline_flow", False)})

    @Slot()
    def prefetchSearch(self):
        if (self._search.get("next_cursor") and self._search.get("_pages", 1) < 5
                and len(self._search.get("matches", ())) < 100):
            self._launch("search_more", {"session_id": self._search["session_id"],
                "query": self._search["query"], "pages": 5, "match_target": 100,
                "inline_flow": self._search.get("_inline_flow", False)}, background=True)

    @Slot()
    def refreshSearch(self):
        if "matches" in self._search and self._search.get("query"):
            self._launch("search_refresh", {"session_id": self._search["session_id"],
                "query": self._search["query"], "pages": self._search.get("_pages", 1),
                "inline_flow": self._search.get("_inline_flow", False)})

    def _read_history(self, binding, value, view_epoch):
        try:
            return self._read_history_window(binding, value, view_epoch)
        except SessionError as exc:
            if not value.get("start") or exc.category != "conflict":
                raise
            # No session-list anchor endpoint exists. A revoked window cursor returns to newest.
            try:
                fresh = self._read_history_window(binding, {"pages": 1, "window_change": True}, view_epoch)
            except SessionError as failure:
                if failure.category == "offline":
                    raise SessionError("conflict") from failure
                raise
            fresh["_window_reset"] = True
            return fresh

    def _read_history_window(self, binding, value, view_epoch, *, deadline=None):
        start = page_cursor(value.get("start"))
        cursor, rows, cursors, scope = start, [], {start} if start else set(), None
        seen_sessions = set()
        previous = value.get("before")
        for number in range(min(5, max(1, value.get("pages", 1)))):
            if not self._foreground or self._view_epoch != view_epoch:
                raise SessionError("context_changed")
            if self.transport.binding() != binding:
                raise SessionError("context_changed")
            page = history_page(self.transport.history(binding, cursor=cursor), now=self._clock.now())
            if len(page["sessions"]) > 20:
                raise SessionError("invalid")
            revision = page.get("revision")
            policy = page.get("retention_revision")
            if (page["sessions"] or page.get("next_cursor")) and (not isinstance(revision, str) or not revision or type(policy) is not int or policy < 0):
                raise SessionError("invalid")
            current = (revision, page.get("retention_days"), policy)
            if (scope is not None and current != scope) or (start and current != value.get("scope")):
                raise SessionError("conflict")
            scope = current
            for row in page["sessions"]:
                session_id = row["session_id"]
                stamp = timestamp(row.get("created_at"))
                key = (stamp, session_id) if stamp is not None else None
                if key is None or (previous is not None and key >= previous) or session_id in seen_sessions:
                    raise SessionError("invalid")
                seen_sessions.add(session_id)
                rows.append(row)
                previous = key
            cursor = page_cursor(page.get("next_cursor"))
            if cursor and cursor in cursors:
                raise SessionError("invalid")
            if cursor:
                cursors.add(cursor)
            if not cursor or (deadline is not None and monotonic() >= deadline):
                break
        return {**page, "sessions": rows, "_pages": number + 1, "_start": start, "_scope": scope,
            "_trail": deepcopy(value.get("trail", [])), "_window_change": value.get("window_change", False),
            "_reading": deepcopy(value.get("reading", {})), "_before": value.get("before")}

    def _read_search(self, binding, value, view_epoch):
        # Re-read all displayed pages: no old body survives solely through pagination.
        cursor, rows, seen_cursors, revision = "", [], set(), None
        seen_entries = set()
        match_target = value.get("match_target")
        for number in range(min(5, max(1, value.get("pages", 1)))):
            if not self._foreground or self._view_epoch != view_epoch:
                raise SessionError("context_changed")
            page = search_page(self.transport.search(binding, value["session_id"], value["query"], cursor=cursor),
                value["session_id"], value["query"], now=self._clock.now())
            if revision is not None and page["revision"] != revision:
                raise SessionError("conflict")
            revision = page["revision"]
            # Core's search traversal is canonical, increasing and non-overlapping.
            for row in page["matches"]:
                entry_id = row["entry_id"]
                if entry_id in seen_entries or (rows and rows[-1]["order"] >= row["order"]):
                    raise SessionError("invalid")
                seen_entries.add(entry_id)
                rows.append(row)
            cursor = page.get("next_cursor")
            if cursor and cursor in seen_cursors:
                raise SessionError("invalid")
            if cursor:
                seen_cursors.add(cursor)
            if not cursor or (match_target is not None and len(rows) >= match_target):
                break
        return {**page, "matches": rows, "returned_count": len(rows), "_pages": number + 1}

    def _read_archive_search(self, binding, query, view_epoch):
        deadline = monotonic() + 15
        history = self._read_history_window(binding, {"pages": 5}, view_epoch, deadline=deadline)
        complete = not page_cursor(history.get("next_cursor"))
        matches, requests_left = [], 40
        needle = _archive_search_text(query)

        def check_scope():
            if not self._foreground or self._view_epoch != view_epoch or self.transport.binding() != binding:
                raise SessionError("context_changed")

        for session in history["sessions"]:
            check_scope()
            if session.get("read_only") is not True or session["lifecycle_status"] not in {"ENDED", "INTERRUPTED"}:
                continue
            if session["_history_deadline"] <= self._clock.now():
                continue
            title = self.formatArchiveTiming(session)
            if session["lifecycle_status"] == "INTERRUPTED":
                title += " " + translate(binding.language, "session_history_interrupted")
            if needle and needle in _archive_search_text(title):
                matches.append(session)
                continue
            sid = session["session_id"]
            cursor, cursors, revision = "", set(), None
            for _ in range(5):
                check_scope()
                if requests_left <= 0 or monotonic() >= deadline:
                    complete = False
                    break
                requests_left -= 1
                response = self.transport.search(binding, sid, query, cursor=cursor)
                check_scope()
                page = search_page(response, sid, query, now=self._clock.now())
                if revision is not None and page["revision"] != revision:
                    raise SessionError("conflict")
                revision = page["revision"]
                hits = [row for row in self._without_withdrawn_entries(page["matches"])
                        if row.get("state") != "source_withdrawn" and row.get("highlighted_text")]
                if hits:
                    match_expiry = max(timestamp(hit["retained_until"]) for hit in hits)
                    matches.append({**session, "_archive_search_deadline": match_expiry})
                    break
                cursor = page_cursor(page.get("next_cursor"))
                if not cursor:
                    break
                if cursor in cursors:
                    raise SessionError("invalid")
                cursors.add(cursor)
            else:
                complete = False
        check_scope()
        return {"query": query, "sessions": matches, "complete": complete}

    def _archive_search_expired(self, now, result=None):
        if self.backend.demoMode:
            return False
        result = self._archive_search if result is None else result
        return any(min(row["_history_deadline"], row.get("_archive_search_deadline", float("inf"))) <= now
                   for row in result.get("sessions", []))

    @Slot(str, str)
    def openEntry(self, session_id, entry_id):
        if self._interactive_read_or_write:
            return
        self._view_epoch += 1
        self._launch("open_entry", {"session_id": session_id, "entry_id": entry_id})

    def open_ask_dj_entry(self, session_id, entry_id, current):
        if self._interactive_read_or_write or not private_scope_allowed(self):
            return False
        self._view_epoch += 1
        self._launch("open_entry", {"session_id": session_id, "entry_id": entry_id}, entry_guard=current)
        return self._running_action == "open_entry"

    def _launch(self, action, value="", *, background=False, manual_refresh=False, playback_confirmation=False,
                seek_confirmation=False, entry_guard=None, passive_poll=False):
        if not self._foreground or (action == "refresh" and not self._view_active):
            return
        if (self._artwork_prepare.running or self._playback_control.running or self._archive_delete.running or self._content_delete.running) and action != "end":
            return
        # Explicit actions may supersede a poll. A late poll loses its ticket.
        if self._running and (background or (
                not self._background_refresh and (action != "end" or self.lifecycleBusy))):
            return
        if action == "question" and self._question_running:
            return
        if self.backend.demoMode:
            self._demo_action(action, value)
            return
        cfg = self.backend.cfg
        bootstrap = (action == "refresh" and cfg.active_profile_id == ""
            and cfg.explicit_profile_id == "")
        owner_known = self._bootstrap_current()
        private_owner_known = owner_known and self._bootstrap_private
        archive_bootstrap = (action == "history" and not owner_known and not cfg.private_session
            and cfg.active_profile_id == "" and cfg.explicit_profile_id == "")
        read_archive_capabilities = (action == "history" or entry_guard is not None) and not self._caps
        if not (session_profile_id(cfg) or private_owner_known or bootstrap or archive_bootstrap):
            self._error = "profile_required"
            self.changed.emit()
            return
        try:
            raw_binding = SessionBinding.capture(cfg)
            binding = self.transport.binding()
        except SessionError as exc:
            self.invalidate()
            self._error = exc.category
            self.changed.emit()
            return
        if action in {"history_more", "history_refresh"} and self._archive_binding != binding:
            self._clear_archive(notify=False)
            self.loadHistory(manual=bool(value.get("manual_refresh")))
            return
        if bootstrap and self._bootstrap_binding != raw_binding:
            self.invalidate()
        if action in {"history", "history_more", "history_refresh", "timeline", "timeline_refresh", "timeline_page", "timeline_previous", "timeline_extend", "open_entry", "search", "search_more", "search_refresh"} and not (archive_bootstrap or read_archive_capabilities or self._history_supported()):
            self._error = "unsupported"
            self.changed.emit()
            return
        if action == "question" and not self._composer_supported():
            return
        if action in {"search", "search_more", "search_refresh", "archive_search"} and not self._search_supported():
            self._error = "unsupported"
            self.changed.emit()
            return
        saved_revalidation = (action == "timeline_refresh"
            or (action == "timeline_extend" and value.get("revalidation") is True))
        saved_deadline = None
        if saved_revalidation and self._confirmed_saved_timeline(value["session_id"], binding):
            saved_deadline = self._timeline["_session_deadline"]
        reading = {}
        if action == "timeline" and private_binding_allowed(binding):
            position_binding, position = self._saved_reading_positions.get(value, (None, {}))
            if position_binding == binding:
                reading = position
        keep_saved_error = saved_deadline is not None and not manual_refresh and self._error == "offline"
        view_epoch = self._view_epoch
        receipt_snapshot = deepcopy(self._question_receipt)
        selection_source = value.get("selection_source") if action == "question" and value.get("preserve_selection") else self._selection_source
        flow_window = self._flow_window
        expanded_rows = self._retained_flow
        incomplete_flow_limit = self._incomplete_flow_limit
        flow_started_at = self._flow_started_at
        recovery = self._unconfirmed_question
        recovery_scope = recovery["scope"] if recovery else None
        recovery_request_id = recovery["request_id"] if recovery else ""
        expand_session = value if action == "refresh" else ""
        def read_flow(sid, receipt, *, optional=False):
            expanding = bool(expand_session and expand_session == sid and view_epoch == self._view_epoch)
            existing = flow_window if flow_window and flow_window[:2] == (binding, sid) else ()
            wide_tail = bool(existing and existing[2] == 50)
            limit = 50 if expanding or wide_tail else 20
            recovery_id = recovery_request_id if recovery_scope == (binding, sid) else ""
            try:
                projection = self._read_conversation(binding, sid, receipt, check_conversation_read,
                                                     limit=limit, recovery_id=recovery_id)
            except SessionError as exc:
                if not optional or exc.category in {"denied", "unpaired", "context_changed"}:
                    raise
                # Keep the already admitted range during a transport outage while refreshing it.
                if action == "refresh" and exc.category == "offline" and existing:
                    check_conversation_read()
                    now = self._clock.now()
                    retained = [row for row in expanded_rows if (timestamp(row.get("retained_until")) or 0) > now]
                    return {"flow_read_failed": True, "flow_window": existing, "retained_flow": retained,
                            "conversation": conversation_entries({"entries": retained}),
                            "incomplete_flow_limit": incomplete_flow_limit, "flow_started_at": flow_started_at}
                # A confirmed Runtime can render without the retained Flow window.
                return {"flow_read_failed": True}
            window = (binding, sid, limit)
            revision = projection.get("flow_revision")
            revalidating_expanded_flow = bool(revision and len(existing) == 5 and existing[4] and existing[3] != revision)
            if len(existing) == 5 and existing[3] == revision:
                window = existing
                if existing[4]:
                    now = self._clock.now()
                    fresh_tail = {row["entry_id"]: row for row in projection["retained_flow"]}
                    older = [fresh_tail.get(row["entry_id"], row) for row in expanded_rows
                             if (timestamp(row.get("retained_until")) or 0) > now]
                    projection = {**projection, "retained_flow": older,
                                  "conversation": conversation_entries({"entries": older}), "incomplete_flow_limit": 0}
            elif revision and ((expanding and wide_tail) or revalidating_expanded_flow):
                try:
                    prefix = self._read_timeline_pages(binding, sid, 5, check_conversation_read, limit=50)
                except SessionError as exc:
                    if exc.category in {"denied", "unpaired", "context_changed"}:
                        raise
                else:
                    if prefix["revision"] == revision and prefix.get("coverage") == "saved_entries_only":
                        older = prefix["entries"]
                        if prefix.get("next_cursor"):
                            window = (*window, revision, False)
                        elif "next_cursor" in prefix:
                            now = self._clock.now()
                            tail_ids = {(row["entry_id"], row["order"]) for row in projection["retained_flow"]
                                        if (timestamp(row.get("retained_until")) or 0) > now}
                            if tail_ids <= {(row["entry_id"], row["order"]) for row in older}:
                                window = (*window, revision, True)
                                projection = {**projection, "retained_flow": older,
                                              "conversation": conversation_entries({"entries": older}), "incomplete_flow_limit": 0}
                projection["flow_retry_earlier"] = len(window) == 3
            return {**projection, "flow_window": window, "flow_expanded": expanding or revalidating_expanded_flow}
        self._serial += 1
        serial = self._serial
        if action == "question":
            if self._background_refresh:
                self._set_running()
            self._question_running = serial
        else:
            self._set_running(serial, action, background=background, passive_poll=passive_poll
                              and not (manual_refresh or playback_confirmation or seek_confirmation))
        if seek_confirmation:
            self._playback_control.start_seek_refresh(serial)
        if action in {"refresh", "start", "end"}:
            self._last_current_read = serial
        if action == "end":
            self._withdraw_question()
            self.contextCleared.emit()
        question_epoch = self._question_epoch
        if not background:
            self._saved_open_retry = None
        if action != "refresh" and not keep_saved_error and not (
                action in {"search", "search_more", "search_refresh"} and value.get("inline_flow")):
            self._error = ""
        if action == "question":
            self._clear_question_recovery()
            self._reply_playback = {}
            self._pending_question = {"text": value["text"], "session_id": value["session_id"], "client_message_id": value["client_message_id"]}
            if value.get("preserve_selection"):
                self._pending_question["preserve_selection"] = True
            self._pending_question_binding = binding
            self._question_reference = deepcopy(value.get("live_reference", {}))
            self._current_reply = {}
            self._current_reply_binding = None
            self._question_receipt = {}
            self._question_status = "sending"
        elif action == "reply_playback":
            self._reply_playback_busy = value["action_id"]
        review_generation = self._question_review_generation
        # A loaded Session schedules reads in the background, but an explicit
        # refresh or playback confirmation still changes control admission now.
        if not background or manual_refresh or playback_confirmation or seek_confirmation:
            self.changed.emit()
        if action == "question" and not value.get("speaker_scope"):
            self.pendingQuestionReady.emit()

        speaker_scope = value.get("speaker_scope") if action == "question" else None

        def check_conversation_read():
            running = self._question_running if action == "question" else self._running
            if (not self._foreground or serial != running or self.transport.binding() != binding
                    or (action == "question" and question_epoch != self._question_epoch)):
                raise SessionError("context_changed")
            if speaker_scope and self._playback_control.speaker_scope() != speaker_scope:
                raise SessionError("context_changed")

        def worker():
            result = {"serial": serial, "binding": binding, "action": action, "view_epoch": view_epoch, "question_epoch": question_epoch, "raw_binding": raw_binding}
            if action == "question" and value.get("preserve_selection"):
                result["preserve_selection"] = True
            if speaker_scope:
                result["speaker_scope"] = speaker_scope
            if entry_guard is not None:
                result["entry_guard"] = entry_guard
            if action == "refresh" and manual_refresh:
                result["manual_runtime_refresh"] = True
            if playback_confirmation:
                result["playback_confirmation"] = True
            if seek_confirmation:
                result["seek_confirmation"] = True
            if manual_refresh and (saved_revalidation or action == "timeline_page"):
                result["manual_saved_refresh"] = True
            if saved_revalidation:
                result["saved_read_deadline"] = saved_deadline
                result["keep_saved_error"] = keep_saved_error
            if action in {"history", "history_refresh"} and value.get("manual_refresh"):
                result["manual_archive_refresh"] = True
            def read_active(*, isolated=False):
                output = self._playback_control.playback_output_ticket()
                try:
                    response = self.transport.active(binding, isolated=True) if isolated else self.transport.active(binding)
                    observed_at = monotonic()
                    observed_utc = self._clock.now()
                    session = active_session(response)
                    result["for_you_observation"] = (response.get("for_you"), observed_utc)
                    if output and output == self._playback_control.playback_output_ticket():
                        result["playback_timing"] = (output, observed_at, observed_utc)
                    return session
                except SessionError as exc:
                    if exc.category == "invalid":
                        result["invalid_active_read"] = True
                    raise

            if action == "timeline":
                result["saved_read_target"] = value
            elif saved_revalidation:
                result["saved_read_target"] = value["session_id"]
                result["saved_read_value"] = value
            try:
                if archive_bootstrap:
                    if not self._foreground or self._view_epoch != view_epoch:
                        raise SessionError("context_changed")
                    personal = self.transport.private_scope_owner(binding)
                    if not personal:
                        raise SessionError("profile_required")
                    result["archive_owner"] = personal
                elif bootstrap:
                    # Current owner and personal-read permission are independent.
                    # Match the existing Apple route; do not invent Profile metadata.
                    check_conversation_read()
                    current = read_active(isolated=True)
                    check_conversation_read()
                    owner = identifier(current.get("owner_profile_id")) if current else ""
                    if owner and (owner != owner.strip() or any(ord(c) == 127 for c in owner)):
                        raise SessionError("invalid")
                    personal = self.transport.private_scope_owner(binding)
                    check_conversation_read()
                    if personal and owner and personal != owner:
                        raise SessionError("context_changed")
                    owner = personal or owner
                    if not owner:
                        raise SessionError("profile_required")
                    result["session"] = current
                    result["bootstrap_owner"] = owner
                    result["bootstrap_private"] = bool(personal)
                    try:
                        result["capabilities"] = self.transport.capabilities(binding, isolated=True)
                    except SessionError as exc:
                        if exc.category in {"denied", "unpaired", "context_changed"}:
                            raise
                        result["capabilities"] = {}
                    check_conversation_read()
                    caps = result["capabilities"]
                    # The first bootstrap only establishes a binding. A subsequent
                    # independently authorized read imports the existing typed Flow.
                    sid = current.get("session_id")
                    if (personal and binding.private_authorized and sid
                            and caps.get("capabilities", {}).get("session_conversation_history") is True
                            and caps.get("contract_versions", {}).get("session_history_entries") == 2):
                        result.update(read_flow(sid, receipt_snapshot, optional=True))
                elif action == "reply_playback":
                    check_conversation_read()
                    if (view_epoch != self._view_epoch or question_epoch != self._question_epoch
                            or self._reply_playback.get("result_id") != value["result_id"]
                            or self._reply_playback_view().get("entry_id") != value["entry_id"]):
                        raise SessionError("context_changed")
                    result["reply_playback_entry"] = value["entry_id"]
                    response = self.transport.play_reply_choice(binding, value["session_id"], value["client_message_id"],
                        value["result_id"], value["action_id"])
                    accepted_question(response, binding, value)
                    if response.get("action") == "select_output":
                        result["reply_playback_output_required"] = True
                        if not self._reply_playback.get("output"):
                            result["reply_playback_output"] = frozen_playback_offer(
                                response, response.get("playback_actions"), now=self._clock.now(), output=True)
                    elif response.get("selected_action_id") != value["action_id"]:
                        raise SessionError("uncertain")
                elif action == "question":
                    # Queued work must validate the original intent without a GUI getter/tick.
                    check_conversation_read()
                    expected_pending = {key: value[key] for key in ("text", "session_id", "client_message_id")}
                    if value.get("preserve_selection"):
                        expected_pending["preserve_selection"] = True
                    if (not self._pending_question_valid() or self._pending_question != expected_pending
                            or self._question_reference != value.get("live_reference", {})):
                        raise SessionError("context_changed")
                    if (value.get("selected", {}).get("kind") == "selected_entry"
                            and not self._entry_selection_valid(value["selected"], selection_source)):
                        raise SessionError("context_changed")
                    if not speaker_scope:
                        result["question_attempt"] = "refresh" if value.get("selected") else "review"
                    result["question_review_generation"] = review_generation
                    playback_at_submission = self.ask_dj_playback_anchor()
                    response = self.transport.question(binding, value)
                    receipt = accepted_question(response, binding, value)
                    result["question_accepted"] = True
                    result["question_receipt"] = {"session_id": value["session_id"],
                        "client_message_id": value["client_message_id"], "turn_id": receipt["turn_id"],
                        "entry_ids": receipt["entry_ids"]}
                    if not speaker_scope:
                        result["reply_playback"] = reply_playback_offer(response, receipt, value, binding.resolved_profile_id,
                                                                        now=self._clock.now())
                    result["expected_session_id"] = value["session_id"]
                    if question_epoch != self._question_epoch or not self._foreground:
                        raise SessionError("context_changed")
                    check_conversation_read()
                    previous_entry = None if speaker_scope else self.read_previous_track_entry(
                        binding, response, receipt, value["session_id"])
                    check_conversation_read()
                    fresh = active_session(self.transport.active(binding))
                    if fresh.get("session_id") != value["session_id"]:
                        raise SessionError("context_changed")
                    result["session"] = fresh
                    if speaker_scope:
                        playing = session_playback(fresh)
                        expected = speaker_scope[2]
                        if (playing.get("item_id"), playing.get("state"), playing.get("source_url"),
                                playing.get("target_name")) != (*expected[1:4], expected[6]):
                            raise SessionError("context_changed")
                        result["speaker_choices"] = self._playback_control.speaker_choices(response, speaker_scope[2][4])
                    if receipt.get("history_scope") == "private_ephemeral":
                        result["private_response"] = True
                        reply, offer = ({}, {}) if speaker_scope else current_catalogue_reply(
                            response, receipt, value, now=self._clock.now())
                        if not reply and not speaker_scope:
                            reply = current_forecast_reply(response, receipt, value, fresh, self._caps,
                                                           now=self._clock.now(), language=binding.language)
                            now = self._clock.now()
                            if not reply:
                                reply = current_queue_reply(response, receipt, value, binding.resolved_profile_id, now=now)
                            if reply:
                                offer = observed_queue_offer(response, reply, binding.resolved_profile_id, now=now)
                                if notice := forecast_queue_notice(response, reply, binding.resolved_profile_id, now=now):
                                    reply["queue_notice"] = notice
                        if not reply and previous_entry is not None and playback_at_submission == session_playback(fresh).get("item_id"):
                            reply = current_previous_track_reply(response, receipt, value, fresh, previous_entry,
                                                                 now=self._clock.now())
                        result["current_reply"] = reply
                        if not result["current_reply"]:
                            result["current_reply"] = current_reply(response, binding, value, fresh, now=self._clock.now())
                        if offer:
                            result["reply_playback"] = offer
                    else:
                        result.update(read_flow(value["session_id"], result["question_receipt"], optional=bool(speaker_scope)))
                elif action in {"history", "history_more", "history_refresh"}:
                    if read_archive_capabilities:
                        if not self._foreground or self._view_epoch != view_epoch:
                            raise SessionError("context_changed")
                        result["archive_capabilities"] = self.transport.capabilities(binding, isolated=True)
                        if not self._supports_history(result["archive_capabilities"]):
                            raise SessionError("unsupported")
                    result["history"] = self._read_history(binding, value, view_epoch)
                elif action == "timeline":
                    sid = value
                    if reading and not reading.get("prefer_tail"):
                        try:
                            response = self.transport.timeline(binding, sid, window="anchor", anchor_entry_id=reading["entry_id"])
                            decoded = history_page(response, session_id=sid, now=self._clock.now())
                        except SessionError as exc:
                            if exc.category != "unavailable" or exc.code != "history_unavailable":
                                raise
                        else:
                            if any(row["entry_id"] == reading["entry_id"] and row.get("state") != "source_withdrawn"
                                   for row in decoded["entries"]):
                                result["timeline"] = presented_history(decoded)
                                result["reading_restore"] = reading
                    if "timeline" not in result:
                        if self._view_epoch != view_epoch:
                            raise SessionError("context_changed")
                        response = self.transport.timeline(binding, sid)
                        result["timeline"] = presented_history(history_page(response, session_id=sid, now=self._clock.now()))
                        if reading and any(row["entry_id"] == reading["entry_id"] and row.get("state") != "source_withdrawn"
                                           for row in result["timeline"]["entries"]):
                            result["reading_restore"] = reading
                elif action == "timeline_extend":
                    if value.get("saved_recent"):
                        result["timeline"] = self._read_saved_recent_entries(binding, value["session_id"], view_epoch, serial)
                        result["saved_recent"] = True
                    else:
                        result["timeline"] = self._read_timeline_prefix(binding, value["session_id"], value["pages"], view_epoch, serial)
                        result["timeline_prefix"] = True
                    result["timeline_trail"] = []
                    if value.get("reading"):
                        result["reading_restore"] = value["reading"]
                    elif value.get("reading_anchor"):
                        result["reading_anchor"] = value["reading_anchor"]
                elif action == "timeline_previous":
                    sid, target = value["session_id"], value["target"]
                    try:
                        if target.get("prefix_pages"):
                            decoded = self._read_timeline_prefix(binding, sid, target["prefix_pages"], view_epoch, serial)
                        else:
                            request = {key: value for key, value in target.items() if key != "reading"}
                            response = self.transport.timeline(binding, sid, **request)
                            decoded = history_page(response, session_id=sid, now=self._clock.now())
                        if target.get("window") == "anchor" and not any(row["entry_id"] == target["anchor_entry_id"] for row in decoded["entries"]):
                            raise SessionError("unavailable")
                        if decoded["revision"] != value["revision"]:
                            raise SessionError("conflict")
                        result["timeline"] = presented_history(decoded)
                        result["timeline_prefix"] = bool(target.get("prefix_pages"))
                        if "prefix_pages" not in target and target.get("window") is None:
                            result["timeline"]["_page_cursor"] = target["cursor"]
                        result["timeline_trail"] = value["trail"]
                        if target.get("reading"):
                            result["reading_restore"] = target["reading"]
                    except SessionError as exc:
                        if exc.category != "conflict":
                            raise
                        # An old cursor/revision is not a grant. Re-read only a currently visible entry.
                        anchor = value["visible_anchor"]
                        response = self.transport.timeline(binding, sid, window="anchor", anchor_entry_id=anchor) if anchor else self.transport.timeline(binding, sid)
                        decoded = history_page(response, session_id=sid, now=self._clock.now())
                        if anchor and not any(row["entry_id"] == anchor for row in decoded["entries"]):
                            raise SessionError("unavailable")
                        result["timeline"] = presented_history(decoded)
                        result["timeline_trail"] = []
                        result["reading_anchor"] = anchor
                elif action in {"timeline_refresh", "timeline_page"}:
                    sid = value["session_id"]
                    if action == "timeline_page":
                        response = self.transport.timeline(binding, sid, window=None, cursor=value["cursor"])
                    elif value.get("page_cursor") is not None:
                        try:
                            response = self.transport.timeline(binding, sid, window=None, cursor=value["page_cursor"])
                            response = {**response, "_page_cursor": value["page_cursor"]}
                        except SessionError as exc:
                            if exc.category != "conflict":
                                raise
                            # Changed grant/revision invalidates the cursor: re-read only the visible anchor.
                            result["saved_cursor_rejected"] = True
                            response = self.transport.timeline(binding, sid, window="anchor", anchor_entry_id=value["entry_id"]) if value["entry_id"] else self.transport.timeline(binding, sid)
                    elif value["entry_id"] and value.get("window") != "tail":
                        response = self.transport.timeline(binding, sid, window="anchor", anchor_entry_id=value["entry_id"])
                    else:
                        response = self.transport.timeline(binding, sid)
                    result["timeline"] = presented_history(history_page(response, session_id=sid, now=self._clock.now()))
                    if action == "timeline_page" and value.get("revision") and response["revision"] != value["revision"]:
                        raise SessionError("conflict")
                    if action == "timeline_page":
                        result["timeline"]["_page_cursor"] = value["cursor"]
                        result["timeline_trail"] = value.get("trail", [])
                    result["reading_anchor"] = value.get("entry_id", "")
                elif action in {"search", "search_more", "search_refresh"}:
                    result["search_target"] = {"session_id": value["session_id"], "query": value["query"]}
                    result["inline_flow_search"] = value.get("inline_flow") is True
                    result["search"] = self._read_search(binding, value, view_epoch)
                elif action == "archive_search":
                    result["archive_reuse_deadline"] = self._clock.now() + _ARCHIVE_BACK_REUSE_SECONDS
                    result["archive_search"] = self._read_archive_search(binding, value, view_epoch)
                elif action == "open_entry":
                    if entry_guard is not None and not entry_guard():
                        raise SessionError("context_changed")
                    if read_archive_capabilities:
                        result["archive_capabilities"] = self.transport.capabilities(binding, isolated=True)
                        if not self._supports_history(result["archive_capabilities"]):
                            raise SessionError("unsupported")
                        if not entry_guard():
                            raise SessionError("context_changed")
                    sid, eid = value["session_id"], value["entry_id"]
                    try:
                        response = self.transport.open_entry(binding, sid, eid)
                    except SessionError as exc:
                        if entry_guard is not None and exc.category == "unavailable" and exc.code == "history_unavailable":
                            result["withdrawn_ask_dj_entry"] = (sid, eid)
                        raise
                    opened_entry(response, sid, eid, now=self._clock.now())
                    if entry_guard is not None and not entry_guard():
                        raise SessionError("context_changed")
                    result["timeline"] = presented_history(history_page(self.transport.timeline(binding, sid, window="anchor", anchor_entry_id=eid), session_id=sid, now=self._clock.now()))
                    if not any(row["entry_id"] == eid for row in result["timeline"]["entries"]):
                        raise SessionError("unavailable")
                    result["timeline"]["selected_entry_id"] = eid
                    if entry_guard is not None:
                        result["timeline"]["_opened_from_ask_dj"] = True
                else:
                    if action == "start":
                        try:
                            start_reply = self.transport.start(binding, value)
                        except SessionError as start_error:
                            if start_error.category != "uncertain":
                                raise
                            # The original write may have succeeded. Confirm it through the current Session only.
                            check_conversation_read()
                            try:
                                recovered = read_active()
                            except SessionError as read_error:
                                if read_error.category in {"denied", "unpaired", "context_changed"}:
                                    raise
                                raise start_error from None
                            check_conversation_read()
                            if recovered.get("runtime_state") != "active":
                                raise
                            result["session"] = recovered
                        else:
                            if isinstance(start_reply, dict) and start_reply.get("session") is not None:
                                check_conversation_read()
                                try:
                                    started = active_session(start_reply)
                                except SessionError:
                                    # A fresh read can still recover older or incomplete acknowledgements.
                                    pass
                                else:
                                    if started.get("runtime_state") == "active":
                                        result["session"] = started
                                        result["for_you_observation"] = (start_reply.get("for_you"), self._clock.now())
                    elif action == "end":
                        end_reply = self.transport.end(binding, value)
                        ended = end_reply.get("session") if isinstance(end_reply, dict) else None
                        if (isinstance(ended, dict) and ended.get("session_id") == value
                                and ended.get("runtime_state") == "ended"):
                            check_conversation_read()
                            try:
                                result["session"] = active_session(end_reply)
                            except SessionError:
                                pass
                            else:
                                self._ready.emit(result)
                                return
                    # A pure current read, never a write replay or optimistic local Session.
                    if action == "refresh":
                        check_conversation_read()
                    if "session" not in result:
                        result["session"] = read_active()
                    if action == "refresh":
                        check_conversation_read()
                    try:
                        result["capabilities"] = self.transport.capabilities(binding)
                    except SessionError as exc:
                        if exc.category in {"denied", "unpaired", "context_changed"}:
                            raise
                        result["capabilities"] = {}
                    caps = result["capabilities"]
                    sid = result["session"].get("session_id")
                    session = result["session"]
                    broadcast = session.get("broadcast")
                    if (action == "refresh" and self._forecast_visible and not binding.private_session
                            and binding.profile_id and binding.profile_id == binding.resolved_profile_id
                            and view_epoch == self._view_epoch and sid and isinstance(broadcast, dict)
                            and forecast_supported(session, caps)
                            and (manual_refresh or "session_forecast" not in broadcast)):
                        check_conversation_read()
                        try:
                            forecast = self.transport.forecast(binding, sid)
                        except SessionError as exc:
                            if exc.category in {"denied", "unpaired", "context_changed"}:
                                raise
                            if exc.category == "offline" and self._forecast_visible and view_epoch == self._view_epoch:
                                result["forecast_transport_interrupted"] = True
                        else:
                            check_conversation_read()
                            if self._forecast_visible and view_epoch == self._view_epoch:
                                candidate = {**session, "broadcast": {**broadcast, "session_forecast": forecast}}
                                now = self._clock.now()
                                active = forecast_projection(session, caps, now)
                                fresh = forecast_projection(candidate, caps, now)
                                if fresh and (
                                    active is None or fresh["revision"] > active["revision"]
                                    or (fresh["revision"] == active["revision"]
                                        and active["state"] in ("ready", "limited")
                                        and fresh["state"] in ("empty", "expired", "withdrawn"))
                                ):
                                    result["session"] = candidate
                    if sid and caps.get("capabilities", {}).get("session_conversation_history") is True and caps.get("contract_versions", {}).get("session_history_entries") == 2:
                        result["receipt_update"] = receipt_snapshot
                        result.update(read_flow(sid, receipt_snapshot, optional=True))
            except SessionError as exc:
                result["error"] = exc.category
                result["error_code"] = exc.code
                if (action == "question" and exc.category == "reference_unavailable"
                        and not result.get("question_accepted") and value.get("selected", {}).get("kind") == "selected_entry"):
                    result["unavailable_question_entry"] = (value["selected"]["session_id"], value["selected"]["entry_id"])
                if (exc.category == "conversation_busy" and result.get("question_attempt") and not result.get("question_accepted")
                        and (not value.get("preserve_selection") or value.get("retry_attempt"))):
                    # Core reports busy before reserving or executing this question.
                    result["busy_retry"] = {key: deepcopy(value[key])
                        for key in ("text", "session_id", "client_message_id", "selected")}
                    result["busy_retry"]["selection_source"] = selection_source
                    result["busy_retry"]["live_reference"] = deepcopy(value.get("live_reference", {}))
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                result["error"] = "invalid"
            self._ready.emit(result)

        executor = self.backend._question_executor if action == "question" else self.backend._session_executor
        executor.submit(worker)

    def _observe_contribution_wake(self, result):
        # A successful current read may wake the appliance once. Reconnects,
        # older Flow rows and the first snapshot for a scope only establish a baseline.
        session_id = self._session.get("session_id")
        if (not session_id or self._session.get("runtime_state") != "active"
                or not self._foreground or not private_scope_allowed(self)):
            self._contribution_wake_scope = None
            return
        scope = (result["binding"], session_id)
        same_scope = scope == self._contribution_wake_scope
        if not same_scope:
            self._contribution_wake_scope = scope
            self._contribution_wake_at = float("-inf")
        current_id = next((row["moment_id"] for row in self._moments if row["current"]), None)
        if current_id is None:
            return
        rows = self._session["broadcast"]["dj_moments"]
        contribution = next(row for row in rows if isinstance(row, dict) and row.get("moment_id") == current_id)
        created = timestamp(contribution.get("created_at"))
        now = self._clock.now()
        if created is None or not self._contribution_wake_at < created <= now:
            return
        self._contribution_wake_at = created
        if same_scope and result["action"] == "refresh" and now - created <= 45:
            self.newCurrentContribution.emit()

    def _set_connection_offline(self, offline):
        if self._connection_offline == offline:
            return
        self._connection_offline = offline
        if offline:
            self._playback_control.clear_artwork_presentation()
            self._playback_control.cancel_speaker_choice()
            self._playback_control.hide(keep_volume_display=True)
            self._playback_control.sync_progress()

    @Slot(object)
    def _apply(self, result):
        scope_changed = False
        question = result["action"] == "question"
        if result["serial"] != (self._question_running if question else self._running):
            return
        if question:
            pending, pending_binding = self._pending_question, self._pending_question_binding
            self._question_running = 0
            self._pending_question = {}
            self._pending_question_binding = None
            if result["question_epoch"] != self._question_epoch:
                self.changed.emit()
                return
        else:
            seek_admitted = not result.get("seek_confirmation") or self._playback_control.finish_seek_refresh(result["serial"])
            self._set_running()
            if not seek_admitted:
                self.changed.emit()
                return
        try:
            if result["binding"] != self.transport.binding():
                self.invalidate()
                return
        except SessionError:
            self.invalidate()
            return
        if result["action"] == "reply_playback":
            self._reply_playback_busy = ""
            error = result.get("error")
            current = (result["view_epoch"] == self._view_epoch and result["question_epoch"] == self._question_epoch
                       and self._active_conversation_scope())
            continuation = result.get("reply_playback_output")
            offer = self._reply_playback
            show_outputs = bool(current and continuation and continuation["result_id"] != offer.get("result_id")
                and self._reply_playback_view().get("entry_id") == result["reply_playback_entry"])
            if show_outputs:
                self._remember_reply_playback({**offer, **continuation,
                    "deadline": min(offer["deadline"], continuation["deadline"])}, result["binding"])
            elif error != "conversation_busy":
                self._reply_playback = {}
            if error == "denied":
                self.invalidate()
            self.changed.emit()
            if current and not show_outputs and error not in {"context_changed", "denied"}:
                if result.get("reply_playback_output_required"):
                    key = "session_output_unavailable"
                elif error == "reply_choice_unavailable":
                    key = "ask_dj_playback_choice_unavailable"
                elif error:
                    key = "session_uncertain" if error == "uncertain" else "ask_dj_action_rejected"
                else:
                    key = "session_playback_sent"
                self.backend.showToastForContext(self.backend.tr_key(key), "playback")
                self.refresh()
            return
        if result.get("entry_guard") is not None and not result["entry_guard"]():
            self.changed.emit()
            return
        if result.get("flow_expanded") and result.get("view_epoch") != self._view_epoch:
            self.changed.emit()
            return
        manual_runtime_refresh = result.get("manual_runtime_refresh") and result["view_epoch"] == self._view_epoch
        started_in_view = result["action"] == "start" and result["view_epoch"] == self._view_epoch
        if (result.get("receipt_update") and result["question_epoch"] == self._question_epoch
                and result["receipt_update"].get("client_message_id") == self._question_receipt.get("client_message_id")):
            self._question_receipt = result["receipt_update"]
        if question:
            speaker_scope = result.get("speaker_scope")
            if speaker_scope and speaker_scope != self._playback_control.speaker_scope():
                self._question_status = ""
                self.changed.emit()
                return
            if speaker_scope:
                self._playback_control.admit_speakers(
                    result["binding"], speaker_scope, None if result.get("error") else result.get("speaker_choices"))
            self._question_receipt = result.get("question_receipt", {})
            offer = result.get("reply_playback")
            if offer and not result.get("error") and result["view_epoch"] == self._view_epoch:
                self._remember_reply_playback(offer, result["binding"])
            if not result.get("preserve_selection"):
                self._selection = {}
            recovery = result.get("question_attempt")
            error = result.get("error")
            retry = result.get("busy_retry")
            can_retry = bool(retry)
            if (recovery and result.get("error_code") == ASK_DJ_AGENT_UNAVAILABLE
                    and result.get("question_review_generation") == self._question_review_generation
                    and (scope := self._active_conversation_scope())
                    and scope == (pending_binding, pending.get("session_id"))):
                self._question_status = "agent_unavailable"
                self._unconfirmed_question = {"scope": scope, "epoch": self._question_epoch,
                    "request_id": pending["client_message_id"], "action": "refresh", "error": ""}
                self.changed.emit()
                return
            unavailable_entry = result.get("unavailable_question_entry")
            if (unavailable_entry and recovery
                    and result.get("question_review_generation") == self._question_review_generation
                    and (scope := self._active_conversation_scope())
                    and scope == (pending_binding, pending.get("session_id"))):
                def available(row):
                    return (row.get("session_id"), row.get("entry_id")) != unavailable_entry

                self._retained_flow = [row for row in self._retained_flow if available(row)]
                self._conversation = [row for row in self._conversation if available(row)]
                if "entries" in self._timeline:
                    self._timeline = {**self._timeline, "entries": [row for row in self._timeline["entries"] if available(row)]}
                self._selection = {}
                self._question_status = "reference_unavailable"
                self._unconfirmed_question = {"scope": scope, "epoch": self._question_epoch,
                    "request_id": pending["client_message_id"], "action": "refresh", "error": "", "reference_unavailable": True}
                self.changed.emit()
                return
            if (recovery and result.get("error_code") == "operation_confirmed"
                    and result.get("question_review_generation") == self._question_review_generation
                    and (scope := self._active_conversation_scope())
                    and scope == (pending_binding, pending.get("session_id"))):
                request_id = pending["client_message_id"]
                observed = self._flow_window and self._flow_window[:2] == scope
                if observed and _conversation_answer_observed(self._conversation, request_id, self._clock.now()):
                    self._question_status = "accepted"
                else:
                    self._record_question_delivery(scope, request_id)
                    self._reconcile_question = True
                self.changed.emit()
                self._reconcile_if_idle()
                return
            if (recovery and (can_retry or error in {"uncertain", "unavailable"}) and not result.get("question_accepted")
                    and result.get("question_review_generation") == self._question_review_generation
                    and (scope := self._active_conversation_scope(question_error=error))
                    and scope == (pending_binding, pending.get("session_id"))):
                request_id = pending["client_message_id"]
                observed = self._flow_window and self._flow_window[:2] == scope
                now = self._clock.now()
                if observed and _conversation_answer_observed(self._conversation, request_id, now):
                    self._question_status = "accepted"
                    self.changed.emit()
                    return
                if observed and _conversation_question_entry(self._conversation, request_id, now):
                    self._record_question_delivery(scope, request_id)
                    self.changed.emit()
                    return
                if not (observed and _conversation_request_observed(self._retained_flow, request_id)):
                    body = (_conversation_draft_text(pending["text"], pending["text"])
                            if error == "uncertain" else "")
                    action = "retry" if can_retry else "review" if recovery == "review" and body else "refresh"
                    self._unconfirmed_question = {
                        "scope": scope, "epoch": self._question_epoch, "request_id": request_id,
                        "action": action, "text": body, "error": error, "retry": retry,
                    }
            # A concurrent current read owns Runtime/capability authority. Reconcile with a new
            # read after it, never overwrite it with the question worker's older snapshot.
            failure_status = "busy" if can_retry else "uncertain" if error == "uncertain" else "failed"
            if result.get("error") in {"denied", "unpaired"}:
                self.invalidate()
                self._error = result["error"]
                self.changed.emit()
                return
            if result.get("private_response") and "error" not in result:
                self._question_receipt = {}
                self._question_reference = {}
                self._current_reply = result.get("current_reply", {})
                self._current_reply_binding = result["binding"]
                if self._current_reply.get("catalogue_deadline") is not None:
                    known = self._reply_playback
                    if known.get("reply_id") == self._current_reply["reply_id"]:
                        self._current_reply = {**self._current_reply, "catalogue_deadline": known["deadline"]}
                    else:
                        self._current_reply = {}
                if not self._current_reply_valid():
                    self._current_reply = {}
                    self._current_reply_binding = None
                self._question_status = "current_answer" if self._current_reply else "accepted_unavailable"
                self.changed.emit()
                if self._current_reply:
                    self.currentReplyReady.emit()
                return
            if self._last_current_read > result["serial"]:
                self._question_status = "accepted_unavailable" if result.get("question_accepted") else failure_status
                self._reconcile_question = True
                self.changed.emit()
                self._reconcile_if_idle()
                return
            if "error" in result:
                self._question_status = "accepted_unavailable" if result.get("question_accepted") else failure_status
                if speaker_scope or can_retry:
                    self.changed.emit()
                    return
                self._conversation = []
                self._retained_flow = []
                self._flow_read_failed = False
                self._flow_window = None
                self._incomplete_flow_limit = 0
                if result["error"] not in {"denied", "context_changed", "unpaired"}:
                    self._error = result["error"]
                    self.changed.emit()
                    return
            else:
                self._question_status = "accepted_unavailable"
                # The question's GET is a receipt check, not a replacement Runtime snapshot.
                if not speaker_scope or "flow_window" in result:
                    self._conversation = self._without_withdrawn_entries(result.get("conversation", []))
                    self._apply_retained_flow(result)
                self._expire()
                confirmed = self._confirm_question()
                self.changed.emit()
                if confirmed:
                    self.questionConfirmed.emit(confirmed)
                return
        if result.get("inline_flow_search"):
            target = result["search_target"]
            scope = self._active_conversation_scope()
            if (result.get("view_epoch") != self._view_epoch or not self._search_supported()
                    or scope != (result["binding"], target["session_id"])):
                self.changed.emit()
                return
            if result.get("error") in {"denied", "unpaired"}:
                self.invalidate()
                return
            if result.get("error") == "context_changed":
                self.changed.emit()
                return
            if "error" in result:
                self._search = {**target, "error": result["error"]}
            else:
                self._search = {**self._filter_withdrawn_history(result["search"], "matches"), "_inline_flow": True}
            # An optional query must not mark live playback/Flow disconnected or
            # alter the Saved Sessions renderer's cursor/error state.
            self._expire()
            self.changed.emit()
            self.searchUpdated.emit()
            return
        history_action = result["action"] in _HISTORY_READ_ACTIONS
        if (result["action"] in _CONNECTION_READ_ACTIONS
                and result.get("view_epoch") == self._view_epoch):
            if result.get("error") == "offline":
                self._set_connection_offline(True)
            elif "error" not in result:
                self._set_connection_offline(False)
            if result["action"] == "refresh" and "error" in result:
                self._vibecast.clear_toolbar()
        if result["action"] == "archive_search":
            if result.get("view_epoch") != self._view_epoch:
                self.changed.emit()
                return
            if result.get("error") not in {"denied", "context_changed", "unpaired"}:
                self._archive_search = result.get("archive_search") or {
                    "query": self._archive_search["query"], "error": result["error"],
                }
                self._record_archive_search_context(result["binding"], result.get("archive_reuse_deadline", 0))
                self._expire()
                self.changed.emit()
                return
        if history_action and result.get("view_epoch") != self._view_epoch:
            self.changed.emit()
            return
        if result.get("entry_guard") is not None and "error" in result:
            self.askDjEntryOpenFailed.emit(*result.get("withdrawn_ask_dj_entry", ("", "")))
        if result.get("archive_owner") and "error" not in result:
            owner = result["archive_owner"]
            if (self.backend.cfg.private_session or (self._bootstrap_current() and self._bootstrap_owner != owner)):
                result["error"] = "context_changed"
            else:
                self._bootstrap_binding = result["raw_binding"]
                self._bootstrap_owner = owner
                self._bootstrap_private = True
                self._owner_epoch += 1
                self._saved_reading_positions.clear()
                self._caps = {}
                self.ownerScopeChanged.emit()
                if self._view_epoch == result["view_epoch"]:
                    self._launch("history", {"pages": 1, "window_change": True})
                return
        if "archive_capabilities" in result and "error" not in result:
            self._caps = result["archive_capabilities"]
        saved_deadline = result.get("saved_read_deadline")
        if "timeline" in result and saved_deadline is not None and saved_deadline <= self._clock.now():
            # The GUI may have withdrawn the header while the read was pending.
            del result["timeline"]
            result["error"] = "unavailable"
        if "history" in result and "error" not in result:
            try:
                page = result["history"]
                checked = []
                # The aggregate is bounded to100 headers; each wire page stays20.
                for start in range(0, max(1, len(page["sessions"])), 50):
                    checked.extend(history_page({**page, "sessions": page["sessions"][start:start + 50]}, now=self._clock.now())["sessions"])
                result["history"] = {**page, "sessions": checked}
            except SessionError as exc:
                result["error"] = exc.category
        temporary_history_failure = result.get("error") == "offline" or (
            result.get("error") == "unavailable" and result.get("error_code") == HISTORY_TEMPORARY_UNAVAILABLE)
        if "error" in result and result["action"] in {"history", "history_more", "history_refresh"}:
            if temporary_history_failure and not self._timeline and self._archive_binding_current():
                self._sessions = [row for row in self._sessions if row.get("_history_deadline") is not None]
                self._error = result["error"]
                self._expire()
                self.changed.emit()
                self.historyUpdated.emit()
                if result.get("manual_archive_refresh"):
                    self.archiveRefreshFinished.emit(False)
                return
            self._sessions = []
            self._archive_binding = None
            self._archive_summary_binding = None
            self._history_cursor = ""
            self._history_pages = 1
            self._history_start = ""
            self._history_scope = None
            self._history_before = None
            self._history_trail = []
            self._history_reset = False
        if "error" in result and history_action and result["error"] not in {"denied", "context_changed", "unpaired"}:
            target = result.get("search_target")
            if (target and result["error"] in {"offline", "invalid"}
                    and self._confirmed_saved_timeline(target["session_id"], result["binding"])):
                # The failed read can neither replace the timeline nor authorize old search results.
                self._search = {**target, "error": result["error"]}
                self._expire()
                self.changed.emit()
                self.searchUpdated.emit()
                return
            request = result.get("saved_read_value")
            if (temporary_history_failure and request and not result.get("saved_cursor_rejected")
                    and self._confirmed_saved_timeline(result["saved_read_target"], result["binding"])):
                # Keep the confirmed page through a temporary failure without renewing retention.
                self._expire()
                self._error = result["error"]
                self.changed.emit()
                self.timelineUpdated.emit(request.get("reading_anchor", request.get("entry_id", "")))
                if result.get("manual_saved_refresh"):
                    self.savedRefreshFinished.emit(False)
                return
            if result.get("saved_read_target") and not result.get("saved_cursor_rejected") and (result["error"] == "offline"
                    or (result["action"] == "timeline" and result["error"] == "unavailable")):
                self._saved_open_retry = {
                    "session_id": result["saved_read_target"], "action": result["action"],
                    "value": result.get("saved_read_value"), "epoch": result["view_epoch"],
                    "binding": result["binding"],
                }
            self._search = {}
            self._timeline = {}
            self._saved_timeline_binding = None
            self._saved_summary_binding = None
            self._timeline_trail = []
            self._error = result["error"]
            self.changed.emit()
            if result.get("manual_archive_refresh"):
                self.archiveRefreshFinished.emit(False)
            if result.get("manual_saved_refresh"):
                self.savedRefreshFinished.emit(False)
            return
        if (result["action"] == "refresh"
                and (result.get("error") in {"offline", "unavailable"} or result.get("invalid_active_read"))
                and not result.get("error_code") and "session" not in result
                and self._session.get("runtime_state") == "active" and self._last_runtime_read is not None):
            previous_binding, observed_at = self._last_runtime_read
            grace_seconds = max(45, effective_session_refresh_seconds(self.backend.cfg) + 20)
            if previous_binding == result["raw_binding"] and self._clock.now() - observed_at < grace_seconds:
                # Keep the confirmed view briefly without extending any content grant.
                self._expire()
                self.changed.emit()
                if manual_runtime_refresh:
                    self.runtimeRefreshFinished.emit(False)
                self._reconcile_if_idle()
                return
        if "error" in result:
            self._last_runtime_read = None
            scope_changed = self._bootstrap_binding is not None
            self._owner_epoch += 1
            self._saved_reading_positions.clear()
            self._bootstrap_binding = None
            self._bootstrap_owner = ""
            self._bootstrap_private = False
            question_status = self._question_status
            self._withdraw_question()
            if question:
                self._question_status = question_status
            self._search = {}
            self._session = {}
            self._archive_search = {}
            self._archive_search_context = None
            self._forecast.reset()
            self._moments = []
            self._conversation = []
            self._retained_flow = []
            self._flow_read_failed = False
            self._flow_window = None
            self._incomplete_flow_limit = 0
            self._selection = {}
            self._timeline = {}
            self._saved_timeline_binding = None
            self._saved_summary_binding = None
            self._timeline_trail = []
            self._sessions = []
            self._archive_binding = None
            self._archive_summary_binding = None
            self._history_cursor = ""
            self._history_pages = 1
            self._history_start = ""
            self._history_scope = None
            self._history_before = None
            self._history_trail = []
            self._history_reset = False
            self._loaded = False
            self._history_loaded = False
            self._error = result["error"]
        else:
            if "session" in result:
                self._error = ""
                self._last_runtime_read = (result["raw_binding"], self._clock.now())
                new_owner = result.get("bootstrap_owner", "")
                old_scope = (self._bootstrap_owner, self._bootstrap_private)
                self._bootstrap_binding = result["raw_binding"] if new_owner else None
                self._bootstrap_owner = new_owner
                self._bootstrap_private = result.get("bootstrap_private", False)
                if old_scope != (new_owner, self._bootstrap_private):
                    self._owner_epoch += 1
                    self._saved_reading_positions.clear()
                    scope_changed = True
                    self._clear_archive(notify=False)
                    self._timeline = {}
                    self._saved_timeline_binding = None
                    self._saved_summary_binding = None
                    self._timeline_trail = []
                    self._search = {}
                    self._withdraw_question()
                incoming_session = result["session"]
                if self._session.get("session_id") != incoming_session.get("session_id"):
                    self._withdraw_question()
                self._loaded = True
                self._session = self._without_withdrawn_moments(incoming_session)
                same_view = result["view_epoch"] == self._view_epoch
                self._playback_control.record_progress(
                    result["binding"], result.get("playback_timing") if same_view else None)
                if same_view:
                    self._playback_control.admit_artwork_skip_runtime()
                if result.get("playback_confirmation") and result["view_epoch"] == self._view_epoch:
                    self._playback_control.hide(reset=True)
                self._moments = live_presentations(self._session, now=self._clock.now())
                self._caps = result.get("capabilities", self._caps)
                if same_view and "for_you_observation" in result:
                    self._receive_for_you(self._for_you_scope(), *result["for_you_observation"])
                owner_scope = self._forecast_owner_scope() if result["view_epoch"] == self._view_epoch else None
                self._forecast.receive(self._session, self._caps, self._clock.now(), owner_scope=owner_scope,
                    preserve_transport=self._forecast_visible and result.get("forecast_transport_interrupted", False))
                if result["view_epoch"] == self._view_epoch:
                    playback = session_playback(self._session)
                    self._horizon_preview.receive(
                        self._session, self._horizon_scope(playback), playback, self._clock.now())
                if not self._composer_supported():
                    self._withdraw_question()
                self._conversation = self._without_withdrawn_entries(result.get("conversation", []))
                self._apply_retained_flow(result)
                if not self._history_supported():
                    self._timeline = {}
                    self._saved_timeline_binding = None
                    self._saved_summary_binding = None
                    self._timeline_trail = []
                    self._conversation = []
                    self._retained_flow = []
                    self._flow_read_failed = False
                    self._flow_window = None
                    self._incomplete_flow_limit = 0
                    self._sessions = []
                    self._archive_binding = None
                    self._archive_summary_binding = None
                    self._history_cursor = ""
                    self._history_pages = 1
                    self._history_start = ""
                    self._history_scope = None
                    self._history_before = None
                    self._history_trail = []
                    self._history_reset = False
                    self._history_loaded = False
                    self._search = {}
                elif not self._search_supported():
                    self._search = {}
            if "history" in result:
                self._history_loaded = True
                rows = result["history"]["sessions"]
                # Atomic replacement from newly read pages, never append cached headers.
                old_deadlines = {row["session_id"]: row.get("_history_deadline") for row in self._sessions}
                for row in rows:
                    old = old_deadlines.get(row["session_id"])
                    if old is not None:
                        row["_history_deadline"] = min(old, row["_history_deadline"]) if row.get("_history_deadline") is not None else old
                self._sessions = rows
                self._archive_binding = result["binding"]
                self._archive_summary_binding = result["binding"] if self._summary_supported() else None
                self._history_pages = result["history"].get("_pages", 1)
                self._history_start = result["history"].get("_start", "")
                self._history_scope = result["history"].get("_scope")
                self._history_before = result["history"].get("_before")
                self._history_trail = result["history"].get("_trail", [])
                self._history_reset = result["history"].get("_window_reset", False)
                self._history_cursor = page_cursor(result["history"].get("next_cursor"))
            if "search" in result:
                self._search = self._filter_withdrawn_history(result["search"], "matches")
            if "timeline" in result:
                if result.get("keep_saved_error") and self._error == "offline":
                    self._error = ""
                incoming = result["timeline"]
                if not result.get("timeline_prefix"):
                    incoming = {key: value for key, value in incoming.items() if key != "_prefix_pages"}
                if not result.get("saved_recent"):
                    incoming = {key: value for key, value in incoming.items()
                                if key not in {"_saved_recent_limit", "_saved_recent_complete"}}
                if "timeline_trail" in result:
                    self._timeline_trail = result["timeline_trail"]
                elif (result["action"] != "timeline_refresh" or incoming["revision"] != self._timeline.get("revision")
                        or "_page_cursor" not in incoming):
                    self._timeline_trail = []
                header = incoming["session"]
                sid = header.get("session_id")
                headers = self._sessions + self._archive_search.get("sessions", [])
                deadlines = [row["_history_deadline"] for row in headers
                    if row["session_id"] == sid and row.get("_history_deadline") is not None]
                if self._timeline.get("session", {}).get("session_id") == sid and self._timeline.get("_session_deadline") is not None:
                    deadlines.append(self._timeline["_session_deadline"])
                if deadlines:
                    incoming = {**incoming, "_session_deadline": min(deadlines)}
                self._timeline = self._filter_withdrawn_history(incoming, "entries")
                self._saved_timeline_binding = (result["binding"] if deadlines and header.get("read_only") is True
                    and header.get("lifecycle_status") in {"ENDED", "INTERRUPTED"} else None)
                self._saved_summary_binding = result["binding"] if self._summary_supported() else None
                # A same-scope/revision background page check must not close an active search.
                # Search separately re-reads every displayed page; changed scope/revision withdraws it.
                if not (result["action"] in {"timeline_refresh", "timeline_extend"}
                        and incoming.get("session", {}).get("session_id") == self._search.get("session_id")
                        and (incoming["revision"] == self._search.get("revision")
                            or (self._search.get("error") and self._saved_timeline_binding == result["binding"]))):
                    self._search = {}
        if scope_changed:
            # Announce the complete new scope, never new authority with old bodies.
            self.contextCleared.emit()
            self.ownerScopeChanged.emit()
        # Worker results may have waited on the GUI queue beyond their original deadline.
        self._expire()
        confirmed = self._confirm_question()
        self.changed.emit()
        if manual_runtime_refresh:
            self.runtimeRefreshFinished.emit("session" in result and "error" not in result
                                             and not result.get("flow_read_failed"))
        if "session" in result and "error" not in result:
            if started_in_view:
                started_session = self.active_session_id()
                if started_session:
                    self.sessionStarted.emit(started_session)
            if result["action"] == "refresh" and result["view_epoch"] == self._view_epoch:
                self._vibecast.refresh_toolbar()
            self._observe_contribution_wake(result)
        elif "error" in result and not self._session:
            self._contribution_wake_scope = None
        if confirmed:
            self.questionConfirmed.emit(confirmed)
        if "history" in result and "error" not in result:
            self.historyUpdated.emit()
            if result.get("manual_archive_refresh"):
                self.archiveRefreshFinished.emit(True)
            if result["history"].get("_window_change"):
                reading = result["history"].get("_reading", {})
                if any(row["session_id"] == reading.get("session_id") for row in self._sessions):
                    self.archivePositioned.emit(reading["session_id"], reading["offset"])
                else:
                    self.archivePositioned.emit("", 0)
        if "search" in result and "error" not in result:
            self.searchUpdated.emit()
        if "timeline" in result and "error" not in result:
            if result.get("manual_saved_refresh"):
                self.savedRefreshFinished.emit(True)
            reading = result.get("reading_restore", {})
            if reading and any(row["entry_id"] == reading["entry_id"] for row in self._timeline.get("entries", [])):
                self.timelinePositioned.emit(reading["entry_id"], reading["offset"])
            else:
                self.timelineUpdated.emit(result.get("reading_anchor", self._timeline.get("selected_entry_id", "")))
        if result["action"] == "open_entry" and "error" not in result:
            anchor = self._timeline.get("selected_entry_id")
            if anchor and any(row["entry_id"] == anchor for row in self._timeline.get("entries", [])):
                self.entryOpened.emit()
            elif result.get("entry_guard") is not None and result["entry_guard"]():
                self.askDjEntryOpenFailed.emit("", "")
        self._reconcile_if_idle()

    def _reconcile_if_idle(self):
        if self._reconcile_question and not self._running and self._composer_supported():
            self._reconcile_question = False
            self.refresh()

    def _confirm_question(self):
        receipt = self._question_receipt
        if not receipt or receipt["session_id"] != self._session.get("session_id") or not self._composer_supported():
            return ""
        entry_id = confirmed_question_entry(self._conversation, receipt)
        if not entry_id:
            return ""
        first_confirmation = not receipt.get("confirmed")
        receipt["confirmed"] = True
        receipt["retained_until"] = min(receipt.get("retained_until", float("inf")),
            min(timestamp(row["retained_until"]) for row in self._conversation if row["entry_id"] in receipt["entry_ids"]))
        self._question_status = "accepted"
        return entry_id if first_confirmation else ""

    def _apply_retained_flow(self, result):
        read_failed = result.get("flow_read_failed") is True
        if (result.get("flow_expanded") or (read_failed != self._flow_read_failed
                and self._flow_window and result.get("flow_window")
                and self._flow_window[:2] == result["flow_window"][:2])):
            self.flowExpansionAboutToChange.emit()
        self._flow_read_failed = read_failed
        self._flow_confirmed_empty = result.get("flow_confirmed_empty") is True
        self._flow_started_at = result.get("flow_started_at", "")
        incoming_window = result.get("flow_window")
        keep_earlier_retry = incoming_window and incoming_window == self._flow_window and self._flow_retry_earlier
        self._incomplete_flow_limit = result.get("incomplete_flow_limit", 0)
        self._flow_retry_earlier = (self._incomplete_flow_limit == 50
                and bool(result.get("flow_retry_earlier", keep_earlier_retry)))
        self._retained_flow = self._without_withdrawn_entries(result.get("retained_flow", []))
        self._flow_window = incoming_window
        if not read_failed:
            self._flow_revision = result.get("flow_revision", "")
            self._flow_tail_bounds = result.get("flow_tail_bounds")
        record = self._unconfirmed_question
        if (record and record.get("reference_unavailable") and self._flow_window
                and self._flow_window[:2] == record["scope"]):
            self._clear_question_recovery()
            return
        if (record and self._flow_window and self._flow_window[:2] == record["scope"]
                and result.get("question_recovery_readback") == record["request_id"]):
            now = self._clock.now()
            request_id = record["request_id"]
            if _conversation_answer_observed(self._conversation, request_id, now):
                self._question_status = "accepted"
                self._clear_question_recovery()
            elif record["error"] == "uncertain" and _conversation_question_entry(self._conversation, request_id, now):
                self._record_question_delivery(record["scope"], request_id)
            elif not record.get("delivery_confirmed"):
                self._clear_question_recovery()

    def _read_conversation(self, binding, session_id, receipt, check, *, limit=20, recovery_id=""):
        check()
        response = self.transport.timeline(binding, session_id, **({"limit": limit} if limit != 20 else {}))
        page = history_page(response, session_id=session_id, now=self._clock.now())
        check()
        if len(page["entries"]) > limit or (limit > 20 and (
                page.get("window") != "tail" or page.get("coverage") != "bounded_saved_entry_window"
                or type(page.get("window_limit")) is not int or page["window_limit"] != limit
                or type(page.get("scan_complete")) is not bool or page.get("next_cursor") is not None)):
            raise SessionError("invalid")
        retained = presented_history(page)["entries"]
        rows = conversation_entries(page)
        # Withdrawal rows may identify the request on the wire, but presentation
        # strips that identifier and keeps the body unavailable.
        recovery_observed = recovery_id and _conversation_request_observed(page["entries"], recovery_id)
        started_at = text(page["session"].get("started_at"), 64)
        def projection(entries):
            bounded_tail = (page.get("window") == "tail"
                    and page.get("coverage") == "bounded_saved_entry_window"
                    and type(page.get("window_limit")) is int and page["window_limit"] == limit
                    and page.get("next_cursor") is None)
            scanned_low, scanned_high = page.get("scanned_order_min"), page.get("scanned_order_max")
            flow_bounds = ((scanned_low, scanned_high) if bounded_tail and type(scanned_low) is int
                           and type(scanned_high) is int and 1 <= scanned_low <= scanned_high
                           and all(scanned_low <= row["order"] <= scanned_high for row in retained) else None)
            return {"retained_flow": entries, "conversation": conversation_entries({"entries": entries}),
                    "flow_revision": page["revision"], "flow_tail_bounds": flow_bounds,
                    "flow_started_at": started_at if timestamp(started_at) is not None else "",
                    "flow_confirmed_empty": bounded_tail and not entries and page.get("scan_complete") is True,
                    "incomplete_flow_limit": limit if bounded_tail and page.get("scan_complete") is False else 0,
                    "question_recovery_readback": recovery_id if recovery_observed else ""}
        if (receipt.get("session_id") != session_id or len(receipt.get("entry_ids", [])) != 2
                or confirmed_question_entry(rows, receipt)):
            return projection(retained)
        if receipt.get("confirmed") and receipt.get("anchor_entry_id"):
            anchors = [receipt["anchor_entry_id"]]  # Revalidate the displayed answer window.
        elif receipt.get("anchor_attempted"):
            return projection(retained)
        else:
            anchors = receipt["entry_ids"]  # Receipt order conveys no canonical timeline order.
        receipt["anchor_attempted"] = True
        for entry_id in anchors:
            check()
            anchor = history_page(self.transport.timeline(binding, session_id, window="anchor",
                anchor_entry_id=entry_id), session_id=session_id, now=self._clock.now())
            check()
            lower, upper = anchor.get("scanned_order_min"), anchor.get("scanned_order_max")
            if (anchor.get("window") != "anchor" or anchor.get("anchor_entry_id") != entry_id
                    or anchor.get("coverage") != "bounded_saved_entry_window" or anchor.get("next_cursor") is not None
                    or type(anchor.get("window_limit")) is not int or anchor["window_limit"] != 20
                    or type(anchor.get("scan_complete")) is not bool or len(anchor["entries"]) > 20
                    or type(lower) is not int or type(upper) is not int or not 0 <= lower <= upper
                    or any(not lower <= row["order"] <= upper for row in anchor["entries"])):
                raise SessionError("invalid")
            # Never combine grants from different revision windows or clear unrelated loaded pages.
            if anchor["revision"] != page["revision"]:
                return projection(retained)
            anchored_rows = conversation_entries(anchor)
            if confirmed_question_entry(anchored_rows, receipt):
                receipt["anchor_entry_id"] = entry_id
                anchored = presented_history(anchor)["entries"]
                merged = {row["entry_id"]: row for row in retained}
                if any(row["entry_id"] in merged and merged[row["entry_id"]] != row for row in anchored):
                    raise SessionError("invalid")
                merged.update({row["entry_id"]: row for row in anchored})
                combined = sorted(merged.values(), key=lambda row: row["order"])
                if len({row["order"] for row in combined}) != len(combined):
                    raise SessionError("invalid")
                return projection(combined)
        return projection(retained)
