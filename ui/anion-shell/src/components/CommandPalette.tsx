import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Search,
  Target,
  RotateCcw,
  Sparkles,
  Database,
  Settings,
  Cpu,
  Zap,
  Wind,
  Camera,
  Activity,
  Sun,
  Moon,
  ArrowRight,
  Layers,
  Clock,
  Keyboard,
  Radar,
} from "lucide-react";
import { ViewMode } from "../lib/types";
import { rpc } from "../lib/api";
import { notify } from "../hooks/useNotifications";

export interface CommandItem {
  id: string;
  group: string;
  label: string;
  icon: React.ReactNode;
  meta?: string;
  keywords?: string;
  onRun: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  onNavigate: (view: ViewMode) => void;
  onToggleTheme: () => void;
  theme: "dark" | "light";
  installedModels: any[];
  activeModel: string;
  onSelectModel: (display: string) => void;
  workspaces: any[];
  onSwitchWorkspace: (id: number) => void;
  /** Optional — opens the keyboard help overlay. */
  onShowKeyboardHelp?: () => void;
}

const VIEW_ITEMS: { id: ViewMode; label: string; icon: React.ReactNode }[] = [
  { id: "aria" as ViewMode, label: "ARIA", icon: <Sparkles size={16} /> },
  { id: "focus" as ViewMode, label: "Focus", icon: <Target size={16} /> },
  { id: "continue" as ViewMode, label: "Continue", icon: <RotateCcw size={16} /> },
  { id: "explore" as ViewMode, label: "Explore", icon: <Search size={16} /> },
  { id: "smarthub" as ViewMode, label: "Smart Hub", icon: <Sparkles size={16} /> },
  { id: "models" as ViewMode, label: "Models", icon: <Database size={16} /> },
  { id: "control" as ViewMode, label: "Control", icon: <Settings size={16} /> },
  { id: "controlplane" as ViewMode, label: "Control Plane", icon: <Radar size={16} /> },
  { id: "brain" as ViewMode, label: "Brain", icon: <Cpu size={16} /> },
];

const QUICK_TOOLS = [
  { id: "boost_compute", label: "Focus Compute", icon: <Zap size={16} />, op: "boost_compute" },
  { id: "cleanup_threads", label: "Clean Stale Threads", icon: <Wind size={16} />, op: "cleanup_threads" },
  { id: "snapshot", label: "Create Snapshot", icon: <Camera size={16} />, op: "snapshot" },
  { id: "triage", label: "Triage System", icon: <Activity size={16} />, op: "triage" },
] as const;

const RECENT_KEY = "anion-shell.cmdk.recent";
const RECENT_MAX = 5;

function loadRecent(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(RECENT_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return [];
    return arr.filter((s: any) => typeof s === "string").slice(0, RECENT_MAX);
  } catch {
    return [];
  }
}

function saveRecent(ids: string[]): void {
  try {
    window.localStorage.setItem(RECENT_KEY, JSON.stringify(ids.slice(0, RECENT_MAX)));
  } catch {}
}

/**
 * Score-based fuzzy match. Higher is better. Returns 0 when not a match.
 */
function score(text: string, q: string, recencyBonus = 0): number {
  if (!q) return 1 + recencyBonus;
  const t = text.toLowerCase();
  const s = q.toLowerCase();

  // Exact prefix is the strongest signal.
  if (t.startsWith(s)) return 1000 + recencyBonus;
  // Word-boundary match (e.g. "snap" → "Snapshot").
  const wb = new RegExp(`\\b${s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`, "i").test(text);
  // Subsequence match.
  let ti = 0;
  let consecutive = 0;
  let bestRun = 0;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    const found = t.indexOf(ch, ti);
    if (found === -1) return 0;
    if (found === ti) {
      consecutive++;
      if (consecutive > bestRun) bestRun = consecutive;
    } else {
      consecutive = 0;
    }
    ti = found + 1;
  }
  return (wb ? 200 : 50) + bestRun * 10 + recencyBonus;
}

export function CommandPalette({
  open,
  onClose,
  onNavigate,
  onToggleTheme,
  theme,
  installedModels,
  activeModel,
  onSelectModel,
  workspaces,
  onSwitchWorkspace,
  onShowKeyboardHelp,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  const [recent, setRecent] = useState<string[]>(loadRecent);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSelected(0);
      setRecent(loadRecent());
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  const items: CommandItem[] = useMemo(() => {
    const list: CommandItem[] = [];

    VIEW_ITEMS.forEach((v) =>
      list.push({
        id: `view:${v.id}`,
        group: "Go to",
        label: v.label,
        icon: v.icon,
        meta: "View",
        keywords: `view page ${v.label}`,
        onRun: () => onNavigate(v.id),
      }),
    );

    installedModels.forEach((m) => {
      const isActive = m.display_name === activeModel;
      list.push({
        id: `model:${m.id}`,
        group: "Switch model",
        label: m.display_name,
        icon: <Cpu size={16} />,
        meta: isActive ? "Active" : (m.assigned_roles || []).join(", ") || "",
        keywords: `model ai ${m.display_name} ${(m.assigned_roles || []).join(" ")}`,
        onRun: () => onSelectModel(m.display_name),
      });
    });

    workspaces.forEach((w: any) => {
      list.push({
        id: `workspace:${w.id}`,
        group: "Switch workspace",
        label: w.name,
        icon: <Layers size={16} />,
        meta: w.is_active ? "Active" : "",
        keywords: `workspace ${w.name}`,
        onRun: () => onSwitchWorkspace(w.id),
      });
    });

    QUICK_TOOLS.forEach((t) =>
      list.push({
        id: `tool:${t.id}`,
        group: "Quick tools",
        label: t.label,
        icon: t.icon,
        meta: "Action",
        keywords: `tool action ${t.label}`,
        onRun: async () => {
          notify({ kind: "info", title: `Started: ${t.label}` });
          try {
            await rpc(t.op);
            notify({ kind: "success", title: `Completed: ${t.label}` });
          } catch (e) {
            notify({ kind: "error", title: `Failed: ${t.label}` });
          }
        },
      }),
    );

    list.push({
      id: "theme:toggle",
      group: "Preferences",
      label: theme === "dark" ? "Switch to light mode" : "Switch to dark mode",
      icon: theme === "dark" ? <Sun size={16} /> : <Moon size={16} />,
      meta: theme === "dark" ? "Light" : "Dark",
      keywords: "theme dark light mode",
      onRun: () => onToggleTheme(),
    });

    if (onShowKeyboardHelp) {
      list.push({
        id: "help:keyboard",
        group: "Preferences",
        label: "Show keyboard shortcuts",
        icon: <Keyboard size={16} />,
        meta: "?",
        keywords: "help keyboard shortcuts",
        onRun: () => onShowKeyboardHelp(),
      });
    }

    return list;
  }, [
    installedModels,
    activeModel,
    workspaces,
    theme,
    onNavigate,
    onSelectModel,
    onSwitchWorkspace,
    onToggleTheme,
    onShowKeyboardHelp,
  ]);

  const ranked = useMemo(() => {
    const q = query.trim();
    const scored = items
      .map((it) => {
        const recency = recent.indexOf(it.id);
        const recencyBonus = recency === -1 ? 0 : (RECENT_MAX - recency) * 5;
        const sLabel = score(it.label, q, recencyBonus);
        const sKw = it.keywords ? score(it.keywords, q, 0) : 0;
        const sMeta = it.meta ? score(it.meta, q, 0) : 0;
        const sGroup = score(it.group, q, 0);
        const total = Math.max(sLabel, sKw, sMeta, sGroup);
        return { it, total };
      })
      .filter((x) => x.total > 0);
    scored.sort((a, b) => b.total - a.total);
    return scored.map((x) => x.it);
  }, [items, query, recent]);

  // Recents (only when query is empty)
  const recentItems = useMemo(() => {
    if (query.trim()) return [];
    return recent
      .map((id) => items.find((it) => it.id === id))
      .filter((x): x is CommandItem => !!x);
  }, [recent, items, query]);

  const groups = useMemo(() => {
    const map = new Map<string, CommandItem[]>();
    if (recentItems.length > 0) {
      map.set("Recent", recentItems);
    }
    ranked.forEach((it) => {
      // Skip duplicates that already showed in Recent.
      if (recentItems.find((r) => r.id === it.id)) return;
      if (!map.has(it.group)) map.set(it.group, []);
      map.get(it.group)!.push(it);
    });
    return Array.from(map.entries());
  }, [ranked, recentItems]);

  const flat = useMemo(() => groups.flatMap(([_, list]) => list), [groups]);

  // Ghost text — first item's label that starts with query (case-insensitive).
  const ghost = useMemo(() => {
    const q = query.trim();
    if (!q) return "";
    const first = flat.find((it) => it.label.toLowerCase().startsWith(q.toLowerCase()));
    if (!first) return "";
    return first.label.slice(q.length);
  }, [flat, query]);

  useEffect(() => {
    setSelected(0);
  }, [query, recent]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setSelected((s) => Math.min(s + 1, Math.max(flat.length - 1, 0)));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setSelected((s) => Math.max(s - 1, 0));
      } else if (e.key === "Tab" && ghost) {
        e.preventDefault();
        const first = flat[0];
        if (first) setQuery(first.label);
      } else if (e.key === "Enter") {
        e.preventDefault();
        const item = flat[selected];
        if (item) {
          item.onRun();
          // Update recent ids — most recent first.
          const next = [item.id, ...recent.filter((id) => id !== item.id)].slice(0, RECENT_MAX);
          setRecent(next);
          saveRecent(next);
          onClose();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, flat, selected, onClose, ghost, recent]);

  useEffect(() => {
    if (!listRef.current) return;
    const el = listRef.current.querySelector<HTMLButtonElement>(
      `[data-cmd-idx="${selected}"]`,
    );
    el?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  if (!open) return null;

  let runningIdx = 0;

  return (
    <div
      className="cmdk-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
    >
      <div className="cmdk-panel">
        <div className="cmdk-search">
          <Search size={18} className="cmdk-search__icon" />
          <div className="cmdk-search__input-wrap">
            <input
              ref={inputRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Jump to a view, switch model, run a tool…"
              className="cmdk-search__input"
              aria-label="Search commands"
              spellCheck={false}
            />
            {ghost && (
              <span className="cmdk-search__ghost" aria-hidden="true">
                <span className="cmdk-search__ghost-spacer">{query}</span>
                {ghost}
              </span>
            )}
          </div>
          <div className="cmdk-search__hints">
            {ghost && <span className="cmdk-search__hint">tab</span>}
            <span className="cmdk-search__hint">esc</span>
          </div>
        </div>

        <div ref={listRef} className="cmdk-list">
          {groups.length === 0 ? (
            <div className="cmdk-empty">No matches for "{query}"</div>
          ) : (
            groups.map(([group, list]) => (
              <div key={group}>
                <div className="cmdk-group__label cmdk-group__label--with-icon">
                  {group === "Recent" && <Clock size={11} />}
                  {group}
                </div>
                {list.map((it) => {
                  const idx = runningIdx++;
                  const isSelected = idx === selected;
                  return (
                    <button
                      key={it.id}
                      data-cmd-idx={idx}
                      onMouseEnter={() => setSelected(idx)}
                      onClick={() => {
                        it.onRun();
                        const next = [
                          it.id,
                          ...recent.filter((id) => id !== it.id),
                        ].slice(0, RECENT_MAX);
                        setRecent(next);
                        saveRecent(next);
                        onClose();
                      }}
                      className={`cmdk-item${isSelected ? " cmdk-item--selected" : ""}`}
                    >
                      <span className="cmdk-item__icon">{it.icon}</span>
                      <span className="cmdk-item__label">{it.label}</span>
                      {it.meta && <span className="cmdk-item__meta">{it.meta}</span>}
                      {isSelected && (
                        <ArrowRight size={14} className="cmdk-item__arrow" />
                      )}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <div className="cmdk-footer">
          <span className="cmdk-footer__hint">
            <kbd className="cmdk-footer__kbd">↑</kbd>
            <kbd className="cmdk-footer__kbd">↓</kbd>
            navigate
          </span>
          <span className="cmdk-footer__hint">
            <kbd className="cmdk-footer__kbd">Tab</kbd>
            autocomplete
          </span>
          <span className="cmdk-footer__hint">
            <kbd className="cmdk-footer__kbd">Enter</kbd>
            run
          </span>
          <div className="cmdk-footer__spacer" />
          {onShowKeyboardHelp && (
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              onClick={() => {
                onClose();
                onShowKeyboardHelp();
              }}
            >
              <Keyboard size={12} />
              Shortcuts
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
