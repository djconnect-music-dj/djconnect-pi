"""Native compact Information route lifecycle, without network or link opens."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from shiboken6 import delete, isValid

from djconnect_pi.app import DJConnectBackend
from djconnect_pi.config import Config, save_config

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
width, config_path = int(sys.argv[1]), Path(sys.argv[2])
save_config(config_path, Config(
    paired=True, device_token="fixture", ha_url="https://fixture.invalid",
    device_id="djconnect-raspberry-pi-ABCDEF123456", active_profile_id="owner",
    explicit_profile_id="owner", active_profile_type="personal", active_profile_privacy_mode="private",
    session_refresh_seconds=60, release_profile="pi-zero-2w-arm64" if width < 900 else "pi5-arm64",
))
with patch.object(QTimer, "singleShot"):
    backend = DJConnectBackend(config_path)
for timer in backend.findChildren(QTimer):
    timer.stop()
for pool in (backend._executor, backend._session_executor, backend._question_executor):
    pool.submit = Mock()
backend._set_backend_available(True)
engine = QQmlApplicationEngine()
engine.rootContext().setContextProperty("djconnect", backend)
engine.rootContext().setContextProperty("startWindowed", True)
engine.load(str(Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml/Main.qml"))
window, = engine.rootObjects()
window.resize(width, 720 if width == 720 else 1920)
window.setProperty("activeScreen", "session")
window.setProperty("splashVisible", False)
window.setX(0)
window.setY(0)
window.requestActivate()


def find(parent, check):
    if check(parent):
        return parent
    return next((found for child in parent.childItems() if (found := find(child, check))), None)


def named(name):
    return find(window.contentItem(), lambda item: item.isVisible() and item.objectName() == name)


def click(item):
    assert item is not None, "control absent"
    center = QPointF(item.width() / 2, item.height() / 2)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     item.mapToScene(center).toPoint())


def open_from_more(name):
    button = named(name)
    scroll = named("moreMenuScroll")
    assert button is not None and scroll is not None, (name, window.property("activeScreen"))
    flick = scroll.property("contentItem")
    position = button.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y()
    safe_top = scroll.property("topOverlay")
    low = flick.property("originY") - flick.property("topMargin")
    high = max(low, flick.property("originY") + flick.property("contentHeight")
               + flick.property("bottomMargin") - flick.height())
    flick.setProperty("contentY", max(low, min(position - safe_top - 20, high)))
    QTest.qWait(70)
    click(button)


def evaluate(object_, script):
    expression = QQmlExpression(QQmlEngine.contextForObject(object_), object_, script)
    result, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return result



def close_reading(page):
    click(named("informationBack"))
    QTest.qWait(90)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert window.property("activeScreen") == "more"
    assert isValid(page) == (width >= 900)


try:
    QTest.qWait(440)
    layer = evaluate(window, "informationLayer")
    assert layer is not None and not layer.property("visible")
    closed_count = 1 + len(layer.findChildren(QObject))
    assert (closed_count < 20) if width < 900 else closed_count > 900
    assert (window.findChild(QObject, "informationPage") is None) == (width < 900)

    if width < 900:
        click(named("appTab-more"))
    else:
        window.setProperty("activeScreen", "more")
    QTest.qWait(100)
    assert window.property("activeScreen") == "more"
    open_from_more("openLegal")
    QTest.qWait(120)
    legal = named("informationPage")
    assert legal is not None and not legal.property("privacy") and not legal.property("feedback")
    assert legal.width() == window.width()
    assert legal.height() == window.height()
    reading_scroll = named("informationScroll")
    navigation = named("bottomNavigationOverlay")
    assert reading_scroll.mapToScene(QPointF(0, reading_scroll.height())).y() >= navigation.mapToScene(QPointF(0, navigation.height())).y()
    assert reading_scroll.property("bottomOverlay") >= navigation.height()
    assert named("legalOssNotice") is not None
    opened_count = 1 + len(layer.findChildren(QObject))
    assert opened_count > 900
    reader = named("informationScroll").property("contentItem")
    assert reader.property("atYBeginning")
    disclosure = named("legalFontLicenseDisclosure")
    y = disclosure.mapToItem(reader.property("contentItem"), QPointF(0, 0)).y()
    low = reader.property("originY") - reader.property("topMargin")
    high = max(low, reader.property("originY") + reader.property("contentHeight")
               + reader.property("bottomMargin") - reader.height())
    reader.setProperty("contentY", max(low, min(y - reading_scroll.property("topOverlay") - 20, high)))
    QTest.qWait(80)
    click(disclosure)
    QTest.qWait(100)
    assert disclosure.property("checked") and named("legalFontLicenseText").property("text")
    close_reading(legal)
    if width < 900:
        assert 1 + len(layer.findChildren(QObject)) == closed_count

    open_from_more("openPrivacy")
    QTest.qWait(120)
    privacy = named("informationPage")
    assert privacy is not None and privacy.property("privacy") and not privacy.property("feedback")
    assert named("privacyOpenStatement") is not None
    assert named("legalFontLicenseDisclosure") is None
    assert named("informationScroll").property("contentItem").property("atYBeginning")
    close_reading(privacy)

    open_from_more("openFeedback")
    QTest.qWait(150)
    feedback = named("informationPage")
    prompt = window.findChild(QObject, "feedbackPrompt")
    assert feedback is not None and feedback.property("feedback")
    assert prompt is not None and prompt.property("opened") and prompt.property("activeFocus")
    assert named("feedbackOpenIssue") is not None
    click(named("feedbackNotNow"))
    QTest.qWait(200)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert window.property("activeScreen") == "more"
    assert isValid(feedback) == (width >= 900)
    assert not isValid(prompt) if width < 900 else not prompt.property("opened")
    assert window.isActive()

    open_from_more("openLegal")
    QTest.qWait(100)
    restored = named("informationPage")
    assert restored is not None and not restored.property("privacy") and not restored.property("feedback")
    assert not named("legalFontLicenseDisclosure").property("checked")
    assert named("informationScroll").property("contentItem").property("atYBeginning")
    print(f"{width}: Information layer {closed_count} QObjects closed / {opened_count} open; "
          "native legal reading, private link visibility, modal feedback focus and dismissal preserved.")
finally:
    delete(window)
    delete(engine)
    backend.shutdown()
