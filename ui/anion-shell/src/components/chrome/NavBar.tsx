import React from "react";
import { motion } from "framer-motion";
import {
  Target,
  RotateCcw,
  Search,
  Sparkles,
  Database,
  Settings,
  Cpu,
  Radar,
  Orbit,
} from "lucide-react";
import { ViewMode } from "../../lib/types";

export interface NavItem {
  id: ViewMode;
  label: string;
  icon: React.ReactNode;
  /** "G then X" hint for the keyboard help overlay. */
  hint?: string;
}

export const NAV_WORKSPACE: NavItem[] = [
  { id: "aria" as ViewMode, label: "ARIA", icon: <Orbit size={15} strokeWidth={2.25} />, hint: "G A" },
  { id: "focus", label: "Focus", icon: <Target size={15} strokeWidth={2.25} />, hint: "G F" },
  { id: "continue", label: "Continue", icon: <RotateCcw size={15} strokeWidth={2.25} />, hint: "G C" },
  { id: "explore", label: "Explore", icon: <Search size={15} strokeWidth={2.25} />, hint: "G E" },
  { id: "smarthub" as ViewMode, label: "Smart Hub", icon: <Sparkles size={15} strokeWidth={2.25} />, hint: "G S" },
];

export const NAV_SYSTEM: NavItem[] = [
  { id: "models", label: "Models", icon: <Database size={15} strokeWidth={2.25} />, hint: "G M" },
  { id: "control", label: "Control", icon: <Settings size={15} strokeWidth={2.25} /> },
  { id: "controlplane", label: "Control Plane", icon: <Radar size={15} strokeWidth={2.25} /> },
  { id: "brain", label: "Brain", icon: <Cpu size={15} strokeWidth={2.25} />, hint: "G B" },
];

interface NavBarProps {
  view: ViewMode;
  onChange: (id: ViewMode) => void;
  isBrain: boolean;
}

export function NavBar({ view, onChange }: NavBarProps) {
  const all = [...NAV_WORKSPACE, ...NAV_SYSTEM];

  // Arrow-key navigation across the nav buttons.
  const onKey = (e: React.KeyboardEvent, currentIdx: number) => {
    if (e.key === "ArrowRight") {
      e.preventDefault();
      const next = all[(currentIdx + 1) % all.length];
      onChange(next.id);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      const next = all[(currentIdx - 1 + all.length) % all.length];
      onChange(next.id);
    }
  };

  const renderItem = (item: NavItem, idx: number) => {
    const isActive = view === item.id;
    return (
      <button
        key={item.id}
        id={`nav-${item.id}`}
        type="button"
        onClick={() => onChange(item.id)}
        onKeyDown={(e) => onKey(e, idx)}
        aria-current={isActive ? "page" : undefined}
        title={item.hint ? `${item.label} (${item.hint})` : item.label}
        className={`nav-item${isActive ? " nav-item--active" : ""}`}
      >
        <span className="nav-item__icon">{item.icon}</span>
        {item.label}
        {isActive && (
          <motion.span
            layoutId="activeNavIndicator"
            className="nav-item__indicator"
            transition={{ type: "spring", stiffness: 420, damping: 32 }}
          />
        )}
      </button>
    );
  };

  return (
    <div className="nav-group" role="navigation" aria-label="Workspace">
      {NAV_WORKSPACE.map((it, i) => renderItem(it, i))}
      <span className="nav-group-divider" aria-hidden="true" />
      {NAV_SYSTEM.map((it, i) => renderItem(it, i + NAV_WORKSPACE.length))}
    </div>
  );
}
