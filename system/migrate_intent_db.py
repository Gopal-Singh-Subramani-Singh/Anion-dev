import sqlite3
import os

DB_PATH = os.path.expanduser("~/.anion_intents.db")

def migrate():
    if not os.path.exists(DB_PATH):
        print(f"No DB found at {DB_PATH}")
        return

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    
    try:
        cur.execute("ALTER TABLE plans ADD COLUMN original_input TEXT")
        cur.execute("ALTER TABLE plans ADD COLUMN normalized_input TEXT")
        cur.execute("ALTER TABLE plans ADD COLUMN classified_as TEXT")
        conn.commit()
        print("Migration successful.")
    except sqlite3.OperationalError as e:
        print(f"Migration skipped or failed: {e}")
    finally:
        conn.close()

if __name__ == "__main__":
    migrate()
