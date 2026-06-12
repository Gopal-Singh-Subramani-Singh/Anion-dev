/**
 * AriaToast — renders timer_done / reminder_due events as transient
 * toasts. Honest about whether the OS notification fired so a missing
 * notify-send daemon is visible to the user.
 */

import React, { useEffect } from "react";
import { Bell, Timer, X } from "lucide-react";
import { useAriaEvents } from "../hooks/useAriaEvents";
import type { AriaEvent } from "../lib/types";

const AUTO_DISMISS_MS = 6000;

export function AriaToast() {
  const { events, dismiss } = useAriaEvents(2000);

  if (events.length === 0) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      style={{
        position: "fixed",
        right: 24,
        bottom: 24,
        display: "flex",
        flexDirection: "column-reverse",
        gap: 12,
        zIndex: "var(--z-toast)" as any,
        pointerEvents: "none",
      }}
    >
      {events.map((evt) => (
        <ToastCard
          key={evt.client_id || `${evt.fired_at}-${evt.body}`}
          event={evt}
          onDismiss={() => evt.client_id && dismiss(evt.client_id)}
        />
      ))}
    </div>
  );
}

function ToastCard({
  event,
  onDismiss,
}: {
  event: AriaEvent;
  onDismiss: () => void;
}) {
  useEffect(() => {
    const t = window.setTimeout(onDismiss, AUTO_DISMISS_MS);
    return () => clearTimeout(t);
  }, [onDismiss]);

  const isReminder = event.type === "reminder_due";
  const accent = isReminder
    ? "var(--color-status-warning)"
    : "var(--color-status-info)";
  const accentBgRgb = isReminder ? "245, 158, 11" : "59, 130, 246";
  const Icon = isReminder ? Bell : Timer;

  return (
    <div
      className="glass-panel"
      style={{
        pointerEvents: "auto",
        minWidth: 280,
        maxWidth: 380,
        padding: "12px 16px",
        borderRadius: "var(--radius-lg)",
        background: `linear-gradient(135deg, rgba(${accentBgRgb}, 0.10), rgba(${accentBgRgb}, 0.04)), var(--color-bg-overlay)`,
        border: `1px solid rgba(${accentBgRgb}, 0.32)`,
        boxShadow: "var(--shadow-overlay)",
        color: "var(--color-text-primary)",
        animation: "ariaToastIn 220ms var(--ease-spring)",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: "var(--spacing-2)",
          marginBottom: "var(--spacing-1)",
        }}
      >
        <Icon size={14} color={accent} />
        <span
          style={{
            fontWeight: "var(--weight-semibold)" as any,
            fontSize: "var(--text-base)",
            letterSpacing: 0.1,
          }}
        >
          {event.title || (isReminder ? "Reminder" : "Timer")}
        </span>
        <div style={{ flex: 1 }} />
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss"
          className="icon-btn"
          style={{ width: 22, height: 22 }}
        >
          <X size={12} />
        </button>
      </div>
      <div
        className="selectable"
        style={{
          fontSize: "var(--text-sm)",
          lineHeight: "var(--leading-normal)",
          color: "var(--color-text-secondary)",
        }}
      >
        {event.body}
      </div>
      {!event.channels?.notify_send && (
        <div
          style={{
            marginTop: 6,
            fontSize: "var(--text-2xs)",
            color: "var(--color-text-muted)",
            fontStyle: "italic",
          }}
          title="Install notify-send (libnotify-bin) for OS notifications"
        >
          OS notification unavailable
        </div>
      )}
    </div>
  );
}
