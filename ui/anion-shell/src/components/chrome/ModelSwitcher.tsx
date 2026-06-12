import React, { useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Cpu, ChevronDown, Database } from "lucide-react";
import { useClickOutside } from "../../hooks/useClickOutside";

interface ModelSwitcherProps {
  installedModels: any[];
  activeModel: string;
  onSelect: (display: string) => void;
  onManage: () => void;
}

export function ModelSwitcher({
  installedModels,
  activeModel,
  onSelect,
  onManage,
}: ModelSwitcherProps) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useClickOutside(ref, () => setOpen(false), open);

  return (
    <div ref={ref} className="chrome-popover">
      <button
        type="button"
        className={`trigger${open ? " trigger--open" : ""}`}
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        title="Switch model"
      >
        <Cpu size={12} />
        <span className="mono trigger__label trigger__label--strong">
          {activeModel || "Loading…"}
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
            <div className="dropdown__section-label">Installed models</div>
            <div className="dropdown__scroll dropdown__scroll--lg">
              {installedModels.length === 0 ? (
                <div className="dropdown__empty">No models installed</div>
              ) : (
                installedModels.map((m: any) => {
                  const isActive = activeModel === m.display_name;
                  const sizeGB = m.installed_size_bytes
                    ? `${(m.installed_size_bytes / 1073741824).toFixed(1)} GB`
                    : m.approximate_size_gb
                      ? `${m.approximate_size_gb} GB`
                      : "";
                  const roles = (m.assigned_roles || []).join(", ");
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => {
                        onSelect(m.display_name);
                        setOpen(false);
                      }}
                      className={`dropdown__item dropdown__item--top-aligned${
                        isActive ? " dropdown__item--active" : ""
                      }`}
                    >
                      <div className="dropdown__item-stack">
                        <div
                          className={`mono${
                            isActive ? " text-strong" : " text-medium"
                          }`}
                        >
                          {m.display_name}
                        </div>
                        {roles && (
                          <div className="mono text-2xs text-muted dropdown__item-sub">
                            {roles}
                          </div>
                        )}
                      </div>
                      {sizeGB && <span className="dropdown__item-meta">{sizeGB}</span>}
                    </button>
                  );
                })
              )}
            </div>
            <div className="dropdown__divider" />
            <button
              type="button"
              className="dropdown__item"
              onClick={() => {
                onManage();
                setOpen(false);
              }}
            >
              <Database size={14} />
              <span>Manage models…</span>
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
