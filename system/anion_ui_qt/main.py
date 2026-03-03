from __future__ import annotations

import sys
import os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from backend import AnionBackend


def main() -> int:
    app = QGuiApplication(sys.argv)
    engine = QQmlApplicationEngine()

    backend = AnionBackend()

    # Debug (remove later)
    print("has pinResultAt:", hasattr(backend, "pinResultAt"))
    print("has pinnedModel:", hasattr(backend, "pinnedModel"))

    engine.rootContext().setContextProperty("backend", backend)
    engine.rootContext().setContextProperty("resultsModel", backend.resultsModel)
    engine.rootContext().setContextProperty("activityModel", backend.activityModel)
    engine.rootContext().setContextProperty("undoModel", backend.undoModel)

    # Add this
    engine.rootContext().setContextProperty("pinnedModel", backend.pinnedModel)

    qml_path = os.path.join(os.path.dirname(__file__), "ui", "Main.qml")
    engine.load(qml_path)

    if not engine.rootObjects():
        return 1

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
