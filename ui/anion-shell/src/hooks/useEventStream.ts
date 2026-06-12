import { useEffect, useRef, useCallback } from "react";
import { connectEventStream, UIEventType } from "../lib/api";

/**
 * Hook that connects to the Anion SSE event stream and dispatches
 * callbacks on real-time events.  Reconnects automatically on error.
 */
export function useEventStream(
  onEvent: (type: UIEventType, data: any) => void,
  enabled: boolean = true,
) {
  const esRef = useRef<EventSource | null>(null);
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  const connect = useCallback(() => {
    if (esRef.current) {
      esRef.current.close();
    }

    esRef.current = connectEventStream(
      (type, data) => onEventRef.current(type, data),
      () => {
        // Reconnect after 5 seconds on error
        setTimeout(() => {
          if (enabled) connect();
        }, 5000);
      },
    );
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return;
    connect();
    return () => {
      if (esRef.current) {
        esRef.current.close();
        esRef.current = null;
      }
    };
  }, [connect, enabled]);
}
