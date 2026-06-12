import { useEffect, useRef } from "react";

interface PollingOptions {
  /** When false, no polling occurs (and any pending tick is canceled). */
  enabled?: boolean;
  /** Run an immediate tick on mount/enable. Default true. */
  immediate?: boolean;
  /** Pause polling while the document is hidden. Default true. */
  pauseWhenHidden?: boolean;
}

/**
 * Polls `fn` every `intervalMs` ms.
 * - Skips ticks when the tab is hidden (battery-friendly)
 * - Resumes polling when the tab becomes visible again
 * - Always cleans up on unmount
 */
export function usePolling(
  fn: () => void | Promise<void>,
  intervalMs: number,
  { enabled = true, immediate = true, pauseWhenHidden = true }: PollingOptions = {},
) {
  // Keep latest callback in a ref so we don't restart the interval on every render.
  const fnRef = useRef(fn);
  useEffect(() => {
    fnRef.current = fn;
  }, [fn]);

  useEffect(() => {
    if (!enabled) return;

    let cancelled = false;
    const tick = () => {
      if (cancelled) return;
      if (pauseWhenHidden && typeof document !== "undefined" && document.hidden) return;
      try {
        fnRef.current();
      } catch (e) {
        console.debug("[usePolling] tick error:", e);
      }
    };

    if (immediate) tick();
    const id = window.setInterval(tick, intervalMs);

    const onVisibility = () => {
      if (!document.hidden) tick();
    };
    if (pauseWhenHidden) {
      document.addEventListener("visibilitychange", onVisibility);
    }

    return () => {
      cancelled = true;
      window.clearInterval(id);
      if (pauseWhenHidden) {
        document.removeEventListener("visibilitychange", onVisibility);
      }
    };
  }, [intervalMs, enabled, immediate, pauseWhenHidden]);
}
