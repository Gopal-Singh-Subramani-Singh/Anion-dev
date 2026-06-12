import os
import sys

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "system")))
from anion_http_bridge import daemon_call

print(daemon_call("events_tail", {"n": 5}))
