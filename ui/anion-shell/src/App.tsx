import React, { useEffect, useState, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Sun, Moon, Command, Radar, Keyboard, MoreHorizontal } from "lucide-react";

import { ViewMode } from "./lib/types";
import {
  getCrossDevice,
  getAvailableModels,
  getCrossDeviceEnvelope,
  getWorkspaces,
  switchWorkspace as apiSwitchWorkspace,
  createWorkspace as apiCreateWorkspace,
  WorkspaceRecord,
  API_BASE,
} from "./lib/api";

import { useThreads } from "./hooks/useThreads";
import { useGoals } from "./hooks/useGoals";
import { useContinuity } from "./hooks/useContinuity";
import { usePolling } from "./hooks/usePolling";
import { useTheme } from "./hooks/useTheme";
import { useDensity } from "./hooks/useDensity";
import { useFirstRun, useViewState } from "./hooks/useViewState";
import { useReducedMotion } from "./lib/feedback";

import { CurrentWorkPanel } from "./components/CurrentWorkPanel";
import { SemanticDock } from "./components/SemanticDock";
import { FocusPage } from "./pages/FocusPage";
import { ContinuePage } from "./pages/ContinuePage";
import { ExplorePage } from "./pages/ExplorePage";
import { ControlPage } from "./pages/ControlPage";
import { BrainPage } from "./pages/BrainPage";
import { ModelHubPage } from "./pages/ModelHubPage";
import { SmartHubPage } from "./pages/SmartHubPage";
import { ControlPlanePage } from "./pages/ControlPlanePage";
import { DevPage } from "./pages/DevPage";
import { AriaPage } from "./pages/AriaPage";

import { AdvancedResourceMonitor } from "./components/AdvancedResourceMonitor";
import { PomodoroWidget } from "./components/PomodoroWidget";
import { MediaWidget } from "./components/MediaWidget";
import { CommandPalette } from "./components/CommandPalette";
import { DevicesPanel } from "./components/DevicesPanel";
import { ContinueFromDeviceCard } from "./components/ContinueFromDeviceCard";
import { CrossDeviceConflictModal } from "./components/CrossDeviceConflictModal";
import { AwarenessToast } from "./components/AwarenessToast";

// New chrome
import { NavBar, NAV_WORKSPACE, NAV_SYSTEM } from "./components/chrome/NavBar";
import { WorkspaceSwitcher } from "./components/chrome/WorkspaceSwitcher";
import { UserMenu } from "./components/chrome/UserMenu";
import { ErrorBoundary } from "./components/chrome/ErrorBoundary";

// New surfaces
import { AmbientRibbon, AmbientMode } from "./components/AmbientRibbon";
import { NotificationCenter } from "./components/NotificationCenter";
import { KeyboardHelpOverlay } from "./components/KeyboardHelpOverlay";
import { ContextualCommandBar } from "./components/ContextualCommandBar";
import { FirstRunCinematic } from "./components/FirstRunCinematic";

import {
  CrossDeviceState,
  CrossDeviceEnvelope,
} from "./lib/types";

// ─────────────────────────────────────────────────────────
// Page transitions — directional based on tab order.
// ─────────────────────────────────────────────────────────
const PAGE_ORDER: ViewMode[] = [
  ...NAV_WORKSPACE.map((n) => n.id),
  ...NAV_SYSTEM.map((n) => n.id),
];

function pageDirection(prev: ViewMode | null, next: ViewMode): 1 | -1 | 0 {
  if (!prev || prev === next) return 0;
  const a = PAGE_ORDER.indexOf(prev);
  const b = PAGE_ORDER.indexOf(next);
  if (a === -1 || b === -1) return 0;
  return b > a ? 1 : -1;
}

const buildPageVariants = (dir: 1 | -1 | 0, reducedMotion: boolean) => {
  if (reducedMotion) {
    return {
      initial: { opacity: 0 },
      animate: { opacity: 1, transition: { duration: 0.18 } },
      exit: { opacity: 0, transition: { duration: 0.12 } },
    };
  }
  const offset = dir === 0 ? 12 : 24 * dir;
  return {
    initial: { opacity: 0, x: offset, scale: 0.995, filter: "blur(4px)" },
    animate: {
      opacity: 1,
      x: 0,
      scale: 1,
      filter: "blur(0px)",
      transition: { duration: 0.34, ease: [0.16, 1, 0.3, 1] as [number, number, number, number] },
    },
    exit: {
      opacity: 0,
      x: -offset / 2,
      scale: 0.995,
      filter: "blur(2px)",
      transition: { duration: 0.18, ease: "easeOut" as const },
    },
  };
};

import { SignInPage } from "./pages/SignInPage";
import { useAuth } from "./contexts/AuthContext";

// ─────────────────────────────────────────────────────────
// App
// ─────────────────────────────────────────────────────────
export default function App() {
  const { currentUser } = useAuth();
  const { theme, mode, toggle: toggleTheme } = useTheme();
  const { cycle: cycleDensity } = useDensity();
  const reducedMotion = useReducedMotion();
  const firstRun = useFirstRun();

  // Responsive window width tracking
  const [windowWidth, setWindowWidth] = useState(window.innerWidth);
  useEffect(() => {
    const onResize = () => setWindowWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const isCompact = windowWidth < 1350;
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);

  // View state — persisted globally (not per workspace).
  // Default landing surface is the ARIA page (the orb hero + dashboard).
  const [view, setView] = useViewState<ViewMode>("active-view", "aria" as ViewMode, {
    workspaceId: "global",
  });
  const [prevView, setPrevView] = useState<ViewMode | null>(null);

  const navigate = useCallback(
    (next: ViewMode) => {
      setPrevView(view);
      setView(next);
    },
    [view, setView],
  );

  const { threads, activeThread } = useThreads();
  const { goals } = useGoals();
  const { entries: continuity } = useContinuity();

  const [crossDevice, setCrossDevice] = useState<CrossDeviceState | null>(null);
  const [cdEnvelope, setCdEnvelope] = useState<CrossDeviceEnvelope>({
    resume: null,
    ambient_label: null,
    conflict: null,
  });
  const [conflictDismissed, setConflictDismissed] = useState(false);
  const [resumeDismissed, setResumeDismissed] = useState(false);

  // Models
  const [installedModels, setInstalledModels] = useState<any[]>([]);
  const [activeModel, setActiveModel] = useState("");

  // Workspaces
  const [workspaces, setWorkspaces] = useState<WorkspaceRecord[]>([]);

  // Suggestion strip
  const [currentSuggestion, setCurrentSuggestion] = useState<string>("");

  // Overlays
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [devicesOpen, setDevicesOpen] = useState(false);

  // Ambient mode
  const [ambient, setAmbient] = useState<AmbientMode>("idle");

  // ─── Models ───
  useEffect(() => {
    getAvailableModels().then((data: any) => {
      const models = data?.models || [];
      const available = models.filter((m: any) => m.available);
      setInstalledModels(available);
      const primary = available.find(
        (m: any) => m.assigned_roles?.includes("primary_assistant") || m.is_active,
      );
      setActiveModel(primary?.display_name || available[0]?.display_name || "No model");
    });
  }, []);

  // ─── Workspaces ───
  const fetchWorkspaces = useCallback(async () => {
    const next = await getWorkspaces();
    setWorkspaces(next);
  }, []);
  usePolling(fetchWorkspaces, 10000);

  const handleSwitchWorkspace = useCallback(
    async (id: number) => {
      await apiSwitchWorkspace(id);
      fetchWorkspaces();
    },
    [fetchWorkspaces],
  );
  const handleCreateWorkspace = useCallback(
    async (name: string) => {
      await apiCreateWorkspace(name);
      fetchWorkspaces();
    },
    [fetchWorkspaces],
  );

  // ─── Suggestion ───
  const fetchSuggestion = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/suggestions_v2`);
      const json = await res.json();
      const title = json?.ok && json.data?.suggestion?.title;
      setCurrentSuggestion(typeof title === "string" ? title : "");
    } catch {
      setCurrentSuggestion("");
    }
  }, []);
  usePolling(fetchSuggestion, 10000);

  // ─── Cross-device ───
  useEffect(() => {
    getCrossDevice().then(setCrossDevice);
  }, []);
  const fetchCdEnvelope = useCallback(async () => {
    const env = await getCrossDeviceEnvelope();
    setCdEnvelope(env);
  }, []);
  useEffect(() => {
    fetchCdEnvelope();
  }, [fetchCdEnvelope]);
  usePolling(fetchCdEnvelope, 15000);

  // ─── Ambient mode signal (very lightweight heuristic) ───
  useEffect(() => {
    if (currentSuggestion) setAmbient("thinking");
    else setAmbient("idle");
  }, [currentSuggestion]);

  // ─── Brain mode is a data attribute on <html> ───
  useEffect(() => {
    const root = document.documentElement;
    if (view === "brain") root.setAttribute("data-mode", "brain");
    else root.removeAttribute("data-mode");
  }, [view]);

  // ─── Global keyboard shortcuts ───
  useEffect(() => {
    let gPrefix = false;
    let gPrefixTimer: number | null = null;

    const onKey = (e: KeyboardEvent) => {
      const isMac = navigator.platform.toLowerCase().includes("mac");
      const meta = isMac ? e.metaKey : e.ctrlKey;
      const target = e.target as HTMLElement | null;
      const inField =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.isContentEditable;

      // ⌘ K — palette
      if (meta && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
        return;
      }

      // ⌘ Shift + L — toggle theme
      if (meta && e.shiftKey && e.key.toLowerCase() === "l") {
        e.preventDefault();
        toggleTheme();
        return;
      }

      // ⌘ , — cycle density
      if (meta && e.key === ",") {
        e.preventDefault();
        cycleDensity();
        return;
      }

      // ⌘ Shift + N — open notifications (no-op fallback when bell handles it)
      if (meta && e.shiftKey && e.key.toLowerCase() === "n") {
        e.preventDefault();
        // The bell button handles its own state — emit a focus event.
        document
          .querySelector<HTMLButtonElement>(".notification-bell")
          ?.click();
        return;
      }

      // ⌘ Shift + D — dev page (dev only)
      if (meta && e.shiftKey && e.key.toLowerCase() === "d") {
        e.preventDefault();
        navigate("dev" as ViewMode);
        return;
      }

      if (inField) return; // Don't capture single-key shortcuts in fields.

      // ? — keyboard help
      if (e.key === "?") {
        e.preventDefault();
        setHelpOpen(true);
        return;
      }

      // [ / ] — prev / next workspace
      if (e.key === "[" || e.key === "]") {
        if (workspaces.length === 0) return;
        const idx = workspaces.findIndex((w) => w.is_active);
        const dir = e.key === "]" ? 1 : -1;
        const next = workspaces[(idx + dir + workspaces.length) % workspaces.length];
        if (next) {
          e.preventDefault();
          handleSwitchWorkspace(next.id);
        }
        return;
      }

      // G then X — go to view
      if (e.key.toLowerCase() === "g" && !gPrefix) {
        gPrefix = true;
        if (gPrefixTimer) window.clearTimeout(gPrefixTimer);
        gPrefixTimer = window.setTimeout(() => {
          gPrefix = false;
        }, 800);
        return;
      }
      if (gPrefix) {
        const map: Record<string, ViewMode> = {
          a: "aria",
          f: "focus",
          c: "continue",
          e: "explore",
          s: "smarthub",
          m: "models",
          b: "brain",
        };
        const target = map[e.key.toLowerCase()];
        if (target) {
          e.preventDefault();
          navigate(target);
        }
        gPrefix = false;
        return;
      }
    };

    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (gPrefixTimer) window.clearTimeout(gPrefixTimer);
    };
  }, [
    toggleTheme,
    cycleDensity,
    navigate,
    workspaces,
    handleSwitchWorkspace,
  ]);

  const activeGoal = goals.find((g) => g.status === "active") || null;
  const relatedThreads = threads.filter((t) => t.id !== activeThread?.id).slice(0, 4);
  const recentThought = continuity[0]?.summary
    ? `You were working on ${continuity[0].thread_name || "something"} ${continuity[0].relative_time || "recently"}`
    : undefined;

  const isBrain = view === "brain";
  const isDev = view === "dev";
  const isAria = view === "aria";
  const showDock = !isBrain && !isDev && !isAria;
  const showCurrentWork = !isBrain && !isDev && !isAria;

  const dir = pageDirection(prevView, view);
  const variants = buildPageVariants(dir, reducedMotion);

  const themeIcon = mode === "auto" ? <Sun size={14} /> : theme === "dark" ? <Sun size={14} /> : <Moon size={14} />;

  return (
    <ErrorBoundary>
      <a href="#app-main" className="skip-to-content">Skip to content</a>

      {/* First-run cinematic gates the rest of the UI behind a 4-step flow. */}
      <FirstRunCinematic open={firstRun.pending} onComplete={firstRun.complete} />

      <div className="app-shell">
        {/* ─────── Nav Bar ─────── */}
        <nav id="nav-bar" className="app-nav">
          <NavBar view={view} onChange={navigate} isBrain={isBrain} />

          <div className="app-nav__spacer" />

          <div className="app-nav__rail-right" style={{ position: "relative" }}>
            <PomodoroWidget />
            <MediaWidget />

            {!isCompact && (
              <>
                <AdvancedResourceMonitor />
                <WorkspaceSwitcher
                  workspaces={workspaces}
                  onSwitch={handleSwitchWorkspace}
                  onCreate={handleCreateWorkspace}
                />
              </>
            )}

            {isCompact && (
              <>
                <button
                  className="trigger"
                  onClick={() => setMoreMenuOpen(!moreMenuOpen)}
                  style={{
                    display: "flex", alignItems: "center", justifyContent: "center",
                    width: 32, height: 32,
                    background: moreMenuOpen ? "var(--color-bg-elevated)" : "transparent",
                    border: "none", color: "var(--color-text-secondary)",
                    borderRadius: "var(--radius-md)", cursor: "pointer",
                  }}
                  title="More actions"
                >
                  <MoreHorizontal size={18} />
                </button>

                {moreMenuOpen && (
                  <>
                    <div 
                      className="click-away-overlay" 
                      style={{ position: "fixed", inset: 0, zIndex: 999 }} 
                      onClick={() => setMoreMenuOpen(false)} 
                    />
                    <div style={{
                      position: "absolute",
                      top: "100%",
                      right: 48,
                      marginTop: 12,
                      background: "var(--color-bg-overlay)",
                      backdropFilter: "blur(20px)",
                      WebkitBackdropFilter: "blur(20px)",
                      border: "1px solid var(--color-border-strong)",
                      borderRadius: "var(--radius-lg)",
                      boxShadow: "var(--shadow-overlay)",
                      padding: 16,
                      display: "flex",
                      flexDirection: "column",
                      gap: 16,
                      zIndex: 1000,
                    }}>
                      <AdvancedResourceMonitor />
                      <div style={{ height: 1, background: "var(--color-border-subtle)", margin: "4px 0" }} />
                      <WorkspaceSwitcher
                        workspaces={workspaces}
                        onSwitch={handleSwitchWorkspace}
                        onCreate={handleCreateWorkspace}
                      />
                    </div>
                  </>
                )}
              </>
            )}

            <UserMenu 
              onOpenPalette={() => setPaletteOpen(true)}
              onOpenHelp={() => setHelpOpen(true)}
              onOpenDevices={() => setDevicesOpen(true)}
              onManageModels={() => navigate("models")}
            />

            {windowWidth >= 1450 && <NotificationCenter />}
          </div>
        </nav>

        {/* Ambient ribbon directly under nav (always present). */}
        <AmbientRibbon mode={ambient} label={
          ambient === "thinking" ? "Thinking…" :
          ambient === "throttled" ? "Throttled" :
          ambient === "error" ? "Error" : "Idle"
        } />

        {/* ─────── Current Work strip ─────── */}
        <AnimatePresence>
          {showCurrentWork && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              style={{ overflow: "hidden" }}
            >
              {!resumeDismissed && cdEnvelope.resume && (
                <ContinueFromDeviceCard
                  resume={cdEnvelope.resume}
                  onDismiss={() => setResumeDismissed(true)}
                  onContinue={(r) => {
                    console.info("[continue-from-device]", r);
                    setResumeDismissed(true);
                  }}
                />
              )}
              <CurrentWorkPanel
                activeThread={activeThread}
                activeGoal={activeGoal}
                recentThought={recentThought}
                suggestion={currentSuggestion}
                relatedFilesCount={activeThread?.key_files?.length || 0}
                crossDeviceHint={
                  crossDevice && crossDevice.devices && crossDevice.devices.length > 0
                    ? (() => {
                        const active = crossDevice.devices.filter(
                          (d) => d.status === "active",
                        ).length;
                        return active > 0
                          ? `Syncing with ${active} ${active === 1 ? "device" : "devices"}`
                          : `${crossDevice.devices.length} known ${crossDevice.devices.length === 1 ? "device" : "devices"}`;
                      })()
                    : undefined
                }
                deepContextStatus="Deep context ready"
                snapshotAvailable={true}
              />
            </motion.div>
          )}
        </AnimatePresence>

        {/* Contextual command bar — page-specific actions. */}
        {showCurrentWork && <ContextualCommandBar view={view} />}

        {/* ─────── Body: Dock + Page ─────── */}
        <div className="app-body">
          <AnimatePresence>
            {showDock && (
              <motion.div
                initial={{ width: 0, opacity: 0, x: -20 }}
                animate={{ width: "var(--dock-width)", opacity: 1, x: 0 }}
                exit={{ width: 0, opacity: 0, x: -20 }}
                transition={{ type: "spring", stiffness: 320, damping: 32 }}
                style={{ flexShrink: 0, overflow: "hidden" }}
              >
                <div style={{ width: "var(--dock-width)", height: "100%" }}>
                  <SemanticDock
                    activeThread={activeThread}
                    relatedThreads={relatedThreads}
                    activeGoal={activeGoal}
                    continuity={continuity}
                    crossDevice={crossDevice}
                  />
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          <main id="app-main" className="app-page-host" tabIndex={-1}>
            <AnimatePresence mode="wait">
              <motion.div
                key={view}
                variants={variants}
                initial="initial"
                animate="animate"
                exit="exit"
                className="app-page-stage"
              >
                {view === "focus" && <FocusPage />}
                {view === "continue" && <ContinuePage />}
                {view === "explore" && <ExplorePage />}
                {view === "smarthub" && <SmartHubPage />}
                {view === "aria" && <AriaPage />}
                {view === "models" && <ModelHubPage />}
                {view === "control" && <ControlPage />}
                {view === "controlplane" && <ControlPlanePage />}
                {view === "brain" && <BrainPage />}
                {view === "dev" && <DevPage />}
              </motion.div>
            </AnimatePresence>
          </main>
        </div>
      </div>

      {/* ─────── Overlays ─────── */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onNavigate={(v) => navigate(v)}
        onToggleTheme={toggleTheme}
        theme={theme}
        installedModels={installedModels}
        activeModel={activeModel}
        onSelectModel={setActiveModel}
        workspaces={workspaces}
        onSwitchWorkspace={handleSwitchWorkspace}
        onShowKeyboardHelp={() => setHelpOpen(true)}
      />

      <KeyboardHelpOverlay open={helpOpen} onClose={() => setHelpOpen(false)} />

      <DevicesPanel open={devicesOpen} onClose={() => setDevicesOpen(false)} />

      <CrossDeviceConflictModal
        open={!!cdEnvelope.conflict && !conflictDismissed}
        conflict={cdEnvelope.conflict}
        onClose={() => setConflictDismissed(true)}
        onResolved={(pick, _result) => {
          console.info("[conflict-resolved]", pick);
          setConflictDismissed(true);
          fetchCdEnvelope();
        }}
      />

      <AwarenessToast />
    </ErrorBoundary>
  );
}
