import { useState, useEffect } from "react";
import { getAmbientState } from "../lib/api";
import { AmbientState } from "../lib/types";

export function useAmbientState() {
  const [state, setState] = useState<AmbientState | null>(null);

  useEffect(() => {
    let mounted = true;
    const poll = async () => {
      const data = await getAmbientState();
      if (mounted && data) {
        setState(data);
      }
    };
    poll();
    const interval = setInterval(poll, 2000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  return state;
}
