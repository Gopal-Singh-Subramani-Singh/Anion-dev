import React, { useState } from "react";
import { getResourceState } from "../lib/api";
import { ResourceState } from "../lib/types";
import { usePolling } from "../hooks/usePolling";

const HISTORY_LEN = 40;

export function AdvancedResourceMonitor() {
  const [resources, setResources] = useState<ResourceState | null>(null);
  const [cpuHistory, setCpuHistory] = useState<number[]>(
    Array(HISTORY_LEN).fill(0),
  );

  const tick = React.useCallback(async () => {
    const res = await getResourceState();
    if (res && res.cpu_percent !== undefined) {
      setResources(res);
      setCpuHistory((prev) => [...prev.slice(1), res.cpu_percent || 0]);
    }
  }, []);

  usePolling(tick, 2000);

  const cpu = resources?.cpu_percent || 0;
  const ramUsed = ((resources?.memory_used_mb || 0) / 1024).toFixed(1);
  const ramTotal = ((resources?.memory_total_mb || 0) / 1024).toFixed(1);
  const ramPercent = resources?.memory_percent || 0;

  // Build SVG sparkline polygon
  const points = cpuHistory
    .map((val, idx) => `${(idx / (HISTORY_LEN - 1)) * 100},${100 - val}`)
    .join(" ");
  const cpuPath = `M 0,100 L ${points} L 100,100 Z`;

  // Color by load
  const cpuColor =
    cpu > 85
      ? "var(--color-status-error)"
      : cpu > 60
        ? "var(--color-status-warning)"
        : "var(--color-status-info)";
  const ramColor =
    ramPercent > 90
      ? "var(--color-status-error)"
      : ramPercent > 75
        ? "var(--color-status-warning)"
        : "var(--color-status-info)";

  return (
    <div
      className="resource-monitor"
      role="status"
      aria-label={`CPU ${cpu.toFixed(0)} percent, RAM ${ramUsed} of ${ramTotal} gigabytes`}
    >
      {/* CPU sparkline */}
      <div
        className="resource-card"
        style={{ width: 116 }}
        title={`CPU: ${cpu.toFixed(1)}% — last ${HISTORY_LEN * 2}s`}
      >
        <span className="resource-card__label">CPU</span>
        <div style={{ flex: 1 }} />
        <span className="resource-card__value">{cpu.toFixed(0)}%</span>
        <svg
          className="resource-card__svg"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <defs>
            <linearGradient id="cpuGradient" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={cpuColor} stopOpacity="0.55" />
              <stop offset="100%" stopColor={cpuColor} stopOpacity="0" />
            </linearGradient>
          </defs>
          <path
            d={cpuPath}
            fill="url(#cpuGradient)"
            stroke={cpuColor}
            strokeWidth="1.5"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
      </div>

      {/* RAM bar */}
      <div
        className="resource-card"
        style={{ width: 144 }}
        title={`RAM: ${ramPercent.toFixed(1)}% used`}
      >
        <span className="resource-card__label">RAM</span>
        <div style={{ flex: 1 }} />
        <span className="resource-card__value">
          {ramUsed}/{ramTotal} GB
        </span>
        <div
          className="resource-card__bar"
          style={{
            top: "auto",
            height: `${ramPercent}%`,
            background: `linear-gradient(to top, ${cssVarFallback(ramColor, 0.42)}, ${cssVarFallback(ramColor, 0.05)})`,
            borderTop: `1px solid ${cssVarFallback(ramColor, 0.7)}`,
            transition: "height var(--dur-slow) var(--ease-out)",
          }}
        />
      </div>
    </div>
  );
}

// Best-effort: produce an rgba()-like string from a CSS var name. Since CSS vars
// can't be alpha-modulated inline, we fall back to a known-good color set
// matching the var.
function cssVarFallback(varRef: string, alpha: number): string {
  const map: Record<string, string> = {
    "var(--color-status-info)": "59, 130, 246",
    "var(--color-status-warning)": "245, 158, 11",
    "var(--color-status-error)": "239, 68, 68",
  };
  const rgb = map[varRef] || "157, 141, 249";
  return `rgba(${rgb}, ${alpha})`;
}
