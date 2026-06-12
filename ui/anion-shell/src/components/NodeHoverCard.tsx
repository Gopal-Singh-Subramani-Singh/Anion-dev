import React from "react";
import { BrainNode, ZONE_CONFIG, STATUS_COLORS } from "../lib/brainTypes";

interface NodeHoverCardProps {
  node: BrainNode;
  x: number;
  y: number;
}

export function NodeHoverCard({ node, x, y }: NodeHoverCardProps) {
  const config = ZONE_CONFIG[node.zone] || ZONE_CONFIG.core;
  const statusColor = STATUS_COLORS[node.status] || "#3b82f6";

  // Position card near cursor but keep in viewport
  const cardWidth = 280;
  const cardX = Math.min(x + 16, window.innerWidth - cardWidth - 20);
  const cardY = Math.max(y - 60, 20);

  // Build detail lines from node.detail
  const detailEntries = Object.entries(node.detail || {}).filter(
    ([k]) => k !== "error"
  );
  const errorMsg = node.detail?.error;

  // Determine internal storage
  const storage = getNodeStorage(node.id);

  return (
    <div
      id={`hover-card-${node.id}`}
      className="brain-hover-card"
      style={{
        position: "fixed",
        left: cardX,
        top: cardY,
        width: cardWidth,
        zIndex: 1000,
        background: "rgba(18, 14, 28, 0.85)",
        backdropFilter: "blur(24px)",
        WebkitBackdropFilter: "blur(24px)",
        border: `1px solid rgba(${hexToRgb(config.color)}, 0.25)`,
        borderRadius: 14,
        padding: "16px 18px",
        color: "#f0f0f2",
        fontFamily: "Inter, sans-serif",
        boxShadow: `0 8px 32px rgba(0,0,0,0.5), 0 0 20px rgba(${hexToRgb(config.color)}, 0.1)`,
        animation: "hoverCardIn 200ms cubic-bezier(0.16, 1, 0.3, 1) forwards",
        pointerEvents: "none",
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <div
          style={{
            width: 10, height: 10, borderRadius: "50%",
            backgroundColor: statusColor,
            boxShadow: `0 0 8px ${statusColor}`,
          }}
        />
        <span style={{ fontSize: 14, fontWeight: 600, letterSpacing: 0.2 }}>
          {node.label}
        </span>
        <span style={{
          marginLeft: "auto", fontSize: 11, color: "rgba(154,154,159,0.8)",
          textTransform: "uppercase", letterSpacing: 0.8, fontWeight: 500,
        }}>
          {node.zone}
        </span>
      </div>

      {/* Stats grid */}
      <div style={{
        display: "grid", gridTemplateColumns: "1fr 1fr",
        gap: "6px 16px", fontSize: 12, marginBottom: 12,
      }}>
        <StatRow label="Status" value={node.status} color={statusColor} />
        <StatRow label="Latency" value={`${node.latency_ms}ms`} color="#f0f0f2" />
        {detailEntries.slice(0, 4).map(([key, val]) => (
          <StatRow
            key={key}
            label={key.replace(/_/g, " ")}
            value={String(val)}
            color="#f0f0f2"
          />
        ))}
      </div>

      {/* Error message */}
      {errorMsg && (
        <div style={{
          padding: "8px 10px", borderRadius: 8,
          backgroundColor: "rgba(239,68,68,0.1)",
          border: "1px solid rgba(239,68,68,0.2)",
          fontSize: 11, color: "#fca5a5", marginBottom: 10,
        }}>
          ⚠ {errorMsg}
        </div>
      )}

      {/* Storage Inner Layer */}
      {storage.length > 0 && (
        <div style={{ marginTop: 8, padding: "8px 10px", background: "rgba(0,0,0,0.2)", borderRadius: 8 }}>
          <div style={{ fontSize: 10, color: "rgba(154,154,159,0.8)", textTransform: "uppercase", letterSpacing: 0.8, marginBottom: 6 }}>
            Stored in
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {storage.map(s => (
              <div key={s} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, color: "rgba(240,240,242,0.8)" }}>
                <span style={{ color: config.color }}>⛁</span> {s}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function StatRow({ label, value, color }: { label: string; value: string; color: string }) {
  return (
    <>
      <span style={{ color: "rgba(154,154,159,0.7)", fontSize: 11, textTransform: "capitalize" }}>
        {label}
      </span>
      <span style={{ color, fontSize: 11, fontWeight: 500, textAlign: "right" }}>
        {value}
      </span>
    </>
  );
}

function hexToRgb(hex: string): string {
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  return `${r},${g},${b}`;
}

function getNodeStorage(id: string): string[] {
  const map: Record<string, string[]> = {
    "core-node": ["assistant.db", "prompt_cache.db"],
    n1: ["reasoning.log", "inference.db"],
    n2: ["planning_trees.db"],
    n3: ["deep_context.db", "semantic_index.db"],
    n4: ["vision_buffer.raw", "perception.db"],
    n5: ["semantic_index.db", "threads.db"],
    n6: ["events.db", "snapshots.db"],
    n7: ["executor_queue.db"],
    n8: ["input_buffer.log"],
    n9: ["language_models.bin", "vocab.db"],
    n10: ["math_cache.db"],
    n11: ["audio_buffer.raw"],
    n12: ["presence.log", "user_state.db"],
    n13: ["memory.db", "working_memory.db"],
    n14: ["vector.db", "longterm.db"],
    n15: ["pointer_events.log"],
    n16: ["terminal_history.db", "pty.sock"],
  };
  return map[id] || ["system_default.db"];
}
