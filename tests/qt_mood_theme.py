"""Run the production mood palette in Qt's JavaScript engine."""

import json
import subprocess
import sys
from importlib.resources import files

_DRIVER = """
import sys
from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine

path, expression = sys.argv[1:]
app = QCoreApplication([])
engine = QQmlEngine()
component = QQmlComponent(engine)
source = '''
import QtQml
import "MoodTheme.js" as MoodTheme
QtObject {
    property string result: {
        const color = MoodTheme.color
        const key = MoodTheme.key
        const material = MoodTheme.material
        const moodColor = MoodTheme.moodColor
        return JSON.stringify(EXPRESSION)
    }
}
'''.replace('EXPRESSION', expression)
component.setData(source.encode('utf-8'), QUrl.fromLocalFile(path))
probe = component.create()
assert probe is not None, [error.toString() for error in component.errors()]
print(probe.property('result'))
"""


def read_mood_theme(expression):
    base = files("djconnect_pi.qml").joinpath("MoodTheme.js")
    result = subprocess.run(
        [sys.executable, "-c", _DRIVER, str(base), expression],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip(), result.stderr
    return json.loads(result.stdout)
