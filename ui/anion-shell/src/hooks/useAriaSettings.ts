import { useCallback, useEffect, useState } from "react";
import { TTSEngine } from "../lib/tts";

export type AriaMicMode = "push-to-talk" | "tap-to-toggle";

export interface AriaSettings {
  /** Whether ARIA speaks responses out loud. */
  talkbackEnabled: boolean;
  /** Whether the recorder auto-stops on detected silence. */
  vadEnabled: boolean;
  /** Sustained silence (ms) after speech that triggers auto-stop. */
  silenceMs: number;
  /** Hard cap on a single recording (ms). */
  maxDurationMs: number;
  /** Which TTS path to use. */
  ttsEngine: TTSEngine;
  /** Browser voice URI (only relevant for browser engine). */
  voiceURI: string | null;
  /** Browser TTS rate (0.5 .. 2). */
  rate: number;
  /** Mic interaction style. */
  micMode: AriaMicMode;
  /** Allow space-bar push-to-talk anywhere on the page. */
  spacePushToTalk: boolean;
  /** Subtle ambient hum + phase chimes on the orb (off by default). */
  ambientSound: boolean;
  /** Always-listen for the wake word (Brave/Chromium only; cloud STT). */
  wakeWordEnabled: boolean;
  /** Wake phrase that activates ARIA. */
  wakeWord: string;
  /** After waking, keep the conversation going hands-free until silence. */
  handsFree: boolean;
}

const DEFAULTS: AriaSettings = {
  talkbackEnabled: true,
  vadEnabled: true,
  silenceMs: 1500,
  maxDurationMs: 30000,
  ttsEngine: "auto",
  voiceURI: null,
  rate: 1.05,
  micMode: "tap-to-toggle",
  spacePushToTalk: true,
  ambientSound: false,
  wakeWordEnabled: false,
  wakeWord: "aria",
  handsFree: true,
};

const STORAGE_KEY = "anion-shell.aria.settings.v1";

function load(): AriaSettings {
  if (typeof window === "undefined") return DEFAULTS;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULTS;
    const parsed = JSON.parse(raw);
    return { ...DEFAULTS, ...parsed };
  } catch {
    return DEFAULTS;
  }
}

function save(s: AriaSettings): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(s));
  } catch {}
}

export function useAriaSettings(): {
  settings: AriaSettings;
  update: (patch: Partial<AriaSettings>) => void;
  reset: () => void;
} {
  const [settings, setSettings] = useState<AriaSettings>(load);

  useEffect(() => {
    save(settings);
  }, [settings]);

  const update = useCallback((patch: Partial<AriaSettings>) => {
    setSettings((s) => ({ ...s, ...patch }));
  }, []);

  const reset = useCallback(() => setSettings(DEFAULTS), []);

  return { settings, update, reset };
}
