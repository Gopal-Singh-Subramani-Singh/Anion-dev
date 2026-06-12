import { useCallback, useEffect, useRef, useState } from "react";
import {
  CompanionConversation,
  getCompanionHistory,
  interruptCompanion,
  loadCompanionConversation,
  newConversation as newCompanionConversation,
  streamCompanionChat,
  transcribeAudio,
} from "../lib/api";
import type { CompanionMessage } from "../lib/types";
import { speak, TTSHandle } from "../lib/tts";
import type { AriaSettings } from "./useAriaSettings";

export type AriaPhase =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "success"
  | "error"
  | "processing";

export interface AriaTurn {
  id: string;
  role: "user" | "assistant";
  text: string;
  ts: string;
  streaming?: boolean;
  error?: string;
}

export interface UseAriaConversationApi {
  phase: AriaPhase;
  liveTranscript: string;
  turns: AriaTurn[];
  history: CompanionConversation[];
  currentConversationId: string | null;
  status: string;
  statusNote: string;
  /** True while TTS is producing speech. */
  speaking: boolean;

  speakWithVoice: (audio: Blob) => Promise<void>;
  speakWithText: (text: string) => Promise<void>;
  cancel: () => void;
  newConversation: () => Promise<void>;
  loadConversation: (id: string) => Promise<void>;
  refreshHistory: () => Promise<void>;
}

interface Args {
  settings: AriaSettings;
}

/** JARVIS-style flow: record → transcribe → companion stream → TTS playback. */
export function useAriaConversation({ settings }: Args): UseAriaConversationApi {
  const [phase, setPhase] = useState<AriaPhase>("idle");
  const [liveTranscript, setLiveTranscript] = useState("");
  const [turns, setTurns] = useState<AriaTurn[]>([]);
  const [history, setHistory] = useState<CompanionConversation[]>([]);
  const [currentConversationId, setCurrentConversationId] = useState<string | null>(null);
  const [status, setStatus] = useState("Idle");
  const [statusNote, setStatusNote] = useState("Tap the mic to talk");
  const [speaking, setSpeaking] = useState(false);

  const abortRef = useRef<(() => void) | null>(null);
  const ttsRef = useRef<TTSHandle | null>(null);
  // Always-current settings ref so closures pick up latest toggles.
  const settingsRef = useRef<AriaSettings>(settings);
  useEffect(() => { settingsRef.current = settings; }, [settings]);

  const refreshHistory = useCallback(async () => {
    const h = await getCompanionHistory();
    setHistory(h.conversations || []);
    setCurrentConversationId(h.current_id ?? null);
  }, []);

  useEffect(() => { refreshHistory(); }, [refreshHistory]);

  const stopTTS = useCallback(() => {
    ttsRef.current?.cancel();
    ttsRef.current = null;
    setSpeaking(false);
  }, []);

  const cancel = useCallback(() => {
    abortRef.current?.();
    abortRef.current = null;
    stopTTS();
    interruptCompanion().catch(() => {});
    setPhase("idle");
    setStatus("Idle");
    setStatusNote("Tap the mic to talk");
  }, [stopTTS]);

  // Settle helper used by every code path that finishes speaking.
  // ``flashSuccess`` shows the success phase for ~900ms before going
  // idle — gives the orb a chance to play its one-shot burst envelope
  // so the user actually sees a confirmation when an action completes.
  const settleIdle = useCallback((delayMs = 0, flashSuccess = false) => {
    if (flashSuccess) {
      setPhase("success");
      setStatus("Complete");
      setStatusNote("Done.");
      window.setTimeout(() => {
        setPhase("idle");
        setStatus("Idle");
        setStatusNote("Tap the mic to talk");
        refreshHistory();
      }, 900 + delayMs);
    } else {
      window.setTimeout(() => {
        setPhase("idle");
        setStatus("Idle");
        setStatusNote("Tap the mic to talk");
        refreshHistory();
      }, delayMs);
    }
  }, [refreshHistory]);

  const speakWithText = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;

      stopTTS();

      const userTurn: AriaTurn = {
        id: `u-${Date.now()}`,
        role: "user",
        text: trimmed,
        ts: new Date().toISOString(),
      };
      const asstTurn: AriaTurn = {
        id: `a-${Date.now() + 1}`,
        role: "assistant",
        text: "",
        ts: new Date().toISOString(),
        streaming: true,
      };
      setTurns((prev) => [...prev, userTurn, asstTurn]);

      setPhase("thinking");
      setStatus("Processing");
      setStatusNote("Thinking…");

      let acc = "";
      let started = false;
      const ctrl = streamCompanionChat(
        trimmed,
        (delta) => {
          acc += delta;
          if (!started) {
            started = true;
            setPhase("speaking");
            setStatus("Active");
            setStatusNote("Composing reply");
          }
          setTurns((prev) =>
            prev.map((t) =>
              t.id === asstTurn.id ? { ...t, text: acc } : t,
            ),
          );
        },
        () => {
          abortRef.current = null;
          const full = acc;
          setTurns((prev) =>
            prev.map((t) =>
              t.id === asstTurn.id ? { ...t, text: full, streaming: false } : t,
            ),
          );

          const s = settingsRef.current;
          if (s.talkbackEnabled && full.trim()) {
            setStatus("Speaking");
            setStatusNote("Voice synthesis");
            setPhase("speaking");
            setSpeaking(true);
            const handle = speak(full, {
              engine: s.ttsEngine,
              voiceURI: s.voiceURI || undefined,
              rate: s.rate,
              onEnd: () => {
                setSpeaking(false);
                ttsRef.current = null;
                settleIdle(0, true);
              },
              onError: () => {
                setSpeaking(false);
                ttsRef.current = null;
                settleIdle(0);
              },
            });
            ttsRef.current = handle;
            // Safety settle for the "auto" engine where we may not get an
            // onEnd from server-side TTS (estimated by length).
            const fallbackMs = Math.min(20000, Math.max(1500, (full.length / 12) * 1000));
            window.setTimeout(() => {
              if (ttsRef.current === handle) {
                setSpeaking(false);
                ttsRef.current = null;
                settleIdle(0, true);
              }
            }, fallbackMs);
          } else {
            // Talkback off — flash success then settle.
            settleIdle(0, true);
          }
        },
        (errMsg) => {
          abortRef.current = null;
          setTurns((prev) =>
            prev.map((t) =>
              t.id === asstTurn.id
                ? { ...t, text: t.text || "(no response)", streaming: false, error: errMsg }
                : t,
            ),
          );
          setPhase("error");
          setStatus("Error");
          setStatusNote(errMsg);
          settleIdle(3000);
        },
      );
      abortRef.current = () => ctrl.abort();
    },
    [stopTTS, settleIdle],
  );

  const speakWithVoice = useCallback(
    async (audio: Blob) => {
      stopTTS();
      setPhase("processing");
      setStatus("Processing");
      setStatusNote("Transcribing…");
      setLiveTranscript("…");

      let text = "";
      try {
        text = await transcribeAudio(audio);
      } catch (e: any) {
        setPhase("error");
        setStatus("Error");
        setStatusNote(e?.message || "transcription failed");
        setLiveTranscript("");
        settleIdle(2500);
        return;
      }
      setLiveTranscript("");
      if (!text) {
        setPhase("error");
        setStatus("Error");
        setStatusNote("Didn't catch that — try again");
        settleIdle(2200);
        return;
      }
      await speakWithText(text);
    },
    [speakWithText, settleIdle, stopTTS],
  );

  const newConversation = useCallback(async () => {
    cancel();
    const result = await newCompanionConversation();
    setCurrentConversationId(result?.id ?? null);
    setTurns([]);
    refreshHistory();
  }, [cancel, refreshHistory]);

  const loadConversation = useCallback(
    async (id: string) => {
      cancel();
      const data = await loadCompanionConversation(id);
      setCurrentConversationId(data.id || id);
      const loaded: AriaTurn[] = (data.messages || []).map((m: CompanionMessage, i) => ({
        id: `${id}-${i}`,
        role: m.role === "user" ? "user" : "assistant",
        text: m.content,
        ts: m.timestamp ? new Date(m.timestamp).toISOString() : new Date().toISOString(),
      }));
      setTurns(loaded);
      refreshHistory();
    },
    [cancel, refreshHistory],
  );

  return {
    phase,
    liveTranscript,
    turns,
    history,
    currentConversationId,
    status,
    statusNote,
    speaking,
    speakWithVoice,
    speakWithText,
    cancel,
    newConversation,
    loadConversation,
    refreshHistory,
  };
}
