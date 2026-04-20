#!/usr/bin/env python3
"""
Anion Phase 8A: D-Bus Integration Bridge

Lightweight async wrapper around all Anion D-Bus services.
Provides lazy connection, auto-reconnect, and JSON-parsed results.
Used by the QML backend to avoid direct pydbus calls.

Services:
  - org.anion.v1.Search
  - org.anion.v1.Context
  - org.anion.v1.Intent
  - org.anion.v1.Workspace
  - org.anion.v1.Devices
  - org.anion.v1.Sync
  - org.anion.v1.Coordinator
  - org.anion.v1.Memory
"""

import json
import time
import threading
from typing import Any, Dict, List, Optional

try:
    from pydbus import SessionBus
    HAS_PYDBUS = True
except ImportError:
    HAS_PYDBUS = False

# ─── Service Names ───

SERVICES = {
    "search":      "org.anion.v1.Search",
    "context":     "org.anion.v1.Context",
    "intent":      "org.anion.v1.Intent",
    "workspace":   "org.anion.v1.Workspace",
    "devices":     "org.anion.v1.Devices",
    "sync":        "org.anion.v1.Sync",
    "coordinator": "org.anion.v1.Coordinator",
    "memory":      "org.anion.v1.Memory",
    "clipboard_sync": "org.anion.v1.ClipboardSync",
    "triage":      "org.anion.v1.Triage",
    "semantic_ux": "org.anion.v1.SemanticUX",
}


class DBusBridge:
    """
    Thread-safe D-Bus proxy cache with lazy connect and auto-reconnect.

    Usage:
        bridge = DBusBridge()
        results = bridge.search("my query", limit=10)
        ws = bridge.get_active_workspace()
    """

    def __init__(self):
        self._bus = None
        self._proxies: Dict[str, Any] = {}
        self._lock = threading.Lock()
        self._last_connect_attempt: Dict[str, float] = {}
        self._reconnect_cooldown = 5.0  # seconds

    def _get_bus(self):
        if not HAS_PYDBUS:
            return None
        if self._bus is None:
            try:
                self._bus = SessionBus()
            except Exception:
                self._bus = None
        return self._bus

    def _get_proxy(self, key: str):
        """Get or create a proxy for the given service key."""
        bus = self._get_bus()
        if bus is None:
            return None

        with self._lock:
            # Return cached proxy if available
            if key in self._proxies:
                return self._proxies[key]

            # Rate-limit reconnect attempts
            now = time.time()
            last = self._last_connect_attempt.get(key, 0)
            if now - last < self._reconnect_cooldown:
                return None

            self._last_connect_attempt[key] = now
            svc_name = SERVICES.get(key)
            if not svc_name:
                return None

            try:
                proxy = bus.get(svc_name)
                self._proxies[key] = proxy
                return proxy
            except Exception:
                self._proxies.pop(key, None)
                return None

    def _invalidate(self, key: str):
        """Remove cached proxy to force reconnect on next call."""
        with self._lock:
            self._proxies.pop(key, None)

    def _safe_json(self, raw: str) -> Any:
        """Parse a JSON string, returning empty dict/list on failure."""
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}

    # ─── Search ───

    def search(self, query: str, limit: int = 10) -> List[Dict]:
        proxy = self._get_proxy("search")
        if not proxy:
            return []
        try:
            raw = proxy.Search(query, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("search")
            return []

    def similar(self, file_path: str, limit: int = 5) -> List[Dict]:
        proxy = self._get_proxy("search")
        if not proxy:
            return []
        try:
            raw = proxy.Similar(file_path, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("search")
            return []

    # ─── Context ───

    def get_recent_contexts(self, limit: int = 10, since_ts: str = "") -> List[Dict]:
        proxy = self._get_proxy("context")
        if not proxy:
            return []
        try:
            raw = proxy.GetRecentContexts(limit, since_ts)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("context")
            return []

    def get_context_by_id(self, snapshot_id: int) -> Dict:
        proxy = self._get_proxy("context")
        if not proxy:
            return {}
        try:
            raw = proxy.GetContextById(snapshot_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("context")
            return {}

    def search_contextual(self, query: str, limit: int = 10) -> List[Dict]:
        proxy = self._get_proxy("context")
        if not proxy:
            return []
        try:
            raw = proxy.SearchContextual(query, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("context")
            return []

    def create_snapshot(self, reason: str = "manual") -> Dict:
        proxy = self._get_proxy("context")
        if not proxy:
            return {"error": "Context service unavailable"}
        try:
            raw = proxy.CreateSnapshot(reason)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("context")
            return {"error": str(e)}

    # ─── Intent ───

    def create_plan(self, query: str) -> Dict:
        proxy = self._get_proxy("intent")
        if not proxy:
            return {"error": "Intent service unavailable"}
        try:
            raw = proxy.CreatePlan(query)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("intent")
            return {"error": str(e)}

    def approve_plan(self, plan_id: str) -> bool:
        proxy = self._get_proxy("intent")
        if not proxy:
            return False
        try:
            return proxy.ApprovePlan(plan_id)
        except Exception:
            self._invalidate("intent")
            return False

    def execute_plan(self, plan_id: str) -> bool:
        proxy = self._get_proxy("intent")
        if not proxy:
            return False
        try:
            return proxy.ExecutePlan(plan_id)
        except Exception:
            self._invalidate("intent")
            return False

    def cancel_plan(self, plan_id: str) -> bool:
        proxy = self._get_proxy("intent")
        if not proxy:
            return False
        try:
            return proxy.CancelPlan(plan_id)
        except Exception:
            self._invalidate("intent")
            return False

    def get_plan_status(self, plan_id: str) -> Dict:
        proxy = self._get_proxy("intent")
        if not proxy:
            return {}
        try:
            raw = proxy.GetPlanStatus(plan_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("intent")
            return {}

    def explain_action(self, action_id: str) -> Dict:
        proxy = self._get_proxy("intent")
        if not proxy:
            return {"error": "Intent service unavailable"}
        try:
            raw = proxy.ExplainAction(action_id)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("intent")
            return {"error": str(e)}

    def rollback_action(self, action_id: str) -> Dict:
        proxy = self._get_proxy("intent")
        if not proxy:
            return {"error": "Intent service unavailable"}
        try:
            raw = proxy.RollbackAction(action_id)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("intent")
            return {"error": str(e)}

    # ─── Workspace ───

    def list_workspaces(self) -> List[Dict]:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return []
        try:
            raw = proxy.ListWorkspaces()
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("workspace")
            return []

    def get_workspace(self, ws_id: int) -> Dict:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return {}
        try:
            raw = proxy.GetWorkspace(ws_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("workspace")
            return {}

    def get_active_workspace(self) -> Dict:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return {}
        try:
            raw = proxy.GetActiveWorkspace()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("workspace")
            return {}

    def resume_workspace(self, ws_id: int) -> Dict:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return {"error": "Workspace service unavailable"}
        try:
            raw = proxy.ResumeWorkspace(ws_id)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("workspace")
            return {"error": str(e)}

    def preview_workspace(self, ws_id: int) -> Dict:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return {}
        try:
            raw = proxy.PreviewWorkspace(ws_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("workspace")
            return {}

    def pin_workspace(self, ws_id: int) -> bool:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return False
        try:
            return proxy.PinWorkspace(ws_id)
        except Exception:
            self._invalidate("workspace")
            return False

    def unpin_workspace(self) -> bool:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return False
        try:
            return proxy.UnpinWorkspace()
        except Exception:
            self._invalidate("workspace")
            return False

    def get_workspace_history(self, ws_id: int, limit: int = 20) -> List[Dict]:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return []
        try:
            raw = proxy.GetWorkspaceHistory(ws_id, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("workspace")
            return []

    def detect_workspaces(self) -> List[Dict]:
        proxy = self._get_proxy("workspace")
        if not proxy:
            return []
        try:
            raw = proxy.DetectWorkspaces()
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("workspace")
            return []

    # ─── Coordinator ───

    def get_system_state(self) -> Dict:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return {}
        try:
            raw = proxy.GetSystemState()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("coordinator")
            return {}

    def get_system_health(self) -> Dict:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return {}
        try:
            raw = proxy.GetSystemHealth()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("coordinator")
            return {}

    def get_perf_report(self) -> Dict:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return {}
        try:
            raw = proxy.GetPerfReport()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("coordinator")
            return {}

    def get_behavior_state(self) -> Dict:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return {}
        try:
            raw = proxy.GetBehaviorState()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("coordinator")
            return {}

    def get_suggestions(self, limit: int = 10) -> List[Dict]:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return []
        try:
            raw = proxy.GetSuggestions(limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("coordinator")
            return []

    def coordinator_tick(self) -> Dict:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return {}
        try:
            raw = proxy.Tick()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("coordinator")
            return {}

    # ─── Devices ───

    def list_devices(self) -> List[Dict]:
        proxy = self._get_proxy("devices")
        if not proxy:
            return []
        try:
            raw = proxy.ListDevices()
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("devices")
            return []

    # ─── Sync ───

    def get_sync_status(self) -> Dict:
        proxy = self._get_proxy("sync")
        if not proxy:
            return {}
        try:
            raw = proxy.GetSyncStatus()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("sync")
            return {}

    # ─── Memory ───

    def get_relevant_facts(self, query: str, limit: int = 5) -> List[Dict]:
        proxy = self._get_proxy("memory")
        if not proxy:
            return []
        try:
            raw = proxy.GetRelevantFacts(query, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("memory")
            return []

    def list_facts(self, fact_type: str = "", limit: int = 20) -> List[Dict]:
        proxy = self._get_proxy("memory")
        if not proxy:
            return []
        try:
            raw = proxy.ListFacts(fact_type, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("memory")
            return []

    def derive_facts(self) -> List[Dict]:
        proxy = self._get_proxy("memory")
        if not proxy:
            return []
        try:
            raw = proxy.DeriveFacts()
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("memory")
            return []

    def touch_fact(self, fact_id: int) -> bool:
        proxy = self._get_proxy("memory")
        if not proxy:
            return False
        try:
            return proxy.TouchFact(fact_id)
        except Exception:
            self._invalidate("memory")
            return False

    def apply_decay(self, max_age_days: int = 30) -> int:
        proxy = self._get_proxy("memory")
        if not proxy:
            return 0
        try:
            return proxy.ApplyDecay(max_age_days)
        except Exception:
            self._invalidate("memory")
            return 0

    # ─── Coordinator (Phase 8B) ───

    def get_scored_suggestions(self, limit: int = 10) -> List[Dict]:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return []
        try:
            raw = proxy.GetScoredSuggestions(limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("coordinator")
            return []

    def dismiss_suggestion(self, suggestion_id: str, suggestion_type: str, action: str = "dismissed") -> bool:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return False
        try:
            return proxy.DismissSuggestion(suggestion_id, suggestion_type, action)
        except Exception:
            self._invalidate("coordinator")
            return False

    def accept_suggestion(self, suggestion_id: str, suggestion_type: str) -> bool:
        proxy = self._get_proxy("coordinator")
        if not proxy:
            return False
        try:
            return proxy.AcceptSuggestion(suggestion_id, suggestion_type)
        except Exception:
            self._invalidate("coordinator")
            return False

    # ─── Utility ───

    def is_available(self, key: str) -> bool:
        """Check if a specific service is reachable."""
        return self._get_proxy(key) is not None

    def available_services(self) -> List[str]:
        """Return a list of service keys that are currently reachable."""
        return [k for k in SERVICES if self.is_available(k)]

    # ─── Phase 9: Sync Debug & Observability ───

    def get_sync_debug(self) -> Dict:
        proxy = self._get_proxy("sync")
        if not proxy:
            return {}
        try:
            raw = proxy.GetSyncDebug()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("sync")
            return {}

    def get_conflict_log(self, limit: int = 20) -> List[Dict]:
        proxy = self._get_proxy("sync")
        if not proxy:
            return []
        try:
            raw = proxy.GetConflictLog(limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("sync")
            return []

    def get_sync_cursor(self, device_id: str) -> Dict:
        proxy = self._get_proxy("sync")
        if not proxy:
            return {}
        try:
            raw = proxy.GetSyncCursor(device_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("sync")
            return {}

    def force_resync(self, device_id: str, category: str) -> Dict:
        proxy = self._get_proxy("sync")
        if not proxy:
            return {"error": "Sync service unavailable"}
        try:
            raw = proxy.ForceResync(device_id, category)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("sync")
            return {"error": str(e)}

    # ─── Phase 9: Clipboard History ───

    def get_clipboard_history(self, device_id: str, limit: int = 20) -> List[Dict]:
        proxy = self._get_proxy("clipboard_sync")
        if not proxy:
            return []
        try:
            raw = proxy.GetClipboardHistory(device_id, limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("clipboard_sync")
            return []

    def get_all_clipboard_history(self, limit: int = 50) -> List[Dict]:
        proxy = self._get_proxy("clipboard_sync")
        if not proxy:
            return []
        try:
            raw = proxy.GetAllClipboardHistory(limit)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("clipboard_sync")
            return []

    def set_max_size(self, max_size: int) -> bool:
        proxy = self._get_proxy("clipboard_sync")
        if not proxy:
            return False
        try:
            return proxy.SetMaxSize(max_size)
        except Exception:
            self._invalidate("clipboard_sync")
            return False

    # ─── Phase 9: Device Trust & Category Controls ───

    def set_trust_level(self, device_id: str, level: int) -> bool:
        proxy = self._get_proxy("devices")
        if not proxy:
            return False
        try:
            return proxy.SetTrustLevel(device_id, level)
        except Exception:
            self._invalidate("devices")
            return False

    def limit_device(self, device_id: str) -> bool:
        proxy = self._get_proxy("devices")
        if not proxy:
            return False
        try:
            return proxy.LimitDevice(device_id)
        except Exception:
            self._invalidate("devices")
            return False

    def get_device_sync_categories(self, device_id: str) -> Dict:
        proxy = self._get_proxy("devices")
        if not proxy:
            return {}
        try:
            raw = proxy.GetDeviceSyncCategories(device_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("devices")
            return {}

    def set_device_sync_categories(self, device_id: str, categories_json: str) -> bool:
        proxy = self._get_proxy("devices")
        if not proxy:
            return False
        try:
            return proxy.SetDeviceSyncCategories(device_id, categories_json)
        except Exception:
            self._invalidate("devices")
            return False

    # ─── Phase 10: Triage & Maintenance ───

    def start_triage_scan(self, paths: List[str] = None) -> List[Dict]:
        proxy = self._get_proxy("triage")
        if not proxy:
            return []
        try:
            raw = proxy.StartScan(json.dumps(paths or []))
            result = self._safe_json(raw)
            return result if isinstance(result, list) else [result]
        except Exception:
            self._invalidate("triage")
            return []

    def get_duplicates(self, paths: List[str] = None) -> Dict:
        proxy = self._get_proxy("triage")
        if not proxy:
            return {}
        try:
            raw = proxy.GetDuplicates(json.dumps(paths or []))
            return self._safe_json(raw)
        except Exception:
            self._invalidate("triage")
            return {}

    def get_near_duplicates(self, paths: List[str] = None) -> List:
        proxy = self._get_proxy("triage")
        if not proxy:
            return []
        try:
            raw = proxy.GetNearDuplicates(json.dumps(paths or []))
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("triage")
            return []

    def get_cleanup_suggestions(self, paths: List[str] = None) -> List[Dict]:
        proxy = self._get_proxy("triage")
        if not proxy:
            return []
        try:
            raw = proxy.GetCleanupSuggestions(json.dumps(paths or []))
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("triage")
            return []

    def resolve_duplicates(self, group: List[str], strategy: str = "keep_newest") -> Dict:
        proxy = self._get_proxy("triage")
        if not proxy:
            return {"error": "Triage service unavailable"}
        try:
            raw = proxy.ResolveDuplicates(json.dumps(group), strategy)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("triage")
            return {"error": str(e)}

    def list_trash(self, days: int = 30) -> List[Dict]:
        proxy = self._get_proxy("triage")
        if not proxy:
            return []
        try:
            raw = proxy.ListTrash(days)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("triage")
            return []

    def restore_from_trash(self, action_id: int) -> Dict:
        proxy = self._get_proxy("triage")
        if not proxy:
            return {"error": "Triage service unavailable"}
        try:
            raw = proxy.RestoreFromTrash(action_id)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("triage")
            return {"error": str(e)}

    def undo_triage_action(self, action_id: int) -> Dict:
        proxy = self._get_proxy("triage")
        if not proxy:
            return {"error": "Triage service unavailable"}
        try:
            raw = proxy.UndoAction(action_id)
            return self._safe_json(raw)
        except Exception as e:
            self._invalidate("triage")
            return {"error": str(e)}

    def list_triage_actions(self, limit: int = 50, status: str = "") -> List[Dict]:
        proxy = self._get_proxy("triage")
        if not proxy:
            return []
        try:
            raw = proxy.ListActions(limit, status)
            result = self._safe_json(raw)
            return result if isinstance(result, list) else []
        except Exception:
            self._invalidate("triage")
            return []

    def get_triage_config(self) -> Dict:
        proxy = self._get_proxy("triage")
        if not proxy:
            return {}
        try:
            raw = proxy.GetConfig()
            return self._safe_json(raw)
        except Exception:
            self._invalidate("triage")
            return {}

    def set_triage_config(self, config: Dict) -> bool:
        proxy = self._get_proxy("triage")
        if not proxy:
            return False
        try:
            return proxy.SetConfig(json.dumps(config))
        except Exception:
            self._invalidate("triage")
            return False

    # ─── Phase 10: Semantic UX ───

    def get_related_files(self, context_path: str, workspace_id: int, k: int = 10) -> Dict:
        proxy = self._get_proxy("semantic_ux")
        if not proxy:
            return {}
        try:
            raw = proxy.GetRelatedFiles(context_path, workspace_id, k)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("semantic_ux")
            return {}

    def get_context_view(self, workspace_id: int) -> Dict:
        proxy = self._get_proxy("semantic_ux")
        if not proxy:
            return {}
        try:
            raw = proxy.GetContextView(workspace_id)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("semantic_ux")
            return {}

    def semantic_query(self, action: str, target: str, k: int = 10) -> Dict:
        proxy = self._get_proxy("semantic_ux")
        if not proxy:
            return {}
        try:
            raw = proxy.SemanticQuery(action, target, k)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("semantic_ux")
            return {}

    def assistant_query(self, command: str, args: Dict) -> Dict:
        proxy = self._get_proxy("semantic_ux")
        if not proxy:
            return {}
        try:
            raw = proxy.AssistantQuery(command, json.dumps(args))
            return self._safe_json(raw)
        except Exception:
            self._invalidate("semantic_ux")
            return {}

    def get_workspace_suggestions(self, workspace_id: int, k: int = 5) -> Dict:
        proxy = self._get_proxy("semantic_ux")
        if not proxy:
            return {}
        try:
            raw = proxy.GetWorkspaceSuggestions(workspace_id, k)
            return self._safe_json(raw)
        except Exception:
            self._invalidate("semantic_ux")
            return {}

    def invalidate_semantic_cache(self, context_path: str = "", workspace_id: int = 0) -> bool:
        proxy = self._get_proxy("semantic_ux")
        if not proxy:
            return False
        try:
            proxy.InvalidateCache(context_path, workspace_id)
            return True
        except Exception:
            self._invalidate("semantic_ux")
            return False


