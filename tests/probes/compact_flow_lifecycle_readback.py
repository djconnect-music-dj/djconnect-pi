"""Use native Flow/Horizon tabs and count destruction of the actual Flow delegates."""
import sys
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi import session_controller
from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config
from djconnect_pi.session_transport import SessionBinding

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
compact = width < 900
folder = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid", language="nl",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    release_profile="pi-zero-2w-arm64" if compact else "pi5-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
owner = backend.djSession
owner._bootstrap_binding = SessionBinding.capture(backend.cfg)
owner._bootstrap_owner = "owner"
owner._bootstrap_private = True
owner._loaded = True
owner._session = {"session_id": "test-flow", "runtime_state": "active"}
owner._caps = {"capabilities": {"session_forecast": True}, "contract_versions": {"session_forecast": 1}}
owner._retained_flow = [
    {"session_id": "test-flow", "entry_id": f"entry-{i}", "turn_id": f"turn-{i}",
     "kind": "conversation_dj", "role": "assistant", "input_type": "text",
     "occurred_at": f"2026-01-02T10:{i:02}:00Z", "retained_until": "2099-01-01T00:00:00Z",
     "text": f"Reply {i}: " + "A fixture reply that occupies several lines. " * 9}
    for i in range(24)
]

for i in (0, 1):
    owner._retained_flow[i].update(
        kind="dj_moment", moment_type="live_impression", archive_basis="public_live_impression_v1",
        live_impression_display={"lead": f"Collapsed teaser {i}"},
    )

engine = QQmlEngine()
window = QQuickWindow()
window.resize(width, 720)
component = QQmlComponent(engine, QUrl.fromLocalFile(str(folder / "SessionScreen.qml")))
assert not component.isError(), [error.toString() for error in component.errors()]
screen = component.createWithInitialProperties({"backend": backend, "width": width, "height": 720})
assert screen is not None, [error.toString() for error in component.errors()]
screen.setParentItem(window.contentItem())
window.show()


def evaluate(script):
    expression = QQmlExpression(engine.rootContext(), screen, script)
    value, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value


def click(name):
    control = screen.findChild(QObject, name)
    assert control is not None and control.isVisible() and control.isEnabled()
    center = QPointF(control.width() / 2, control.height() / 2)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     control.mapToScene(center).toPoint())


try:
    QTest.qWait(250)
    scroll = screen.findChild(QObject, "sessionHistoryScroll")
    flick = scroll.property("contentItem")
    rows = screen.findChild(QObject, "sessionConversationRows")
    count = rows.property("count")
    assert count == len(owner.flowRows) == 24
    if compact:
        for i in (0, 1):
            card = evaluate(f"findFlowCard('entry_id', 'entry-{i}', row => true)")
            button = card.findChild(QObject, "sessionRetainedImpressionExpand")
            assert button is not None and button.isVisible() and button.isEnabled()
            button.clicked.emit()
            assert card.property("impressionExpanded") is True
    flick.setProperty("contentY", flick.property("originY") + 1200)
    QTest.qWait(120)
    evaluate("rememberFlow(); true")
    anchor_id = evaluate("flowReturn.id")
    assert anchor_id.startswith("entry-"), anchor_id
    before_y = flick.property("contentY")
    removed = []
    removed_delegates = []
    def on_removed(index, delegate):
        removed.append(index)
        removed_delegates.append(delegate)
    rows.itemRemoved.connect(on_removed)
    click("sessionForecastMode")
    QTest.qWait(200)
    assert screen.property("showForecast") is True
    notice = screen.findChild(QObject, "sessionForecastNotice")
    assert notice is not None and notice.isVisible()
    assert notice.property("text") == "Muziek en bijdragen kunnen veranderen."
    assert len(removed) == (count if compact else 0), removed
    assert rows.property("count") == (0 if compact else count)
    assert all(not isValid(delegate) for delegate in removed_delegates)
    assert evaluate("projectedFlow.length") == (0 if compact else count), "hidden compact Horizon retained projected payload"
    assert evaluate("displayedFlow.length") == (0 if compact else count)
    assert len(owner.flowRows) == count
    assert evaluate("flowBeforeForecast.anchor.id") == anchor_id

    if compact:
        # Same identity with a new narrative must not inherit the expanded preference.
        owner._retained_flow = [dict(row, text=row["text"] + " New revision.") if row["entry_id"] == "entry-1"
                                else row for row in owner._retained_flow]
        with patch.object(session_controller, "flow_contributions", wraps=session_controller.flow_contributions) as project:
            owner._notify_flow_rows()
            owner.changed.emit()
            QTest.qWait(20)
            assert project.call_count == 0, "hidden Horizon marshalled changed retained Flow rows"
        print(f"{width}: {count} hidden projection rows gone.")

    # Disturb the hidden Flickable to prove restoration is not a no-op.
    flick.setProperty("contentY", flick.property("originY"))
    click("sessionFlowMode")
    QTest.qWait(500)
    assert screen.property("showForecast") is False
    assert rows.property("count") == count
    if compact:
        assert evaluate("findFlowCard('entry_id', 'entry-0', row => true).impressionExpanded") is True
        assert evaluate("findFlowCard('entry_id', 'entry-1', row => true).impressionExpanded") is False
        assert evaluate("flowImpressionsBeforeForecast === null") is True
    assert abs(flick.property("contentY") - before_y) <= 1, (flick.property("contentY"), before_y)
    evaluate("rememberFlow(); true")
    assert evaluate("flowReturn.id") == anchor_id
    print(f"{width}: {count} initial/restored delegates, {len(removed)} removed, "
          f"same anchor and offset {flick.property('contentY'):.1f}")
    if compact:
        click("sessionForecastMode")
        QTest.qWait(120)
        assert screen.property("showForecast") is True
        owner._owner_epoch += 1
        owner.changed.emit()
        QTest.qWait(200)
        assert screen.property("showForecast") is False
        assert evaluate("flowImpressionsBeforeForecast === null") is True
        assert evaluate("findFlowCard('entry_id', 'entry-0', row => true).impressionExpanded") is False
        print("Unchanged entry restored its preference, changed narrative and switched owner epoch did not.")
    # The real route keeps the Session shell, but hides its parent. Isolate that
    # lifetime from the normal visibility-driven polling in this offline fixture.
    screen.setProperty("pollingAllowed", False)
    screen.setProperty("forecastMode", True)
    loader = screen.findChild(QObject, "sessionForecastContentLoader")
    QTest.qWait(20)
    assert loader is not None and loader.property("item") is not None
    original_rows = owner.flowRows
    submissions = [pool.submit.call_count for pool in
                   (backend._session_executor, backend._question_executor)]
    subtree_objects = 1 + len(loader.property("item").findChildren(QObject))
    reload_times = []
    for _ in range(20):
        forecast_content = loader.property("item")
        assert forecast_content is not None
        screen.setVisible(False)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not loader.property("active") and loader.property("item") is None
        assert not isValid(forecast_content)
        assert rows.property("count") == 0
        assert owner.flowRows == original_rows and owner.active_session_id() == "test-flow"
        started = perf_counter()
        screen.setVisible(True)
        assert loader.property("active") and loader.property("item") is not None
        reload_times.append((perf_counter() - started) * 1000)
    assert submissions == [pool.submit.call_count for pool in
                           (backend._session_executor, backend._question_executor)]
    print(f"{width}: 20 detached Horizon trees destroyed ({subtree_objects} QObjects each in the fixture); "
          f"Session state retained, no extra reads, median synchronous rebuild {median(reload_times):.1f} ms.")
finally:
    window.close()
    delete(screen)
    backend.shutdown()
