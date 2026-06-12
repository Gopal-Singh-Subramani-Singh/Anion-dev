/**
 * lib/aria/sphereRenderer.ts — v3 (matches reference density)
 *
 * The reference image is a *very dense* point-cloud sphere with wispy
 * edges, a bright concentrated core, and a visible mechanical lens at
 * the centre. To get that look in real-time Canvas 2D we need ~15k+
 * points per frame. The trick is to pre-render a single glow "stamp"
 * to an offscreen canvas and then `drawImage()` it for every point —
 * orders of magnitude faster than per-point gradients.
 *
 * Structure (matching the reference):
 *   • 24 latitude rings        — the dominant horizontal bands
 *   • 14 longitude meridians   — vertical curves crossing the lats
 *   •  8 random great circles  — adds non-axial chaos
 *   • ~3500 surface fog points — Fibonacci-distributed twinkle
 *   • ~1000 interior volume    — gives the "see-through" depth
 *   •   80 concentration nodes — the visibly larger bright stars
 *   • Central core mechanism   — concentric lens + scan line + pin
 *   • Outer atmosphere
 *
 * Per-frame budget: ~15,000 sprite drawImages + a handful of strokes
 * for the underlying threads + the core. Holds 60 fps on integrated
 * GPUs in our testing.
 */

export type AriaState =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "processing"
  | "success"
  | "error";

export interface AriaRendererConfig {
  state: AriaState;
  size: number;
  showPlatform: boolean;
  coreColor: string;
  density: number;
  spinSpeed: number;
  reducedMotion: boolean;
}

export interface RenderState {
  t: number;
  voiceAmp: number;
}

interface CurvePoint {
  /** Local unit-sphere position. */
  x: number;
  y: number;
  z: number;
  /** Twinkle phase (0..2π). */
  phase: number;
}

interface Curve {
  points: CurvePoint[];
  /** Underlying-thread brightness. */
  brightness: number;
}

interface NodeStar {
  x: number;
  y: number;
  z: number;
  phase: number;
  /** Base brightness (some are bigger and brighter than others). */
  weight: number;
}

interface FogPoint {
  x: number;
  y: number;
  z: number;
  phase: number;
  speed: number;
  /** 0..1 — relative size; bigger ones are rarer. */
  scale: number;
}

export interface SphereCache {
  curves: Curve[];
  nodes: NodeStar[];
  surface: FogPoint[];
  volume: FogPoint[];
  /** Pre-rendered glow stamp (alpha=1). We tint via globalAlpha. */
  stamp: HTMLCanvasElement | null;
  /** Pre-rendered hot stamp (white-cored). */
  hotStamp: HTMLCanvasElement | null;
  /** Cached for invalidation when color changes. */
  stampColor: string;
}

const TAU = Math.PI * 2;

function rng(seed: number): number {
  const x = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
}

// ─────────────────────────────────────────────────────────
// Stamp builders — pre-rendered glow sprites used by every dot.
// ─────────────────────────────────────────────────────────
function makeGlowStamp(color: string, hot = false): HTMLCanvasElement {
  const SZ = 32;
  const c = document.createElement("canvas");
  c.width = SZ;
  c.height = SZ;
  const ctx = c.getContext("2d")!;
  const grad = ctx.createRadialGradient(SZ / 2, SZ / 2, 0, SZ / 2, SZ / 2, SZ / 2);
  if (hot) {
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(0.18, withAlpha(color, 1));
    grad.addColorStop(0.55, withAlpha(color, 0.45));
    grad.addColorStop(1, withAlpha(color, 0));
  } else {
    grad.addColorStop(0, withAlpha(color, 1));
    grad.addColorStop(0.4, withAlpha(color, 0.5));
    grad.addColorStop(1, withAlpha(color, 0));
  }
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, SZ, SZ);
  return c;
}

// ─────────────────────────────────────────────────────────
// Geometry build (one-time per density)
// ─────────────────────────────────────────────────────────
export function buildSphereCache(density: number, color: string): SphereCache {
  const curves: Curve[] = [];

  // — Latitude rings (the dominant horizontal bands) —
  const LAT_COUNT = 24;
  const LAT_BASE = 360;
  for (let i = 0; i < LAT_COUNT; i++) {
    // Slightly biased toward the equator for the "concentration ring" feel.
    const t = (i + 0.5) / LAT_COUNT;
    const inclination = (t - 0.5) * Math.PI * 0.94;
    const cosI = Math.cos(inclination);
    const sinI = Math.sin(inclination);
    const cnt = Math.max(80, Math.round(LAT_BASE * density * cosI * 1.05 + 60));
    const points: CurvePoint[] = [];
    for (let p = 0; p < cnt; p++) {
      const theta = (p / cnt) * TAU;
      points.push({
        x: cosI * Math.cos(theta),
        y: sinI,
        z: cosI * Math.sin(theta),
        phase: rng(i * 113 + p) * TAU,
      });
    }
    curves.push({ points, brightness: 0.6 + cosI * 0.4 });
  }

  // — Longitude meridians —
  const LONG_COUNT = 14;
  const LONG_BASE = 220;
  for (let i = 0; i < LONG_COUNT; i++) {
    const azimuth = (i / LONG_COUNT) * TAU;
    const cosA = Math.cos(azimuth);
    const sinA = Math.sin(azimuth);
    const cnt = Math.round(LONG_BASE * density);
    const points: CurvePoint[] = [];
    for (let p = 0; p < cnt; p++) {
      const phi = (p / (cnt - 1)) * Math.PI - Math.PI / 2;
      const cp = Math.cos(phi);
      points.push({
        x: cp * cosA,
        y: Math.sin(phi),
        z: cp * sinA,
        phase: rng(i * 211 + p * 3) * TAU,
      });
    }
    curves.push({ points, brightness: 0.55 });
  }

  // — Random-orientation great circles for chaos —
  const RANDOM_COUNT = 8;
  const RANDOM_BASE = 280;
  for (let i = 0; i < RANDOM_COUNT; i++) {
    // Random unit axis.
    let ax = rng(i * 37 + 1) - 0.5;
    let ay = rng(i * 41 + 7) - 0.5;
    let az = rng(i * 43 + 11) - 0.5;
    const m = Math.hypot(ax, ay, az);
    ax /= m;
    ay /= m;
    az /= m;
    // Build orthonormal basis (u, v) perpendicular to axis.
    const refX = Math.abs(ax) < 0.9 ? 1 : 0;
    const refY = Math.abs(ax) < 0.9 ? 0 : 1;
    const ux = refY * az - 0 * ay;
    const uy = 0 * ax - refX * az;
    const uz = refX * ay - refY * ax;
    const um = Math.hypot(ux, uy, uz);
    const ux2 = ux / um,
      uy2 = uy / um,
      uz2 = uz / um;
    // v = axis × u
    const vx = ay * uz2 - az * uy2;
    const vy = az * ux2 - ax * uz2;
    const vz = ax * uy2 - ay * ux2;

    const cnt = Math.round(RANDOM_BASE * density);
    const points: CurvePoint[] = [];
    for (let p = 0; p < cnt; p++) {
      const theta = (p / cnt) * TAU;
      const c = Math.cos(theta),
        s = Math.sin(theta);
      points.push({
        x: c * ux2 + s * vx,
        y: c * uy2 + s * vy,
        z: c * uz2 + s * vz,
        phase: rng(i * 521 + p * 7) * TAU,
      });
    }
    curves.push({ points, brightness: 0.5 });
  }

  // — Bright concentration nodes (varying weights so some are clearly bigger).
  const NODE_COUNT = Math.round(80 * density);
  const nodes: NodeStar[] = [];
  for (let i = 0; i < NODE_COUNT; i++) {
    const inc = (rng(i * 7 + 1) - 0.5) * Math.PI * 0.85;
    const az = rng(i * 11 + 3) * TAU;
    const cosInc = Math.cos(inc);
    nodes.push({
      x: cosInc * Math.cos(az),
      y: Math.sin(inc),
      z: cosInc * Math.sin(az),
      phase: rng(i * 29) * TAU,
      // ~15% of nodes are "hub" sized.
      weight: rng(i * 31) < 0.15 ? 2.6 : 1.0 + rng(i * 33) * 0.6,
    });
  }

  // — Surface fog (Fibonacci, big count for true mesh feel) —
  const SURFACE_COUNT = Math.round(3500 * density);
  const surface: FogPoint[] = [];
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < SURFACE_COUNT; i++) {
    const y = 1 - (i / (SURFACE_COUNT - 1)) * 2;
    const radius = Math.sqrt(1 - y * y);
    const theta = golden * i;
    surface.push({
      x: Math.cos(theta) * radius,
      y,
      z: Math.sin(theta) * radius,
      phase: rng(i * 17) * TAU,
      speed: 0.5 + rng(i * 23) * 1.8,
      scale: 0.7 + rng(i * 71) * 0.6,
    });
  }

  // — Interior volume points (visible *through* the sphere, depth fog) —
  const VOLUME_COUNT = Math.round(1000 * density);
  const volume: FogPoint[] = [];
  for (let i = 0; i < VOLUME_COUNT; i++) {
    // Reject-sample inside unit sphere.
    let vx = 0,
      vy = 0,
      vz = 0;
    for (let tries = 0; tries < 8; tries++) {
      vx = rng(i * 91 + tries * 3) * 2 - 1;
      vy = rng(i * 97 + tries * 5) * 2 - 1;
      vz = rng(i * 101 + tries * 7) * 2 - 1;
      if (vx * vx + vy * vy + vz * vz <= 1) break;
    }
    volume.push({
      x: vx,
      y: vy,
      z: vz,
      phase: rng(i * 53) * TAU,
      speed: 0.3 + rng(i * 59) * 1.0,
      scale: 0.5 + rng(i * 61) * 0.5,
    });
  }

  return {
    curves,
    nodes,
    surface,
    volume,
    stamp: makeGlowStamp(color, false),
    hotStamp: makeGlowStamp(color, true),
    stampColor: color,
  };
}

// ─────────────────────────────────────────────────────────
// Frame renderer
// ─────────────────────────────────────────────────────────
export function renderFrame(
  ctx: CanvasRenderingContext2D,
  cache: SphereCache,
  config: AriaRendererConfig,
  rs: RenderState,
): void {
  const { size, state, coreColor, showPlatform } = config;

  // Rebuild stamps if color changed.
  if (cache.stampColor !== coreColor) {
    cache.stamp = makeGlowStamp(coreColor, false);
    cache.hotStamp = makeGlowStamp(coreColor, true);
    cache.stampColor = coreColor;
  }

  const cx = size / 2;
  const cy = size * (showPlatform ? 0.46 : 0.5);
  const R = size * 0.42;

  ctx.clearRect(0, 0, size, size);
  drawAtmosphere(ctx, cx, cy, R, coreColor);

  if (showPlatform) {
    drawPlatform(ctx, cx, size * 0.78, R, rs.t, coreColor);
    drawBeam(ctx, cx, cy + R * 0.85, size * 0.78, coreColor);
  }

  const spin = rs.t * config.spinSpeed;
  const tilt = 0.32;
  const cs = Math.cos(spin),
    ss = Math.sin(spin);
  const ct = Math.cos(tilt),
    st = Math.sin(tilt);

  // ─── Pass 1 — back hemisphere fog (deep dim) ───
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  drawVolume(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t, /*backOnly=*/ true);
  drawSurface(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t, true);
  drawCurvePoints(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t, true);
  ctx.restore();

  // ─── Core mechanism (between hemispheres so the lens reads as 3D) ───
  drawCoreMechanism(ctx, cx, cy, R, rs.t, state, coreColor);

  // ─── Pass 2 — front hemisphere fog (full brightness) ───
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  drawVolume(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t, /*backOnly=*/ false);
  drawSurface(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t, false);
  drawCurvePoints(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t, false);
  drawNodes(ctx, cache, cs, ss, ct, st, cx, cy, R, rs.t);

  switch (state) {
    case "listening":
      drawListeningWave(ctx, cx, cy, R, rs.t, coreColor);
      break;
    case "speaking":
      drawSpeakingBars(ctx, cx, cy, R, rs, coreColor);
      break;
    case "processing":
      drawProcessingWedges(ctx, cx, cy, R, rs.t, coreColor);
      break;
    case "success":
      drawSuccessRings(ctx, cx, cy, R, rs.t, coreColor);
      break;
    case "thinking":
      drawThinkingHex(ctx, cx, cy, R, spin * 1.4, coreColor);
      break;
    case "error":
      drawErrorGlitches(ctx, cx, cy, R, rs.t);
      break;
  }
  ctx.restore();

  // ─── Final pinpoint flare ───
  drawCorePin(ctx, cx, cy, R, rs.t, state, coreColor);
}

// ─── Projection helpers (no allocation in hot path) ──
let _px = 0,
  _py = 0,
  _pz = 0;

function project(
  lx: number,
  ly: number,
  lz: number,
  cs: number,
  ss: number,
  ct: number,
  st: number,
  cx: number,
  cy: number,
  R: number,
): void {
  const sx = cs * lx + ss * lz;
  const sz = -ss * lx + cs * lz;
  const ty = ct * ly - st * sz;
  const tz = st * ly + ct * sz;
  _px = cx + sx * R;
  _py = cy + ty * R;
  _pz = tz;
}

// ─── Stamp blit helper ───
function blit(
  ctx: CanvasRenderingContext2D,
  stamp: HTMLCanvasElement,
  x: number,
  y: number,
  size: number,
  alpha: number,
): void {
  ctx.globalAlpha = alpha;
  const half = size / 2;
  ctx.drawImage(stamp, x - half, y - half, size, size);
}

// ─────────────────────────────────────────────────────────
// Element renderers
// ─────────────────────────────────────────────────────────
function drawAtmosphere(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  color: string,
): void {
  const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.7);
  grad.addColorStop(0, withAlpha(color, 0.12));
  grad.addColorStop(0.45, withAlpha(color, 0.04));
  grad.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = grad;
  ctx.fillRect(cx - R * 1.75, cy - R * 1.75, R * 3.5, R * 3.5);
}

function drawCurvePoints(
  ctx: CanvasRenderingContext2D,
  cache: SphereCache,
  cs: number,
  ss: number,
  ct: number,
  st: number,
  cx: number,
  cy: number,
  R: number,
  t: number,
  back: boolean,
): void {
  if (!cache.stamp) return;
  const stamp = cache.stamp;
  for (const curve of cache.curves) {
    const pts = curve.points;
    const len = pts.length;
    const baseSize = 4.5;
    for (let i = 0; i < len; i++) {
      const p = pts[i];
      project(p.x, p.y, p.z, cs, ss, ct, st, cx, cy, R);
      const facing = (_pz + 1) * 0.5; // 0=back, 1=front
      if ((back && facing > 0.5) || (!back && facing <= 0.5)) continue;

      // Per-point twinkle for "data flow" feel.
      const tw = Math.sin(t * 1.6 + p.phase) * 0.5 + 0.5;
      // Centre-bright, edge-dim — silhouette concentration.
      const radial = Math.hypot(_px - cx, _py - cy) / R; // 0..1
      const centerBoost = Math.max(0, 1 - radial * 1.05);
      const a =
        (back ? 0.10 : 0.55) *
        curve.brightness *
        (0.35 + tw * 0.65) *
        (0.4 + centerBoost * 0.6);
      const sz = baseSize * (0.6 + facing * 1.3) * (0.5 + tw * 0.7);
      blit(ctx, stamp, _px, _py, sz, a);
    }
  }
  ctx.globalAlpha = 1;
}

function drawSurface(
  ctx: CanvasRenderingContext2D,
  cache: SphereCache,
  cs: number,
  ss: number,
  ct: number,
  st: number,
  cx: number,
  cy: number,
  R: number,
  t: number,
  back: boolean,
): void {
  if (!cache.stamp) return;
  const stamp = cache.stamp;
  for (const sp of cache.surface) {
    project(sp.x, sp.y, sp.z, cs, ss, ct, st, cx, cy, R);
    const facing = (_pz + 1) * 0.5;
    if ((back && facing > 0.5) || (!back && facing <= 0.5)) continue;
    const tw = Math.sin(t * sp.speed + sp.phase) * 0.5 + 0.5;
    if (tw < 0.35) continue;
    const radial = Math.hypot(_px - cx, _py - cy) / R;
    const centerBoost = Math.max(0, 1 - radial * 1.0);
    const a =
      (back ? 0.06 : 0.32) *
      tw *
      (0.5 + centerBoost * 0.5) *
      (0.6 + facing * 0.6);
    const sz = 3.0 * sp.scale * (0.6 + facing * 1.0) * (0.5 + tw * 0.7);
    blit(ctx, stamp, _px, _py, sz, a);
  }
  ctx.globalAlpha = 1;
}

function drawVolume(
  ctx: CanvasRenderingContext2D,
  cache: SphereCache,
  cs: number,
  ss: number,
  ct: number,
  st: number,
  cx: number,
  cy: number,
  R: number,
  t: number,
  backOnly: boolean,
): void {
  if (!cache.stamp) return;
  const stamp = cache.stamp;
  for (const vp of cache.volume) {
    project(vp.x, vp.y, vp.z, cs, ss, ct, st, cx, cy, R);
    const facing = (_pz + 1) * 0.5;
    if (backOnly && facing > 0.5) continue;
    if (!backOnly && facing <= 0.5) continue;
    const tw = Math.sin(t * vp.speed + vp.phase) * 0.5 + 0.5;
    if (tw < 0.5) continue;
    // Volume points are inside, so brightness is generally lower.
    const a = (backOnly ? 0.05 : 0.18) * tw * (0.5 + facing * 0.5);
    const sz = 2.4 * vp.scale * (0.6 + facing * 0.6);
    blit(ctx, stamp, _px, _py, sz, a);
  }
  ctx.globalAlpha = 1;
}

function drawNodes(
  ctx: CanvasRenderingContext2D,
  cache: SphereCache,
  cs: number,
  ss: number,
  ct: number,
  st: number,
  cx: number,
  cy: number,
  R: number,
  t: number,
): void {
  if (!cache.hotStamp || !cache.stamp) return;
  const hot = cache.hotStamp;
  const soft = cache.stamp;
  for (const n of cache.nodes) {
    project(n.x, n.y, n.z, cs, ss, ct, st, cx, cy, R);
    const facing = (_pz + 1) * 0.5;
    if (facing < 0.4) continue;
    const pulse = Math.sin(t * 2.4 + n.phase) * 0.5 + 0.5;
    const baseSize = 12 * n.weight * (0.6 + facing * 0.8) * (0.7 + pulse * 0.5);
    // Wide soft halo
    blit(ctx, soft, _px, _py, baseSize * 1.8, 0.35 * facing);
    // Hot core
    blit(ctx, hot, _px, _py, baseSize * 0.8, 0.95 * facing * (0.6 + pulse * 0.4));
  }
  ctx.globalAlpha = 1;
}

// ─── Central core mechanism ─────────────────────────────────────
function drawCoreMechanism(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
  state: AriaState,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const isErr = state === "error";
  const accent = isErr ? "#f87171" : color;

  // Wider halo so the core glows through the front hemisphere.
  const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 0.42);
  halo.addColorStop(0, withAlpha(accent, 0.45));
  halo.addColorStop(0.45, withAlpha(accent, 0.14));
  halo.addColorStop(1, withAlpha(accent, 0));
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cx, cy, R * 0.42, 0, TAU);
  ctx.fill();

  const lensRx = R * 0.20;
  const lensRy = R * 0.085;
  const tilt = Math.sin(t * 0.4) * 0.10;

  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(tilt);

  ctx.strokeStyle = withAlpha(accent, 0.65);
  ctx.lineWidth = 1.3;
  ctx.beginPath();
  ctx.ellipse(0, 0, lensRx, lensRy, 0, 0, TAU);
  ctx.stroke();

  for (let i = 1; i <= 5; i++) {
    const k = i / 6;
    ctx.strokeStyle = withAlpha(accent, 0.30 + (1 - k) * 0.35);
    ctx.lineWidth = 0.7;
    ctx.beginPath();
    ctx.ellipse(0, 0, lensRx * (1 - k * 0.85), lensRy * (1 - k * 0.7), 0, 0, TAU);
    ctx.stroke();
  }

  // Iris ticks.
  for (let i = 0; i < 28; i++) {
    const a = (i / 28) * TAU;
    const x1 = Math.cos(a) * lensRx;
    const y1 = Math.sin(a) * lensRy;
    const x2 = Math.cos(a) * lensRx * 1.18;
    const y2 = Math.sin(a) * lensRy * 1.4;
    ctx.strokeStyle = withAlpha(accent, 0.4);
    ctx.lineWidth = 0.6;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }

  // Scan line.
  const scanY = Math.sin(t * 1.6) * lensRy * 0.7;
  const scanGrad = ctx.createLinearGradient(-lensRx, scanY, lensRx, scanY);
  scanGrad.addColorStop(0, withAlpha(accent, 0));
  scanGrad.addColorStop(0.5, withAlpha(accent, 0.85));
  scanGrad.addColorStop(1, withAlpha(accent, 0));
  ctx.strokeStyle = scanGrad;
  ctx.lineWidth = 0.9;
  ctx.beginPath();
  ctx.moveTo(-lensRx * 0.95, scanY);
  ctx.lineTo(lensRx * 0.95, scanY);
  ctx.stroke();

  // Spindle (tiny vertical column through the lens).
  const spindle = ctx.createLinearGradient(0, -lensRy * 1.7, 0, lensRy * 1.7);
  spindle.addColorStop(0, withAlpha(accent, 0));
  spindle.addColorStop(0.5, withAlpha(accent, 0.6));
  spindle.addColorStop(1, withAlpha(accent, 0));
  ctx.strokeStyle = spindle;
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(0, -lensRy * 1.7);
  ctx.lineTo(0, lensRy * 1.7);
  ctx.stroke();

  // White-hot pinpoint at the centre.
  const pulse = 0.7 + Math.sin(t * 2.2) * 0.3;
  const pin = ctx.createRadialGradient(0, 0, 0, 0, 0, R * 0.06);
  pin.addColorStop(0, "#ffffff");
  pin.addColorStop(0.45, withAlpha(accent, 1));
  pin.addColorStop(1, withAlpha(accent, 0));
  ctx.fillStyle = pin;
  ctx.beginPath();
  ctx.arc(0, 0, R * 0.06 * pulse, 0, TAU);
  ctx.fill();

  ctx.restore();
  ctx.restore();
}

function drawCorePin(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
  state: AriaState,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const pulse = 0.85 + Math.sin(t * (state === "success" ? 3.2 : 1.8)) * 0.15;
  const r = R * 0.025 * pulse;
  const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 4);
  g.addColorStop(0, "rgba(255,255,255,0.95)");
  g.addColorStop(0.4, withAlpha(color, 0.85));
  g.addColorStop(1, withAlpha(color, 0));
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(cx, cy, r * 4, 0, TAU);
  ctx.fill();
  ctx.restore();
}

// ─── Pedestal + beam ──
function drawPlatform(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  for (let i = 0; i < 7; i++) {
    const k = i / 6;
    const rx = R * (0.55 + k * 1.55);
    const ry = rx * 0.18;
    ctx.strokeStyle = withAlpha(color, (1 - k) * 0.18 + 0.05);
    ctx.lineWidth = i === 0 ? 1.6 : 0.8;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, TAU);
    ctx.stroke();
  }
  const tickCount = 36;
  const outerRx = R * 2.05;
  const outerRy = outerRx * 0.18;
  for (let i = 0; i < tickCount; i++) {
    const ang = (i / tickCount) * TAU + t * 0.05;
    const px = cx + outerRx * Math.cos(ang);
    const py = cy + outerRy * Math.sin(ang);
    const len = i % 6 === 0 ? 8 : 3;
    const dx = Math.cos(ang);
    const dy = Math.sin(ang) * 0.18;
    ctx.strokeStyle = withAlpha(color, 0.22);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px, py);
    ctx.lineTo(px + dx * len, py + dy * len);
    ctx.stroke();
  }
  ctx.restore();
}

function drawBeam(
  ctx: CanvasRenderingContext2D,
  cx: number,
  yTop: number,
  yBottom: number,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const grad = ctx.createLinearGradient(cx, yTop, cx, yBottom);
  grad.addColorStop(0, withAlpha(color, 0.55));
  grad.addColorStop(1, withAlpha(color, 0));
  ctx.fillStyle = grad;
  const h = yBottom - yTop;
  ctx.beginPath();
  ctx.moveTo(cx - 2, yTop);
  ctx.lineTo(cx + 2, yTop);
  ctx.lineTo(cx + h * 0.07, yBottom);
  ctx.lineTo(cx - h * 0.07, yBottom);
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

// ─── State overlays (compact) ──
function drawListeningWave(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  ctx.strokeStyle = withAlpha(color, 0.85);
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  const N = 80;
  for (let i = 0; i <= N; i++) {
    const x = cx - R + (i / N) * R * 2;
    const phase = (i / N) * 6 + t * 4;
    const env = Math.sin((i / N) * Math.PI);
    const y = cy + Math.sin(phase) * env * R * 0.18;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.stroke();
  ctx.restore();
}

function drawSpeakingBars(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  rs: RenderState,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const bars = 24;
  const barW = (R * 1.4) / bars;
  for (let i = 0; i < bars; i++) {
    const k = i - bars / 2;
    const env = Math.exp(-Math.pow(k / (bars * 0.35), 2));
    const local = Math.sin(rs.t * 12 + i * 0.6) * 0.5 + 0.5;
    const h = R * 0.55 * env * (0.25 + local * (0.6 + rs.voiceAmp * 0.4));
    const x = cx + (i - bars / 2) * barW;
    const grad = ctx.createLinearGradient(0, cy - h, 0, cy + h);
    grad.addColorStop(0, withAlpha(color, 0));
    grad.addColorStop(0.5, withAlpha(color, 0.95));
    grad.addColorStop(1, withAlpha(color, 0));
    ctx.fillStyle = grad;
    ctx.fillRect(x - barW * 0.35, cy - h, barW * 0.7, h * 2);
  }
  ctx.restore();
}

function drawProcessingWedges(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  for (let i = 0; i < 4; i++) {
    const ang = t * 2.2 + (i / 4) * TAU;
    const grad = ctx.createConicGradient(ang, cx, cy);
    grad.addColorStop(0, withAlpha(color, 0.4));
    grad.addColorStop(0.06, withAlpha(color, 0));
    grad.addColorStop(1, withAlpha(color, 0));
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, R * 0.95, 0, TAU);
    ctx.fill();
  }
  ctx.restore();
}

function drawSuccessRings(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  for (let i = 0; i < 3; i++) {
    const phase = (t * 0.6 + i / 3) % 1;
    const r = R * (0.4 + phase * 0.7);
    ctx.strokeStyle = withAlpha(color, (1 - phase) * 0.55);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, TAU);
    ctx.stroke();
  }
  ctx.restore();
}

function drawThinkingHex(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  spin: number,
  color: string,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const rx = R * 0.15;
  ctx.translate(cx, cy);
  ctx.rotate(spin);
  ctx.strokeStyle = withAlpha(color, 0.7);
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * TAU;
    const x = Math.cos(a) * rx;
    const y = Math.sin(a) * rx;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  ctx.stroke();
  ctx.restore();
}

function drawErrorGlitches(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  R: number,
  t: number,
): void {
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const seed = Math.floor(t * 7);
  for (let i = 0; i < 18; i++) {
    const a1 = rng(seed * 1000 + i) * TAU;
    const a2 = a1 + (rng(seed * 2000 + i) - 0.5) * 0.6;
    const r1 = R * (0.5 + rng(seed * 3000 + i) * 0.5);
    const r2 = R * (0.5 + rng(seed * 4000 + i) * 0.5);
    const x1 = cx + Math.cos(a1) * r1;
    const y1 = cy + Math.sin(a1) * r1;
    const x2 = cx + Math.cos(a2) * r2;
    const y2 = cy + Math.sin(a2) * r2;
    const alpha = 0.3 + rng(seed * 5000 + i) * 0.5;
    ctx.strokeStyle = `rgba(248, 113, 113, ${alpha})`;
    ctx.lineWidth = 0.8;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }
  ctx.restore();
}

// ─── Color helper ─────────────────────────────────────────
function withAlpha(hex: string, a: number): string {
  let r = 0,
    g = 0,
    b = 0;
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
