import { useCallback, useState } from "react";
import { getContinuity } from "../lib/api";
import { ContinuityEntry } from "../lib/types";
import { usePolling } from "./usePolling";

export function useContinuity(pollInterval = 10000) {
  const [entries, setEntries] = useState<ContinuityEntry[]>([]);
  const [loading, setLoading] = useState(true);

  const tick = useCallback(async () => {
    const data = await getContinuity();
    setEntries(data);
    setLoading(false);
  }, []);

  usePolling(tick, pollInterval);

  return { entries, loading };
}
