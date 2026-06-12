import React, { useEffect, useRef, useState, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Mic,
  MicOff,
  Send,
  History as HistoryIcon,
  X,
  Plus,
  AlertTriangle,
  Sparkles,
  Volume2,
  VolumeX,
  Settings,
  Activity,
  Square,
  Ear,
  Play,
} from "lucide-react";
import { useVoiceRecorder } from "../../hooks/useVoiceRecorder";
import { useAriaConversation, AriaPhase, AriaTurn } from "../../hooks/useAriaConversation";
import { useAriaSettings } from "../../hooks/useAriaSettings";
import { useWakeWord } from "../../hooks/useWakeWord";
import { useClickOutside } from "../../hooks/useClickOutside";
import {
  browserTTSAvailable,
  cancelBrowserSpeech,
  pickDefaultVoice,
  whenBrowserVoicesReady,
} from "../../lib/tts";
import { companionSpeak } from "../../lib/api";

interface Props {
  onPhaseChange?: (phase: AriaPhase, status: string, note: string) => void;
  /** Pushed ~per frame: 0..1 voice amplitude (mic while listening, TTS while speaking). */
  onAudioLevel?: (level: number) => void;
  /** Forwarded when the ambient-sound setting changes. */
  onAmbientChange?: (enabled: boolean) => void;
}

export function AriaVoicePanel({ onPhaseChange, onAudioLevel, onAmbientChange }: Props) {
  const { settings, update: updateSettings } = useAriaSettings();
  const conv = useAriaConversation({ settings });

  const recorder = useVoiceRecorder({
    vadEnabled: settings.vadEnabled,
    silenceMs: settings.silenceMs,
    maxDurationMs: settings.maxDurationMs,
  });

  // Keep recorder options in sync with live settings.
  useEffect(() => {
    recorder.setOptions({
      vadEnabled: settings.vadEnabled,
      silenceMs: settings.silenceMs,
      maxDurationMs: settings.maxDurationMs,
    });
  }, [settings.vadEnabled, settings.silenceMs, settings.maxDurationMs, recorder]);

  // Submit blob automatically when VAD auto-stops.
  useEffect(() => {
    return recorder.onAutoStop((blob) => {
      if (blob) conv.speakWithVoice(blob);
    });
  }, [recorder, conv]);

  // ── JARVIS mode: wake word + hands-free autonomous conversation ──────
  const [handsFreeActive, setHandsFreeActive] = useState(false);
  const handsFreeRef = useRef(false);
  const setHandsFree = (v: boolean) => { handsFreeRef.current = v; setHandsFreeActive(v); };

  // Wake word ("aria") → start a listening session. Paused while ARIA is
  // recording or speaking so the recogniser releases the mic and doesn't
  // hear ARIA's own voice.
  const onWake = useCallback(() => {
    if (recorder.recording || conv.speaking) return;
    if (settings.handsFree) setHandsFree(true);
    recorder.start();
  }, [recorder, conv.speaking, settings.handsFree]);

  const wake = useWakeWord({
    enabled: settings.wakeWordEnabled,
    phrase: settings.wakeWord,
    paused: recorder.recording || conv.speaking,
    onWake,
  });

  // Re-arm: after a turn finishes (back to idle, not speaking), automatically
  // listen again so the conversation continues hands-free.
  useEffect(() => {
    if (!handsFreeActive) return;
    if (conv.phase !== "idle" || recorder.recording || conv.speaking) return;
    const t = window.setTimeout(() => {
      if (handsFreeRef.current && !recorder.recording && !conv.speaking) {
        recorder.start();
      }
    }, 600);
    return () => window.clearTimeout(t);
  }, [handsFreeActive, conv.phase, conv.speaking, recorder.recording, recorder]);

  // Silence watchdog: if a hands-free listen hears nothing, end the session
  // ("going quiet — say the wake word again"). Cleared the moment speech is
  // detected, so an active reply is never cut off.
  useEffect(() => {
    if (!handsFreeActive || !recorder.recording || recorder.speechDetected) return;
    const t = window.setTimeout(() => {
      if (handsFreeRef.current && recorder.recording && !recorder.speechDetected) {
        recorder.stop();          // manual stop → not submitted
        setHandsFree(false);
      }
    }, 7000);
    return () => window.clearTimeout(t);
  }, [handsFreeActive, recorder.recording, recorder.speechDetected, recorder]);

  // Surface phase to the iframe orb.
  useEffect(() => {
    onPhaseChange?.(conv.phase, conv.status, conv.statusNote);
  }, [conv.phase, conv.status, conv.statusNote, onPhaseChange]);

  // Forward real mic amplitude to the orb every frame while recording.
  useEffect(() => {
    if (recorder.recording) onAudioLevel?.(recorder.level);
  }, [recorder.recording, recorder.level, onAudioLevel]);

  // Forward the ambient-sound preference to the orb.
  useEffect(() => {
    onAmbientChange?.(settings.ambientSound);
  }, [settings.ambientSound, onAmbientChange]);

  // While ARIA is speaking, emit a synthetic wavering envelope so the orb
  // visibly "talks". (Browser speechSynthesis can't be tapped via Web Audio,
  // and onboundary support is spotty — a wavering envelope is robust and
  // reads as natural speech cadence.)
  useEffect(() => {
    if (!conv.speaking) return;
    let raf = 0;
    let last = 0;
    const loop = (t: number) => {
      // ~12 Hz wavering "syllables" with slow amplitude drift + light noise.
      const base = 0.34 + 0.22 * Math.abs(Math.sin(t / 90));
      const syl  = 0.18 * Math.sin(t / 55);
      const noise = (Math.random() - 0.5) * 0.10;
      const level = Math.max(0.12, Math.min(0.85, base + syl + noise));
      if (t - last > 40) { onAudioLevel?.(level); last = t; }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(raf);
      onAudioLevel?.(0);
    };
  }, [conv.speaking, onAudioLevel]);

  // Click-the-orb-to-talk: the orb iframe posts {type:'aria-orb-tap'} on a
  // tap. Toggle the mic from here (we own the recorder + conversation).
  // A ref keeps the listener pointed at the latest handler without churn.
  const micToggleRef = useRef<() => void>(() => {});
  useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      if (ev?.data?.type === "aria-orb-tap") micToggleRef.current();
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, []);

  // ── UI state ────────────────────────────────────────────────────
  const [textInput, setTextInput] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [browserVoices, setBrowserVoices] = useState<SpeechSynthesisVoice[]>([]);

  const turnsScrollRef = useRef<HTMLDivElement>(null);
  const settingsRef = useRef<HTMLDivElement>(null);
  useClickOutside(settingsRef, () => setSettingsOpen(false), settingsOpen);

  // Pull browser TTS voices on mount.
  useEffect(() => {
    if (!browserTTSAvailable()) return;
    let cancelled = false;
    whenBrowserVoicesReady().then((vs) => {
      if (cancelled) return;
      setBrowserVoices(vs);
      // Auto-pick a default voice once if none stored yet.
      if (!settings.voiceURI) {
        const def = pickDefaultVoice(vs);
        if (def) updateSettings({ voiceURI: def.voiceURI });
      }
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auto-scroll turn ticker to latest.
  useEffect(() => {
    if (!turnsScrollRef.current) return;
    turnsScrollRef.current.scrollTop = turnsScrollRef.current.scrollHeight;
  }, [conv.turns.length, conv.turns[conv.turns.length - 1]?.text]);

  // Spacebar push-to-talk (when not typing). Only when enabled in settings.
  useEffect(() => {
    if (!settings.spacePushToTalk) return;
    let pressed = false;
    const isFormTarget = (t: EventTarget | null) =>
      !!t && /^(INPUT|TEXTAREA|SELECT)$/.test((t as HTMLElement).tagName);

    const onDown = async (e: KeyboardEvent) => {
      if (e.code !== "Space" || e.repeat) return;
      if (isFormTarget(e.target)) return;
      if (pressed) return;
      pressed = true;
      e.preventDefault();
      await recorder.start();
    };
    const onUp = async (e: KeyboardEvent) => {
      if (e.code !== "Space") return;
      if (isFormTarget(e.target)) return;
      if (!pressed) return;
      pressed = false;
      e.preventDefault();
      const blob = await recorder.stop();
      if (blob) await conv.speakWithVoice(blob);
    };

    window.addEventListener("keydown", onDown);
    window.addEventListener("keyup", onUp);
    return () => {
      window.removeEventListener("keydown", onDown);
      window.removeEventListener("keyup", onUp);
    };
  }, [recorder, conv, settings.spacePushToTalk]);

  const handleMicClick = async () => {
    if (recorder.recording) {
      setHandsFree(false);
      const blob = await recorder.stop();
      if (blob) await conv.speakWithVoice(blob);
    } else {
      await recorder.start();
    }
  };
  micToggleRef.current = handleMicClick;

  const handleTextSubmit = async () => {
    const t = textInput.trim();
    if (!t) return;
    setTextInput("");
    await conv.speakWithText(t);
  };

  const stopSpeaking = () => {
    cancelBrowserSpeech();
    conv.cancel();
  };

  const recentTurns = conv.turns.slice(-4);
  const phase = recorder.recording ? "listening" : conv.phase;
  const vadActiveHint =
    recorder.recording && settings.vadEnabled
      ? recorder.speechDetected
        ? "Auto-stops on silence…"
        : "Listening…"
      : null;

  return (
    <div className="aria-voice-panel">
      {/* Recent turns ticker */}
      <AnimatePresence>
        {recentTurns.length > 0 && (
          <motion.div
            ref={turnsScrollRef}
            className="aria-voice-turns"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 8 }}
          >
            {recentTurns.map((t) => (
              <TurnBubble key={t.id} turn={t} />
            ))}
          </motion.div>
        )}
      </AnimatePresence>

      {/* Live transcript / status pill */}
      <AnimatePresence>
        {(recorder.recording || phase === "processing" || conv.liveTranscript || conv.speaking) && (
          <motion.div
            className="aria-voice-live"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 6 }}
          >
            <span className="aria-voice-live__dot" aria-hidden="true" />
            {conv.speaking
              ? "Speaking…"
              : recorder.recording
                ? vadActiveHint || "Listening…"
                : phase === "processing"
                  ? "Transcribing…"
                  : conv.liveTranscript}
            {conv.speaking && (
              <button
                type="button"
                className="aria-voice-live__stop"
                onClick={stopSpeaking}
                aria-label="Stop speaking"
                title="Stop speaking"
              >
                <Square size={10} />
              </button>
            )}
          </motion.div>
        )}
      </AnimatePresence>

      {/* Wake / hands-free status chip */}
      {settings.wakeWordEnabled && wake.supported && (
        <div className={`aria-wake-chip${handsFreeActive ? " aria-wake-chip--live" : ""}`}>
          <span className="aria-wake-chip__dot" aria-hidden="true" />
          {handsFreeActive
            ? "Hands-free — talking with ARIA"
            : recorder.recording || conv.speaking
              ? "ARIA is listening"
              : `Listening for "${settings.wakeWord}"`}
        </div>
      )}

      {/* Composer row */}
      <div className="aria-voice-row">
        <button
          type="button"
          className={`aria-mic-btn${recorder.recording ? " aria-mic-btn--rec" : ""}`}
          onClick={handleMicClick}
          aria-label={recorder.recording ? "Stop recording" : "Start recording"}
          title={
            recorder.supported
              ? recorder.recording
                ? settings.vadEnabled
                  ? "Recording — auto-stops on silence (or click to stop)"
                  : "Click to stop"
                : settings.spacePushToTalk
                  ? "Click or hold space to talk"
                  : "Click to talk"
              : "Voice capture not supported"
          }
          disabled={!recorder.supported}
        >
          <span
            className="aria-mic-btn__halo"
            style={{
              opacity: 0.25 + recorder.level * 0.7,
              transform: `scale(${1 + recorder.level * 0.45})`,
            }}
            aria-hidden="true"
          />
          {recorder.supported ? <Mic size={18} /> : <MicOff size={18} />}
        </button>

        <input
          className="aria-voice-input"
          placeholder={
            recorder.recording ? "Listening…" : "Type to ARIA, or click the mic to talk"
          }
          value={textInput}
          onChange={(e) => setTextInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              handleTextSubmit();
            }
          }}
          spellCheck={false}
          aria-label="Type a message to ARIA"
        />

        <button
          type="button"
          className="aria-icon-btn"
          onClick={handleTextSubmit}
          disabled={!textInput.trim()}
          aria-label="Send message"
          title="Send (Enter)"
        >
          <Send size={14} />
        </button>

        {/* Talkback toggle — quick-access without opening settings */}
        <button
          type="button"
          className={`aria-icon-btn${settings.talkbackEnabled ? " aria-icon-btn--on" : ""}`}
          onClick={() => updateSettings({ talkbackEnabled: !settings.talkbackEnabled })}
          aria-label={settings.talkbackEnabled ? "Mute talkback" : "Enable talkback"}
          title={settings.talkbackEnabled ? "Talkback is ON — click to mute" : "Talkback is OFF — click to enable"}
          aria-pressed={settings.talkbackEnabled}
        >
          {settings.talkbackEnabled ? <Volume2 size={14} /> : <VolumeX size={14} />}
        </button>

        {/* Wake-word toggle — "JARVIS mode" */}
        <button
          type="button"
          className={`aria-icon-btn${settings.wakeWordEnabled ? " aria-icon-btn--on" : ""}${handsFreeActive ? " aria-icon-btn--pulse" : ""}`}
          onClick={() => updateSettings({ wakeWordEnabled: !settings.wakeWordEnabled })}
          disabled={!wake.supported}
          aria-pressed={settings.wakeWordEnabled}
          aria-label="Toggle wake word"
          title={
            !wake.supported
              ? "Wake word needs SpeechRecognition (use Brave/Chrome)"
              : handsFreeActive
                ? "Hands-free conversation active"
                : settings.wakeWordEnabled
                  ? `Listening for "${settings.wakeWord}" — click to disable`
                  : `Wake word off — click to listen for "${settings.wakeWord}"`
          }
        >
          <Ear size={14} />
        </button>

        <button
          type="button"
          className="aria-icon-btn"
          onClick={() => conv.newConversation()}
          aria-label="New conversation"
          title="New conversation"
        >
          <Plus size={14} />
        </button>

        <button
          type="button"
          className="aria-icon-btn"
          onClick={() => setHistoryOpen((o) => !o)}
          aria-label="Show conversation history"
          title="History"
          aria-expanded={historyOpen}
        >
          <HistoryIcon size={14} />
        </button>

        {/* Settings gear */}
        <div ref={settingsRef} className="aria-settings-anchor">
          <button
            type="button"
            className={`aria-icon-btn${settingsOpen ? " aria-icon-btn--on" : ""}`}
            onClick={() => setSettingsOpen((o) => !o)}
            aria-label="Voice settings"
            title="Voice settings"
            aria-expanded={settingsOpen}
          >
            <Settings size={14} />
          </button>

          <AnimatePresence>
            {settingsOpen && (
              <motion.div
                className="aria-settings-popover"
                initial={{ opacity: 0, y: 8, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 8, scale: 0.96 }}
                transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                role="dialog"
                aria-label="ARIA voice settings"
              >
                <SettingsContent
                  settings={settings}
                  update={updateSettings}
                  browserVoices={browserVoices}
                />
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>

      {/* Mic error toast */}
      <AnimatePresence>
        {recorder.error && (
          <motion.div
            className="aria-voice-error"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            role="alert"
          >
            <AlertTriangle size={12} />
            {recorder.error}
          </motion.div>
        )}
      </AnimatePresence>

      {/* History drawer */}
      <AnimatePresence>
        {historyOpen && (
          <motion.aside
            className="aria-history-drawer"
            initial={{ x: 400, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: 400, opacity: 0 }}
            transition={{ type: "spring", stiffness: 320, damping: 32 }}
            aria-label="Conversation history"
          >
            <div className="aria-history-drawer__header">
              <span className="aria-history-drawer__title">Conversations</span>
              <button
                type="button"
                className="aria-icon-btn"
                onClick={() => setHistoryOpen(false)}
                aria-label="Close history"
              >
                <X size={14} />
              </button>
            </div>
            <div className="aria-history-drawer__list">
              {conv.history.length === 0 ? (
                <div className="aria-history-drawer__empty">
                  <Sparkles size={20} />
                  <p>No conversations yet — start by saying hi.</p>
                </div>
              ) : (
                conv.history.map((c) => {
                  const active = conv.currentConversationId === c.id;
                  return (
                    <button
                      key={c.id}
                      type="button"
                      className={`aria-history-row${active ? " aria-history-row--active" : ""}`}
                      onClick={() => {
                        conv.loadConversation(c.id);
                        setHistoryOpen(false);
                      }}
                    >
                      <div className="aria-history-row__title">{c.title || "Untitled"}</div>
                      {c.summary && (
                        <div className="aria-history-row__summary">{c.summary}</div>
                      )}
                      <div className="aria-history-row__meta">
                        {c.updated_at && (
                          <span className="mono">{relativeTime(c.updated_at)}</span>
                        )}
                        {typeof c.message_count === "number" && (
                          <span>{c.message_count} turns</span>
                        )}
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </motion.aside>
        )}
      </AnimatePresence>
    </div>
  );
}

function SettingsContent({
  settings,
  update,
  browserVoices,
}: {
  settings: ReturnType<typeof useAriaSettings>["settings"];
  update: ReturnType<typeof useAriaSettings>["update"];
  browserVoices: SpeechSynthesisVoice[];
}) {
  const wakeWordSupported =
    typeof window !== "undefined" &&
    !!((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition);
  return (
    <div className="aria-settings">
      <div className="aria-settings__title">Voice & speech</div>

      <Toggle
        label="Talkback"
        description="ARIA speaks responses out loud"
        checked={settings.talkbackEnabled}
        onChange={(v) => update({ talkbackEnabled: v })}
      />

      <Toggle
        label="Auto-stop on silence (VAD)"
        description="Automatically stop recording when you pause"
        checked={settings.vadEnabled}
        onChange={(v) => update({ vadEnabled: v })}
      />

      <Toggle
        label="Hold space to talk"
        description="Spacebar push-to-talk when no input is focused"
        checked={settings.spacePushToTalk}
        onChange={(v) => update({ spacePushToTalk: v })}
      />

      <Toggle
        label="Orb ambient sound"
        description="Subtle hum + soft chime on phase changes"
        checked={settings.ambientSound}
        onChange={(v) => update({ ambientSound: v })}
      />

      <Toggle
        label="Wake word (JARVIS mode)"
        description={
          wakeWordSupported
            ? `Always listen for "${settings.wakeWord}" to activate ARIA`
            : "Needs SpeechRecognition — use Brave/Chrome, not the Tauri app"
        }
        checked={settings.wakeWordEnabled && wakeWordSupported}
        onChange={(v) => update({ wakeWordEnabled: v })}
      />

      {settings.wakeWordEnabled && wakeWordSupported && (
        <>
          <div className="aria-settings__section">
            <div className="aria-settings__label">Wake phrase</div>
            <input
              className="aria-settings__select"
              value={settings.wakeWord}
              onChange={(e) => update({ wakeWord: e.target.value.toLowerCase() })}
              spellCheck={false}
              placeholder="aria"
            />
            <div className="aria-settings__hint">
              Recognition runs through the browser (cloud). Say this word to wake ARIA.
            </div>
          </div>
          <Toggle
            label="Hands-free conversation"
            description="After waking, keep listening turn-by-turn until you go quiet"
            checked={settings.handsFree}
            onChange={(v) => update({ handsFree: v })}
          />
        </>
      )}

      <div className="aria-settings__section">
        <div className="aria-settings__label">TTS engine</div>
        <div className="aria-settings__seg">
          {(["auto", "server", "browser"] as const).map((eng) => (
            <button
              key={eng}
              type="button"
              className={`aria-settings__seg-btn${settings.ttsEngine === eng ? " aria-settings__seg-btn--on" : ""}`}
              onClick={() => update({ ttsEngine: eng })}
              disabled={eng === "browser" && !browserTTSAvailable()}
            >
              {eng === "auto" ? "Auto" : eng === "server" ? "Server" : "Browser"}
            </button>
          ))}
        </div>
        <div className="aria-settings__hint">
          {settings.ttsEngine === "auto"
            ? "Tries server first, falls back to the browser."
            : settings.ttsEngine === "server"
              ? "Always uses backend TTS (silent if not configured)."
              : "Always uses the browser's built-in synthesizer."}
        </div>
      </div>

      {browserVoices.length > 0 && (
        <div className="aria-settings__section">
          <div className="aria-settings__label">
            <Activity size={11} /> Browser voice ({browserVoices.length} available)
          </div>
          <div className="aria-settings__voice-row">
            <select
              className="aria-settings__select aria-settings__select--voice"
              value={settings.voiceURI || ""}
              onChange={(e) => update({ voiceURI: e.target.value || null })}
            >
              <option value="">Auto</option>
              {browserVoices.map((v) => (
                <option key={v.voiceURI} value={v.voiceURI}>
                  {v.name} {v.lang ? `· ${v.lang}` : ""}
                  {v.localService ? " · local" : ""}
                </option>
              ))}
            </select>
            <VoicePreviewButton
              voiceURI={settings.voiceURI || null}
              browserVoices={browserVoices}
              rate={settings.rate}
            />
          </div>
        </div>
      )}

      <div className="aria-settings__section">
        <div className="aria-settings__label">
          Speech rate · {settings.rate.toFixed(2)}×
        </div>
        <input
          type="range"
          className="aria-settings__range"
          min={0.6}
          max={1.6}
          step={0.05}
          value={settings.rate}
          onChange={(e) => update({ rate: parseFloat(e.target.value) })}
        />
      </div>

      <div className="aria-settings__section">
        <div className="aria-settings__label">
          Silence window · {(settings.silenceMs / 1000).toFixed(1)}s
        </div>
        <input
          type="range"
          className="aria-settings__range"
          min={500}
          max={3000}
          step={100}
          value={settings.silenceMs}
          onChange={(e) => update({ silenceMs: parseInt(e.target.value, 10) })}
        />
        <div className="aria-settings__hint">
          How long of a pause counts as "done speaking".
        </div>
      </div>
    </div>
  );
}

const PREVIEW_SAMPLES = [
  "Hello, I'm ARIA. This is how I sound.",
  "Hey! This is a preview of my voice.",
  "Hi there, this is what I sound like.",
];

function VoicePreviewButton({
  voiceURI,
  browserVoices,
  rate,
}: {
  voiceURI: string | null;
  browserVoices: SpeechSynthesisVoice[];
  rate: number;
}) {
  const [playing, setPlaying] = useState(false);
  const utterRef = useRef<SpeechSynthesisUtterance | null>(null);

  const handlePreview = () => {
    // If already playing, stop
    if (playing) {
      try { window.speechSynthesis.cancel(); } catch {}
      utterRef.current = null;
      setPlaying(false);
      return;
    }

    const sample = PREVIEW_SAMPLES[Math.floor(Math.random() * PREVIEW_SAMPLES.length)];

    // The VoicePreviewButton is positioned next to the "Browser voice" dropdown.
    // It should ALWAYS preview the selected browser voice via speechSynthesis,
    // even if the active system ttsEngine is set to "server".


    // Browser or auto engine — use speechSynthesis
    if (!browserTTSAvailable()) return;

    try { window.speechSynthesis.cancel(); } catch {}

    const u = new SpeechSynthesisUtterance(sample);
    u.rate = rate;

    // Pick the selected voice
    if (voiceURI) {
      const v = browserVoices.find((v) => v.voiceURI === voiceURI);
      if (v) {
        u.voice = v;
        if (v.lang) u.lang = v.lang;
      }
    } else {
      const def = pickDefaultVoice(browserVoices);
      if (def) {
        u.voice = def;
        if (def.lang) u.lang = def.lang;
      }
    }

    u.onend = () => { setPlaying(false); utterRef.current = null; };
    u.onerror = () => { setPlaying(false); utterRef.current = null; };

    utterRef.current = u;
    setPlaying(true);
    window.speechSynthesis.speak(u);
  };

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      try { window.speechSynthesis.cancel(); } catch {}
    };
  }, []);

  return (
    <button
      type="button"
      className={`aria-voice-preview-btn${playing ? " aria-voice-preview-btn--playing" : ""}`}
      onClick={handlePreview}
      aria-label={playing ? "Stop preview" : "Preview voice"}
      title={playing ? "Stop" : "Listen to this voice"}
    >
      {playing ? <Square size={12} /> : <Play size={12} />}
      <span className="aria-voice-preview-btn__label">
        {playing ? "Stop" : "Listen"}
      </span>
    </button>
  );
}

function Toggle({
  label,
  description,
  checked,
  onChange,
}: {
  label: string;
  description?: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <button
      type="button"
      className="aria-settings__toggle"
      onClick={() => onChange(!checked)}
      aria-pressed={checked}
    >
      <div className="aria-settings__toggle-text">
        <div className="aria-settings__toggle-label">{label}</div>
        {description && <div className="aria-settings__toggle-desc">{description}</div>}
      </div>
      <span className={`aria-settings__switch${checked ? " aria-settings__switch--on" : ""}`} aria-hidden="true">
        <span className="aria-settings__switch-knob" />
      </span>
    </button>
  );
}

function TurnBubble({ turn }: { turn: AriaTurn }) {
  return (
    <div
      className={`aria-turn aria-turn--${turn.role}${turn.streaming ? " aria-turn--streaming" : ""}${turn.error ? " aria-turn--error" : ""}`}
    >
      <span className="aria-turn__role mono">{turn.role}</span>
      <span className="aria-turn__text selectable">
        {turn.text || (turn.streaming ? "…" : "")}
        {turn.streaming && <span className="aria-turn__cursor" />}
      </span>
    </div>
  );
}

function relativeTime(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime();
  if (ms < 60_000) return "just now";
  const mins = Math.floor(ms / 60_000);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  return new Date(iso).toLocaleDateString();
}
