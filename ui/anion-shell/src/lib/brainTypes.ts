// Phase UX-K++ Brain Types

export interface BrainNode {
  id: string;
  label: string;
  zone: "core" | "awareness" | "memory" | "action";
  color: string;
  status: "active" | "idle" | "degraded" | "down";
  latency_ms: number;
  detail: Record<string, any>;
  // Computed at render time
  x?: number;
  y?: number;
  radius?: number;
  glowIntensity?: number;
  breathPhase?: number;
}

export interface BrainEdge {
  from: string;
  to: string;
  type: "core" | "awareness" | "memory" | "action" | "cross";
}

export interface BrainPulse {
  path: string[];
  type: "assistant" | "semantic" | "resource" | "triage" | "time_travel";
  label: string;
}

export interface BrainHealth {
  total: number;
  active: number;
  degraded: number;
  down: number;
  overall: "healthy" | "degraded" | "critical" | "unknown";
}

export interface BrainState {
  nodes: BrainNode[];
  edges: BrainEdge[];
  pulses: BrainPulse[];
  health: BrainHealth;
  current_activity: string;
  mood: "Healthy" | "Focused" | "Under Load" | "Recovering" | "Offline" | "Idle";
  current_thread: string;
  recent_thoughts: string[];
  timestamp: number;
}

export interface SuggestedAction {
  id: string;
  label: string;
  description: string;
  icon: string;
  type: "explain" | "review" | "snapshot" | "focus" | "triage";
}

// Positions for neural layout (normalized 0-1)
export const ZONE_CONFIG: Record<string, { cx: number; cy: number; color: string; glowColor: string }> = {
  core: { cx: 0.5, cy: 0.38, color: "#a855f7", glowColor: "rgba(168,85,247,0.5)" },
  awareness: { cx: 0.22, cy: 0.42, color: "#06b6d4", glowColor: "rgba(6,182,212,0.5)" },
  memory: { cx: 0.78, cy: 0.42, color: "#3b82f6", glowColor: "rgba(59,130,246,0.5)" },
  action: { cx: 0.5, cy: 0.72, color: "#22c55e", glowColor: "rgba(34,197,94,0.5)" },
};

export const STATUS_COLORS: Record<string, string> = {
  active: "#22c55e",
  idle: "#3b82f6",
  degraded: "#f59e0b",
  down: "#ef4444",
};

export const PULSE_STYLES: Record<string, { color: string; speed: number; size: number }> = {
  assistant: { color: "#a855f7", speed: 2.0, size: 4 },
  semantic: { color: "#3b82f6", speed: 1.5, size: 3 },
  resource: { color: "#22c55e", speed: 3.0, size: 3 },
  triage: { color: "#f59e0b", speed: 1.0, size: 5 },
  time_travel: { color: "#6366f1", speed: 0.7, size: 6 },
};
