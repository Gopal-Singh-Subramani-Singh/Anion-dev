import { useCallback, useEffect, useRef, useState } from "react";

export interface VoiceRecorderOptions {
  /** Whether to auto-stop on detected silence. */
  vadEnabled?: boolean;
  /** RMS threshold below which we consider it silence (0..1). Default 0.05. */
  silenceLevel?: number;
  /** Sustained silence (ms) after speech starts → auto-stop. Default 1500. */
  silenceMs?: number;
  /** Hard cap on recording duration (ms). Default 30000. */
  maxDurationMs?: number;
  /** RMS to register "speech started" (so we don't auto-stop before they talk). Default 0.08. */
  speechStartLevel?: number;
}

export interface VoiceRecorderState {
  recording: boolean;
  /** 0..1 RMS audio level. */
  level: number;
  /** True after speech has been detected at least once during this take. */
  speechDetected: boolean;
  /** ms since recording began (only updated while recording). */
  elapsedMs: number;
  error: string | null;
}

export interface VoiceRecorderApi extends VoiceRecorderState {
  start: () => Promise<void>;
  /** Returns the audio blob when stop completes. */
  stop: () => Promise<Blob | null>;
  /** Subscribe to "auto-stop" events from VAD. Returns the final blob. */
  onAutoStop: (cb: (blob: Blob | null) => void) => () => void;
  /** Live update options without reconstructing the hook. */
  setOptions: (opts: VoiceRecorderOptions) => void;
  supported: boolean;
  options: Required<VoiceRecorderOptions>;
}

const DEFAULTS: Required<VoiceRecorderOptions> = {
  vadEnabled: true,
  silenceLevel: 0.05,
  silenceMs: 1500,
  maxDurationMs: 30000,
  speechStartLevel: 0.08,
};

const PREFERRED_MIME_TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4",
];

function pickMime(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  for (const m of PREFERRED_MIME_TYPES) {
    try {
      if (MediaRecorder.isTypeSupported(m)) return m;
    } catch {}
  }
  return undefined;
}

export function useVoiceRecorder(initial: VoiceRecorderOptions = {}): VoiceRecorderApi {
  const [state, setState] = useState<VoiceRecorderState>({
    recording: false,
    level: 0,
    speechDetected: false,
    elapsedMs: 0,
    error: null,
  });

  // Mutable opts so VAD parameters can change while recording.
  const optsRef = useRef<Required<VoiceRecorderOptions>>({ ...DEFAULTS, ...initial });
  const setOptions = useCallback((opts: VoiceRecorderOptions) => {
    optsRef.current = { ...optsRef.current, ...opts };
  }, []);

  // Refs survive renders without retriggering effects.
  const mediaRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const rafRef = useRef<number | null>(null);
  const startTsRef = useRef<number>(0);
  const lastNonSilenceTsRef = useRef<number>(0);
  const speechDetectedRef = useRef<boolean>(false);
  const stopResolverRef = useRef<((b: Blob | null) => void) | null>(null);
  const autoStopListenersRef = useRef<Set<(b: Blob | null) => void>>(new Set());

  const supported =
    typeof window !== "undefined" &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof MediaRecorder !== "undefined";

  const cleanup = useCallback(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    try { sourceRef.current?.disconnect(); } catch {}
    sourceRef.current = null;
    try { analyserRef.current?.disconnect(); } catch {}
    analyserRef.current = null;
    try { audioCtxRef.current?.close(); } catch {}
    audioCtxRef.current = null;
    if (mediaRef.current) {
      mediaRef.current.getTracks().forEach((t) => t.stop());
      mediaRef.current = null;
    }
    recorderRef.current = null;
    speechDetectedRef.current = false;
  }, []);

  useEffect(() => () => cleanup(), [cleanup]);

  const onAutoStop = useCallback((cb: (b: Blob | null) => void) => {
    autoStopListenersRef.current.add(cb);
    return () => { autoStopListenersRef.current.delete(cb); };
  }, []);

  const stopInternal = useCallback(
    async (auto: boolean): Promise<Blob | null> => {
      if (!recorderRef.current) return null;
      return new Promise<Blob | null>((resolve) => {
        const orig = stopResolverRef.current;
        stopResolverRef.current = (blob) => {
          // First, satisfy the originally-awaited resolver (if any).
          orig?.(blob);
          if (auto) {
            for (const cb of autoStopListenersRef.current) {
              try { cb(blob); } catch {}
            }
          }
          resolve(blob);
        };
        try {
          recorderRef.current?.stop();
        } catch {
          cleanup();
          stopResolverRef.current?.(null);
          stopResolverRef.current = null;
          resolve(null);
        }
      });
    },
    [cleanup],
  );

  const start = useCallback(async () => {
    if (!supported) {
      setState((s) => ({ ...s, error: "Voice capture is not supported in this environment." }));
      return;
    }
    if (recorderRef.current) return;

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (e: any) {
      setState((s) => ({ ...s, error: e?.message || "microphone permission denied" }));
      return;
    }
    mediaRef.current = stream;

    const mime = pickMime();
    let recorder: MediaRecorder;
    try {
      recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    } catch (e: any) {
      cleanup();
      setState((s) => ({ ...s, error: e?.message || "could not start MediaRecorder" }));
      return;
    }

    chunksRef.current = [];
    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data);
    };
    recorder.onstop = () => {
      const type = mime || "audio/webm";
      const blob = chunksRef.current.length
        ? new Blob(chunksRef.current, { type })
        : null;
      cleanup();
      setState({
        recording: false,
        level: 0,
        speechDetected: false,
        elapsedMs: 0,
        error: null,
      });
      stopResolverRef.current?.(blob);
      stopResolverRef.current = null;
    };
    recorder.onerror = (ev: any) => {
      setState((s) => ({ ...s, error: ev?.error?.message || "recorder error" }));
    };
    recorder.start(80);

    startTsRef.current = performance.now();
    lastNonSilenceTsRef.current = startTsRef.current;
    speechDetectedRef.current = false;

    // ── Level meter + VAD ─────────────────────────────────────────
    try {
      const Ctx: typeof AudioContext =
        (window as any).AudioContext || (window as any).webkitAudioContext;
      audioCtxRef.current = new Ctx();
      sourceRef.current = audioCtxRef.current.createMediaStreamSource(stream);
      analyserRef.current = audioCtxRef.current.createAnalyser();
      analyserRef.current.fftSize = 1024;
      sourceRef.current.connect(analyserRef.current);

      const buf = new Uint8Array(analyserRef.current.fftSize);
      const tick = () => {
        if (!analyserRef.current || !recorderRef.current) return;
        analyserRef.current.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) {
          const v = (buf[i] - 128) / 128;
          sum += v * v;
        }
        const rms = Math.sqrt(sum / buf.length);
        const level = Math.min(1, rms * 4);
        const now = performance.now();
        const elapsedMs = now - startTsRef.current;

        const opts = optsRef.current;
        // Speech-start latch.
        if (!speechDetectedRef.current && level >= opts.speechStartLevel) {
          speechDetectedRef.current = true;
        }
        // Track last "loud" timestamp.
        if (level >= opts.silenceLevel) {
          lastNonSilenceTsRef.current = now;
        }

        // Push state every frame (cheap; React batches).
        setState((s) =>
          s.recording
            ? {
                ...s,
                level,
                speechDetected: speechDetectedRef.current,
                elapsedMs,
              }
            : s,
        );

        // Auto-stop conditions.
        if (opts.vadEnabled && speechDetectedRef.current) {
          const silenceFor = now - lastNonSilenceTsRef.current;
          if (silenceFor >= opts.silenceMs) {
            stopInternal(true);
            return;
          }
        }
        if (elapsedMs >= opts.maxDurationMs) {
          stopInternal(true);
          return;
        }

        rafRef.current = requestAnimationFrame(tick);
      };
      rafRef.current = requestAnimationFrame(tick);
    } catch {
      // Meter/VAD optional — recording still works without it.
    }

    recorderRef.current = recorder;
    setState({
      recording: true,
      level: 0,
      speechDetected: false,
      elapsedMs: 0,
      error: null,
    });
  }, [supported, cleanup, stopInternal]);

  const stop = useCallback(() => stopInternal(false), [stopInternal]);

  return {
    ...state,
    start,
    stop,
    onAutoStop,
    setOptions,
    supported,
    options: optsRef.current,
  };
}
