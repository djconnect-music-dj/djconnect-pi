"""Verify the settings editor saves compatible voice and available output choices."""

import sys
from pathlib import Path

from PySide6.QtCore import QMetaObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

QQuickStyle.setStyle("Basic")
app = QGuiApplication([])
engine = QQmlApplicationEngine()
width = int(sys.argv[1])
qml = Path(__file__).resolve().parents[2] / "src/djconnect_pi/qml"
engine.loadData(f"""import QtQuick
Window {{
    id: fixture
    visible: true
    width: {width}; height: 900
    property var patch
    property int reloads: 0
    property string serverEditToken: "snapshot"
    property bool writableVoice: true
    property bool speakerAvailable: false
    QtObject {{
        id: settingsBackend
        property int translationVersion: 0
        property bool sharedSettingsBusy: false
        property var sharedSettings: ({{
            available: true, selection_required: false, edit_token: fixture.serverEditToken,
            writable: fixture.writableVoice ? ["gender", "voice", "announcement_output"] : ["gender", "announcement_output"],
            available_announcement_outputs: fixture.speakerAvailable ? ["client_device", "ha_speaker"] : ["client_device"],
            values: {{gender: "male", announcement_output: "client_device",
                voice: {{kind: "provider_voice", provider_id: "p", voice_id: "m"}}}},
            options: {{gender: ["default", "male", "female"], announcement_output: ["client_device", "ha_speaker"], voice: [
                {{value: {{kind: "provider_default"}}, label: "Default"}},
                {{value: {{kind: "provider_voice", provider_id: "p", voice_id: "m"}}, label: "M", gender: "male"}}
            ]}}
        }})
        function t(key) {{ return key }}
        function pollSharedSettings() {{ fixture.reloads++ }}
        function saveSharedSettings(patch) {{ fixture.patch = patch }}
    }}
    SharedSettingsPanel {{
        objectName: "settingsEditor"
        backend: settingsBackend
        fields: fixture.width < 900 ? ["gender", "announcement_output"] : allFields
        anchors.fill: parent
    }}
}}
""".encode(), QUrl.fromLocalFile(str(qml / "SharedSettingsFixture.qml")))
window, = engine.rootObjects()
assert isinstance(window, QQuickWindow)
editor = window.findChild(QQuickItem, "settingsEditor")
apply = window.findChild(QQuickItem, "sharedApply")
assert editor is not None and apply is not None


def find_item(parent, name):
    if parent.objectName() == name:
        return parent
    for child in parent.childItems():
        if item := find_item(child, name):
            return item
    return None


def evaluate(script, target=editor):
    expression = QQmlExpression(QQmlEngine.contextForObject(target), target, script)
    value, _ = expression.evaluate()
    assert not expression.hasError(), expression.error().toString()
    return value


QTest.qWait(50)
reload = find_item(editor, "sharedReload")
background = reload.property("background")
assert background.property("radius") == reload.height() / 2 and reload.height() > 0
before_reload = window.property("reloads")
assert QMetaObject.invokeMethod(reload, "click")
assert window.property("reloads") == before_reload + 1

gender = find_item(editor, "shared_choice_gender")
assert gender is not None and evaluate('selectedIndex("voice")') == 1
evaluate("activated(2)", gender)
assert evaluate('selectedIndex("voice")') == 0
evaluate("activated(1)", gender)
assert evaluate('selectedIndex("voice")') == 1
assert QMetaObject.invokeMethod(apply, "click")
assert window.property("patch").toVariant() == {"gender": "male", "_edit_token": "snapshot"}

evaluate("activated(2)", gender)
assert QMetaObject.invokeMethod(apply, "click")
assert window.property("patch").toVariant() == {
    "gender": "female", "voice": {"kind": "provider_default"}, "_edit_token": "snapshot",
}
window.setProperty("writableVoice", False)
assert not evaluate('canChoose("gender", {value: "female"})')
assert evaluate('canChoose("gender", {value: "male"})')

evaluate("loadConfirmed()")
output = find_item(editor, "shared_choice_announcement_output")
assert output is not None
evaluate("activated(1)", output)
assert not apply.isEnabled()
window.setProperty("speakerAvailable", True)
evaluate("activated(1)", output)
assert apply.isEnabled()
window.setProperty("speakerAvailable", False)
assert not apply.isEnabled()
window.setProperty("speakerAvailable", True)
assert QMetaObject.invokeMethod(apply, "click")
assert window.property("patch").toVariant() == {"announcement_output": "ha_speaker", "_edit_token": "snapshot"}

# Keep the stale choice visible, but require a new read before it can be applied.
evaluate("loadConfirmed()")
evaluate("activated(1)", output)
assert apply.isEnabled()
window.setProperty("serverEditToken", "new-snapshot")
QTest.qWait(120)
assert evaluate("draft.announcement_output") == "ha_speaker"
assert not apply.isEnabled()
assert QMetaObject.invokeMethod(reload, "click")
window.setProperty("serverEditToken", "refreshed")
evaluate("activated(1)", output)
assert apply.isEnabled()
assert QMetaObject.invokeMethod(apply, "click")
assert window.property("patch").toVariant() == {"announcement_output": "ha_speaker", "_edit_token": "refreshed"}
