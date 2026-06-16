import React, { useEffect, useState } from "react";
import { Timer, Bell, NotebookPen, X, Plus, Gamepad2, Play } from "lucide-react";
import { Widget } from "./Widget";
import { WidgetInstance } from "../../../hooks/useWidgetLayout";
import { usePolling } from "../../../hooks/usePolling";
import { API_BASE, rpc } from "../../../lib/api";
import { MiniGamesPanel } from "../../MiniGamesPanel";
import { MediaWidget } from "../../MediaWidget";
import { Music } from "lucide-react";

interface SharedProps {
  instance: WidgetInstance;
  editing: boolean;
  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onSpanChange: (span: 1 | 2 | 3 | 4) => void;
  onUpdateConfig: (patch: Record<string, any>) => void;
}

// ─────────────────────────────────────────────────────────
// TimersWidget — shows active timers + quick add
// ─────────────────────────────────────────────────────────
interface ActiveTimer {
  id: string;
  label?: string;
  remaining_seconds?: number;
  expires_at?: string;
  duration_seconds?: number;
}

export function TimersWidget(props: SharedProps) {
  const [timers, setTimers] = useState<ActiveTimer[]>([]);
  const [text, setText] = useState("");

  const tick = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/aria/timers`);
      const json = await res.json();
      if (json?.ok) {
        const list = (json.data?.timers || json.data || []) as ActiveTimer[];
        setTimers(Array.isArray(list) ? list : []);
      }
    } catch {}
  };
  usePolling(tick, 1000);

  const addTimer = async () => {
    const t = text.trim();
    if (!t) return;
    setText("");
    // Reuse the rpc("aria_action") path so the existing companion handles
    // natural-language parsing (e.g. "5 minutes pasta").
    try {
      await fetch(`${API_BASE}/api/companion/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: `set a timer ${t}` }),
      });
    } catch {}
    tick();
  };

  const cancelTimer = async (id: string) => {
    try {
      await fetch(`${API_BASE}/api/aria/cancel_timer`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }),
      });
    } catch {}
    tick();
  };

  return (
    <Widget {...props} icon={<Timer size={14} />} title="Timers">
      <div className="widget-timers">
        <div className="widget-timers__list">
          {timers.length === 0 ? (
            <div className="widget-empty">No active timers</div>
          ) : (
            timers.map((t) => (
              <div key={t.id} className="widget-timer-row">
                <div className="widget-timer-row__remaining mono tabular">
                  {formatRemaining(t)}
                </div>
                <div className="widget-timer-row__label">{t.label || "Timer"}</div>
                <button
                  type="button"
                  className="widget-mini-btn widget-mini-btn--danger"
                  onClick={() => cancelTimer(t.id)}
                  aria-label="Cancel timer"
                  title="Cancel"
                >
                  <X size={11} />
                </button>
              </div>
            ))
          )}
        </div>
        <div className="widget-timers__add">
          <input
            className="widget-mini-input"
            placeholder='"5 minutes pasta"'
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") addTimer();
            }}
          />
          <button
            type="button"
            className="widget-mini-btn"
            onClick={addTimer}
            disabled={!text.trim()}
            aria-label="Add timer"
          >
            <Plus size={12} />
          </button>
        </div>
      </div>
    </Widget>
  );
}

function formatRemaining(t: ActiveTimer): string {
  let secs = t.remaining_seconds;
  if (typeof secs !== "number" && t.expires_at) {
    secs = Math.max(
      0,
      Math.round((new Date(t.expires_at).getTime() - Date.now()) / 1000),
    );
  }
  if (typeof secs !== "number") return "—";
  const m = Math.floor(secs / 60);
  const s = Math.max(0, Math.floor(secs % 60));
  return `${m}:${String(s).padStart(2, "0")}`;
}

// ─────────────────────────────────────────────────────────
// RemindersWidget — today's
// ─────────────────────────────────────────────────────────
interface Reminder {
  id: string;
  text?: string;
  body?: string;
  due_at?: string;
  fired?: boolean;
}

export function RemindersWidget(props: SharedProps) {
  const [items, setItems] = useState<Reminder[]>([]);
  const tick = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/aria/reminders`);
      const json = await res.json();
      if (json?.ok) {
        const list = (json.data?.reminders || json.data || []) as Reminder[];
        setItems(Array.isArray(list) ? list : []);
      }
    } catch {}
  };
  usePolling(tick, 5000);

  const today = items.filter((r) => isToday(r.due_at));

  return (
    <Widget {...props} icon={<Bell size={14} />} title="Reminders" subtitle={`${today.length} today`}>
      <div className="widget-reminders">
        {today.length === 0 ? (
          <div className="widget-empty">Nothing on deck. Ask ARIA "remind me…"</div>
        ) : (
          today
            .sort((a, b) => +new Date(a.due_at || 0) - +new Date(b.due_at || 0))
            .slice(0, 6)
            .map((r) => (
              <div key={r.id} className="widget-reminder-row">
                <span className="widget-reminder-row__time mono tabular">
                  {r.due_at
                    ? new Date(r.due_at).toLocaleTimeString(undefined, {
                        hour: "2-digit",
                        minute: "2-digit",
                      })
                    : "—"}
                </span>
                <span className="widget-reminder-row__text">{r.text || r.body}</span>
              </div>
            ))
        )}
      </div>
    </Widget>
  );
}

function isToday(iso: string | undefined): boolean {
  if (!iso) return false;
  const d = new Date(iso);
  const n = new Date();
  return d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
}

// ─────────────────────────────────────────────────────────
// NotesWidget — local-only quick scratchpad
// ─────────────────────────────────────────────────────────
const NOTES_KEY = "anion-shell.aria.notes.v1";

export function NotesWidget(props: SharedProps) {
  const [text, setText] = useState<string>(() => {
    try { return window.localStorage.getItem(NOTES_KEY) || ""; } catch { return ""; }
  });
  // Debounced save.
  useEffect(() => {
    const id = window.setTimeout(() => {
      try { window.localStorage.setItem(NOTES_KEY, text); } catch {}
    }, 400);
    return () => clearTimeout(id);
  }, [text]);

  return (
    <Widget {...props} icon={<NotebookPen size={14} />} title="Notes" subtitle={`${text.length} chars`}>
      <textarea
        className="widget-notes__textarea"
        placeholder="Drop quick thoughts here. Saved on this device only."
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
    </Widget>
  );
}

// ─────────────────────────────────────────────────────────
// GamesWidget — launcher for the mini-games modal
// ─────────────────────────────────────────────────────────
const GAME_ICONS = ["🖥️", "⚡", "🧠", "🔍", "💫"];

export function GamesWidget(props: SharedProps) {
  const [open, setOpen] = useState(false);
  return (
    <Widget {...props} icon={<Gamepad2 size={14} />} title="Mini Games" subtitle="5 games">
      <div className="widget-games">
        <div className="widget-games__icons" aria-hidden="true">
          {GAME_ICONS.map((g, i) => (
            <span key={i} className="widget-games__icon">{g}</span>
          ))}
        </div>
        <button
          type="button"
          className="widget-games__play"
          onClick={() => setOpen(true)}
        >
          <Play size={13} /> Play
        </button>
      </div>
      {open && <MiniGamesPanel onClose={() => setOpen(false)} />}
    </Widget>
  );
}

// ─────────────────────────────────────────────────────────
// MediaDashboardWidget — shows the expanded MediaCard
// ─────────────────────────────────────────────────────────
export function MediaDashboardWidget(props: SharedProps) {
  return (
    <Widget {...props} icon={<Music size={14} />} title="Media" subtitle="Now Playing">
      <div className="widget-media" style={{ height: "100%", width: "100%", padding: "var(--spacing-2)" }}>
        <MediaWidget alwaysShow={true} />
      </div>
    </Widget>
  );
}
