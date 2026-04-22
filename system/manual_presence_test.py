#!/usr/bin/env python3
import sys
import os

# Add system path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_presence import PresenceEngine

def print_status(engine):
    v = engine.visual
    focus_str = "[FOCUSED]" if engine.focused else "[NORMAL]"
    print(f"\n--- Current State: {engine.state.value.upper()} {focus_str} ---")
    print(f"Color: {v.accent_color} | Scale: {v.scale} | Glow: {v.glow_intensity}")
    print(f"Label: {v.label} | Suppressed Count: {engine.suppressed_count}")

def main():
    engine = PresenceEngine(debounce_sec=0)
    print("Anion Presence Manual Explorer (Phase 13.1)")
    print("Commands: idle, listening, thinking, acting, attention, critical, focus_on, focus_off, pulse, exit")

    while True:
        try:
            cmd = input("\n> ").strip().lower()
            if not cmd: continue
            if cmd == "exit": break
            
            elif cmd == "idle": engine.on_execution_completed()
            elif cmd == "listening": engine.on_input_active()
            elif cmd == "thinking": engine.on_llm_processing()
            elif cmd == "acting": engine.on_execution_started()
            elif cmd == "attention": engine.on_execution_failed(critical=False)
            elif cmd == "critical": engine.on_execution_failed(critical=True)
            elif cmd == "focus_on": engine.on_focus_changed("focused")
            elif cmd == "focus_off": engine.on_focus_changed("active")
            elif cmd == "pulse": engine.on_suggestion_generated()
            else:
                print(f"Unknown command: {cmd}")
                continue
            
            print_status(engine)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"Error: {e}")

if __name__ == "__main__":
    main()
