import { useCallback, useState } from "react";
import { getGoals } from "../lib/api";
import { Goal } from "../lib/types";
import { usePolling } from "./usePolling";

export function useGoals(pollInterval = 8000) {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    const data = await getGoals();
    setGoals(data);
    setLoading(false);
  }, []);

  usePolling(refresh, pollInterval);

  return { goals, loading, refresh };
}
