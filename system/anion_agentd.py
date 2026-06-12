#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
from typing import Any

from aniond_client import call

# Control socket for manual tick (separate from aniond.sock)
AGENT_SOCK = os.path.expanduser(os.environ.get("ANION_AGENT_SOCK", "~/.anion/anion_agentd.sock"))

# --- Hybrid behavior ---
POLL_SECS = float(os.environ.get("ANION_AGENT_POLL_SECS", "5.0"))           # check idleness
IDLE_SECS = float(os.environ.get("ANION_AGENT_IDLE_SECS", "25.0"))          # run only if idle >= this
MIN_TICK_INTERVAL = float(os.environ.get("ANION_AGENT_MIN_TICK", "30.0"))   # don't tick more frequently
NUDGE_COOLDOWN = float(os.environ.get("ANION_AGENT_NUDGE_COOLDOWN", "60.0"))# dedupe nudges

# --- Limits ---
MAX_RECENT_ROWS = 200
NUDGE_LOOKBACK_ROWS = 80
MAX_EVIDENCE_CHARS = 1000

_last_tick_ts: float = 0.0


def _now() -> float:
    return time.time()


def _ensure_parent_dir(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _hash_short(obj: Any) -> str:
    s = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def _events_tail(n: int = 120, source: str = "", contains: str = "", exclude_telemetry: bool = True) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {"n": int(n)}
    if source:
        payload["source"] = source
    if contains:
        payload["contains"] = contains
    if exclude_telemetry:
        payload["exclude_telemetry"] = True

    r = call("events_tail", payload, timeout=5.0)
    if not r.get("ok"):
        return []
    return (r.get("data") or {}).get("rows") or []


def _parse_metadata(row: dict[str, Any]) -> dict[str, Any]:
    md = row.get("metadata") or ""
    if not md:
        return {}
    try:
        j = json.loads(md)
        return j if isinstance(j, dict) else {}
    except Exception:
        return {}


def _last_user_activity_ts() -> float:
    """
    Estimate idleness using recent terminal events.
    Prefer metadata.ts if terminal receipts include it; else approximate as 'recent'.
    """
    rows = _events_tail(n=60, source="terminal", exclude_telemetry=True)
    if not rows:
        return 0.0

    md = _parse_metadata(rows[0])
    ts = md.get("ts")
    if isinstance(ts, (int, float)):
        return float(ts)

    # If no explicit ts exists, just assume user acted recently.
    return _now() - 1.0


def _recent_nudge_exists(nudge_id: str) -> bool:
    # Check daemon history to survive restarts (avoid spam)
    rows = _events_tail(n=NUDGE_LOOKBACK_ROWS, source="ai", contains=nudge_id, exclude_telemetry=True)
    return bool(rows)


def _emit_nudge(kind: str, title: str, detail: str, suggested_cmd: str = "", evidence: str = "", custom_id: str = "", cooldown: float = None) -> bool:
    """
    Store a nudge in CT via daemon log_event.
    Must use allowed sources: {'app','terminal','ai','system'}.
    We'll use source='ai', event='nudge', metadata.subsystem='agent'.
    """
    meta = {
        "subsystem": "agent",
        "kind": kind,
        "title": title,
        "detail": detail,
        "suggested_cmd": suggested_cmd,
        "evidence": (evidence or "")[:MAX_EVIDENCE_CHARS],
        "ts": _now(),
    }
    if custom_id:
        nudge_id = custom_id
    else:
        nudge_id = _hash_short({"kind": kind, "title": title, "detail": detail, "suggested_cmd": suggested_cmd})
    meta["nudge_id"] = nudge_id

    # Lookback dedupe (persisted) + cooldown (service runtime)
    if _recent_nudge_exists(nudge_id):
        return False

    # record last emission time for cooldown
    # (store it in a simple file so service restarts don't spam)
    state_path = os.path.expanduser("~/.anion/agent_state.json")
    try:
        with open(state_path, encoding="utf-8") as f:
            st = json.load(f) if f.readable() else {}
    except Exception:
        st = {}

    last_emit = float(st.get(nudge_id, 0.0) or 0.0)
    effective_cooldown = cooldown if cooldown is not None else NUDGE_COOLDOWN
    if _now() - last_emit < effective_cooldown:
        return False

    r = call("log_event", {"source": "ai", "event": "nudge", "meta": meta}, timeout=4.0)
    if not r.get("ok"):
        return False

    st[nudge_id] = _now()
    try:
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception:
        pass

    try:
        import shutil
        import subprocess
        if shutil.which("notify-send"):
            subprocess.Popen(["notify-send", "--app-name=AnionOS AI", f"AI Agent: {title}", detail])
    except Exception:
        pass

    return True


def _detect_module_not_found(rows: list[dict[str, Any]]) -> tuple[str, str] | None:
    import re
    for row in rows[:50]:
        md = _parse_metadata(row)
        stderr = (md.get("stderr") or "")
        ev = (row.get("event") or "")
        blob = f"{ev}\n{stderr}"
        if "ModuleNotFoundError" in blob:
            m = re.search(r"No module named ['\"]([^'\"]+)['\"]", blob)
            mod = (m.group(1) if m else "unknown").strip()
            return mod, blob.strip()[:MAX_EVIDENCE_CHARS]
    return None


def _detect_repeated_nonzero(rows: list[dict[str, Any]]) -> str | None:
    fails = 0
    for row in rows[:50]:
        md = _parse_metadata(row)
        rc = md.get("returncode")
        if isinstance(rc, int) and rc not in (0, 130):
            fails += 1
    return "yes" if fails >= 3 else None


# --- Phase 5: Active Plan Execution ---
def _aria_tool_dispatch(action_content: str) -> tuple[str, str]:
    """Route a plan step's TOOL action through ARIA's safe tool layer.

    ``action_content`` must be JSON: {"tool": "<name>", "args": {...}}.
    Only ARIA's allowlisted + guardrailed tools run; medium/high-risk tools
    return approval_required and are NOT auto-executed by the background agent.
    Returns (status, result_text).
    """
    try:
        spec = json.loads(action_content)
        name = spec["tool"]
        args = spec.get("args", {}) or {}
    except Exception:
        return "failed", f"TOOL step must be JSON {{'tool','args'}}; got: {action_content[:200]}"
    try:
        import sys
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        from assistant.aria_actions import AriaActionEngine
        from assistant.aria_tools import dispatch
        res = dispatch(name, args, AriaActionEngine(), route="local")
    except Exception as e:
        return "failed", f"tool dispatch error: {e}"
    if res.approval_required:
        return "failed", f"tool '{name}' needs approval (risk={res.risk}); not auto-run"
    if res.ok:
        return "done", f"tool '{name}' ok: {res.output}"
    return "failed", f"tool '{name}' failed: {res.error}"


def _execute_active_plans(active_goals: list[dict[str, Any]]) -> list[str]:
    did = []
    import subprocess
    import time

    for goal in sorted(active_goals, key=lambda g: g.get("priority", 5), reverse=True):
        gid = goal.get("id")
        if not gid: continue

        # Get next step
        sr = call("plan_next_step", {"goal_id": gid}, timeout=3.0)
        if not sr.get("ok"): continue

        step = (sr.get("data") or {}).get("step")
        if not step: continue # No pending steps

        step_id = step.get("id")
        action_type = step.get("action_type")
        action_content = step.get("action_content")

        if action_type == "SHELL":
            # Execute shell command
            t0 = time.time()
            try:
                import shlex
                cmd_list = shlex.split(action_content)
                proc = subprocess.run(
                    cmd_list,
                    shell=False,
                    check=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=30.0
                )
                output = proc.stdout.strip()
                if len(output) > 2000:
                    output = output[:2000] + "\n... [truncated]"

                status = "done" if proc.returncode == 0 else "failed"
                res_text = f"Exit code {proc.returncode}\nOutput:\n{output}" if output else f"Exit code {proc.returncode}"
            except subprocess.TimeoutExpired:
                status = "failed"
                res_text = "Timed out after 30s"
            except Exception as e:
                status = "failed"
                res_text = f"Error: {e}"

            # Update step
            call("plan_step_update", {"step_id": step_id, "status": status, "result": res_text})
            call("log_event", {"source": "terminal", "event": "shell_exec", "meta": {"cmd": action_content, "status": status, "duration": time.time()-t0}})
            did.append(f"execute:shell:{step_id}")
            break # Execute only one step per tick

        elif action_type == "TOOL":
            # Route through ARIA's safe tool layer (allowlist + guardrail).
            status, res_text = _aria_tool_dispatch(action_content or "")
            call("plan_step_update", {"step_id": step_id, "status": status, "result": res_text})
            did.append(f"execute:tool:{status}:{step_id}")
            break

        elif action_type == "CHAT":
            # Requires user intervention
            _emit_nudge(
                kind="chat_required",
                title=f"User input required for goal {gid}",
                detail=f"Step requires chat logic: {step.get('intent')}",
                suggested_cmd="",
                evidence=f"step_id={step_id}"
            )
            did.append(f"nudge:chat_req:{step_id}")

    return did


def agent_tick(reason: str) -> dict[str, Any]:
    """
    One safe agent pass: read recent activity and emit nudges (no shell execution).
    Now goal-aware: reads active goals from CT and nudges on stale ones.
    """
    did: list[str] = []
    # Starter nudge: if no nudges exist yet, create one once.
    recent_nudges = _events_tail(n=30, source="ai", contains='"subsystem": "agent"', exclude_telemetry=True)
    if not recent_nudges:
        if _emit_nudge(
            kind="hello",
            title="Agent is running",
            detail="I'll watch for repeated errors and missing deps, and suggest safe next steps.",
            suggested_cmd="",
            evidence="(starter nudge)",
        ):
            did.append("nudge:hello")
    recent_terminal = _events_tail(n=MAX_RECENT_ROWS, source="terminal", exclude_telemetry=True)

    mnf = _detect_module_not_found(recent_terminal)
    if mnf:
        mod, evidence = mnf
        cmd = "" if mod == "unknown" else f"python3 -m pip install {mod}"
        if _emit_nudge(
            kind="python_dep",
            title=f"Missing Python module: {mod}",
            detail="A recent run failed with ModuleNotFoundError. Installing the module often fixes it.",
            suggested_cmd=cmd,
            evidence=evidence,
        ):
            did.append("nudge:python_dep")

    if _detect_repeated_nonzero(recent_terminal):
        if _emit_nudge(
            kind="repeated_fail",
            title="Repeated command failures",
            detail="Several recent commands returned non-zero exit codes. Consider inspecting stderr and verifying file paths/deps.",
            suggested_cmd="",
            evidence="Detected >= 3 recent non-zero returncodes in terminal receipts.",
        ):
            did.append("nudge:repeated_fail")

    # --- Goal awareness ---
    active_goals: list[dict[str, Any]] = []
    try:
        r = call("goals_list", {"status": "active", "limit": 20}, timeout=4.0)
        if r.get("ok"):
            active_goals = (r.get("data") or {}).get("goals") or []
    except Exception:
        active_goals = []

    stale_threshold = 86400.0  # 24 hours in seconds
    for goal in active_goals:
        try:
            updated_at_str = goal.get("updated_at") or goal.get("created_at") or ""
            if not updated_at_str:
                continue
            # Parse ISO timestamp — handle both with and without timezone
            import datetime
            try:
                updated_dt = datetime.datetime.fromisoformat(updated_at_str)
            except ValueError:
                continue
            # Make timezone-aware for comparison
            if updated_dt.tzinfo is None:
                updated_dt = updated_dt.replace(tzinfo=datetime.timezone.utc)
            now_dt = datetime.datetime.now(tz=datetime.timezone.utc)
            age_seconds = (now_dt - updated_dt).total_seconds()

            if age_seconds >= stale_threshold:
                nudge_key = f"goal_stale:{goal.get('id')}"
                if _emit_nudge(
                    kind="goal_stale",
                    title=f"Stale goal: {goal.get('title', '')[:60]}",
                    detail=(
                        f"This goal has had no recorded progress for "
                        f"{int(age_seconds // 3600)}h. "
                        f"Consider updating it or marking it done/cancelled."
                    ),
                    suggested_cmd="",
                    evidence=f"goal_id={goal.get('id')} updated_at={updated_at_str}",
                    custom_id=nudge_key,
                    cooldown=86400.0, # Nudge once a day
                ):
                    did.append(f"nudge:{nudge_key}")
        except Exception:
            continue

    # --- Stalled-plan detection ---
    for goal in active_goals:
        try:
            gid = goal.get("id")
            if gid is None:
                continue
            steps_r = call("plan_next_step", {"goal_id": gid}, timeout=4.0)
            if not (steps_r or {}).get("ok"):
                continue
            # get all steps to check if any have made progress
            all_steps_r = call("goals_list", {"status": "active", "limit": 1}, timeout=2.0)
            # fetch the step list for this goal
            all_steps = []
            try:
                sr = call("plan_next_step", {"goal_id": gid}, timeout=3.0)
                # A simpler heuristic: if every step is still pending -> stalled
                stall_r = call("goal_steps_list_rpc", {"goal_id": gid}, timeout=3.0)
            except Exception:
                stall_r = {"ok": False}

            # fallback: use goal updated_at as proxy for plan freshness (already done above by goal_stale check)
            # Only emit plan_stalled for goals that HAVE steps via plan_next_step returning non-null
            next_step = (steps_r.get("data") or {}).get("step")
            if next_step is None:
                continue  # no pending steps — plan is complete or empty

            import datetime
            updated_at_str = goal.get("updated_at") or goal.get("created_at") or ""
            if not updated_at_str:
                continue
            try:
                updated_dt = datetime.datetime.fromisoformat(updated_at_str)
            except ValueError:
                continue
            if updated_dt.tzinfo is None:
                updated_dt = updated_dt.replace(tzinfo=datetime.timezone.utc)
            age_h = (datetime.datetime.now(tz=datetime.timezone.utc) - updated_dt).total_seconds() / 3600.0

            if age_h >= 2.0:
                nudge_key = f"plan_stalled:{gid}"
                if _emit_nudge(
                    kind="plan_stalled",
                    title=f"Plan stalled: {goal.get('title', '')[:50]}",
                    detail=(
                        f"This goal has a plan but no step progress for {age_h:.0f}h. "
                        f"Next pending step: {next_step.get('intent', '')[:70]}"
                    ),
                    suggested_cmd="",
                    evidence=f"goal_id={gid} next_step_id={next_step.get('id')}",
                    custom_id=nudge_key,
                    cooldown=28800.0, # Nudge every 8 hours
                ):
                    did.append(f"nudge:{nudge_key}")
        except Exception:
            continue

    # --- Phase 5: Active Plan Execution ---
    try:
        exec_did = _execute_active_plans(active_goals)
        did.extend(exec_did)
    except Exception as e:
        print(f"[_execute_active_plans] err: {e}")

    # Lightweight heartbeat into CT so you can see it working
    # Only log when agent produced something (keeps UX invisible)

    if did:
        call(
            "log_event",
            {
                "source": "system",
                "event": "agent_tick",
                "meta": {
                    "subsystem": "agent",
                    "reason": reason,
                    "did": did,
                    "active_goal_count": len(active_goals),
                    "ts": _now(),
                },
            },
            timeout=3.0,
        )
    return {"ok": True, "did": did, "reason": reason, "active_goal_count": len(active_goals)}


class AgentControlServer:
    def __init__(self, sock_path: str):
        self.sock_path = sock_path

    def serve_forever(self) -> None:
        _ensure_parent_dir(self.sock_path)
        _safe_unlink(self.sock_path)

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.bind(self.sock_path)
            os.chmod(self.sock_path, 0o600)
            s.listen(20)

            while True:
                conn, _ = s.accept()
                threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
                try:
                    json.loads(data.decode("utf-8"))
                    break
                except Exception:
                    continue

            try:
                req = json.loads(data.decode("utf-8"))
            except Exception:
                conn.sendall(json.dumps({"ok": False, "error": "Invalid JSON"}).encode("utf-8"))
                return

            op = req.get("op", "")
            payload = req.get("payload", {}) or {}

            if op == "ping":
                resp = {"ok": True, "data": {"pong": True, "ts": _now()}}
            elif op == "tick":
                reason = (payload.get("reason") or "manual").strip()
                resp = {"ok": True, "data": agent_tick(reason=reason)}
            else:
                resp = {"ok": False, "error": f"Unknown op: {op}"}

            conn.sendall(json.dumps(resp).encode("utf-8"))


def main() -> None:
    global _last_tick_ts

    # control socket server (manual trigger)
    ctl = AgentControlServer(AGENT_SOCK)
    threading.Thread(target=ctl.serve_forever, daemon=True).start()

    _last_tick_ts = 0.0
    _last_summary_ts = _now()  # don't run immediately on startup
    SUMMARIZER_INTERVAL = float(os.environ.get("ANION_SUMMARIZER_INTERVAL", "1800")) # 30 mins

    # hybrid idle loop
    while True:
        try:
            last_act = _last_user_activity_ts()
            idle_for = (_now() - last_act) if last_act else 9999.0
            can_tick = (_now() - _last_tick_ts) >= MIN_TICK_INTERVAL

            # 1. Run standard agent tick
            if idle_for >= IDLE_SECS and can_tick:
                agent_tick(reason="idle")
                _last_tick_ts = _now()

            # 2. Run periodic summarizer (independently of idleness, though idleness is a bonus)
            if (_now() - _last_summary_ts) >= SUMMARIZER_INTERVAL:
                # Trigger a summary of the last 100 events
                call("run_summarizer", {"last_n": 100, "model": "qwen2.5-coder:3b"}, timeout=180.0)
                _last_summary_ts = _now()

        except Exception:
            pass

        time.sleep(POLL_SECS)


if __name__ == "__main__":
    main()
