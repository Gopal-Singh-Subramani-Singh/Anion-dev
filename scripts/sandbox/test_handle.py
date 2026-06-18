import sys, time, json
sys.path.insert(0, '/home/aniondev/anion/system')
from anion_ct import EventLogger
from anion_semantic import SemanticSystem, SemanticEventHandler, FileIdentity

l = EventLogger()
system = SemanticSystem(l._conn, l._lock, l)
handler = SemanticEventHandler(system, l)
handler._last_event_id = 0
events = handler._fetch_new_events()
for e in events:
    print(f"Handling: {e['event']} - {e['metadata'][:100]}")
    res = handler._handle_event(e)
    print(f"Result: {res}")
