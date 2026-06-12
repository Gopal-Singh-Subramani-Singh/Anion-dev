# Anion Shell — Master Design System

> Global source of truth. Page-specific overrides go in `design-system/anion-shell/pages/[page].md`.

**Product type:** Desktop AI Cognitive Operating Interface (Tauri + React 19)
**Audience:** Developers, power users, technical professionals
**Vision:** A calm, alive, cinematic "second brain" that surfaces context without demanding attention

---

## 1. Pattern — "Cognitive Workspace"

This is **not** a landing page or marketing site. It is a **persistent dense workspace** like VS Code, Linear, or Raycast. Layout follows an **L-shape application chrome**:

```
┌────────────────────────────────────────────────────────────┐
│  Nav (52px)         Resource · Workspace · Theme · Model   │
├──────────┬─────────────────────────────────────────────────┤
│          │  Current Work strip (42px) — single line of     │
│          │  ambient signals (thread, goal, suggestion)     │
│ Semantic ├─────────────────────────────────────────────────┤
│   Dock   │                                                 │
│  (260px) │            View body (page content)             │
│          │                                                 │
│          │                                                 │
└──────────┴─────────────────────────────────────────────────┘
```

**Density rules:**
- Top nav and dock = **persistent context** (always visible)
- Page body = **focused work** (one task at a time)
- Floating overlays (command palette, dropdowns, toasts) on top z-layer
- **Never** add a third permanent panel — keep right side clean

---

## 2. Style — "OLED + Scoped Glass"

**Primary aesthetic:** Deep OLED dark with **glassmorphism reserved for floating layers only** (overlays, dropdowns, command palette). Solid surfaces for persistent chrome.

### Why
- Solid surfaces reduce GPU paint cost on always-on chrome
- Glass becomes a deliberate "this is floating" signal instead of decoration
- OLED-native blacks (#08080c — slightly above true black to avoid amoled smear)

### Don't
- Don't blur **everything** — kills perf and dilutes hierarchy
- Don't use glass on the main nav or dock
- Don't add neon glow on every accent — reserve for active states

### Do
- Solid surfaces for nav, dock, panels
- 16-20px backdrop blur **only** for: command palette, dropdowns, toasts, modals
- Subtle violet glow on truly active elements (current thread, active model)

---

## 3. Color System

### Dark mode (default, OLED-optimized)

| Token | Hex | Usage |
|---|---|---|
| `--color-bg-base` | `#08080c` | App background (OLED-friendly, not pure #000) |
| `--color-bg-surface` | `#0d0d14` | Nav, dock, persistent chrome |
| `--color-bg-panel` | `#12121a` | Cards, sections |
| `--color-bg-elevated` | `#1a1a24` | Hovers, selected items |
| `--color-bg-overlay` | `rgba(15,15,22,0.85)` | Floating layers (with blur) |
| `--color-text-primary` | `#f4f4f8` | Headings, primary content (15:1 on bg) |
| `--color-text-secondary` | `#a8a8b8` | Body text (7.5:1 — WCAG AAA) |
| `--color-text-muted` | `#6c6c7a` | Labels, hints (4.6:1 — WCAG AA) |
| `--color-text-dim` | `#42424c` | Disabled, decorative |
| `--color-border-subtle` | `rgba(255,255,255,0.06)` | Default dividers |
| `--color-border-strong` | `rgba(255,255,255,0.12)` | Cards, focused inputs |
| `--color-border-focus` | `rgba(157,141,249,0.55)` | Keyboard focus ring |

### Accent — Cinematic Violet

| Token | Hex | Usage |
|---|---|---|
| `--color-accent-primary` | `#9d8df9` | Active state, links, primary CTA |
| `--color-accent-hover` | `#b4a7fa` | Hover on accent |
| `--color-accent-glow` | `rgba(157,141,249,0.32)` | Focus ring, active glow |
| `--color-accent-subtle` | `rgba(157,141,249,0.08)` | Selected backgrounds |

### Semantic (use these — stop hardcoding `#34d399` etc.)

| Token | Hex | Usage |
|---|---|---|
| `--color-status-healthy` | `#10b981` | Running, active, success |
| `--color-status-warning` | `#f59e0b` | Throttled, attention |
| `--color-status-error` | `#ef4444` | Failed, offline |
| `--color-status-info` | `#3b82f6` | Deep context, sync |
| `--color-status-active` | `#8b5cf6` | Snapshot, awareness |

### File-type accents (used in chat attachments)

| Type | Color |
|---|---|
| Python | `#38bdf8` (sky) |
| TS/JS | `#10b981` (emerald) |
| JSON | `#f59e0b` (amber) |
| MD | `#fb7185` (rose) |
| Shell | `#a78bfa` (violet-light) |

These should live as `--color-file-py`, `--color-file-ts`, etc. tokens — **never inline**.

### Light mode (refined)

| Token | Hex | Notes |
|---|---|---|
| `--color-bg-base` | `#f5f5f7` | Soft off-white |
| `--color-bg-surface` | `#ffffff` | Nav, dock — solid white |
| `--color-bg-panel` | `#fafafc` | Cards |
| `--color-bg-elevated` | `#f0f0f5` | Hover/selected |
| `--color-text-primary` | `#0f172a` | 18:1 contrast |
| `--color-text-secondary` | `#475569` | 7.5:1 — WCAG AAA |
| `--color-text-muted` | `#64748b` | 4.6:1 — WCAG AA |
| `--color-border-subtle` | `rgba(15,23,42,0.08)` | Visible! Don't use rgba(0,0,0,0.03) |
| `--color-border-strong` | `rgba(15,23,42,0.14)` | |
| `--color-accent-primary` | `#6366f1` | Indigo-rich, AAA on white |

---

## 4. Typography

### Two-font system (Developer Mono pairing)

```css
--font-sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
--font-mono: 'JetBrains Mono', 'SF Mono', 'Fira Code', Consolas, monospace;
```

### When to use mono
- Model IDs, version numbers, latencies (`12ms`, `2.4 GB`)
- File paths (`src/lib/api.ts`)
- Status percentages (`87%` cpu, `42%` progress)
- Code-like values, tokens, hashes
- Section labels (uppercase, letter-spacing, mono = "machine voice")

### Type scale

| Token | Size | Line-height | Usage |
|---|---|---|---|
| `--text-2xs` | `10px` | 1.4 | Labels, captions, badges |
| `--text-xs` | `11px` | 1.45 | Meta info, tags |
| `--text-sm` | `12px` | 1.5 | Secondary UI |
| `--text-base` | `13px` | 1.55 | **Default body** |
| `--text-md` | `14px` | 1.55 | Card titles |
| `--text-lg` | `16px` | 1.5 | Section heads |
| `--text-xl` | `20px` | 1.4 | Page titles |
| `--text-2xl` | `24px` | 1.35 | Hero / Brain orb labels |

### Weights
`400` normal · `500` medium (default UI) · `600` semibold (titles, active) · `700` bold (callouts only)

---

## 5. Spacing & Rhythm

**4px base scale** — the existing `--spacing-1..8` is correct. Enforcement rules:

- **Inside components:** `var(--spacing-2)` = 8px (gap between icon + label, etc.)
- **Between cards:** `var(--spacing-4)` = 16px
- **Between sections:** `var(--spacing-5)` = 24px (was 32 — tighten, more density)
- **Page padding:** `var(--spacing-5)` = 24px (was inconsistent)
- **Never** `gap: 6, 7, 11, 13` — use the scale

---

## 6. Radii

| Token | Value | Usage |
|---|---|---|
| `--radius-xs` | `4px` | Tags, tiny chips |
| `--radius-sm` | `6px` | Inputs, small buttons |
| `--radius-md` | `10px` | Cards, panels (**default**) |
| `--radius-lg` | `14px` | Floating overlays, modals |
| `--radius-xl` | `20px` | Hero elements, brain orb |
| `--radius-pill` | `9999px` | Status pills, theme switch |

**Stop using inline `borderRadius: 12` / `12px`.** It's neither md (10) nor lg (14).

---

## 7. Z-Index Layers

```css
--z-base: 0;
--z-raised: 10;        /* hovered cards */
--z-dock: 20;          /* persistent dock */
--z-nav: 30;           /* nav bar */
--z-dropdown: 100;     /* model/workspace dropdowns */
--z-overlay: 500;      /* command palette backdrop */
--z-modal: 600;        /* command palette content */
--z-toast: 700;        /* aria toasts */
--z-tooltip: 800;      /* hover tooltips */
```

Never use `zIndex: 9999`. Never use inline numbers.

---

## 8. Motion

### Curves
```css
--ease-out: cubic-bezier(0.2, 0.8, 0.2, 1);     /* default exit */
--ease-spring: cubic-bezier(0.16, 1, 0.3, 1);   /* enter, page transitions */
--ease-snap: cubic-bezier(0.4, 0, 0.2, 1);      /* button taps */
```

### Durations
```css
--dur-instant: 80ms;    /* button press */
--dur-fast: 160ms;      /* hover */
--dur-base: 240ms;      /* page transitions */
--dur-slow: 400ms;      /* dropdowns, accordions */
--dur-ambient: 3s;      /* breathing, aurora */
```

### Rules
1. **Always** wrap continuous animations (breathe, pulse, aurora, orb) in `@media (prefers-reduced-motion: no-preference)`
2. **Max 2** active continuous animations per view
3. Page transitions ≤ 240ms — anything slower feels laggy
4. Hover transitions = 160ms — anything slower feels sluggish

---

## 9. Component Conventions

### Buttons (3 variants)
- `.btn-primary` — solid violet, white text, for CTAs
- `.btn-secondary` — bordered, transparent, for secondary actions
- `.btn-ghost` — transparent until hover, for icon-only or inline

All buttons must:
- Have `cursor: pointer`
- Have `:focus-visible` ring
- Have hover state ≤ 160ms transition
- Use color tokens (no inline hex)

### Pills/Tags (3 sizes)
- `.pill-sm` — height 18px, text-2xs
- `.pill-md` — height 22px, text-xs (default)
- `.pill-lg` — height 26px, text-sm

### Dropdowns
- Use `var(--color-bg-overlay)` + `backdrop-filter: blur(16px)`
- Border radius `--radius-lg` (14px)
- Arrow icon must rotate 180° when open
- Outside click closes (use `useClickOutside` hook — never reimplement)

### Status dots
- 6×6 px (default), 8×8 (emphasized)
- `--status-healthy` gets a 4px glow ring (animation-paused if reduced-motion)

---

## 10. Accessibility (Non-Negotiable)

- [ ] **All interactive elements:** `:focus-visible` with `2px solid var(--color-border-focus)` + 2px offset
- [ ] **All animations:** wrapped in `@media (prefers-reduced-motion: no-preference)` — instant fades only otherwise
- [ ] **Light mode:** body text contrast ≥ 4.5:1, headings ≥ 7:1
- [ ] **Dark mode:** body text contrast ≥ 7:1 (we have headroom — use it)
- [ ] **Keyboard:** nav arrow keys, ⌘K command palette, Esc closes overlays
- [ ] **No emojis** as icons — Lucide only
- [ ] **All icon-only buttons:** `title=` for tooltip + `aria-label=` for SR
- [ ] **`user-select: text`** allowed on message bubbles, log content, file paths

---

## 11. Component Anti-Patterns to Eliminate

| ❌ Don't | ✅ Do |
|---|---|
| `<span>🎯</span>` | `<Target size={14} />` |
| `<span>│</span>` for divider | `<div className="divider" />` |
| Inline `style={{ padding: "8px 16px", fontSize: 11 }}` | `className="btn-secondary text-xs"` |
| `outline: "none"` with no `:focus-visible` replacement | Use the global `:focus-visible` rule |
| Hardcoded `#a78bfa` | `var(--color-accent-primary)` |
| `fetch("http://127.0.0.1:9120/api/...")` | `import { API_BASE } from './lib/api'` |
| `setInterval(..., 5000)` without visibility check | `usePolling(fn, 5000)` |
| `outline: none` + `cursor: default` on button | `cursor: pointer` always |
| `transition: ... on every div` | Scoped `.theme-transitioning` class on `<html>` |

---

## 12. Information Architecture

### Top nav (left → right)
**Workspaces (act):** Focus · Continue · Explore · Smart Hub
**System (control):** Models · Control · Brain
Visual gap of 16px between groups makes the model clear.

### Right side (chrome controls)
1. Resource Monitor (passive)
2. Workspace switcher (dropdown)
3. Theme toggle (icon button)
4. Model switcher (dropdown)
5. Command palette trigger (⌘K hint)

### Command Palette (⌘K / Ctrl+K)
- Top-of-mind universal jump-to: views, models, workspaces, quick tools
- Fuzzy search
- Keyboard-first (no mouse needed)

---

## 13. Pre-Delivery Checklist

- [ ] No emojis as icons (Lucide only)
- [ ] No hardcoded colors outside `tokens.css`
- [ ] No hardcoded API URLs outside `lib/api.ts`
- [ ] All buttons have `cursor: pointer` + `:focus-visible`
- [ ] All animations gated by `prefers-reduced-motion`
- [ ] Light mode visually verified (cards/borders visible)
- [ ] Polling hooks use `document.visibilityState` check
- [ ] Theme transition is scoped (no global `transition: all`)
- [ ] `tsc --noEmit` passes
- [ ] `vite build` succeeds
- [ ] All current features still reachable (no regression)
