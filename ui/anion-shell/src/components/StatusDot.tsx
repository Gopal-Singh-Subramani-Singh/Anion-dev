import React from "react";

export type StatusDotKind =
  | "active"
  | "warning"
  | "error"
  | "info"
  | "idle";

interface Props {
  kind?: StatusDotKind;
  /** Slightly larger dot for emphasized contexts. */
  emphasized?: boolean;
  /** Visible label rendered next to the dot. */
  label?: string;
  /** Tooltip when label is omitted. */
  title?: string;
  className?: string;
}

/**
 * Single source of truth for the small status indicator. Active dots
 * pulse in a reduced-motion-safe way (CSS handles the gating).
 */
export function StatusDot({
  kind = "idle",
  emphasized = false,
  label,
  title,
  className = "",
}: Props) {
  const classes = [
    "status-dot",
    `status-dot--${kind}`,
    emphasized ? "status-dot--lg" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  if (label) {
    return (
      <span
        className="status-dot-row"
        title={title || `${kind} — ${label}`}
        aria-label={`${kind}: ${label}`}
      >
        <span className={classes} aria-hidden="true" />
        <span className="status-dot-row__label">{label}</span>
      </span>
    );
  }

  return (
    <span
      className={classes}
      role={title ? "img" : undefined}
      aria-label={title || kind}
      title={title}
    />
  );
}
