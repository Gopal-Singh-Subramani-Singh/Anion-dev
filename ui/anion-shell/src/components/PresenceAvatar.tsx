import React from "react";

export function PresenceAvatar({ status, emoji, accentColor }: { status: string; emoji: string; accentColor?: string }) {
  let animClass = "animate-fade-in";
  if (status === "thinking") animClass = "animate-pulse"; // Need to add to globals if want custom
  if (status === "has_nudge") animClass = "animate-bounce"; // basic tailwind-like

  return (
    <div style={{
      width: '24px', height: '24px', borderRadius: '50%',
      backgroundColor: accentColor || 'var(--color-bg-surface)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      border: `1px solid var(--color-border-subtle)`
    }} className={animClass}>
      <span style={{ fontSize: '12px' }}>{emoji || '○'}</span>
    </div>
  );
}
