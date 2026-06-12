import React, { useState, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Sparkles,
  Cpu,
  Layers,
  ArrowRight,
  Check,
  Zap,
  LogIn,
  ShieldCheck,
} from "lucide-react";
import { getAuthStatus, startGoogleSignIn, AuthStatus } from "../lib/api";

interface Step {
  id: string;
  icon: React.ReactNode;
  title: string;
  body: string;
  /** True if this step has its own action button instead of plain Next. */
  custom?: boolean;
}

const STEPS: Step[] = [
  {
    id: "welcome",
    icon: <Sparkles size={24} />,
    title: "Welcome to Anion",
    body: "A persistent cognitive workspace. Threads of work, models, and memory — always one keystroke away.",
  },
  {
    id: "signin",
    icon: <ShieldCheck size={24} />,
    title: "Sign in with Google · optional",
    body: "Sign in to enable Drive push and personalised sync. Anion works fully without it — you can do this later from the top-right.",
    custom: true,
  },
  {
    id: "models",
    icon: <Cpu size={24} />,
    title: "Pick your AI",
    body: "Anion runs local-first, with optional Ollama Cloud models. Open the Models page to install one or assign a cloud model to a role.",
  },
  {
    id: "workspace",
    icon: <Layers size={24} />,
    title: "Choose a workspace",
    body: "Workspaces isolate context — code projects, writing, research. Anion learns the threads inside each.",
  },
  {
    id: "ready",
    icon: <Zap size={24} />,
    title: "Your brain is awake",
    body: "Open or edit files and Anion starts grouping work into threads automatically. Press ? at any time for shortcuts.",
  },
];

interface Props {
  open: boolean;
  onComplete: () => void;
}

export function FirstRunCinematic({ open, onComplete }: Props) {
  const [step, setStep] = useState(0);
  const [auth, setAuth] = useState<AuthStatus>({ signed_in: false, client_configured: false });
  const [signinPending, setSigninPending] = useState(false);

  useEffect(() => {
    if (!open) return;
    getAuthStatus().then(setAuth);
  }, [open]);

  // While the user is in the OAuth tab, poll briefly.
  useEffect(() => {
    if (!open || !signinPending) return;
    const id = window.setInterval(async () => {
      const s = await getAuthStatus();
      setAuth(s);
      if (s.signed_in) setSigninPending(false);
    }, 3000);
    return () => window.clearInterval(id);
  }, [open, signinPending]);

  const handleSignIn = async () => {
    const r = await startGoogleSignIn();
    if (r.ok) {
      setSigninPending(true);
    } else {
      window.alert(`Sign-in unavailable: ${r.error || "client not configured"}`);
    }
  };

  if (!open) return null;

  const isLast = step === STEPS.length - 1;
  const current = STEPS[step];

  return (
    <div className="first-run-backdrop" role="dialog" aria-modal="true">
      <motion.div
        className="first-run-aura"
        initial={{ opacity: 0, scale: 0.4 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
        aria-hidden="true"
      />
      <motion.div
        className="first-run-card glass-panel"
        initial={{ opacity: 0, y: 24, scale: 0.96 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
      >
        <div className="first-run-card__progress">
          {STEPS.map((s, i) => (
            <span
              key={s.id}
              className={`first-run-dot${i <= step ? " first-run-dot--active" : ""}`}
              aria-hidden="true"
            />
          ))}
        </div>

        <AnimatePresence mode="wait">
          <motion.div
            key={current.id}
            className="first-run-step"
            initial={{ opacity: 0, x: 16 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -16 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="first-run-step__icon" aria-hidden="true">
              {current.icon}
            </div>
            <h1 className="first-run-step__title">{current.title}</h1>
            <p className="first-run-step__body">{current.body}</p>
            {current.id === "signin" && (
              <div style={{ marginTop: 16, display: "flex", flexDirection: "column", alignItems: "center", gap: 10 }}>
                {auth.signed_in ? (
                  <div style={{
                    padding: "10px 18px", borderRadius: 999,
                    background: "rgba(34,197,94,0.15)",
                    color: "#86efac", fontSize: 13, fontWeight: 600,
                    display: "inline-flex", alignItems: "center", gap: 8,
                  }}>
                    <Check size={14} /> Signed in as {auth.email || auth.name || "Google account"}
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={handleSignIn}
                    disabled={signinPending || !auth.client_configured}
                    style={{
                      display: "inline-flex", alignItems: "center", gap: 8,
                      padding: "10px 22px", borderRadius: 999,
                      background: signinPending
                        ? "rgba(56,189,248,0.18)"
                        : auth.client_configured
                          ? "linear-gradient(135deg,#38bdf8,#a855f7)"
                          : "rgba(255,255,255,0.06)",
                      color: auth.client_configured && !signinPending ? "#0a0f19" : "var(--color-text-muted)",
                      border: "none", fontWeight: 700, fontSize: 13,
                      cursor: signinPending || !auth.client_configured ? "default" : "pointer",
                    }}
                  >
                    <LogIn size={14} />
                    {signinPending
                      ? "Waiting for browser…"
                      : auth.client_configured
                        ? "Sign in with Google"
                        : "Sign-in not configured in this build"}
                  </button>
                )}
                <span style={{ fontSize: 11, color: "var(--color-text-muted)" }}>
                  Optional · advised. You can sign in later from the top-right.
                </span>
              </div>
            )}
          </motion.div>
        </AnimatePresence>

        <div className="first-run-card__actions">
          <button
            type="button"
            className="btn btn--ghost"
            onClick={onComplete}
          >
            Skip
          </button>
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => {
              if (isLast) onComplete();
              else setStep((s) => Math.min(s + 1, STEPS.length - 1));
            }}
          >
            {isLast ? (
              <>
                <Check size={14} /> Get started
              </>
            ) : current.id === "signin" ? (
              <>
                {auth.signed_in ? "Continue" : "Skip for now"} <ArrowRight size={14} />
              </>
            ) : (
              <>
                Next <ArrowRight size={14} />
              </>
            )}
          </button>
        </div>
      </motion.div>
    </div>
  );
}
