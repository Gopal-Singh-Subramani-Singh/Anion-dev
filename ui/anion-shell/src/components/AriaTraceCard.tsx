/**
 * AriaTraceCard — shows the most-recent agentic loop runs.
 *
 * Each trace is collapsed by default; click to expand model_text +
 * tool_calls + tool_results per step. Truth contract: every visible
 * trace carries source_engine="aria_agentic" and truth="real".
 */

import React, { useEffect, useState } from "react";
import { getAriaTrace } from "../lib/api";
import type { AriaTrace } from "../lib/types";

const STATUS_COLOR: Record<string, string> = {
  ok: "#67e8f9",
  budget: "#fbbf24",
  refused: "#f87171",
  cloud_down: "#f87171",
  error: "#f87171",
  approval_required: "#a78bfa",
};

const ROUTE_BADGE: Record<string, { label: string; color: string }> = {
  cloud: { label: "cloud", color: "#67e8f9" },
  local: { label: "local", color: "#a78bfa" },
  "": { label: "—", color: "#6b7280" },
};

export function AriaTraceCard() {
  const [traces, setTraces] = useState<AriaTrace[]>([]);
  const [expanded, setExpanded] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    async function poll() {
      const next = await getAriaTrace(10);
      if (alive) setTraces(next);
      if (alive) timer = window.setTimeout(poll, 4000);
    }
    poll();
    return () => {
      alive = false;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, []);

  if (traces.length === 0) {
    return (
      <section
        aria-label="ARIA agentic traces"
        style={{
          padding: 16,
          borderRadius: 12,
          border: "1px solid var(--color-border-subtle)",
          background: "var(--color-bg-surface)",
        }}
      >
        <h3 style={{ margin: 0, marginBottom: 6, fontSize: 15 }}>
          ARIA agentic traces
        </h3>
        <p style={{ margin: 0, fontSize: 13, opacity: 0.7 }}>
          No agentic runs yet. Ask ARIA to do something the deterministic
          layer doesn’t recognise (e.g. a paraphrased timer request) and
          a trace will appear here.
        </p>
      </section>
    );
  }

  return (
    <section
      aria-label="ARIA agentic traces"
      style={{
        padding: 16,
        borderRadius: 12,
        border: "1px solid var(--color-border-subtle)",
        background: "var(--color-bg-surface)",
      }}
    >
      <h3 style={{ margin: 0, marginBottom: 12, fontSize: 15 }}>
        ARIA agentic traces · {traces.length}
      </h3>
      <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {traces
          .slice()
          .reverse()
          .map((tr) => {
            const isOpen = expanded === tr.run_id;
            const statusColor = STATUS_COLOR[tr.status] || "#9ca3af";
            const routeBadge = ROUTE_BADGE[tr.route] || ROUTE_BADGE[""];
            return (
              <li
                key={tr.run_id}
                style={{
                  borderTop: "1px solid var(--color-border-subtle)",
                  padding: "10px 0",
                }}
              >
                <button
                  type="button"
                  onClick={() =>
                    setExpanded(isOpen ? null : tr.run_id)
                  }
                  style={{
                    width: "100%",
                    background: "transparent",
                    border: "none",
                    color: "var(--color-text-primary)",
                    textAlign: "left",
                    cursor: "pointer",
                    padding: 0,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 10,
                      fontSize: 13,
                    }}
                  >
                    <span
                      style={{
                        fontVariantNumeric: "tabular-nums",
                        opacity: 0.6,
                      }}
                    >
                      {tr.run_id}
                    </span>
                    <span
                      style={{
                        padding: "1px 8px",
                        borderRadius: 6,
                        background: `${routeBadge.color}22`,
                        color: routeBadge.color,
                        fontSize: 11,
                      }}
                    >
                      {routeBadge.label}
                    </span>
                    <span
                      style={{
                        padding: "1px 8px",
                        borderRadius: 6,
                        background: `${statusColor}22`,
                        color: statusColor,
                        fontSize: 11,
                      }}
                    >
                      {tr.status}
                    </span>
                    <span
                      style={{
                        flex: 1,
                        opacity: 0.85,
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {tr.user_input}
                    </span>
                    <span style={{ opacity: 0.55, fontSize: 11 }}>
                      {tr.steps.length} step
                      {tr.steps.length !== 1 ? "s" : ""} · {tr.elapsed_ms}ms
                    </span>
                  </div>
                  <div
                    style={{
                      marginTop: 6,
                      fontSize: 12,
                      opacity: 0.75,
                    }}
                  >
                    {tr.final_message}
                  </div>
                </button>
                {isOpen && (
                  <div
                    style={{
                      marginTop: 12,
                      padding: 12,
                      borderRadius: 8,
                      background: "rgba(255,255,255,0.02)",
                      border: "1px solid var(--color-border-subtle)",
                    }}
                  >
                    {tr.steps.map((s) => (
                      <div
                        key={s.step}
                        style={{
                          paddingBottom: 8,
                          marginBottom: 8,
                          borderBottom:
                            "1px dashed var(--color-border-subtle)",
                        }}
                      >
                        <div
                          style={{
                            fontSize: 11,
                            opacity: 0.6,
                            marginBottom: 4,
                          }}
                        >
                          step {s.step} · {s.elapsed_ms}ms
                        </div>
                        {s.model_text && (
                          <div
                            style={{
                              fontSize: 12,
                              marginBottom: 6,
                              fontStyle: "italic",
                              opacity: 0.85,
                            }}
                          >
                            “{s.model_text}”
                          </div>
                        )}
                        {s.tool_calls.map((c, i) => (
                          <div
                            key={i}
                            style={{
                              fontSize: 12,
                              marginBottom: 4,
                              fontFamily: "monospace",
                              opacity: 0.9,
                            }}
                          >
                            <span style={{ color: "#67e8f9" }}>
                              {c.name}
                            </span>
                            <span style={{ opacity: 0.7 }}>
                              {"("}
                              {Object.entries(c.arguments || {})
                                .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
                                .join(", ")}
                              {")"}
                            </span>
                          </div>
                        ))}
                        {s.tool_results.map((r, i) => (
                          <div
                            key={i}
                            style={{
                              fontSize: 11,
                              fontFamily: "monospace",
                              color: r.ok ? "#86efac" : "#fca5a5",
                              marginLeft: 12,
                            }}
                          >
                            {r.ok ? "✓" : "✗"} {r.name}
                            {!r.ok && r.error ? ` — ${r.error}` : ""}
                            {r.approval_required ? " — approval required" : ""}
                          </div>
                        ))}
                        {s.blocked_tools.length > 0 && (
                          <div
                            style={{
                              fontSize: 11,
                              fontFamily: "monospace",
                              color: "#f87171",
                              marginLeft: 12,
                            }}
                          >
                            blocked: {s.blocked_tools.join(", ")}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
      </ul>
    </section>
  );
}
