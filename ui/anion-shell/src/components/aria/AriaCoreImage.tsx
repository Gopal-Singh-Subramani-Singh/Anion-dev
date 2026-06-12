import React, { useEffect, useRef } from "react";
import { AriaState } from "../../lib/aria/sphereRenderer";
import { useReducedMotion } from "../../lib/feedback";

interface AriaCoreImageProps {
  state?: AriaState;
  size: number;
  /** Tint color for halo + particle overlay (default cyan #00e6ff). */
  coreColor?: string;
  /** Particle layer density 0..1. */
  particleDensity?: number;
  className?: string;
  /** Override the image src. */
  src?: string;
}

const DEFAULT_SRC = "/aria-face.png";

/**
 * Image-based ARIA face — the user's reference asset rendered with
 * layered rotating sprites + CSS filters per state + a small canvas
 * particle overlay. Falls back to a soft cyan disc placeholder if the
 * image is missing so the page never breaks before the asset is
 * delivered.
 */
export function AriaCoreImage({
  state = "idle",
  size,
  coreColor = "#00e6ff",
  particleDensity = 0.7,
  className = "",
  src = DEFAULT_SRC,
}: AriaCoreImageProps) {
  const reducedMotion = useReducedMotion();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const imgErrorRef = useRef(false);

  // Particle overlay loop.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const cx = size / 2;
    const cy = size / 2;
    const R = size * 0.38;
    const N = Math.round(140 * particleDensity);

    interface Particle {
      angle: number;
      radius: number;
      speed: number;
      phase: number;
      sizeBase: number;
    }
    const particles: Particle[] = Array.from({ length: N }, () => ({
      angle: Math.random() * Math.PI * 2,
      radius: R * (0.7 + Math.random() * 0.6),
      speed: (Math.random() < 0.5 ? -1 : 1) * (0.05 + Math.random() * 0.18),
      phase: Math.random() * Math.PI * 2,
      sizeBase: 0.6 + Math.random() * 1.4,
    }));

    let raf = 0;
    const start = performance.now();
    let stopped = false;

    const draw = (now: number) => {
      if (stopped) return;
      const t = (now - start) / 1000;
      ctx.clearRect(0, 0, size, size);
      ctx.save();
      ctx.globalCompositeOperation = "lighter";
      for (const p of particles) {
        const a = p.angle + t * p.speed;
        const tw = Math.sin(t * 1.6 + p.phase) * 0.5 + 0.5;
        if (tw < 0.4) continue;
        const x = cx + Math.cos(a) * p.radius;
        const y = cy + Math.sin(a) * p.radius;
        const sz = p.sizeBase * (0.6 + tw * 0.7);

        // Soft halo
        ctx.fillStyle = withAlpha(coreColor, 0.12 * tw);
        ctx.beginPath();
        ctx.arc(x, y, sz * 2.6, 0, Math.PI * 2);
        ctx.fill();
        // Core
        ctx.fillStyle = withAlpha(coreColor, 0.85 * tw);
        ctx.beginPath();
        ctx.arc(x, y, sz * 0.8, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();

      if (!reducedMotion) raf = requestAnimationFrame(draw);
    };

    if (reducedMotion) {
      draw(performance.now());
    } else {
      raf = requestAnimationFrame(draw);
    }

    return () => {
      stopped = true;
      cancelAnimationFrame(raf);
    };
  }, [size, particleDensity, coreColor, reducedMotion]);

  return (
    <div
      className={`aria-img-core aria-img-core--${state} ${reducedMotion ? "aria-img-core--reduced" : ""} ${className}`}
      style={{
        width: size,
        height: size,
      }}
      aria-hidden="true"
    >
      {/* Halo behind everything */}
      <div className="aria-img-halo" style={{ "--aria-color": coreColor } as any} />

      {/* Main face image — rotates slowly, scales with breathing */}
      <img
        className="aria-img-base"
        src={src}
        alt=""
        draggable={false}
        onError={(e) => {
          if (!imgErrorRef.current) {
            imgErrorRef.current = true;
            (e.currentTarget as HTMLImageElement).style.display = "none";
          }
        }}
      />

      {/* Counter-rotating tint copy for parallax depth */}
      <img
        className="aria-img-counter"
        src={src}
        alt=""
        draggable={false}
        onError={(e) => {
          (e.currentTarget as HTMLImageElement).style.display = "none";
        }}
      />

      {/* Inner spiral copy rotating faster — "data flowing into the center" */}
      <img
        className="aria-img-inner"
        src={src}
        alt=""
        draggable={false}
        onError={(e) => {
          (e.currentTarget as HTMLImageElement).style.display = "none";
        }}
      />

      {/* Particle overlay */}
      <canvas ref={canvasRef} className="aria-img-particles" />

      {/* Center pinpoint */}
      <div
        className="aria-img-pin"
        style={{ "--aria-color": coreColor } as any}
      />

      {/* State-specific overlays */}
      {state === "processing" && <div className="aria-img-scan" style={{ "--aria-color": coreColor } as any} />}
      {state === "success" && (
        <>
          <div className="aria-img-success-ring" />
          <div className="aria-img-success-ring aria-img-success-ring--2" />
        </>
      )}
      {state === "speaking" && (
        <div className="aria-img-bars">
          {Array.from({ length: 16 }).map((_, i) => (
            <span
              key={i}
              style={{ animationDelay: `${i * 60}ms`, "--aria-color": coreColor } as any}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function withAlpha(hex: string, a: number): string {
  let r = 0, g = 0, b = 0;
  if (hex.length === 4) {
    r = parseInt(hex[1] + hex[1], 16);
    g = parseInt(hex[2] + hex[2], 16);
    b = parseInt(hex[3] + hex[3], 16);
  } else if (hex.length >= 7) {
    r = parseInt(hex.slice(1, 3), 16);
    g = parseInt(hex.slice(3, 5), 16);
    b = parseInt(hex.slice(5, 7), 16);
  }
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}
