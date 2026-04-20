#!/usr/bin/env python3
"""
Anion Phase 11: Automation D-Bus Service

D-Bus: org.anion.v1.Automation
Exposes automation CRUD, execution, rollback, and explainability.
"""

import json
import logging
import os
import sys

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger
from anion_automation import AutomationEngine

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(name)s] %(levelname)s: %(message)s')
logger = logging.getLogger("anion-automation-dbus")


class AnionAutomationService:
    """
    <node>
      <interface name='org.anion.v1.Automation'>
        <method name='CreateAutomation'>
          <arg type='s' name='spec_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ListAutomations'>
          <arg type='s' name='type_filter' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetAutomation'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='EnableAutomation'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='DisableAutomation'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='DeleteAutomation'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='RunRoutine'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ExplainAutomation'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='RollbackAutomation'>
          <arg type='s' name='automation_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='AutomationCreated'>
          <arg type='s' name='automation_id'/>
        </signal>
        <signal name='AutomationTriggered'>
          <arg type='s' name='automation_id'/>
          <arg type='s' name='trigger_json'/>
        </signal>
        <signal name='AutomationExecuted'>
          <arg type='s' name='automation_id'/>
          <arg type='s' name='result_json'/>
        </signal>
      </interface>
    </node>
    """
    AutomationCreated = signal()
    AutomationTriggered = signal()
    AutomationExecuted = signal()

    def __init__(self, engine: AutomationEngine):
        self.engine = engine

    def CreateAutomation(self, spec_json: str) -> str:
        try:
            spec = json.loads(spec_json)
            auto, error = self.engine.create_automation(spec)
            if auto:
                GLib.idle_add(self.AutomationCreated, auto.automation_id)
                return json.dumps({"ok": True, "automation": auto.to_dict()})
            return json.dumps({"ok": False, "error": error})
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)})

    def ListAutomations(self, type_filter: str) -> str:
        try:
            autos = self.engine.list_automations(type_filter or "")
            return json.dumps([a.to_dict() for a in autos])
        except Exception as e:
            return json.dumps([])

    def GetAutomation(self, automation_id: str) -> str:
        auto = self.engine.get_automation(automation_id)
        if auto:
            return json.dumps(auto.to_dict())
        return json.dumps({})

    def EnableAutomation(self, automation_id: str) -> bool:
        return self.engine.enable_automation(automation_id)

    def DisableAutomation(self, automation_id: str) -> bool:
        return self.engine.disable_automation(automation_id)

    def DeleteAutomation(self, automation_id: str) -> bool:
        return self.engine.delete_automation(automation_id)

    def RunRoutine(self, automation_id: str) -> str:
        result = self.engine.run_routine(automation_id)
        if result.get("ok"):
            GLib.idle_add(self.AutomationExecuted, automation_id, json.dumps(result))
        return json.dumps(result)

    def ExplainAutomation(self, automation_id: str) -> str:
        return json.dumps(self.engine.explain_automation(automation_id))

    def RollbackAutomation(self, automation_id: str) -> str:
        return json.dumps(self.engine.rollback_automation(automation_id))


def main():
    logger.info("Starting anion-automation service...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    event_logger = EventLogger()
    engine = AutomationEngine(event_logger=event_logger, bus=bus)
    service = AnionAutomationService(engine)
    bus.publish("org.anion.v1.Automation", service)
    event_logger.log_event("system", "automation.service_started", {"version": "11"})
    logger.info("D-Bus service org.anion.v1.Automation started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        logger.info("Exiting...")


if __name__ == "__main__":
    main()
