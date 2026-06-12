import React, { useEffect, useState } from "react";
import { SemanticThread } from "../lib/types";
import { motion } from "framer-motion";
import { Cloud, CloudOff } from "lucide-react";
import {
  getCrossDeviceSettings,
  setThreadSyncExcluded,
} from "../lib/api";

interface ThreadCardProps {
  thread: SemanticThread;
  compact?: boolean;
  onSelect?: (thread: SemanticThread) => void;
}

export function ThreadCard({ thread, compact, onSelect }: ThreadCardProps) {
  const [hovered, setHovered] = useState(false);
  const [excluded, setExcluded] = useState(false);
  const [excludeBusy, setExcludeBusy] = useState(false);

  // Fetch global settings once on mount; cheap endpoint, fine to repeat
  // when many cards mount because the bridge is local.
  useEffect(() => {
    let cancelled = false;
    getCrossDeviceSettings().then((s) => {
      if (!cancelled) {
        setExcluded(s.thread_sync_excluded.includes(thread.slug || ""));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [thread.slug]);

  const toggleExcluded = async (
    e: React.MouseEvent<HTMLButtonElement>,
  ) => {
    e.stopPropagation();
    if (!thread.slug || excludeBusy) return;
    const next = !excluded;
    setExcludeBusy(true);
    setExcluded(next); // optimistic
    try {
      const result = await setThreadSyncExcluded(thread.slug, next);
      if (result && Array.isArray(result.thread_sync_excluded)) {
        setExcluded(result.thread_sync_excluded.includes(thread.slug));
      }
    } finally {
      setExcludeBusy(false);
    }
  };

  const statusColors: Record<string, string> = {
    active: "var(--color-status-healthy)",
    recent: "var(--color-accent-primary)",
    archived: "var(--color-text-muted)",
    "cross-device": "var(--color-status-info)",
  };

  if (compact) {
    return (
      <motion.button
        id={`thread-compact-${thread.slug}`}
        onClick={() => onSelect?.(thread)}
        onHoverStart={() => setHovered(true)}
        onHoverEnd={() => setHovered(false)}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        whileHover={{ scale: 1.02, backgroundColor: "var(--color-bg-card-hover)" }}
        whileTap={{ scale: 0.98 }}
        style={{
          display: "flex", alignItems: "center", gap: 10,
          padding: "8px 12px", width: "100%", textAlign: "left",
          borderRadius: "var(--radius-sm)",
          background: "transparent",
          cursor: "pointer",
          border: "none",
          outline: "none"
        }}
      >
        <span className="status-dot" style={{
          background: statusColors[thread.status] || "var(--color-text-muted)",
          boxShadow: thread.status === "active" ? `0 0 8px ${statusColors.active}` : "none",
        }} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: "var(--text-sm)", fontWeight: 500, color: "var(--color-text-primary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {thread.name}
          </div>
          {thread.last_active_relative && (
            <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
              {thread.last_active_relative}
            </div>
          )}
        </div>
        {thread.progress !== undefined && thread.progress > 0 && (
          <div style={{ width: 28, height: 28, position: "relative" }}>
            <svg width={28} height={28} viewBox="0 0 28 28">
              <circle cx={14} cy={14} r={11} fill="none" stroke="var(--color-border-subtle)" strokeWidth={2} />
              <circle cx={14} cy={14} r={11} fill="none"
                stroke={statusColors[thread.status] || "var(--color-accent-primary)"}
                strokeWidth={2} strokeLinecap="round"
                strokeDasharray={`${thread.progress * 0.69} 69`}
                transform="rotate(-90 14 14)"
                style={{ transition: "stroke-dasharray 0.8s cubic-bezier(0.2, 0.8, 0.2, 1)" }}
              />
            </svg>
            <span style={{
              position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 8, fontWeight: 600, color: "var(--color-text-secondary)",
            }}>
              {thread.progress}
            </span>
          </div>
        )}
      </motion.button>
    );
  }

  return (
    <motion.div
      id={`thread-card-${thread.slug}`}
      onClick={() => onSelect?.(thread)}
      onHoverStart={() => setHovered(true)}
      onHoverEnd={() => setHovered(false)}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      whileHover={{ y: -4, boxShadow: "0 12px 30px rgba(0,0,0,0.4)" }}
      whileTap={{ scale: 0.98, y: 0 }}
      transition={{ type: "spring", stiffness: 400, damping: 25 }}
      className="card"
      style={{
        cursor: "pointer",
        borderColor: hovered ? "var(--color-border-subtle)" : "var(--color-border-card)",
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", alignItems: "flex-start", gap: 10, marginBottom: 8 }}>
        <span className="status-dot" style={{
          background: statusColors[thread.status] || "var(--color-text-muted)",
          boxShadow: thread.status === "active" ? `0 0 10px ${statusColors.active}` : "none",
          marginTop: 5,
        }} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="card-title">{thread.name}</div>
          <div className="card-subtitle" style={{ WebkitLineClamp: 2, display: "-webkit-box", WebkitBoxOrient: "vertical", overflow: "hidden" }}>
            {thread.summary}
          </div>
        </div>
        {thread.progress !== undefined && thread.progress > 0 && (
          <div style={{ width: 36, height: 36, position: "relative", flexShrink: 0 }}>
            <svg width={36} height={36} viewBox="0 0 36 36">
              <circle cx={18} cy={18} r={15} fill="none" stroke="var(--color-border-subtle)" strokeWidth={2} />
              <circle cx={18} cy={18} r={15} fill="none"
                stroke={statusColors[thread.status] || "var(--color-accent-primary)"}
                strokeWidth={2} strokeLinecap="round"
                strokeDasharray={`${thread.progress * 0.94} 94`}
                transform="rotate(-90 18 18)"
                style={{ transition: "stroke-dasharray 1s cubic-bezier(0.2, 0.8, 0.2, 1)" }}
              />
            </svg>
            <span style={{
              position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 10, fontWeight: 600, color: "var(--color-text-secondary)",
            }}>
              {thread.progress}%
            </span>
          </div>
        )}
      </div>

      {/* Meta row */}
      <div className="card-meta" style={{ marginTop: 12, flexWrap: "wrap", gap: 8 }}>
        {thread.key_files.length > 0 && (
          <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
            {thread.key_files.length}
          </span>
        )}
        {thread.linked_goals.length > 0 && (
          <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/></svg>
            {thread.linked_goals.length}
          </span>
        )}
        {thread.devices && thread.devices.length > 1 && (
          <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="5" y="2" width="14" height="20" rx="2" ry="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>
            {thread.devices.length}
          </span>
        )}
        {thread.last_active_relative && (
          <span style={{ marginLeft: "auto", opacity: 0.7 }}>{thread.last_active_relative}</span>
        )}
      </div>

      <div style={{ marginTop: 8, display: "flex", gap: 12, alignItems: "center", fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
        <span style={{ fontFamily: "monospace" }}>/semantic/thread/{thread.slug}</span>
        <button style={{ 
          background: "rgba(255,255,255,0.05)", border: "1px solid rgba(255,255,255,0.1)", 
          borderRadius: 4, padding: "2px 8px", cursor: "pointer", color: "var(--color-text-secondary)" 
        }}>Open Folder</button>
        <button
          type="button"
          onClick={toggleExcluded}
          disabled={excludeBusy || !thread.slug}
          aria-pressed={excluded}
          title={
            excluded
              ? "This thread is excluded from cross-device sync"
              : "Exclude this thread from cross-device sync"
          }
          style={{
            marginLeft: "auto",
            background: excluded
              ? "rgba(245,158,11,0.12)"
              : "rgba(255,255,255,0.04)",
            border: `1px solid ${
              excluded ? "rgba(245,158,11,0.4)" : "rgba(255,255,255,0.1)"
            }`,
            borderRadius: 4,
            padding: "2px 8px",
            cursor: excludeBusy ? "wait" : "pointer",
            color: excluded
              ? "var(--color-status-warning)"
              : "var(--color-text-secondary)",
            display: "inline-flex",
            alignItems: "center",
            gap: 4,
            fontSize: "var(--text-2xs)",
          }}
        >
          {excluded ? <CloudOff size={10} /> : <Cloud size={10} />}
          {excluded ? "Local only" : "Synced"}
        </button>
      </div>

      {/* Recent changes */}
      {thread.recent_changes && thread.recent_changes.length > 0 && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--color-border-subtle)" }}>
          <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 6, fontWeight: 500 }}>Recent Activity</div>
          {thread.recent_changes.slice(0, 2).map((change, i) => (
            <div key={i} style={{ fontSize: "var(--text-xs)", color: "var(--color-text-secondary)", padding: "2px 0", display: "flex", alignItems: "flex-start", gap: 6 }}>
              <span style={{ color: "var(--color-accent-primary)", fontSize: 10, marginTop: 2 }}>●</span>
              <span style={{ lineHeight: 1.4 }}>{change}</span>
            </div>
          ))}
        </div>
      )}
    </motion.div>
  );
}
