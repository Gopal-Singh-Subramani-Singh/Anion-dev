import { useState, useEffect } from "react";
import { getFirstExperience } from "../lib/api";
import { FirstExperience } from "../lib/types";

export function useFirstExperience() {
  const [experience, setExperience] = useState<FirstExperience | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;
    const load = async () => {
      const data = await getFirstExperience();
      if (mounted) {
        setExperience(data);
        setLoading(false);
      }
    };
    load();
    return () => { mounted = false; };
  }, []);

  return { experience, loading };
}
