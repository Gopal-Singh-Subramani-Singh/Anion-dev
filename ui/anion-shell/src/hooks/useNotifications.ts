import { useCallback, useEffect, useState } from "react";
import { useAriaEvents } from "./useAriaEvents";
import type { AriaEvent } from "../lib/types";

/**
 * Notification kinds — all surfaces (toasts, system events, RPC results)
 * funnel through the same pipe so the bell icon has one source of truth.
 */
export type NotificationKind = "info" | "success" | "warning" | "error";

export interface Notification {
  id: string;
  kind: NotificationKind;
  title: string;
  body?: string;
  /** ISO timestamp. */
  ts: string;
  /** True until the user has opened the notification center. */
  unread: boolean;
  /** Optional action — surfaces a "Replay" button. */
  action?: { label: string; run: () => void };
}

const MAX_KEEP = 50;

// Module-level store so emit() works from anywhere (lib functions, hooks).
let _notifications: Notification[] = [];
const _listeners = new Set<(list: Notification[]) => void>();

function emit() {
  const snapshot = _notifications.slice();
  _listeners.forEach((l) => l(snapshot));
}

let _seq = 0;
export function notify(input: {
  kind?: NotificationKind;
  title: string;
  body?: string;
  action?: Notification["action"];
}): void {
  const note: Notification = {
    id: `n-${++_seq}-${Date.now()}`,
    kind: input.kind ?? "info",
    title: input.title,
    body: input.body,
    ts: new Date().toISOString(),
    unread: true,
    action: input.action,
  };
  _notifications = [note, ..._notifications].slice(0, MAX_KEEP);
  emit();
}

export function clearAllNotifications(): void {
  _notifications = [];
  emit();
}

export function markAllNotificationsRead(): void {
  let changed = false;
  _notifications = _notifications.map((n) => {
    if (!n.unread) return n;
    changed = true;
    return { ...n, unread: false };
  });
  if (changed) emit();
}

export function useNotifications(): {
  notifications: Notification[];
  unreadCount: number;
  notify: typeof notify;
  clearAll: () => void;
  markAllRead: () => void;
} {
  const [list, setList] = useState<Notification[]>(_notifications.slice());

  // Subscribe to module-level store.
  useEffect(() => {
    _listeners.add(setList);
    return () => {
      _listeners.delete(setList);
    };
  }, []);

  // Bridge AriaEvents (timer_done / reminder_due) into notifications.
  const { events, dismiss } = useAriaEvents(2000);
  useEffect(() => {
    if (events.length === 0) return;
    events.forEach((evt: AriaEvent) => {
      const kind: NotificationKind =
        evt.type === "reminder_due" ? "warning" : "info";
      notify({
        kind,
        title: evt.title || (evt.type === "reminder_due" ? "Reminder" : "Timer"),
        body: evt.body,
      });
      if (evt.client_id) dismiss(evt.client_id);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [events]);

  const unreadCount = list.filter((n) => n.unread).length;

  return {
    notifications: list,
    unreadCount,
    notify,
    clearAll: useCallback(clearAllNotifications, []),
    markAllRead: useCallback(markAllNotificationsRead, []),
  };
}
