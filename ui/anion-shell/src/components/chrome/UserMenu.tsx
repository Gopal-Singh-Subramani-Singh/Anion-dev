import React, { useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { User, LogOut, Command, Keyboard, Radar, Maximize, Sun, Moon, Database, Cloud, CloudOff } from "lucide-react";
import { useAuth } from "../../contexts/AuthContext";
import { signOut, signInWithGoogle } from "../../lib/firebase";
import { useClickOutside } from "../../hooks/useClickOutside";
import { useTheme } from "../../hooks/useTheme";
import { useDensity } from "../../hooks/useDensity";
import { PomodoroWidget } from "../PomodoroWidget";
import { MediaWidget } from "../MediaWidget";

interface UserMenuProps {
  onOpenPalette: () => void;
  onOpenHelp: () => void;
  onOpenDevices: () => void;
  onManageModels: () => void;
}

export function UserMenu({
  onOpenPalette,
  onOpenHelp,
  onOpenDevices,
  onManageModels,
}: UserMenuProps) {
  const { currentUser, syncStatus } = useAuth();
  const { theme, mode, toggle: toggleTheme } = useTheme();
  const { cycle: cycleDensity } = useDensity();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useClickOutside(ref, () => setOpen(false), open);

  const handleSignOut = async () => {
    if (!window.confirm("Are you sure you want to sign out?")) return;
    try {
      await signOut();
    } catch (err) {
      console.error(err);
    }
  };

  const initial = currentUser?.displayName?.[0]?.toUpperCase() || currentUser?.email?.[0]?.toUpperCase() || "?";
  const themeIcon = mode === "auto" ? <Sun size={14} /> : theme === "dark" ? <Sun size={14} /> : <Moon size={14} />;

  return (
    <div ref={ref} style={{ position: "relative" }}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        title={currentUser?.email || "Account"}
        style={{
          display: "flex", alignItems: "center", justifyContent: "center",
          width: 32, height: 32, borderRadius: "50%",
          padding: 0,
          background: "transparent",
          border: open ? "2px solid var(--color-accent-primary)" : "2px solid transparent",
          cursor: "pointer",
          transition: "all 0.2s ease",
          overflow: "hidden"
        }}
      >
        {currentUser?.photoURL ? (
          <img src={currentUser.photoURL} alt="Profile" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        ) : (
          <div style={{
            width: "100%", height: "100%",
            background: "linear-gradient(135deg, var(--color-accent-primary), var(--color-accent-hover))",
            color: "#ffffff", display: "flex", alignItems: "center", justifyContent: "center",
            fontWeight: 600, fontSize: 14
          }}>
            {initial}
          </div>
        )}
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -4, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -4, scale: 0.95 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
            style={{
              position: "absolute", top: "calc(100% + 8px)", right: 0, zIndex: 100,
              minWidth: 260,
              background: "var(--color-bg-surface-glass)",
              backdropFilter: "blur(24px) saturate(180%)",
              WebkitBackdropFilter: "blur(24px) saturate(180%)",
              border: "1px solid var(--color-border-strong)",
              borderRadius: 16, padding: 8,
              boxShadow: "var(--shadow-overlay)",
            }}
            role="menu"
          >
            <div style={{ padding: "8px 12px 12px", borderBottom: "1px solid var(--color-border-subtle)", marginBottom: 8 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 14, fontWeight: 600, color: "var(--color-text-primary)" }}>
                {currentUser?.photoURL ? (
                  <img src={currentUser.photoURL} alt="" style={{ width: 24, height: 24, borderRadius: "50%" }} />
                ) : <User size={14} />}
                {currentUser ? (currentUser.displayName || "Signed in") : "Not signed in"}
              </div>
              {currentUser?.email && (
                <div style={{ fontSize: 12, color: "var(--color-text-muted)", marginTop: 4, wordBreak: "break-all" }}>
                  {currentUser.email}
                </div>
              )}
              {currentUser && (
                <div style={{
                  display: "flex", alignItems: "center", gap: 6,
                  fontSize: 11, marginTop: 6, padding: "4px 8px",
                  borderRadius: 6,
                  background: syncStatus === "synced" ? "rgba(34,197,94,0.1)" : syncStatus === "error" ? "rgba(239,68,68,0.1)" : "rgba(157,141,249,0.1)",
                  color: syncStatus === "synced" ? "#22c55e" : syncStatus === "error" ? "#ef4444" : "var(--color-text-muted)",
                }}>
                  {syncStatus === "synced" ? <Cloud size={12} /> : syncStatus === "error" ? <CloudOff size={12} /> : <Cloud size={12} />}
                  {syncStatus === "synced" ? "Cloud Sync Active" : syncStatus === "syncing" ? "Syncing…" : syncStatus === "error" ? "Sync Error" : "Not synced"}
                </div>
              )}
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 8, padding: "4px 8px 8px" }}>
              <div style={{
                fontFamily: "var(--font-mono)",
                fontSize: 10,
                fontWeight: 700,
                color: "var(--color-text-muted)",
                textTransform: "uppercase",
                letterSpacing: "1.2px",
                padding: "0 4px",
              }}>
                Productivity
              </div>
              <PomodoroWidget alwaysShow />
              <MediaWidget alwaysShow />
            </div>

            <div style={{ margin: "4px 0", height: 1, background: "var(--color-border-subtle)" }} />

            <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
              <MenuItem icon={<Command size={14} />} label="Command Palette" shortcut="⌘K" onClick={() => { onOpenPalette(); setOpen(false); }} />
              <MenuItem icon={<Database size={14} />} label="Manage Models" onClick={() => { onManageModels(); setOpen(false); }} />
              <MenuItem icon={<Radar size={14} />} label="Devices & Sync" onClick={() => { onOpenDevices(); setOpen(false); }} />
              <MenuItem icon={themeIcon} label={`Theme: ${mode}`} onClick={toggleTheme} />
              <MenuItem icon={<Maximize size={14} />} label="Toggle Density" onClick={cycleDensity} />
              <MenuItem icon={<Keyboard size={14} />} label="Keyboard Shortcuts" shortcut="?" onClick={() => { onOpenHelp(); setOpen(false); }} />
            </div>

            <div style={{ margin: "8px 0", height: 1, background: "var(--color-border-subtle)" }} />

            {currentUser ? (
              <MenuItem icon={<LogOut size={14} />} label="Sign out" onClick={() => { handleSignOut(); setOpen(false); }} color="#ef4444" />
            ) : (
              <MenuItem icon={<User size={14} />} label="Sign in" onClick={async () => {
                setOpen(false);
                try {
                  await signInWithGoogle();
                } catch (err) {
                  console.error(err);
                }
              }} />
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function MenuItem({ icon, label, shortcut, onClick, color = "var(--color-text-primary)" }: { icon: React.ReactNode, label: string, shortcut?: string, onClick: () => void, color?: string }) {
  return (
    <button
      onClick={onClick}
      style={{
        display: "flex", alignItems: "center", justifyContent: "space-between",
        width: "100%", padding: "8px 12px", borderRadius: 8, border: "none",
        background: "transparent", color, cursor: "pointer",
        fontSize: 13, transition: "background 0.24s var(--ease-out)"
      }}
      onMouseEnter={(e) => e.currentTarget.style.background = "var(--color-bg-card-hover)"}
      onMouseLeave={(e) => e.currentTarget.style.background = "transparent"}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <span style={{ opacity: 0.8 }}>{icon}</span>
        <span>{label}</span>
      </div>
      {shortcut && <span style={{ fontSize: 11, color: "var(--color-text-muted)", background: "var(--color-bg-card)", padding: "2px 6px", borderRadius: 4, border: "1px solid var(--color-border-subtle)" }}>{shortcut}</span>}
    </button>
  );
}
