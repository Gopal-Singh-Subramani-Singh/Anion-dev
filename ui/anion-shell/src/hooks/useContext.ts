import { useState, useEffect } from "react";
import { getDeepContext } from "../lib/api";
import { ContextSnapshot } from "../lib/types";

export function useContext(pollInterval = 4000) {
  const [context, setContext] = useState<ContextSnapshot | null>(null);

  useEffect(() => {
    let mounted = true;
    const load = async () => {
      const data = await getDeepContext();
      if (mounted) setContext(data);
    };
    load();
    const interval = setInterval(load, pollInterval);
    return () => { mounted = false; clearInterval(interval); };
  }, [pollInterval]);

  return context;
}
