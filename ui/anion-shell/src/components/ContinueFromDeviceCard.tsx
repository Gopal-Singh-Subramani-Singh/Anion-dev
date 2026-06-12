/* ═══════════════════════════════════════════════════════════════════════════
   ContinueFromDeviceCard — Phase Cx-D CTA upgrade
   ═══════════════════════════════════════════════════════════════════════════
   Renders when the bridge's /api/cross_device endpoint reports a
   `resume` payload with confidence above the engine's gate. Replaces
   the old single-line crossDeviceHint string with a real card that has
   a primary "Continue here" button. Dismissible per session.

   The card is *layout-defensive*: width 100%, no fixed sizes, no margins
   that would push the rest of the page. CurrentWorkPanel mounts it
   above the existing signal row.
   ═══════════════════════════════════════════════════════════════════════════ */

import React, { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Cloud, ArrowRight, X, FileText } from "lucide-react";
import { CrossDeviceResume } from "../lib/types";

export interface ContinueFromDeviceCardProps {
  resume: CrossDeviceResume | null;
  onContinue?: (resume: CrossDeviceResume) => void;
  onDismiss?: () => void;
}

export function ContinueFromDeviceCard({
  resume,
  onContinue,
  onDismiss,
}: ContinueFromDeviceCardProps) {
  const [dismissed, setDismissed] = useState(false);

  if (!resume || dismissed) return null;
  // Engine already gates by confidence ≥ 0.65 — but defend regardless.
  if ((resume.confidence ?? 0) < 0.5) return null;

  const handleDismiss = () => {
    setDismissed(true);
    onDismiss?.();
  };

  const handleContinue = () => {
    onContinue?.(resume);
  };

  const fileSummary =
    resume.files && resume.files.length > 0
      ? resume.files
          .slice(0, 3)
          .map((f) => f.split("/").pop() || f)
          .join(" · ")
      : "";

  return (
    <AnimatePresence>
      <motion.div
        className="continue-from-device"
        initial={{ opacity: 0, y: -8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }}
        transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
        role="region"
        aria-label="Continue work from another device"
      >
        <div className="continue-from-device__icon">
          <Cloud size={18} />
        </div>
        <div className="continue-from-device__body">
          <div className="continue-from-device__headline">
            {resume.message || `Continue from ${resume.device}?`}
          </div>
          {(fileSummary || resume.thread) && (
            <div className="continue-from-device__sub">
              {resume.thread && (
                <span className="continue-from-device__thread">
                  {resume.thread}
                </span>
              )}
              {fileSummary && (
                <span className="continue-from-device__files">
                  <FileText size={11} /> {fileSummary}
                  {resume.files.length > 3 && (
                    <span className="continue-from-device__file-extra">
                      +{resume.files.length - 3}
                    </span>
                  )}
                </span>
              )}
              <span className="continue-from-device__time">
                {resume.time_ago}
              </span>
            </div>
          )}
        </div>
        <div className="continue-from-device__actions">
          <button
            type="button"
            className="btn btn--primary btn--sm"
            onClick={handleContinue}
          >
            Continue here <ArrowRight size={12} />
          </button>
          <button
            type="button"
            className="icon-btn icon-btn--circle"
            aria-label="Dismiss"
            onClick={handleDismiss}
          >
            <X size={12} />
          </button>
        </div>
      </motion.div>
    </AnimatePresence>
  );
}
