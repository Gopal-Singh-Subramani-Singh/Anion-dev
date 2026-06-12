import React from "react";
import { BrainHealth } from "../lib/brainTypes";

interface SystemBannerProps {
  health: BrainHealth;
  mood: string;
  currentThread: string;
}

export function SystemBanner({ health, mood, currentThread }: SystemBannerProps) {
  const statusText = health.overall === "healthy"
    ? "Anion is healthy"
    : health.overall === "degraded"
      ? "Anion is degraded"
      : "Anion needs attention";

  const statusColor = health.overall === "healthy"
    ? "#22c55e"
    : health.overall === "degraded"
      ? "#f59e0b"
      : "#ef4444";

  const statusGlow = health.overall === "healthy"
    ? "rgba(34,197,94,0.15)"
    : health.overall === "degraded"
      ? "rgba(245,158,11,0.15)"
      : "rgba(239,68,68,0.15)";

  return (
    <div
      id="brain-system-banner"
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        gap: 16,
        padding: "10px 24px",
        background: `linear-gradient(135deg, rgba(15,12,25,0.9), rgba(20,16,30,0.95))`,
        borderBottom: "1px solid rgba(45,45,52,0.5)",
        backdropFilter: "blur(12px)",
        fontSize: 13,
        fontFamily: "Inter, sans-serif",
        position: "relative",
        overflow: "hidden",
      }}
    >
      {/* Subtle gradient overlay */}
      <div style={{
        position: "absolute",
        inset: 0,
        background: `radial-gradient(ellipse at center, ${statusGlow}, transparent 70%)`,
        pointerEvents: "none",
      }} />

      {/* Status dot */}
      <div style={{
        width: 8,
        height: 8,
        borderRadius: "50%",
        backgroundColor: statusColor,
        boxShadow: `0 0 12px ${statusColor}`,
        animation: health.overall === "healthy" ? "breathe-dot 4s ease-in-out infinite" : "none",
        position: "relative",
      }} />

      {/* Status text */}
      <span style={{
        color: statusColor,
        fontWeight: 600,
        letterSpacing: 0.3,
        position: "relative",
      }}>
        {statusText}
      </span>

      {/* Divider */}
      <span style={{ color: "rgba(154,154,159,0.3)", position: "relative" }}>·</span>

      {/* Systems count */}
      <span style={{ color: "rgba(240,240,242,0.6)", position: "relative" }}>
        {health.active} systems active
        {health.degraded > 0 && (
          <span style={{ color: "rgba(245,158,11,0.8)" }}> · {health.degraded} idle</span>
        )}
        {health.down > 0 && (
          <span style={{ color: "rgba(239,68,68,0.8)" }}> · {health.down} down</span>
        )}
      </span>

      {/* Divider */}
      <span style={{ color: "rgba(154,154,159,0.3)", position: "relative" }}>·</span>

      {/* Mood */}
      <span style={{
        color: mood === "Healthy" ? "rgba(34,197,94,0.7)" : mood === "Focused" ? "rgba(168,85,247,0.7)" : "rgba(245,158,11,0.7)",
        fontWeight: 500,
        position: "relative",
      }}>
        {mood}
      </span>

      {/* Divider */}
      <span style={{ color: "rgba(154,154,159,0.3)", position: "relative" }}>·</span>

      {/* Current thread */}
      <span style={{
        color: "rgba(168,85,247,0.7)",
        fontStyle: "italic",
        position: "relative",
      }}>
        Thread: {currentThread}
      </span>
    </div>
  );
}
