import json
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest


def main() -> None:
    qml = Path(sys.argv[1]).resolve()
    app = QGuiApplication([])
    messages = []
    qInstallMessageHandler(lambda _kind, _context, message: messages.append(message))
    engine = QQmlApplicationEngine()
    # The left side retains the original two-canvas arrangement as the visual oracle.
    engine.loadData(b'''import QtQuick
Window {
    id: root
    visible: true; width: 1440; height: 720; color: "#f900ff"
    property bool compact: true
    property bool sessionPage: false
    property bool live: true
    property string moodName: "energy"
    readonly property bool showsSession: sessionPage && live
    Item {
        width: 720; height: 720
        SessionMoodCanvas {
            anchors.fill: parent
            mood: root.moodName; activeSession: root.live
        }
        SessionMoodCanvas {
            anchors.fill: parent
            visible: !root.showsSession
            mood: "chill"; activeSession: false
        }
    }
    PageMoodBackdrop {
        x: 720; width: 720; height: 720
        lowMemoryProfile: root.compact; showsSession: root.showsSession
        sessionActive: root.live; sessionMood: root.moodName
    }
}''', QUrl.fromLocalFile(str(qml / "CompactPageBackdropProbe.qml")))
    assert engine.rootObjects(), messages
    window = engine.rootObjects()[0]
    assert isinstance(window, QQuickWindow)
    primary = window.findChild(QObject, "primaryPageMoodCanvas")
    assert primary is not None
    base = None
    for compact, session_page, live, mood, differs in (
        (True, False, True, "energy", False),
        (True, True, True, "energy", True),
        (True, True, True, "groove", True),
        (True, True, True, "chill", True),
        (True, True, True, "party", True),
        (True, True, False, "party", False),
        (True, False, True, "groove", False),
        (False, False, True, "energy", False),
        (False, True, True, "energy", True),
    ):
        window.setProperty("compact", compact)
        window.setProperty("sessionPage", session_page)
        window.setProperty("live", live)
        window.setProperty("moodName", mood)
        for _ in range(40):
            QTest.qWait(20)
            frame = window.grabWindow()
            if frame.isNull():
                continue
            before = frame.copy(0, 0, 720, 720)
            after = frame.copy(720, 0, 720, 720)
            if before != after or before.pixelColor(360, 360) == QColor("#f900ff"):
                continue
            if base is not None and (before != base) != differs:
                continue
            break
        else:
            raise AssertionError((compact, session_page, live, mood, messages))
        if base is None:
            base = before
        assert window.findChild(QObject, "primaryPageMoodCanvas") is primary
        default = window.findChild(QObject, "defaultPageMoodCanvas")
        assert (default is None) is compact
        assert primary.property("activeSession") is (session_page and live if compact else live)
        assert primary.property("mood") == (mood if not compact or session_page and live else "chill")
    window.close()
    app.processEvents()
    assert not messages, messages
    print(json.dumps({"pixel_identical_scenes": 9, "compact_canvas_count": 1, "wide_canvas_count": 2}))


if __name__ == "__main__":
    main()
