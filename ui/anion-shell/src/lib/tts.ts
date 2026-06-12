/**
 * lib/tts.ts — speak text via the best available engine.
 *
 *   1. "server"  — POST /api/companion/speak; backend synthesises and plays.
 *   2. "browser" — window.speechSynthesis (built into webkit2gtk / Tauri's
 *                  webview, plus all modern browsers). Doesn't need a
 *                  backend TTS engine to be installed.
 *   3. "auto"    — try server with a 1.2s timeout, fall back to browser
 *                  if it doesn't return ok in time.
 *
 * The browser path is what actually fixes "ARIA doesn't speak back" when
 * the Python TTS pipeline is silent.
 */

import { companionSpeak } from "./api";

export type TTSEngine = "auto" | "server" | "browser";

export interface TTSOptions {
  engine?: TTSEngine;
  /** Voice URI for the browser engine; ignored by the server path. */
  voiceURI?: string;
  /** 0.5 .. 2 — playback speed for the browser engine. */
  rate?: number;
  /** 0 .. 1 — volume for the browser engine. */
  volume?: number;
  /** 0 .. 2 — pitch for the browser engine. */
  pitch?: number;
  /** ms to wait for the server engine before falling back. Default 1200. */
  serverTimeoutMs?: number;
  /** Called when speech actually starts (browser engine only). */
  onStart?: () => void;
  /** Called when speech ends successfully. */
  onEnd?: () => void;
  /** Called on any error. */
  onError?: (err: Error) => void;
  /** 0..1 amplitude pulses (browser engine word boundaries) for orb reactivity. */
  onLevel?: (level: number) => void;
}

export interface TTSHandle {
  /** Stop speech immediately. */
  cancel: () => void;
  /** Resolves when speech has finished (success or cancel). */
  done: Promise<void>;
}

const DEFAULTS: Required<Omit<TTSOptions, "voiceURI" | "onStart" | "onEnd" | "onError" | "onLevel">> = {
  engine: "auto",
  rate: 1.0,
  volume: 1.0,
  pitch: 1.0,
  serverTimeoutMs: 60000,
};

/** True if the browser exposes Web Speech API. */
export function browserTTSAvailable(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

/** All voices the browser engine knows about. May be empty until ready. */
export function listBrowserVoices(): SpeechSynthesisVoice[] {
  if (!browserTTSAvailable()) return [];
  return window.speechSynthesis.getVoices();
}

/** Resolves once the voices list is populated (some engines load async). */
export function whenBrowserVoicesReady(): Promise<SpeechSynthesisVoice[]> {
  if (!browserTTSAvailable()) return Promise.resolve([]);
  const initial = window.speechSynthesis.getVoices();
  if (initial.length > 0) return Promise.resolve(initial);
  return new Promise((resolve) => {
    let done = false;
    const onChange = () => {
      const v = window.speechSynthesis.getVoices();
      if (v.length > 0 && !done) {
        done = true;
        window.speechSynthesis.removeEventListener("voiceschanged", onChange);
        resolve(v);
      }
    };
    window.speechSynthesis.addEventListener("voiceschanged", onChange);
    // Some engines never fire voiceschanged; bail after 1.5s.
    window.setTimeout(() => {
      if (!done) {
        done = true;
        window.speechSynthesis.removeEventListener("voiceschanged", onChange);
        resolve(window.speechSynthesis.getVoices());
      }
    }, 1500);
  });
}

/** Pick the best default voice (English, "natural" preference). */
export function pickDefaultVoice(
  voices: SpeechSynthesisVoice[],
): SpeechSynthesisVoice | undefined {
  if (voices.length === 0) return undefined;
  const en = voices.filter((v) => v.lang?.toLowerCase().startsWith("en"));
  const pool = en.length > 0 ? en : voices;
  // Prefer Google / natural / neural / premium in name.
  const ranked = [...pool].sort((a, b) => {
    const score = (v: SpeechSynthesisVoice) => {
      const n = (v.name || "").toLowerCase();
      let s = 0;
      if (n.includes("google")) s += 5;
      if (n.includes("natural") || n.includes("neural")) s += 4;
      if (n.includes("premium") || n.includes("enhanced")) s += 3;
      if (v.localService) s += 1;
      if (n.includes("samantha") || n.includes("alex")) s += 2;
      return s;
    };
    return score(b) - score(a);
  });
  return ranked[0];
}

/** Cancel any in-flight browser speech. */
export function cancelBrowserSpeech(): void {
  if (browserTTSAvailable()) window.speechSynthesis.cancel();
}

function speakBrowser(text: string, opts: TTSOptions): TTSHandle {
  if (!browserTTSAvailable()) {
    const err = new Error("Browser TTS not available");
    opts.onError?.(err);
    return { cancel: () => {}, done: Promise.reject(err) };
  }

  const u = new SpeechSynthesisUtterance(text);
  u.rate = opts.rate ?? DEFAULTS.rate;
  u.volume = opts.volume ?? DEFAULTS.volume;
  u.pitch = opts.pitch ?? DEFAULTS.pitch;

  if (opts.voiceURI) {
    const v = listBrowserVoices().find((v) => v.voiceURI === opts.voiceURI);
    if (v) {
      u.voice = v;
      if (v.lang) u.lang = v.lang;
    }
  } else {
    const def = pickDefaultVoice(listBrowserVoices());
    if (def) {
      u.voice = def;
      if (def.lang) u.lang = def.lang;
    }
  }

  let resolveDone: () => void = () => {};
  const done = new Promise<void>((res) => (resolveDone = res));

  let cancelled = false;

  u.onstart = () => opts.onStart?.();
  u.onend = () => {
    opts.onLevel?.(0);
    opts.onEnd?.();
    resolveDone();
  };
  // Per-word amplitude pulses so the orb visibly speaks along. Not every
  // engine fires onboundary (webkit2gtk is spotty) — the caller also runs
  // a synthetic envelope as a fallback, so a missing event is harmless.
  u.onboundary = () => opts.onLevel?.(0.85);
  u.onerror = (e) => {
    if (cancelled) return;
    opts.onLevel?.(0);
    opts.onError?.(new Error((e as any).error || "speech synthesis error"));
    resolveDone();
  };

  // Some engines have a known bug where speech is cut off after ~15s.
  // Re-priming the engine just before queueing helps in webkit2gtk.
  try { window.speechSynthesis.cancel(); } catch {}
  window.speechSynthesis.speak(u);

  return {
    cancel: () => {
      cancelled = true;
      try { window.speechSynthesis.cancel(); } catch {}
      resolveDone();
    },
    done,
  };
}

async function speakServerWithTimeout(
  text: string,
  timeoutMs: number,
): Promise<boolean> {
  const ctrl = new AbortController();
  const t = window.setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    // companionSpeak doesn't accept signal yet — but its internal fetch
    // will return on its own schedule. We race a timeout on the promise.
    const result = await Promise.race([
      companionSpeak(text).then(() => true),
      new Promise<boolean>((resolve) => {
        ctrl.signal.addEventListener("abort", () => resolve(false));
      }),
    ]);
    return result;
  } catch {
    return false;
  } finally {
    window.clearTimeout(t);
  }
}

/**
 * Speak `text` via the chosen engine (or auto-fallback). Returns a handle
 * the caller can cancel to interrupt mid-utterance.
 */
export function speak(text: string, opts: TTSOptions = {}): TTSHandle {
  const merged: TTSOptions = { ...DEFAULTS, ...opts };
  const trimmed = text.trim();
  if (!trimmed) {
    return { cancel: () => {}, done: Promise.resolve() };
  }

  let cancelled = false;
  let inner: TTSHandle | null = null;

  const done = (async () => {
    if (merged.engine === "browser") {
      inner = speakBrowser(trimmed, merged);
      return inner.done;
    }

    if (merged.engine === "server") {
      const ok = await speakServerWithTimeout(trimmed, merged.serverTimeoutMs ?? 60000);
      if (!ok && !cancelled) {
        merged.onError?.(new Error("Server TTS unavailable"));
      } else if (!cancelled) {
        merged.onEnd?.();
      }
      return;
    }

    // auto: try server first, fall back to browser if it fails or times out.
    const ok = await speakServerWithTimeout(trimmed, merged.serverTimeoutMs ?? 60000);
    if (cancelled) return;
    if (ok) {
      // We don't get a duration from the server — caller will treat the
      // estimated playback window via a timer if it cares.
      merged.onStart?.();
      merged.onEnd?.();
      return;
    }
    if (browserTTSAvailable()) {
      inner = speakBrowser(trimmed, merged);
      return inner.done;
    }
    merged.onError?.(new Error("No TTS engine available"));
  })();

  return {
    cancel: () => {
      cancelled = true;
      inner?.cancel();
      cancelBrowserSpeech();
    },
    done,
  };
}
