/* ═══════════════════════════════════════════════════════════════════════════
   CrossDeviceConflictModal — Phase Cx-C
   ═══════════════════════════════════════════════════════════════════════════
   Surfaces when /api/cross_device returns a `conflict` payload — same
   thread modified on two devices. The user picks one of three resolutions:

     1. Use this device  — keep local descriptor verbatim.
     2. Use other device — adopt the remote descriptor verbatim.
     3. Merge selectively — calls /api/cross_device/conflict/resolve with
        pick=merge; the engine returns the merged descriptor and any
        unresolvable field-level conflicts (e.g. workspace differs).

   The modal does NOT mutate state on the backend by itself — it just
   reports the chosen resolution back to the caller, which is responsible
   for applying it (typically by re-syncing or updating the thread).
   ═══════════════════════════════════════════════════════════════════════════ */

import React, { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  X,
  GitMerge,
  Monitor,
  Cloud,
  Check,
  AlertTriangle,
  FileText,
} from "lucide-react";
import { CrossDeviceConflict, CrossDeviceMergeResult } from "../lib/types";
import { resolveCrossDeviceConflict } from "../lib/api";

export interface CrossDeviceConflictModalProps {
  open: boolean;
  conflict: CrossDeviceConflict | null;
  onClose: () => void;
  onResolved?: (
    pick: "local" | "other" | "merge",
    result: CrossDeviceMergeResult | null,
  ) => void;
}

export function CrossDeviceConflictModal({
  open,
  conflict,
  onClose,
  onResolved,
}: CrossDeviceConflictModalProps) {
  const [pickInFlight, setPickInFlight] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  React.useEffect(() => {
    if (open) setError(null);
  }, [open]);

  if (!conflict) return null;

  const submit = async (pick: "local" | "other" | "merge") => {
    setPickInFlight(pick);
    setError(null);
    try {
      const resp = await resolveCrossDeviceConflict(
        conflict.thread_id,
        pick,
        {
          files: conflict.local_files,
          workspace: "",
          actions: [],
          last_seen: conflict.local_time,
        },
        {
          files: conflict.other_files,
          workspace: "",
          actions: [],
          last_seen: conflict.other_time,
        },
      );
      if (resp.ok) {
        onResolved?.(pick, resp.data || null);
        onClose();
      } else {
        setError(resp.error || "resolve failed");
      }
    } finally {
      setPickInFlight(null);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <>
          <motion.div
            className="conflict-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) onClose();
            }}
          />
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Cross-device conflict"
            className="conflict-modal"
            initial={{ opacity: 0, scale: 0.96 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.96 }}
            transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
          >
            <header className="conflict-modal__header">
              <div className="conflict-modal__title">
                <AlertTriangle size={16} />
                <span>Cross-device conflict</span>
              </div>
              <button
                type="button"
                className="icon-btn icon-btn--circle"
                onClick={onClose}
                aria-label="Close conflict modal"
              >
                <X size={14} />
              </button>
            </header>

            <p className="conflict-modal__lede">
              {conflict.message ||
                "This thread has been modified on more than one device."}
            </p>

            <div className="conflict-modal__compare">
              <ComparePane
                title={`This device (${conflict.local_device})`}
                icon={<Monitor size={13} />}
                files={conflict.local_files}
                exclusive={diff(conflict.local_files, conflict.shared_files)}
                tone="local"
              />
              <ComparePane
                title={`Other device (${conflict.other_device})`}
                icon={<Cloud size={13} />}
                files={conflict.other_files}
                exclusive={diff(conflict.other_files, conflict.shared_files)}
                tone="other"
              />
            </div>

            {conflict.shared_files.length > 0 && (
              <div className="conflict-modal__shared">
                <span className="conflict-modal__shared-label">Shared:</span>{" "}
                {conflict.shared_files
                  .slice(0, 6)
                  .map((f) => f.split("/").pop() || f)
                  .join(", ")}
                {conflict.shared_files.length > 6 &&
                  ` +${conflict.shared_files.length - 6}`}
              </div>
            )}

            {error && (
              <div className="conflict-modal__error">
                <AlertTriangle size={12} /> {error}
              </div>
            )}

            <footer className="conflict-modal__actions">
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                onClick={() => submit("local")}
                disabled={pickInFlight !== null}
              >
                <Monitor size={12} /> Use this device
              </button>
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                onClick={() => submit("other")}
                disabled={pickInFlight !== null}
              >
                <Cloud size={12} /> Use other device
              </button>
              <button
                type="button"
                className="btn btn--primary btn--sm"
                onClick={() => submit("merge")}
                disabled={pickInFlight !== null}
              >
                <GitMerge size={12} />
                {pickInFlight === "merge" ? "Merging…" : "Merge selectively"}
              </button>
            </footer>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}

function diff(arr: string[], shared: string[]): string[] {
  const sharedSet = new Set(shared);
  return arr.filter((f) => !sharedSet.has(f));
}

interface ComparePaneProps {
  title: string;
  icon: React.ReactNode;
  files: string[];
  exclusive: string[];
  tone: "local" | "other";
}

function ComparePane({ title, icon, files, exclusive, tone }: ComparePaneProps) {
  return (
    <div className={`conflict-pane conflict-pane--${tone}`}>
      <div className="conflict-pane__title">
        {icon}
        <span>{title}</span>
        <span className="conflict-pane__count">{files.length}</span>
      </div>
      {exclusive.length === 0 ? (
        <div className="conflict-pane__empty">No unique files</div>
      ) : (
        <ul className="conflict-pane__list">
          {exclusive.slice(0, 8).map((f) => (
            <li key={f} className="conflict-pane__item">
              <FileText size={11} />{" "}
              <span className="conflict-pane__file" title={f}>
                {f.split("/").pop() || f}
              </span>
            </li>
          ))}
          {exclusive.length > 8 && (
            <li className="conflict-pane__more">
              +{exclusive.length - 8} more
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
