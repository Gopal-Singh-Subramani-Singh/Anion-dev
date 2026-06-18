import sys, time
sys.path.insert(0, '/home/aniondev/anion/system')
from anion_ct import EventLogger
from anion_semantic import SemanticSystem, SemanticEventHandler

l = EventLogger()
system = SemanticSystem(l._conn, l._lock, l)
handler = SemanticEventHandler(system, l)
handler._last_event_id = 0
events = handler._fetch_new_events()
print(f"Fetched {len(events)} events")
