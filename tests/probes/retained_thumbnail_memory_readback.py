"""Native retained artwork size and page-switch lifecycle probe, no network."""

import base64
import json
import sys
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QCoreApplication,
    QEvent,
    QIODevice,
    QPointF,
    Qt,
    QUrl,
)
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
rgba = QImage(1920, 1080, QImage.Format.Format_RGBA8888)
rgba.fill(0xff5442ae)
raw = QByteArray()
b = QBuffer(raw)
b.open(QIODevice.OpenModeFlag.WriteOnly)
assert rgba.save(b, "PNG")
b.close()
del rgba
data = "data:image/png;base64," + base64.b64encode(bytes(raw)).decode()
expected_url = "https://open.spotify.com/track/1Zaz9WHCqUBDV7L8dUBmUy"

def probe(source, width, role, image_name):
    engine = QQmlEngine()
    window = QQuickWindow()
    window.resize(width, 720)
    window.show()
    component = QQmlComponent(engine)
    component.setData(source, QUrl.fromLocalFile(str(folder / "RetainedMemoryFixture.qml")))
    assert component.isReady(), [x.toString() for x in component.errors()]
    edition = {
        "kind": "dj_moment" if role == "cover" else "conversation_dj" if role == "captured_reply_subject" else "playback_observed",
        "role": "system", "session_id": "session", "entry_id": "test",
        "title": "Redundant artist/category", "text": "Exact contribution body",
        "requires_spotify_attribution": role in {"cover", "playback_thumbnail"},
        "spotify_source_url": expected_url,
        "historical_playback": {"title": "Test", "artist": "Fixture artist", "album": "Fixture album"}
        if role == "playback_thumbnail" else {},
    }
    card = component.createWithInitialProperties({
        "entry": edition, "translate": engine.evaluate("(function(k) { return k; })"),
        "compactPhoto": width == 720, "dateText": "9 dec. 2026", "selectionAvailable": True, "explorationAvailable": True,
        "entryArtwork": {"role":role, "source":data, "source_url":expected_url, "width":1920, "height":1080, "alt":"Test cover"},
    })
    assert card is not None, [x.toString() for x in component.errors()]
    page = QQuickItem(window.contentItem())
    card.setParentItem(page)
    card.setWidth(width)
    image = card.findChild(QQuickItem, image_name)
    assert image is not None
    ready = QQmlExpression(engine.rootContext(), image, "Number(status) === 1")
    frame_name = {
        "cover": "sessionRetainedContributionArtworkFrame",
        "playback_thumbnail": "sessionRetainedPlaybackCoverFrame",
    }.get(role)
    frame = card.findChild(QQuickItem, frame_name) if frame_name else None
    if frame_name:
        assert frame is not None, frame_name
    # Image.Ready is delivered before the RowLayout's queued polish on some Qt
    # platforms. Wait for the real frame to participate in the completed layout.
    for _ in range(100):
        QTest.qWait(20)
        if ready.evaluate()[0] and (frame is None or (
            frame.isVisible() and frame.width() > 0 and frame.height() > 0
            and image.width() > 0 and image.height() > 0
        )):
            break
    assert ready.evaluate()[0], ready.error().toString()
    size = image.property("sourceSize")
    result = {"width": width, "role": role, "source_size": [size.width(), size.height()],
              "implicit":[image.implicitWidth(),image.implicitHeight()]}
    assert max(result["implicit"]) <= 129, result
    assert abs(image.implicitWidth() / image.implicitHeight() - 1920 / 1080) < 0.05, result
    if role in {"cover", "playback_thumbnail"}:
        expected_label = "session_history_playback" if role == "playback_thumbnail" else "session_dj_contribution"
        active = [item for item in card.findChildren(QQuickItem, "sessionContributionTitle") if item.isVisible()]
        heading, = active
        assert heading.property("text") == expected_label and heading.property("font").pixelSize() == 18
        assert heading.parentItem().property("iconName") == ("music" if role == "playback_thumbnail" else "sparkles")
        assert frame.isVisible() and frame.width() >= 32 and frame.height() >= 32
        inset = image.mapToItem(frame, QPointF())
        actual = (inset.x(), inset.y(), frame.width() - inset.x() - image.width(),
                  frame.height() - inset.y() - image.height())
        assert all(abs(value - 8) < 0.1 for value in actual), (width, role, actual)
        assert image.mapToItem(card, QPointF()).x() < heading.mapToItem(card, QPointF()).x()
        date = card.findChild(QQuickItem, "sessionHistoryEntryDate")
        footer = card.findChild(QQuickItem, "sessionContributionAttribution")
        logo = footer.property("spotifyFocusTarget")
        assert logo.isVisible() and footer.property("spotifyURL") == expected_url
        assert date.mapToItem(card, QPointF()).y() < logo.mapToItem(card, QPointF()).y()
        if role == "playback_thumbnail":
            assert card.findChild(QQuickItem, "sessionRetainedTellMore") is None
            reply, = [f for f in card.findChildren(QQuickItem, "sessionRetainedAskAbout") if f.isVisible()]
            track = card.findChild(QQuickItem, "sessionRetainedTrackTitle")
            assert reply.mapToItem(card, QPointF()).x() > track.mapToItem(card, QPointF()).x()
            assert card.findChild(QQuickItem, "sessionRetainedTrackArtist").property("text") == "Fixture artist"
            assert card.findChild(QQuickItem, "sessionRetainedTrackAlbum").property("text") == "Fixture album"
            asks = []
            card.tellMore.connect(lambda sid, eid: asks.append((sid, eid)))
            track.forceActiveFocus()
            QTest.keyClick(window, Qt.Key.Key_Return)
            assert asks == [("session", "test")]
            page.forceActiveFocus()
        else:
            assert card.findChild(QQuickItem, "sessionRetainedBody").property("text") == edition["text"]
            card.setProperty("entryArtwork", {})
            card.setProperty("entry", {**edition, "requires_spotify_attribution": False, "spotify_source_url": ""})
            QTest.qWait(40)
            assert not isValid(footer) and not isValid(logo) and image.property("source").isEmpty()
            fallback = card.findChild(QQuickItem, "sessionRetainedContributionAvatar")
            assert fallback and fallback.isVisible() and fallback.width() <= 44
            card.setProperty("entryArtwork", {"role": role, "source": data, "source_url": expected_url,
                                              "width": 1920, "height": 1080, "alt": "Test cover"})
            card.setProperty("entry", edition)
            QTest.qWait(100)
    page.setVisible(False)
    QTest.qWait(20)
    assert image.property("source").isEmpty(), "hidden page must release the decoded image"
    page.setVisible(True)
    for _ in range(25):
        if ready.evaluate()[0]:
            break
        QTest.qWait(20)
    assert ready.evaluate()[0], "still-admitted image must return on navigation back"
    edition["state"]="source_withdrawn"
    card.setProperty("entry",edition)
    QTest.qWait(20)
    assert image.property("source").isEmpty(), "withdrawal must remove source"
    print(json.dumps(result), flush=True)
    window.hide()
    delete(ready)
    delete(component)
    delete(card)
    delete(window)
    delete(engine)

def probe_optional_roles(source, width):
    engine = QQmlEngine()
    window = QQuickWindow()
    window.resize(width, 720)
    window.show()
    component = QQmlComponent(engine)
    component.setData(source, QUrl.fromLocalFile(str(folder / "RetainedMemoryFixture.qml")))
    assert component.isReady(), [x.toString() for x in component.errors()]
    base = {"entry_id": "same-entry", "session_id": "same-session", "kind": "conversation_dj",
            "role": "assistant", "text": "A retained reply with the same exact body."}
    card = component.createWithInitialProperties({
        "entry": base, "translate": engine.evaluate("(function(k) { return k; })"),
        "savedPhotoAvailable": True, "dateText": "9 dec. 2026",
    })
    assert card is not None, [x.toString() for x in component.errors()]
    card.setParentItem(window.contentItem())
    card.setWidth(width)
    names = ("sessionConfirmationAvatar", "musicOriginDetails", "sessionSavedImpressionPhotoAction")
    cover_frames = ("sessionRetainedContributionArtworkFrame", "sessionRetainedPlaybackCoverFrame")
    try:
        QTest.qWait(50)
        queue_name = "sessionRetainedQueueAttribution"
        assert card.findChild(QQuickItem, queue_name) is None
        card.setProperty("playbackQueueSourceUrl", expected_url)
        assert card.findChild(QQuickItem, queue_name) is None
        card.setProperty("playbackChoices", [{"id": "test", "title": "Play fixture"}])
        QTest.qWait(50)
        queue = card.findChild(QQuickItem, queue_name)
        assert queue and queue.isVisible() and queue.property("ready")
        assert queue.property("spotifyURL") == expected_url
        choice = QQmlExpression(engine.rootContext(), card, "firstPlaybackChoice()")
        assert choice.evaluate()[0].isVisible()
        card.setProperty("entry", {**base, "state": "source_withdrawn"})
        QTest.qWait(30)
        assert not isValid(queue) and not choice.evaluate()[0]
        card.setProperty("entry", base)
        QTest.qWait(30)
        queue = card.findChild(QQuickItem, queue_name)
        assert queue and queue.isVisible() and choice.evaluate()[0].isVisible()
        card.setProperty("playbackQueueSourceUrl", "")
        QTest.qWait(30)
        assert not isValid(queue) and choice.evaluate()[0].isVisible()
        card.setProperty("playbackChoices", [])
        assert not choice.evaluate()[0]
        delete(choice)
        fields = ("sessionRetainedTrackTitle", "sessionRetainedTrackArtist", "sessionRetainedTrackAlbum")
        reply = ("sessionRetainedReplyArtwork", "sessionRetainedReplyArtworkAttribution")
        assert all(card.findChild(QQuickItem, name) is None for name in cover_frames + fields + reply)
        card.setProperty("entryArtwork", {"role": "captured_reply_subject"})
        QTest.qWait(20)
        reply_items = [card.findChild(QQuickItem, name) for name in reply]
        assert all(item is not None and not item.isVisible() for item in reply_items)
        card.setProperty("entryArtwork", {})
        QTest.qWait(20)
        assert all(not isValid(item) for item in reply_items)
        for kind, expected in zip(("dj_moment", "playback_observed"), cover_frames):
            card.setProperty("entry", {**base, "kind": kind})
            QTest.qWait(20)
            frame = card.findChild(QQuickItem, expected)
            assert frame is not None and not frame.isVisible()
            assert [name for name in cover_frames if card.findChild(QQuickItem, name)] == [expected]
            editors = [card.findChild(QQuickItem, name) for name in fields]
            assert all((editor is not None) == (kind == "playback_observed") for editor in editors)
        card.setProperty("entry", base)
        QTest.qWait(20)
        assert all(card.findChild(QQuickItem, name) is None for name in cover_frames)
        assert all(not isValid(editor) for editor in editors)
        assert card.findChild(QQuickItem, "sessionHistoryEntryDate").isVisible()
        ordinary_body = card.findChild(QQuickItem, "sessionRetainedBody")
        assert ordinary_body.isVisible() and ordinary_body.property("text") == base["text"]
        ordinary_height = card.implicitHeight()
        footer_name = "sessionContributionAttribution"
        assert card.findChild(QQuickItem, footer_name) is None
        sources = [{"provider": "Wikipedia", "license": "CC-BY-SA-4.0", "links": ["https://example.invalid/a"]}]
        card.setProperty("entry", {**base, "display_sources": sources})
        QTest.qWait(50)
        footer = card.findChild(QQuickItem, footer_name)
        assert footer and footer.height() > 0 and card.implicitHeight() > ordinary_height
        def has_link(item):
            return item.isVisible() and (item.objectName() == "sessionAttributionSourceLink"
                                         or any(has_link(child) for child in item.childItems()))
        assert has_link(footer)
        card.setProperty("entry", {**base, "requires_spotify_attribution": True, "spotify_source_url": ""})
        QTest.qWait(30)
        assert not card.property("attributionReady") and not ordinary_body.isVisible()
        card.setProperty("entry", {**base, "requires_spotify_attribution": True, "spotify_source_url": expected_url})
        QTest.qWait(50)
        assert card.property("attributionReady") and footer.property("spotifyFocusTarget").isVisible()
        card.setProperty("entry", base)
        QTest.qWait(50)
        assert not isValid(footer)
        assert ordinary_body.isVisible()
        assert card.implicitHeight() == ordinary_height, (card.implicitHeight(), ordinary_height)
        voice_name = "sessionRetainedVoiceOrigin"
        title_name = "sessionContributionTitle"
        assert not card.findChild(QQuickItem, voice_name) and not card.findChild(QQuickItem, title_name)
        for kind in ("conversation_dj", "conversation_user"):
            card.setProperty("entry", {**base, "kind": kind, "input_type": "voice"})
            QTest.qWait(30)
            voice = card.findChild(QQuickItem, voice_name)
            assert voice and voice.isVisible() and card.implicitHeight() > ordinary_height
            card.setProperty("entry", {**base, "kind": kind, "input_type": "voice", "state": "source_withdrawn"})
            QTest.qWait(30)
            assert not isValid(voice)
        card.setProperty("entry", {**base, "kind": "dj_moment", "music_announcement_display": True})
        QTest.qWait(30)
        title = card.findChild(QQuickItem, title_name)
        assert title and title.isVisible() and title.property("text") == "session_music_announcement"
        assert title.parentItem().property("iconName") == "megaphone"
        card.setProperty("entry", base)
        QTest.qWait(30)
        assert not isValid(title) and card.implicitHeight() == ordinary_height
        draft_name = "sessionRetainedConversationUseAsDraft"
        feedback_name = "sessionReplyFeedback"
        assert not card.findChild(QQuickItem, draft_name) and not card.findChild(QQuickItem, feedback_name)
        card.setProperty("flowDeletionScope", "fixture")
        card.setProperty("draftAvailable", True)
        card.setProperty("draftEnabled", True)
        card.setProperty("feedbackAvailable", True)
        card.setProperty("entry", {**base, "turn_id": "turn", "input_type": "text"})
        QTest.qWait(50)
        draft = card.findChild(QQuickItem, draft_name)
        feedback = card.findChild(QQuickItem, feedback_name)
        calls = []
        card.draftRequested.connect(lambda *args: calls.append(("draft", *args)))
        card.feedbackRequested.connect(lambda *args: calls.append(("feedback", *args)))
        for button in (draft, feedback):
            assert button and button.isVisible() and button.width() >= 44 and button.height() >= 44
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, button.mapToScene(button.boundingRect().center()).toPoint())
        menu = card.findChild(QQuickItem, "sessionDeleteRetainedEntry")
        menu.contextActionRequested.emit("draft")
        menu.contextActionRequested.emit("feedback")
        pair = [("draft", "same-session", "same-entry", "turn", base["text"]),
                ("feedback", "same-session", "same-entry")]
        assert calls == pair * 2, calls
        card.setProperty("draftEnabled", False)
        menu.contextActionRequested.emit("draft")
        card.setProperty("entry", {**base, "state": "source_withdrawn"})
        QTest.qWait(50)
        menu.contextActionRequested.emit("feedback")
        assert calls == pair * 2 and not isValid(draft) and not isValid(feedback)
        card.setProperty("draftAvailable", False)
        card.setProperty("feedbackAvailable", False)
        card.setProperty("flowDeletionScope", "")
        card.setProperty("entry", base)
        artwork_name = "sessionRetainedEntryArtworkLoad"
        discover_name = "sessionRetainedMusicOriginDiscover"
        assert not card.findChild(QQuickItem, artwork_name) and not card.findChild(QQuickItem, discover_name)
        card.setProperty("selectionAvailable", True)
        card.setProperty("musicOriginDiscoveryAvailable", True)
        card.setProperty("entry", {**base, "music_origin_display": {"can_discover_original": True}})
        card.setProperty("entryArtwork", {"can_prepare": True})
        QTest.qWait(50)
        requests = []
        card.discoverOriginal.connect(lambda sid, eid: requests.append(("discover", sid, eid)))
        card.entryArtworkRequested.connect(lambda sid, eid: requests.append(("artwork", sid, eid)))
        for action_name in (discover_name, artwork_name):
            button = card.findChild(QQuickItem, action_name)
            assert button and button.isVisible() and button.width() >= 44 and button.height() >= 44
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, button.mapToScene(button.boundingRect().center()).toPoint())
        assert requests == [(kind, "same-session", "same-entry") for kind in ("discover", "artwork")]
        admitted_entry = {**base, "music_origin_display": {"can_discover_original": True}}
        for action_name, kind in ((artwork_name, "artwork"), (discover_name, "discover")):
            card.setProperty("entry", admitted_entry)
            QTest.qWait(50)
            button = card.findChild(QQuickItem, action_name)
            point = button.mapToScene(button.boundingRect().center()).toPoint()
            request_count = len(requests)
            QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
            assert button.property("pressed")
            card.setProperty("entry", {**admitted_entry, "entry_id": "replacement-entry"})
            QTest.qWait(50)
            QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
            assert len(requests) == request_count
            button = card.findChild(QQuickItem, action_name)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, button.mapToScene(button.boundingRect().center()).toPoint())
            assert requests[request_count:] == [(kind, "same-session", "replacement-entry")]
        card.setProperty("entry", base)
        card.setProperty("entryArtwork", {})
        card.setProperty("selectionAvailable", False)
        QTest.qWait(50)
        assert not card.findChild(QQuickItem, artwork_name) and not card.findChild(QQuickItem, discover_name)
        assert card.implicitHeight() == ordinary_height
        assert all(card.findChild(QQuickItem, name) is None for name in names)
        card.setProperty("entry", {**base, "kind": "dj_moment",
                                    "archive_basis": "runtime_accepted_settings_v1", "mood": "energy"})
        QTest.qWait(50)
        avatar = card.findChild(QQuickItem, names[0])
        assert avatar.isVisible() and avatar.width() == avatar.height() == 52
        assert avatar.property("mood") == "energy"
        assert card.findChild(QQuickItem, "sessionRetainedBody") is ordinary_body

        content = {**base, "kind": "dj_moment", "archive_basis": "public_live_impression_v1",
                   "live_impression_display": {"lead": "An existing event teaser."},
                   "live_impression_photo_ids": ["one-photo"],
                   "music_origin_display": {"relation_key": "music_origin_relation", "subject_title": "Fixture"}}
        card.setProperty("entry", content)
        QTest.qWait(50)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(avatar)
        music_origin, photo = [card.findChild(QQuickItem, name) for name in names[1:]]
        assert music_origin.isVisible() and photo.isVisible() and photo.isEnabled()
        assert photo.property("text") == "live_impression_view_photo"
        assert ordinary_body.property("text") == content["live_impression_display"]["lead"]
        assert card.findChild(QQuickItem, "liveImpressionEventLine") is not None
        expand = card.findChild(QQuickItem, "sessionRetainedImpressionExpand")
        assert expand.isVisible()
        expand.clicked.emit()
        assert ordinary_body.property("text") == base["text"]

        card.setProperty("entry", {**content, "state": "source_withdrawn"})
        QTest.qWait(50)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(expand)
        assert not ordinary_body.isVisible() and not ordinary_body.property("text")
        assert card.findChild(QQuickItem, "liveImpressionEventLine") is None
        assert not isValid(music_origin) and not isValid(photo)
        card.setProperty("entry", base)
        QTest.qWait(50)
        assert card.implicitHeight() == ordinary_height
        assert all(card.findChild(QQuickItem, name) is None for name in names)
        print(f"{width}: optional role transitions preserve body, reflow geometry and discard withdrawn controls.")
    finally:
        window.hide()
        delete(component)
        delete(card)
        delete(window)
        delete(engine)


width = int(sys.argv[1])
source = (folder / "SessionRetainedEntry.qml").read_bytes()
for role, name in (
    ("playback_thumbnail", "sessionRetainedPlaybackCover"),
    ("cover", "sessionRetainedContributionArtwork"),
    ("captured_reply_subject", "sessionRetainedReplyArtwork"),
):
    probe(source, width, role, name)

probe_optional_roles(source, width)
