import React, { useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Layers, ChevronDown, Plus, Check } from "lucide-react";
import { useClickOutside } from "../../hooks/useClickOutside";
import type { WorkspaceRecord } from "../../lib/api";

interface WorkspaceSwitcherProps {
  workspaces: WorkspaceRecord[];
  onSwitch: (id: number) => void;
  onCreate: (name: string) => Promise<void>;
}

export function WorkspaceSwitcher({
  workspaces,
  onSwitch,
  onCreate,
}: WorkspaceSwitcherProps) {
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const ref = useRef<HTMLDivElement>(null);

  useClickOutside(
    ref,
    () => {
      setOpen(false);
      setCreating(false);
      setName("");
    },
    open,
  );

  const active = workspaces.find((w) => w.is_active);

  const submit = async () => {
    if (!name.trim()) return;
    await onCreate(name.trim());
    setName("");
    setCreating(false);
    setOpen(false);
  };

  return (
    <div ref={ref} className="chrome-popover">
      <button
        type="button"
        className={`trigger${open ? " trigger--open" : ""}`}
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        title={active ? `Workspace: ${active.name}` : "Switch workspace"}
      >
        <Layers size={12} />
        <span className="trigger__label trigger__label--strong">
          {active?.name || "Workspace"}
        </span>
        <ChevronDown size={12} className="trigger__chevron" />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            className="dropdown dropdown--right"
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.14, ease: [0.16, 1, 0.3, 1] }}
            role="menu"
          >
            <div className="dropdown__section-label">Workspaces</div>
            <div className="dropdown__scroll dropdown__scroll--md">
              {workspaces.length === 0 ? (
                <div className="dropdown__empty">No workspaces yet</div>
              ) : (
                workspaces.map((w) => (
                  <button
                    key={w.id}
                    type="button"
                    onClick={() => {
                      onSwitch(w.id);
                      setOpen(false);
                    }}
                    className={`dropdown__item${
                      w.is_active ? " dropdown__item--active" : ""
                    }`}
                  >
                    <span className="dropdown__item-grow">{w.name}</span>
                    {w.is_active && <Check size={12} />}
                  </button>
                ))
              )}
            </div>
            <div className="dropdown__divider" />
            {!creating ? (
              <button
                type="button"
                className="dropdown__item"
                onClick={() => setCreating(true)}
              >
                <Plus size={14} />
                <span>Create workspace</span>
              </button>
            ) : (
              <div className="dropdown__inline-form">
                <input
                  autoFocus
                  className="input input--sm"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") submit();
                    else if (e.key === "Escape") {
                      setCreating(false);
                      setName("");
                    }
                  }}
                  placeholder="Workspace name"
                />
                <button
                  type="button"
                  className="btn btn--primary btn--sm"
                  onClick={submit}
                  disabled={!name.trim()}
                  aria-label="Create"
                >
                  <Check size={12} />
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
