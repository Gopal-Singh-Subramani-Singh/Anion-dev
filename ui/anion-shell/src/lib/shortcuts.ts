/**
 * lib/shortcuts.ts — single source of truth for keyboard shortcuts.
 *
 * The KeyboardHelpOverlay reads from this list so the docs never drift
 * from reality. To add a new shortcut, add it here and wire it in the
 * relevant component.
 */

export interface ShortcutDef {
  /** Pretty display key combo, e.g. "⌘ K" or "?" or "Esc". */
  combo: string;
  /** What it does. */
  description: string;
  /** Group / category it belongs to. */
  group:
    | "Navigation"
    | "Workspace"
    | "Command"
    | "Editing"
    | "View"
    | "System";
}

export const SHORTCUTS: ShortcutDef[] = [
  // Command
  { combo: "⌘ K / Ctrl K", description: "Open command palette", group: "Command" },
  { combo: "Esc", description: "Close any overlay", group: "Command" },
  { combo: "?", description: "Show keyboard help", group: "Command" },
  { combo: "Tab", description: "Accept ghost-text suggestion in palette", group: "Command" },
  { combo: "↑ / ↓", description: "Move selection in palette", group: "Command" },
  { combo: "Enter", description: "Run selected command", group: "Command" },

  // Navigation
  { combo: "G then A", description: "Go to ARIA", group: "Navigation" },
  { combo: "G then F", description: "Go to Focus", group: "Navigation" },
  { combo: "G then C", description: "Go to Continue", group: "Navigation" },
  { combo: "G then E", description: "Go to Explore", group: "Navigation" },
  { combo: "G then S", description: "Go to Smart Hub", group: "Navigation" },
  { combo: "G then M", description: "Go to Models", group: "Navigation" },
  { combo: "G then B", description: "Go to Brain", group: "Navigation" },
  { combo: "[ / ]", description: "Previous / next workspace", group: "Workspace" },

  // View
  { combo: "Alt + Hover", description: "Peek a row (thread, model, file)", group: "View" },
  { combo: "Ctrl + ,", description: "Cycle density (Comfortable → Compact → Cozy)", group: "View" },
  { combo: "Ctrl + Shift + L", description: "Toggle theme", group: "View" },
  { combo: "Ctrl + B", description: "Toggle semantic dock", group: "View" },

  // System
  { combo: "Ctrl + Shift + N", description: "Open notifications panel", group: "System" },
  { combo: "Ctrl + Shift + D", description: "Open dev component story (dev only)", group: "System" },
];
