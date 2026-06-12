import React from "react";
import { SemanticThread, Goal, ContinuityEntry, CrossDeviceState } from "../lib/types";
import { ThreadCard } from "./ThreadCard";
import {
  Zap,
  Wind,
  Camera,
  Activity,
  Target,
  ArrowRight,
} from "lucide-react";
import { API_BASE, createSnapshot, applyResourcePolicy, applyCleanup } from "../lib/api";

interface SemanticDockProps {
  activeThread: SemanticThread | null;
  relatedThreads: SemanticThread[];
  activeGoal: Goal | null;
  continuity: ContinuityEntry[];
  crossDevice?: CrossDeviceState | null;
  onThreadSelect?: (thread: SemanticThread) => void;
}

interface QuickTool {
  icon: React.ReactNode;
  label: string;
  op: string;
  color?: string;
}

const QUICK_TOOLS: QuickTool[] = [
  {
    icon: <Zap size={16} strokeWidth={2.25} />,
    label: "Focus Compute",
    op: "boost_compute",
    color: "var(--color-accent-primary)",
  },
  {
    icon: <Wind size={16} strokeWidth={2.25} />,
    label: "Clean Stale",
    op: "cleanup_threads",
    color: "var(--color-status-active)",
  },
  {
    icon: <Camera size={16} strokeWidth={2.25} />,
    label: "Snapshot",
    op: "snapshot",
    color: "var(--color-status-info)",
  },
  {
    icon: <Activity size={16} strokeWidth={2.25} />,
    label: "Triage System",
    op: "triage",
    color: "var(--color-status-warning)",
  },
];

function runRpc(op: string) {
  if (op === "snapshot") {
    createSnapshot("Manual Snapshot").then(() => {
      window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "success", title: "Snapshot Created", body: "Manual UI checkpoint saved." } }));
    }).catch(() => {});
    return;
  }
  if (op === "boost_compute") {
    applyResourcePolicy().then(() => {
      window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "success", title: "Compute Boosted", body: "Resource policies re-applied successfully." } }));
    }).catch(() => {});
    return;
  }
  if (op === "cleanup_threads") {
    applyCleanup().then(() => {
      window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "success", title: "Stale Threads Cleaned", body: "Old unused semantic threads and test data cleaned." } }));
    }).catch(() => {});
    return;
  }
  if (op === "triage") {
    window.dispatchEvent(new CustomEvent("notify", { detail: { kind: "info", title: "Triage System", body: "Please visit the Control Plane dashboard to review detailed triage issues." } }));
    return;
  }
  fetch(`${API_BASE}/api/rpc`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ op }),
  }).catch(() => {});
}

export function SemanticDock({
  activeThread,
  relatedThreads,
  activeGoal,
  continuity,
  crossDevice,
  onThreadSelect,
}: SemanticDockProps) {
  return (
    <div
      id="semantic-dock"
      style={{
        width: "var(--dock-width)",
        height: "100%",
        background: "var(--color-bg-dock)",
        borderRight: "1px solid var(--color-border-subtle)",
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
      }}
    >
      {/* Active Thread */}
      <section style={{ padding: "var(--spacing-4) var(--spacing-3) var(--spacing-3)" }}>
        <div className="section-label">Active Thread</div>
        {activeThread ? (
          <div className="thread-active-card">
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--spacing-2)",
                marginBottom: "var(--spacing-1)",
              }}
            >
              <span className="status-dot status-dot--active" aria-hidden="true" />
              <span
                style={{
                  fontSize: "var(--text-sm)",
                  fontWeight: "var(--weight-semibold)" as any,
                  color: "var(--color-text-primary)",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
                title={activeThread.name}
              >
                {activeThread.name}
              </span>
            </div>
            {activeThread.summary && (
              <div
                style={{
                  fontSize: "var(--text-xs)",
                  color: "var(--color-text-secondary)",
                  lineHeight: "var(--leading-relaxed)",
                }}
              >
                {activeThread.summary}
              </div>
            )}
            {activeThread.progress !== undefined && (
              <div className="thread-active-card__progress" aria-label="Progress">
                <div
                  className="thread-active-card__progress-fill"
                  style={{ width: `${activeThread.progress}%` }}
                />
              </div>
            )}
          </div>
        ) : (
          <div
            style={{
              fontSize: "var(--text-xs)",
              color: "var(--color-text-muted)",
              padding: "var(--spacing-2)",
            }}
          >
            No active thread detected
          </div>
        )}
      </section>

      {/* Quick Tools */}
      <section style={{ padding: "0 var(--spacing-3) var(--spacing-4)" }}>
        <div className="section-label">Quick Tools</div>
        <div className="tool-grid">
          {QUICK_TOOLS.map((t) => (
            <button
              key={t.op}
              type="button"
              className="tool-tile"
              onClick={() => runRpc(t.op)}
              title={t.label}
              aria-label={t.label}
            >
              <span style={{ color: t.color, display: "inline-flex" }}>{t.icon}</span>
              <span className="tool-tile__label">{t.label}</span>
            </button>
          ))}
        </div>
      </section>

      {/* Related Threads */}
      {relatedThreads && relatedThreads.length > 0 && (
        <section style={{ padding: "0 var(--spacing-3) var(--spacing-3)" }}>
          <div className="section-label">Related</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            {relatedThreads.slice(0, 4).map((t) => (
              <ThreadCard key={t.id} thread={t} compact onSelect={onThreadSelect} />
            ))}
          </div>
        </section>
      )}

      {/* Current Goal */}
      {activeGoal && (
        <section style={{ padding: "0 var(--spacing-3) var(--spacing-3)" }}>
          <div className="section-label">Current Goal</div>
          <div className="card" style={{ padding: "var(--spacing-3)" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--spacing-2)",
                marginBottom: "var(--spacing-1)",
              }}
            >
              <Target size={13} style={{ color: "var(--color-status-healthy)", flexShrink: 0 }} />
              <span
                style={{
                  fontSize: "var(--text-sm)",
                  fontWeight: "var(--weight-medium)" as any,
                  color: "var(--color-text-primary)",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
                title={activeGoal.title}
              >
                {activeGoal.title}
              </span>
            </div>
            <div
              style={{
                marginTop: "var(--spacing-2)",
                height: 3,
                borderRadius: 2,
                background: "var(--color-border-subtle)",
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  height: "100%",
                  width: `${activeGoal.progress}%`,
                  background: "var(--color-status-healthy)",
                  borderRadius: 2,
                  transition: "width var(--dur-slow) var(--ease-out)",
                }}
              />
            </div>
            <div
              className="mono tabular"
              style={{
                marginTop: 4,
                fontSize: "var(--text-2xs)",
                color: "var(--color-text-muted)",
              }}
            >
              {activeGoal.progress}% complete
            </div>
            {activeGoal.suggested_next && (
              <div
                style={{
                  marginTop: "var(--spacing-2)",
                  display: "flex",
                  alignItems: "center",
                  gap: "var(--spacing-1)",
                  fontSize: "var(--text-xs)",
                  color: "var(--color-accent-primary)",
                }}
              >
                <ArrowRight size={11} style={{ flexShrink: 0 }} />
                <span
                  style={{
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                  title={activeGoal.suggested_next}
                >
                  {activeGoal.suggested_next}
                </span>
              </div>
            )}
          </div>
        </section>
      )}

      {/* Devices */}
      {crossDevice && crossDevice.devices && crossDevice.devices.length > 0 && (
        <section style={{ padding: "0 var(--spacing-3) var(--spacing-3)" }}>
          <div className="section-label">Devices</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {crossDevice.devices.map((d, i) => (
              <div
                key={i}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "var(--spacing-2)",
                  padding: "6px 10px",
                  fontSize: "var(--text-xs)",
                  borderRadius: "var(--radius-sm)",
                  background:
                    d.status === "active"
                      ? "rgba(16,185,129,0.06)"
                      : "transparent",
                  border: "1px solid var(--color-border-card)",
                }}
              >
                <span
                  className={`status-dot status-dot--${
                    d.status === "active" ? "active" : "idle"
                  }`}
                  aria-hidden="true"
                />
                <span
                  style={{
                    color: "var(--color-text-secondary)",
                    fontWeight: "var(--weight-medium)" as any,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {d.name}
                </span>
                <span
                  className="mono"
                  style={{
                    color: "var(--color-text-muted)",
                    marginLeft: "auto",
                    fontSize: "var(--text-2xs)",
                  }}
                >
                  {d.last_seen}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Recent Continuity */}
      {continuity && continuity.length > 0 && (
        <section
          style={{
            flex: 1,
            padding: "0 var(--spacing-3) var(--spacing-3)",
            overflowY: "auto",
            minHeight: 0,
          }}
        >
          <div className="section-label">Recent Context</div>
          <div style={{ display: "flex", flexDirection: "column", gap: "var(--spacing-2)" }}>
            {continuity.slice(0, 3).map((entry) => (
              <div
                key={entry.id}
                style={{
                  padding: "var(--spacing-2) var(--spacing-3)",
                  fontSize: "var(--text-xs)",
                  color: "var(--color-text-secondary)",
                  lineHeight: "var(--leading-relaxed)",
                  borderLeft: "2px solid var(--color-border-subtle)",
                  borderRadius: "0 var(--radius-sm) var(--radius-sm) 0",
                  background: "var(--color-bg-card)",
                }}
              >
                {entry.relative_time && (
                  <span
                    className="mono"
                    style={{
                      fontWeight: "var(--weight-semibold)" as any,
                      color: "var(--color-text-muted)",
                      marginRight: "var(--spacing-2)",
                      fontSize: "var(--text-2xs)",
                      textTransform: "uppercase",
                      letterSpacing: 0.6,
                    }}
                  >
                    {entry.relative_time}
                  </span>
                )}
                {entry.summary}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
