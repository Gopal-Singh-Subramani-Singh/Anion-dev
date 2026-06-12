import sys

sys.path.insert(0, "/home/aniondev/anion/system")
from assistant.companion_orchestrator import CompanionOrchestrator

orchestrator = CompanionOrchestrator()
# Set up state
print("Running _try_aria_agentic")
res = orchestrator._try_aria_agentic("open the notes app", {})
print("Result:", res)
