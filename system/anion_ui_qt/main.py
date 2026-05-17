from __future__ import annotations

import sys
import os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtCore import QObject, Signal, QThread, Slot, QMetaObject

from backend import AnionBackend

class HotkeyListener(QThread):
    hotkey_triggered = Signal()
    def run(self):
        try:
            from pynput import keyboard
            def on_activate():
                self.hotkey_triggered.emit()
            with keyboard.GlobalHotKeys({'<ctrl>+<space>': on_activate}) as h:
                h.join()
        except Exception as e:
            print("Global hotkey disabled:", e)

class HotkeyController(QObject):
    toggleRequested = Signal()

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.toggleRequested.connect(self.do_toggle)
        
        self.listener = HotkeyListener()
        self.listener.hotkey_triggered.connect(self.toggleRequested)
        self.listener.start()

    @Slot()
    def do_toggle(self):
        root_objs = self.engine.rootObjects()
        if not root_objs: return
        QMetaObject.invokeMethod(root_objs[0], "toggleVisibility")

from PySide6 import QtWebEngineQuick

def main() -> int:
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --no-sandbox"
    QtWebEngineQuick.QtWebEngineQuick.initialize()
    app = QGuiApplication(sys.argv)
    engine = QQmlApplicationEngine()

    backend = AnionBackend()

    # Debug (remove later)
    print("has pinResultAt:", hasattr(backend, "pinResultAt"))
    # Expose the models (already properties on backend, but this is convenient)
    # The models that aren't properties or that qml needs direct access to
    engine.rootContext().setContextProperty("backend", backend)
    engine.rootContext().setContextProperty("resultsModel", backend._results_model)
    engine.rootContext().setContextProperty("activityModel", backend.activityModel)
    engine.rootContext().setContextProperty("undoModel", backend.undoModel)
    engine.rootContext().setContextProperty("goalsModel", backend.goalsModel)
    engine.rootContext().setContextProperty("memoryModel", backend.memoryModel)
    engine.rootContext().setContextProperty("planModel", backend.planModel)
    engine.rootContext().setContextProperty("eventsModel", backend.eventsModel)
    engine.rootContext().setContextProperty("summaryModel", backend.summaryModel)
    # Phase 8A models
    engine.rootContext().setContextProperty("workspaceListModel", backend._workspace_list_model)
    engine.rootContext().setContextProperty("workspaceEntityModel", backend._workspace_entity_model)
    engine.rootContext().setContextProperty("suggestionFeedModel", backend._suggestion_feed_model)
    engine.rootContext().setContextProperty("intentPlanModel", backend._intent_plan_model)
    engine.rootContext().setContextProperty("contextSnapshotModel", backend._context_snapshot_model)
    engine.rootContext().setContextProperty("assistantChatModel", backend._assistant_chat_model)

    qml_path = os.path.join(os.path.dirname(__file__), "ui", "Main_new.qml")
    engine.load(qml_path)

    if not engine.rootObjects():
        return 1

    _hotkey_ctrl = HotkeyController(engine)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
