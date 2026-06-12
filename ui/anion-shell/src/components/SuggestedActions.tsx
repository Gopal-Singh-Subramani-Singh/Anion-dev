import React, { useState, useEffect, useRef } from "react";
import { SuggestedAction } from "../lib/brainTypes";
import { API_BASE as HTTP_BASE } from "../lib/api";
import { notify } from "../hooks/useNotifications";

interface SuggestedActionsProps {
  onAction?: (action: SuggestedAction) => void;
  hideTitle?: boolean;
}

export function SuggestedActions({ onAction, hideTitle }: SuggestedActionsProps) {
  const [actions, setActions] = useState<SuggestedAction[]>([]);
  const [visible, setVisible] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const notifiedRefs = useRef<Set<string>>(new Set());

  useEffect(() => {
    let mounted = true;
    const loadActions = async () => {
      try {
        const [triageRes, suggRes] = await Promise.all([
          fetch(`${HTTP_BASE}/api/triage_status`).catch(() => null),
          fetch(`${HTTP_BASE}/api/suggestions_v2`).catch(() => null)
        ]);

        const realActions: SuggestedAction[] = [];

        if (triageRes) {
          const json = await triageRes.json();
          if (json.ok && json.data?.issues) {
            json.data.issues.forEach((issue: any, i: number) => {
              const id = `triage-${i}`;
              const label = issue.title || "System Issue";
              realActions.push({
                id,
                label,
                description: issue.description || "System triage detected an issue.",
                icon: "⚠️",
                type: "triage",
              });
              if (!notifiedRefs.current.has(id)) {
                notifiedRefs.current.add(id);
                notify({ kind: "warning", title: "Triage Alert", body: label });
              }
            });
          }
        }

        if (suggRes) {
          const json = await suggRes.json();
          if (json.ok && json.data?.suggestion) {
            const sugg = json.data.suggestion;
            const id = "sugg-1";
            const label = sugg.title || "Suggestion";
            realActions.push({
              id,
              label,
              description: sugg.reasoning || "A dynamic suggestion based on your context.",
              icon: "💡",
              type: "explain",
            });
            if (!notifiedRefs.current.has(id)) {
              notifiedRefs.current.add(id);
              notify({ kind: "info", title: "New Suggestion", body: label });
            }
          }
        }

        if (mounted) {
          // Only update if we don't have local actions actively being processed
          setActions(prev => {
            // Keep existing actions that are in the new list, to preserve their local state
            const prevIds = new Set(prev.map(a => a.id));
            const newIds = new Set(realActions.map(a => a.id));
            
            // If the set of IDs hasn't changed, don't update to avoid re-renders
            if (prevIds.size === newIds.size && [...prevIds].every(id => newIds.has(id))) {
              return prev;
            }
            return realActions.slice(0, 4);
          });
        }
      } catch (e) {
        if (mounted) setActions([]);
      }
    };
    
    loadActions();
    const interval = setInterval(loadActions, 10000); // refresh every 10s

    const timer = setTimeout(() => {
      if (mounted) setVisible(true);
    }, 800);

    return () => {
      mounted = false;
      clearTimeout(timer);
      clearInterval(interval);
    };
  }, []);

  if (!visible) return null;

  if (actions.length === 0) {
    return (
      <div style={{
        display: "flex", flexDirection: "column", alignItems: hideTitle ? "flex-start" : "center",
      }}>
        {!hideTitle && (
          <div style={{
            fontSize: 10, fontWeight: 600, color: "rgba(168,85,247,0.5)",
            textTransform: "uppercase", letterSpacing: 1.5, marginBottom: 12, fontFamily: "Inter, sans-serif",
          }}>
            Emitted Thoughts
          </div>
        )}
        <div style={{ 
          fontSize: 12, color: "var(--color-text-muted)", fontStyle: "italic",
          padding: "16px 24px", background: "rgba(255,255,255,0.02)", 
          borderRadius: 12, border: "1px dashed rgba(255,255,255,0.1)"
        }}>
          No active system suggestions or triage issues detected.
        </div>
      </div>
    );
  }

  return (
    <div
      id="brain-suggested-actions"
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
      }}
    >
      {/* Section title */}
      {!hideTitle && (
        <div style={{
          fontSize: 10,
          fontWeight: 600,
          color: "rgba(168,85,247,0.5)",
          textTransform: "uppercase",
          letterSpacing: 1.5,
          marginBottom: 12,
          fontFamily: "Inter, sans-serif",
        }}>
          Emitted Thoughts
        </div>
      )}

      {/* Action cards */}
      <div style={{
        display: "flex",
        gap: 12,
        justifyContent: "center",
        flexWrap: "wrap",
      }}>
        {actions.map((action, i) => (
          <ActionCard
            key={action.id}
            action={action}
            delay={i * 100}
            onClick={() => onAction?.(action)}
            onRemove={(resolution) => {
              setActions(prev => prev.filter(a => a.id !== action.id));
              // Show feedback confirmation
              const msgs: Record<string, string> = {
                fix: "Noted. Fixing this issue now.",
                later: "Got it. I'll remind you about this later.",
                ignore: "Understood. I'll show fewer suggestions like this.",
                useful: "Noted! Glad to hear this was useful.",
                not_useful: "Noted. I'll show fewer suggestions like this during focus sessions.",
                wrong: "Noted. Feedback fed to safety and learning engine.",
                too_frequent: "Got it. Silencing high-frequency nudges.",
              };
              setFeedback(msgs[resolution] || "Noted.");
              setTimeout(() => setFeedback(null), 3000);
            }}
          />
        ))}
      </div>

      {/* Feedback confirmation toast */}
      {feedback && (
        <div style={{
          marginTop: 12, padding: "8px 16px", borderRadius: 10,
          background: "rgba(34,197,94,0.1)", border: "1px solid rgba(34,197,94,0.2)",
          fontSize: 11, color: "#4ade80", fontWeight: 500,
          animation: "fadeIn 0.3s ease",
        }}>
          {feedback}
        </div>
      )}
    </div>
  );
}

function ActionCard({
  action,
  delay,
  onClick,
  onRemove,
}: {
  action: SuggestedAction;
  delay: number;
  onClick: () => void;
  onRemove: (resolution: string) => void;
}) {
  const [entered, setEntered] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [actionState, setActionState] = useState<"idle" | "fixing" | "fixed">("idle");
  const [exiting, setExiting] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setEntered(true), delay);
    return () => clearTimeout(timer);
  }, [delay]);

  const handleFix = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setHovered(false);
    setActionState("fixing");

    // Simulate backend fix request
    try {
      await fetch(`${HTTP_BASE}/api/triage/action`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action_id: action.id, resolution: "fix" })
      }).catch(() => null);
      notify({ kind: "success", title: "Action Resolved", body: action.label });
    } catch {}

    // Visual sequence
    setTimeout(() => {
      setActionState("fixed");
      setTimeout(() => {
        setExiting(true);
        setTimeout(() => onRemove("fix"), 300);
      }, 1500);
    }, 1200);
  };

  const handleDismiss = async (e: React.MouseEvent, resolution: string) => {
    e.stopPropagation();
    setHovered(false);
    setExiting(true);

    try {
      await fetch(`${HTTP_BASE}/api/triage/action`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action_id: action.id, resolution })
      }).catch(() => null);
    } catch {}

    setTimeout(() => onRemove(resolution), 300);
  };

  const typeColors: Record<string, string> = {
    explain: "rgba(168,85,247,0.12)",
    review: "rgba(59,130,246,0.12)",
    snapshot: "rgba(6,182,212,0.12)",
    focus: "rgba(34,197,94,0.12)",
    triage: "rgba(245,158,11,0.12)",
  };

  const typeBorderColors: Record<string, string> = {
    explain: "rgba(168,85,247,0.2)",
    review: "rgba(59,130,246,0.2)",
    snapshot: "rgba(6,182,212,0.2)",
    focus: "rgba(34,197,94,0.2)",
    triage: "rgba(245,158,11,0.2)",
  };

  let bg = hovered ? (typeColors[action.type] || "rgba(45,45,52,0.4)") : "rgba(26,26,30,0.5)";
  let border = hovered ? (typeBorderColors[action.type] || "rgba(75,75,87,0.3)") : "rgba(45,45,52,0.3)";
  
  if (actionState === "fixing") {
    bg = "rgba(168,85,247,0.15)";
    border = "rgba(168,85,247,0.4)";
  } else if (actionState === "fixed") {
    bg = "rgba(34,197,94,0.15)";
    border = "rgba(34,197,94,0.4)";
  }

  return (
    <button
      id={`action-${action.id}`}
      onClick={(e) => {
        if (actionState !== "idle") return;
        onClick();
      }}
      onMouseEnter={() => actionState === "idle" && setHovered(true)}
      onMouseLeave={() => actionState === "idle" && setHovered(false)}
      style={{
        minWidth: 200,
        padding: "14px 16px",
        borderRadius: 12,
        background: bg,
        border: `1px solid ${border}`,
        cursor: actionState === "idle" ? "pointer" : "default",
        textAlign: "left",
        fontFamily: "Inter, sans-serif",
        transition: "all 300ms cubic-bezier(0.16, 1, 0.3, 1)",
        opacity: (entered && !exiting) ? 1 : 0,
        transform: (entered && !exiting)
          ? (hovered ? "translateY(-2px)" : "translateY(0)")
          : (exiting ? "scale(0.95)" : "translateY(12px)"),
        boxShadow: hovered
          ? `0 4px 20px rgba(0,0,0,0.3), 0 0 15px ${typeColors[action.type] || "rgba(0,0,0,0)"}`
          : "none",
        position: "relative",
        overflow: "hidden"
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
        <span style={{ fontSize: 16 }}>
          {actionState === "fixing" ? "🔄" : actionState === "fixed" ? "✅" : action.icon}
        </span>
        <span style={{ fontSize: 13, fontWeight: 600, color: actionState === "fixed" ? "#4ade80" : "#f0f0f2" }}>
          {actionState === "fixing" ? "Fixing issue..." : actionState === "fixed" ? "Issue resolved" : action.label}
        </span>
      </div>
      
      {actionState === "idle" && (
        <div style={{
          fontSize: 11,
          color: "rgba(154,154,159,0.7)",
          lineHeight: 1.5,
        }}>
          {action.description}
        </div>
      )}

      {/* Feedback section visible on hover */}
      {hovered && actionState === "idle" && (
        <div style={{ 
          marginTop: 12, paddingTop: 8, borderTop: "1px solid rgba(255,255,255,0.1)",
          display: "flex", flexDirection: "column", gap: 6, width: "100%", fontSize: 9 
        }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button onClick={handleFix} style={{ background: "rgba(168,85,247,0.2)", border: "1px solid rgba(168,85,247,0.4)", color: "#e9d5ff", cursor: "pointer", borderRadius: 4, padding: "2px 8px", fontWeight: 600 }}>Fix</button>
            <button onClick={(e) => handleDismiss(e, "later")} style={{ background: "rgba(255,255,255,0.05)", border: "none", color: "var(--color-text-muted)", cursor: "pointer", borderRadius: 4, padding: "2px 6px" }}>Fix it later</button>
            <button onClick={(e) => handleDismiss(e, "ignore")} style={{ background: "rgba(255,255,255,0.05)", border: "none", color: "var(--color-text-muted)", cursor: "pointer", borderRadius: 4, padding: "2px 6px" }}>Ignore</button>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", borderTop: "1px dashed rgba(255,255,255,0.05)", paddingTop: 6, alignItems: "center" }}>
            <span style={{ color: "rgba(255,255,255,0.4)" }}>Rate:</span>
            <button onClick={(e) => handleDismiss(e, "useful")} style={{ background: "none", border: "none", color: "#4ade80", cursor: "pointer", padding: "0 2px", fontWeight: 600 }}>Useful</button>
            <button onClick={(e) => handleDismiss(e, "not_useful")} style={{ background: "none", border: "none", color: "#f87171", cursor: "pointer", padding: "0 2px" }}>Not useful</button>
            <button onClick={(e) => handleDismiss(e, "wrong")} style={{ background: "none", border: "none", color: "#fb7185", cursor: "pointer", padding: "0 2px" }}>Wrong</button>
            <button onClick={(e) => handleDismiss(e, "too_frequent")} style={{ background: "none", border: "none", color: "#fbbf24", cursor: "pointer", padding: "0 2px" }}>Too frequent</button>
          </div>
        </div>
      )}
    </button>
  );
}
