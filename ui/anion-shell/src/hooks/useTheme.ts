import { useCallback, useEffect, useState } from "react";

/**
 * Theme system (Tier 3).
 *
 * Two layers:
 *   1. mode: "auto" | "dark" | "light" — controls light vs dark
 *   2. variant: "default" | "oled-pure" | "paper" — sub-variant
 *
 * Applied as:
 *   <html class="light-mode?" data-theme="default | oled-pure | paper" />
 *
 * "auto" follows OS preference and re-evaluates when it changes.
 */

export type ThemeMode = "auto" | "dark" | "light";
export type ThemeVariant = "default" | "oled-pure" | "paper";
export type Theme = "dark" | "light"; // resolved value

const STORAGE_MODE = "anion-shell.theme.mode";
const STORAGE_VARIANT = "anion-shell.theme.variant";
const TRANSITION_CLASS = "theme-transitioning";
const TRANSITION_MS = 420;

function loadInitialMode(): ThemeMode {
  if (typeof window === "undefined") return "dark";
  try {
    const stored = window.localStorage.getItem(STORAGE_MODE);
    if (stored === "light" || stored === "dark" || stored === "auto") return stored;
    // Migration: legacy `anion-shell.theme` key with "dark" | "light"
    const legacy = window.localStorage.getItem("anion-shell.theme");
    if (legacy === "light" || legacy === "dark") return legacy;
  } catch {}
  return "auto";
}

function loadInitialVariant(): ThemeVariant {
  if (typeof window === "undefined") return "default";
  try {
    const stored = window.localStorage.getItem(STORAGE_VARIANT);
    if (stored === "oled-pure" || stored === "paper" || stored === "default") {
      return stored;
    }
  } catch {}
  return "default";
}

function resolveAuto(mode: ThemeMode): Theme {
  if (mode === "dark" || mode === "light") return mode;
  if (typeof window === "undefined" || !window.matchMedia) return "dark";
  return window.matchMedia("(prefers-color-scheme: light)").matches
    ? "light"
    : "dark";
}

export function useTheme(): {
  /** Resolved theme: "dark" | "light" — backwards-compatible. */
  theme: Theme;
  /** User-chosen mode (may be "auto"). */
  mode: ThemeMode;
  /** Current variant. */
  variant: ThemeVariant;
  setMode: (m: ThemeMode) => void;
  setVariant: (v: ThemeVariant) => void;
  /** Cycle dark → light → auto. Kept for compatibility with old callers. */
  toggle: () => void;
} {
  const [mode, setModeState] = useState<ThemeMode>(loadInitialMode);
  const [variant, setVariantState] = useState<ThemeVariant>(loadInitialVariant);
  const [resolved, setResolved] = useState<Theme>(() => resolveAuto(loadInitialMode()));

  // Apply to <html> + persist whenever inputs change.
  useEffect(() => {
    const root = document.documentElement;
    root.classList.add(TRANSITION_CLASS);

    const next = resolveAuto(mode);
    setResolved(next);
    if (next === "light") root.classList.add("light-mode");
    else root.classList.remove("light-mode");

    root.setAttribute("data-theme", variant);

    try {
      window.localStorage.setItem(STORAGE_MODE, mode);
      window.localStorage.setItem(STORAGE_VARIANT, variant);
    } catch {}

    const id = window.setTimeout(() => {
      root.classList.remove(TRANSITION_CLASS);
    }, TRANSITION_MS);
    return () => window.clearTimeout(id);
  }, [mode, variant]);

  // React to OS preference changes when in auto.
  useEffect(() => {
    if (mode !== "auto") return;
    const mq = window.matchMedia?.("(prefers-color-scheme: light)");
    if (!mq) return;
    const handler = () => setResolved(mq.matches ? "light" : "dark");
    mq.addEventListener?.("change", handler);
    return () => mq.removeEventListener?.("change", handler);
  }, [mode]);

  const setMode = useCallback((m: ThemeMode) => setModeState(m), []);
  const setVariant = useCallback((v: ThemeVariant) => setVariantState(v), []);
  const toggle = useCallback(() => {
    setModeState((prev) => {
      if (prev === "auto") return "dark";
      if (prev === "dark") return "light";
      return "auto";
    });
  }, []);

  return { theme: resolved, mode, variant, setMode, setVariant, toggle };
}
