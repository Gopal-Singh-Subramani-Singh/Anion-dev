import React, { useEffect, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Pencil, Plus, RotateCcw, Check, ChevronDown } from "lucide-react";
import { AriaVoicePanel } from "../components/aria/AriaVoicePanel";
import { WidgetGrid } from "../components/aria/widgets/WidgetGrid";
import {
  useWidgetLayout,
  WIDGET_CATALOG,
  WidgetKind,
} from "../hooks/useWidgetLayout";
import { useClickOutside } from "../hooks/useClickOutside";
import type { AriaPhase } from "../hooks/useAriaConversation";

/**
 * AriaPage — immersive orb hero, scroll down for the dashboard.
 *
 *   ┌───────────────────────────────────────────────┐
 *   │ ARIA · dashboard               [⤢] [Edit]     │ ← sticky toolbar
 *   │                                               │
 *   │            [ HOLOGRAPHIC ORB ]                │ ← hero = full screen
 *   │                                               │
 *   │  voice composer                               │
 *   │                  ⌄ scroll                      │
 *   ├───────────────────────────────────────────────┤  ← fold
 *   │  widget grid (Greeting, Clock, Weather, …)    │
 *   └───────────────────────────────────────────────┘
 */
export function AriaPage() {
  const layout = useWidgetLayout();
  const [editing, setEditing] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const addRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  useClickOutside(addRef, () => setAddOpen(false), addOpen);

  // Smooth-scroll the widget grid into view (scroll hint / keyboard).
  const scrollToWidgets = () => {
    const el = scrollRef.current?.querySelector(".aria-dash__body");
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  // Theme-aware iframe param.
  const [, force] = useState(0);
  useEffect(() => {
    const obs = new MutationObserver(() => force((n) => n + 1));
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-theme"],
    });
    return () => obs.disconnect();
  }, []);
  const isLight = typeof document !== "undefined" &&
    document.documentElement.classList.contains("light-mode");
  const themeParam = isLight ? "light" : "dark";

  // postMessage phase changes from the voice panel into the iframe orb.
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const handlePhaseChange = (phase: AriaPhase, status: string, note: string) => {
    iframeRef.current?.contentWindow?.postMessage(
      { type: "aria-phase", phase, status, note },
      "*",
    );
  };
  // Lightweight per-frame audio level → orb (drives the reactive pulse/bloom).
  const handleAudioLevel = React.useCallback((level: number) => {
    iframeRef.current?.contentWindow?.postMessage(
      { type: "aria-level", level },
      "*",
    );
  }, []);
  // Ambient-sound preference → orb.
  const handleAmbient = React.useCallback((enabled: boolean) => {
    iframeRef.current?.contentWindow?.postMessage(
      { type: "aria-audio", enabled },
      "*",
    );
  }, []);

  // The orb is the page's centerpiece, so don't allow adding it as a widget.
  const presentKinds = new Set(layout.layout.map((w) => w.kind));
  const addable = WIDGET_CATALOG.filter(
    (c) => c.kind !== "orb" && !presentKinds.has(c.kind),
  );

  return (
    <div
      ref={scrollRef}
      className={`aria-dash${editing ? " aria-dash--editing" : ""}`}
    >
      <header className="aria-dash__toolbar">
        <div className="aria-dash__brand">
          <span className="aria-dash__brand-mark">ARIA</span>
          <span className="aria-dash__brand-sub">your dashboard</span>
        </div>

        <div className="aria-dash__toolbar-actions">
          {editing && (
            <div ref={addRef} className="aria-dash__add-anchor">
              <button
                type="button"
                className="btn btn--secondary btn--sm"
                onClick={() => setAddOpen((o) => !o)}
                disabled={addable.length === 0}
                aria-expanded={addOpen}
              >
                <Plus size={12} />
                Add widget
              </button>

              <AnimatePresence>
                {addOpen && addable.length > 0 && (
                  <motion.div
                    className="aria-dash__add-popover"
                    initial={{ opacity: 0, y: 6, scale: 0.97 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, y: 6, scale: 0.97 }}
                    transition={{ duration: 0.15 }}
                  >
                    {addable.map((entry) => (
                      <button
                        key={entry.kind}
                        type="button"
                        className="aria-dash__add-row"
                        onClick={() => {
                          layout.add(entry.kind as WidgetKind);
                          setAddOpen(false);
                        }}
                      >
                        <span className="aria-dash__add-row-title">{entry.label}</span>
                        <span className="aria-dash__add-row-desc">
                          {entry.description}
                        </span>
                      </button>
                    ))}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          )}

          {editing && (
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              onClick={() => {
                if (
                  window.confirm(
                    "Reset to default dashboard? Your custom layout will be lost.",
                  )
                ) {
                  layout.reset();
                }
              }}
              title="Reset to default layout"
            >
              <RotateCcw size={12} />
              Reset
            </button>
          )}

          <button
            type="button"
            className={`btn btn--sm ${editing ? "btn--primary" : "btn--secondary"}`}
            onClick={() => setEditing((e) => !e)}
            aria-pressed={editing}
            title={editing ? "Done editing" : "Edit dashboard"}
          >
            {editing ? <Check size={12} /> : <Pencil size={12} />}
            {editing ? "Done" : "Edit"}
          </button>
        </div>
      </header>

      {/* ─── Hero: full-screen orb + voice composer ─── */}
      <section className="aria-dash__hero">
        <div className="aria-dash__orb">
          <iframe
            ref={iframeRef}
            key={themeParam}
            src={`/aria_face.html?theme=${themeParam}&compact=1`}
            title="ARIA — Holographic Interface"
            className="aria-dash__orb-iframe"
            allow="autoplay"
          />
        </div>

        {/* Voice composer — pushes orb phase into the iframe */}
        <div className="aria-dash__voice">
          <AriaVoicePanel onPhaseChange={handlePhaseChange} onAudioLevel={handleAudioLevel} onAmbientChange={handleAmbient} />
        </div>

        {/* Scroll-for-widgets hint */}
        <button
          type="button"
          className="aria-dash__scroll-hint"
          onClick={scrollToWidgets}
          aria-label="Scroll to widgets"
          title="Scroll to your widgets"
        >
          <span>Dashboard</span>
          <ChevronDown size={16} />
        </button>
      </section>

      {/* ─── Widget grid (below the fold) ─── */}
      <main className="aria-dash__body">
        <WidgetGrid layout={layout} editing={editing} />
      </main>
    </div>
  );
}
