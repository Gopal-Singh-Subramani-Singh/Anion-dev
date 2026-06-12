import { useEffect, useRef, useState } from "react";

/**
 * useWakeWord — always-on keyword spotting via the browser SpeechRecognition
 * API (Chromium/Brave: `webkitSpeechRecognition`). When it hears the wake
 * phrase (e.g. "aria" / "hey aria") it fires `onWake()`.
 *
 * Constraints / notes:
 *  - SpeechRecognition is available in Brave/Chromium but NOT in the Tauri
 *    webkit2gtk webview — the hook no-ops gracefully there (`supported:false`).
 *  - Chromium routes recognition audio through Google's servers, so this is a
 *    cloud feature. It's strictly opt-in (gated by `enabled`).
 *  - Continuous recognition drops every ~minute; we auto-restart while active.
 *  - `paused` should be true while ARIA is itself recording/speaking so the
 *    recogniser doesn't fight the recorder for the mic or hear ARIA's TTS.
 */

interface Args {
  enabled: boolean;
  /** Wake phrase to match (case-insensitive substring). */
  phrase: string;
  /** Fired once per detection (with a cooldown). */
  onWake: () => void;
  /** Suspend detection (e.g. while recording / speaking). */
  paused?: boolean;
}

interface WakeWordState {
  supported: boolean;
  /** True while the recogniser is actively listening for the wake word. */
  listening: boolean;
  error: string | null;
}

import { connectEventStream } from "../lib/api";

const COOLDOWN_MS = 2500; // ignore repeat detections within this window

export function useWakeWord({ enabled, phrase, onWake, paused }: Args): WakeWordState {
  const isElectron = typeof navigator !== "undefined" && navigator.userAgent.toLowerCase().includes("electron");
  
  // Supported if either backend (Electron) or frontend (Chrome/Brave) can do it
  const hasBrowserSpeech = typeof window !== "undefined" &&
    !!((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition);
  
  const supported = isElectron || hasBrowserSpeech;

  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Keep live values in refs so the long-lived recogniser callbacks don't go
  // stale between renders.
  const onWakeRef = useRef(onWake);
  const phraseRef = useRef(phrase);
  const pausedRef = useRef(!!paused);
  useEffect(() => { onWakeRef.current = onWake; }, [onWake]);
  useEffect(() => { phraseRef.current = phrase; }, [phrase]);

  const recRef = useRef<any>(null);
  const lastFireRef = useRef(0);
  const stoppingRef = useRef(false);

  // Pause = actually relinquish the mic (so the recogniser doesn't fight the
  // recorder or hear ARIA's own TTS). Stops the recogniser; resumes on unpause.
  useEffect(() => {
    pausedRef.current = !!paused;
    const rec = recRef.current;
    if (!rec) return;
    try {
      if (paused) rec.stop();
      else rec.start();
    } catch { /* start/stop races are harmless */ }
  }, [paused]);

  useEffect(() => {
    if (!supported || !enabled) {
      setListening(false);
      return;
    }

    if (isElectron) {
      // Backend openwakeword listener
      setListening(true);
      const es = connectEventStream((type, data) => {
        if (type === "wake_word_detected" && !pausedRef.current) {
          const now = Date.now();
          if (now - lastFireRef.current >= COOLDOWN_MS) {
            lastFireRef.current = now;
            onWakeRef.current();
          }
        }
      });
      return () => {
        setListening(false);
        es.close();
      };
    }

    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    const rec = new SR();
    recRef.current = rec;
    stoppingRef.current = false;
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = "en-US";

    const restart = () => {
      if (stoppingRef.current || pausedRef.current) return;
      // Small delay so Chromium releases the previous session cleanly.
      window.setTimeout(() => {
        if (stoppingRef.current || pausedRef.current) return;
        try { rec.start(); } catch { /* already started */ }
      }, 350);
    };

    rec.onstart = () => setListening(true);
    rec.onerror = (e: any) => {
      // "no-speech" / "aborted" are routine for continuous mode — keep going.
      if (e?.error && e.error !== "no-speech" && e.error !== "aborted") {
        setError(e.error);
      }
    };
    rec.onend = () => {
      if (isElectron) return;
      setListening(false);
      restart();
    };
    rec.onresult = (ev: any) => {
      if (pausedRef.current) return;
      const want = phraseRef.current.trim().toLowerCase();
      if (!want) return;
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const heard = (ev.results[i][0]?.transcript || "").toLowerCase();
        if (heard.includes(want)) {
          const now = Date.now();
          if (now - lastFireRef.current >= COOLDOWN_MS) {
            lastFireRef.current = now;
            onWakeRef.current();
          }
          break;
        }
      }
    };

    if (!pausedRef.current) {
      try { rec.start(); } catch { /* ignore */ }
    }

    return () => {
      stoppingRef.current = true;
      try { rec.onend = null; rec.onresult = null; rec.onerror = null; } catch {}
      try { rec.stop(); } catch {}
      recRef.current = null;
      setListening(false);
    };
  }, [supported, enabled, isElectron]);

  return { supported, listening: listening && !paused, error };
}
