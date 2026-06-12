// Voice I/O for ARIA: browser SpeechRecognition + speechSynthesis.
// Falls back to text input when SpeechRecognition is unavailable.

import type { TTSPayload } from "./ws";

export type VoiceEvent =
  | { type: "listening" }
  | { type: "interim"; text: string }
  | { type: "final"; text: string }
  | { type: "speaking_started" }
  | { type: "speaking_ended" }
  | { type: "audio_level"; level: number }
  | { type: "error"; message: string }
  | { type: "ended" };

export type VoiceCallback = (ev: VoiceEvent) => void;

// SpeechRecognition is vendor-prefixed.
type SR = {
  new (): SpeechRecognitionLike;
};
interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onstart: ((ev: Event) => void) | null;
  onend: ((ev: Event) => void) | null;
  onerror: ((ev: { error: string }) => void) | null;
  onresult: ((ev: SpeechRecognitionResultList2) => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}
interface SpeechRecognitionResultList2 {
  resultIndex: number;
  results: ArrayLike<{
    isFinal: boolean;
    0: { transcript: string };
  }>;
}

declare global {
  interface Window {
    SpeechRecognition?: SR;
    webkitSpeechRecognition?: SR;
  }
}

function getSR(): SR | null {
  return window.SpeechRecognition ?? window.webkitSpeechRecognition ?? null;
}

export class AriaVoice {
  private recognition: SpeechRecognitionLike | null = null;
  private callback: VoiceCallback;
  private listening = false;
  private speaking = false;
  private streamDone = false;
  private audioContext: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private currentAudio: HTMLAudioElement | null = null;
  private rafId: number | null = null;

  constructor(callback: VoiceCallback) {
    this.callback = callback;
  }

  get supportsSpeechRecognition(): boolean {
    return getSR() !== null;
  }

  startListening(lang = "en-US"): boolean {
    if (this.listening) return true;
    const Ctor = getSR();
    if (!Ctor) {
      this.callback({
        type: "error",
        message: "Speech recognition is not available in this browser. Use the text input.",
      });
      return false;
    }
    const r = new Ctor();
    r.continuous = false;
    r.interimResults = true;
    r.lang = lang;
    r.onstart = () => {
      this.listening = true;
      this.callback({ type: "listening" });
    };
    r.onerror = (ev) => {
      this.callback({ type: "error", message: `mic: ${ev.error}` });
    };
    r.onend = () => {
      this.listening = false;
      this.recognition = null;
      this.callback({ type: "ended" });
    };
    r.onresult = (ev) => {
      const last = ev.results[ev.results.length - 1];
      const transcript = last[0].transcript;
      if (last.isFinal) {
        this.callback({ type: "final", text: transcript.trim() });
      } else {
        this.callback({ type: "interim", text: transcript });
      }
    };
    try {
      r.start();
    } catch (err) {
      this.callback({
        type: "error",
        message: `mic start failed: ${(err as Error).message}`,
      });
      return false;
    }
    this.recognition = r;
    return true;
  }

  stopListening(): void {
    if (!this.recognition) return;
    try {
      this.recognition.stop();
    } catch {
      /* ignore */
    }
  }

  isListening(): boolean {
    return this.listening;
  }

  isSpeaking(): boolean {
    return this.speaking;
  }

  cancelSpeech(): void {
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }
    if (this.currentAudio) {
      try {
        this.currentAudio.pause();
        this.currentAudio.src = "";
      } catch {
        /* ignore */
      }
      this.currentAudio = null;
    }
    this.streamDone = false;
    this.stopAudioLevelLoop();
    if (this.speaking) {
      this.speaking = false;
      this.callback({ type: "speaking_ended" });
    }
  }

  speak(payload: TTSPayload): void {
    const mode = payload.mode ?? "browser";
    if (mode === "local") {
      // Backend already played audio (macOS `say`). Just emit the speaking
      // bracketed events for UI continuity.
      this.speaking = true;
      this.callback({ type: "speaking_started" });
      // Estimate the duration roughly to swap state back.
      const ms = Math.max(800, payload.text.length * 55);
      window.setTimeout(() => {
        this.speaking = false;
        this.callback({ type: "speaking_ended" });
      }, ms);
      return;
    }
    if (mode === "audio_b64" && payload.audio_b64) {
      this.playBase64Audio(payload.audio_b64, payload.mime_type ?? "audio/mpeg");
      return;
    }
    // Default: browser TTS.
    this.speakWithBrowser(payload.text);
  }

  /**
   * Queue a streamed sentence chunk for browser TTS.
   *
   * Unlike :meth:`speak`, this does NOT cancel any in-flight speech — it
   * appends a new utterance to the speechSynthesis queue. The first chunk
   * fires speaking_started; the queue empties when speakStreamDone() is
   * called and all chunks have completed.
   */
  speakChunk(text: string): void {
    const trimmed = (text ?? "").trim();
    if (!trimmed) return;
    try {
      const utter = new SpeechSynthesisUtterance(trimmed);
      utter.rate = 1.0;
      utter.pitch = 1.0;
      utter.volume = 1.0;
      utter.onstart = () => {
        if (!this.speaking) {
          this.speaking = true;
          this.callback({ type: "speaking_started" });
          this.fakeAudioLevelLoop();
        }
      };
      utter.onend = () => {
        // Wait a tick — more chunks may still be queued. Only emit
        // speaking_ended when speechSynthesis is fully drained AND
        // speakStreamDone() has been called.
        window.setTimeout(() => this.maybeFinishStream(), 30);
      };
      utter.onerror = () => {
        window.setTimeout(() => this.maybeFinishStream(), 30);
      };
      window.speechSynthesis.speak(utter);
    } catch (err) {
      this.callback({
        type: "error",
        message: `speech synth chunk failed: ${(err as Error).message}`,
      });
    }
  }

  /** Mark the streamed reply as complete; speakChunk()s after this won't be expected. */
  speakStreamDone(): void {
    this.streamDone = true;
    // Trigger a check in case queue is already drained.
    window.setTimeout(() => this.maybeFinishStream(), 30);
  }

  private maybeFinishStream(): void {
    if (!this.streamDone) return;
    try {
      const synth = window.speechSynthesis;
      // pending = utterances queued, speaking = currently uttering
      if (synth.pending || synth.speaking) return;
    } catch {
      /* ignore */
    }
    if (this.speaking) {
      this.speaking = false;
      this.streamDone = false;
      this.stopAudioLevelLoop();
      this.callback({ type: "speaking_ended" });
    } else {
      this.streamDone = false;
    }
  }

  // ── browser speech synthesis ───────────────────────────────────────────

  private speakWithBrowser(text: string): void {
    if (!text) return;
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = 1.0;
    utter.pitch = 1.0;
    utter.volume = 1.0;
    utter.onstart = () => {
      this.speaking = true;
      this.callback({ type: "speaking_started" });
      this.fakeAudioLevelLoop();
    };
    utter.onend = () => {
      this.speaking = false;
      this.stopAudioLevelLoop();
      this.callback({ type: "speaking_ended" });
    };
    utter.onerror = () => {
      this.speaking = false;
      this.stopAudioLevelLoop();
      this.callback({ type: "speaking_ended" });
    };
    try {
      window.speechSynthesis.speak(utter);
    } catch (err) {
      this.callback({
        type: "error",
        message: `speech synth failed: ${(err as Error).message}`,
      });
    }
  }

  // ── ElevenLabs base64 audio ────────────────────────────────────────────

  private playBase64Audio(b64: string, mime: string): void {
    try {
      const bytes = atob(b64);
      const buf = new Uint8Array(bytes.length);
      for (let i = 0; i < bytes.length; i++) buf[i] = bytes.charCodeAt(i);
      const blob = new Blob([buf], { type: mime });
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.crossOrigin = "anonymous";
      this.currentAudio = audio;
      audio.onplay = () => {
        this.speaking = true;
        this.callback({ type: "speaking_started" });
        this.startAudioLevelLoop(audio);
      };
      audio.onended = () => {
        this.speaking = false;
        this.stopAudioLevelLoop();
        this.callback({ type: "speaking_ended" });
        URL.revokeObjectURL(url);
        this.currentAudio = null;
      };
      audio.onerror = () => {
        this.speaking = false;
        this.stopAudioLevelLoop();
        this.callback({ type: "speaking_ended" });
        this.currentAudio = null;
      };
      void audio.play().catch((err) => {
        this.callback({
          type: "error",
          message: `audio play failed: ${(err as Error).message}`,
        });
      });
    } catch (err) {
      this.callback({
        type: "error",
        message: `audio decode failed: ${(err as Error).message}`,
      });
    }
  }

  // ── audio level (for orb reactivity) ───────────────────────────────────

  private startAudioLevelLoop(media: HTMLMediaElement): void {
    try {
      this.audioContext =
        this.audioContext ?? new (window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext)();
      const src = this.audioContext.createMediaElementSource(media);
      const analyser = this.audioContext.createAnalyser();
      analyser.fftSize = 256;
      src.connect(analyser);
      analyser.connect(this.audioContext.destination);
      this.analyser = analyser;
      const data = new Uint8Array(analyser.frequencyBinCount);
      const loop = () => {
        if (!this.analyser) return;
        this.analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i];
        const level = sum / data.length / 255;
        this.callback({ type: "audio_level", level });
        this.rafId = window.requestAnimationFrame(loop);
      };
      loop();
    } catch (err) {
      console.warn("[aria] audio level loop failed", err);
      this.fakeAudioLevelLoop();
    }
  }

  private fakeAudioLevelLoop(): void {
    let t = 0;
    const tick = () => {
      t += 0.08;
      const level = 0.35 + Math.abs(Math.sin(t)) * 0.4;
      this.callback({ type: "audio_level", level });
      if (this.speaking) {
        this.rafId = window.requestAnimationFrame(tick);
      }
    };
    tick();
  }

  private stopAudioLevelLoop(): void {
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    if (this.analyser) {
      try {
        this.analyser.disconnect();
      } catch {
        /* ignore */
      }
      this.analyser = null;
    }
    this.callback({ type: "audio_level", level: 0 });
  }
}

// ── ambient (wake-word) listener ─────────────────────────────────────────
//
// Runs SpeechRecognition in continuous mode and watches every interim/final
// transcript for one of the configured wake words. When a wake fires, the
// listener pauses and emits ``wake_detected`` so main.ts can either:
//   - send the post-wake utterance straight to the backend (if the user said
//     "ARIA, what's the weather?"), or
//   - hand off to the active AriaVoice listener (if they only said "ARIA").
//
// Privacy: audio is processed by the browser's built-in SpeechRecognition.
// No raw audio is sent anywhere by ARIA itself unless a wake fires AND the
// user finishes a request — at which point only the recognized text travels.
//
// Note on browser quirks:
//   - SpeechRecognition self-terminates after silence; we restart it
//     automatically while ``active`` is true.
//   - Chrome may throttle background tabs. The listener is best-effort, not
//     a hard real-time guarantee.

export type AmbientEvent =
  | { type: "ambient_started" }
  | { type: "ambient_ended"; reason?: string }
  | {
      type: "wake_detected";
      transcript: string;
      wake_word: string;
      post_wake: string;
    }
  | { type: "ambient_error"; message: string };

export type AmbientCallback = (ev: AmbientEvent) => void;

/**
 * Build a case-insensitive regex that matches any of the supplied wake words
 * on word boundaries, longest-first so multi-word phrases win over their
 * single-word prefix.
 */
export function buildWakeRegex(words: readonly string[]): RegExp | null {
  const cleaned = Array.from(
    new Set(
      words
        .map((w) => (w ?? "").toLowerCase().trim().replace(/\s+/g, " "))
        .filter((w) => w.length > 0),
    ),
  );
  if (cleaned.length === 0) return null;
  // Longest first so "hey aria" matches before "aria".
  cleaned.sort((a, b) => b.length - a.length);
  const escaped = cleaned.map((w) =>
    w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
  );
  // Word boundary on both sides; allow trailing punctuation between wake
  // word and command (e.g. "ARIA, ..." or "ARIA: ...").
  return new RegExp(`\\b(${escaped.join("|")})\\b`, "i");
}

export class AriaAmbientListener {
  private recognition: SpeechRecognitionLike | null = null;
  private callback: AmbientCallback;
  private wakeRegex: RegExp | null = null;
  private active = false;
  private armed = false;
  private restartTimer: number | null = null;
  private restartBackoff = 250; // ms; doubles on consecutive errors, capped
  private lang: string;

  // Cooldown so we don't fire the same wake twice for one utterance.
  private cooldownUntil = 0;
  private readonly cooldownMs = 1500;

  constructor(callback: AmbientCallback, lang = "en-US") {
    this.callback = callback;
    this.lang = lang;
  }

  get supported(): boolean {
    return getSR() !== null;
  }

  isActive(): boolean {
    return this.active;
  }

  /** Start ambient listening. Returns true if a session was kicked off. */
  start(wakeWords: readonly string[]): boolean {
    if (this.active) return true;
    const Ctor = getSR();
    if (!Ctor) {
      this.callback({
        type: "ambient_error",
        message:
          "SpeechRecognition unavailable; ambient listening requires a Chromium-based browser.",
      });
      return false;
    }
    const regex = buildWakeRegex(wakeWords);
    if (!regex) {
      this.callback({
        type: "ambient_error",
        message: "No wake words configured.",
      });
      return false;
    }
    this.wakeRegex = regex;
    this.active = true;
    this.armed = true;
    this.callback({ type: "ambient_started" });
    this.spawnSession();
    return true;
  }

  /** Stop ambient listening and tear down the underlying recognition. */
  stop(reason?: string): void {
    if (!this.active && !this.recognition) return;
    this.active = false;
    this.armed = false;
    this.clearRestartTimer();
    if (this.recognition) {
      try {
        this.recognition.abort();
      } catch {
        /* ignore */
      }
      this.recognition = null;
    }
    this.callback({ type: "ambient_ended", reason });
  }

  /**
   * Temporarily disarm wake detection (e.g. while ARIA is speaking) without
   * tearing the recognition session down. Caller should call ``arm()`` when
   * detection should resume.
   */
  disarm(): void {
    this.armed = false;
  }

  arm(): void {
    if (!this.active) return;
    this.armed = true;
  }

  // ── internals ─────────────────────────────────────────────────────────

  private spawnSession(): void {
    if (!this.active) return;
    const Ctor = getSR();
    if (!Ctor) return;
    let r: SpeechRecognitionLike;
    try {
      r = new Ctor();
    } catch (err) {
      this.scheduleRestart(`construct: ${(err as Error).message}`);
      return;
    }
    r.continuous = true;
    r.interimResults = true;
    r.lang = this.lang;

    r.onstart = () => {
      this.restartBackoff = 250;
    };
    r.onerror = (ev) => {
      // "no-speech" and "aborted" are normal in continuous mode; log others.
      if (ev.error && ev.error !== "no-speech" && ev.error !== "aborted") {
        this.callback({
          type: "ambient_error",
          message: `ambient mic: ${ev.error}`,
        });
      }
    };
    r.onend = () => {
      this.recognition = null;
      // Browser self-terminated. If we're still active, restart shortly.
      if (this.active) this.scheduleRestart("auto-end");
    };
    r.onresult = (ev) => this.handleResult(ev);

    try {
      r.start();
      this.recognition = r;
    } catch (err) {
      // Calling start() while another session is alive throws; treat like a
      // restart.
      this.scheduleRestart(`start: ${(err as Error).message}`);
    }
  }

  private handleResult(ev: SpeechRecognitionResultList2): void {
    if (!this.armed || !this.wakeRegex) return;
    const now = Date.now();
    if (now < this.cooldownUntil) return;

    // Walk results from this resultIndex forward — we're only interested in
    // the latest segment.
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const res = ev.results[i];
      const transcript = (res[0]?.transcript ?? "").trim();
      if (!transcript) continue;
      const m = this.wakeRegex.exec(transcript);
      if (!m) continue;

      const wake = m[1].toLowerCase();
      const start = (m.index ?? 0) + m[0].length;
      // Trim any leading punctuation/space between wake and command.
      const postWake = transcript
        .slice(start)
        .replace(/^[\s,:;.!?-]+/, "")
        .trim();

      // For interim results, only fire when the post-wake text is
      // substantial enough to be a likely full command, OR when the result
      // is final. Otherwise we'd fire on every partial transcript.
      const isFinal = !!res.isFinal;
      const looksLikeFullCommand = postWake.length >= 4;

      if (!isFinal && !looksLikeFullCommand) continue;

      this.cooldownUntil = now + this.cooldownMs;
      this.armed = false; // Disarm until consumer rearms.
      this.callback({
        type: "wake_detected",
        transcript,
        wake_word: wake,
        post_wake: postWake,
      });
      return;
    }
  }

  private scheduleRestart(_reason: string): void {
    if (!this.active) return;
    this.clearRestartTimer();
    const delay = this.restartBackoff;
    this.restartBackoff = Math.min(this.restartBackoff * 2, 4000);
    this.restartTimer = window.setTimeout(() => {
      this.restartTimer = null;
      this.spawnSession();
    }, delay);
  }

  private clearRestartTimer(): void {
    if (this.restartTimer !== null) {
      window.clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
  }
}

// ── barge-in listener ────────────────────────────────────────────────────
//
// Active only while ARIA is speaking. Detects ANY substantial speech and
// fires once so main.ts can:
//   - cancel the current TTS playback
//   - start a normal active listening session for the user's interruption
//
// Heuristics:
//   - Use SR continuous=true + interimResults=true.
//   - Only fire when the latest interim transcript has 3+ words OR is
//     marked final, to avoid triggering on coughs / fragments.
//   - Self-disarm immediately after first fire.

export type BargeInEvent =
  | { type: "barge_in_started" }
  | { type: "barge_in_ended"; reason?: string }
  | { type: "barge_in_detected"; transcript: string; final: boolean }
  | { type: "barge_in_error"; message: string };

export type BargeInCallback = (ev: BargeInEvent) => void;

export class AriaBargeInListener {
  private recognition: SpeechRecognitionLike | null = null;
  private callback: BargeInCallback;
  private active = false;
  private armed = false;
  private lang: string;
  private restartTimer: number | null = null;

  constructor(callback: BargeInCallback, lang = "en-US") {
    this.callback = callback;
    this.lang = lang;
  }

  get supported(): boolean {
    return getSR() !== null;
  }

  start(): boolean {
    if (this.active) return true;
    const Ctor = getSR();
    if (!Ctor) return false;
    this.active = true;
    this.armed = true;
    this.callback({ type: "barge_in_started" });
    this.spawnSession();
    return true;
  }

  stop(reason?: string): void {
    if (!this.active && !this.recognition) return;
    this.active = false;
    this.armed = false;
    if (this.restartTimer !== null) {
      window.clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
    if (this.recognition) {
      try {
        this.recognition.abort();
      } catch {
        /* ignore */
      }
      this.recognition = null;
    }
    this.callback({ type: "barge_in_ended", reason });
  }

  private spawnSession(): void {
    if (!this.active) return;
    const Ctor = getSR();
    if (!Ctor) return;
    let r: SpeechRecognitionLike;
    try {
      r = new Ctor();
    } catch (err) {
      this.scheduleRestart(`construct: ${(err as Error).message}`);
      return;
    }
    r.continuous = true;
    r.interimResults = true;
    r.lang = this.lang;

    r.onerror = (ev) => {
      if (ev.error && ev.error !== "no-speech" && ev.error !== "aborted") {
        this.callback({
          type: "barge_in_error",
          message: `barge mic: ${ev.error}`,
        });
      }
    };
    r.onend = () => {
      this.recognition = null;
      if (this.active) this.scheduleRestart("auto-end");
    };
    r.onresult = (ev) => {
      if (!this.armed) return;
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const res = ev.results[i];
        const transcript = (res[0]?.transcript ?? "").trim();
        if (!transcript) continue;
        const wordCount = transcript.split(/\s+/).filter(Boolean).length;
        const isFinal = !!res.isFinal;
        // Fire on either a substantial interim (likely real interruption)
        // or any non-empty final.
        if (!isFinal && wordCount < 3) continue;
        this.armed = false;
        this.callback({
          type: "barge_in_detected",
          transcript,
          final: isFinal,
        });
        return;
      }
    };

    try {
      r.start();
      this.recognition = r;
    } catch (err) {
      this.scheduleRestart(`start: ${(err as Error).message}`);
    }
  }

  private scheduleRestart(_reason: string): void {
    if (!this.active) return;
    if (this.restartTimer !== null) return;
    this.restartTimer = window.setTimeout(() => {
      this.restartTimer = null;
      this.spawnSession();
    }, 300);
  }
}
