import React, { useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  X,
  Settings,
  GripVertical,
  ChevronUp,
  ChevronDown,
  Maximize2,
  Minimize2,
} from "lucide-react";
import { useClickOutside } from "../../../hooks/useClickOutside";
import { WidgetInstance } from "../../../hooks/useWidgetLayout";

interface Props {
  instance: WidgetInstance;
  /** Title shown in the chrome. */
  title: React.ReactNode;
  /** Optional subtitle shown next to the title (small/dim). */
  subtitle?: React.ReactNode;
  /** Optional icon left of the title. */
  icon?: React.ReactNode;
  /** True when the user is in edit mode. */
  editing: boolean;
  /** Settings popover content; if provided, a gear icon appears. */
  settings?: React.ReactNode;
  /** Optional accent for status pulse. */
  accent?: string;

  onRemove: () => void;
  onMoveUp: () => void;
  onMoveDown: () => void;
  onSpanChange: (span: 1 | 2 | 3 | 4) => void;

  children: React.ReactNode;
}

export function Widget({
  instance,
  title,
  subtitle,
  icon,
  editing,
  settings,
  accent,
  onRemove,
  onMoveUp,
  onMoveDown,
  onSpanChange,
  children,
}: Props) {
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsRef = useRef<HTMLDivElement>(null);
  useClickOutside(settingsRef, () => setSettingsOpen(false), settingsOpen);

  const span = instance.span || 1;

  return (
    <motion.div
      layout
      className={`widget widget--span-${span}${editing ? " widget--editing" : ""}`}
      style={accent ? ({ "--widget-accent": accent } as React.CSSProperties) : undefined}
      transition={{ type: "spring", stiffness: 380, damping: 30 }}
    >
      <header className="widget__head">
        <div className="widget__title-block">
          {icon && <span className="widget__icon">{icon}</span>}
          <span className="widget__title">{title}</span>
          {subtitle && <span className="widget__subtitle">{subtitle}</span>}
        </div>
        {editing && (
          <div className="widget__edit-actions">
            <button
              type="button"
              className="widget__edit-btn"
              onClick={onMoveUp}
              aria-label="Move up"
              title="Move up"
            >
              <ChevronUp size={12} />
            </button>
            <button
              type="button"
              className="widget__edit-btn"
              onClick={onMoveDown}
              aria-label="Move down"
              title="Move down"
            >
              <ChevronDown size={12} />
            </button>
            <SpanControl span={span} onChange={onSpanChange} />
            {settings && (
              <div ref={settingsRef} className="widget__settings-anchor">
                <button
                  type="button"
                  className={`widget__edit-btn${settingsOpen ? " widget__edit-btn--on" : ""}`}
                  onClick={() => setSettingsOpen((o) => !o)}
                  aria-label="Settings"
                  title="Widget settings"
                >
                  <Settings size={12} />
                </button>
                <AnimatePresence>
                  {settingsOpen && (
                    <motion.div
                      className="widget__settings-popover"
                      initial={{ opacity: 0, y: 4, scale: 0.96 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: 4, scale: 0.96 }}
                      transition={{ duration: 0.14 }}
                    >
                      {settings}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            )}
            <button
              type="button"
              className="widget__edit-btn widget__edit-btn--danger"
              onClick={onRemove}
              aria-label="Remove widget"
              title="Remove widget"
            >
              <X size={12} />
            </button>
            <span className="widget__drag-handle" aria-hidden="true">
              <GripVertical size={12} />
            </span>
          </div>
        )}
      </header>
      <div className="widget__body">{children}</div>
    </motion.div>
  );
}

function SpanControl({
  span,
  onChange,
}: {
  span: 1 | 2 | 3 | 4;
  onChange: (s: 1 | 2 | 3 | 4) => void;
}) {
  const next = span >= 4 ? 1 : ((span + 1) as 1 | 2 | 3 | 4);
  return (
    <button
      type="button"
      className="widget__edit-btn"
      onClick={() => onChange(next)}
      aria-label={`Resize (currently ${span}/4)`}
      title={`Resize (currently ${span}/4 → ${next}/4)`}
    >
      {span >= 3 ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
    </button>
  );
}
