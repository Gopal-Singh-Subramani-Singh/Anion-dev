import { useState, useEffect } from "react";
import { getAnticipation } from "../lib/api";
import { Anticipation } from "../lib/types";

export function useAnticipation() {
  const [anticipation, setAnticipation] = useState<Anticipation | null>(null);

  useEffect(() => {
    let mounted = true;
    const poll = async () => {
      const data = await getAnticipation();
      if (mounted) {
        setAnticipation(data);
      }
    };
    poll();
    const interval = setInterval(poll, 5000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  return anticipation;
}
