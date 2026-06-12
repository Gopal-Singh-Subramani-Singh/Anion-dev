/**
 * useAriaEvents — polls /api/aria/events (pop-and-clear) and exposes
 * the queue plus a `dismiss(id)` helper for transient toasts.
 *
 * The backend endpoint is destructive (events are removed when read),
 * so each event is consumed exactly once even if multiple tabs are
 * open at slightly different times. Each event is given a stable
 * client-side id so React keys are reliable.
 */

import { useCallback, useEffect, useState } from "react";
import { getAriaEvents } from "../lib/api";
import type { AriaEvent } from "../lib/types";

let _ariaEventCounter = 0;

export function useAriaEvents(intervalMs: number = 2000) {
  const [events, setEvents] = useState<AriaEvent[]>([]);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;

    async function poll() {
      try {
        const next = await getAriaEvents(20);
        if (alive && next.length > 0) {
          const tagged = next.map((e) => ({
            ...e,
            client_id: `aria-evt-${++_ariaEventCounter}-${Date.now()}`,
          }));
          setEvents((prev) => [...prev, ...tagged]);
        }
      } catch {
        // apiFetch already logs.
      }
      if (alive) {
        timer = window.setTimeout(poll, intervalMs);
      }
    }
    poll();
    return () => {
      alive = false;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [intervalMs]);

  const dismiss = useCallback((clientId: string) => {
    setEvents((prev) => prev.filter((e) => e.client_id !== clientId));
  }, []);

  const clear = useCallback(() => setEvents([]), []);

  return { events, dismiss, clear };
}
