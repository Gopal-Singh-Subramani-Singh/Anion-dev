import { useCallback, useEffect, useState } from "react";

/**
 * Density modes (Tier 3) — Comfortable (default) / Compact / Cozy.
 * Applied as `<html data-density="compact|cozy">` so tokens.css can swap
 * spacing & font-size variables wholesale.
 */
export type Density = "comfortable" | "compact" | "cozy";

const STORAGE_KEY = "anion-shell.density";

const ORDER: Density[] = ["comfortable", "compact", "cozy"];

function load(): Density {
  if (typeof window === "undefined") return "comfortable";
  try {
    const v = window.localStorage.getItem(STORAGE_KEY);
    if (v === "compact" || v === "cozy" || v === "comfortable") return v;
  } catch {}
  return "comfortable";
}

export function useDensity(): {
  density: Density;
  setDensity: (d: Density) => void;
  cycle: () => void;
} {
  const [density, setDensityState] = useState<Density>(load);

  useEffect(() => {
    const root = document.documentElement;
    if (density === "comfortable") root.removeAttribute("data-density");
    else root.setAttribute("data-density", density);
    try {
      window.localStorage.setItem(STORAGE_KEY, density);
    } catch {}
  }, [density]);

  const setDensity = useCallback((d: Density) => setDensityState(d), []);
  const cycle = useCallback(() => {
    setDensityState((prev) => {
      const i = ORDER.indexOf(prev);
      return ORDER[(i + 1) % ORDER.length];
    });
  }, []);

  return { density, setDensity, cycle };
}
