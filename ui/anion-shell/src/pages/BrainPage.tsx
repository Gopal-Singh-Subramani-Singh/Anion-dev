import React, { useEffect, useMemo, useState } from "react";

/**
 * BrainPage hosts the standalone neural-architecture visualization
 * served from public/brain.html (a self-contained <canvas> + SVG scene).
 *
 * It runs in an iframe to keep its global script scope isolated from the
 * React app — the script is large and mutates the global DOM.
 *
 * Theme handoff: brain.html reads `?theme=light|dark` from its own URL
 * and applies the matching CSS variable set. We watch the `light-mode`
 * class on <html> and remount the iframe (via key) when it flips.
 */
export function BrainPage() {
  const [, force] = useState(0);

  useEffect(() => {
    const obs = new MutationObserver(() => force((n) => n + 1));
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-theme"],
    });
    return () => obs.disconnect();
  }, []);

  const isLight = useMemo(
    () => document.documentElement.classList.contains("light-mode"),
    // re-evaluate when force changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [document.documentElement.className],
  );

  const themeParam = isLight ? "light" : "dark";

  return (
    <div className={`brain-frame brain-frame--${themeParam}`}>
      <iframe
        key={themeParam}
        src={`/brain.html?theme=${themeParam}`}
        title="Anion Neural Architecture"
        className="brain-frame__iframe"
      />
    </div>
  );
}
