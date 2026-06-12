import sys

sys.path.insert(0, "/home/aniondev/anion/system")
from assistant.model_router import OllamaCloudProvider

p = OllamaCloudProvider()
print(p.check_health())
