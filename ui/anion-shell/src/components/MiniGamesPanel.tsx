import React, { useState, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { X, Trophy, Play, CheckCircle, XCircle } from "lucide-react";
import { startMiniGame, answerMiniGame } from "../lib/api";

interface MiniGamesPanelProps {
  onClose: () => void;
}

const GAMES_LIST = [
  { id: "terminal_trivia", name: "Terminal Trivia", desc: "Linux & Dev Tools knowledge", icon: "🖥️", diff: "medium" },
  { id: "command_reflex", name: "Command Reflex", desc: "Quick command classification", icon: "⚡", diff: "easy" },
  { id: "memory_match", name: "Memory Match", desc: "Test recall of your current work", icon: "🧠", diff: "medium" },
  { id: "semantic_hunt", name: "Semantic Hunt", desc: "Find the right thread by clue", icon: "🔍", diff: "hard" },
  { id: "focus_pulse", name: "Focus Pulse", desc: "Visual rhythm challenge", icon: "💫", diff: "easy" },
];

export function MiniGamesPanel({ onClose }: MiniGamesPanelProps) {
  const [session, setSession] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [feedback, setFeedback] = useState<"correct" | "incorrect" | null>(null);

  const handleStart = async (gameId: string) => {
    setLoading(true);
    const data = await startMiniGame(gameId);
    if (data && data.ok) {
      setSession(data.session);
    } else {
      alert("Failed to start game.");
    }
    setLoading(false);
  };

  const handleAnswer = async (answer: string) => {
    if (loading) return;
    setLoading(true);
    const data = await answerMiniGame(answer);
    if (data && data.ok) {
      setFeedback(data.correct ? "correct" : "incorrect");
      setTimeout(() => {
        setFeedback(null);
        if (data.game_complete) {
          setSession({ ...session, state: "completed", score: data.final_score, best_streak: data.final_streak });
        } else {
          setSession(data.session);
        }
      }, 1000);
    }
    setLoading(false);
  };

  return (
    <div style={{
      position: "fixed", inset: 0,
      background: "rgba(0,0,0,0.6)", backdropFilter: "blur(4px)",
      display: "flex", alignItems: "center", justifyContent: "center", zIndex: 1000,
    }}>
      <motion.div
        initial={{ opacity: 0, scale: 0.95 }}
        animate={{ opacity: 1, scale: 1 }}
        exit={{ opacity: 0, scale: 0.95 }}
        style={{
          width: 500, maxWidth: "90%", background: "var(--color-bg-surface)",
          borderRadius: "var(--radius-xl)", border: "1px solid var(--color-border-subtle)",
          boxShadow: "var(--shadow-modal)", overflow: "hidden", display: "flex", flexDirection: "column"
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "16px 20px", borderBottom: "1px solid var(--color-border-subtle)" }}>
          <h3 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8, fontSize: 16 }}>
            <Trophy size={18} color="var(--color-accent-primary)" />
            Mini Games
          </h3>
          <button onClick={onClose} aria-label="Close mini games panel" style={{ background: "none", border: "none", color: "var(--color-text-muted)", cursor: "pointer" }}>
            <X size={18} />
          </button>
        </div>

        <div style={{ padding: 20, minHeight: 300, display: "flex", flexDirection: "column" }}>
          {!session ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {GAMES_LIST.map(g => (
                <div key={g.id} style={{
                  display: "flex", alignItems: "center", justifyContent: "space-between",
                  padding: 16, background: "rgba(255,255,255,0.03)", borderRadius: "var(--radius-md)",
                  border: "1px solid rgba(255,255,255,0.05)"
                }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                    <div style={{ fontSize: 24 }}>{g.icon}</div>
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 14 }}>{g.name}</div>
                      <div style={{ fontSize: 12, color: "var(--color-text-muted)" }}>{g.desc}</div>
                    </div>
                  </div>
                  <button 
                    onClick={() => handleStart(g.id)}
                    style={{
                      background: "var(--color-accent-primary)", color: "white",
                      border: "none", padding: "6px 12px", borderRadius: 20,
                      fontSize: 12, fontWeight: 600, cursor: "pointer", display: "flex", alignItems: "center", gap: 4
                    }}
                    disabled={loading}
                  >
                    <Play size={12} /> Play
                  </button>
                </div>
              ))}
            </div>
          ) : session.state === "completed" ? (
            <div style={{ textAlign: "center", padding: "40px 0", flex: 1, display: "flex", flexDirection: "column", justifyContent: "center" }}>
              <div style={{ fontSize: 48, marginBottom: 16 }}>🎉</div>
              <h2 style={{ margin: "0 0 8px 0" }}>Game Complete!</h2>
              <div style={{ fontSize: 16, color: "var(--color-text-secondary)", marginBottom: 24 }}>
                Final Score: <strong>{session.score}</strong> / {session.total_questions} <br/>
                Best Streak: {session.best_streak}
              </div>
              <div>
                <button 
                  onClick={() => setSession(null)}
                  style={{
                    background: "rgba(255,255,255,0.1)", color: "white",
                    border: "none", padding: "8px 24px", borderRadius: 20, cursor: "pointer"
                  }}
                >
                  Play Another Game
                </button>
              </div>
            </div>
          ) : session.current_question ? (
            <div style={{ flex: 1, display: "flex", flexDirection: "column" }}>
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "var(--color-text-muted)", marginBottom: 16 }}>
                <span>Question {session.questions_answered + 1} of {session.total_questions}</span>
                <span>Score: {session.score} | Streak: {session.streak}🔥</span>
              </div>
              
              <div style={{ fontSize: 18, fontWeight: 500, marginBottom: 24, lineHeight: 1.4 }}>
                {session.current_question.text}
              </div>
              
              <div style={{ display: "flex", flexDirection: "column", gap: 10, marginTop: "auto" }}>
                {session.current_question.options.map((opt: string, i: number) => {
                  let bg = "rgba(255,255,255,0.05)";
                  let border = "1px solid rgba(255,255,255,0.1)";
                  if (feedback) {
                    if (opt === session.current_question.correct_answer) {
                      bg = "rgba(34, 197, 94, 0.2)";
                      border = "1px solid rgba(34, 197, 94, 0.5)";
                    } else {
                      bg = "rgba(239, 68, 68, 0.1)";
                    }
                  }
                  
                  return (
                    <button
                      key={i}
                      onClick={() => handleAnswer(opt)}
                      disabled={loading || feedback !== null}
                      style={{
                        padding: 16, textAlign: "left", background: bg, border: border,
                        borderRadius: "var(--radius-md)", color: "var(--color-text-primary)",
                        cursor: (loading || feedback !== null) ? "default" : "pointer",
                        transition: "all 0.2s ease"
                      }}
                    >
                      {opt}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            <div>Loading game state...</div>
          )}
        </div>
      </motion.div>
    </div>
  );
}
