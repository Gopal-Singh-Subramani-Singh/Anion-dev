import React, { useState } from "react";
import { Goal } from "../lib/types";
import { motion } from "framer-motion";
import { Target, CheckCircle2, AlertCircle, PlayCircle, ArrowRight } from "lucide-react";

interface GoalCardProps {
  goal: Goal;
  onSelect?: (goal: Goal) => void;
}

export function GoalCard({ goal, onSelect }: GoalCardProps) {
  const [hovered, setHovered] = useState(false);

  const statusConfig: Record<string, { color: string; label: string; icon: React.ReactNode }> = {
    active: { color: "var(--color-status-healthy)", label: "Active", icon: <PlayCircle size={14} /> },
    paused: { color: "var(--color-status-warning)", label: "Paused", icon: <AlertCircle size={14} /> },
    completed: { color: "var(--color-accent-primary)", label: "Done", icon: <CheckCircle2 size={14} /> },
    blocked: { color: "var(--color-status-error)", label: "Blocked", icon: <AlertCircle size={14} /> },
  };

  const config = statusConfig[goal.status] || statusConfig.active;

  return (
    <motion.div
      id={`goal-card-${goal.id}`}
      onClick={() => onSelect?.(goal)}
      onHoverStart={() => setHovered(true)}
      onHoverEnd={() => setHovered(false)}
      whileHover={{ y: -4, boxShadow: "0 12px 30px rgba(0,0,0,0.4)" }}
      whileTap={{ scale: 0.98, y: 0 }}
      transition={{ type: "spring", stiffness: 400, damping: 25 }}
      className="card"
      style={{
        cursor: onSelect ? "pointer" : "default",
        borderColor: hovered ? "var(--color-border-subtle)" : "var(--color-border-card)",
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <Target size={18} color={config.color} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="card-title">{goal.title}</div>
        </div>
        <span className="tag" style={{ 
          color: config.color, background: `${config.color}15`, 
          borderColor: `${config.color}25`,
          display: "flex", alignItems: "center", gap: 4
        }}>
          {config.icon}
          {config.label}
        </span>
      </div>

      {/* Progress bar */}
      <div style={{ margin: "8px 0", height: 4, borderRadius: 2, background: "var(--color-border-subtle)", overflow: "hidden" }}>
        <motion.div 
          initial={{ width: 0 }}
          animate={{ width: `${goal.progress}%` }}
          transition={{ duration: 1, ease: "easeOut" }}
          style={{
            height: "100%", borderRadius: 2,
            background: `linear-gradient(90deg, ${config.color}, var(--color-accent-primary))`
          }} 
        />
      </div>
      <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 12, fontWeight: 500 }}>
        {goal.progress}% complete
      </div>

      {/* Linked threads */}
      {goal.linked_threads.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
          <span style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)" }}>Linked semantic thread:</span>
          {goal.linked_threads.map((t, i) => (
            <span key={i} className="tag" style={{ fontSize: "var(--text-xs)", padding: "2px 8px" }}>
              {t}
            </span>
          ))}
        </div>
      )}

      {/* Blockers */}
      {goal.blockers && goal.blockers.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <div style={{ fontSize: "var(--text-xs)", color: "var(--color-status-error)", fontWeight: 600, marginBottom: 6, display: "flex", alignItems: "center", gap: 4 }}>
            <AlertCircle size={12} />
            Blockers:
          </div>
          {goal.blockers.map((b, i) => (
            <div key={i} style={{ fontSize: "var(--text-xs)", color: "var(--color-text-secondary)", paddingLeft: 8, display: "flex", gap: 8, alignItems: "flex-start", marginBottom: 4 }}>
              <span style={{ color: "var(--color-status-error)", fontSize: 8, marginTop: 3 }}>●</span>
              <span style={{ lineHeight: 1.4 }}>{b}</span>
            </div>
          ))}
        </div>
      )}

      {/* Recent work */}
      {goal.recent_work && goal.recent_work.length > 0 && (
        <div style={{ paddingTop: 10, borderTop: "1px solid var(--color-border-subtle)" }}>
          <div style={{ fontSize: "var(--text-xs)", color: "var(--color-text-muted)", marginBottom: 6, fontWeight: 500 }}>Evidence: Progress:</div>
          {goal.recent_work.slice(0, 3).map((w, i) => (
            <div key={i} style={{ fontSize: "var(--text-xs)", color: "var(--color-text-secondary)", display: "flex", gap: 6, alignItems: "flex-start", marginBottom: 4 }}>
              <CheckCircle2 size={12} color="var(--color-status-healthy)" style={{ flexShrink: 0, marginTop: 1 }} />
              <span style={{ lineHeight: 1.4 }}>{w}</span>
            </div>
          ))}
        </div>
      )}

      {/* Suggested next step */}
      {goal.suggested_next && (
        <motion.div 
          whileHover={{ x: 4 }}
          style={{
            marginTop: 10, padding: "8px 12px",
            fontSize: "var(--text-xs)", color: "var(--color-accent-primary)",
            background: "var(--color-accent-subtle)", borderRadius: "var(--radius-sm)",
            border: "1px solid rgba(139,124,246,0.1)",
            display: "flex", gap: 8, alignItems: "center",
            fontWeight: 500, cursor: "pointer"
          }}
        >
          <ArrowRight size={14} />
          Next action: {goal.suggested_next}
        </motion.div>
      )}
    </motion.div>
  );
}
