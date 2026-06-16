import React from "react";
import { Bell, Timer } from "lucide-react";
import { useAmbientState } from "../hooks/useAmbientState";
import { useAnticipation } from "../hooks/useAnticipation";
import { useAriaState } from "../hooks/useAriaState";
import { cancelAriaTimer } from "../lib/api";
import { PresenceAvatar } from "./PresenceAvatar";
import { PomodoroWidget } from "./PomodoroWidget";
import { MediaWidget } from "./MediaWidget";

/** Format a remaining-seconds count as "Hh Mm" / "Mm Ss" / "Ns". */
function formatRemaining(sec: number): string {
  if (sec <= 0) return "0s";
  if (sec >= 3600) {
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    return `${h}h ${m}m`;
  }
  if (sec >= 60) {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return s > 0 ? `${m}m ${s}s` : `${m}m`;
  }
  return `${sec}s`;
}

export function AmbientBar() {
  const ambient = useAmbientState();
  const anticipation = useAnticipation();
  const aria = useAriaState(2000);

  if (!ambient) return null;

  const runningTimers = (aria.timers || []).filter((t) => t.status === "running");
  const nextTimer = runningTimers[0];
  const pendingReminders = (aria.reminders || []).filter(
    (r) => r.status === "pending",
  );

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        padding: "0 16px",
        height: "40px",
        width: "100%",
        backgroundColor: "var(--color-bg-surface-glass)",
        backdropFilter: "blur(12px)",
        borderBottom: "1px solid var(--color-border-subtle)",
        color: "var(--color-text-secondary)",
        fontSize: "13px",
        gap: "16px",
      }}
    >
      <PresenceAvatar
        status={ambient.status}
        emoji={ambient.status_emoji}
        accentColor={ambient.accent_color}
      />
      <span style={{ color: "var(--color-text-primary)" }}>
        {ambient.workspace}
      </span>
      <span>{ambient.session_duration}</span>
      {ambient.focus_context && (
        <span style={{ opacity: 0.7 }}>{ambient.focus_context}</span>
      )}

      {nextTimer && (
        <AriaTimerChip
          label={nextTimer.label || "Timer"}
          remaining={nextTimer.remaining_seconds || 0}
          onCancel={() => cancelAriaTimer(nextTimer.id)}
        />
      )}
      {pendingReminders.length > 0 && (
        <span
          aria-label={`${pendingReminders.length} pending reminders`}
          title={pendingReminders
            .slice(0, 5)
            .map((r) => `• ${r.text}`)
            .join("\n")}
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 6,
            padding: "2px 10px",
            borderRadius: 999,
            background: "rgba(255,255,255,0.04)",
            border: "1px solid var(--color-border-subtle)",
            color: "var(--color-text-secondary)",
            fontSize: 12,
          }}
        >
          <Bell size={11} /> {pendingReminders.length}
        </span>
      )}

      <PomodoroWidget />
      <MediaWidget />

      <div style={{ flex: 1 }} />
      {ambient.nudge_preview && (
        <span style={{ color: "var(--color-accent-primary)" }}>
          {ambient.nudge_preview}
        </span>
      )}
      {!ambient.nudge_preview && anticipation && (
        <span
          style={{ color: "var(--color-accent-primary)", opacity: 0.8 }}
          className="animate-fade-in"
        >
          {anticipation.user_facing_text}
        </span>
      )}
    </div>
  );
}

function AriaTimerChip({
  label,
  remaining,
  onCancel,
}: {
  label: string;
  remaining: number;
  onCancel: () => void;
}) {
  return (
    <span
      role="status"
      aria-label={`${label} timer, ${formatRemaining(remaining)} remaining`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 8,
        padding: "2px 10px",
        borderRadius: 999,
        background: "rgba(64, 156, 255, 0.12)",
        border: "1px solid rgba(64, 156, 255, 0.45)",
        color: "var(--color-text-primary)",
        fontSize: 12,
        fontVariantNumeric: "tabular-nums",
      }}
    >
      <Timer size={12} style={{ opacity: 0.85 }} />
      <span>{label}</span>
      <span style={{ opacity: 0.85 }}>·</span>
      <span>{formatRemaining(remaining)}</span>
      <button
        type="button"
        onClick={onCancel}
        aria-label={`Cancel ${label} timer`}
        style={{
          marginLeft: 4,
          background: "transparent",
          border: "none",
          color: "var(--color-text-secondary)",
          cursor: "pointer",
          fontSize: 14,
          lineHeight: 1,
          padding: 0,
        }}
      >
        ×
      </button>
    </span>
  );
}
