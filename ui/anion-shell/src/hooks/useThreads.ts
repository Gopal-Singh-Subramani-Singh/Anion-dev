import { useCallback, useState } from "react";
import { getThreads, getAmbientThread } from "../lib/api";
import { SemanticThread } from "../lib/types";
import { usePolling } from "./usePolling";

/**
 * Picks the "best" active thread when the daemon's ambient label isn't
 * available (low confidence / low coherence). Strategy:
 *  1. Any thread with status === "active" — most recently updated wins
 *  2. Otherwise, the most recently-updated thread overall
 */
function pickFreshest(threads: SemanticThread[]): SemanticThread | null {
  if (!threads || threads.length === 0) return null;
  const ts = (t: SemanticThread): number => {
    const v = t.last_active as any;
    if (!v) return 0;
    if (typeof v === "number") return v;
    const parsed = Date.parse(v);
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const actives = threads.filter((t) => t.status === "active");
  const pool = actives.length > 0 ? actives : threads;
  return [...pool].sort((a, b) => ts(b) - ts(a))[0] ?? null;
}

export function useThreads(pollInterval = 5000) {
  const [threads, setThreads] = useState<SemanticThread[]>([]);
  const [activeThread, setActiveThread] = useState<SemanticThread | null>(null);
  const [loading, setLoading] = useState(true);

  const tick = useCallback(async () => {
    const [allThreads, ambient] = await Promise.all([
      getThreads(),
      getAmbientThread(),
    ]);
    setThreads(allThreads);
    setActiveThread(ambient || pickFreshest(allThreads));
    setLoading(false);
  }, []);

  usePolling(tick, pollInterval);

  return { threads, activeThread, loading };
}
