import React, { useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Bell, Check, X, Inbox } from "lucide-react";
import { useClickOutside } from "../hooks/useClickOutside";
import {
  Notification,
  useNotifications,
} from "../hooks/useNotifications";
import { EmptyState } from "./EmptyState";

function timeAgo(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime();
  if (ms < 60_000) return "just now";
  const mins = Math.floor(ms / 60_000);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return new Date(iso).toLocaleDateString();
}

export function NotificationCenter() {
  const { notifications, unreadCount, clearAll, markAllRead } =
    useNotifications();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useClickOutside(ref, () => setOpen(false), open);

  const onOpen = () => {
    setOpen(true);
    // Mark read after a tick so the badge doesn't blink-clear on the user.
    window.setTimeout(markAllRead, 400);
  };

  return (
    <div ref={ref} className="chrome-popover">
      <button
        type="button"
        className="icon-btn icon-btn--circle notification-bell"
        onClick={() => (open ? setOpen(false) : onOpen())}
        aria-label="Notifications"
        aria-expanded={open}
        title={
          unreadCount > 0
            ? `${unreadCount} unread notification${unreadCount === 1 ? "" : "s"}`
            : "Notifications"
        }
      >
        <Bell size={14} />
        {unreadCount > 0 && (
          <span className="notification-bell__badge" aria-hidden="true">
            {unreadCount > 9 ? "9+" : unreadCount}
          </span>
        )}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            className="dropdown dropdown--right notification-panel"
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.14, ease: [0.16, 1, 0.3, 1] }}
            role="dialog"
            aria-label="Notifications"
          >
            <div className="notification-panel__header">
              <span className="dropdown__section-label notification-panel__title">
                Notifications
              </span>
              {notifications.length > 0 && (
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  onClick={() => clearAll()}
                  aria-label="Clear all"
                >
                  Clear
                </button>
              )}
            </div>

            <div className="notification-panel__body">
              {notifications.length === 0 ? (
                <EmptyState
                  size="sm"
                  kind="empty"
                  icon={<Inbox size={22} />}
                  title="No notifications"
                  body="Reminders, timer events, and system signals show up here."
                />
              ) : (
                notifications.map((n) => (
                  <NotificationRow key={n.id} note={n} />
                ))
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function NotificationRow({ note }: { note: Notification }) {
  return (
    <div
      className={`notification-row notification-row--${note.kind}${
        note.unread ? " notification-row--unread" : ""
      }`}
    >
      <div className="notification-row__indicator" aria-hidden="true">
        {note.kind === "success" ? (
          <Check size={12} />
        ) : note.kind === "error" ? (
          <X size={12} />
        ) : (
          <Bell size={12} />
        )}
      </div>
      <div className="notification-row__content">
        <div className="notification-row__title">{note.title}</div>
        {note.body && (
          <div className="notification-row__body selectable">{note.body}</div>
        )}
        <div className="notification-row__meta">
          <span className="mono text-2xs text-muted">{timeAgo(note.ts)}</span>
          {note.action && (
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              onClick={note.action.run}
            >
              {note.action.label}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
