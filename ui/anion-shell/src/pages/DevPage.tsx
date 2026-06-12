import React, { useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  Sparkles,
  Inbox,
  AlertTriangle,
  Search as SearchIcon,
} from "lucide-react";
import { StatusDot } from "../components/StatusDot";
import { EmptyState } from "../components/EmptyState";
import { HoverPeek } from "../components/HoverPeek";
import { AmbientRibbon } from "../components/AmbientRibbon";
import { ContextualCommandBar } from "../components/ContextualCommandBar";
import { useFirstRun } from "../hooks/useViewState";
import { flash, spark, pulseDot } from "../lib/feedback";
import { notify } from "../hooks/useNotifications";
import { useDensity } from "../hooks/useDensity";
import { useTheme } from "../hooks/useTheme";

/**
 * /dev — internal component story. One screen, every primitive.
 * Replaces the need for Storybook in dev mode.
 */
export function DevPage() {
  const flashRef = useRef<HTMLDivElement>(null);
  const pulseRef = useRef<HTMLButtonElement>(null);
  const [demoNumber, setDemoNumber] = useState(0);
  const { reset: resetFirstRun } = useFirstRun();
  const { density, setDensity } = useDensity();
  const { mode, variant, setMode, setVariant } = useTheme();

  return (
    <div className="dev-page">
      <header className="dev-page__hero">
        <h1 className="section-title">Component Story</h1>
        <p className="dev-page__lede">
          Every primitive in one place. Use this surface to iterate on tokens,
          spacing, and motion without round-tripping through every page.
        </p>
      </header>

      {/* Theme + density */}
      <Section title="Theme & Density">
        <div className="dev-row">
          <span className="text-muted text-sm">Mode</span>
          {(["auto", "dark", "light"] as const).map((m) => (
            <button
              key={m}
              type="button"
              className={`btn btn--sm ${mode === m ? "btn--primary" : "btn--secondary"}`}
              onClick={() => setMode(m)}
            >
              {m}
            </button>
          ))}
        </div>
        <div className="dev-row">
          <span className="text-muted text-sm">Variant</span>
          {(["default", "oled-pure", "paper"] as const).map((v) => (
            <button
              key={v}
              type="button"
              className={`btn btn--sm ${variant === v ? "btn--primary" : "btn--secondary"}`}
              onClick={() => setVariant(v)}
            >
              {v}
            </button>
          ))}
        </div>
        <div className="dev-row">
          <span className="text-muted text-sm">Density</span>
          {(["comfortable", "compact", "cozy"] as const).map((d) => (
            <button
              key={d}
              type="button"
              className={`btn btn--sm ${density === d ? "btn--primary" : "btn--secondary"}`}
              onClick={() => setDensity(d)}
            >
              {d}
            </button>
          ))}
        </div>
      </Section>

      {/* Buttons */}
      <Section title="Buttons">
        <div className="dev-row">
          <button className="btn btn--primary">Primary</button>
          <button className="btn btn--secondary">Secondary</button>
          <button className="btn btn--ghost">Ghost</button>
          <button className="btn btn--accent-soft">Accent soft</button>
          <button className="btn btn--primary btn--sm">Small</button>
          <button className="btn btn--primary btn--lg">Large</button>
          <button className="btn btn--secondary" disabled>
            Disabled
          </button>
        </div>
      </Section>

      {/* Status dots */}
      <Section title="Status indicators">
        <div className="dev-row">
          <StatusDot kind="active" label="Active" />
          <StatusDot kind="warning" label="Throttled" />
          <StatusDot kind="error" label="Error" />
          <StatusDot kind="info" label="Sync" />
          <StatusDot kind="idle" label="Idle" />
        </div>
      </Section>

      {/* Pills */}
      <Section title="Pills">
        <div className="dev-row">
          <span className="pill">Default</span>
          <span className="pill pill--accent">Accent</span>
          <span className="pill pill--healthy">Healthy</span>
          <span className="pill pill--warning">Warning</span>
          <span className="pill pill--error">Error</span>
          <span className="pill pill--info">Info</span>
          <span className="pill pill--active">Active</span>
        </div>
      </Section>

      {/* Empty states */}
      <Section title="Empty states">
        <div className="dev-grid">
          <EmptyState
            kind="first-time"
            title="Welcome"
            body="Open or edit a file to bootstrap your first thread."
            action={{ label: "Get started", onClick: () => {} }}
          />
          <EmptyState
            kind="no-results"
            title="No matches"
            body="Try a broader query, or remove a filter."
          />
          <EmptyState
            kind="empty"
            title="No threads"
            body="Threads are created automatically from your work."
          />
          <EmptyState
            kind="error"
            title="Something went wrong"
            body="The daemon could not be reached."
            action={{
              label: "Retry",
              onClick: () => notify({ kind: "info", title: "Retry triggered" }),
              variant: "secondary",
            }}
          />
        </div>
      </Section>

      {/* Feedback */}
      <Section title="Micro-feedback">
        <div className="dev-row">
          <div ref={flashRef} className="dev-feedback-target">
            Flash target
          </div>
          <button
            className="btn btn--primary btn--sm"
            onClick={() => flash(flashRef.current, "success")}
          >
            Flash success
          </button>
          <button
            className="btn btn--secondary btn--sm"
            onClick={() => flash(flashRef.current, "error")}
          >
            Flash error
          </button>
          <button
            className="btn btn--secondary btn--sm"
            onClick={(e) => spark(e.clientX, e.clientY)}
          >
            Spark at cursor
          </button>
          <button
            ref={pulseRef}
            className="btn btn--accent-soft btn--sm"
            onClick={() => pulseDot(pulseRef.current)}
          >
            Pulse me
          </button>
          <button
            className="btn btn--ghost btn--sm"
            onClick={() => {
              setDemoNumber((n) => n + 1);
              notify({
                kind: "info",
                title: "Demo notification",
                body: `Triggered ${demoNumber + 1} time(s)`,
              });
            }}
          >
            Push notification
          </button>
        </div>
      </Section>

      {/* Hover peek */}
      <Section title="Hover Peek (hold ⌥/Alt)">
        <div className="dev-row">
          <HoverPeek
            preview={
              <div className="dev-peek-content">
                <strong>Thread: refactor inline styles</strong>
                <p className="text-muted text-sm">
                  Last edit 4m ago · 3 files · `App.tsx`, `tokens.css`,
                  `components.css`
                </p>
              </div>
            }
          >
            <span className="card dev-peek-trigger">
              <SearchIcon size={14} /> Hover me with Alt
            </span>
          </HoverPeek>
        </div>
      </Section>

      {/* Ambient ribbon */}
      <Section title="Ambient ribbon">
        <div className="dev-stack">
          <AmbientRibbon mode="thinking" label="Thinking" />
          <AmbientRibbon mode="idle" label="Idle" />
          <AmbientRibbon mode="throttled" label="Throttled" />
          <AmbientRibbon mode="error" label="Error" />
        </div>
      </Section>

      {/* Contextual bar */}
      <Section title="Contextual command bar">
        <div className="dev-stack">
          <ContextualCommandBar view="focus" />
          <ContextualCommandBar view="continue" />
          <ContextualCommandBar view="models" />
        </div>
      </Section>

      {/* First-run reset */}
      <Section title="First-run cinematic">
        <div className="dev-row">
          <button
            type="button"
            className="btn btn--secondary btn--sm"
            onClick={() => {
              resetFirstRun();
              notify({
                kind: "info",
                title: "First-run reset",
                body: "Reload to see the cinematic again.",
              });
            }}
          >
            <Sparkles size={12} />
            Reset first-run flag
          </button>
        </div>
      </Section>

      {/* Skeleton */}
      <Section title="Skeleton loaders">
        <div className="dev-stack" style={{ maxWidth: 360 }}>
          <span className="skeleton skeleton--title" />
          <span className="skeleton skeleton--text" />
          <span className="skeleton skeleton--text" />
          <span className="skeleton skeleton--block" />
        </div>
      </Section>

      {/* Iconography */}
      <Section title="Iconography sample">
        <div className="dev-row">
          <Sparkles size={16} />
          <Inbox size={16} />
          <AlertTriangle size={16} />
          <SearchIcon size={16} />
        </div>
      </Section>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <motion.section
      className="dev-section"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
    >
      <h2 className="section-label">{title}</h2>
      {children}
    </motion.section>
  );
}
