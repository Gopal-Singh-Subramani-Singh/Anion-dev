import React, { useState } from "react";
import { sendAssistantRequest } from "../lib/api";
import { useAnticipation } from "../hooks/useAnticipation";

export function LauncherPage() {
  const [input, setInput] = useState("");
  const anticipation = useAnticipation();

  const handleKeyDown = async (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && input.trim()) {
      const resp = await sendAssistantRequest(input);
      console.log("Response:", resp);
      setInput("");
      // Real app might switch to Chat view or show overlay
    }
  };

  return (
    <div style={{
      height: '100%', display: 'flex', flexDirection: 'column',
      alignItems: 'center', justifyContent: 'center', padding: '32px'
    }}>
      <div className="glass-panel animate-slide-up" style={{
        width: '100%', maxWidth: '600px', padding: '16px',
        display: 'flex', flexDirection: 'column', gap: '16px'
      }}>
        <input 
          autoFocus
          value={input}
          onChange={e => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="What do you need?"
          style={{
            fontSize: '24px', width: '100%', color: 'var(--color-text-primary)'
          }}
        />
        
        {anticipation && !input && (
          <div className="animate-fade-in" style={{
            padding: '12px', backgroundColor: 'var(--color-bg-panel)',
            borderRadius: 'var(--radius-md)', display: 'flex', gap: '12px',
            alignItems: 'center', cursor: 'pointer'
          }} onClick={() => setInput(anticipation.suggestion_label)}>
            <span style={{ color: 'var(--color-accent-primary)' }}>✨</span>
            <div style={{ display: 'flex', flexDirection: 'column' }}>
              <span style={{ color: 'var(--color-text-secondary)', fontSize: '12px' }}>Suggested</span>
              <span>{anticipation.user_facing_text}</span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
