import React, { useEffect, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { LogIn, User, LogOut, ChevronDown, Cloud } from "lucide-react";
import {
  getAuthStatus, startGoogleSignIn, googleSignOut, AuthStatus,
} from "../../lib/api";
import { useClickOutside } from "../../hooks/useClickOutside";

interface Props {
  /** Optional callback when sign-in completes successfully. */
  onSignedIn?: (status: AuthStatus) => void;
}

/**
 * Compact NavBar chip:
 *   - Signed-out: "Sign in" pill that opens the Google flow.
 *   - Signed-in:  avatar + dropdown with profile / sign out.
 *
 * Sign-in is optional — chip only nudges the user, never blocks them.
 */
export function SignInChip({ onSignedIn }: Props) {
  const [status, setStatus] = useState<AuthStatus>({ signed_in: false, client_configured: false });
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const popRef = useRef<HTMLDivElement>(null);
  useClickOutside(popRef, () => setOpen(false), open);

  const refresh = async () => {
    const s = await getAuthStatus();
    setStatus(s);
    if (s.signed_in && onSignedIn) onSignedIn(s);
  };

  useEffect(() => { refresh(); }, []);

  // After the user clicks Sign in, the bridge serves the OAuth callback
  // and the user comes back. We poll briefly so the chip flips to the
  // signed-in state without a manual refresh.
  useEffect(() => {
    if (!busy) return;
    const id = window.setInterval(refresh, 3500);
    return () => window.clearInterval(id);
  }, [busy]);

  const onSignIn = async () => {
    setBusy(true);
    const r = await startGoogleSignIn();
    if (!r.ok) {
      setBusy(false);
      // Show a one-line inline hint via title attribute fallback.
      // (Toasts live elsewhere; chip stays minimal.)
      console.warn("[anion] sign-in failed:", r.error);
      window.alert(`Sign-in unavailable: ${r.error}`);
    }
    // Otherwise the polling effect picks up the signed-in state.
  };

  const onSignOut = async () => {
    setOpen(false);
    await googleSignOut();
    setBusy(false);
    refresh();
  };

  if (!status.signed_in) {
    return (
      <button
        type="button"
        onClick={onSignIn}
        title={
          status.client_configured
            ? "Sign in with Google (optional). Enables Drive push and personalised sync."
            : "Google sign-in is not configured in this build. Set ANION_GOOGLE_CLIENT_ID."
        }
        disabled={!status.client_configured && !busy}
        style={{
          display: "flex", alignItems: "center", gap: 6,
          padding: "5px 12px", borderRadius: 999,
          background: busy
            ? "rgba(56,189,248,0.18)"
            : status.client_configured
              ? "rgba(255,255,255,0.06)"
              : "rgba(255,255,255,0.03)",
          color: status.client_configured
            ? "var(--color-text-secondary)"
            : "var(--color-text-muted)",
          border: "1px solid rgba(255,255,255,0.08)",
          fontSize: 11, fontWeight: 600, cursor: status.client_configured ? "pointer" : "not-allowed",
          transition: "all 0.18s ease",
        }}
      >
        <LogIn size={12} />
        {busy ? "Waiting…" : "Sign in"}
        {!status.client_configured && (
          <span style={{ fontSize: 9, opacity: 0.6, marginLeft: 4 }}>(optional)</span>
        )}
      </button>
    );
  }

  // Signed-in chip with dropdown
  const initial = (status.name || status.email || "?").trim()[0]?.toUpperCase() ?? "?";
  return (
    <div ref={popRef} style={{ position: "relative" }}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        title={status.email}
        style={{
          display: "flex", alignItems: "center", gap: 8,
          padding: "4px 10px 4px 4px", borderRadius: 999,
          background: open ? "rgba(56,189,248,0.18)" : "rgba(255,255,255,0.05)",
          border: "1px solid rgba(56,189,248,0.25)",
          color: "var(--color-text-primary)",
          fontSize: 11, fontWeight: 600, cursor: "pointer",
        }}
      >
        {status.picture ? (
          <img src={status.picture} alt=""
               style={{ width: 22, height: 22, borderRadius: "50%", objectFit: "cover" }} />
        ) : (
          <span style={{
            display: "inline-flex", alignItems: "center", justifyContent: "center",
            width: 22, height: 22, borderRadius: "50%",
            background: "linear-gradient(135deg,#38bdf8,#a855f7)", color: "#0a0f19",
            fontWeight: 800, fontSize: 11,
          }}>{initial}</span>
        )}
        <span style={{ maxWidth: 140, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {status.name || status.email || "Account"}
        </span>
        <ChevronDown size={11} style={{ opacity: 0.6 }} />
      </button>
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.14, ease: [0.16, 1, 0.3, 1] }}
            style={{
              position: "absolute", top: "calc(100% + 6px)", right: 0, zIndex: 50,
              minWidth: 240,
              background: "var(--color-bg-elevated)",
              border: "1px solid var(--color-border-subtle)",
              borderRadius: 12, padding: 8,
              boxShadow: "0 18px 40px rgba(0,0,0,0.4)",
            }}
            role="menu"
          >
            <div style={{ padding: "8px 12px 12px", borderBottom: "1px solid var(--color-border-subtle)", marginBottom: 6 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, fontWeight: 700, color: "var(--color-text-primary)" }}>
                <User size={12} /> {status.name || "Signed in"}
              </div>
              <div style={{ fontSize: 11, color: "var(--color-text-muted)", marginTop: 4, wordBreak: "break-all" }}>
                {status.email}
              </div>
              {status.scopes && status.scopes.length > 0 && (
                <div style={{ marginTop: 6, fontSize: 10, color: "var(--color-text-muted)", display: "flex", alignItems: "center", gap: 4 }}>
                  <Cloud size={10} /> Drive: appData scope
                </div>
              )}
            </div>
            <button
              onClick={onSignOut}
              style={{
                display: "flex", alignItems: "center", gap: 8,
                width: "100%", textAlign: "left",
                padding: "8px 12px", borderRadius: 8, border: "none",
                background: "transparent", color: "var(--color-text-secondary)",
                fontSize: 12, cursor: "pointer",
              }}
            >
              <LogOut size={12} /> Sign out
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
