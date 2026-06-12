#!/usr/bin/env python3
"""
system/testing/a11y_scanner.py — static accessibility scanner.

Scans the shipped UI surface (built HTML + React/TSX sources + CSS)
for a curated subset of WCAG 2.1 AA failures that can be detected
without a live browser. The intent is parity with what ships, not a
substitute for axe-core in a real browser environment.

Rules (each maps to a WCAG 2.1 AA success criterion):

  A1. <html> must declare a `lang` attribute            (3.1.1)
  A2. <head> must contain a non-empty <title>           (2.4.2)
  A3. Every <img> must carry alt="" or non-empty alt    (1.1.1)
  A4. <input> / <select> / <textarea> must have a label
      via <label for=>, aria-label, aria-labelledby, or
      placeholder fallback                              (3.3.2 / 4.1.2)
  A5. <button> and <a> must have accessible text
      (visible text, aria-label, aria-labelledby, or
      <img alt> child)                                  (4.1.2)
  A6. role attributes must be in the documented set     (4.1.2)
  A7. CSS must not disable focus outlines without a
      replacement (`outline: none` w/o `:focus-visible`
      override is flagged)                              (2.4.7)
  A8. Animations: at least one `prefers-reduced-motion`
      query must exist somewhere in the stylesheet      (2.3.3)
  A9. Color contrast: when both `color:` and
      `background[-color]:` appear in the same selector
      block, foreground/background pair must hit
      4.5:1 contrast for normal text                    (1.4.3)

Outputs JSON + Markdown to test_reports/a11y/.
Exit code: 0 on no `serious` or `critical` findings, 1 otherwise.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
UI_SHELL = ROOT / "ui" / "anion-shell"

HTML_TARGETS = [
    UI_SHELL / "dist" / "index.html",
    UI_SHELL / "dist" / "aria_face.html",
    UI_SHELL / "dist" / "brain.html",
    UI_SHELL / "index.html",
    UI_SHELL / "public" / "aria_face.html",
    UI_SHELL / "public" / "brain.html",
    ROOT / "test_brain.html",
    ROOT / "test_error.html",
    ROOT / "Animated Neon Brain Canvas.html",
]

TSX_GLOB = list((UI_SHELL / "src").rglob("*.tsx")) if (UI_SHELL / "src").is_dir() else []
CSS_TARGETS = list((UI_SHELL / "src" / "styles").rglob("*.css")) \
    if (UI_SHELL / "src" / "styles").is_dir() else []
DIST_CSS = list((UI_SHELL / "dist" / "assets").rglob("*.css")) \
    if (UI_SHELL / "dist" / "assets").is_dir() else []
CSS_TARGETS.extend(DIST_CSS)


VALID_ARIA_ROLES = {
    "alert", "alertdialog", "application", "article", "banner", "button",
    "cell", "checkbox", "columnheader", "combobox", "complementary",
    "contentinfo", "definition", "dialog", "directory", "document",
    "feed", "figure", "form", "grid", "gridcell", "group", "heading",
    "img", "link", "list", "listbox", "listitem", "log", "main",
    "marquee", "math", "menu", "menubar", "menuitem", "menuitemcheckbox",
    "menuitemradio", "navigation", "none", "note", "option", "presentation",
    "progressbar", "radio", "radiogroup", "region", "row", "rowgroup",
    "rowheader", "scrollbar", "search", "searchbox", "separator", "slider",
    "spinbutton", "status", "switch", "tab", "table", "tablist", "tabpanel",
    "term", "textbox", "timer", "toolbar", "tooltip", "tree", "treegrid",
    "treeitem",
}

# ── Helpers ───────────────────────────────────────────────────────────────


def _read(path: pathlib.Path) -> str:
    try:
        return path.read_text(errors="ignore")
    except Exception:
        return ""


def _hex_to_rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        raise ValueError(c)
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _rgb_string_to_tuple(s: str) -> tuple[int, int, int]:
    nums = [int(n) for n in re.findall(r"\d+", s)[:3]]
    if len(nums) != 3:
        raise ValueError(s)
    return nums[0], nums[1], nums[2]


def _luminance(rgb: tuple[int, int, int]) -> float:
    def chan(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def _contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _luminance(a), _luminance(b)
    bright, dark = max(la, lb), min(la, lb)
    return (bright + 0.05) / (dark + 0.05)


def _parse_color(token: str) -> tuple[int, int, int]:
    token = token.strip()
    if token.startswith("#"):
        return _hex_to_rgb(token)
    if token.startswith("rgb"):
        return _rgb_string_to_tuple(token)
    raise ValueError(token)


# ── Rule implementations ──────────────────────────────────────────────────


def check_html(path: pathlib.Path) -> list[dict]:
    out: list[dict] = []
    text = _read(path)
    if not text.strip():
        return out
    rel = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)

    # A1. <html lang=...>
    if re.search(r"<html\b", text, re.I):
        if not re.search(r"<html[^>]*\blang\s*=", text, re.I):
            out.append({"rule": "A1", "wcag": "3.1.1",
                        "severity": "serious", "file": rel,
                        "msg": "<html> missing lang attribute"})

    # A2. <title>
    if re.search(r"<head\b", text, re.I):
        m = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
        if not m or not m.group(1).strip():
            out.append({"rule": "A2", "wcag": "2.4.2",
                        "severity": "serious", "file": rel,
                        "msg": "Missing or empty <title>"})

    # A3. <img alt=...>
    for m in re.finditer(r"<img\b[^>]*>", text, re.I):
        tag = m.group(0)
        if not re.search(r"\balt\s*=", tag, re.I):
            line = text[:m.start()].count("\n") + 1
            out.append({"rule": "A3", "wcag": "1.1.1",
                        "severity": "serious", "file": rel, "line": line,
                        "msg": f"<img> missing alt: {tag[:80]}"})

    # A4. inputs with labels
    for m in re.finditer(r"<(input|select|textarea)\b[^>]*>", text, re.I):
        tag = m.group(0)
        ttype = ""
        tm = re.search(r"\btype\s*=\s*['\"]([^'\"]+)", tag, re.I)
        if tm:
            ttype = tm.group(1).lower()
        if ttype in ("hidden", "submit", "button", "reset", "image"):
            continue
        has_label_for = False
        idm = re.search(r"\bid\s*=\s*['\"]([^'\"]+)", tag, re.I)
        if idm:
            input_id = idm.group(1)
            has_label_for = bool(
                re.search(rf"<label[^>]*\bfor\s*=\s*['\"]{re.escape(input_id)}['\"]",
                          text, re.I))
        ok = (
            has_label_for
            or re.search(r"\baria-label\s*=", tag, re.I)
            or re.search(r"\baria-labelledby\s*=", tag, re.I)
            or re.search(r"\bplaceholder\s*=", tag, re.I)
            or re.search(r"\btitle\s*=", tag, re.I)
        )
        if not ok:
            line = text[:m.start()].count("\n") + 1
            out.append({"rule": "A4", "wcag": "3.3.2",
                        "severity": "serious", "file": rel, "line": line,
                        "msg": f"Form control without label: {tag[:80]}"})

    # A5. buttons / anchors with accessible text
    for m in re.finditer(r"<(button|a)\b[^>]*>(.*?)</\1>", text, re.I | re.S):
        tag = m.group(0)
        opening = tag.split(">", 1)[0]
        inner = m.group(2)
        visible = re.sub(r"<[^>]+>", "", inner).strip()
        ok = (
            visible
            or re.search(r"\baria-label\s*=", opening, re.I)
            or re.search(r"\baria-labelledby\s*=", opening, re.I)
            or re.search(r"<img[^>]+\balt\s*=\s*['\"][^'\"]+", inner, re.I)
            or re.search(r"\btitle\s*=", opening, re.I)
        )
        if not ok:
            line = text[:m.start()].count("\n") + 1
            out.append({"rule": "A5", "wcag": "4.1.2",
                        "severity": "serious", "file": rel, "line": line,
                        "msg": f"<{m.group(1)}> without accessible name: {tag[:80]}"})

    # A6. role attributes
    for m in re.finditer(r"\brole\s*=\s*['\"]([^'\"]+)['\"]", text, re.I):
        roles = m.group(1).split()
        for r in roles:
            if r not in VALID_ARIA_ROLES:
                line = text[:m.start()].count("\n") + 1
                out.append({"rule": "A6", "wcag": "4.1.2",
                            "severity": "moderate", "file": rel, "line": line,
                            "msg": f"Invalid ARIA role: {r!r}"})
    return out


def check_tsx(path: pathlib.Path) -> list[dict]:
    """JSX-aware variants of A3/A5 (alt + accessible name)."""
    out: list[dict] = []
    text = _read(path)
    if not text.strip():
        return out
    rel = str(path.relative_to(ROOT))
    # JSX <img ... /> → require alt
    for m in re.finditer(r"<img\b[^>]*/?>", text):
        tag = m.group(0)
        if not re.search(r"\balt\s*=", tag):
            line = text[:m.start()].count("\n") + 1
            out.append({"rule": "A3", "wcag": "1.1.1",
                        "severity": "serious", "file": rel, "line": line,
                        "msg": f"<img> missing alt (JSX): {tag[:80]}"})
    # JSX <button>...</button> with no children + no aria-label
    for m in re.finditer(r"<button\b([^>]*)>(.*?)</button>", text, re.S):
        opening = m.group(1)
        inner = m.group(2)
        visible = re.sub(r"<[^>]+>", "", inner).replace("{", "").replace("}", "").strip()
        if not visible and not re.search(r"\baria-label\s*=", opening) \
                and not re.search(r"\baria-labelledby\s*=", opening) \
                and not re.search(r"\btitle\s*=", opening):
            line = text[:m.start()].count("\n") + 1
            out.append({"rule": "A5", "wcag": "4.1.2",
                        "severity": "serious", "file": rel, "line": line,
                        "msg": "<button> without accessible name (JSX)"})
    return out


def check_css(path: pathlib.Path, *, include_contrast: bool = True) -> list[dict]:
    out: list[dict] = []
    text = _read(path)
    if not text.strip():
        return out
    rel = str(path.relative_to(ROOT))

    # A7. outline:none without focus-visible
    has_focus_visible = bool(re.search(r":focus-visible\s*\{", text))
    for m in re.finditer(r"\{[^}]*outline\s*:\s*none[^}]*\}", text, re.I):
        # Find the selector for context
        selector_start = text.rfind("}", 0, m.start())
        selector = text[selector_start + 1:m.start()].strip().splitlines()[-1] \
            if selector_start >= 0 else "?"
        if ":focus" in selector:
            continue  # legitimate focus override
        if not has_focus_visible:
            line = text[:m.start()].count("\n") + 1
            out.append({"rule": "A7", "wcag": "2.4.7",
                        "severity": "moderate", "file": rel, "line": line,
                        "msg": f"outline:none without :focus-visible ({selector[:60]})"})
            break  # one is enough per file to keep noise down

    # A8. prefers-reduced-motion
    if re.search(r"@(?:keyframes|transition|animation)\b", text):
        if not re.search(r"prefers-reduced-motion", text):
            out.append({"rule": "A8", "wcag": "2.3.3",
                        "severity": "moderate", "file": rel,
                        "msg": "CSS uses animations but no prefers-reduced-motion query"})

    # A9. contrast — only when both color: and background appear in same block
    if include_contrast:
        for block in re.finditer(r"\{[^{}]+\}", text):
            content = block.group(0)
            cm = re.search(r"(?:^|\s|;)color\s*:\s*([^;]+);?", content, re.I)
            bm = re.search(r"(?:^|\s|;)background(?:-color)?\s*:\s*([^;]+);?",
                           content, re.I)
            if not (cm and bm):
                continue
            try:
                fg = _parse_color(cm.group(1).split()[0].rstrip(";"))
                bg = _parse_color(bm.group(1).split()[0].rstrip(";"))
            except Exception:
                continue
            ratio = _contrast_ratio(fg, bg)
            if ratio < 4.5:
                line = text[:block.start()].count("\n") + 1
                out.append({"rule": "A9", "wcag": "1.4.3",
                            "severity": "serious", "file": rel, "line": line,
                            "msg": f"Contrast {ratio:.2f}:1 below 4.5:1 "
                                   f"(fg={cm.group(1).strip()[:20]} "
                                   f"bg={bm.group(1).strip()[:20]})"})
    return out


# ── Driver ────────────────────────────────────────────────────────────────


def main() -> int:
    findings: list[dict] = []

    for p in HTML_TARGETS:
        if p.is_file():
            findings.extend(check_html(p))

    for p in TSX_GLOB:
        # Skip vendored files defensively
        if "node_modules" in p.parts:
            continue
        findings.extend(check_tsx(p))

    for p in CSS_TARGETS:
        if "node_modules" in p.parts:
            continue
        findings.extend(check_css(p))

    by_sev: dict[str, int] = {"critical": 0, "serious": 0,
                              "moderate": 0, "minor": 0}
    for f in findings:
        by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1

    by_rule: dict[str, int] = {}
    for f in findings:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1

    out_dir = ROOT / "test_reports" / "a11y"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "a11y.json").write_text(json.dumps({
        "tool": "system/testing/a11y_scanner.py",
        "wcag_target": "2.1 AA (subset)",
        "scanned": {
            "html_files": [str(p.relative_to(ROOT)) for p in HTML_TARGETS if p.is_file()],
            "tsx_files": len(TSX_GLOB),
            "css_files": len(CSS_TARGETS),
        },
        "summary": {
            "total": len(findings),
            "by_severity": by_sev,
            "by_rule": by_rule,
        },
        "findings": findings,
    }, indent=2, default=str))

    # Markdown report
    md = ["# Accessibility Report — Phase TEST", ""]
    md.append("**Scope:** WCAG 2.1 AA (curated subset).")
    md.append(f"**Files scanned:** "
              f"{sum(1 for p in HTML_TARGETS if p.is_file())} HTML, "
              f"{len(TSX_GLOB)} JSX/TSX, {len(CSS_TARGETS)} CSS")
    md.append("")
    md.append("## Summary")
    md.append("")
    md.append("| Severity | Count |")
    md.append("|---|---|")
    for sev in ("critical", "serious", "moderate", "minor"):
        md.append(f"| {sev} | {by_sev[sev]} |")
    md.append("")
    if by_rule:
        md.append("## By rule")
        md.append("")
        md.append("| Rule | WCAG | Count |")
        md.append("|---|---|---|")
        descriptors = {
            "A1": "<html> lang", "A2": "<title>", "A3": "<img alt>",
            "A4": "form labels", "A5": "accessible names",
            "A6": "ARIA roles", "A7": "focus outlines",
            "A8": "prefers-reduced-motion", "A9": "contrast 4.5:1",
        }
        for r in sorted(by_rule):
            md.append(f"| {r} ({descriptors.get(r, '')}) | "
                      f"{next((f['wcag'] for f in findings if f['rule'] == r), '')} | "
                      f"{by_rule[r]} |")
        md.append("")
    if findings:
        md.append("## First 30 findings")
        md.append("")
        md.append("| sev | rule | file:line | message |")
        md.append("|---|---|---|---|")
        for f in findings[:30]:
            loc = f.get("file", "")
            if "line" in f:
                loc = f"{loc}:{f['line']}"
            md.append(f"| {f['severity']} | {f['rule']} | `{loc}` | "
                      f"{f['msg'].replace('|', '\\|')[:100]} |")
        md.append("")
    md.append("## Verdict")
    md.append("")
    fail = by_sev["critical"] + by_sev["serious"]
    if fail == 0:
        md.append("✅ **No critical or serious findings.**")
    else:
        md.append(f"❌ **{fail} critical/serious finding(s).** Fix before WCAG AA claim.")
    (out_dir / "a11y_report.md").write_text("\n".join(md))

    print(f"a11y findings: total={len(findings)} "
          f"critical={by_sev['critical']} serious={by_sev['serious']} "
          f"moderate={by_sev['moderate']} minor={by_sev['minor']}")
    print(f"report: {out_dir / 'a11y_report.md'}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
