import { useState, useEffect, useCallback, useRef } from "react";
import { BrainState, BrainPulse } from "../lib/brainTypes";
import { API_BASE as HTTP_BASE } from "../lib/api";

export function useBrainState(pollInterval: number = 3000) {
  const [brainState, setBrainState] = useState<BrainState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [demoMode, setDemoMode] = useState(false);
  const [pulseQueue, setPulseQueue] = useState<(BrainPulse & { id: number; startTime: number })[]>([]);
  const pulseIdRef = useRef(0);
  const prevPulsesRef = useRef<string>("");

  const fetchBrainState = useCallback(async () => {
    try {
      const res = await fetch(`${HTTP_BASE}/api/brain_state`);
      const json = await res.json();
      if (json.ok && json.data) {
        setBrainState(json.data);
        setError(null);
        setDemoMode(json.data.demo_mode === true);

        // Queue new pulses — only from real events
        if (!json.data.demo_mode) {
          const pulsesKey = JSON.stringify(json.data.pulses);
          if (pulsesKey !== prevPulsesRef.current) {
            prevPulsesRef.current = pulsesKey;
            const now = Date.now();
            const newPulses = (json.data.pulses || []).map((p: BrainPulse) => ({
              ...p,
              id: ++pulseIdRef.current,
              startTime: now + Math.random() * 500,
            }));
            setPulseQueue(prev => [...prev, ...newPulses]);
          }
        }
      }
    } catch (e) {
      setError("Cannot reach Anion backend");
      // Show empty brain state with backend_offline status — NO fake data
      setBrainState({
        nodes: [],
        edges: [],
        pulses: [],
        health: { total: 0, active: 0, degraded: 0, down: 0, overall: "unknown" },
        current_activity: "backend offline",
        mood: "Offline",
        current_thread: "",
        recent_thoughts: [],
        timestamp: Date.now() / 1000,
      });
      setDemoMode(false);
    } finally {
      setLoading(false);
    }
  }, []);

  // Purge old pulses
  useEffect(() => {
    const cleanup = setInterval(() => {
      const now = Date.now();
      setPulseQueue(prev => prev.filter(p => now - p.startTime < 4000));
    }, 1000);
    return () => clearInterval(cleanup);
  }, []);

  useEffect(() => {
    fetchBrainState();
    const interval = setInterval(fetchBrainState, pollInterval);
    return () => clearInterval(interval);
  }, [fetchBrainState, pollInterval]);

  return { brainState, loading, error, demoMode, pulseQueue, refetch: fetchBrainState };
}
