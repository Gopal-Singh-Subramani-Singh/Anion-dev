import sys

sys.path.append("/home/aniondev/anion/system")
from anion_http_bridge import daemon_call

print(daemon_call("awareness_context"))
