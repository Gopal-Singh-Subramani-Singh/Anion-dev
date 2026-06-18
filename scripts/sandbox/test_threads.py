import sys, time
sys.path.insert(0, '/home/aniondev/anion/system')
from anion_ct import EventLogger
from semantic_threads import SemanticThreadEngine

l = EventLogger()
engine = SemanticThreadEngine(l._conn, l._lock, l)
print("Engine connection:", l._conn)
print("Engine threads:")
threads = engine.list_threads()
for t in threads:
    print(t)
