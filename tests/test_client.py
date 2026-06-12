import time

from aniond_client import call

start = time.time()
r1 = call("time_travel_snapshot", {
    "scope_type": "workspace",
    "paths": ["/home/aniondev/anion"],
    "trigger": "user_request",
    "label": "efficient-test"
}, timeout=60.0)
elapsed = time.time() - start
print(f"Snapshot: {r1}")
print(f"Time: {elapsed:.1f}s")
if r1.get("ok"):
    data = r1.get("data", {})
    size_mb = data.get("total_size", 0) / (1024*1024)
    print(f"Size: {size_mb:.1f} MB")
