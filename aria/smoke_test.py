"""Smoke test for ARIA backend: action parser, memory CRUD, prompt builder.

Run from the project root:
    python smoke_test.py

Does not call the Ollama Cloud API. Safe to run offline.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))

    # Use a temp DB + vault so we don't pollute the real ones.
    tmp = tempfile.mkdtemp(prefix="aria-smoke-")
    os.environ["DATABASE_PATH"] = str(Path(tmp) / "aria.sqlite")
    os.environ["VAULT_PATH"] = str(Path(tmp) / "vault")
    os.environ["APP_NAME"] = "ARIA"
    os.environ["MODEL_NAME"] = "gemma4:31b-cloud"

    from backend import actions as actions_mod
    from backend import config as config_mod
    from backend import memory as memory_mod
    from backend import planner as planner_mod
    from backend import prompts as prompts_mod
    from backend import safety as safety_mod

    config_mod.reload_settings()
    settings = config_mod.get_settings()
    assert settings.app_name == "ARIA", "APP_NAME must be ARIA"
    print("[ok] settings loaded")

    db_path = memory_mod.init_db(settings)
    assert db_path.is_file()
    print(f"[ok] db initialised at {db_path}")

    # Memory CRUD.
    m1 = memory_mod.add_memory("Loves rainy days.", importance=4)
    m2 = memory_mod.add_memory("Has an exam next Friday.", importance=8)
    assert m1["id"] != m2["id"]
    digest = memory_mod.top_memory_digest(limit=10)
    assert any(item["content"].startswith("Has an exam") for item in digest)
    found = memory_mod.search_memory("exam")
    assert any("exam" in (it["content"] or "").lower() for it in found)
    print(f"[ok] memory: {len(digest)} digest, search returned {len(found)}")

    # Tasks.
    t1 = memory_mod.add_task("Read CS paper", priority="high", due_date="2025-09-20")
    active = memory_mod.list_tasks("active")
    assert any(t["id"] == t1["id"] for t in active)
    done = memory_mod.complete_task(t1["id"])
    assert done and done["status"] == "done"
    print("[ok] tasks: add + complete")

    # Notes (with vault mirror).
    note = memory_mod.create_note("Weekend plan", "Hike in the Marin headlands.")
    assert note is not None
    note_path = settings.vault_abs() / "notes"
    files = list(note_path.glob("*.md"))
    assert files, f"no mirrored note in {note_path}"
    print(f"[ok] note mirrored to {files[0].name}")

    # Conversation turns.
    memory_mod.save_turn("default", "user", "Hey ARIA.")
    memory_mod.save_turn("default", "assistant", "Hi.")
    recent = memory_mod.recent_conversation("default", limit=5)
    assert len(recent) == 2
    assert recent[0]["role"] == "user"
    print("[ok] conversation turns roundtrip")

    # Action parsing.
    text = "Of course. I'll remember that. [ACTION:REMEMBER] exam Friday ||| 8"
    spoken, parsed = actions_mod.parse_action(text)
    assert parsed is not None
    assert parsed.name == "REMEMBER"
    assert parsed.args == ["exam Friday", "8"]
    assert "ACTION" not in spoken
    print(f"[ok] parse_action: spoken={spoken!r} args={parsed.args}")

    # Unknown action gets dropped.
    text2 = "Done. [ACTION:NUKE_DATABASE] please"
    spoken2, parsed2 = actions_mod.parse_action(text2)
    assert parsed2 is None
    assert "Done." in spoken2
    print(f"[ok] unknown action stripped: spoken={spoken2!r}")

    # Malformed input doesn't crash.
    spoken3, parsed3 = actions_mod.parse_action("[ACTION:REMEMBER without close")
    assert parsed3 is None
    print(f"[ok] malformed input handled: spoken={spoken3!r}")

    # Safety gate.
    gate = safety_mod.SafetyGate(settings)
    send = actions_mod.ParsedAction(name="SEND_EMAIL", args=["a@b.c", "Hi", "Hello"])
    needs, reason = gate.needs_confirmation(send)
    assert needs is True
    print(f"[ok] safety gate: SEND_EMAIL needs confirmation ({reason})")
    add_task = actions_mod.ParsedAction(name="ADD_TASK", args=["Read book"])
    needs2, _ = gate.needs_confirmation(add_task)
    assert needs2 is False
    print("[ok] safety gate: ADD_TASK auto-allowed")

    # Pending action store.
    pending = gate.remember(send, "default", reason="test")
    assert gate.get_pending("default") is pending
    cleared = gate.clear_pending("default")
    assert cleared is pending
    assert gate.get_pending("default") is None
    print("[ok] pending action store roundtrip")

    # Confirmation parsing.
    assert gate.is_affirmation("Yes please, send it")
    assert gate.is_denial("no, cancel that")
    assert not gate.is_affirmation("maybe later")
    print("[ok] affirm/deny regexes")

    # Prompt builder.
    msgs = prompts_mod.build_messages(
        user_text="Remember I have an exam next Friday.",
        memory_digest=digest,
        recent_conversation=recent,
        settings=settings,
    )
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    sys_text = msgs[0]["content"]
    for needle in (
        "You are ARIA",
        "[ACTION:REMEMBER]",
        "Memory digest:",
        "Recent conversation:",
        "Current date/time:",
    ):
        assert needle in sys_text, f"missing {needle!r} in system prompt"
    print("[ok] prompt template fully populated")

    # Planner clarification.
    plan = planner_mod.needs_clarification("build me a website")
    assert plan.needed, "vague 'build a website' should need clarification"
    plan2 = planner_mod.needs_clarification(
        "Build a minimal dark React landing page for a fintech crypto product"
        " with hero, features, and CTA"
    )
    assert not plan2.needed, "specific brief should NOT need clarification"
    print(f"[ok] planner: vague={plan.questions}; specific=ok")

    memory_mod.close_db()
    print("\n=== ARIA smoke test passed ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
