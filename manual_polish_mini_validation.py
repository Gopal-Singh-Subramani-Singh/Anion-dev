#!/usr/bin/env python3
"""
Manual Validation Script for Phase POLISH.
Execute this script to verify that the core capabilities of the Polish-Mini phase are working correctly.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

def validate_all():
    print("Running Manual Polish-Mini Validation...\n")
    
    # 1. Test Welcome State
    print("1. Validating Onboarding State...")
    try:
        from system.assistant.onboarding import get_onboarding_state
        state = get_onboarding_state()
        print(f"   [OK] Onboarding state loaded: {state}")
    except Exception as e:
        print(f"   [FAIL] {e}")

    # 2. Test Session Persistence
    print("2. Validating Session Manager...")
    try:
        from system.auth.session_manager import SessionManager
        sm = SessionManager()
        is_valid = sm.is_session_valid()
        print(f"   [OK] Session initialized. Valid? {is_valid}")
    except Exception as e:
        print(f"   [FAIL] {e}")

    # 3. Test Pomodoro
    print("3. Validating Pomodoro Engine...")
    try:
        from system.assistant.pomodoro import PomodoroEngine
        pe = PomodoroEngine()
        status = pe.status()
        print(f"   [OK] Pomodoro Engine active: phase={status.get('phase')}")
    except Exception as e:
        print(f"   [FAIL] {e}")

    # 4. Test Media Player
    print("4. Validating Media Player Engine...")
    try:
        from system.assistant.media_player import MediaPlayerEngine
        me = MediaPlayerEngine()
        status = me.status()
        print(f"   [OK] Media Player Engine active. Known provider? {'provider' in status}")
    except Exception as e:
        print(f"   [FAIL] {e}")

    # 5. Test Summary Engine
    print("5. Validating Summary Engine (Deduplication)...")
    try:
        from system.assistant.summary_engine import SummaryEngine
        se = SummaryEngine()
        res1 = se.process_summary("test", "Started working on Phase POLISH")
        res2 = se.process_summary("test", "Started working on Phase POLISH with a typo")
        print(f"   [OK] Summary Engine active. Unique summary: {bool(res1)}. Dropped summary: {res2 is None}")
    except Exception as e:
        print(f"   [FAIL] {e}")

    print("\nAll validations ran. Review the [OK]/[FAIL] marks above.")

if __name__ == "__main__":
    validate_all()
