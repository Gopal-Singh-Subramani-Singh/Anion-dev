"""
feature_discovery.py — Phase TEST feature discovery scanner.

Scans the Anion repository statically to enumerate everything testable:

* Python backend modules under `system/` and the assistant package.
* HTTP endpoints exposed by `system/anion_http_bridge.py`.
* UI pages and components under `ui/anion-shell/src/`.
* Long-running services (systemd unit references in setup scripts).
* SQLite databases referenced from code or present under `~/.anion/`.
* Model role definitions in `system/models_registry.json`.
* ARIA actions registered inside `system/assistant/aria_actions.py`.
* Existing tests in the repo (so we can map "tested" vs "untested").
* Manual validation scripts.

The scanner intentionally uses regex and `ast` only — no imports of
Anion runtime code — so it works on a broken or partially-installed
checkout.

Outputs (under `<test_root>/`):
* discovered_features.json
* discovered_endpoints.json
* discovered_ui_surfaces.json
* discovered_services.json

Each *feature* gets a stable `feature_id` (snake-case) and is classified as
`known` (matches a hand-curated list of well-known feature names),
`undocumented` (Python module or UI page with no test references),
`test-only` (only test files mention it), or `new` (everything else).
"""

from __future__ import annotations

import ast
import json
import os
import re
import typing as _t

from .common import (
    LOG,
    REPO_ROOT,
    SYSTEM_DIR,
    UI_SHELL_DIR,
    HarnessContext,
)

# ── Curated catalogue of well-known features (subset of TESTING.md) ──────
KNOWN_FEATURES: dict[str, dict[str, _t.Any]] = {
    "aniond_daemon":           {"criticality": "critical"},
    "http_bridge":             {"criticality": "critical"},
    "ollama_routing":          {"criticality": "critical"},
    "model_hub":               {"criticality": "high"},
    "semantic_fs":             {"criticality": "high"},
    "semantic_threads":        {"criticality": "critical"},
    "semantic_fuse":           {"criticality": "medium"},
    "decision_context":        {"criticality": "critical"},
    "current_work_resolver":   {"criticality": "critical"},
    "pinned_files":            {"criticality": "high"},
    "memory_engine":           {"criticality": "high"},
    "continuity":              {"criticality": "high"},
    "goals":                   {"criticality": "high"},
    "suggestions":             {"criticality": "high"},
    "suggestions_v2":          {"criticality": "high"},
    "aria_actions":            {"criticality": "critical"},
    "aria_voice":              {"criticality": "high"},
    "aria_tools":              {"criticality": "high"},
    "aria_agentic":            {"criticality": "high"},
    "aria_scheduler":          {"criticality": "medium"},
    "reminders":               {"criticality": "medium"},
    "timers":                  {"criticality": "medium"},
    "todos":                   {"criticality": "medium"},
    "weather":                 {"criticality": "low"},
    "smart_hub":               {"criticality": "medium"},
    "super_terminal":          {"criticality": "medium"},
    "brain_health":            {"criticality": "high"},
    "neural_activity":         {"criticality": "high"},
    "deep_context":            {"criticality": "high"},
    "resource_control":        {"criticality": "critical"},
    "triage":                  {"criticality": "high"},
    "time_travel":             {"criticality": "high"},
    "cross_device":            {"criticality": "high"},
    "cross_device_pair":       {"criticality": "high"},
    "cross_device_timeline":   {"criticality": "medium"},
    "cross_device_settings":   {"criticality": "medium"},
    "cross_device_crypto":     {"criticality": "high"},
    "truth_guard":             {"criticality": "critical"},
    "db_sanity":               {"criticality": "critical"},
    "ui_state_aggregator":     {"criticality": "high"},
    "ui_truth_contract":       {"criticality": "critical"},
    "doctor":                  {"criticality": "critical"},
    "model_router":            {"criticality": "critical"},
    "privacy_redactor":        {"criticality": "critical"},
    "tts_router":              {"criticality": "high"},
    "voice_pipeline":          {"criticality": "high"},
    "ai_policy":               {"criticality": "critical"},
    "guardrail":               {"criticality": "critical"},
    "cloud_guard":             {"criticality": "critical"},
    "audit":                   {"criticality": "high"},
    "metrics":                 {"criticality": "medium"},
    "presence":                {"criticality": "low"},
    "snapshots":               {"criticality": "high"},
    "workspace":               {"criticality": "medium"},
    "intent":                  {"criticality": "high"},
    "ct":                      {"criticality": "medium"},
    "agentd":                  {"criticality": "medium"},
    "exec":                    {"criticality": "high"},
    "sandbox":                 {"criticality": "high"},
    "capability":              {"criticality": "high"},
    "message_bus":             {"criticality": "medium"},
    "job_runner":              {"criticality": "medium"},
    "os_observe":              {"criticality": "medium"},
    "stt":                     {"criticality": "high"},
    "first_experience":        {"criticality": "high"},
    "feedback":                {"criticality": "medium"},
    "wow_engine":              {"criticality": "low"},
    "trust_guard":             {"criticality": "high"},
    "session_metrics":         {"criticality": "medium"},
    "anion_terminal":          {"criticality": "high"},
    "terminal_streaming":      {"criticality": "medium"},
    "terminal_history":        {"criticality": "medium"},
    "terminal_recovery":       {"criticality": "high"},
    "terminal_continuity":     {"criticality": "high"},
    "terminal_intent":         {"criticality": "medium"},
    "terminal_preview":        {"criticality": "medium"},
    "browser_actions":         {"criticality": "medium"},
    "desktop_actions":         {"criticality": "medium"},
    "snapshots_engine":        {"criticality": "high"},
    "graph":                   {"criticality": "low"},
}

# ── Filename → feature_id heuristic ───────────────────────────────────────
_MODULE_TO_FEATURE = {
    "aniond.py":                          "aniond_daemon",
    "anion_http_bridge.py":               "http_bridge",
    "model_hub.py":                       "model_hub",
    "anion_semantic.py":                  "semantic_fs",
    "semantic_threads.py":                "semantic_threads",
    "anion_fuse.py":                      "semantic_fuse",
    "semantic_thread_audit.py":           "semantic_threads",
    "anion_brain_health.py":              "brain_health",
    "anion_neural_activity.py":           "neural_activity",
    "anion_deep_context.py":              "deep_context",
    "anion_resource_control.py":          "resource_control",
    "anion_triage.py":                    "triage",
    "anion_time_travel.py":               "time_travel",
    "anion_cross_device_pair.py":         "cross_device_pair",
    "anion_cross_device_timeline.py":     "cross_device_timeline",
    "anion_cross_device_settings.py":     "cross_device_settings",
    "anion_cross_device_crypto.py":       "cross_device_crypto",
    "anion_cross_device_dataplane.py":    "cross_device",
    "anion_truth_guard.py":               "truth_guard",
    "anion_db_sanity.py":                 "db_sanity",
    "anion_ui_state.py":                  "ui_state_aggregator",
    "anion_doctor.py":                    "doctor",
    "anion_audit.py":                     "audit",
    "anion_metrics.py":                   "metrics",
    "anion_presence.py":                  "presence",
    "anion_snapshots.py":                 "snapshots",
    "anion_workspace.py":                 "workspace",
    "anion_intent.py":                    "intent",
    "anion_ct.py":                        "ct",
    "anion_agentd.py":                    "agentd",
    "anion_exec.py":                      "exec",
    "anion_sandbox.py":                   "sandbox",
    "anion_capability.py":                "capability",
    "anion_message_bus.py":               "message_bus",
    "anion_job_runner.py":                "job_runner",
    "anion_os_observe.py":                "os_observe",
    "anion_stt.py":                       "stt",
    "anion_guardrail.py":                 "guardrail",
    "anion_cloud_guard.py":               "cloud_guard",
    "ai_policy.py":                       "ai_policy",
    "anion_terminal1.py":                 "anion_terminal",
    "anion_super_terminal.py":            "super_terminal",
    "anion_desktop_actions.py":           "desktop_actions",
    "anion_terminal_phaseT.py":           "anion_terminal",
}

_ASSISTANT_TO_FEATURE = {
    "decision_context.py":                "decision_context",
    "current_work_resolver.py":           "current_work_resolver",
    "pinned_files.py":                    "pinned_files",
    "aria_actions.py":                    "aria_actions",
    "aria_voice.py":                      "aria_voice",
    "aria_tools.py":                      "aria_tools",
    "aria_agentic.py":                    "aria_agentic",
    "aria_scheduler.py":                  "aria_scheduler",
    "reminders.py":                       "reminders",
    "timers.py":                          "timers",
    "todos.py":                           "todos",
    "weather.py":                         "weather",
    "smart_hub.py":                       "smart_hub",
    "suggestions.py":                     "suggestions",
    "suggestions_v2.py":                  "suggestions_v2",
    "model_router.py":                    "model_router",
    "privacy_redactor.py":                "privacy_redactor",
    "tts_router.py":                      "tts_router",
    "voice_pipeline.py":                  "voice_pipeline",
    "companion_orchestrator.py":          "aria_voice",
    "browser_actions.py":                 "browser_actions",
    "first_experience.py":                "first_experience",
    "feedback.py":                        "feedback",
    "wow_engine.py":                      "wow_engine",
    "trust_guard.py":                     "trust_guard",
    "session_metrics.py":                 "session_metrics",
    "memory_activation.py":               "memory_engine",
    "goal_activation.py":                 "goals",
    "anticipation.py":                    "suggestions",
}

_TERMINAL_TO_FEATURE = {
    "history.py":     "terminal_history",
    "streaming.py":   "terminal_streaming",
    "preview.py":     "terminal_preview",
    "continuity.py":  "terminal_continuity",
    "recovery.py":    "terminal_recovery",
    "tools.py":       "anion_terminal",
    "intent.py":      "terminal_intent",
}

# Endpoint → feature mapping uses the URL prefix.
_ENDPOINT_PREFIX_TO_FEATURE = [
    ("/api/aria/agentic",        "aria_agentic"),
    ("/api/aria/tools",          "aria_tools"),
    ("/api/aria/timers",         "timers"),
    ("/api/aria/reminders",      "reminders"),
    ("/api/aria/todos",          "todos"),
    ("/api/aria/state",          "aria_actions"),
    ("/api/aria/trace",          "aria_actions"),
    ("/api/aria/cancel_timer",   "timers"),
    ("/api/aria/cancel_reminder","reminders"),
    ("/api/aria/events",         "aria_actions"),
    ("/api/aria",                "aria_actions"),
    ("/api/companion/voice",     "aria_voice"),
    ("/api/companion/transcribe","stt"),
    ("/api/companion/speak",     "tts_router"),
    ("/api/companion/chat_stream","aria_voice"),
    ("/api/companion/chat",      "aria_voice"),
    ("/api/companion/pin",       "pinned_files"),
    ("/api/companion/unpin",     "pinned_files"),
    ("/api/companion/pinned",    "pinned_files"),
    ("/api/companion/games",     "wow_engine"),
    ("/api/companion/smart_hub", "smart_hub"),
    ("/api/companion/privacy",   "privacy_redactor"),
    ("/api/companion/cloud_health","cloud_guard"),
    ("/api/companion/avatar_state","aria_actions"),
    ("/api/companion/state",     "aria_actions"),
    ("/api/companion/history",   "memory_engine"),
    ("/api/companion/interrupt", "aria_voice"),
    ("/api/companion/model_info","model_router"),
    ("/api/companion",           "aria_actions"),
    ("/api/cross_device/pair",   "cross_device_pair"),
    ("/api/cross_device/discover","cross_device_pair"),
    ("/api/cross_device/timeline","cross_device_timeline"),
    ("/api/cross_device/settings","cross_device_settings"),
    ("/api/cross_device/audit",  "cross_device_settings"),
    ("/api/cross_device/keys",   "cross_device_crypto"),
    ("/api/cross_device/peers",  "cross_device_pair"),
    ("/api/cross_device/peer",   "cross_device_pair"),
    ("/api/cross_device/conflict","cross_device"),
    ("/api/cross_device/events", "cross_device"),
    ("/api/cross_device/pairs",  "cross_device_pair"),
    ("/api/cross_device",        "cross_device"),
    ("/api/brain",               "brain_health"),
    ("/api/thread",              "semantic_threads"),
    ("/api/threads",             "semantic_threads"),
    ("/api/workspace",           "workspace"),
    ("/api/cleanup",             "triage"),
    ("/api/triage",              "triage"),
    ("/api/snapshot",            "time_travel"),
    ("/api/resource",            "resource_control"),
    ("/api/deep_context",        "deep_context"),
    ("/api/plans",               "aria_actions"),
    ("/api/plan/approve",        "aria_actions"),
    ("/api/plan/reject",         "aria_actions"),
    ("/api/policy",              "ai_policy"),
    ("/api/refinement",          "ai_policy"),
    ("/api/feedback",            "feedback"),
    ("/api/validation",          "ai_policy"),
    ("/api/metrics",             "metrics"),
    ("/api/audit",               "audit"),
    ("/api/presence",            "presence"),
    ("/api/awareness",           "current_work_resolver"),
    ("/api/continuity",          "continuity"),
    ("/api/goals",               "goals"),
    ("/api/goal",                "goals"),
    ("/api/memory",              "memory_engine"),
    ("/api/summaries",           "memory_engine"),
    ("/api/events_summaries",    "memory_engine"),
    ("/api/suggestions_v2",      "suggestions_v2"),
    ("/api/suggestions",         "suggestions"),
    ("/api/suggestion",          "suggestions"),
    ("/api/nudge",               "suggestions"),
    ("/api/intent",              "intent"),
    ("/api/jobs",                "job_runner"),
    ("/api/capabilities",        "capability"),
    ("/api/models",              "model_hub"),
    ("/api/activation",          "first_experience"),
    ("/api/anticipation",        "suggestions"),
    ("/api/first_experience",    "first_experience"),
    ("/api/wow",                 "wow_engine"),
    ("/api/ui/snapshot",         "ui_state_aggregator"),
    ("/api/ui/mode",             "ui_state_aggregator"),
    ("/api/ui",                  "ui_state_aggregator"),
    ("/api/system/awareness",    "current_work_resolver"),
    ("/api/system",              "aniond_daemon"),
    ("/api/ping",                "http_bridge"),
    ("/api/chat_stream",         "aria_voice"),
    ("/api/chat",                "aria_voice"),
    ("/api/rpc",                 "aniond_daemon"),
    ("/api/os",                  "os_observe"),
    ("/api/debug",               "http_bridge"),
    ("/api/events/stream",       "neural_activity"),
    ("/api/activity",            "neural_activity"),
    ("/api/ambient_thread",      "current_work_resolver"),
    ("/api/brain_state",         "brain_health"),
    ("/api/thread_changes",      "semantic_threads"),
    ("/api/thread_resume",       "semantic_threads"),
    ("/api/thread_suggestions",  "semantic_threads"),
    ("/api/triage_status",       "triage"),
    ("/api/resource_state",      "resource_control"),
    ("/api/greeting",            "first_experience"),
]

_ENDPOINT_RE = re.compile(r'"(/api/[A-Za-z0-9_/{}\-]+)"')


# ── Discovery ──────────────────────────────────────────────────────────────
def _classify_feature(feature_id: str, has_test: bool, has_module: bool,
                      has_ui: bool) -> str:
    if feature_id in KNOWN_FEATURES:
        return "known"
    if has_test and not has_module and not has_ui:
        return "test-only"
    if has_module or has_ui:
        return "undocumented"
    return "new"


def _file_to_feature_id(path: str) -> str | None:
    base = os.path.basename(path)
    rel = os.path.relpath(path, REPO_ROOT)
    if base in _MODULE_TO_FEATURE:
        return _MODULE_TO_FEATURE[base]
    if "/system/assistant/" in path.replace("\\", "/"):
        if base in _ASSISTANT_TO_FEATURE:
            return _ASSISTANT_TO_FEATURE[base]
    if "/system/anion_term/" in path.replace("\\", "/"):
        if base in _TERMINAL_TO_FEATURE:
            return _TERMINAL_TO_FEATURE[base]
    # Generic fallback: derive an id from the filename.
    if base.startswith("anion_"):
        stem = os.path.splitext(base)[0][len("anion_"):]
        return stem.replace("-", "_")
    if base.endswith(".py") and not base.startswith("test_"):
        return os.path.splitext(base)[0]
    return None


def _scan_python_modules() -> list[dict[str, _t.Any]]:
    rows: list[dict[str, _t.Any]] = []
    seen: set[str] = set()
    targets = [
        SYSTEM_DIR,
        os.path.join(SYSTEM_DIR, "assistant"),
        os.path.join(SYSTEM_DIR, "anion_term"),
    ]
    for root in targets:
        if not os.path.isdir(root):
            continue
        for f in sorted(os.listdir(root)):
            if not f.endswith(".py"):
                continue
            if f.startswith("test_") or f.startswith("debug_"):
                continue
            full = os.path.join(root, f)
            if not os.path.isfile(full):
                continue
            fid = _file_to_feature_id(full)
            if not fid or fid in seen:
                continue
            seen.add(fid)
            rows.append(
                {
                    "feature_id": fid,
                    "name": fid.replace("_", " ").title(),
                    "kind": "python_module",
                    "source_files": [os.path.relpath(full, REPO_ROOT)],
                    "ui_surfaces": [],
                    "backend_modules": [os.path.relpath(full, REPO_ROOT)],
                    "tests_found": [],
                }
            )
    return rows


def _scan_endpoints() -> list[dict[str, _t.Any]]:
    bridge = os.path.join(SYSTEM_DIR, "anion_http_bridge.py")
    out: list[dict[str, _t.Any]] = []
    if not os.path.isfile(bridge):
        return out
    try:
        with open(bridge, encoding="utf-8") as f:
            text = f.read()
    except Exception as e:
        LOG.warning("cannot read http bridge: %s", e)
        return out
    seen = set()
    for m in _ENDPOINT_RE.finditer(text):
        path = m.group(1)
        if path in seen:
            continue
        seen.add(path)
        feature = "http_bridge"
        for prefix, fid in _ENDPOINT_PREFIX_TO_FEATURE:
            if path.startswith(prefix):
                feature = fid
                break
        out.append({"path": path, "feature_id": feature})
    out.sort(key=lambda r: r["path"])
    return out


def _scan_ui_surfaces() -> list[dict[str, _t.Any]]:
    out: list[dict[str, _t.Any]] = []
    pages_dir = os.path.join(UI_SHELL_DIR, "src", "pages")
    if os.path.isdir(pages_dir):
        for f in sorted(os.listdir(pages_dir)):
            if not f.endswith((".tsx", ".jsx")):
                continue
            page_id = os.path.splitext(f)[0]
            out.append(
                {
                    "kind": "page",
                    "id": page_id,
                    "file": os.path.relpath(os.path.join(pages_dir, f), REPO_ROOT),
                    "feature_id": _ui_page_to_feature(page_id),
                }
            )
    components_dir = os.path.join(UI_SHELL_DIR, "src", "components")
    if os.path.isdir(components_dir):
        for r, _, files in os.walk(components_dir):
            for f in sorted(files):
                if not f.endswith((".tsx", ".jsx")):
                    continue
                cid = os.path.splitext(f)[0]
                out.append(
                    {
                        "kind": "component",
                        "id": cid,
                        "file": os.path.relpath(os.path.join(r, f), REPO_ROOT),
                        "feature_id": _ui_component_to_feature(cid),
                    }
                )
    return out


def _ui_page_to_feature(page_id: str) -> str:
    table = {
        "FocusPage": "current_work_resolver",
        "ContinuePage": "continuity",
        "ExplorePage": "semantic_threads",
        "ModelHubPage": "model_hub",
        "ControlPage": "resource_control",
        "ControlPlanePage": "ai_policy",
        "BrainPage": "brain_health",
        "ChatPage": "aria_voice",
        "AriaPage": "aria_voice",
        "DevPage": "doctor",
        "SmartHubPage": "smart_hub",
        "LauncherPage": "first_experience",
    }
    return table.get(page_id, "ui_state_aggregator")


def _ui_component_to_feature(cid: str) -> str:
    table = {
        "ThreadCard": "semantic_threads",
        "GoalCard": "goals",
        "ContinuityCard": "continuity",
        "DevicesPanel": "cross_device",
        "ContinueFromDeviceCard": "cross_device",
        "CrossDeviceConflictModal": "cross_device",
        "NeuralCanvas": "neural_activity",
        "NodeHoverCard": "brain_health",
        "ModelCard": "model_hub",
        "SuggestedActions": "suggestions",
        "AriaTraceCard": "aria_actions",
        "ToolCatalogPanel": "aria_tools",
        "AdvancedResourceMonitor": "resource_control",
        "CommandPalette": "first_experience",
        "FirstRunCinematic": "first_experience",
        "MiniGamesPanel": "wow_engine",
        "SemanticDock": "semantic_threads",
        "CurrentWorkPanel": "current_work_resolver",
        "PresenceAvatar": "presence",
    }
    return table.get(cid, "ui_state_aggregator")


def _scan_services() -> list[dict[str, _t.Any]]:
    """Inspect setup_autostart.sh and the anion CLI for declared services."""
    out: list[dict[str, _t.Any]] = []
    candidates = [
        os.path.join(SYSTEM_DIR, "setup_autostart.sh"),
        os.path.join(REPO_ROOT, "scripts", "anion"),
    ]
    units: set[str] = set()
    for p in candidates:
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                txt = f.read()
        except Exception:
            continue
        for m in re.finditer(r"\b([a-z][a-z0-9\-]+\.service)\b", txt):
            units.add(m.group(1))
    unit_to_feature = {
        "aniond.service":          "aniond_daemon",
        "anion-bridge.service":    "http_bridge",
        "anion-agentd.service":    "agentd",
        "anion-ct.service":        "ct",
        "anion-fs-watch.service":  "semantic_fs",
        "anion-search.service":    "semantic_fs",
        "anion-fuse.service":      "semantic_fuse",
        "anion-semantic.service":  "semantic_threads",
        "ollama.service":          "ollama_routing",
    }
    for u in sorted(units):
        out.append(
            {
                "unit": u,
                "feature_id": unit_to_feature.get(u, u.replace(".service", "").replace("-", "_")),
            }
        )
    return out


def _scan_databases() -> list[dict[str, _t.Any]]:
    out: list[dict[str, _t.Any]] = []
    home = os.path.expanduser("~/.anion")
    if not os.path.isdir(home):
        return out
    for r, dirs, files in os.walk(home):
        # Skip backups and per-test isolation roots so the report stays clean.
        if "backups" in r.split(os.sep):
            continue
        if os.path.basename(r) == "test_runs":
            dirs[:] = []
            continue
        for f in files:
            if f.endswith((".db", ".sqlite", ".sqlite3")):
                full = os.path.join(r, f)
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = -1
                out.append(
                    {
                        "path": os.path.relpath(full, home),
                        "abs_path": full,
                        "size": size,
                    }
                )
    out.sort(key=lambda r: r["path"])
    return out


def _scan_models_registry() -> list[dict[str, _t.Any]]:
    p = os.path.join(SYSTEM_DIR, "models_registry.json")
    if not os.path.isfile(p):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        LOG.warning("cannot read models_registry.json: %s", e)
        return []
    if not isinstance(data, dict):
        return []
    out = []
    roles = data.get("roles") or {}
    if isinstance(roles, dict):
        for role, info in roles.items():
            out.append({"role": role, "info": info})
    elif isinstance(roles, list):
        for entry in roles:
            out.append({"role": entry.get("role"), "info": entry})
    return out


def _scan_aria_actions() -> list[str]:
    """
    Best-effort enumeration of ARIA action IDs from
    `system/assistant/aria_actions.py`. We parse the AST for string
    literals that look like action ids ('reminder', 'timer', etc).
    """
    p = os.path.join(SYSTEM_DIR, "assistant", "aria_actions.py")
    out: set[str] = set()
    if not os.path.isfile(p):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            text = f.read()
    except Exception:
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    candidate_keys = {"action", "kind", "intent_type"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value in candidate_keys \
                        and isinstance(v, ast.Constant) and isinstance(v.value, str):
                    out.add(v.value)
        if isinstance(node, ast.Compare):
            # Capture `intent.get("action") == "reminder"` patterns.
            for comp in node.comparators:
                if isinstance(comp, ast.Constant) and isinstance(comp.value, str) \
                        and 2 <= len(comp.value) <= 30 \
                        and comp.value.isidentifier():
                    out.add(comp.value)
    # Filter to plausible action IDs.
    plausible = {
        "reminder", "timer", "todo", "weather", "open_app", "browser_search",
        "summarize_screen", "read_selected", "dictate", "rewrite",
        "rewrite_selected", "translate", "search", "explain", "screenshot",
        "navigate", "focus", "snapshot", "cleanup", "restore", "policy",
    }
    return sorted(out & plausible)


def _scan_existing_tests() -> list[dict[str, _t.Any]]:
    """Map every test_*.py file to a feature_id by filename heuristic."""
    out: list[dict[str, _t.Any]] = []
    candidates: list[str] = []
    for root in [
        os.path.join(REPO_ROOT, "tests"),
        SYSTEM_DIR,
        REPO_ROOT,
    ]:
        if not os.path.isdir(root):
            continue
        for r, dirs, files in os.walk(root):
            # Skip venvs, caches, node_modules.
            if any(seg in r for seg in (".venv", "__pycache__", "node_modules", ".git")):
                dirs[:] = []
                continue
            for f in files:
                if f.startswith("test_") and f.endswith(".py"):
                    candidates.append(os.path.join(r, f))
    seen = set()
    for path in sorted(candidates):
        if path in seen:
            continue
        seen.add(path)
        feature = _test_filename_to_feature(os.path.basename(path))
        out.append(
            {
                "path": os.path.relpath(path, REPO_ROOT),
                "feature_id": feature,
            }
        )
    # The harness itself counts as test coverage: include each harness
    # module with the features it exercises so the readiness report
    # reflects reality.
    for path, features in _HARNESS_COVERAGE.items():
        for fid in features:
            out.append({
                "path": path,
                "feature_id": fid,
                "kind": "harness",
            })
    return out


# Map harness module → features exercised. Updated whenever a new check
# is added.
_HARNESS_COVERAGE: dict[str, list[str]] = {
    "system/testing/health_checks.py": [
        "doctor", "ollama_routing", "ui_truth_contract", "truth_guard",
        "db_sanity", "aniond_daemon", "http_bridge", "model_router",
        "ui_state_aggregator", "semantic_fuse",
    ],
    "system/testing/ui_contract_tests.py": [
        "ui_truth_contract", "ui_state_aggregator", "current_work_resolver",
        "neural_activity", "model_hub", "smart_hub",
        "semantic_threads", "continuity", "memory_engine",
        "resource_control", "triage", "brain_health", "goals",
        "pinned_files", "suggestions_v2", "cross_device", "doctor",
    ],
    "system/testing/assistant_workflows.py": [
        "decision_context", "aria_actions", "aria_tools",
        "tts_router", "stt", "model_router", "pinned_files",
        "suggestions_v2", "reminders", "timers", "todos",
    ],
    "system/testing/semantic_workflows.py": [
        "semantic_threads", "semantic_fs", "semantic_fuse",
    ],
    "system/testing/safety_tests.py": [
        "aria_actions", "cloud_guard", "privacy_redactor",
        "sandbox", "audit",
    ],
    "system/testing/chaos_tests.py": [
        "ollama_routing", "http_bridge", "aniond_daemon",
        "db_sanity", "cross_device", "model_router",
    ],
    "system/testing/performance_tests.py": [
        "ui_state_aggregator", "suggestions_v2", "semantic_fs",
        "brain_health", "model_router", "metrics",
    ],
    "system/testing/scenario_runner.py": [
        "current_work_resolver", "first_experience", "pinned_files",
        "decision_context", "semantic_fs", "triage", "cross_device",
        "reminders", "timers", "todos", "brain_health",
    ],
}


def _test_filename_to_feature(name: str) -> str:
    name = name.replace(".py", "")
    if not name.startswith("test_"):
        return "unknown"
    body = name[len("test_"):]
    # Specific filename overrides (highest priority).
    table = {
        "aria_actions": "aria_actions",
        "aria_voice": "aria_voice",
        "aria_voice_privacy": "privacy_redactor",
        "aria_voice_multilingual": "aria_voice",
        "aria_agentic": "aria_agentic",
        "aria_browser_actions": "browser_actions",
        "aria_reminders": "reminders",
        "aria_timers": "timers",
        "aria_todos": "todos",
        "aria_scheduler": "aria_scheduler",
        "aria_notifier": "aria_actions",
        "anion_capability": "capability",
        "anion_sandbox": "sandbox",
        "anion_audit": "audit",
        "anion_metrics": "metrics",
        "anion_guardrail": "guardrail",
        "anion_cloud_guard": "cloud_guard",
        "anion_message_bus": "message_bus",
        "anion_job_runner": "job_runner",
        "anion_os_observe": "os_observe",
        "anion_stt": "stt",
        "anion_exec": "exec",
        "anion_snapshots": "snapshots",
        "anion_workspace": "workspace",
        "trust_guard": "trust_guard",
        "voice_pipeline": "voice_pipeline",
        "ai_policy": "ai_policy",
        "summary_leakage_guard": "memory_engine",
        "local_first_invariant": "ai_policy",
        "anion_term_history": "terminal_history",
        "anion_term_streaming": "terminal_streaming",
        "anion_term_preview": "terminal_preview",
        "anion_term_continuity": "terminal_continuity",
        "anion_term_recovery": "terminal_recovery",
        "anion_term_tools": "anion_terminal",
        "anion_term_intent": "terminal_intent",
        "anion_terminal_continuity_wiring": "terminal_continuity",
        "cross_device_pair": "cross_device_pair",
        "cross_device_settings": "cross_device_settings",
        "cross_device_crypto": "cross_device_crypto",
        "cross_device_timeline": "cross_device_timeline",
        "cross_device_http_bridge": "http_bridge",
        "cross_device_http_extras": "http_bridge",
        "cross_device_live": "cross_device",
        "cross_device_transport": "cross_device",
        "anion_cross_device_dataplane": "cross_device",
        "phaseS_semantic_fs": "semantic_fs",
        "phaseS2_thread_quality": "semantic_threads",
        "phaseUIX_layout": "ui_state_aggregator",
        "phaseUIX_animation_contracts": "ui_state_aggregator",
        "phaseUIX_semantic_ux": "semantic_threads",
        "live_ui_no_mock_data": "ui_truth_contract",
        "live_ui_snapshot": "ui_state_aggregator",
        "db_sanity": "db_sanity",
        "pinned_files": "pinned_files",
        "daemon_contract": "aniond_daemon",
        "client": "http_bridge",
        "deep": "deep_context",
        "super": "super_terminal",
        "tt": "time_travel",
        "triage": "triage",
        "intent": "intent",
        "intent_hardened": "intent",
        "phase_model_hub": "model_hub",
        "dynamic_suggestions": "suggestions",
        "suggestion_lifecycle": "suggestions",
        "final_decision_context": "decision_context",
        "final_goal_activation": "goals",
        "final_local_ai_activation": "model_router",
        "final_memory_activation": "memory_engine",
        "final_suggestions_goal_memory": "suggestions",
        "user_simulations": "aria_voice",
        "ui_phases": "ui_state_aggregator",
        "plugin_sandbox_lite": "sandbox",
        "hardening": "guardrail",
        "pipeline": "semantic_fs",
        "phaseAVATAR_smart_hub": "smart_hub",
        "phaseAVATAR_language": "aria_voice",
        "phaseAVATAR_games": "wow_engine",
        "phaseAVATAR_state": "wow_engine",
        "phaseG_desktop_ownership": "desktop_actions",
        "phaseT_terminal": "anion_terminal",
        "phaseT_new": "anion_terminal",
        "phaseJ_actions": "aria_actions",
        "phaseJ_context": "decision_context",
        "phaseJ_live_assistant": "aria_voice",
        "phaseJ_model_router": "model_router",
        "phaseJ_privacy": "privacy_redactor",
        "phaseJ_voice": "aria_voice",
        "phaseK_context": "deep_context",
        "phaseK_resource": "resource_control",
        "phaseK_triage": "triage",
        "phaseK_time_travel": "time_travel",
        "phaseK_integration": "deep_context",
        "phaseHpp": "aria_actions",
        "phaseH": "aria_actions",
        "phaseR": "ai_policy",
        "phase_model_hub": "model_hub",
        "phaseCx_cross_device": "cross_device",
    }
    if body in table:
        return table[body]
    # visibility_<x> tests map to the visibility surface of <x>.
    if body.startswith("visibility_"):
        sub = body[len("visibility_"):]
        sub_map = {
            "decision_context": "decision_context",
            "current_work":     "current_work_resolver",
            "pinned_files":     "pinned_files",
            "continue_summaries":"continuity",
            "threads":          "semantic_threads",
            "goals_memory":     "goals",
            "models":           "model_hub",
            "brain":            "brain_health",
            "control":          "resource_control",
            "feedback":         "feedback",
        }
        return sub_map.get(sub, "ui_truth_contract")

    # Phase prefixes — sweep what's left.
    if body.startswith("phaseAVATAR"):
        return "wow_engine"
    if body.startswith("phaseJ"):
        return "aria_voice"
    if body.startswith("phaseK"):
        return "deep_context"
    if body.startswith("phaseR"):
        return "ai_policy"
    if body.startswith("phaseS"):
        return "semantic_fs"
    if body.startswith("phaseUIX"):
        return "ui_state_aggregator"
    if body.startswith("phaseHpp") or body.startswith("phaseH"):
        return "aria_actions"
    if body.startswith("phaseT"):
        return "anion_terminal"
    if body.startswith("phaseCx"):
        return "cross_device"
    if body.startswith("phaseE") or body.startswith("phaseF") \
            or body.startswith("phaseG"):
        return "aria_actions"
    if body.startswith("phaseB") or body.startswith("phaseC") \
            or body.startswith("phaseD") or body.startswith("phaseA"):
        return "aniond_daemon"
    if body.startswith("phase"):
        # Numeric phase tests — the early phases exercised the daemon
        # and IPC contract; later ones the assistant.
        digit = "".join(ch for ch in body if ch.isdigit())
        if digit:
            n = int(digit[:2]) if len(digit) >= 2 else int(digit)
            if n <= 4:
                return "aniond_daemon"
            if n <= 8:
                return "http_bridge"
            if n <= 10:
                return "intent"
            if n <= 12:
                return "presence"
            if n == 13:
                return "presence"
            if n == 14:
                return "memory_engine"
        return "aniond_daemon"
    if "_ai_policy_migration" in body:
        return body.replace("_ai_policy_migration", "")
    return body


# ── Public API ────────────────────────────────────────────────────────────
def discover(ctx: HarnessContext | None = None) -> dict[str, _t.Any]:
    """Run the full discovery pass and write the four JSON manifests."""

    modules = _scan_python_modules()
    endpoints = _scan_endpoints()
    ui_surfaces = _scan_ui_surfaces()
    services = _scan_services()
    databases = _scan_databases()
    models = _scan_models_registry()
    aria_actions = _scan_aria_actions()
    existing_tests = _scan_existing_tests()

    # Build the unified feature catalogue.
    feature_index: dict[str, dict[str, _t.Any]] = {}

    def _ensure(fid: str) -> dict[str, _t.Any]:
        if fid not in feature_index:
            feature_index[fid] = {
                "feature_id": fid,
                "name": fid.replace("_", " ").title(),
                "source_files": [],
                "ui_surfaces": [],
                "backend_modules": [],
                "endpoints": [],
                "tests_found": [],
                "services": [],
                "criticality": KNOWN_FEATURES.get(fid, {}).get("criticality", "medium"),
            }
        return feature_index[fid]

    for m in modules:
        f = _ensure(m["feature_id"])
        f["backend_modules"].extend(m["backend_modules"])
        f["source_files"].extend(m["source_files"])

    for ep in endpoints:
        f = _ensure(ep["feature_id"])
        f["endpoints"].append(ep["path"])

    for ui in ui_surfaces:
        f = _ensure(ui["feature_id"])
        f["ui_surfaces"].append({"kind": ui["kind"], "id": ui["id"]})

    for s in services:
        f = _ensure(s["feature_id"])
        f["services"].append(s["unit"])

    for t in existing_tests:
        f = _ensure(t["feature_id"])
        f["tests_found"].append(t["path"])

    # Inject any KNOWN feature that wasn't found by scanning so the
    # registry can flag it as missing.
    for fid in KNOWN_FEATURES:
        _ensure(fid)

    # Decide the discovery status for each feature.
    features_out: list[dict[str, _t.Any]] = []
    for fid, f in sorted(feature_index.items()):
        f["status"] = _classify_feature(
            fid,
            has_test=bool(f["tests_found"]),
            has_module=bool(f["backend_modules"]),
            has_ui=bool(f["ui_surfaces"]),
        )
        f["requires_test"] = (
            f["criticality"] in ("critical", "high")
            or f["status"] in ("undocumented", "new")
        )
        # Deduplicate.
        f["backend_modules"] = sorted(set(f["backend_modules"]))
        f["source_files"] = sorted(set(f["source_files"]))
        f["endpoints"] = sorted(set(f["endpoints"]))
        f["tests_found"] = sorted(set(f["tests_found"]))
        f["services"] = sorted(set(f["services"]))
        features_out.append(f)

    bundle = {
        "features": features_out,
        "endpoints": endpoints,
        "ui_surfaces": ui_surfaces,
        "services": services,
        "databases": databases,
        "models_registry": models,
        "aria_actions": aria_actions,
        "existing_tests": existing_tests,
        "summary": {
            "feature_count": len(features_out),
            "endpoint_count": len(endpoints),
            "ui_surface_count": len(ui_surfaces),
            "service_count": len(services),
            "database_count": len(databases),
            "test_count": len(existing_tests),
            "aria_action_count": len(aria_actions),
        },
    }

    if ctx is not None:
        _write_manifests(ctx, bundle)

    return bundle


def _write_manifests(ctx: HarnessContext, bundle: dict[str, _t.Any]) -> None:
    """Persist the four required JSON manifests for downstream tools."""
    files = {
        "discovered_features.json": {"features": bundle["features"],
                                     "summary": bundle["summary"]},
        "discovered_endpoints.json": {"endpoints": bundle["endpoints"]},
        "discovered_ui_surfaces.json": {"ui_surfaces": bundle["ui_surfaces"]},
        "discovered_services.json": {"services": bundle["services"],
                                     "databases": bundle["databases"],
                                     "models_registry": bundle["models_registry"],
                                     "aria_actions": bundle["aria_actions"]},
    }
    for name, data in files.items():
        path = os.path.join(ctx.test_root, name)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=True, default=str)
        except Exception as e:
            LOG.warning("cannot write %s: %s", path, e)


__all__ = ["discover", "KNOWN_FEATURES"]
