import { useCallback, useEffect, useRef, useState } from "react";

/**
 * useViewState (Tier 3) — persists arbitrary view-local state (filters,
 * scroll, expanded panels) keyed by page + workspace id.
 *
 * Storage key shape:
 *   anion-shell.view.<pageKey>.<workspaceId>
 *
 * Schema versioning is opt-in via the `version` field of the stored
 * envelope. Mismatched versions fall back to `initial`.
 */

interface Envelope<T> {
  v: number;
  t: number;
  d: T;
}

export function useViewState<T>(
  pageKey: string,
  initial: T,
  opts: { workspaceId?: number | string | null; version?: number } = {},
): [T, (next: T | ((prev: T) => T)) => void] {
  const { workspaceId = "default", version = 1 } = opts;
  const storageKey = `anion-shell.view.${pageKey}.${workspaceId ?? "default"}`;

  const initialRef = useRef(initial);
  const [state, setState] = useState<T>(() => {
    if (typeof window === "undefined") return initialRef.current;
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (!raw) return initialRef.current;
      const env = JSON.parse(raw) as Envelope<T>;
      if (env?.v !== version) return initialRef.current;
      return env.d as T;
    } catch {
      return initialRef.current;
    }
  });

  // Re-load when storageKey changes (workspace switch).
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (!raw) {
        setState(initialRef.current);
        return;
      }
      const env = JSON.parse(raw) as Envelope<T>;
      if (env?.v !== version) {
        setState(initialRef.current);
        return;
      }
      setState(env.d as T);
    } catch {
      setState(initialRef.current);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [storageKey, version]);

  const set = useCallback(
    (next: T | ((prev: T) => T)) => {
      setState((prev) => {
        const resolved =
          typeof next === "function"
            ? (next as (p: T) => T)(prev)
            : next;
        try {
          const env: Envelope<T> = { v: version, t: Date.now(), d: resolved };
          window.localStorage.setItem(storageKey, JSON.stringify(env));
        } catch {}
        return resolved;
      });
    },
    [storageKey, version],
  );

  return [state, set];
}

// ────────────────────────────────────────────────────────
// useFirstRun — single boolean gate for the onboarding cinematic.
// ────────────────────────────────────────────────────────

const FIRST_RUN_KEY = "anion-shell.first-run.completed.v1";

export function useFirstRun(): {
  /** True until the cinematic has been completed. */
  pending: boolean;
  complete: () => void;
  /** Dev helper: re-trigger the cinematic on next mount. */
  reset: () => void;
} {
  const [pending, setPending] = useState<boolean>(() => {
    // Show the welcome cinematic only if the user has never completed it.
    try {
      return !window.localStorage.getItem(FIRST_RUN_KEY);
    } catch {
      return true;
    }
  });

  const complete = useCallback(() => {
    try {
      window.localStorage.setItem(FIRST_RUN_KEY, "1");
    } catch {}
    setPending(false);
  }, []);

  const reset = useCallback(() => {
    try {
      window.localStorage.removeItem(FIRST_RUN_KEY);
    } catch {}
    setPending(true);
  }, []);

  return { pending, complete, reset };
}
