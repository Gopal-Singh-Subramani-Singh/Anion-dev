/* ═══════════════════════════════════════════════════════
   Phase LIVE-UI API Layer — Real-Time Product Binding
   ═══════════════════════════════════════════════════════
   
   All mock/demo data has been REMOVED.
   Every function returns real backend data or clean empty states.
*/

import {
  AmbientState, Anticipation, Suggestion, FirstExperience,
  SuggestionV2, FeedbackStats, SemanticThread, Goal,
  ContinuityEntry, CurrentWork, ContextSnapshot,
  CrossDeviceState, ResourceState, WorkspaceInfo,
  CrossDevicePeer, CrossDevicePairFlow,
  CrossDevicePeersResponse, CrossDevicePairsResponse,
  CrossDeviceTimelineEvent, CrossDeviceTimelineResponse,
} from "./types";

// Single source of truth for the backend daemon URL.
// Override at build time via VITE_API_BASE if needed.
export const API_BASE: string =
  (import.meta as any)?.env?.VITE_API_BASE || "http://127.0.0.1:9120";

// Legacy alias used inside this module.
const HTTP_BASE = API_BASE;

// ─── Helper ───
async function apiFetch<T>(path: string, fallback: T): Promise<T> {
  try {
    const res = await fetch(`${HTTP_BASE}${path}`);
    const json = await res.json();
    if (json.ok) return json.data as T;
  } catch (e) {
    console.debug(`[api] ${path} failed:`, e);
  }
  return fallback;
}

async function apiPost<T>(path: string, body: any, fallback: T): Promise<T> {
  try {
    const res = await fetch(`${HTTP_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const json = await res.json();
    if (json.ok) return json.data as T;
  } catch (e) {
    console.debug(`[api] POST ${path} failed:`, e);
  }
  return fallback;
}

// ═══════════════════════════════════════════════════════
// Phase LIVE-UI: Unified Snapshot
// ═══════════════════════════════════════════════════════

export interface UISnapshot {
  status: "ready" | "warming_up" | "degraded" | "down";
  timestamp: string;
  ui_mode: "production" | "developer" | "demo";
  current_work: any;
  focus: any;
  continue: any;
  explore: any;
  control: any;
  models: any;
  brain: any;
  suggestions: any[];
  cross_device: any;
  system: any;
}

export async function getUISnapshot(): Promise<UISnapshot | null> {
  return apiFetch<UISnapshot | null>("/api/ui/snapshot", null);
}

export async function getUIMode(): Promise<{ ui_mode: string; brain_demo_mode: boolean }> {
  return apiFetch("/api/ui/mode", { ui_mode: "production", brain_demo_mode: false });
}

export async function setUIMode(mode: string): Promise<boolean> {
  const data = await apiPost<any>("/api/ui/mode", { ui_mode: mode }, null);
  return !!data;
}

// ═══════════════════════════════════════════════════════
// Phase LIVE-UI: Event Stream (SSE)
// ═══════════════════════════════════════════════════════

export type UIEventType =
  | "connected"
  | "current_work_changed"
  | "suggestions_changed"
  | "thread_updated"
  | "memory_updated"
  | "goal_updated"
  | "cross_device_updated"
  | "resource_state_changed"
  | "snapshot_created"
  | "triage_updated"
  | "model_state_changed"
  | "brain_pulse"
  | "service_health_changed"
  | "context_changed"
  | "wake_word_detected"
  | "heartbeat";

export function connectEventStream(
  onEvent: (type: UIEventType, data: any) => void,
  onError?: (err: Event) => void,
): EventSource {
  const es = new EventSource(`${HTTP_BASE}/api/events/stream`);

  // Listen for all event types
  const eventTypes: UIEventType[] = [
    "connected", "current_work_changed", "suggestions_changed",
    "thread_updated", "memory_updated", "goal_updated",
    "cross_device_updated", "resource_state_changed",
    "snapshot_created", "triage_updated", "model_state_changed",
    "brain_pulse", "service_health_changed", "context_changed", "heartbeat",
    "wake_word_detected",
  ];

  for (const type of eventTypes) {
    es.addEventListener(type, (event: MessageEvent) => {
      try {
        const data = JSON.parse(event.data);
        onEvent(type, data);
      } catch {
        onEvent(type, {});
      }
    });
  }

  if (onError) {
    es.onerror = onError;
  }

  return es;
}

// ═══════════════════════════════════════════════════════
// Existing APIs (preserved)
// ═══════════════════════════════════════════════════════

export async function getGreeting(): Promise<string> {
  const data = await apiFetch<{ greeting?: string }>("/api/greeting", {});
  return data?.greeting || "Ready when you are.";
}

export async function getOnboardingState(): Promise<{ state: any; should_show: boolean }> {
  return apiFetch<{ state: any; should_show: boolean }>("/api/onboarding/state", { state: {}, should_show: true });
}

export async function markWelcomeSeen(): Promise<boolean> {
  const res = await apiPost<any>("/api/onboarding/mark_seen", {}, null);
  return !!res;
}

export async function resetOnboarding(): Promise<boolean> {
  const res = await apiPost<any>("/api/onboarding/reset", {}, null);
  return !!res;
}

// ── Pomodoro API ──
export async function getPomodoroStatus(): Promise<any> {
  return apiFetch<any>("/api/pomodoro/status", {});
}
export async function startPomodoro(config?: any): Promise<any> {
  return apiPost<any>("/api/pomodoro/start", { config }, {});
}
export async function pausePomodoro(): Promise<any> {
  return apiPost<any>("/api/pomodoro/pause", {}, {});
}
export async function resumePomodoro(): Promise<any> {
  return apiPost<any>("/api/pomodoro/resume", {}, {});
}
export async function resetPomodoro(): Promise<any> {
  return apiPost<any>("/api/pomodoro/reset", {}, {});
}
export async function skipPomodoroPhase(): Promise<any> {
  return apiPost<any>("/api/pomodoro/skip", {}, {});
}

// ── Media Player API ──
export async function getMediaStatus(): Promise<any> {
  return apiFetch<any>("/api/media/status", {});
}
export async function playMedia(): Promise<any> {
  return apiPost<any>("/api/media/play", {}, {});
}
export async function pauseMedia(): Promise<any> {
  return apiPost<any>("/api/media/pause", {}, {});
}
export async function nextMedia(): Promise<any> {
  return apiPost<any>("/api/media/next", {}, {});
}
export async function previousMedia(): Promise<any> {
  return apiPost<any>("/api/media/previous", {}, {});
}
export async function openMediaPlaylist(provider: string, url: string): Promise<any> {
  return apiPost<any>("/api/media/open", { provider, url }, {});
}

export async function syncMediaState(timestamp: number): Promise<any> {
  return apiPost<any>("/api/media/sync_state", { timestamp }, {});
}

export async function getAmbientState(): Promise<AmbientState | null> {
  return apiFetch<AmbientState | null>("/api/presence", null);
}

export async function getSuggestions(): Promise<Suggestion | null> {
  const data = await apiFetch<{ suggestion?: Suggestion }>("/api/suggestions", {});
  return data?.suggestion || null;
}

export async function getAnticipation(): Promise<Anticipation | null> {
  const data = await apiFetch<{ anticipation?: Anticipation }>("/api/anticipation", {});
  return data?.anticipation || null;
}

export async function sendAssistantRequest(input: string): Promise<string> {
  const data = await apiPost<{ response?: string }>("/api/chat", { input, source: "launcher" }, {});
  return data?.response || "";
}

export async function approvePlan(planId: string): Promise<boolean> {
  const data = await apiPost<any>("/api/plan/approve", { plan_id: planId }, null);
  return !!data;
}

export async function cancelPlan(planId: string): Promise<boolean> {
  const data = await apiPost<any>("/api/plan/reject", { plan_id: planId }, null);
  return !!data;
}

export async function getFirstExperience(): Promise<FirstExperience | null> {
  return apiFetch<FirstExperience | null>("/api/first_experience", null);
}

export async function getSuggestionV2(): Promise<SuggestionV2 | null> {
  const data = await apiFetch<{ suggestion?: SuggestionV2 }>("/api/suggestions_v2", {});
  return data?.suggestion || null;
}

export async function recordFeedback(
  action: "shown" | "clicked" | "ignored" | "executed",
  contentType: string, label: string,
  eventId?: string, source?: string,
): Promise<string | null> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/feedback/record`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, content_type: contentType, label, event_id: eventId, source }),
    });
    const json = await res.json();
    if (json.ok && action === "shown") return json.data?.event_id;
    return eventId || null;
  } catch (e) { }
  return null;
}

export async function getFeedbackStats(): Promise<FeedbackStats | null> {
  return apiFetch<FeedbackStats | null>("/api/feedback/stats", null);
}

// ═══════════════════════════════════════════════════════
// Semantic Threads — LIVE from backend only
// ═══════════════════════════════════════════════════════

export async function getThreads(): Promise<SemanticThread[]> {
  const data = await apiFetch<{ threads?: any[] }>("/api/threads", {});
  if (!data?.threads || data.threads.length === 0) return [];
  return data.threads.map(normalizeThread);
}

export async function getThreadDetail(slug: string): Promise<SemanticThread | null> {
  const data = await apiFetch<any>(`/api/thread/${slug}`, null);
  return data ? normalizeThread(data) : null;
}

export async function getAmbientThread(): Promise<SemanticThread | null> {
  const data = await apiFetch<any>("/api/ambient_thread", null);
  if (!data) return null;
  // The ambient endpoint returns { thread_label } — a short string when the
  // daemon's confidence/coherence is high enough, otherwise null/missing.
  if ("thread_label" in data) {
    const label = data.thread_label;
    if (!label || typeof label !== "string") return null;
    if (
      label.toLowerCase().includes("unknown") ||
      label.toLowerCase().includes("no active thread")
    ) {
      return null;
    }
    return {
      id: "",
      slug: "",
      name: label,
      summary: "",
      workspace: "",
      status: "active",
      key_files: [],
      linked_goals: [],
      last_active: "",
    };
  }
  return normalizeThread(data);
}

// ─── Goals — LIVE, filtered by backend ───
export async function getGoals(): Promise<Goal[]> {
  const data = await apiFetch<{ goals?: any[] }>("/api/goals", {});
  if (!data?.goals || data.goals.length === 0) return [];
  return data.goals.map(normalizeGoal);
}

// ─── Continuity / Memory — LIVE ───
export async function getContinuity(): Promise<ContinuityEntry[]> {
  const data = await apiFetch<any>("/api/continuity", null);
  if (!data) return [];
  const normalized = normalizeContinuity(data);
  return normalized.length > 0 ? normalized : [];
}

export async function getMemory(): Promise<ContinuityEntry[]> {
  const data = await apiFetch<any>("/api/memory", null);
  if (!data) return [];
  return normalizeMemory(data);
}

// ─── Context — LIVE ───
export async function getDeepContext(): Promise<ContextSnapshot | null> {
  const data = await apiFetch<any>("/api/deep_context", null);
  return data ? normalizeContext(data) : null;
}

// ─── Cross-Device — LIVE ───
export async function getCrossDevice(): Promise<CrossDeviceState | null> {
  const data = await apiFetch<any>("/api/cross_device", null);
  if (!data) return null;
  // Normalize: if no real devices, return null
  if (data.configured === false) return null;
  return data as CrossDeviceState;
}

// ─── Resource State — LIVE ───
export async function getResourceState(): Promise<ResourceState | null> {
  const data = await apiFetch<any>("/api/resource_state", null);
  if (data && data.stats) {
    return {
      ...data.stats,
      disk_percent: data.stats.disk_percent || 0,
      active_processes: data.stats.active_processes || data.top_processes?.length || 0,
    };
  }
  return null;
}

// ─── Models — LIVE ───
export async function getAvailableModels(): Promise<any> {
  return apiFetch<any>("/api/models/available", { models: [], roles: {}, hw: {}, role_defs: {} });
}

// ═══════════════════════════════════════════════════════
// Model Hub (provider-aware)
// ═══════════════════════════════════════════════════════

export interface CloudStatus {
  signed_in: boolean;
  ollama_reachable: boolean;
  user?: string;
  error?: string;
  checked_at?: number;
}

export async function getCloudStatus(force = false): Promise<CloudStatus> {
  return apiFetch<CloudStatus>(
    `/api/models/cloud_status${force ? "?force=1" : ""}`,
    { signed_in: false, ollama_reachable: false },
  );
}

export async function getCloudRegistry(): Promise<{ models: any[] }> {
  return apiFetch<{ models: any[] }>("/api/models/cloud_registry", { models: [] });
}

export async function getModelRoles(): Promise<{
  roles: Record<string, string>;
  roles_with_providers: Record<string, { model_id: string; provider: string }>;
  role_defs: Record<string, any>;
}> {
  return apiFetch("/api/models/roles", {
    roles: {},
    roles_with_providers: {},
    role_defs: {},
  });
}

export async function installModel(modelId: string): Promise<{ ok?: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/install`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: modelId }),
    });
    return await res.json();
  } catch (e: any) {
    return { error: e?.message || "request failed" };
  }
}

export async function deleteModel(modelId: string): Promise<{ ok?: boolean; warning_roles?: string[]; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/delete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: modelId }),
    });
    return await res.json();
  } catch (e: any) {
    return { error: e?.message || "request failed" };
  }
}

export async function assignModelRole(role: string, modelId: string): Promise<{ ok?: boolean; data?: any; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/assign_role`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, model_id: modelId }),
    });
    return await res.json();
  } catch (e: any) {
    return { error: e?.message || "request failed" };
  }
}

export async function restoreModelDefaults(): Promise<{ ok?: boolean; data?: any; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/restore_defaults`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch (e: any) {
    return { error: e?.message || "request failed" };
  }
}

export async function refreshModelLibrary(force = true): Promise<{ ok?: boolean; data?: { count: number }; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/refresh_library`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    });
    return await res.json();
  } catch (e: any) {
    return { error: e?.message || "request failed" };
  }
}

export async function refreshCloudModels(force = true): Promise<{
  ok?: boolean;
  data?: { ok: boolean; count?: number; live_count?: number; source?: string; error?: string };
  error?: string;
}> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/refresh_cloud`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    });
    return await res.json();
  } catch (e: any) {
    return { error: e?.message || "request failed" };
  }
}

export async function testModel(modelId: string, prompt: string): Promise<any> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/test`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_id: modelId, prompt }),
    });
    return await res.json();
  } catch (e: any) {
    return { ok: false, error: e?.message || "request failed" };
  }
}

export async function ollamaSignIn(): Promise<{ ok?: boolean; message?: string; manual_url?: string; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/ollama_signin`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch (e: any) {
    return { ok: false, error: e?.message || "request failed" };
  }
}

export async function ollamaSignOut(): Promise<{ ok?: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/models/ollama_signout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch (e: any) {
    return { ok: false, error: e?.message || "request failed" };
  }
}

// ═══════════════════════════════════════════════════════
// Google sign-in (optional) + Drive push
// ═══════════════════════════════════════════════════════

export interface AuthStatus {
  signed_in: boolean;
  client_configured: boolean;
  email?: string;
  name?: string;
  picture?: string;
  scopes?: string[];
  expired?: boolean;
  redirect_uri?: string;
}

export async function getAuthStatus(): Promise<AuthStatus> {
  return apiFetch<AuthStatus>("/api/auth/me", { signed_in: false, client_configured: false });
}

export async function startGoogleSignIn(): Promise<{ ok?: boolean; auth_url?: string; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/auth/google/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch (e: any) {
    return { ok: false, error: e?.message || "request failed" };
  }
}

export async function googleSignOut(): Promise<{ ok?: boolean; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch (e: any) {
    return { ok: false, error: e?.message || "request failed" };
  }
}

export interface DriveStatus {
  available: boolean;
  signed_in: boolean;
  email?: string;
  hint?: string;
  last_push?: {
    file_id?: string;
    filename?: string;
    size_bytes?: number;
    files_count?: number;
    note?: string;
    uploaded_at?: number;
  } | null;
}

export async function getDriveStatus(): Promise<DriveStatus> {
  return apiFetch<DriveStatus>("/api/drive/status", { available: false, signed_in: false });
}

export async function pushToDrive(note = ""): Promise<{ ok?: boolean; data?: any; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/drive/push`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note }),
    });
    return await res.json();
  } catch (e: any) {
    return { ok: false, error: e?.message || "request failed" };
  }
}

export async function getSystemAwareness(): Promise<{ situation_bulletin: string; active_window_context: string }> {
  return apiFetch<{ situation_bulletin: string; active_window_context: string }>("/api/system/awareness", {
    situation_bulletin: "System state normal.",
    active_window_context: "Desktop"
  });
}

// ─── Workspace — LIVE only ───
export async function getWorkspaceThreads(): Promise<WorkspaceInfo | null> {
  const data = await apiFetch<any>("/api/workspace_threads", null);
  return data ? normalizeWorkspace(data) : null;
}

// ─── Triage — LIVE ───
export async function getTriageStatus(): Promise<any> {
  return apiFetch<any>("/api/triage_status", null);
}

// ─── Snapshots — LIVE ───
export async function getSnapshots(): Promise<any[]> {
  const data = await apiFetch<{ snapshots?: any[] }>("/api/snapshots", {});
  return data?.snapshots || [];
}

// ─── Activity Log — LIVE ───
export async function getActivity(): Promise<any[]> {
  const data = await apiFetch<any>("/api/activity", null);
  if (!data) return [];
  if (Array.isArray(data)) return data;
  if (data.rows) return data.rows;
  return [];
}

// ─── Semantic Search — LIVE ───
export async function semanticSearch(query: string): Promise<SemanticThread[]> {
  try {
    const data = await apiPost<{ results?: any[] }>("/api/semantic/search", { query, limit: 10 }, {});
    if (data?.results && data.results.length > 0) {
      return data.results
        .filter((row: any) => {
          const path = row.canonical_path || "";
          return !path.endsWith(".pyc") && !path.includes("__pycache__");
        })
        .map((row: any) => ({
          id: row.canonical_path || row.file_id || "file",
          slug: row.file_id || "file",
          name: row.canonical_path ? row.canonical_path.split('/').pop() : "File Result",
          summary: row.summary || row.canonical_path || "",
          workspace: "local",
          status: "active",
          key_files: row.canonical_path ? [row.canonical_path] : [],
          linked_goals: [],
          last_active: new Date().toISOString(),
          confidence: row.score || 0.5
        }));
    }
  } catch (e) {
    console.warn("Semantic search API unavailable, falling back to client-side filtering", e);
  }

  // Fallback: filter threads client-side
  const threads = await getThreads();
  const q = query.toLowerCase();
  return threads.filter(t =>
    t.name.toLowerCase().includes(q) ||
    t.summary.toLowerCase().includes(q) ||
    t.key_files.some(f => f.toLowerCase().includes(q))
  ).filter(t => {
    return !t.key_files.some(f => f.endsWith(".pyc") || f.includes("__pycache__"));
  });
}

// ─── Cleanup API ───
export async function scanTestData(): Promise<any> {
  return apiPost<any>("/api/cleanup/scan", {}, null);
}

export async function applyCleanup(): Promise<any> {
  return apiPost<any>("/api/cleanup/apply", {}, null);
}

// ─── Snapshot Actions ───
export async function createSnapshot(label: string, scope?: any): Promise<any> {
  return apiPost<any>("/api/snapshot/create", { label, scope: scope || {} }, null);
}

export async function restoreSnapshot(snapshotId: string): Promise<any> {
  return apiPost<any>("/api/snapshot/restore", { snapshot_id: snapshotId }, null);
}

// ─── Goal Management — LIVE ───
export async function addGoal(title: string, description: string = "", priority: number = 5): Promise<any> {
  return apiPost<any>("/api/goal/add", { title, description, priority }, null);
}

export async function updateGoal(goalId: number | string, status?: string, notes?: string): Promise<any> {
  return apiPost<any>("/api/goal/update", { goal_id: goalId, status, notes }, null);
}

// ─── Resource Policy Actions ───
export async function applyResourcePolicy(): Promise<any> {
  return apiPost<any>("/api/resource/policy", {}, null);
}

export async function resetResourcePolicies(): Promise<any> {
  return apiPost<any>("/api/resource/reset", {}, null);
}

// ═══════════════════════════════════════════════════════
// Normalizers — handle backend data shape variations
// ═══════════════════════════════════════════════════════

function normalizeThread(raw: any): SemanticThread {
  const name = raw.name || raw.label || raw.thread_name || raw.slug || "";
  return {
    id: raw.id || raw.slug || raw.thread_id || "",
    slug: raw.slug || raw.id || "",
    name: name || "No active thread yet",
    summary: raw.summary || raw.description || "",
    workspace: raw.workspace || raw.workspace_name || "",
    status: raw.status || (raw.is_active ? "active" : "recent"),
    key_files: raw.key_files || raw.files || raw.related_files || [],
    linked_goals: raw.linked_goals || raw.goals || [],
    last_active: raw.last_active || raw.updated_at || raw.last_updated || "",
    last_active_relative: raw.last_active_relative || "",
    progress: raw.progress ?? raw.completion ?? undefined,
    importance: raw.importance ?? raw.priority ?? undefined,
    confidence: raw.confidence ?? undefined,
    devices: raw.devices || raw.active_devices || [],
    recent_changes: raw.recent_changes || [],
  };
}

function normalizeGoal(raw: any): Goal {
  return {
    id: raw.id || raw.goal_id || "",
    title: raw.title || raw.name || "Untitled Goal",
    description: raw.description || raw.summary || "",
    status: raw.status || "active",
    progress: raw.progress ?? 0,
    linked_threads: raw.linked_threads || raw.threads || [],
    blockers: raw.blockers || [],
    recent_work: raw.recent_work || raw.recent_activity || [],
    suggested_next: raw.suggested_next || raw.next_step || "",
    created_at: raw.created_at || "",
    updated_at: raw.updated_at || "",
  };
}

function normalizeContinuity(raw: any): ContinuityEntry[] {
  if (Array.isArray(raw)) return raw.map(normalizeContinuityEntry);
  if (raw.entries) return raw.entries.map(normalizeContinuityEntry);
  if (raw.items) return raw.items.map(normalizeContinuityEntry);
  if (raw.summary) return [{ id: "cont-1", type: "session", summary: raw.summary, timestamp: "", details: raw.context || "" }];
  return [];
}

function normalizeContinuityEntry(raw: any): ContinuityEntry {
  return {
    id: raw.id || `cont-${Math.random().toString(36).substr(2, 9)}`,
    type: raw.type || raw.kind || "session",
    summary: raw.summary || raw.text || raw.description || "",
    details: raw.details || raw.context || "",
    thread_name: raw.thread_name || raw.thread || raw.workspace || "",
    timestamp: raw.timestamp || raw.created_at || "",
    relative_time: raw.relative_time || "",
    open_issues: raw.open_issues || raw.issues || [],
    recurring: raw.recurring || false,
  };
}

function normalizeMemory(raw: any): ContinuityEntry[] {
  if (Array.isArray(raw)) return raw.map(normalizeContinuityEntry);
  if (raw.memories) return raw.memories.map(normalizeContinuityEntry);
  return [];
}

function normalizeContext(raw: any): ContextSnapshot {
  return {
    visible_task: raw.visible_task || raw.current_task || raw.active_window || "",
    active_thread: raw.active_thread || raw.thread || "",
    active_app: raw.active_app || raw.application || "",
    selected_context: raw.selected_context || "",
    active_goal: raw.active_goal || raw.goal || "",
    current_blockers: raw.current_blockers || raw.blockers || [],
    reasoning: raw.reasoning || "",
  };
}

function normalizeWorkspace(raw: any): WorkspaceInfo {
  return {
    name: raw.name || raw.workspace_name || "Workspace",
    path: raw.path || "",
    active_thread: raw.active_thread ? normalizeThread(raw.active_thread) : undefined,
    related_threads: (raw.related_threads || raw.threads || []).map(normalizeThread),
    active_goal: raw.active_goal ? normalizeGoal(raw.active_goal) : undefined,
    thread_drift: raw.thread_drift || "",
    focus: raw.focus || "",
  };
}

// ═══════════════════════════════════════════════════════
// Phase JΩ APIs — Live Companion
// ═══════════════════════════════════════════════════════

import type {
  CompanionMessage, CompanionSuggestion, CompanionState,
  VoiceState, PrivacySettings, CloudHealth,
} from "./types";

export async function getCompanionState(): Promise<CompanionState | null> {
  return apiFetch<CompanionState | null>("/api/companion/state", null);
}

export async function sendCompanionChat(input: string): Promise<{
  response: string;
  message: CompanionMessage;
  route: any;
  suggestions: CompanionSuggestion[];
}> {
  const data = await apiPost<any>("/api/companion/chat", { input }, {});
  return data || { response: "", message: null, route: null, suggestions: [] };
}

export function streamCompanionChat(
  input: string,
  onChunk: (text: string) => void,
  onDone: () => void,
  onError?: (err: string) => void,
): AbortController {
  const controller = new AbortController();

  fetch(`${HTTP_BASE}/api/companion/chat_stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ input }),
    signal: controller.signal,
  })
    .then(async (res) => {
      const reader = res.body?.getReader();
      if (!reader) { onDone(); return; }
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        for (const line of lines) {
          if (line.startsWith("data: ")) {
            const payload = line.slice(6).trim();
            if (payload === "[DONE]") {
              onDone();
              return;
            }
            try {
              const parsed = JSON.parse(payload);
              if (parsed.text) onChunk(parsed.text);
              if (parsed.error && onError) onError(parsed.error);
            } catch { }
          }
        }
      }
      onDone();
    })
    .catch((err) => {
      if (err.name !== "AbortError" && onError) {
        onError(err.message);
      }
      onDone();
    });

  return controller;
}

export async function interruptCompanion(): Promise<void> {
  await apiPost<any>("/api/companion/interrupt", {}, null);
}

export async function getVoiceState(): Promise<VoiceState | null> {
  return apiFetch<VoiceState | null>("/api/companion/voice", null);
}

export async function getCompanionModelInfo(): Promise<any> {
  return apiFetch<any>("/api/companion/model_info", {});
}

export async function getCloudHealth(): Promise<CloudHealth | null> {
  return apiFetch<CloudHealth | null>("/api/companion/cloud_health", null);
}

export async function getPrivacySettings(): Promise<PrivacySettings | null> {
  return apiFetch<PrivacySettings | null>("/api/companion/privacy", null);
}

export async function updatePrivacySettings(settings: Partial<PrivacySettings>): Promise<PrivacySettings | null> {
  return apiPost<PrivacySettings | null>("/api/companion/privacy", settings, null);
}

// ─── Pinned Files ───

export async function getPinnedFiles(): Promise<string[]> {
  return apiFetch<string[]>("/api/companion/pinned", []);
}

export async function pinFile(path: string): Promise<string[]> {
  return apiPost<string[]>("/api/companion/pin", { path }, []);
}

export async function unpinFile(path: string): Promise<string[]> {
  return apiPost<string[]>("/api/companion/unpin", { path }, []);
}

// ─── Conversation History ───

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: number;
  message_count: number;
  preview: string;
}

export async function getConversationHistory(): Promise<{
  conversations: ConversationSummary[];
  current_id: string;
}> {
  return apiPost<any>("/api/companion/history", {}, { conversations: [], current_id: "" });
}

export async function loadConversation(id: string): Promise<{
  messages: CompanionMessage[];
  title: string;
  id: string;
} | null> {
  return apiPost<any>("/api/companion/history/load", { id }, null);
}

export async function newConversation(title?: string): Promise<{ id: string } | null> {
  return apiPost<any>("/api/companion/history/new", { title: title || "" }, null);
}

export async function transcribeAudio(blob: Blob): Promise<string> {
  try {
    // Convert Blob to ArrayBuffer to bypass Electron's chunked upload pipe bug
    // (ERR_FAILED / chunked_data_pipe_upload_data_stream.cc)
    const buffer = await blob.arrayBuffer();
    const res = await fetch(`${HTTP_BASE}/api/companion/transcribe`, {
      method: "POST",
      headers: {
        "Content-Type": blob.type || "audio/webm",
      },
      body: buffer,
    });
    if (!res.ok) throw new Error("Failed to transcribe");
    const json = await res.json();
    return json.text || "";
  } catch (err) {
    console.error("[api] Transcribe error:", err);
    return "";
  }
}

// ═══════════════════════════════════════════════════════
// Phase AVATAR — Avatar, Smart Hub, & Mini Games
// ═══════════════════════════════════════════════════════

export async function getAvatarState(): Promise<any> {
  return apiFetch<any>("/api/companion/avatar_state", null);
}

export async function startMiniGame(gameType: string): Promise<any> {
  return apiPost<any>("/api/companion/games/start", { game_type: gameType }, null);
}

export async function answerMiniGame(answer: string): Promise<any> {
  return apiPost<any>("/api/companion/games/answer", { answer }, null);
}


// ═══════════════════════════════════════════════════════
// Phase ARIA-ACTION + AGENTIC API
// ═══════════════════════════════════════════════════════

import {
  AriaState, AriaEvent, AriaToolSchema, AriaTrace,
  AriaTimer, AriaReminder, AriaTodo,
} from "./types";

const _emptyAriaState: AriaState = {
  timers: [],
  reminders: [],
  todos: [],
  recent_events: [],
  scheduler_running: false,
  stats: {},
  source_engine: "aria_action",
  truth: "empty",
};

export async function getAriaState(): Promise<AriaState> {
  return apiFetch<AriaState>("/api/aria/state", _emptyAriaState);
}

export async function getAriaEvents(limit: number = 20): Promise<AriaEvent[]> {
  return apiFetch<AriaEvent[]>(`/api/aria/events?limit=${limit}`, []);
}

export async function getAriaTimers(): Promise<AriaTimer[]> {
  return apiFetch<AriaTimer[]>("/api/aria/timers", []);
}

export async function getAriaReminders(): Promise<AriaReminder[]> {
  return apiFetch<AriaReminder[]>("/api/aria/reminders", []);
}

export async function getAriaTodos(): Promise<AriaTodo[]> {
  return apiFetch<AriaTodo[]>("/api/aria/todos", []);
}

export async function getAriaTrace(limit: number = 10): Promise<AriaTrace[]> {
  return apiFetch<AriaTrace[]>(`/api/aria/trace?limit=${limit}`, []);
}

export async function getAriaTools(): Promise<AriaToolSchema[]> {
  return apiFetch<AriaToolSchema[]>("/api/aria/tools", []);
}

export async function cancelAriaTimer(id: string): Promise<boolean> {
  const data = await apiPost<{ cancelled?: boolean } | null>(
    "/api/aria/cancel_timer",
    { id },
    null,
  );
  return !!(data && data.cancelled);
}

export async function cancelAriaReminder(id: string): Promise<boolean> {
  const data = await apiPost<{ cancelled?: boolean } | null>(
    "/api/aria/cancel_reminder",
    { id },
    null,
  );
  return !!(data && data.cancelled);
}

/** Direct invocation of the agentic loop — bypasses the regex layer.
 * Used by the ToolCatalogPanel "Try" button and by developer mode. */
export async function postAriaAgentic(input: string): Promise<any | null> {
  return apiPost<any | null>("/api/aria/agentic", { input }, null);
}


// ═══════════════════════════════════════════════════════
// Cross-Device Pair UX (Phase Cx-A/D)
// ═══════════════════════════════════════════════════════

const _emptyPeers: CrossDevicePeersResponse = { peers: [], running: false };
const _emptyPairs: CrossDevicePairsResponse = { pairs: [] };
const _emptyTimeline: CrossDeviceTimelineResponse = {
  events: [],
  stats: { healthy: false, count: 0 },
};

export async function getCrossDevicePeers(): Promise<CrossDevicePeersResponse> {
  return apiFetch<CrossDevicePeersResponse>("/api/cross_device/peers", _emptyPeers);
}

export async function getCrossDevicePairs(): Promise<CrossDevicePairsResponse> {
  return apiFetch<CrossDevicePairsResponse>("/api/cross_device/pairs", _emptyPairs);
}

export interface CrossDeviceTimelineQuery {
  peer?: string;
  kinds?: string[];
  limit?: number;
}

export async function getCrossDeviceTimeline(
  q: CrossDeviceTimelineQuery = {},
): Promise<CrossDeviceTimelineResponse> {
  const params = new URLSearchParams();
  if (q.peer) params.set("peer", q.peer);
  if (q.kinds && q.kinds.length) params.set("kind", q.kinds.join(","));
  if (q.limit && q.limit > 0) params.set("limit", String(q.limit));
  const qs = params.toString();
  const path = qs ? `/api/cross_device/timeline?${qs}` : "/api/cross_device/timeline";
  return apiFetch<CrossDeviceTimelineResponse>(path, _emptyTimeline);
}

export async function startCrossDeviceDiscovery(): Promise<{
  running: boolean;
  started?: boolean;
  self?: any;
} | null> {
  return apiPost<any>("/api/cross_device/discover/start", {}, null);
}

export async function stopCrossDeviceDiscovery(): Promise<{
  running: boolean;
} | null> {
  return apiPost<any>("/api/cross_device/discover/stop", {}, null);
}

export async function announceCrossDevicePresence(): Promise<boolean> {
  const data = await apiPost<any>("/api/cross_device/discover/announce", {}, null);
  return !!(data && data.announced);
}

/**
 * Initiate pairing with a discovered peer. The returned PIN is shown to the
 * user on this device — they read it onto the other device which calls
 * confirm() with the same PIN to complete trust establishment.
 */
export async function initiateCrossDevicePair(
  peerId: string,
): Promise<{ ok: boolean; data?: CrossDevicePairFlow; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/cross_device/pair/initiate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ peer_id: peerId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function confirmCrossDevicePair(
  pairId: string,
  pin: string,
): Promise<{ ok: boolean; data?: CrossDevicePairFlow; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/cross_device/pair/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pair_id: pairId, pin }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function cancelCrossDevicePair(
  pairId: string,
): Promise<{ ok: boolean; data?: CrossDevicePairFlow; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/cross_device/pair/cancel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pair_id: pairId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function forgetCrossDevicePeer(peerId: string): Promise<boolean> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/cross_device/peer/forget`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ peer_id: peerId }),
    });
    const json = await res.json();
    return !!json.ok;
  } catch {
    return false;
  }
}


// ═══════════════════════════════════════════════════════
// Cross-Device extras (Phase Cx-B/C/F)
// ═══════════════════════════════════════════════════════

import {
  CrossDeviceEnvelope,
  CrossDeviceSettings as CrossDeviceSettingsT,
  CrossDeviceAuditEvent,
  CrossDeviceMergeResult,
} from "./types";

const _emptyEnvelope: CrossDeviceEnvelope = {
  resume: null, ambient_label: null, conflict: null,
};
const _emptyCDSettings: CrossDeviceSettingsT = {
  local_only: false,
  thread_sync_excluded: [],
};

/**
 * Replacement for the older `getCrossDevice` — now returns the full
 * envelope (resume + ambient_label + conflict). The legacy one above
 * still works because the wire shape is a strict superset.
 */
export async function getCrossDeviceEnvelope(): Promise<CrossDeviceEnvelope> {
  return apiFetch<CrossDeviceEnvelope>("/api/cross_device", _emptyEnvelope);
}

export async function getCrossDeviceSettings(): Promise<CrossDeviceSettingsT> {
  return apiFetch<CrossDeviceSettingsT>(
    "/api/cross_device/settings",
    _emptyCDSettings,
  );
}

export async function setCrossDeviceLocalOnly(
  value: boolean,
): Promise<CrossDeviceSettingsT> {
  return apiPost<CrossDeviceSettingsT>(
    "/api/cross_device/settings/local_only",
    { local_only: value },
    _emptyCDSettings,
  );
}

export async function setThreadSyncExcluded(
  threadId: string,
  excluded: boolean,
): Promise<{ thread_sync_excluded: string[] } | null> {
  return apiPost<{ thread_sync_excluded: string[] } | null>(
    "/api/cross_device/settings/thread_sync",
    { thread_id: threadId, excluded },
    null,
  );
}

export async function getCrossDeviceAudit(
  limit: number = 100,
): Promise<{ events: CrossDeviceAuditEvent[] }> {
  return apiFetch<{ events: CrossDeviceAuditEvent[] }>(
    `/api/cross_device/audit?limit=${limit}`,
    { events: [] },
  );
}

export async function resolveCrossDeviceConflict(
  threadId: string,
  pick: "local" | "other" | "merge",
  local: any,
  other: any,
  base?: any,
): Promise<{ ok: boolean; data?: CrossDeviceMergeResult; error?: string }> {
  try {
    const res = await fetch(`${HTTP_BASE}/api/cross_device/conflict/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ thread_id: threadId, pick, local, other, base }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function getCrossDeviceKeys(): Promise<{
  available: boolean;
  public_key: string | null;
}> {
  return apiFetch("/api/cross_device/keys", { available: false, public_key: null });
}

/**
 * Subscribe to the cross-device SSE event stream.
 * Returns the EventSource so the caller can close it.
 */
export function connectCrossDeviceEventStream(
  onEvent: (kind: string, payload: any) => void,
): EventSource | null {
  try {
    const es = new EventSource(`${HTTP_BASE}/api/cross_device/events/stream`);
    es.addEventListener("cd", (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data);
        if (data && typeof data.kind === "string") {
          onEvent(data.kind, data.payload || {});
        }
      } catch { }
    });
    return es;
  } catch {
    return null;
  }
}

// ═══════════════════════════════════════════════════════
// Cloud Sync (Phase Cx-Cloud)
// ═══════════════════════════════════════════════════════

export interface CloudSyncStatus {
  running: boolean;
  signed_in: boolean;
  last_push: number;
  last_pull: number;
  last_error: string | null;
  sync_count: number;
}

export async function getCloudSyncStatus(): Promise<CloudSyncStatus> {
  return apiFetch<CloudSyncStatus>("/api/sync/status", {
    running: false,
    signed_in: false,
    last_push: 0,
    last_pull: 0,
    last_error: null,
    sync_count: 0,
  });
}

export async function forceCloudPush(): Promise<any> {
  return apiPost<any>("/api/sync/push", {}, null);
}

export async function forceCloudPull(): Promise<any> {
  return apiPost<any>("/api/sync/pull", {}, null);
}

export async function getBackendUserProfile(): Promise<any> {
  return apiFetch<any>("/api/auth/profile", null);
}

// ═══════════════════════════════════════════════════════
// Control Plane — observability, cost guard, audit, capabilities, jobs
// ═══════════════════════════════════════════════════════

export interface MetricSeries { labels: Record<string, string>; value: number; }
export interface MetricsSnapshot {
  counters: Record<string, MetricSeries[]>;
  gauges: Record<string, MetricSeries[]>;
  histograms: Record<string, Array<Record<string, number | string>>>;
}
export interface OSSnapshot {
  systemd_failed_units: string[];
  systemd_failed_count: number;
  load1: number | null;
  processes: number | null;
  mem_used_percent: number | null;
  pending_updates: number;
}
export interface AuditEntry { seq: number; ts: string; payload: any; hash: string; }
export interface AuditView {
  entries: AuditEntry[];
  verified: boolean;
  broken_seq: number | null;
  count: number;
  head: string;
}
export interface CapabilitiesSnapshot {
  tools: { default: string; allow: string[]; deny: string[]; local_only: string[]; never_auto: string[] };
  paths: Record<string, { default: string; allow: string[]; deny: string[] }>;
}
export interface JobInfo {
  id: string; func: string; interval_s: number; next_run: number;
  enabled: boolean; last_run: number; last_error: string; runs: number;
}

const EMPTY_METRICS: MetricsSnapshot = { counters: {}, gauges: {}, histograms: {} };
const EMPTY_AUDIT: AuditView = { entries: [], verified: true, broken_seq: null, count: 0, head: "" };

export const fetchMetricsSnapshot = () => apiFetch<MetricsSnapshot>("/api/metrics", EMPTY_METRICS);
export const fetchOS = () => apiFetch<OSSnapshot | null>("/api/os", null);
export const fetchAudit = () => apiFetch<AuditView>("/api/audit", EMPTY_AUDIT);
export const fetchCapabilities = () => apiFetch<CapabilitiesSnapshot | null>("/api/capabilities", null);
export const fetchJobs = () => apiFetch<{ jobs: JobInfo[] }>("/api/jobs", { jobs: [] });

export async function toggleJob(id: string, enabled: boolean): Promise<{ jobs: JobInfo[] } | null> {
  return apiPost<{ jobs: JobInfo[] } | null>("/api/jobs/toggle", { id, enabled }, null);
}

export async function deleteJob(id: string): Promise<{ jobs: JobInfo[] } | null> {
  return apiPost<{ jobs: JobInfo[] } | null>("/api/jobs/delete", { id }, null);
}
export const setToolCapability = (name: string, action: "grant" | "revoke") =>
  apiPost<CapabilitiesSnapshot | null>("/api/capabilities/tool", { name, action }, null);

/** Sum a counter metric across all label sets. */
export function sumMetric(snap: MetricsSnapshot, name: string): number {
  return (snap.counters[name] || []).reduce((acc, s) => acc + (s.value || 0), 0);
}
/** First gauge value for a metric (or null). */
export function gaugeValue(snap: MetricsSnapshot, name: string): number | null {
  const g = snap.gauges[name];
  return g && g.length ? g[0].value : null;
}


// ═══════════════════════════════════════════════════════
// Workspace helpers (Tier 1 — moved out of App.tsx)
// ═══════════════════════════════════════════════════════

export interface WorkspaceRecord {
  id: number;
  name: string;
  is_active?: boolean;
  [key: string]: any;
}

export async function getWorkspaces(): Promise<WorkspaceRecord[]> {
  const data = await apiFetch<{ workspaces: WorkspaceRecord[] }>(
    "/api/workspaces",
    { workspaces: [] },
  );
  return data?.workspaces || [];
}

export async function switchWorkspace(workspaceId: number): Promise<void> {
  await apiPost("/api/workspace/switch", { workspace_id: workspaceId }, null);
}

export async function createWorkspace(name: string): Promise<void> {
  await apiPost("/api/workspace/create", { name }, null);
}

// ═══════════════════════════════════════════════════════
// Generic RPC (replaces ad-hoc fetch() in CommandPalette etc.)
// ═══════════════════════════════════════════════════════

export async function rpc(op: string, payload: any = {}): Promise<any> {
  return apiPost("/api/rpc", { op, ...payload }, null);
}




// ═══════════════════════════════════════════════════════
// Companion history + speak (used by AriaVoicePanel)
// ═══════════════════════════════════════════════════════

export interface CompanionConversation {
  id: string;
  title: string;
  summary?: string;
  updated_at?: string;
  message_count?: number;
}

/** Server-side TTS — backend plays the audio via local speakers. */
export async function companionSpeak(text: string): Promise<void> {
  await apiPost("/api/companion/speak", { text }, null);
}

export async function getCompanionHistory(): Promise<{
  conversations: CompanionConversation[];
  current_id: string | null;
}> {
  return apiFetch("/api/companion/history", {
    conversations: [] as CompanionConversation[],
    current_id: null,
  });
}

export async function loadCompanionConversation(id: string): Promise<{
  messages: CompanionMessage[];
  title: string;
  id: string;
}> {
  return apiPost(
    "/api/companion/history/load",
    { id },
    { messages: [] as CompanionMessage[], title: "", id },
  );
}
