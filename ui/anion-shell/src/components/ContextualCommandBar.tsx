import React from "react";
import { ViewMode } from "../lib/types";
import {
  Plus,
  Pin,
  Camera,
  Filter,
  Download,
  Trash2,
  RefreshCcw,
  Layers,
} from "lucide-react";

interface Action {
  id: string;
  label: string;
  icon: React.ReactNode;
  run?: () => void;
  variant?: "primary" | "secondary" | "ghost";
}

const PER_VIEW: Partial<Record<ViewMode, Action[]>> = {
  focus: [
    { id: "new-thread", label: "New thread", icon: <Plus size={14} />, variant: "primary" },
    { id: "pin", label: "Pin", icon: <Pin size={14} /> },
    { id: "snapshot", label: "Snapshot", icon: <Camera size={14} /> },
  ],
  continue: [
    { id: "filter", label: "Filter", icon: <Filter size={14} /> },
    { id: "refresh", label: "Refresh", icon: <RefreshCcw size={14} /> },
  ],
  explore: [
    { id: "filter", label: "Filter", icon: <Filter size={14} /> },
  ],
  models: [
    { id: "install", label: "Install", icon: <Plus size={14} />, variant: "primary" },
    { id: "remove", label: "Remove", icon: <Trash2 size={14} /> },
    { id: "set-role", label: "Set role", icon: <Layers size={14} /> },
  ],
  control: [
    { id: "export", label: "Export logs", icon: <Download size={14} /> },
  ],
};

interface Props {
  view: ViewMode;
  /** Global handler — receives the action id; the page decides what to do. */
  onAction?: (id: string) => void;
}

export function ContextualCommandBar({ view, onAction }: Props) {
  const actions = PER_VIEW[view];
  if (!actions || actions.length === 0) return null;

  return (
    <div className="ctx-bar" role="toolbar" aria-label={`${view} actions`}>
      <div className="ctx-bar__view-label mono">{view}</div>
      <span className="divider divider--v" aria-hidden="true" />
      <div className="ctx-bar__actions">
        {actions.map((a) => (
          <button
            key={a.id}
            type="button"
            className={`btn btn--sm btn--${a.variant ?? "secondary"}`}
            onClick={() => {
              a.run?.();
              onAction?.(a.id);
            }}
          >
            {a.icon}
            {a.label}
          </button>
        ))}
      </div>
    </div>
  );
}
