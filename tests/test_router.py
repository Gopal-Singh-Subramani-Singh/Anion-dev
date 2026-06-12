import os
import sys

# Add anion path
sys.path.append(os.path.expanduser('~/anion'))

from system.assistant.aria_actions import AriaActionEngine

engine = AriaActionEngine()
action = engine.classify_action("open notes and note down today's date", {})
print(action.get('action_type', action.get('kind', 'None')))
