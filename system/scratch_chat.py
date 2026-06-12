import sys

sys.path.insert(0, "/home/aniondev/anion/system")
from assistant.model_router import OllamaCloudProvider

p = OllamaCloudProvider()
print("Chat test starting...")
try:
    res = p.chat([{"role": "user", "content": "hello"}])
    print("Success:", res)
except Exception as e:
    print("Error:", repr(e))
