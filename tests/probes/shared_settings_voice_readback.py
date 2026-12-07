"""Verify the settings editor saves a compatible gender and voice together."""

import sys
from pathlib import Path

from PySide6.QtCore import QMetaObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle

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
    property bool writableVoice: true
    QtObject {{
        id: settingsBackend
        property int translationVersion: 0
        property bool sharedSettingsBusy: false
        property var sharedSettings: ({{
            available: true, selection_required: false, edit_token: "snapshot",
            writable: fixture.writableVoice ? ["gender", "voice"] : ["gender"],
            values: {{gender: "male", voice: {{kind: "provider_voice", provider_id: "p", voice_id: "m"}}}},
            options: {{gender: ["default", "male", "female"], voice: [
                {{value: {{kind: "provider_default"}}, label: "Default"}},
                {{value: {{kind: "provider_voice", provider_id: "p", voice_id: "m"}}, label: "M", gender: "male"}}
            ]}}
        }})
        function t(key) {{ return key }}
        function pollSharedSettings() {{}}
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
