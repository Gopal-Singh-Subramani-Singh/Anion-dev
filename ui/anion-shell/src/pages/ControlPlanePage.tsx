import React, { useState, useCallback } from "react";
import { motion } from "framer-motion";
import {
  Activity, ShieldCheck, ShieldAlert, KeyRound, Clock, CloudOff, Cloud,
  CheckCircle2, XCircle, Cpu, Server, Trash2, Pause, Play, RefreshCw
} from "lucide-react";
import { usePolling } from "../hooks/usePolling";
import {
  fetchMetricsSnapshot, fetchOS, fetchAudit, fetchCapabilities, fetchJobs,
  setToolCapability, sumMetric, gaugeValue, toggleJob, deleteJob,
  MetricsSnapshot, OSSnapshot, AuditView, CapabilitiesSnapshot, JobInfo,
} from "../lib/api";

// Sum a counter filtered to a label value (e.g. route=local, outcome=denied).
function sumWhere(snap: MetricsSnapshot, name: string, key: string, val: string): number {
  return (snap.counters[name] || [])
    .filter((s) => s.labels[key] === val)
    .reduce((a, s) => a + (s.value || 0), 0);
}

function Stat({ label, value, accent }: { label: string; value: React.ReactNode; accent?: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <span className="section-label" style={{ marginBottom: 0 }}>{label}</span>
      <span className="mono tabular" style={{ fontSize: "var(--text-lg)", color: accent || "var(--color-text-primary)" }}>
        {value}
      </span>
    </div>
  );
}

function Panel({ icon, title, right, children }: {
  icon: React.ReactNode; title: string; right?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <div className="card" style={{ display: "flex", flexDirection: "column", gap: "var(--spacing-4)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "var(--spacing-2)" }}>
        <span style={{ color: "var(--color-accent-primary)", display: "flex" }}>{icon}</span>
        <span className="section-title" style={{ fontSize: "var(--text-md)" }}>{title}</span>
        <span style={{ marginLeft: "auto" }}>{right}</span>
      </div>
      {children}
    </div>
  );
}

export function ControlPlanePage() {
  const [metrics, setMetrics] = useState<MetricsSnapshot>({ counters: {}, gauges: {}, histograms: {} });
  const [os, setOs] = useState<OSSnapshot | null>(null);
  const [audit, setAudit] = useState<AuditView | null>(null);
  const [caps, setCaps] = useState<CapabilitiesSnapshot | null>(null);
  const [jobs, setJobs] = useState<JobInfo[]>([]);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const refresh = useCallback(async () => {
    setIsRefreshing(true);
    try {
      const [m, o, a, c, j] = await Promise.all([
        fetchMetricsSnapshot(), fetchOS(), fetchAudit(), fetchCapabilities(), fetchJobs(),
      ]);
      setMetrics(m); setOs(o); setAudit(a); setCaps(c); setJobs(j.jobs);
    } finally {
      setTimeout(() => setIsRefreshing(false), 500); // Minimum spin duration
    }
  }, []);
  usePolling(refresh, 5000);

  const toggleTool = async (name: string, deny: boolean) => {
    const next = await setToolCapability(name, deny ? "grant" : "revoke");
    if (next) setCaps(next);
  };

  const handleToggleJob = async (id: string, enabled: boolean) => {
    const res = await toggleJob(id, enabled);
    if (res) setJobs(res.jobs);
  };

  const handleDeleteJob = async (id: string) => {
    const res = await deleteJob(id);
    if (res) setJobs(res.jobs);
  };

  const cloudOn = gaugeValue(metrics, "anion_cloud_enabled") === 1;
  const refused = sumMetric(metrics, "anion_cloud_calls_refused_total");
  const allowed = sumMetric(metrics, "anion_cloud_calls_allowed_total");
  const localTokens = sumWhere(metrics, "anion_model_tokens_total", "route", "local");
  const cloudTokens = sumWhere(metrics, "anion_model_tokens_total", "route", "cloud");
  const actionsTotal = sumMetric(metrics, "anion_guardrail_actions_total");
  const actionsDenied = sumWhere(metrics, "anion_guardrail_actions_total", "outcome", "denied");
  const modelLatency = (metrics.histograms["anion_model_latency_ms"] || [])[0] as any;

  return (
    <motion.div
      initial={{ opacity: 0 }} animate={{ opacity: 1 }}
      style={{ height: "100%", overflowY: "auto", padding: "var(--spacing-5)" }}
    >
      <div style={{ marginBottom: "var(--spacing-5)" }}>
        <span className="section-label">Control Plane</span>
        <div className="section-title">Observe · Decide · Coordinate</div>
      </div>

      <div style={{
        display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
        gap: "var(--spacing-4)",
      }}>
        {/* ─── Observability ─── */}
        <Panel 
          icon={<Server size={15} />} 
          title="Host & Observability"
          right={
            <button 
              className="icon-btn" 
              onClick={refresh} 
              title="Refresh Metrics"
              style={{ padding: "var(--spacing-1)", color: "var(--color-text-muted)" }}
            >
              <RefreshCw size={14} className={isRefreshing ? "animate-spin" : ""} />
            </button>
          }
        >
          {os ? (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3,1fr)", gap: "var(--spacing-4)" }}>
              <Stat label="Load (1m)" value={os.load1 ?? "—"} />
              <Stat label="Processes" value={os.processes ?? "—"} />
              <Stat label="Memory" value={os.mem_used_percent != null ? `${os.mem_used_percent}%` : "—"}
                accent={os.mem_used_percent != null && os.mem_used_percent > 85 ? "var(--color-status-warning)" : undefined} />
              <Stat label="Failed Units" value={os.systemd_failed_count}
                accent={os.systemd_failed_count > 0 ? "var(--color-status-error)" : "var(--color-status-healthy)"} />
              <Stat label="Updates" value={os.pending_updates >= 0 ? os.pending_updates : "—"} />
            </div>
          ) : <div className="empty-state-text">OS metrics unavailable.</div>}
          {modelLatency && (
            <div style={{ display: "flex", gap: "var(--spacing-5)", borderTop: "1px solid var(--color-border-subtle)", paddingTop: "var(--spacing-3)" }}>
              <Stat label="Model p50" value={`${modelLatency.p50}ms`} />
              <Stat label="p95" value={`${modelLatency.p95}ms`} />
              <Stat label="p99" value={`${modelLatency.p99}ms`} />
            </div>
          )}
        </Panel>

        {/* ─── Cost & Cloud Guard ─── */}
        <Panel
          icon={cloudOn ? <Cloud size={15} /> : <CloudOff size={15} />}
          title="Cost & Cloud Guard"
          right={
            <span className="tag" style={{
              color: cloudOn ? "var(--color-status-warning)" : "var(--color-status-healthy)",
              background: "transparent", borderColor: "var(--color-border-strong)",
            }}>
              {cloudOn ? "CLOUD ON" : "LOCAL-ONLY"}
            </span>
          }
        >
          <div style={{ display: "grid", gridTemplateColumns: "repeat(2,1fr)", gap: "var(--spacing-4)" }}>
            <Stat label="Cloud calls refused" value={refused}
              accent={refused > 0 ? "var(--color-status-info)" : undefined} />
            <Stat label="Cloud calls allowed" value={allowed}
              accent={allowed > 0 ? "var(--color-status-warning)" : undefined} />
            <Stat label="Local tokens" value={localTokens} />
            <Stat label="Cloud tokens" value={cloudTokens} />
          </div>
          <div className="card-subtitle" style={{ fontSize: "var(--text-xs)" }}>
            {refused > 0
              ? `${refused} paid call(s) avoided — ran locally instead.`
              : "No cloud calls attempted."}
          </div>
        </Panel>

        {/* ─── Audit ─── */}
        <Panel
          icon={audit?.verified ? <ShieldCheck size={15} /> : <ShieldAlert size={15} />}
          title="Audit Log"
          right={
            <span className="tag" style={{
              color: audit?.verified ? "var(--color-status-healthy)" : "var(--color-status-error)",
              background: "transparent", borderColor: "var(--color-border-strong)",
            }}>
              {audit?.verified ? "CHAIN VERIFIED" : `BROKEN @${audit?.broken_seq}`}
            </span>
          }
        >
          <div className="card-meta">{audit?.count ?? 0} entries · head <span className="mono">{audit?.head || "—"}</span></div>
          <div style={{ display: "flex", flexDirection: "column", gap: "var(--spacing-1)", maxHeight: 220, overflowY: "auto" }}>
            {(audit?.entries || []).slice(0, 30).map((e) => (
              <div key={e.seq} style={{
                display: "flex", alignItems: "center", gap: "var(--spacing-2)",
                fontSize: "var(--text-xs)", padding: "4px 0",
                borderBottom: "1px solid var(--color-border-subtle)",
              }}>
                <span className="mono" style={{ color: "var(--color-text-dim)", width: 32 }}>#{e.seq}</span>
                <span style={{ color: "var(--color-text-secondary)", flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {e.payload?.kind || "event"}
                </span>
                <span style={{ color: e.payload?.outcome === "denied" ? "var(--color-status-error)" : "var(--color-status-healthy)" }}>
                  {e.payload?.outcome || "—"}
                </span>
                <span className="mono" style={{ color: "var(--color-text-dim)" }}>{e.hash}</span>
              </div>
            ))}
            {(!audit || audit.entries.length === 0) && <div className="empty-state-text">No audited actions yet.</div>}
          </div>
        </Panel>

        {/* ─── Capabilities ─── */}
        <Panel icon={<KeyRound size={15} />} title="Capability Matrix"
          right={<span className="card-meta">policy → {actionsDenied}/{actionsTotal} denied</span>}>
          {caps ? (
            <>
              <div className="section-label" style={{ marginBottom: "var(--spacing-1)" }}>Tools</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "var(--spacing-2)" }}>
                {Array.from(new Set([...caps.tools.deny, ...caps.tools.allow, ...caps.tools.local_only])).map((t) => {
                  const denied = caps.tools.deny.includes(t);
                  return (
                    <button key={t} className="tag" onClick={() => toggleTool(t, denied)}
                      title={denied ? "Click to grant" : "Click to revoke"}
                      style={{
                        cursor: "pointer",
                        color: denied ? "var(--color-status-error)" : "var(--color-status-healthy)",
                        background: "transparent",
                        borderColor: denied ? "var(--color-status-error)" : "var(--color-border-strong)",
                      }}>
                      {denied ? <XCircle size={11} /> : <CheckCircle2 size={11} />}
                      {t}
                    </button>
                  );
                })}
                {caps.tools.deny.length === 0 && caps.tools.allow.length === 0 && caps.tools.local_only.length === 0 && (
                  <span className="empty-state-text">Default-allow; no overrides.</span>
                )}
              </div>
              <div className="section-label" style={{ marginBottom: "var(--spacing-1)" }}>Protected paths (write-denied)</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "var(--spacing-2)" }}>
                {(caps.paths?.write?.deny || []).map((p) => (
                  <span key={p} className="tag mono" style={{ color: "var(--color-status-error)", background: "transparent" }}>{p}</span>
                ))}
              </div>
            </>
          ) : <div className="empty-state-text">Capability matrix unavailable.</div>}
        </Panel>

        {/* ─── Jobs ─── */}
        <Panel icon={<Clock size={15} />} title="Scheduled Automations"
          right={<span className="card-meta">{jobs.length} job(s)</span>}>
          {jobs.length ? (
            <div style={{ display: "flex", flexDirection: "column", gap: "var(--spacing-2)" }}>
              {jobs.map((j) => (
                <div key={j.id} style={{ display: "flex", alignItems: "center", gap: "var(--spacing-2)", fontSize: "var(--text-sm)" }}>
                  <span className={`status-dot ${j.enabled ? "status-dot--active" : "status-dot--idle"}`} />
                  <span style={{ flex: 1 }}>{j.id} <span className="mono" style={{ color: "var(--color-text-muted)" }}>· {j.func}</span></span>
                  <span className="mono card-meta">every {j.interval_s}s · {j.runs} runs</span>
                  {j.last_error && <span style={{ color: "var(--color-status-error)" }} title={j.last_error}><XCircle size={12} /></span>}
                  <button className="icon-btn" onClick={() => handleToggleJob(j.id, !j.enabled)} title={j.enabled ? "Pause" : "Resume"} style={{ padding: "var(--spacing-1)", marginLeft: "var(--spacing-2)" }}>
                    {j.enabled ? <Pause size={14} /> : <Play size={14} />}
                  </button>
                  <button className="icon-btn" onClick={() => handleDeleteJob(j.id)} title="Delete Job" style={{ padding: "var(--spacing-1)", color: "var(--color-status-error)" }}>
                    <Trash2 size={14} />
                  </button>
                </div>
              ))}
            </div>
          ) : <div className="empty-state-text">No automations scheduled.</div>}
        </Panel>
      </div>
    </motion.div>
  );
}
