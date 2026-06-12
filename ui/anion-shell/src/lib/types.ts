/* ═══════════════════════════════════════════════════════
   Phase UX-X Type Definitions — Cognitive Operating Interface
   ═══════════════════════════════════════════════════════ */

// ─── Core Chat ───
export interface Message {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  type?: "insight" | "action" | "plan" | "files" | "warning" | "status";
}

// ─── Suggestions ───
export interface Suggestion {
  label: string;
  action_type: string;
  payload: any;
  confidence: number;
  source: string;
}

export interface Nudge {
  nudge_type: string;
  text: string;
  confidence: number;
}

export interface Anticipation {
  prediction_kind: string;
  confidence: number;
  reason: string;
  user_facing_text: string;
  suggestion_label: string;
  suggested_action: {
    kind: string;
    payload: any;
  };
  preload_actions: any[];
}

// ─── Ambient / Presence ───
export interface AmbientState {
  status: string;
  status_emoji: string;
  workspace: string;
  session_duration: string;
  focus_context: string;
  nudge_preview: string;
  anticipation_preview?: string;
  accent_color?: string;
  glow_intensity?: number;
}

// ─── Plans ───
export interface Plan {
  id: string;
  title: string;
  explanation: string;
  steps: string[];
}

// ─── Phase H++ ───
export interface FirstExperienceChoice {
  id: string;
  label: string;
}

export interface FirstExperience {
  message: string;
  choices: FirstExperienceChoice[];
  insight: string;
  context_signals: string[];
  wow_factor: number;
}

export interface SuggestionV2 {
  label: string;
  action_type: string;
  payload: string;
  score: number;
  source: string;
  grounding: string;
}

export interface PolicyDecision {
  level: number;
  level_name: string;
  confidence: number;
  interruption_cost: number;
  reason: string;
  content_type: string;
  suppress: boolean;
}

export interface FeedbackStats {
  total_events: number;
  type_stats: Record<string, {
    total_shown: number;
    total_clicked: number;
    total_ignored: number;
    total_executed: number;
    acceptance_rate: number;
    priority_modifier: number;
  }>;
}

// ═══════════════════════════════════════════════════════
// Phase UX-X New Types — Semantic UX Layer
// ═══════════════════════════════════════════════════════

// ─── Semantic Threads ───
export interface SemanticThread {
  id: string;
  slug: string;
  name: string;
  summary: string;
  workspace: string;
  status: "active" | "recent" | "archived" | "cross-device";
  key_files: string[];
  linked_goals: string[];
  last_active: string;
  last_active_relative?: string;
  progress?: number;
  importance?: number;
  confidence?: number;
  devices?: string[];
  recent_changes?: string[];
}

// ─── Goals ───
export interface Goal {
  id: string;
  title: string;
  description?: string;
  status: "active" | "paused" | "completed" | "blocked";
  progress: number;
  linked_threads: string[];
  blockers?: string[];
  recent_work?: string[];
  suggested_next?: string;
  created_at?: string;
  updated_at?: string;
}

// ─── Continuity / Memory ───
export interface ContinuityEntry {
  id: string;
  type: "session" | "insight" | "pattern" | "unresolved";
  summary: string;
  details?: string;
  thread_name?: string;
  timestamp: string;
  relative_time?: string;
  open_issues?: string[];
  recurring?: boolean;
}

// ─── Current Work ───
export interface CurrentWork {
  active_thread: SemanticThread | null;
  current_goal: Goal | null;
  recent_progress: string[];
  blockers: string[];
  next_likely_action: string;
  workspace: string;
  cross_device?: string;
}

// ─── Context ───
export interface ContextSnapshot {
  visible_task: string;
  active_thread: string;
  active_app: string;
  selected_context?: string;
  active_goal: string;
  current_blockers: string[];
  reasoning?: string;
}

// ─── Cross-Device ───
export interface CrossDeviceState {
  devices: {
    name: string;
    status: "active" | "idle" | "offline";
    last_seen: string;
    active_thread?: string;
  }[];
  synced_threads: string[];
  pending_sync?: string[];
}

// ─── Resource State ───
export interface ResourceState {
  cpu_percent: number;
  memory_percent: number;
  memory_used_mb?: number;
  memory_total_mb?: number;
  disk_percent: number;
  active_processes?: number;
}

// ─── Workspace ───
export interface WorkspaceInfo {
  name: string;
  path: string;
  active_thread?: SemanticThread;
  related_threads: SemanticThread[];
  active_goal?: Goal;
  thread_drift?: string;
  focus?: string;
}

// ─── Navigation Mode ───
export type ViewMode = "focus" | "continue" | "explore" | "smarthub" | "aria" | "models" | "control" | "controlplane" | "brain" | "companion" | "dev";

// ═══════════════════════════════════════════════════════
// Phase JΩ Types — Live Companion
// ═══════════════════════════════════════════════════════

// ─── Companion Messages ───
export interface CompanionMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  timestamp?: number;
  intent?: string;
  model_used?: string;
  provider?: string;
  privacy_level?: string;
  thread_context?: string;
  emotional_tone?: string;
  pinned_files?: string[];
}

// ─── Companion Suggestions ───
export interface CompanionSuggestion {
  label: string;
  action: string;
  source: string;
  confidence?: number;
  icon?: string;
}

// ─── Voice State ───
export interface VoiceState {
  mode: "idle" | "listening" | "processing" | "speaking" | "dictating" | "interrupted";
  is_speaking: boolean;
  is_listening: boolean;
  is_dictating: boolean;
  current_text: string;
  volume_level: number;
  active_engine: string;
  voice_available: boolean;
  error?: string;
}

// ─── Privacy Settings ───
export interface PrivacySettings {
  cloud_enabled: boolean;
  cloud_provider: string;
  cloud_model: string;
  allow_screen_context_to_cloud: boolean;
  allow_file_context_to_cloud: boolean;
  allow_memory_context_to_cloud: boolean;
  allow_terminal_context_to_cloud: boolean;
  cloud_requires_redaction: boolean;
}

// ─── Model Routing Info ───
export interface ModelInfo {
  routing: Record<string, string>;
  cloud_enabled: boolean;
  primary_model: string;
  primary_provider: string;
  fallback_model: string;
  coding_model: string;
  embedding_model: string;
}

// ─── Cloud Health ───
export interface CloudHealth {
  reachable: boolean;
  model_available: boolean;
  test_success: boolean;
  error?: string;
  latency_ms: number;
  cloud_enabled: boolean;
}

// ─── Full Companion State ───
export interface CompanionState {
  mode: string;
  active_thread: string;
  active_goal: string;
  recent_continuity: string;
  conversation: CompanionMessage[];
  suggestions: CompanionSuggestion[];
  voice_state: VoiceState;
  model_info: ModelInfo;
  privacy_settings: PrivacySettings;
  is_streaming: boolean;
  cloud_health: CloudHealth;
}


// ═══════════════════════════════════════════════════════
// Phase ARIA-ACTION + AGENTIC Types
// ═══════════════════════════════════════════════════════

export interface AriaTimer {
  id: string;
  label: string;
  duration_seconds: number;
  started_at: string;
  ends_at: string;
  status: "running" | "done" | "cancelled";
  remaining_seconds?: number;
}

export interface AriaReminder {
  id: string;
  text: string;
  due_at: string;
  created_at: string;
  status: "pending" | "fired" | "cancelled";
}

export interface AriaTodo {
  id: string;
  text: string;
  status: "open" | "done";
  linked_thread?: string;
}

export interface AriaEvent {
  title: string;
  body: string;
  type: "timer_done" | "reminder_due" | "";
  fired_at: string;
  channels: {
    notify_send: boolean;
    sound: boolean;
    voice: boolean;
  };
  // Locally-assigned id used by AriaToast for keyed dismissal
  client_id?: string;
}

export interface AriaState {
  timers: AriaTimer[];
  reminders: AriaReminder[];
  todos: AriaTodo[];
  recent_events: AriaEvent[];
  scheduler_running: boolean;
  stats: Record<string, number>;
  source_engine?: string;
  truth?: string;
  agentic_traces_recent?: number;
}

export interface AriaToolSchema {
  name: string;
  description: string;
  risk: "low" | "medium" | "high";
  parameters: any;
}

export interface AriaTraceStep {
  step: number;
  model_text: string;
  tool_calls: { name: string; arguments: Record<string, any>; id?: string }[];
  tool_results: {
    name: string;
    ok: boolean;
    output: Record<string, any>;
    error: string;
    approval_required: boolean;
    risk: string;
  }[];
  blocked_tools: string[];
  elapsed_ms: number;
}

export interface AriaTrace {
  run_id: string;
  started_at: number;
  user_input: string;
  privacy_decision: string;
  cloud_reachable: boolean;
  route: "cloud" | "local" | "";
  steps: AriaTraceStep[];
  final_message: string;
  status:
    | "ok"
    | "budget"
    | "refused"
    | "cloud_down"
    | "error"
    | "approval_required";
  approval_payload: Record<string, any> | null;
  elapsed_ms: number;
}

// ─── Cross-Device Pair UX (Phase Cx-A/D) ───
//
// Distinct from CrossDeviceState above (which is the thread-continuity hint
// for the Current Work strip). These types back the DevicesPanel — peers
// discovered on the LAN, in-progress pair flows, and the activity timeline.

export type PairState =
  | "idle"
  | "pending"
  | "trusted"
  | "rejected"
  | "expired"
  | "cancelled";

export interface CrossDevicePeer {
  device_id: string;
  device_name: string;
  device_role: string;
  address: string;
  port: number;
  fingerprint: string;
  last_seen: number;
  trust_level: 0 | 1 | 2;
  paired_at?: number | null;
  age_seconds: number;
  stale: boolean;
  pubkey_b64?: string | null;
}

export interface CrossDevicePairFlow {
  pair_id: string;
  peer_id: string;
  pin: string;
  started_at: number;
  state: PairState;
  direction: "outgoing" | "incoming";
  error?: string | null;
  completed_at?: number | null;
  peer_fingerprint?: string | null;
}

export interface CrossDevicePeersResponse {
  peers: CrossDevicePeer[];
  running: boolean;
  self?: {
    device_id: string;
    device_name: string;
    device_role: string;
    fingerprint: string;
    port: number;
  };
  error?: string;
}

export interface CrossDevicePairsResponse {
  pairs: CrossDevicePairFlow[];
}

export interface CrossDeviceTimelineEvent {
  id: number;
  ts: number;
  kind: string;
  peer_id?: string | null;
  peer_name?: string | null;
  payload: Record<string, any>;
  age_seconds: number;
  relative: string;
}

export interface CrossDeviceTimelineResponse {
  events: CrossDeviceTimelineEvent[];
  stats: {
    healthy: boolean;
    count: number;
    by_kind?: Record<string, number>;
    peers?: number;
  };
}


// ─── Cross-Device extras (Phase Cx-B/C/F) ───
//
// Resume / conflict / settings / audit / merge envelopes. The "resume"
// shape mirrors the existing detect_cross_device_resume payload so the
// UI's CTA card can render without further normalisation.

export interface CrossDeviceResume {
  type: "resume" | "idle_recovery" | string;
  thread?: string;
  thread_id?: string;
  device: string;
  time_ago: string;
  files: string[];
  action?: "continue" | string;
  confidence: number;
  message: string;
}

export interface CrossDeviceConflict {
  type: "conflict";
  thread_id: string;
  local_device: string;
  other_device: string;
  local_files: string[];
  other_files: string[];
  shared_files: string[];
  local_time: number;
  other_time: number;
  message: string;
  formatted_compare: string;
}

export interface CrossDeviceEnvelope {
  resume: CrossDeviceResume | null;
  ambient_label: string | null;
  conflict: CrossDeviceConflict | null;
}

export interface CrossDeviceSettings {
  local_only: boolean;
  thread_sync_excluded: string[];
  updated_at?: number;
}

export interface CrossDeviceAuditEvent {
  id: number;
  ts: number;
  kind: string;
  peer_id?: string | null;
  peer_name?: string | null;
  payload: Record<string, any>;
  age_seconds: number;
  relative: string;
  source?: string;
}

export interface CrossDeviceMergeConflict {
  field: string;
  resolution: string;
  // Field-specific extras:
  local?: any;
  other?: any;
  only_local?: string[];
  only_other?: string[];
}

export interface CrossDeviceMergeResult {
  descriptor: {
    files: string[];
    actions: Array<[string, number]>;
    last_seen: number;
    workspace: string;
  };
  conflicts: CrossDeviceMergeConflict[];
}
