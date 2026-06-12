import React from "react";
import { Inbox, SearchX, AlertTriangle, Sparkles } from "lucide-react";

export type EmptyStateKind = "first-time" | "no-results" | "empty" | "error";

interface Props {
  kind?: EmptyStateKind;
  icon?: React.ReactNode;
  title: string;
  body?: React.ReactNode;
  action?: { label: string; onClick: () => void; variant?: "primary" | "secondary" };
  /** Visual size — "lg" for full-page, "sm" for inline cards. */
  size?: "sm" | "md" | "lg";
}

const DEFAULT_ICON: Record<EmptyStateKind, React.ReactNode> = {
  "first-time": <Sparkles size={28} />,
  "no-results": <SearchX size={28} />,
  "empty": <Inbox size={28} />,
  "error": <AlertTriangle size={28} />,
};

export function EmptyState({
  kind = "empty",
  icon,
  title,
  body,
  action,
  size = "md",
}: Props) {
  return (
    <div
      className={`empty-state empty-state--${size} empty-state--${kind}`}
      role={kind === "error" ? "alert" : "status"}
    >
      <div className="empty-state__icon" aria-hidden="true">
        {icon ?? DEFAULT_ICON[kind]}
      </div>
      <div className="empty-state__title">{title}</div>
      {body && <div className="empty-state__text">{body}</div>}
      {action && (
        <button
          type="button"
          className={`btn btn--${action.variant ?? "primary"} btn--sm empty-state__action`}
          onClick={action.onClick}
        >
          {action.label}
        </button>
      )}
    </div>
  );
}
