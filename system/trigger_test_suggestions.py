import sqlite3
import datetime
import json
import os

DB_PATH = os.path.expanduser("~/.anion/context/events.db")

def trigger():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    now = datetime.datetime.now(datetime.timezone.utc)
    
    print("--- Simulating Activity ---")
    
    # 1. Trigger 'group_files_into_workspace' (5 focus changes in last 2 mins)
    for i in range(5):
        ts = (now - datetime.timedelta(seconds=i*10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur.execute(
            "INSERT INTO events (timestamp, source, event, metadata) VALUES (?, 'app', 'ctx.focus_changed', '{}')",
            (ts,)
        )
    print("✅ Logged 5 focus changes (Trigger: Rapid Focus Switching)")

    # 2. Trigger 'suggest_cleanup' (Create a stale workspace)
    old_ts = (now - datetime.timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur.execute(
        "INSERT INTO workspaces (name, status, last_active_ts, created_at, updated_at) VALUES (?, 'active', ?, ?, ?)",
        ("Stale Project", old_ts, old_ts, old_ts)
    )
    # Ensure we have at least 2 stale ones for Rule 6
    cur.execute(
        "INSERT INTO workspaces (name, status, last_active_ts, created_at, updated_at) VALUES (?, 'active', ?, ?, ?)",
        ("Ancient Notes", old_ts, old_ts, old_ts)
    )
    print("✅ Logged 2 stale workspaces (Trigger: Cleanup Suggestion)")

    # 3. Add a Personalization Fact (Trigger: Personalization Boost)
    # This will boost 'group_files_into_workspace' if we can link it
    # But for now, let's just add any fact to verify the ListFacts call works
    cur.execute(
        """INSERT OR REPLACE INTO memory_facts (fact_type, key, value_json, confidence, source, created_at, updated_at) 
           VALUES ('habit', 'frequent_switcher', '{"score": 0.9}', 0.8, 'system', ?, ?)""",
        (now.isoformat(), now.isoformat())
    )
    print("✅ Added Habit fact (Trigger: Personalization Layer)")

    conn.commit()
    conn.close()
    print("\n--- Done. Now run 'gdbus call ... --method ...Tick' to see results ---")

if __name__ == "__main__":
    trigger()
