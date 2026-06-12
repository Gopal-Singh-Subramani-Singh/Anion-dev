import React, { useEffect, useRef } from "react";
import {
  AriaState,
  AriaRendererConfig,
  buildSphereCache,
  renderFrame,
} from "../../lib/aria/sphereRenderer";
import { useReducedMotion } from "../../lib/feedback";

interface AriaCoreProps {
  state?: AriaState;
  /** Edge length in CSS pixels. */
  size: number;
  /** Override the cyan core color. */
  coreColor?: string;
  /** Show the HUD pedestal (only on the hero). */
  showPlatform?: boolean;
  /** 0..1 amplitude that drives the speaking waveform. */
  voiceAmp?: number;
  /** Tweak point density (0.4..1.4). Smaller cards use lower density. */
  density?: number;
  className?: string;
}

export function AriaCore({
  state = "idle",
  size,
  coreColor = "#00e6ff",
  showPlatform = false,
  voiceAmp = 0.5,
  density = 1,
  className = "",
}: AriaCoreProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const cacheRef = useRef<ReturnType<typeof buildSphereCache> | null>(null);
  const reducedMotion = useReducedMotion();

  // Build sphere geometry once per density+color (stamp embeds the color).
  useEffect(() => {
    cacheRef.current = buildSphereCache(density, coreColor);
  }, [density, coreColor]);

  // Animation loop.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    // Hi-DPI awareness.
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const config: AriaRendererConfig = {
      state,
      size,
      showPlatform,
      coreColor,
      density,
      spinSpeed: 0.18,
      reducedMotion,
    };

    let raf = 0;
    const start = performance.now();
    let stopped = false;

    const tick = (now: number) => {
      if (stopped) return;
      const t = (now - start) / 1000;
      if (cacheRef.current) {
        renderFrame(ctx, cacheRef.current, config, { t, voiceAmp });
      }
      if (!reducedMotion) {
        raf = requestAnimationFrame(tick);
      }
    };

    if (reducedMotion) {
      // Render one frozen frame at t=0.
      if (cacheRef.current) {
        renderFrame(ctx, cacheRef.current, config, { t: 0, voiceAmp });
      }
    } else {
      raf = requestAnimationFrame(tick);
    }

    return () => {
      stopped = true;
      cancelAnimationFrame(raf);
    };
  }, [state, size, coreColor, showPlatform, density, reducedMotion, voiceAmp]);

  return (
    <canvas
      ref={canvasRef}
      className={`aria-core-canvas ${className}`}
      width={size}
      height={size}
      aria-hidden="true"
    />
  );
}
