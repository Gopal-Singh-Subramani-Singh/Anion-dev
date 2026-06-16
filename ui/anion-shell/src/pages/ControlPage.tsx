import React, { useState, useEffect } from "react";
import { getResourceState, getTriageStatus, getSnapshots, getActivity, applyResourcePolicy, resetResourcePolicies, createSnapshot, restoreSnapshot, addGoal, updateGoal, API_BASE } from "../lib/api";
import { getAuthStatus, getDriveStatus, pushToDrive, AuthStatus, DriveStatus } from "../lib/api";
import { useGoals } from "../hooks/useGoals";
import { notify } from "../hooks/useNotifications";
import { GoalCard } from "../components/GoalCard";
import { ResourceState } from "../lib/types";
import { AriaTraceCard } from "../components/AriaTraceCard";

import { Archive, Activity, Shield, Zap, Plus, RotateCcw, Check, X, Target, AlertTriangle, Camera, Cloud, Upload } from "lucide-react";

export function ControlPage() {
  const { goals, refresh: refreshGoals } = useGoals();
  const [resources, setResources] = useState<ResourceState | null>(null);
  const [triage, setTriage] = useState<any>(null);
  const [snapshots, setSnapshots] = useState<any[]>([]);
  const [activities, setActivities] = useState<any[]>([]);
  const [policies, setPolicies] = useState<any[]>([]);
  const [pressure, setPressure] = useState<any>(null);
  const [applyingPolicy, setApplyingPolicy] = useState(false);
  const [creatingSnapshot, setCreatingSnapshot] = useState(false);
  const [showGoalForm, setShowGoalForm] = useState(false);
  const [newGoalTitle, setNewGoalTitle] = useState("");
  const [newGoalDesc, setNewGoalDesc] = useState("");
  const [savingGoal, setSavingGoal] = useState(false);

  // Cloud sync (optional Google Drive push)
  const [auth, setAuth] = useState<AuthStatus>({ signed_in: false, client_configured: false });
  const [drive, setDrive] = useState<DriveStatus>({ available: false, signed_in: false });
  const [pushBusy, setPushBusy] = useState(false);
  const [pushNote, setPushNote] = useState("");
  const [pushFeedback, setPushFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const refreshSync = async () => {
    const [a, d] = await Promise.all([getAuthStatus(), getDriveStatus()]);
    setAuth(a);
    setDrive(d);
  };

  useEffect(() => { refreshSync(); }, []);

  const handlePushToDrive = async () => {
    setPushBusy(true);
    setPushFeedback(null);
    const r = await pushToDrive(pushNote);
    setPushBusy(false);
    if (r.ok) {
      setPushFeedback({ kind: "ok", text: `Pushed to Drive · ${r.data?.filename || "snapshot"}` });
      setPushNote("");
      refreshSync();
    } else {
      setPushFeedback({ kind: "err", text: r.error || "Push failed." });
    }
    window.setTimeout(() => setPushFeedback(null), 5000);
  };

  useEffect(() => {
    const fetchAll = async () => {
      // Resources
      try {
        const res = await fetch(`${API_BASE}/api/resource_state`);
        const json = await res.json();
        if (json.ok && json.data) {
          if (json.data.stats) {
            setResources({
              ...json.data.stats,
              disk_percent: json.data.stats.disk_percent || 0,
              active_processes: json.data.stats.active_processes || json.data.top_processes?.length || 0,
            });
          }
          if (json.data.pressure) setPressure(json.data.pressure);
          if (json.data.active_policies) setPolicies(json.data.active_policies);
        }
      } catch {}

      getTriageStatus().then(setTriage);
      getSnapshots().then(setSnapshots);
      getActivity().then(setActivities);
    };
    fetchAll();
    const iv = setInterval(fetchAll, 5000);
    return () => clearInterval(iv);
  }, []);

  const handleApplyPolicy = async () => {
    setApplyingPolicy(true);
    try {
      const result = await applyResourcePolicy();
      if (result) {
        setPolicies(prev => [...prev, result]);
      }
    } catch {}
    setApplyingPolicy(false);
  };

  const handleResetPolicies = async () => {
    await resetResourcePolicies();
    setPolicies([]);
  };

  const handleCreateSnapshot = async () => {
    setCreatingSnapshot(true);
    try {
      await createSnapshot("UI checkpoint");
      notify({ kind: "success", title: "Snapshot Created", body: "UI checkpoint saved." });
      const newSnaps = await getSnapshots();
      setSnapshots(newSnaps);
    } catch {
      notify({ kind: "error", title: "Snapshot Failed", body: "Failed to create checkpoint." });
    }
    setCreatingSnapshot(false);
  };

  const ResourceMeter = ({ label, value, color }: { label: string; value: number; color: string }) => (
    <div style={{ flex: "1 1 120px", minWidth: 120 }}>
      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
        <span style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>{label}</span>
        <span style={{ fontSize: "var(--text-xs)", fontWeight: 600, color }}>{value}%</span>
      </div>
      <div style={{ height: 4, borderRadius: 2, background: "var(--color-border-subtle)" }}>
        <div style={{
          height: "100%", borderRadius: 2, width: `${value}%`,
          background: color, transition: "width 0.5s ease",
        }} />
      </div>
    </div>
  );

  return (
    <div id="control-page" style={{ height: "100%", overflowY: "auto", padding: 24 }}>
      {/* Resources */}
      <div className="animate-slide-up" style={{ marginBottom: 32 }}>
        <div className="section-label">Resource control</div>
        {resources ? (
          <div className="card" style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
            <ResourceMeter label="CPU" value={resources.cpu_percent}
              color={resources.cpu_percent > 80 ? "var(--color-status-error)" : resources.cpu_percent > 50 ? "var(--color-status-warning)" : "var(--color-status-healthy)"} />
            <ResourceMeter label="Memory" value={resources.memory_percent}
              color={resources.memory_percent > 80 ? "var(--color-status-error)" : resources.memory_percent > 60 ? "var(--color-status-warning)" : "var(--color-status-healthy)"} />
            <ResourceMeter label="Disk" value={resources.disk_percent}
              color={resources.disk_percent > 90 ? "var(--color-status-error)" : resources.disk_percent > 70 ? "var(--color-status-warning)" : "var(--color-status-healthy)"} />
            <div style={{ flex: "1 1 120px", minWidth: 120, display: "flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>Processes</span>
              <span style={{ fontSize: "var(--text-md)", fontWeight: 600, color: "var(--color-text-primary)" }}>
                {resources.active_processes}
              </span>
            </div>
          </div>
        ) : (
          <div className="card" style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span className="status-dot status-dot--idle" />
            <span style={{ fontSize: "var(--text-sm)", color: "var(--color-text-muted)" }}>
              Anion backend is not reachable. Resource data unavailable.
            </span>
          </div>
        )}

        {/* Resource Policies */}
        {(pressure || policies.length > 0) && (
          <div style={{ marginTop: 12, display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            {pressure && pressure.level !== "normal" && (
              <span style={{
                padding: "4px 12px", borderRadius: 20, fontSize: 11, fontWeight: 600,
                background: pressure.level === "high" ? "rgba(239,68,68,0.15)" : "rgba(245,158,11,0.15)",
                color: pressure.level === "high" ? "#ef4444" : "#f59e0b",
              }}>
                <Zap size={10} /> {pressure.level} pressure
              </span>
            )}
            <button onClick={handleApplyPolicy} disabled={applyingPolicy}
              style={{
                padding: "6px 14px", borderRadius: 16, fontSize: 11, fontWeight: 600,
                background: "rgba(139,124,246,0.12)", color: "var(--color-accent-primary)",
                border: "1px solid rgba(139,124,246,0.2)", cursor: "pointer",
              }}
            >
              <Shield size={10} /> {applyingPolicy ? "Applying..." : "Apply Policy"}
            </button>
            {policies.length > 0 && (
              <button onClick={handleResetPolicies}
                style={{
                  padding: "6px 14px", borderRadius: 16, fontSize: 11, fontWeight: 600,
                  background: "rgba(255,255,255,0.04)", color: "var(--color-text-muted)",
                  border: "1px solid var(--color-border-subtle)", cursor: "pointer",
                }}
              >
                <RotateCcw size={10} /> Reset ({policies.length})
              </button>
            )}
          </div>
        )}
      </div>

      {/* Cloud sync — optional Google Drive push */}
      <div className="animate-slide-up" style={{ marginBottom: 32 }}>
        <div className="section-label" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Cloud size={14} color="var(--color-accent-primary)" /> Cloud sync
          <span style={{
            marginLeft: 8, fontSize: 9, fontWeight: 600, padding: "2px 8px", borderRadius: 8,
            background: "rgba(255,255,255,0.05)", color: "var(--color-text-muted)",
          }}>OPTIONAL</span>
        </div>
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {!auth.signed_in ? (
            <div style={{ display: "flex", alignItems: "center", gap: 12, color: "var(--color-text-secondary)", fontSize: 13 }}>
              <AlertTriangle size={14} color="#facc15" />
              <span>
                Sign in with Google (top-right of the app) to enable Drive push.
                {!auth.client_configured && (
                  <span style={{ marginLeft: 6, fontSize: 11, color: "var(--color-text-muted)" }}>
                    (Build is missing OAuth client — set <code>ANION_GOOGLE_CLIENT_ID</code>.)
                  </span>
                )}
              </span>
            </div>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: "var(--color-text-secondary)" }}>
                <Check size={14} color="#22c55e" />
                Signed in as <strong style={{ color: "var(--color-text-primary)" }}>{auth.email || auth.name}</strong>
              </div>
              <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <input
                  type="text"
                  placeholder="Optional note (e.g. 'end of day')"
                  value={pushNote}
                  onChange={(e) => setPushNote(e.target.value)}
                  style={{
                    flex: "1 1 240px", minWidth: 200,
                    padding: "8px 14px", borderRadius: 999,
                    background: "var(--color-bg-base)",
                    border: "1px solid var(--color-border-subtle)",
                    color: "var(--color-text-primary)", outline: "none",
                    fontSize: 12,
                  }}
                />
                <button
                  type="button"
                  onClick={handlePushToDrive}
                  disabled={pushBusy}
                  style={{
                    display: "inline-flex", alignItems: "center", gap: 8,
                    padding: "8px 16px", borderRadius: 999,
                    background: pushBusy ? "rgba(56,189,248,0.18)" : "linear-gradient(135deg,#38bdf8,#a855f7)",
                    color: pushBusy ? "#38bdf8" : "#0a0f19",
                    border: "none", fontWeight: 700, fontSize: 12,
                    cursor: pushBusy ? "default" : "pointer",
                  }}
                >
                  <Upload size={12} /> {pushBusy ? "Pushing…" : "Push to Drive"}
                </button>
              </div>
              {drive.last_push && (
                <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>
                  Last push: {drive.last_push.filename}
                  {drive.last_push.uploaded_at && (
                    <> · {new Date(drive.last_push.uploaded_at * 1000).toLocaleString()}</>
                  )}
                  {drive.last_push.size_bytes !== undefined && (
                    <> · {(drive.last_push.size_bytes / 1024).toFixed(1)} KB</>
                  )}
                </div>
              )}
              {pushFeedback && (
                <div style={{
                  padding: "8px 12px", borderRadius: 8, fontSize: 12,
                  background: pushFeedback.kind === "ok" ? "rgba(34,197,94,0.15)" : "rgba(239,68,68,0.15)",
                  color: pushFeedback.kind === "ok" ? "#86efac" : "#fca5a5",
                }}>
                  {pushFeedback.text}
                </div>
              )}
              <div style={{ fontSize: 11, color: "var(--color-text-muted)" }}>
                Pushes a snapshot of your role assignments and ARIA vault to a hidden Drive app folder. Tokens are never uploaded.
              </div>
            </>
          )}
        </div>
      </div>

      {/* Goals — LIVE from backend with inline creation */}
      <div className="animate-slide-up stagger-1" style={{ marginBottom: 32 }}>
        <div className="section-label" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Target size={14} color="var(--color-accent-primary)" /> Active Goals
          <button onClick={() => setShowGoalForm(!showGoalForm)}
            style={{
              marginLeft: "auto", padding: "4px 12px", borderRadius: 12, fontSize: 10, fontWeight: 600,
              background: showGoalForm ? "rgba(239,68,68,0.12)" : "rgba(139,124,246,0.12)",
              color: showGoalForm ? "#ef4444" : "var(--color-accent-primary)",
              border: `1px solid ${showGoalForm ? "rgba(239,68,68,0.2)" : "rgba(139,124,246,0.2)"}`,
              cursor: "pointer", display: "flex", alignItems: "center", gap: 4,
            }}
          >
            {showGoalForm ? <><X size={10} /> Cancel</> : <><Plus size={10} /> New Goal</>}
          </button>
        </div>

        {/* Inline Goal Creation Form */}
        {showGoalForm && (
          <div className="card" style={{ marginBottom: 16, padding: 16, borderLeft: "3px solid var(--color-accent-primary)" }}>
            <input
              value={newGoalTitle}
              onChange={e => setNewGoalTitle(e.target.value)}
              placeholder="Goal title (e.g. Ship v2 auth module)"
              style={{
                width: "100%", padding: "8px 12px", marginBottom: 10, borderRadius: 8,
                background: "rgba(255,255,255,0.04)", border: "1px solid var(--color-border-subtle)",
                color: "var(--color-text-primary)", fontSize: 13,
              }}
            />
            <textarea
              value={newGoalDesc}
              onChange={e => setNewGoalDesc(e.target.value)}
              placeholder="Description (optional)"
              rows={2}
              style={{
                width: "100%", padding: "8px 12px", marginBottom: 12, borderRadius: 8, resize: "vertical",
                background: "rgba(255,255,255,0.04)", border: "1px solid var(--color-border-subtle)",
                color: "var(--color-text-primary)", fontSize: 12, lineHeight: 1.5,
              }}
            />
            <button
              disabled={!newGoalTitle.trim() || savingGoal}
              onClick={async () => {
                setSavingGoal(true);
                await addGoal(newGoalTitle.trim(), newGoalDesc.trim(), 5);
                setNewGoalTitle("");
                setNewGoalDesc("");
                setShowGoalForm(false);
                setSavingGoal(false);
                refreshGoals();
              }}
              style={{
                padding: "6px 18px", borderRadius: 16, fontSize: 11, fontWeight: 600,
                background: newGoalTitle.trim() ? "var(--color-accent-primary)" : "rgba(255,255,255,0.06)",
                color: newGoalTitle.trim() ? "#fff" : "var(--color-text-muted)",
                border: "none", cursor: newGoalTitle.trim() ? "pointer" : "default",
                display: "flex", alignItems: "center", gap: 6,
                opacity: savingGoal ? 0.6 : 1,
              }}
            >
              <Check size={12} /> {savingGoal ? "Saving..." : "Create Goal"}
            </button>
          </div>
        )}

        {goals.length === 0 && !showGoalForm ? (
          <div className="empty-state">
            <div className="empty-state-icon"><Target size={32} color="var(--color-text-muted)" style={{ opacity: 0.4 }} /></div>
            <div className="empty-state-title">No active goals</div>
            <div className="empty-state-text">Click "New Goal" above to track your objectives, or Anion will suggest them from your work.</div>
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 12 }}>
            {goals.map((goal, i) => (
              <div key={goal.id} className="animate-slide-up" style={{ animationDelay: `${i * 60}ms`, position: "relative" }}>
                <GoalCard goal={goal} />
                {/* Goal action buttons */}
                <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                  <button
                    onClick={async () => { await updateGoal(goal.id, "done", "Completed from UI"); refreshGoals(); notify({ kind: "success", title: "Goal Completed", body: goal.title }); }}
                    style={{
                      flex: 1, padding: "5px 0", borderRadius: 8, fontSize: 10, fontWeight: 600,
                      background: "rgba(52,211,153,0.08)", color: "var(--color-status-healthy)",
                      border: "1px solid rgba(52,211,153,0.15)", cursor: "pointer",
                      display: "flex", alignItems: "center", justifyContent: "center", gap: 4,
                    }}
                  >
                    <Check size={10} /> Complete
                  </button>
                  <button
                    onClick={async () => { await updateGoal(goal.id, "archived"); refreshGoals(); notify({ kind: "info", title: "Goal Archived", body: goal.title }); }}
                    style={{
                      flex: 1, padding: "5px 0", borderRadius: 8, fontSize: 10, fontWeight: 600,
                      background: "rgba(255,255,255,0.03)", color: "var(--color-text-muted)",
                      border: "1px solid var(--color-border-subtle)", cursor: "pointer",
                      display: "flex", alignItems: "center", justifyContent: "center", gap: 4,
                    }}
                  >
                    <Archive size={10} /> Archive
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="animate-slide-up stagger-2" style={{ marginBottom: 32 }}>
        <div className="section-label">Triage</div>
        {triage && triage.issues && triage.issues.length > 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {triage.issues.slice(0, 5).map((issue: any, i: number) => (
              <div key={issue.id || i} className="card" style={{
                display: "flex", alignItems: "center", gap: 12,
                borderLeft: "2px solid var(--color-status-warning)",
              }}>
                <AlertTriangle size={14} color="var(--color-status-warning)" />
                <div style={{ flex: 1 }}>
                  <div style={{ fontSize: "var(--text-sm)", color: "var(--color-text-primary)" }}>
                    {issue.title || issue.description || "Issue detected"}
                  </div>
                  {issue.path && (
                    <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginTop: 2 }}>
                      {issue.path}
                    </div>
                  )}
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  <button onClick={async () => {
                    await fetch(`${API_BASE}/api/triage/action`, {
                      method: "POST", headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ action_id: issue.id || `triage-${i}`, resolution: "fix" })
                    }).catch(() => null);
                    setTriage((prev: any) => prev ? { ...prev, issues: prev.issues.filter((_: any, j: number) => j !== i) } : prev);
                    notify({ kind: "success", title: "Action Resolved", body: issue.title || issue.description });
                  }} style={{
                    padding: "3px 10px", borderRadius: 8, fontSize: 10, fontWeight: 600,
                    background: "rgba(168,85,247,0.15)", color: "#c084fc",
                    border: "1px solid rgba(168,85,247,0.3)", cursor: "pointer",
                  }}>Fix</button>
                  <button onClick={async () => {
                    await fetch(`${API_BASE}/api/triage/action`, {
                      method: "POST", headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ action_id: issue.id || `triage-${i}`, resolution: "ignore" })
                    }).catch(() => null);
                    setTriage((prev: any) => prev ? { ...prev, issues: prev.issues.filter((_: any, j: number) => j !== i) } : prev);
                    notify({ kind: "info", title: "Action Ignored", body: issue.title || issue.description });
                  }} style={{
                    padding: "3px 10px", borderRadius: 8, fontSize: 10, fontWeight: 600,
                    background: "rgba(255,255,255,0.04)", color: "var(--color-text-muted)",
                    border: "1px solid var(--color-border-subtle)", cursor: "pointer",
                  }}>Ignore</button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="card" style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span className="status-dot status-dot--active" />
            <span style={{ fontSize: "var(--text-sm)", color: "var(--color-text-secondary)" }}>
              System is clean — no issues detected
            </span>
          </div>
        )}
      </div>

      {/* System Snapshots — Real from backend */}
      <div className="animate-slide-up stagger-3" style={{ marginBottom: 32 }}>
        <div className="section-label" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Archive size={14} /> Time Travel
          <button onClick={handleCreateSnapshot} disabled={creatingSnapshot}
            style={{
              marginLeft: "auto", padding: "4px 12px", borderRadius: 12, fontSize: 10, fontWeight: 600,
              background: "rgba(139,124,246,0.12)", color: "var(--color-accent-primary)",
              border: "1px solid rgba(139,124,246,0.2)", cursor: "pointer", display: "flex", alignItems: "center", gap: 4,
            }}
          >
            <Plus size={10} /> {creatingSnapshot ? "Creating..." : "Create Checkpoint"}
          </button>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {snapshots.length === 0 ? (
            <div className="card" style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
              No snapshots available. Create one above or from the terminal with <code>anion snapshot</code>.
            </div>
          ) : (
            snapshots.slice(0, 8).map((snap, i) => (
              <div key={snap.id || i} className="card" style={{ padding: "12px 16px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <Camera size={14} color="var(--color-text-muted)" />
                  <div>
                    <div style={{ color: "var(--color-text-primary)", fontSize: "var(--text-sm)", fontWeight: 500 }}>{snap.label || snap.name || "Snapshot"}</div>
                    <div style={{ color: "var(--color-text-muted)", fontSize: "var(--text-xs)" }}>
                      {snap.backend || "file_copy"} · {snap.scope_type || "workspace"}
                    </div>
                  </div>
                </div>
                <button onClick={async () => {
                  try {
                    await restoreSnapshot(snap.id);
                    notify({ kind: "success", title: "Snapshot Restored", body: `Restored ${snap.label || snap.name}` });
                  } catch (e) {
                    notify({ kind: "error", title: "Restore Failed", body: "Could not restore the snapshot." });
                  }
                }} style={{ background: "rgba(255,255,255,0.05)", border: "1px solid var(--color-border-subtle)", padding: "4px 12px", borderRadius: 12, color: "var(--color-text-secondary)", fontSize: "var(--text-xs)", cursor: "pointer" }}>
                  Restore
                </button>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Activity Log — from REAL daemon events */}
      <div className="animate-slide-up stagger-4" style={{ marginBottom: 32 }}>
        <div className="section-label" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Activity size={14} /> Activity Log
        </div>
        {activities.length === 0 ? (
          <div className="card" style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span className="status-dot status-dot--idle" />
            <span style={{ fontSize: "var(--text-sm)", color: "var(--color-text-muted)" }}>
              No recent activity events. Activity will appear as you use the system.
            </span>
          </div>
        ) : (
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12, maxHeight: 300, overflowY: "auto" }}>
            {activities.slice(0, 20).map((act, i) => (
              <div key={i} style={{ display: "flex", gap: 12, fontSize: "var(--text-xs)" }}>
                <span style={{ color: "var(--color-text-muted)", fontFamily: "var(--font-mono)", minWidth: 60, flexShrink: 0 }}>
                  {act.timestamp ? new Date(typeof act.timestamp === 'number' && act.timestamp < 10000000000 ? act.timestamp * 1000 : act.timestamp).toLocaleTimeString() : "—"}
                </span>
                <span style={{ color: "var(--color-accent-primary)", width: 80, flexShrink: 0, fontWeight: 600 }}>
                  [{act.source || "system"}]
                </span>
                <span style={{ color: "var(--color-text-secondary)" }}>
                  {act.action || act.event || "—"}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Readiness — LIVE from backend checks */}
      <ReadinessCard />
    </div>
  );
}

// ─── System Readiness Card — LIVE health checks ───
function ReadinessCard() {
  const [checks, setChecks] = useState<{name: string; status: "ready" | "degraded" | "down"; detail: string}[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const BASE = API_BASE;
    const runChecks = async () => {
      const results: {name: string; status: "ready" | "degraded" | "down"; detail: string}[] = [];

      // Check daemon
      try {
        const r = await fetch(`${BASE}/api/ping`);
        const j = await r.json();
        results.push({ name: "Daemon", status: j.ok ? "ready" : "degraded", detail: j.ok ? "Connected" : "Unreachable" });
      } catch { results.push({ name: "Daemon", status: "down", detail: "Cannot connect" }); }

      // Check Deep Context
      try {
        const r = await fetch(`${BASE}/api/deep_context`);
        const j = await r.json();
        results.push({ name: "Deep Context", status: j.ok ? "ready" : "degraded", detail: j.ok ? "Active" : "Not available" });
      } catch { results.push({ name: "Deep Context", status: "degraded", detail: "Not reachable" }); }

      // Check Semantic Threads
      try {
        const r = await fetch(`${BASE}/api/threads`);
        const j = await r.json();
        const count = j.data?.threads?.length || 0;
        results.push({ name: "Semantic Threads", status: j.ok ? "ready" : "degraded", detail: `${count} threads` });
      } catch { results.push({ name: "Semantic Threads", status: "degraded", detail: "Offline" }); }

      // Check Brain
      try {
        const r = await fetch(`${BASE}/api/brain_state`);
        const j = await r.json();
        results.push({ name: "Brain", status: j.ok ? "ready" : "degraded", detail: j.ok ? "Active" : "Unavailable" });
      } catch { results.push({ name: "Brain", status: "degraded", detail: "Offline" }); }

      // Check Live Assistant (Ollama)
      try {
        const r = await fetch(`${BASE}/api/models`);
        const j = await r.json();
        const installed = j.data?.models?.filter((m: any) => m.installed)?.length || 0;
        results.push({ name: "Live Assistant", status: installed > 0 ? "ready" : "degraded", detail: installed > 0 ? `${installed} models` : "No models" });
      } catch { results.push({ name: "Live Assistant", status: "degraded", detail: "Ollama offline" }); }

      // Check Cross-Device
      try {
        const r = await fetch(`${BASE}/api/cross_device`);
        const j = await r.json();
        const configured = j.ok && j.data?.configured !== false;
        results.push({ name: "Cross-Device", status: configured ? "ready" : "degraded", detail: configured ? "Configured" : "Not configured" });
      } catch { results.push({ name: "Cross-Device", status: "degraded", detail: "Not configured" }); }

      setChecks(results);
      setLoading(false);
    };

    runChecks();
    const iv = setInterval(runChecks, 15000);
    return () => clearInterval(iv);
  }, []);

  const ready = checks.filter(c => c.status === "ready").length;
  const total = checks.length || 1;
  const score = Math.round((ready / total) * 100);
  const scoreColor = score >= 80 ? "var(--color-status-healthy)" : score >= 50 ? "var(--color-status-warning)" : "var(--color-status-error)";

  const statusDotColor = (s: string) => s === "ready" ? "var(--color-status-healthy)" : s === "degraded" ? "var(--color-status-warning)" : "var(--color-status-error)";

  return (
    <div className="animate-slide-up stagger-5" style={{ marginBottom: 32 }}>
      <div className="section-label">System Readiness</div>
      {loading ? (
        <div className="card skeleton" style={{ height: 100 }} />
      ) : (
        <div className="card" style={{ padding: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 12 }}>
            <div style={{ fontSize: "var(--text-lg)", fontWeight: 600, color: scoreColor }}>
              Anion readiness: {score}%
            </div>
            <div style={{
              width: 120, height: 6, borderRadius: 3, background: "var(--color-border-subtle)", overflow: "hidden",
            }}>
              <div style={{ width: `${score}%`, height: "100%", borderRadius: 3, background: scoreColor, transition: "width 0.5s ease" }} />
            </div>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {checks.map((c, i) => (
              <div key={i} style={{
                display: "flex", alignItems: "center", gap: 6, padding: "4px 10px",
                background: "rgba(255,255,255,0.02)", borderRadius: 8,
                border: "1px solid var(--color-border-subtle)", fontSize: 11,
              }}>
                <span style={{ width: 6, height: 6, borderRadius: "50%", background: statusDotColor(c.status), flexShrink: 0 }} />
                <span style={{ color: "var(--color-text-secondary)", fontWeight: 500 }}>{c.name}</span>
                <span style={{ color: "var(--color-text-muted)", fontSize: 10 }}>{c.detail}</span>
              </div>
            ))}
          </div>
        </div>
      )}
      <div style={{ marginTop: 24 }}>
        <AriaTraceCard />
      </div>
    </div>
  );
}
