/**
 * ToolCatalogPanel — lists the published ARIA tool catalog so the
 * user can see exactly what the agent is allowed to call.
 *
 * This is a safety surface, not a feature ad. The list comes from
 * ``GET /api/aria/tools`` and matches the dispatcher's allowlist
 * exactly — nothing the agent can do is hidden from this view.
 */

import React, { useEffect, useState } from "react";
import { getAriaTools } from "../lib/api";
import type { AriaToolSchema } from "../lib/types";

const RISK_COLOR: Record<string, string> = {
  low: "#86efac",
  medium: "#fbbf24",
  high: "#fca5a5",
};

export function ToolCatalogPanel() {
  const [tools, setTools] = useState<AriaToolSchema[]>([]);

  useEffect(() => {
    let alive = true;
    getAriaTools().then((data) => {
      if (alive) setTools(data);
    });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <section
      aria-label="ARIA tool catalog"
      style={{
        padding: 16,
        borderRadius: 12,
        border: "1px solid var(--color-border-subtle)",
        background: "var(--color-bg-surface)",
      }}
    >
      <header style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
        <h3 style={{ margin: 0, fontSize: 15 }}>What ARIA can do</h3>
        <span style={{ opacity: 0.6, fontSize: 12 }}>
          ({tools.length} tool{tools.length === 1 ? "" : "s"})
        </span>
      </header>
      <p style={{ marginTop: 4, marginBottom: 12, fontSize: 12, opacity: 0.7 }}>
        These are the only tools the agent is allowed to call. Anything
        else — file deletion, shell commands, sending messages — is
        blocked at the dispatcher.
      </p>
      {tools.length === 0 && (
        <div style={{ fontSize: 13, opacity: 0.7 }}>
          Tool catalog is unavailable. Is the daemon running?
        </div>
      )}
      <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {tools.map((t) => (
          <li
            key={t.name}
            style={{
              padding: "10px 0",
              borderTop: "1px solid var(--color-border-subtle)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                fontSize: 13,
                fontFamily: "monospace",
              }}
            >
              <span style={{ color: "#67e8f9" }}>{t.name}</span>
              <span
                style={{
                  fontSize: 11,
                  fontFamily: "inherit",
                  padding: "1px 8px",
                  borderRadius: 6,
                  background: `${RISK_COLOR[t.risk] || "#9ca3af"}22`,
                  color: RISK_COLOR[t.risk] || "#9ca3af",
                }}
              >
                risk: {t.risk}
              </span>
              {t.parameters?.required && t.parameters.required.length > 0 && (
                <span style={{ opacity: 0.55, fontSize: 11 }}>
                  required: {t.parameters.required.join(", ")}
                </span>
              )}
            </div>
            <div
              style={{
                marginTop: 4,
                fontSize: 12,
                opacity: 0.75,
                lineHeight: 1.45,
              }}
            >
              {t.description}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
