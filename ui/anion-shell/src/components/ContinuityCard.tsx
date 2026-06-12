import React, { useState } from "react";
import { ContinuityEntry } from "../lib/types";
import { motion } from "framer-motion";
import { Clock, Lightbulb, RefreshCw, AlertTriangle } from "lucide-react";

interface ContinuityCardProps {
  entry: ContinuityEntry;
}

export function ContinuityCard({ entry }: ContinuityCardProps) {
  const [hovered, setHovered] = useState(false);

  const typeConfig: Record<string, { icon: React.ReactNode; accent: string }> = {
    session: { icon: <Clock size={16} />, accent: "var(--color-accent-primary)" },
    insight: { icon: <Lightbulb size={16} />, accent: "var(--color-status-info)" },
    pattern: { icon: <RefreshCw size={16} />, accent: "var(--color-status-warning)" },
    unresolved: { icon: <AlertTriangle size={16} />, accent: "var(--color-status-error)" },
  };

  const config = typeConfig[entry.type] || typeConfig.session;

  return (
    <motion.div
      id={`continuity-${entry.id}`}
      className="card"
      onHoverStart={() => setHovered(true)}
      onHoverEnd={() => setHovered(false)}
      whileHover={{ x: 4, backgroundColor: "var(--color-bg-card-hover)" }}
      transition={{ type: "spring", stiffness: 400, damping: 30 }}
      style={{
        borderLeft: `3px solid ${config.accent}`,
        padding: "16px",
      }}
    >
      {/* Time header */}
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
        <span style={{ color: config.accent, display: "flex" }}>{config.icon}</span>
        {entry.relative_time && (
          <span style={{ fontSize: "var(--text-xs)", fontWeight: 600, color: "var(--color-text-secondary)" }}>
            {entry.relative_time}
          </span>
        )}
        {entry.thread_name && (
          <span className="tag" style={{ marginLeft: "auto", fontSize: "var(--text-xs)" }}>
            {entry.thread_name}
          </span>
        )}
      </div>

      {/* Summary */}
      <div style={{
        fontSize: "var(--text-sm)", color: "var(--color-text-primary)",
        lineHeight: "var(--leading-relaxed)",
      }}>
        {entry.summary}
      </div>

      <div style={{ marginTop: 12, fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>
        <div style={{ marginBottom: 4 }}><strong>Linked thread:</strong> {entry.thread_name || "None"}</div>
        <div style={{ marginBottom: 4 }}><strong>Evidence:</strong> Analyzed from recent file activity</div>
        <div><strong>Suggested action:</strong> Resume focus on this context</div>
      </div>

      {/* Open issues */}
      {entry.open_issues && entry.open_issues.length > 0 && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--color-border-subtle)" }}>
          <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 6, fontWeight: 500 }}>
            Open issues:
          </div>
          {entry.open_issues.map((issue, i) => (
            <div key={i} style={{
              fontSize: "var(--text-xs)", color: "var(--color-status-warning)",
              paddingLeft: 4, display: "flex", gap: 8, alignItems: "flex-start", marginBottom: 4
            }}>
              <span style={{ fontSize: 8, marginTop: 3 }}>●</span>
              <span style={{ lineHeight: 1.4 }}>{issue}</span>
            </div>
          ))}
        </div>
      )}

      {/* Recurring indicator */}
      {entry.recurring && (
        <div style={{
          marginTop: 10, fontSize: "var(--text-xs)", color: config.accent,
          display: "flex", alignItems: "center", gap: 6, fontWeight: 500
        }}>
          <RefreshCw size={12} /> Recurring pattern
        </div>
      )}
    </motion.div>
  );
}
