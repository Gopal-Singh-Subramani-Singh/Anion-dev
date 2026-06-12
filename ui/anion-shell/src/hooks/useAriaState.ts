/**
 * useAriaState — polls /api/aria/state every `intervalMs`.
 *
 * Surfaces the live action layer (running timers, pending reminders,
 * open todos, recent events) so AmbientBar and any companion surface
 * can render it. Honest empty state is the default — the hook never
 * fakes data when the daemon is down.
 */

import { useEffect, useState } from "react";
import { getAriaState } from "../lib/api";
import type { AriaState } from "../lib/types";

const EMPTY: AriaState = {
  timers: [],
  reminders: [],
  todos: [],
  recent_events: [],
  scheduler_running: false,
  stats: {},
  source_engine: "aria_action",
  truth: "empty",
};

export function useAriaState(intervalMs: number = 2000): AriaState {
  const [state, setState] = useState<AriaState>(EMPTY);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;

    async function poll() {
      try {
        const next = await getAriaState();
        if (alive) setState(next);
      } catch {
        // apiFetch already logs; we keep the previous state.
      }
      if (alive) {
        timer = window.setTimeout(poll, intervalMs);
      }
    }
    poll();

    return () => {
      alive = false;
      if (timer !== undefined) {
        clearTimeout(timer);
      }
    };
  }, [intervalMs]);

  return state;
}
