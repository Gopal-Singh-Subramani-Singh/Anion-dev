import sys
sys.path.insert(0, '/home/aniondev/anion/system')
from anion_ct import EventLogger
from semantic_threads import SemanticThreadEngine
l = EventLogger()
print('EventLogger connected:', l._conn)
e = SemanticThreadEngine(l._conn, l._lock, l)
print('SemanticThreadEngine created successfully')
