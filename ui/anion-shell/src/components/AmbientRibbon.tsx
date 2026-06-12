import React from "react";

export type AmbientMode = "thinking" | "idle" | "throttled" | "error";

interface Props {
  mode: AmbientMode;
  /** Hint shown on hover. */
  label?: string;
  onClick?: () => void;
}

/**
 * 2-pixel-tall strip under the nav. Conveys system mood at a glance
 * without ever stealing focus. Replaces the verbose ambient bar.
 *
 * - thinking → slow violet pulse
 * - idle     → solid emerald
 * - throttled → pulsing amber
 * - error    → solid red
 */
export function AmbientRibbon({ mode, label, onClick }: Props) {
  return (
    <button
      type="button"
      className={`ambient-ribbon ambient-ribbon--${mode}`}
      onClick={onClick}
      aria-label={label || `System: ${mode}`}
      title={label || `System: ${mode}`}
    >
      <span className="ambient-ribbon__pulse" aria-hidden="true" />
      <span className="ambient-ribbon__hover-label">{label || mode}</span>
    </button>
  );
}
