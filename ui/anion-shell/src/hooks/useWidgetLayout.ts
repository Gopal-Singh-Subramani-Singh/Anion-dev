import { useCallback, useEffect, useState } from "react";

export type WidgetKind =
  | "greeting"
  | "clock"
  | "weather"
  | "timers"
  | "reminders"
  | "system"
  | "quick-actions"
  | "notes"
  | "games"
  | "orb"
  | "media";

export interface WidgetInstance {
  /** Stable per-instance id. */
  id: string;
  kind: WidgetKind;
  /** How wide it is in the 4-column grid. 1 / 2 / 3 / 4 */
  span?: 1 | 2 | 3 | 4;
  /** How tall it is. 1 / 2 */
  rowSpan?: 1 | 2;
  /** Per-widget config (e.g. weather location, timezone). */
  config?: Record<string, any>;
}

const STORAGE_KEY = "anion-shell.aria.dashboard.v1";

const DEFAULT_LAYOUT: WidgetInstance[] = [
  { id: "greeting-1", kind: "greeting", span: 4 },
  { id: "clock-1", kind: "clock", span: 1 },
  { id: "weather-1", kind: "weather", span: 1, config: { location: "Bengaluru" } },
  { id: "timers-1", kind: "timers", span: 1 },
  { id: "reminders-1", kind: "reminders", span: 1 },
  { id: "system-1", kind: "system", span: 2 },
  { id: "quick-actions-1", kind: "quick-actions", span: 2 },
  { id: "games-1", kind: "games", span: 2 },
  { id: "notes-1", kind: "notes", span: 4 },
];

function load(): WidgetInstance[] {
  if (typeof window === "undefined") return DEFAULT_LAYOUT;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_LAYOUT;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return DEFAULT_LAYOUT;
    // Strip any unknown kinds so the page never crashes if we drop one.
    const valid: WidgetKind[] = [
      "greeting",
      "clock",
      "weather",
      "timers",
      "reminders",
      "system",
      "quick-actions",
      "notes",
      "games",
      "orb",
      "media",
    ];
    return parsed.filter((w: any) => w && typeof w.id === "string" && valid.includes(w.kind));
  } catch {
    return DEFAULT_LAYOUT;
  }
}

function save(layout: WidgetInstance[]): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(layout));
  } catch {}
}

export interface UseWidgetLayoutApi {
  layout: WidgetInstance[];
  add: (kind: WidgetKind, config?: Record<string, any>) => void;
  remove: (id: string) => void;
  move: (id: string, direction: "up" | "down") => void;
  updateConfig: (id: string, patch: Record<string, any>) => void;
  setSpan: (id: string, span: WidgetInstance["span"]) => void;
  reset: () => void;
}

export function useWidgetLayout(): UseWidgetLayoutApi {
  const [layout, setLayout] = useState<WidgetInstance[]>(load);

  useEffect(() => {
    save(layout);
  }, [layout]);

  const add = useCallback(
    (kind: WidgetKind, config?: Record<string, any>) => {
      setLayout((prev) => [
        ...prev,
        { id: `${kind}-${Date.now()}`, kind, span: 1, config },
      ]);
    },
    [],
  );

  const remove = useCallback((id: string) => {
    setLayout((prev) => prev.filter((w) => w.id !== id));
  }, []);

  const move = useCallback((id: string, direction: "up" | "down") => {
    setLayout((prev) => {
      const idx = prev.findIndex((w) => w.id === id);
      if (idx === -1) return prev;
      const target = direction === "up" ? idx - 1 : idx + 1;
      if (target < 0 || target >= prev.length) return prev;
      const next = prev.slice();
      [next[idx], next[target]] = [next[target], next[idx]];
      return next;
    });
  }, []);

  const updateConfig = useCallback((id: string, patch: Record<string, any>) => {
    setLayout((prev) =>
      prev.map((w) =>
        w.id === id ? { ...w, config: { ...w.config, ...patch } } : w,
      ),
    );
  }, []);

  const setSpan = useCallback((id: string, span: WidgetInstance["span"]) => {
    setLayout((prev) => prev.map((w) => (w.id === id ? { ...w, span } : w)));
  }, []);

  const reset = useCallback(() => setLayout(DEFAULT_LAYOUT), []);

  return { layout, add, remove, move, updateConfig, setSpan, reset };
}

export const WIDGET_CATALOG: { kind: WidgetKind; label: string; description: string }[] = [
  { kind: "greeting", label: "Greeting", description: "Personal welcome with current activity" },
  { kind: "clock", label: "Clock", description: "Current time, day, and date" },
  { kind: "weather", label: "Weather", description: "Local conditions and temperature" },
  { kind: "timers", label: "Timers", description: "Active countdowns + add new" },
  { kind: "reminders", label: "Reminders", description: "Upcoming reminders for today" },
  { kind: "system", label: "System", description: "CPU, memory, disk usage" },
  { kind: "quick-actions", label: "Quick Actions", description: "Customizable shortcut buttons" },
  { kind: "notes", label: "Notes", description: "Quick capture, saved locally" },
  { kind: "games", label: "Mini Games", description: "Trivia, reflex & focus challenges" },
  { kind: "media", label: "Media Player", description: "Now playing & playback controls" },
  { kind: "orb", label: "ARIA Orb", description: "Live holographic face (heavier render)" },
];
