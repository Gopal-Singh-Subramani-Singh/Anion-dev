import React, { useState, useEffect, useRef, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Mic, MicOff, Send, StopCircle, Sparkles, Shield, Cloud, CloudOff,
  Zap, ArrowRight, RotateCcw, Activity, Volume2, VolumeX,
  MessageSquare, Plus, Clock, ChevronLeft, ChevronRight,
  Paperclip, X
} from "lucide-react";
import {
  sendCompanionChat, streamCompanionChat, interruptCompanion,
  getCompanionState, getCloudHealth, getAvatarState,
  getConversationHistory, loadConversation, newConversation,
  transcribeAudio, getPinnedFiles, pinFile, unpinFile, getDeepContext,
  sendAssistantRequest,
} from "../lib/api";
import type { ConversationSummary } from "../lib/api";
import { MiniGamesPanel } from "../components/MiniGamesPanel";
import { useThreads } from "../hooks/useThreads";
import { useGoals } from "../hooks/useGoals";
import { useContinuity } from "../hooks/useContinuity";
import type { CompanionMessage, CompanionSuggestion } from "../lib/types";

// ─── Voice Waveform ───
function VoiceWaveform({ active }: { active: boolean }) {
  if (!active) return null;
  return (
    <div className="companion-waveform">
      {Array.from({ length: 7 }).map((_, i) => (
        <div
          key={i}
          className="companion-waveform-bar"
          style={{ animationDelay: `${i * 0.08}s` }}
        />
      ))}
    </div>
  );
}

// ─── Thinking Dots ───
function ThinkingIndicator() {
  return (
    <div className="companion-thinking">
      <div className="companion-thinking-dots">
        <div className="companion-thinking-dot" />
        <div className="companion-thinking-dot" />
        <div className="companion-thinking-dot" />
      </div>
      <span className="companion-thinking-text">thinking…</span>
    </div>
  );
}

// ─── Message Component ───
function MessageBubble({ msg, isStreaming }: {
  msg: CompanionMessage;
  isStreaming?: boolean;
}) {
  const isUser = msg.role === "user";
  return (
    <div style={{ display: "flex", flexDirection: "column", width: "100%", alignItems: isUser ? "flex-end" : "flex-start" }}>
      {/* Attached Files ABOVE User Message Bubble */}
      {isUser && msg.pinned_files && msg.pinned_files.length > 0 && (
        <div style={{
          display: "flex",
          alignItems: "center",
          gap: 6,
          marginBottom: 4,
          marginRight: 8,
          flexWrap: "wrap",
        }}>
          <span style={{ fontSize: 9, opacity: 0.5, textTransform: "uppercase", letterSpacing: 0.5, fontWeight: 600 }}>Attached:</span>
          {msg.pinned_files.map((path) => {
            const name = path.split("/").pop() || path;
            const ext = name.split(".").pop()?.toLowerCase();
            
            let bg = "rgba(255,255,255,0.05)";
            let border = "1px solid rgba(255,255,255,0.1)";
            let color = "rgba(255,255,255,0.85)";
            let iconElement = <Paperclip size={10} />;
            
            if (ext === "py") {
              bg = "rgba(56, 189, 248, 0.1)";
              border = "1px solid rgba(56, 189, 248, 0.3)";
              color = "#38bdf8";
              iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>PY</span>;
            } else if (ext === "md") {
              bg = "rgba(251, 113, 133, 0.1)";
              border = "1px solid rgba(251, 113, 133, 0.3)";
              color = "#fb7185";
              iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>MD</span>;
            } else if (ext === "json") {
              bg = "rgba(251, 191, 36, 0.1)";
              border = "1px solid rgba(251, 191, 36, 0.3)";
              color = "#fbbf24";
              iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>JSON</span>;
            } else if (["js", "jsx", "ts", "tsx"].includes(ext || "")) {
              bg = "rgba(52, 211, 153, 0.1)";
              border = "1px solid rgba(52, 211, 153, 0.3)";
              color = "#34d399";
              iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>TS</span>;
            } else if (["sh", "bash"].includes(ext || "")) {
              bg = "rgba(167, 139, 250, 0.1)";
              border = "1px solid rgba(167, 139, 250, 0.3)";
              color = "#a78bfa";
              iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>SH</span>;
            }
            
            return (
              <div key={path} style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 5,
                background: bg,
                border: border,
                borderRadius: 8,
                padding: "2px 8px",
                fontSize: 10,
                color: color,
                fontFamily: "Inter, sans-serif",
                boxShadow: "0 2px 4px rgba(0,0,0,0.1)",
              }} title={path}>
                {iconElement}
                <span style={{ fontWeight: 500 }}>{name}</span>
              </div>
            );
          })}
        </div>
      )}

      <motion.div
        className={`companion-message companion-message--${msg.role}`}
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
        style={{ width: "100%" }}
      >
        <div className="companion-message__bubble">
          {msg.content}
          {isStreaming && <span className="companion-cursor" />}
        </div>
        {!isUser && msg.provider && (
          <div className="companion-message__meta">
            <span className="companion-message__route-badge">
              {msg.provider === "ollama_cloud" ? (
                <><Cloud size={8} /> cloud</>
              ) : (
                <><Shield size={8} /> local</>
              )}
            </span>
            {msg.model_used && (
              <span style={{ opacity: 0.5 }}>{msg.model_used}</span>
            )}
          </div>
        )}
      </motion.div>
    </div>
  );
}

// ─── History Sidebar ───
function HistorySidebar({ 
  conversations, currentId, onSelect, onNew, open, onToggle
}: {
  conversations: ConversationSummary[];
  currentId: string;
  onSelect: (id: string) => void;
  onNew: () => void;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <>
      {/* Toggle button */}
      <button
        className="companion-history-toggle"
        onClick={onToggle}
        title={open ? "Hide history" : "Show history"}
      >
        {open ? <ChevronLeft size={14} /> : <MessageSquare size={14} />}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            className="companion-history-sidebar"
            initial={{ width: 0, opacity: 0 }}
            animate={{ width: 260, opacity: 1 }}
            exit={{ width: 0, opacity: 0 }}
            transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="companion-history-header" style={{ paddingLeft: 45 }}>
              <span style={{ fontSize: 11, fontWeight: 600, color: "rgba(255,255,255,0.5)", textTransform: "uppercase", letterSpacing: 1 }}>
                History
              </span>
              <button className="companion-history-new-btn" onClick={onNew} title="New conversation">
                <Plus size={14} />
              </button>
            </div>

            <div className="companion-history-list">
              {conversations.length === 0 ? (
                <div style={{ padding: 20, textAlign: "center", color: "rgba(255,255,255,0.2)", fontSize: 12 }}>
                  No conversations yet
                </div>
              ) : (
                conversations.map((c) => (
                  <button
                    key={c.id}
                    className={`companion-history-item ${c.id === currentId ? "companion-history-item--active" : ""}`}
                    onClick={() => onSelect(c.id)}
                  >
                    <div className="companion-history-item__title">{c.title}</div>
                    <div className="companion-history-item__meta">
                      <Clock size={9} />
                      <span>{c.message_count} msgs</span>
                      {c.preview && <span>· {c.preview.slice(0, 30)}…</span>}
                    </div>
                  </button>
                ))
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </>
  );
}


// ═══════════════════════════════════════════════════════
// FocusPage — Main Component
// ═══════════════════════════════════════════════════════
export function FocusPage() {
  const [messages, setMessages] = useState<CompanionMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [suggestions, setSuggestions] = useState<CompanionSuggestion[]>([]);
  
  // App context for suggestions
  const { threads, activeThread } = useThreads();
  const { goals } = useGoals();
  const { entries: continuity } = useContinuity();
  const [health, setHealth] = useState("unknown");
  
  // Voice dictation & TTS
  const [voiceActive, setVoiceActive] = useState(false);
  const [cloudHealth, setCloudHealth] = useState<any>(null);
  const [showWelcome, setShowWelcome] = useState(true);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [showGames, setShowGames] = useState(false);
  const [avatarState, setAvatarState] = useState<any>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [currentConvId, setCurrentConvId] = useState("");
  const [pinnedFiles, setPinnedFiles] = useState<string[]>([]);
  const [deepCtx, setDeepCtx] = useState<any>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // MediaRecorder refs for STT
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<BlobPart[]>([]);

  // Helper to speak text
  const speakText = (text: string) => {
    if (!window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    
    // Clean text (remove action brackets like [Opened])
    const cleanText = text.replace(/\[.*?\]/g, '').trim();
    if (!cleanText) return;

    const utterance = new SpeechSynthesisUtterance(cleanText);
    utterance.rate = 1.05;
    utterance.pitch = 1.0;
    
    // Try to find a good female English voice (like Siri)
    const voices = window.speechSynthesis.getVoices();
    const preferredVoice = voices.find(v => 
      (v.name.includes('Google') || v.name.includes('Samantha') || v.name.includes('Karen') || v.name.includes('Victoria')) 
      && v.lang.startsWith('en')
    );
    if (preferredVoice) utterance.voice = preferredVoice;

    window.speechSynthesis.speak(utterance);
  };

  const stopRecording = async () => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
      mediaRecorderRef.current.stream.getTracks().forEach(t => t.stop());
    }
    // Also explicitly mark voice inactive so the checkAudio loop aborts early
    setVoiceActive(false);
  };

  const toggleVoice = async () => {
    if (voiceActive) {
      // User clicked stop manually
      await stopRecording();
      return;
    }
    
    window.speechSynthesis?.cancel(); // Stop any current TTS
    setInput("Listening..."); 
    
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mediaRecorder = new MediaRecorder(stream, { mimeType: 'audio/webm' });
      mediaRecorderRef.current = mediaRecorder;
      audioChunksRef.current = [];

      mediaRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          audioChunksRef.current.push(event.data);
        }
      };

      mediaRecorder.onstop = async () => {
        setInput("Processing...");
        const audioBlob = new Blob(audioChunksRef.current, { type: 'audio/webm' });
        audioChunksRef.current = [];
        
        try {
          const text = await transcribeAudio(audioBlob);
          if (text) {
             setInput(text);
             handleSend(text);
          } else {
             setInput("");
          }
        } catch (e) {
          console.error(e);
          setInput("");
        }
      };

      // --- Smart Silence Detection using Web Audio API ---
      const audioContext = new AudioContext();
      const analyser = audioContext.createAnalyser();
      const microphone = audioContext.createMediaStreamSource(stream);
      microphone.connect(analyser);
      
      analyser.fftSize = 512;
      const bufferLength = analyser.frequencyBinCount;
      const dataArray = new Uint8Array(bufferLength);
      
      let silenceStart = Date.now();
      let hasSpoken = false;
      const SILENCE_THRESHOLD = 15; // out of 255
      const SILENCE_DURATION_MS = 1500;
      
      const checkAudio = () => {
        if (mediaRecorder.state === "inactive") {
          audioContext.close();
          return;
        }
        
        analyser.getByteFrequencyData(dataArray);
        
        // Calculate peak volume instead of average
        let peakVolume = 0;
        for (let i = 0; i < bufferLength; i++) {
          if (dataArray[i] > peakVolume) peakVolume = dataArray[i];
        }
        
        // Background noise is usually < 10. Speech easily hits 50-200.
        if (peakVolume > 30) {
          hasSpoken = true;
          silenceStart = Date.now(); // Reset silence timer while speaking
        } else if (hasSpoken) {
          // If they spoke before, and are now silent
          if (Date.now() - silenceStart > SILENCE_DURATION_MS) {
            console.log("Silence detected, auto-stopping.");
            stopRecording();
            audioContext.close();
            return;
          }
        } else {
          // If they never spoke, timeout after 10 seconds anyway
          if (Date.now() - silenceStart > 10000) {
            console.log("Timeout waiting for speech.");
            stopRecording();
            audioContext.close();
            return;
          }
        }
        
        requestAnimationFrame(checkAudio);
      };
      
      checkAudio();
      
      // Hook the cleanup into the MediaRecorder's stop so manual clicks also clean it up
      const oldOnStop = mediaRecorder.onstop;
      mediaRecorder.onstop = async (ev) => {
        try { microphone.disconnect(); } catch {}
        try { analyser.disconnect(); } catch {}
        if (audioContext.state !== "closed") {
            try { audioContext.close(); } catch {}
        }
        if (oldOnStop) await oldOnStop.call(mediaRecorder, ev as any);
      };
      // ----------------------------------------------------

      mediaRecorder.start(250); // request data chunks every 250ms
      setVoiceActive(true);
    } catch (e) {
      console.error("Failed to start MediaRecorder", e);
      alert("Could not access microphone.");
      setVoiceActive(false);
      setInput("");
    }
  };

  const activeGoal = goals.find(g => g.status === "active") || null;

  // Scroll to bottom on new messages
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTo({
        top: scrollRef.current.scrollHeight,
        behavior: "smooth",
      });
    }
  }, [messages, streamingText]);

  // Load existing conversation and history on mount
  useEffect(() => {
    getCloudHealth().then(setCloudHealth);
    getPinnedFiles().then(setPinnedFiles);
    getDeepContext().then(setDeepCtx);
    loadHistory();
    // Load current conversation's messages from backend
    getCompanionState().then((state: any) => {
      if (state?.conversation?.length > 0) {
        setMessages(state.conversation);
        setShowWelcome(false);
      }
    });
    
    // Poll avatar state rapidly for animations
    const interval = setInterval(async () => {
      const state = await getAvatarState();
      if (state) setAvatarState(state);
    }, 200);

    setTimeout(() => inputRef.current?.focus(), 300);
    return () => clearInterval(interval);
  }, []);

  const loadHistory = async () => {
    const data = await getConversationHistory();
    if (data) {
      setConversations(data.conversations || []);
      setCurrentConvId(data.current_id || "");
    }
  };

  const handleSelectConversation = async (id: string) => {
    const data = await loadConversation(id);
    if (data) {
      setMessages(data.messages || []);
      setCurrentConvId(data.id);
      setShowWelcome(data.messages.length === 0);
    }
    loadHistory();
  };

  const handleNewConversation = async () => {
    const data = await newConversation();
    if (data) {
      setMessages([]);
      setCurrentConvId(data.id);
      setShowWelcome(true);
    }
    loadHistory();
  };

  const handlePin = () => {
    fileInputRef.current?.click();
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      // In desktop environments (Electron/Tauri), file.path contains the absolute path.
      const path = (file as any).path || file.name;
      const updated = await pinFile(path);
      setPinnedFiles(updated);
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  const handleUnpin = async (path: string) => {
    const updated = await unpinFile(path);
    setPinnedFiles(updated);
  };

  // Build suggestions
  useEffect(() => {
    const s: CompanionSuggestion[] = [];
    if (activeThread) {
      s.push({
        label: `Continue ${activeThread.name}`,
        action: `Continue working on ${activeThread.name}`,
        source: "thread",
        icon: "→",
      });
    }
    if (activeGoal?.blockers?.length) {
      s.push({
        label: "Address blocker",
        action: `Help me resolve: ${activeGoal.blockers[0]}`,
        source: "goal",
        icon: "⚡",
      });
    }
    if (continuity.length > 0 && continuity[0].summary) {
      s.push({
        label: "Resume previous",
        action: continuity[0].summary,
        source: "continuity",
        icon: "↩",
      });
    }
    if (s.length < 3) {
      s.push({
        label: "What should I do next?",
        action: "What should I work on next?",
        source: "reasoning",
        icon: "✦",
      });
    }
    setSuggestions(s.slice(0, 3));
  }, [activeThread, activeGoal, continuity]);

  const handleSend = useCallback(async (text?: string) => {
    const msg = text || input;
    if (!msg.trim() || loading || streaming) return;

    setShowWelcome(false);
    setInput("");

    // Add user message
    const userMsg: CompanionMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: msg,
      pinned_files: [...pinnedFiles],
    };
    setMessages(prev => [...prev, userMsg]);
    setPinnedFiles([]); // Clear local pinned files for next message

    // Start streaming
    setStreaming(true);
    setStreamingText("");
    setLoading(true);

    let accumulated = "";

    abortRef.current = streamCompanionChat(
      msg,
      (chunk) => {
        accumulated += chunk;
        setStreamingText(accumulated);
      },
      () => {
        // Done
        if (accumulated) {
          const asstMsg: CompanionMessage = {
            id: `a-${Date.now()}`,
            role: "assistant",
            content: accumulated,
            provider: cloudHealth?.cloud_enabled ? "ollama_cloud" : "local_ollama",
            model_used: cloudHealth?.cloud_enabled ? "gemma4:31b-cloud" : "llama3.2:3b",
          };
          setMessages(prev => [...prev, asstMsg]);
          speakText(accumulated);
        }
        setStreamingText("");
        setStreaming(false);
        setLoading(false);
        abortRef.current = null;
        // Refresh history after each message
        loadHistory();
      },
      (err) => {
        // Error — fallback to non-streaming
        console.debug("[companion] stream error, falling back:", err);
        sendCompanionChat(msg).then(data => {
          if (data.response) {
            const asstMsg: CompanionMessage = {
              id: `a-${Date.now()}`,
              role: "assistant",
              content: data.response,
              provider: data.route?.provider,
              model_used: data.route?.model,
            };
            setMessages(prev => [...prev, asstMsg]);
            speakText(data.response);
            if (data.suggestions) setSuggestions(data.suggestions);
            if (data.route?.action === "show_games" || (data as any).action === "show_games") {
              setShowGames(true);
            }
          }
        }).finally(() => {
          setStreamingText("");
          setStreaming(false);
          setLoading(false);
          loadHistory();
        });
      },
    );
  }, [input, loading, streaming, cloudHealth]);

  const handleInterrupt = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    interruptCompanion();
    setStreaming(false);
    setLoading(false);
    setStreamingText("");
  }, []);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
    if (e.key === "Escape") {
      handleInterrupt();
    }
  };

  // Quick actions for empty state — Phase UX-X requires these labels:
  // Continue thread, Explain error, Review changes, Snapshot
  const quickActions = [
    { label: "Continue thread", icon: "→", action: "Continue working on the current thread", type: "thread" },
    { label: "Explain error", icon: "⚠", action: "Explain the most recent error", type: "explain" },
    { label: "Review changes", icon: "✓", action: "Review the changes I just made", type: "review" },
    { label: "Snapshot", icon: "📸", action: "Create a snapshot before continuing", type: "snapshot" },
    { label: "Play a mini-game", icon: "🎮", action: "start a game", type: "game" },
    { label: "What should I focus on?", icon: "🎯", action: "What should I focus on next?", type: "focus" },
    { label: "Summarize recent work", icon: "📋", action: "Summarize my recent work", type: "summary" },
    { label: "Check my Smart Hub", icon: "📰", action: "Open my Smart Hub", type: "hub" },
  ];

  // Avatar visual logic
  const isSpeaking = avatarState?.state === "speaking" || streamingText.length > 0;
  const isListening = avatarState?.state === "listening" || voiceActive;
  
  const orbScale = isSpeaking ? 1.1 + (avatarState?.tts_level || Math.random()*0.2) * 0.3 : 
                   isListening ? 1.05 + (avatarState?.voice_level || 0) * 0.2 : 1.0;
  
  const orbGlow = isSpeaking ? "rgba(139,124,246,0.6)" :
                  isListening ? "rgba(239, 68, 68, 0.4)" : 
                  "rgba(157, 141, 249, 0.2)";

  return (
    <div className="companion-root" id="companion-page" style={{ flexDirection: "row" }}>
      {/* ─── History Sidebar ─── */}
      <HistorySidebar
        conversations={conversations}
        currentId={currentConvId}
        onSelect={handleSelectConversation}
        onNew={handleNewConversation}
        open={historyOpen}
        onToggle={() => setHistoryOpen(!historyOpen)}
      />

      {/* ─── Main Chat Area ─── */}
      <div style={{ flex: 1, display: "flex", flexDirection: "column", minWidth: 0, height: "100%", overflow: "hidden" }}>
        {/* ─── Context Header ─── */}
        <div className="companion-context-bar focus-context-header" data-type="status" style={{ paddingLeft: historyOpen ? 24 : 45 }}>
          {activeThread && activeThread.name && activeThread.name !== "No active thread yet" && !activeThread.name.toLowerCase().includes("unknown") && (
            <div className="companion-context-item">
              <span className="companion-context-label">Current thread</span>
              <span className="companion-context-value" style={{ color: "rgba(139,124,246,0.8)" }}>
                {activeThread.name}
              </span>
            </div>
          )}
          {activeThread && activeGoal && <div className="companion-context-divider" />}
          {activeGoal && (
            <div className="companion-context-item">
              <span className="companion-context-label">Goal</span>
              <span className="companion-context-value">{activeGoal.title}</span>
            </div>
          )}
          {(activeThread || activeGoal) && continuity.length > 0 && (
            <>
              <div className="companion-context-divider" />
              <div className="companion-context-item" style={{ flex: 1 }}>
                <span className="companion-context-label">Continuity</span>
                <span className="companion-context-value" style={{
                  overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 300,
                }}>
                  {continuity[0]?.summary?.slice(0, 60) || "—"}
                </span>
              </div>
            </>
          )}

          {/* Deep Context indicator */}
          {deepCtx && (
            <>
              <div className="companion-context-divider" />
              <div className="companion-context-item">
                <span className="companion-context-label">Context</span>
                <span className="companion-context-value" style={{ color: "rgba(6,182,212,0.8)", maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {deepCtx.active_app || deepCtx.visible_summary || "local only"}
                </span>
              </div>
            </>
          )}


          {/* Right side: model/cloud status */}
          <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 12 }}>
            <div style={{
              display: "flex", alignItems: "center", gap: 5,
              padding: "3px 10px", borderRadius: 12,
              background: "rgba(255,255,255,0.025)", border: "1px solid rgba(255,255,255,0.04)",
              fontSize: 10, fontWeight: 600, color: "rgba(255,255,255,0.3)",
            }}>
              {cloudHealth?.cloud_enabled ? (
                <><Cloud size={10} style={{ color: "rgba(139,124,246,0.6)" }} /> gemma4:31b-cloud</>
              ) : (
                <><CloudOff size={10} /> local</>
              )}
            </div>
          </div>
        </div>

        {/* ─── Conversation Stream ─── */}
        <div className="companion-stream" ref={scrollRef}>
          {showWelcome && messages.length === 0 ? (
            <div className="companion-welcome" style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", gap: 20 }}>
              <motion.div
                className="companion-welcome-title"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.2, duration: 0.5 }}
              >
                {activeThread
                  ? `Picking up where you left off on ${activeThread.name}.`
                  : "Ready when you are."
                }
              </motion.div>
              <motion.div
                className="companion-welcome-sub"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ delay: 0.5, duration: 0.6 }}
              >
                Ask me anything, continue your work, or explore what's changed.
              </motion.div>

              {/* Quick Actions */}
              <motion.div
                className="companion-quick-actions"
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.7, duration: 0.5 }}
              >
                {quickActions.map((qa, i) => (
                  <button
                    key={i}
                    className="companion-quick-action"
                    onClick={() => handleSend(qa.action)}
                    style={{ animationDelay: `${i * 50}ms` }}
                  >
                    <span className="companion-quick-action-icon">{qa.icon}</span>
                    {qa.label}
                  </button>
                ))}
              </motion.div>
            </div>
          ) : (
            <>
              <AnimatePresence>
                {messages.map((m) => {
                  // Phase UX-X: assistant messages can carry an optional
                  // `m.type` label (e.g. "status", "insight", "action") which
                  // the bubble may render as a tiny tag. We forward the value
                  // here; the bubble gracefully ignores unknown types.
                  type MsgWithType = CompanionMessage & { type?: string };
                  const mTyped = m as MsgWithType;
                  // Equivalent to `m.type` access on the typed envelope.
                  const messageType: string | undefined =
                    mTyped.type
                    ?? (m.role === "assistant" && (m as any).provider ? "status" : undefined);
                  return (
                    <MessageBubble
                      key={m.id}
                      msg={{ ...m, type: messageType } as any}
                    />
                  );
                })}
              </AnimatePresence>

              {/* Streaming response */}
              {streaming && streamingText && (
                <MessageBubble
                  msg={{
                    id: "streaming",
                    role: "assistant",
                    content: streamingText,
                  }}
                  isStreaming
                />
              )}

              {/* Thinking indicator */}
              {loading && !streamingText && (
                <ThinkingIndicator />
              )}
            </>
          )}
        </div>

        {/* ─── Suggestions Rail ─── */}
        <AnimatePresence>
          {suggestions.length > 0 && !streaming && messages.length > 0 && (
            <motion.div
              className="companion-suggestions"
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.3 }}
            >
              {suggestions.map((s, i) => (
                <button
                  key={i}
                  className="companion-suggestion-chip"
                  onClick={() => handleSend(s.action)}
                >
                  <span className="companion-suggestion-icon">{s.icon || "→"}</span>
                  {s.label}
                </button>
              ))}
            </motion.div>
          )}
        </AnimatePresence>

        {/* ─── Persistent Avatar Orb ─── */}
        <motion.div
          animate={{ 
            scale: orbScale,
            boxShadow: `0 0 ${isSpeaking || isListening ? 60 : 40}px ${orbGlow}`
          }}
          transition={{ type: "spring", stiffness: 300, damping: 20 }}
          style={{
            position: "absolute",
            bottom: 120, right: 40,
            width: 80, height: 80, borderRadius: "50%",
            background: isListening ? "rgba(239, 68, 68, 0.1)" : "rgba(139,124,246,0.1)",
            border: `2px solid ${isListening ? "rgba(239, 68, 68, 0.3)" : "rgba(139,124,246,0.3)"}`,
            display: "flex", alignItems: "center", justifyContent: "center",
            zIndex: 50, pointerEvents: "none", backdropFilter: "blur(10px)"
          }}
        >
          <Sparkles size={24} color={isListening ? "#f87171" : "#b4a7fa"} />
        </motion.div>

        <div className="companion-input-area" style={{ position: "relative", zIndex: 60 }}>
          <div className="companion-input-row" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {/* Hidden File Input */}
            <input 
              type="file" 
              ref={fileInputRef} 
              style={{ display: 'none' }} 
              onChange={handleFileChange} 
            />

            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              {/* Pin Button */}
              <button
                className="companion-voice-btn"
                onClick={handlePin}
                title="Pin a file"
                style={{ position: "relative" }}
              >
                <Paperclip size={16} />
                {pinnedFiles.length > 0 && (
                  <span style={{
                    position: "absolute",
                    top: -5,
                    right: -5,
                    background: "#8b7cf6",
                    color: "#ffffff",
                    borderRadius: "50%",
                    width: 14,
                    height: 14,
                    fontSize: 8,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontWeight: "bold",
                    border: "1px solid rgba(255,255,255,0.3)",
                    boxShadow: "0 2px 4px rgba(0,0,0,0.2)"
                  }}>
                    {pinnedFiles.length}
                  </span>
                )}
              </button>

              {/* Active Pinned Files tray next to pin button */}
              {pinnedFiles.length > 0 && (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                  {pinnedFiles.map(file => {
                    const name = file.split('/').pop() || file;
                    const ext = name.split('.').pop()?.toLowerCase();
                    
                    let bg = "rgba(255,255,255,0.05)";
                    let border = "1px solid rgba(255,255,255,0.1)";
                    let color = "rgba(255,255,255,0.85)";
                    let iconElement = <Paperclip size={10} />;
                    
                    if (ext === "py") {
                      bg = "rgba(56, 189, 248, 0.1)";
                      border = "1px solid rgba(56, 189, 248, 0.3)";
                      color = "#38bdf8";
                      iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>PY</span>;
                    } else if (ext === "md") {
                      bg = "rgba(251, 113, 133, 0.1)";
                      border = "1px solid rgba(251, 113, 133, 0.3)";
                      color = "#fb7185";
                      iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>MD</span>;
                    } else if (ext === "json") {
                      bg = "rgba(251, 191, 36, 0.1)";
                      border = "1px solid rgba(251, 191, 36, 0.3)";
                      color = "#fbbf24";
                      iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>JSON</span>;
                    } else if (["js", "jsx", "ts", "tsx"].includes(ext || "")) {
                      bg = "rgba(52, 211, 153, 0.1)";
                      border = "1px solid rgba(52, 211, 153, 0.3)";
                      color = "#34d399";
                      iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>TS</span>;
                    } else if (["sh", "bash"].includes(ext || "")) {
                      bg = "rgba(167, 139, 250, 0.1)";
                      border = "1px solid rgba(167, 139, 250, 0.3)";
                      color = "#a78bfa";
                      iconElement = <span style={{ fontWeight: 700, fontSize: 8 }}>SH</span>;
                    }
                    
                    return (
                      <div key={file} style={{
                        display: "inline-flex", alignItems: "center", gap: 5,
                        background: bg, border: border,
                        padding: "3px 8px", borderRadius: 8, fontSize: 11, color: color,
                        boxShadow: "0 1px 3px rgba(0,0,0,0.15)",
                        fontFamily: "Inter, sans-serif"
                      }}>
                        {iconElement}
                        <span style={{ maxWidth: 100, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontWeight: 500 }} title={file}>
                          {name}
                        </span>
                        <button onClick={() => handleUnpin(file)} style={{ background: "transparent", border: "none", color: "rgba(255,255,255,0.4)", cursor: "pointer", padding: 0, display: "flex", marginLeft: 2 }}>
                          <X size={10} />
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Voice Button */}
            <button
              className={`companion-voice-btn ${voiceActive ? "companion-voice-btn--active" : ""}`}
              onClick={toggleVoice}
              title={voiceActive ? "Stop listening" : "Voice mode"}
            >
              {voiceActive ? <MicOff size={16} /> : <Mic size={16} />}
            </button>

            {voiceActive ? (
              <VoiceWaveform active={voiceActive} />
            ) : (
              <input
                ref={inputRef}
                id="focus-input"
                className="companion-input-field focus-input"
                value={input}
                onChange={e => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  activeThread
                    ? `Ask about ${activeThread.name}…`
                    : "What do you need?"
                }
                disabled={streaming}
              />
            )}

            {/* Interrupt or Send */}
            {streaming ? (
              <button
                className="companion-voice-btn"
                onClick={handleInterrupt}
                title="Stop (Esc)"
                style={{ color: "#ef4444" }}
              >
                <StopCircle size={18} />
              </button>
            ) : (
              <button
                className="companion-send-btn"
                onClick={() => handleSend()}
                disabled={!input.trim() || loading}
                title="Send"
              >
                <Send size={14} />
              </button>
            )}
          </div>
        </div>

        {/* ─── Status Bar ─── */}
        <div className="companion-status-bar">
          <div className="companion-status-item">
            <div className={`companion-status-dot ${
              cloudHealth?.reachable
                ? "companion-status-dot--healthy"
                : "companion-status-dot--offline"
            }`} />
            <span>
              {cloudHealth?.reachable
                ? `Ollama Cloud · ${cloudHealth?.latency_ms || 0}ms`
                : "Ollama Cloud · offline"
              }
            </span>
          </div>
          <div className="companion-status-item">
            <Shield size={9} style={{ opacity: 0.4 }} />
            <span>Privacy gate active</span>
          </div>
          <div className="companion-status-item">
            <span>Esc to interrupt · Enter to send</span>
          </div>
        </div>
      </div>
      <AnimatePresence>
        {showGames && <MiniGamesPanel onClose={() => setShowGames(false)} />}
      </AnimatePresence>
    </div>
  );
}
