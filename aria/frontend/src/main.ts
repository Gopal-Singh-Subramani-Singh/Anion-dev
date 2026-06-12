// ARIA frontend entry — orchestrates orb, voice, websocket, transcript, and settings.

import { AriaOrb, type OrbState } from "./orb";
import { AriaAmbientListener, AriaBargeInListener, AriaVoice } from "./voice";
import { AriaWebSocket, type AriaServerMessage } from "./ws";
import { SettingsPanel } from "./settings";

type UIState = "idle" | "listening" | "thinking" | "speaking" | "error";

const conversationId = "default";

const orbCanvas = document.getElementById("aria-orb") as HTMLCanvasElement;
const statusEl = document.getElementById("aria-status-text") as HTMLElement;
const subStatusEl = document.getElementById("aria-substatus") as HTMLElement;
const micBtn = document.getElementById("aria-mic") as HTMLButtonElement;
const micLabel = micBtn.querySelector(".mic-label") as HTMLElement;
const ambientBtn = document.getElementById("aria-ambient") as HTMLButtonElement | null;
const ambientLabel = ambientBtn?.querySelector(".ambient-label") as HTMLElement | null;
const textForm = document.getElementById("aria-text-form") as HTMLFormElement;
const textInput = document.getElementById("aria-text-input") as HTMLInputElement;
const transcriptEl = document.getElementById("aria-transcript") as HTMLOListElement;
const clearBtn = document.getElementById("aria-clear-transcript") as HTMLButtonElement;
const refreshSettingsBtn = document.getElementById(
  "aria-refresh-settings",
) as HTMLButtonElement;

if (!orbCanvas) throw new Error("orb canvas missing");

const orb = new AriaOrb(orbCanvas);
orb.start();

const settingsPanel = new SettingsPanel();
const settingsReady = settingsPanel.fetch();
refreshSettingsBtn.addEventListener("click", () => {
  void settingsPanel.fetch();
});

let uiState: UIState = "idle";
let ambientEnabled = false;

const DEFAULT_WAKE_WORDS = ["aria", "hey aria", "ok aria", "hi aria"];

function currentWakeWords(): string[] {
  const settings = settingsPanel.current();
  const words = settings?.wake?.words ?? [];
  return words.length > 0 ? words : DEFAULT_WAKE_WORDS;
}

function setState(next: UIState, status?: string, sub?: string): void {
  uiState = next;
  orb.setOrbState(next as OrbState);
  if (status) statusEl.textContent = status;
  if (sub !== undefined) subStatusEl.textContent = sub;

  if (next === "listening") {
    micBtn.setAttribute("aria-pressed", "true");
    micLabel.textContent = "Listening";
  } else {
    micBtn.setAttribute("aria-pressed", "false");
    micLabel.textContent = "Listen";
  }

  // Re-arm/disarm ambient detection so we don't fire on ARIA's own speech
  // or on the user's mid-thought interim text.
  if (ambient.isActive()) {
    if (next === "speaking" || next === "listening" || next === "thinking") {
      ambient.disarm();
    } else {
      ambient.arm();
    }
  }
}

function idleStatusText(): string {
  return ambientEnabled
    ? `Standing by — say “${currentWakeWords()[0]}”.`
    : "Idle. Click the microphone to start.";
}

function setIdle(sub = ""): void {
  setState("idle", idleStatusText(), sub);
}

setIdle("");

// ── voice ─────────────────────────────────────────────────────────────────

const voice = new AriaVoice((ev) => {
  switch (ev.type) {
    case "listening":
      setState(
        "listening",
        "Listening…",
        "Speak now. ARIA will send your text when you pause.",
      );
      break;
    case "interim":
      subStatusEl.textContent = `“${ev.text}”`;
      break;
    case "final":
      addTranscript("user", ev.text);
      sendUserText(ev.text);
      setState("thinking", "Thinking…", "Consulting Gemma 4 31B…");
      break;
    case "ended":
      if (uiState === "listening") {
        setIdle("");
      }
      break;
    case "audio_level":
      orb.setAudioLevel(ev.level);
      break;
    case "speaking_started":
      setState("speaking", "Speaking…", "");
      // If ambient is on, run barge-in too so the user can interrupt by
      // simply talking. Mic permission is already granted at this point.
      if (ambientEnabled && bargeIn.supported) {
        bargeIn.start();
      }
      break;
    case "speaking_ended":
      orb.setAudioLevel(0);
      bargeIn.stop("speaking ended");
      setIdle("");
      break;
    case "error":
      setState("error", "Microphone error.", ev.message);
      window.setTimeout(() => {
        if (uiState === "error") setIdle("");
      }, 1500);
      break;
  }
});

settingsPanel.setMicSupport(voice.supportsSpeechRecognition);

// ── ambient listener (wake word) ──────────────────────────────────────────

const ambient = new AriaAmbientListener((ev) => {
  switch (ev.type) {
    case "ambient_started":
      addTranscript("action", "[ambient] always-on listening enabled");
      break;
    case "ambient_ended":
      addTranscript(
        "action",
        `[ambient] always-on listening stopped${ev.reason ? ` (${ev.reason})` : ""}`,
      );
      break;
    case "ambient_error":
      addTranscript("action", `[ambient] ${ev.message}`);
      break;
    case "wake_detected":
      handleWake(ev.wake_word, ev.post_wake);
      break;
  }
});

function handleWake(wakeWord: string, postWake: string): void {
  // Visual ack on the orb while we decide what to do.
  setState("listening", `Heard “${wakeWord}”`, postWake ? `“${postWake}”` : "");

  if (postWake.length >= 4) {
    // The wake utterance contained the actual command — send it directly.
    addTranscript("user", postWake);
    sendUserText(postWake);
    setState("thinking", "Thinking…", "Consulting Gemma 4 31B…");
    return;
  }
  // Wake word only. Hand off to the active listener so we capture the
  // follow-up cleanly.
  if (!voice.supportsSpeechRecognition) {
    setIdle("Wake heard — please type your request.");
    textInput.focus();
    return;
  }
  if (voice.isSpeaking()) voice.cancelSpeech();
  voice.startListening();
}

function setAmbientEnabled(enabled: boolean): void {
  if (!ambientBtn) return;
  if (enabled === ambientEnabled) return;
  if (enabled) {
    if (!ambient.supported) {
      addTranscript(
        "action",
        "[ambient] SpeechRecognition unavailable in this browser",
      );
      ambientBtn.setAttribute("aria-pressed", "false");
      if (ambientLabel) ambientLabel.textContent = "Always-on";
      return;
    }
    const ok = ambient.start(currentWakeWords());
    if (!ok) {
      ambientBtn.setAttribute("aria-pressed", "false");
      if (ambientLabel) ambientLabel.textContent = "Always-on";
      return;
    }
    ambientEnabled = true;
    ambientBtn.setAttribute("aria-pressed", "true");
    if (ambientLabel) ambientLabel.textContent = "Listening";
    if (uiState === "idle") setIdle("");
  } else {
    ambient.stop("user toggle");
    ambientEnabled = false;
    ambientBtn.setAttribute("aria-pressed", "false");
    if (ambientLabel) ambientLabel.textContent = "Always-on";
    if (uiState === "idle") setIdle("");
  }
}

if (ambientBtn) {
  ambientBtn.addEventListener("click", () => {
    setAmbientEnabled(!ambientEnabled);
  });

  // Once settings load, enable the toggle and honor ambient_listen_default.
  void settingsReady.then((settings) => {
    if (!ambient.supported) {
      ambientBtn.disabled = true;
      ambientBtn.title = "Wake-word listening requires a Chromium-based browser";
      return;
    }
    ambientBtn.disabled = false;
    if (settings?.wake?.ambient_listen_default) {
      setAmbientEnabled(true);
    }
  });
}

micBtn.addEventListener("click", () => {
  if (voice.isListening()) {
    voice.stopListening();
    setIdle("");
    return;
  }
  if (voice.isSpeaking()) {
    voice.cancelSpeech();
  }
  if (!voice.supportsSpeechRecognition) {
    setState(
      "error",
      "SpeechRecognition unavailable",
      "Use the text box below to talk to ARIA.",
    );
    textInput.focus();
    window.setTimeout(() => {
      if (uiState === "error") setIdle("");
    }, 1800);
    return;
  }
  voice.startListening();
});

// ── ws ────────────────────────────────────────────────────────────────────

const ws = new AriaWebSocket({
  onStatus: (status) => {
    settingsPanel.setConnection(status);
    if (status === "connecting") {
      subStatusEl.textContent = "Reconnecting to backend…";
    } else if (status === "open") {
      subStatusEl.textContent = "Connected.";
      // Clear any error state when reconnected.
      if (uiState === "error") {
        setIdle("");
      }
    } else if (status === "closed") {
      subStatusEl.textContent = "Disconnected. Retrying…";
    }
  },
  onError: () => {
    setState("error", "Connection error.", "Retrying…");
  },
  onMessage: handleServer,
});
ws.connect();

function sendUserText(text: string): void {
  const ok = ws.sendUserText(text, conversationId);
  if (!ok) {
    setState("error", "Backend disconnected.", "Reconnecting…");
  }
}

textForm.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const text = textInput.value.trim();
  if (!text) return;
  textInput.value = "";
  if (voice.isSpeaking()) voice.cancelSpeech();
  if (voice.isListening()) voice.stopListening();
  addTranscript("user", text);
  sendUserText(text);
  setState("thinking", "Thinking…", "Consulting Gemma 4 31B…");
});

function handleServer(msg: AriaServerMessage): void {
  switch (msg.type) {
    case "ready":
      subStatusEl.textContent = `${msg.app} backend ready.`;
      break;
    case "state":
      if (msg.state === "thinking") {
        setState("thinking", "Thinking…", "Consulting Gemma 4 31B…");
      } else if (msg.state === "speaking") {
        setState("speaking", "Speaking…", "");
      } else if (msg.state === "idle") {
        if (uiState !== "listening") setIdle("");
      } else if (msg.state === "listening") {
        setState("listening", "Listening…", "");
      } else if (msg.state === "error") {
        setState("error", "Backend error.", "");
      }
      break;
    case "aria_text":
      addTranscript("aria", msg.text, msg.is_confirmation ? "confirmation" : undefined);
      if (msg.tts) voice.speak(msg.tts);
      break;
    case "aria_text_delta":
      voice.speakChunk(msg.text);
      streamingTranscriptAppend(msg.text);
      break;
    case "aria_text_done":
      voice.speakStreamDone();
      streamingTranscriptFinalize(msg.text);
      break;
    case "proactive":
      addTranscript("action", `[proactive] ${msg.message}`);
      if (msg.suggestion) {
        // Speak the suggestion the same way we speak normal replies.
        voice.speakChunk(msg.message);
        voice.speakStreamDone();
      }
      break;
    case "vision_capture_request":
      void handleVisionCaptureRequest(msg.id, msg.prompt);
      break;
    case "action_started":
      addTranscript(
        "action",
        `→ ${msg.action}${msg.args.length ? " " + msg.args.join(" | ") : ""}`,
      );
      break;
    case "action_pending":
      addTranscript(
        "action",
        `pending confirmation: ${msg.action} — ${msg.prompt}`,
      );
      break;
    case "action_finished":
      addTranscript(
        "action",
        `${msg.ok ? "✓" : "✗"} ${msg.action}: ${msg.result}`,
      );
      break;
    case "work_started":
      addTranscript("action", `[work] started ${msg.task.label} (${msg.task.id})`);
      break;
    case "work_log":
      addTranscript("action", `[work ${msg.task_id}] ${msg.line}`);
      break;
    case "work_finished":
      addTranscript(
        "action",
        `[work] ${msg.task.status} ${msg.task.label} (${msg.task.id})`,
      );
      break;
    case "error":
      setState("error", "Error", msg.message);
      window.setTimeout(() => {
        if (uiState === "error") setIdle("");
      }, 2000);
      break;
    default:
      // ignore unknown
      break;
  }
}

// ── transcript ────────────────────────────────────────────────────────────

/**
 * Capture a single frame of the user's screen via getDisplayMedia. Returns
 * { b64, mime } or null if the user denies / the API is unavailable.
 *
 * The captured image lives only in this function's scope and the message
 * sent to the backend; nothing is written to local storage.
 */
async function captureScreenshotBase64(): Promise<{ b64: string; mime: string } | null> {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    return null;
  }
  let stream: MediaStream | null = null;
  let video: HTMLVideoElement | null = null;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: 1 },
      audio: false,
    });
    video = document.createElement("video");
    video.srcObject = stream;
    video.muted = true;
    await video.play();
    if (video.readyState < 2) {
      await new Promise<void>((resolve) => {
        video!.onloadedmetadata = () => resolve();
      });
    }
    // Allow a frame to render so we don't capture a black image.
    await new Promise<void>((r) => window.requestAnimationFrame(() => r()));

    const w = video.videoWidth || 1280;
    const h = video.videoHeight || 720;
    // Cap dimensions so vision payloads stay reasonable.
    const maxDim = 1600;
    const scale = Math.min(1, maxDim / Math.max(w, h));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL("image/png");
    const b64 = dataUrl.slice(dataUrl.indexOf(",") + 1);
    return { b64, mime: "image/png" };
  } catch (err) {
    console.warn("[aria] screen capture failed", err);
    return null;
  } finally {
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
    }
    if (video) {
      video.srcObject = null;
    }
  }
}

async function handleVisionCaptureRequest(id: string, prompt: string): Promise<void> {
  addTranscript("action", `[vision] capturing screen for: ${prompt || "(no prompt)"}`);
  const shot = await captureScreenshotBase64();
  if (!shot) {
    ws.send({
      type: "vision_capture_failed",
      id,
      reason: "user_denied_or_unavailable",
    });
    addTranscript("action", "[vision] capture failed (denied or unsupported)");
    return;
  }
  ws.send({
    type: "vision_image",
    id,
    image_b64: shot.b64,
    mime_type: shot.mime,
  });
}

function addTranscript(role: "user" | "aria" | "action", text: string, hint?: string): void {
  const li = document.createElement("li");
  li.classList.add(`role-${role}`);
  const who = document.createElement("span");
  who.className = "who";
  if (role === "user") who.textContent = "You";
  else if (role === "aria") who.textContent = hint === "confirmation" ? "ARIA · confirm" : "ARIA";
  else who.textContent = "Action";
  const body = document.createElement("p");
  body.textContent = text;
  body.style.margin = "0";
  li.append(who, body);
  transcriptEl.appendChild(li);
  transcriptEl.scrollTo({ top: transcriptEl.scrollHeight, behavior: "smooth" });
}

// ── streaming transcript ─────────────────────────────────────────────────
//
// Streamed replies arrive as several aria_text_delta messages followed by an
// aria_text_done. The transcript should accumulate them into a single
// "ARIA" entry, replaced once aria_text_done arrives with the canonical
// (action-stripped) text.

let streamingLi: HTMLLIElement | null = null;
let streamingBody: HTMLParagraphElement | null = null;
let streamingBuffer = "";

function streamingTranscriptAppend(text: string): void {
  if (!text) return;
  if (!streamingLi) {
    streamingLi = document.createElement("li");
    streamingLi.classList.add("role-aria", "streaming");
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = "ARIA";
    streamingBody = document.createElement("p");
    streamingBody.style.margin = "0";
    streamingLi.append(who, streamingBody);
    transcriptEl.appendChild(streamingLi);
    streamingBuffer = "";
  }
  streamingBuffer += (streamingBuffer ? " " : "") + text.trim();
  if (streamingBody) streamingBody.textContent = streamingBuffer;
  transcriptEl.scrollTo({ top: transcriptEl.scrollHeight, behavior: "smooth" });
}

function streamingTranscriptFinalize(text: string): void {
  if (streamingBody && text) {
    streamingBody.textContent = text;
  }
  if (streamingLi) {
    streamingLi.classList.remove("streaming");
  }
  streamingLi = null;
  streamingBody = null;
  streamingBuffer = "";
}

// ── barge-in (interrupt ARIA's speech) ───────────────────────────────────

const bargeIn = new AriaBargeInListener((ev) => {
  switch (ev.type) {
    case "barge_in_detected": {
      voice.cancelSpeech();
      streamingTranscriptFinalize(streamingBuffer || "");
      addTranscript("action", "[barge-in] cancelled speech, listening");
      addTranscript("user", ev.transcript);
      sendUserText(ev.transcript);
      setState("thinking", "Thinking…", "Consulting Gemma 4 31B…");
      bargeIn.stop("fired");
      break;
    }
    case "barge_in_error":
      // Non-fatal; just log to console.
      console.warn("[aria] barge-in:", ev.message);
      break;
    default:
      break;
  }
});

clearBtn.addEventListener("click", () => {
  transcriptEl.replaceChildren();
});

// ── developer convenience ─────────────────────────────────────────────────

window.addEventListener("beforeunload", () => {
  ws.close();
  voice.cancelSpeech();
  ambient.stop("page unload");
  orb.stop();
});
