/**
 * lib/feedback.ts — micro-interaction primitives (Tier 2).
 *
 * All helpers are no-ops when the user prefers reduced motion.
 * They never throw — failure to animate must never break a feature.
 */

import { useEffect, useState } from "react";

/** True when the user has requested reduced motion. SSR-safe. */
export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** React hook variant — re-renders if the preference flips. */
export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(prefersReducedMotion);
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const handler = () => setReduced(mq.matches);
    mq.addEventListener?.("change", handler);
    return () => mq.removeEventListener?.("change", handler);
  }, []);
  return reduced;
}

export type FlashKind = "success" | "error" | "info" | "warning";

const FLASH_TOKENS: Record<FlashKind, string> = {
  success: "rgba(16, 185, 129, 0.35)",
  error: "rgba(239, 68, 68, 0.35)",
  info: "rgba(59, 130, 246, 0.30)",
  warning: "rgba(245, 158, 11, 0.30)",
};

/**
 * Briefly washes an element's background to give visual confirmation
 * of an action (save, copy, delete-undone, etc.).
 */
export function flash(
  el: HTMLElement | null | undefined,
  kind: FlashKind = "success",
  durationMs = 360,
): void {
  if (!el) return;
  if (prefersReducedMotion()) return;
  const wash = FLASH_TOKENS[kind];
  const prev = el.style.boxShadow;
  el.style.transition = `box-shadow 220ms cubic-bezier(0.2,0.8,0.2,1)`;
  el.style.boxShadow = `inset 0 0 0 9999px ${wash}`;
  window.setTimeout(() => {
    el.style.boxShadow = prev;
    window.setTimeout(() => {
      el.style.transition = "";
    }, 240);
  }, durationMs);
}

/**
 * Renders a 6-particle violet burst at viewport coordinates (x, y).
 * Self-cleans after the animation completes.
 */
export function spark(x: number, y: number, color = "#9d8df9"): void {
  if (prefersReducedMotion()) return;
  if (typeof document === "undefined") return;

  const host = document.createElement("div");
  host.setAttribute("aria-hidden", "true");
  host.style.cssText = `
    position: fixed;
    left: ${x}px;
    top: ${y}px;
    width: 0;
    height: 0;
    pointer-events: none;
    z-index: 999;
  `;
  document.body.appendChild(host);

  const PARTICLES = 6;
  for (let i = 0; i < PARTICLES; i++) {
    const angle = (i / PARTICLES) * Math.PI * 2;
    const dist = 18 + Math.random() * 12;
    const dx = Math.cos(angle) * dist;
    const dy = Math.sin(angle) * dist;
    const dot = document.createElement("div");
    dot.style.cssText = `
      position: absolute;
      width: 4px;
      height: 4px;
      border-radius: 50%;
      background: ${color};
      box-shadow: 0 0 8px ${color};
      transform: translate(-50%, -50%);
      opacity: 1;
      transition: transform 480ms cubic-bezier(0.16,1,0.3,1),
                  opacity 480ms cubic-bezier(0.2,0.8,0.2,1);
    `;
    host.appendChild(dot);
    // Next frame so the transition kicks in.
    requestAnimationFrame(() => {
      dot.style.transform = `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px))`;
      dot.style.opacity = "0";
    });
  }

  window.setTimeout(() => host.remove(), 600);
}

/**
 * One-shot pulse ring around an element — used to draw attention to
 * a newly-created or remotely-updated item.
 */
export function pulseDot(
  el: HTMLElement | null | undefined,
  color = "var(--color-accent-primary)",
): void {
  if (!el) return;
  if (prefersReducedMotion()) return;
  const ring = document.createElement("span");
  ring.setAttribute("aria-hidden", "true");
  ring.style.cssText = `
    position: absolute;
    inset: -4px;
    border-radius: inherit;
    border: 2px solid ${color};
    pointer-events: none;
    opacity: 0.8;
    transition: transform 600ms cubic-bezier(0.16,1,0.3,1),
                opacity 600ms cubic-bezier(0.2,0.8,0.2,1);
  `;
  const prevPosition = el.style.position;
  if (!prevPosition || prevPosition === "static") el.style.position = "relative";
  el.appendChild(ring);
  requestAnimationFrame(() => {
    ring.style.transform = "scale(1.4)";
    ring.style.opacity = "0";
  });
  window.setTimeout(() => {
    ring.remove();
    if (!prevPosition) el.style.position = "";
  }, 700);
}

/**
 * Adds a one-pass shimmer to an element (skeleton-style) for `durationMs`.
 * Useful when a row is updating from a remote source.
 */
export function shimmer(
  el: HTMLElement | null | undefined,
  durationMs = 1200,
): void {
  if (!el) return;
  if (prefersReducedMotion()) return;
  el.classList.add("anion-shimmer");
  window.setTimeout(() => el.classList.remove("anion-shimmer"), durationMs);
}
