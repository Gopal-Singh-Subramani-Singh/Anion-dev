import React, { useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { X, Keyboard } from "lucide-react";
import { SHORTCUTS, ShortcutDef } from "../lib/shortcuts";

interface Props {
  open: boolean;
  onClose: () => void;
}

export function KeyboardHelpOverlay({ open, onClose }: Props) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  // Bucket by group preserving definition order.
  const groups: { name: string; items: ShortcutDef[] }[] = [];
  for (const s of SHORTCUTS) {
    let bucket = groups.find((b) => b.name === s.group);
    if (!bucket) {
      bucket = { name: s.group, items: [] };
      groups.push(bucket);
    }
    bucket.items.push(s);
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="cmdk-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) onClose();
          }}
          role="dialog"
          aria-modal="true"
          aria-label="Keyboard shortcuts"
        >
          <motion.div
            className="cmdk-panel keyboard-help"
            initial={{ opacity: 0, y: -12, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.98 }}
            transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="cmdk-search">
              <Keyboard size={18} className="cmdk-search__icon" />
              <span className="cmdk-search__input keyboard-help__title">
                Keyboard shortcuts
              </span>
              <button
                type="button"
                className="icon-btn icon-btn--circle"
                onClick={onClose}
                aria-label="Close"
              >
                <X size={14} />
              </button>
            </div>
            <div className="keyboard-help__body">
              {groups.map((g) => (
                <section key={g.name} className="keyboard-help__group">
                  <h3 className="dropdown__section-label">{g.name}</h3>
                  <ul className="keyboard-help__list">
                    {g.items.map((it) => (
                      <li key={it.combo + it.description} className="keyboard-help__item">
                        <span className="keyboard-help__desc">{it.description}</span>
                        <kbd className="keyboard-help__kbd">{it.combo}</kbd>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
