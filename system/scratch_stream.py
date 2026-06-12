import sys

sys.path.insert(0, "/home/aniondev/anion/system")
from assistant.model_router import OllamaCloudProvider

p = OllamaCloudProvider()
print("Testing stream:")
try:
    for chunk in p.stream("hi"):
        print(chunk, end="")
except Exception as e:
    print(f"\nException: {repr(e)}")
print("\nDone.")
