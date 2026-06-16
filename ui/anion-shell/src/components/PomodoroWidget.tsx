import React, { useEffect, useState, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Play, Pause, RotateCcw, SkipForward, Timer } from "lucide-react";
import {
  getPomodoroStatus,
  startPomodoro,
  pausePomodoro,
  resumePomodoro,
  resetPomodoro,
  skipPomodoroPhase,
} from "../lib/api";

interface PomodoroStatus {
  running: boolean;
  paused: boolean;
  phase: "focus" | "short_break" | "long_break";
  remaining_seconds: number;
  current_round: number;
  total_rounds: number;
}

const PHASE_META: Record<
  string,
  { label: string; color: string; glow: string }
> = {
  focus: {
    label: "Focus",
    color: "rgba(157, 141, 249, 1)",
    glow: "rgba(157, 141, 249, 0.25)",
  },
  short_break: {
    label: "Break",
    color: "rgba(16, 185, 129, 1)",
    glow: "rgba(16, 185, 129, 0.25)",
  },
  long_break: {
    label: "Long Break",
    color: "rgba(59, 130, 246, 1)",
    glow: "rgba(59, 130, 246, 0.25)",
  },
};

/**
 * PomodoroWidget — compact header pill (no alwaysShow = header-only, hide when idle)
 *                 or expanded card (alwaysShow = profile menu, always visible)
 */
export function PomodoroWidget({
  alwaysShow = false,
}: {
  alwaysShow?: boolean;
}) {
  const [status, setStatus] = useState<PomodoroStatus | null>(null);

  const refresh = useCallback(async () => {
    try {
      const res = await getPomodoroStatus();
      if (res && res.remaining_seconds !== undefined) setStatus(res);
    } catch {
      /* backend unreachable */
    }
  }, []);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 1000);
    return () => clearInterval(id);
  }, [refresh]);

  // ── header pill mode (hide when idle) ──────────────────
  if (!alwaysShow) {
    if (!status || !status.running) return null;
    return <PomodoroHeaderPill status={status} onRefresh={refresh} />;
  }

  // ── expanded card mode (always show in profile menu) ───
  return <PomodoroCard status={status} onRefresh={refresh} />;
}

/* ─── Compact header pill ──────────────────────────────── */
function PomodoroHeaderPill({
  status,
  onRefresh,
}: {
  status: PomodoroStatus;
  onRefresh: () => void;
}) {
  const meta = PHASE_META[status.phase] || PHASE_META.focus;
  const mins = Math.floor(status.remaining_seconds / 60)
    .toString()
    .padStart(2, "0");
  const secs = (status.remaining_seconds % 60).toString().padStart(2, "0");

  const act = async (fn: () => Promise<any>) => {
    await fn();
    onRefresh();
  };

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 6,
        padding: "0 10px",
        height: 28,
        background: "var(--color-bg-card)",
        border: "1px solid var(--color-border-subtle)",
        borderRadius: "var(--radius-md)",
        transition: "border-color 0.2s ease",
      }}
      title={`${meta.label} — ${mins}:${secs}`}
    >
      {/* pulsing dot */}
      <span
        style={{
          width: 6,
          height: 6,
          borderRadius: "50%",
          background: meta.color,
          boxShadow: `0 0 6px ${meta.glow}`,
          animation:
            status.paused ? "none" : "pomo-pulse 1.8s ease-in-out infinite",
          flexShrink: 0,
        }}
      />
      <span
        style={{
          fontFamily: "var(--font-mono)",
          fontSize: "var(--text-xs)",
          fontWeight: 600,
          color: meta.color,
          letterSpacing: "0.3px",
        }}
      >
        {meta.label}
      </span>
      <span
        style={{
          fontFamily: "var(--font-mono)",
          fontSize: "var(--text-xs)",
          fontWeight: 600,
          color: "var(--color-text-primary)",
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {mins}:{secs}
      </span>
      <div
        style={{
          width: 1,
          height: 14,
          background: "var(--color-border-subtle)",
          margin: "0 2px",
        }}
      />
      <CtrlBtn
        onClick={() =>
          act(
            status.running && !status.paused ? pausePomodoro : resumePomodoro,
          )
        }
        title={status.paused ? "Resume" : "Pause"}
      >
        {status.paused ? <Play size={11} /> : <Pause size={11} />}
      </CtrlBtn>
      <CtrlBtn
        onClick={() => act(resetPomodoro)}
        title="Reset"
      >
        <RotateCcw size={10} />
      </CtrlBtn>
    </div>
  );
}

/* ─── Expanded card for profile menu ───────────────────── */
function PomodoroCard({
  status,
  onRefresh,
}: {
  status: PomodoroStatus | null;
  onRefresh: () => void;
}) {
  const meta = PHASE_META[status?.phase || "focus"] || PHASE_META.focus;
  const isIdle = !status || !status.running;
  const isPaused = status?.paused ?? false;
  const remaining = status?.remaining_seconds ?? 25 * 60;
  const mins = Math.floor(remaining / 60)
    .toString()
    .padStart(2, "0");
  const secs = (remaining % 60).toString().padStart(2, "0");
  const totalSeconds =
    status?.phase === "short_break"
      ? 5 * 60
      : status?.phase === "long_break"
        ? 15 * 60
        : 25 * 60;
  const progress = totalSeconds > 0 ? 1 - remaining / totalSeconds : 0;

  const act = async (fn: () => Promise<any>) => {
    await fn();
    onRefresh();
  };

  return (
    <div
      style={{
        padding: "12px 14px",
        borderRadius: 12,
        background: "var(--color-bg-panel)",
        border: "1px solid var(--color-border-subtle)",
        display: "flex",
        flexDirection: "column",
        gap: 10,
        transition: "border-color 0.2s ease",
      }}
    >
      {/* header row */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Timer
            size={14}
            style={{ color: meta.color, flexShrink: 0 }}
          />
          <span
            style={{
              fontSize: 12,
              fontWeight: 600,
              color: "var(--color-text-primary)",
            }}
          >
            Pomodoro
          </span>
          {!isIdle && (
            <span
              style={{
                fontSize: 10,
                fontWeight: 600,
                color: meta.color,
                background: meta.glow,
                padding: "1px 6px",
                borderRadius: 4,
                textTransform: "uppercase",
                letterSpacing: "0.6px",
              }}
            >
              {meta.label}
            </span>
          )}
        </div>
        {status && (
          <span
            style={{
              fontFamily: "var(--font-mono)",
              fontSize: 10,
              color: "var(--color-text-muted)",
            }}
          >
            {status.current_round}/{status.total_rounds}
          </span>
        )}
      </div>

      {/* timer display */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: 4,
        }}
      >
        <span
          style={{
            fontFamily: "var(--font-mono)",
            fontSize: 28,
            fontWeight: 700,
            color: isIdle
              ? "var(--color-text-muted)"
              : "var(--color-text-primary)",
            fontVariantNumeric: "tabular-nums",
            letterSpacing: "1px",
            lineHeight: 1,
          }}
        >
          {mins}:{secs}
        </span>
      </div>

      {/* progress bar */}
      {!isIdle && (
        <div
          style={{
            height: 3,
            borderRadius: 2,
            background: "var(--color-border-subtle)",
            overflow: "hidden",
          }}
        >
          <div
            style={{
              height: "100%",
              width: `${(progress * 100).toFixed(1)}%`,
              background: meta.color,
              borderRadius: 2,
              transition: "width 1s linear",
            }}
          />
        </div>
      )}

      {/* controls */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: 6,
        }}
      >
        {isIdle ? (
          <CardBtn
            label="Start Focus"
            accent
            color={meta.color}
            onClick={() => act(startPomodoro)}
          >
            <Play size={13} />
          </CardBtn>
        ) : (
          <>
            <CardBtn
              label={isPaused ? "Resume" : "Pause"}
              accent
              color={meta.color}
              onClick={() =>
                act(isPaused ? resumePomodoro : pausePomodoro)
              }
            >
              {isPaused ? <Play size={13} /> : <Pause size={13} />}
            </CardBtn>
            <CardBtn label="Skip" onClick={() => act(skipPomodoroPhase)}>
              <SkipForward size={12} />
            </CardBtn>
            <CardBtn label="Reset" onClick={() => act(resetPomodoro)}>
              <RotateCcw size={11} />
            </CardBtn>
          </>
        )}
      </div>
    </div>
  );
}

/* ─── tiny control button (header) ─────────────────────── */
function CtrlBtn({
  onClick,
  title,
  children,
}: {
  onClick: () => void;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      title={title}
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        width: 18,
        height: 18,
        borderRadius: 4,
        background: "transparent",
        border: "none",
        color: "var(--color-text-secondary)",
        cursor: "pointer",
        padding: 0,
        transition: "color 0.15s ease, background 0.15s ease",
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.background = "var(--color-bg-elevated)";
        e.currentTarget.style.color = "var(--color-text-primary)";
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.background = "transparent";
        e.currentTarget.style.color = "var(--color-text-secondary)";
      }}
    >
      {children}
    </button>
  );
}

/* ─── card action button (profile menu) ────────────────── */
function CardBtn({
  label,
  children,
  onClick,
  accent,
  color,
}: {
  label: string;
  children: React.ReactNode;
  onClick: () => void;
  accent?: boolean;
  color?: string;
}) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      title={label}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 5,
        height: 26,
        padding: "0 10px",
        borderRadius: 6,
        fontSize: 11,
        fontWeight: 600,
        border: accent ? "none" : "1px solid var(--color-border-subtle)",
        background: accent
          ? (color || "var(--color-accent-primary)")
          : "transparent",
        color: accent ? "#fff" : "var(--color-text-secondary)",
        cursor: "pointer",
        transition: "all 0.15s ease",
      }}
      onMouseEnter={(e) => {
        if (!accent) {
          e.currentTarget.style.background = "var(--color-bg-elevated)";
          e.currentTarget.style.color = "var(--color-text-primary)";
        } else {
          e.currentTarget.style.filter = "brightness(1.15)";
        }
      }}
      onMouseLeave={(e) => {
        if (!accent) {
          e.currentTarget.style.background = "transparent";
          e.currentTarget.style.color = "var(--color-text-secondary)";
        } else {
          e.currentTarget.style.filter = "none";
        }
      }}
    >
      {children}
      <span>{label}</span>
    </button>
  );
}
