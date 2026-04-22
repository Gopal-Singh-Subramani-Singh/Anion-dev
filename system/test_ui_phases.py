import subprocess
import time
import os
import signal

SERVICES = [
    "anion_intent.py",
    "anion_assistant.py",
    "anion_agentd.py",
    "anion_search_dbus.py",
    "anion_memory.py",
    "anion_devices.py",
    "anion_clipboard_sync.py",
    "anion_coordinator.py" # Assuming coordinator is also a service
]

def start_services():
    processes = []
    for s in SERVICES:
        if os.path.exists(s):
            print(f"Starting {s}...")
            p = subprocess.Popen([".venv/bin/python", s], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            processes.append(p)
    return processes

def main():
    procs = start_services()
    try:
        print("Services starting, waiting 5 seconds...")
        time.sleep(5)
        
        print("--- Running UI Logic Tests ---")
        # Run the hardening tests we wrote
        subprocess.run([".venv/bin/pytest", "test_phase12_2_hardening.py"])
        
        print("\n--- Triggering Suggestions for UI ---")
        subprocess.run([".venv/bin/python", "trigger_test_suggestions.py"])
        
        print("\n--- Done. Services are running. You can now launch the UI. ---")
        # Keep services running for a bit or until interrupted
        time.sleep(10)
    finally:
        print("Stopping services...")
        for p in procs:
            p.terminate()

if __name__ == "__main__":
    main()
