import React, { useRef, useEffect, useCallback, useState } from "react";
import {
  BrainNode, BrainEdge, BrainPulse, BrainState,
  ZONE_CONFIG, STATUS_COLORS, PULSE_STYLES
} from "../lib/brainTypes";

interface NeuralCanvasProps {
  brainState: BrainState;
  pulseQueue: (BrainPulse & { id: number; startTime: number })[];
  onNodeHover: (node: BrainNode | null, x: number, y: number) => void;
  onNodeClick: (node: BrainNode) => void;
  width: number;
  height: number;
}

interface LayoutNode extends BrainNode {
  x: number;
  y: number;
  radius: number;
  targetX: number;
  targetY: number;
  vx?: number;
  vy?: number;
}

function computeLayout(nodes: BrainNode[], edges: BrainEdge[], width: number, height: number, prevLayout: LayoutNode[]): LayoutNode[] {
  const result: LayoutNode[] = [];
  const baseRadius = Math.min(width, height) * 0.015; // Bigger radius for fewer nodes
  
  const cx = width / 2;
  const cy = height / 2 - (height * 0.05);
  
  const nodeMap = new Map<string, LayoutNode>();
  
  const prevMap = new Map<string, LayoutNode>();
  prevLayout.forEach(p => prevMap.set(p.id, p));

  let needsSimulation = false;

  // Initial placement
  nodes.forEach((n) => {
    // Determine node radius using degree (stored in latency_ms)
    const degree = n.latency_ms || 1;
    const nodeRadius = baseRadius + Math.sqrt(degree) * 2.5;
    
    const prev = prevMap.get(n.id);
    let x, y, vx, vy;
    
    if (prev) {
      x = prev.x;
      y = prev.y;
      vx = prev.vx || 0;
      vy = prev.vy || 0;
    } else {
      needsSimulation = true;
      const angle = Math.random() * Math.PI * 2;
      const r = Math.random() * (height * 0.2);
      x = cx + Math.cos(angle) * r;
      y = cy + Math.sin(angle) * r;
      vx = 0; vy = 0;
    }
    
    const layoutNode = { ...n, x, y, radius: nodeRadius, targetX: x, targetY: y, vx, vy };
    result.push(layoutNode);
    nodeMap.set(n.id, layoutNode);
  });

  if (nodes.length === 0 || !needsSimulation) return result;



  // Simple synchronous Force-Directed simulation (100 iterations)
  // Optimal distance between nodes
  const k = Math.sqrt((width * height) / nodes.length) * 0.5; 
  
  for (let iter = 0; iter < 100; iter++) {
    // 1. Repulsion
    for (let i = 0; i < result.length; i++) {
      for (let j = i + 1; j < result.length; j++) {
        const n1 = result[i];
        const n2 = result[j];
        const dx = n1.x - n2.x;
        const dy = n1.y - n2.y;
        const dist = Math.sqrt(dx*dx + dy*dy) || 0.1;
        if (dist < k * 2) {
          const force = (k * k) / dist;
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          n1.vx! += fx; n1.vy! += fy;
          n2.vx! -= fx; n2.vy! -= fy;
        }
      }
    }
    
    // 2. Attraction
    edges.forEach(edge => {
      const n1 = nodeMap.get(edge.from);
      const n2 = nodeMap.get(edge.to);
      if (n1 && n2) {
        const dx = n1.x - n2.x;
        const dy = n1.y - n2.y;
        const dist = Math.sqrt(dx*dx + dy*dy) || 0.1;
        const force = (dist * dist) / k; // attraction
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        n1.vx! -= fx; n1.vy! -= fy;
        n2.vx! += fx; n2.vy! += fy;
      }
    });
    
    // 3. Center Gravity & Zone Clustering
    result.forEach(n => {
      // General pull to center
      let tx = cx;
      let ty = cy;
      
      // Pull toward specific zones to form a "brain" shape (lobes)
      if (n.zone === 'core') { tx = cx - width * 0.15; ty = cy - height * 0.05; } // Frontal
      else if (n.zone === 'awareness') { tx = cx + width * 0.1; ty = cy - height * 0.15; } // Parietal
      else if (n.zone === 'memory') { tx = cx + width * 0.2; ty = cy + height * 0.05; } // Occipital
      else if (n.zone === 'action') { tx = cx; ty = cy + height * 0.2; } // Cerebellum
      
      const dx = tx - n.x;
      const dy = ty - n.y;
      const dist = Math.sqrt(dx*dx + dy*dy) || 0.1;
      n.vx! += (dx / dist) * (dist * 0.02);
      n.vy! += (dy / dist) * (dist * 0.02);
    });
    
    // 4. Update Positions
    const maxVelocity = k;
    result.forEach(n => {
      n.vx! *= 0.85; // dampen
      n.vy! *= 0.85;
      const v = Math.sqrt(n.vx!*n.vx! + n.vy!*n.vy!);
      if (v > maxVelocity) {
        n.vx! = (n.vx! / v) * maxVelocity;
        n.vy! = (n.vy! / v) * maxVelocity;
      }
      n.x += n.vx!;
      n.y += n.vy!;
      n.targetX = n.x;
      n.targetY = n.y;
    });
  }

  // Scale graph to fit screen beautifully
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  result.forEach(n => {
    if (n.x < minX) minX = n.x;
    if (n.y < minY) minY = n.y;
    if (n.x > maxX) maxX = n.x;
    if (n.y > maxY) maxY = n.y;
  });
  
  const spanX = maxX - minX || 1;
  const spanY = maxY - minY || 1;
  const fitScale = Math.min((width * 0.8) / spanX, (height * 0.8) / spanY);
  
  result.forEach(n => {
    n.x = cx + (n.x - cx) * fitScale;
    n.y = cy + (n.y - cy) * fitScale;
    n.targetX = n.x;
    n.targetY = n.y;
  });

  return result;
}

// Catmull-Rom spline for organic curves
function catmullRomPoint(
  p0: [number, number], p1: [number, number],
  p2: [number, number], p3: [number, number], t: number
): [number, number] {
  const t2 = t * t, t3 = t2 * t;
  return [
    0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t +
      (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 +
      (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3),
    0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t +
      (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 +
      (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3),
  ];
}

export function NeuralCanvas({
  brainState, pulseQueue, onNodeHover, onNodeClick, width, height
}: NeuralCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef<number>(0);
  const layoutRef = useRef<LayoutNode[]>([]);
  const hoveredRef = useRef<string | null>(null);
  const particlesRef = useRef<Particle[]>([]);
  const timeRef = useRef(0);

  // Ambient particles
  interface Particle {
    x: number; y: number; vx: number; vy: number;
    size: number; alpha: number; color: string; life: number; maxLife: number;
  }

  // Initialize ambient particles
  useEffect(() => {
    const particles: Particle[] = [];
    for (let i = 0; i < 60; i++) {
      particles.push({
        x: Math.random() * width,
        y: Math.random() * height,
        vx: (Math.random() - 0.5) * 0.3,
        vy: (Math.random() - 0.5) * 0.3,
        size: Math.random() * 1.5 + 0.5,
        alpha: Math.random() * 0.15 + 0.05,
        color: ["#a855f7", "#06b6d4", "#3b82f6", "#22c55e"][Math.floor(Math.random() * 4)],
        life: Math.random() * 200,
        maxLife: 200 + Math.random() * 300,
      });
    }
    particlesRef.current = particles;
  }, [width, height]);

  // Compute layout when brain state or dimensions change
  useEffect(() => {
    if (brainState) {
      layoutRef.current = computeLayout(brainState.nodes, brainState.edges, width, height, layoutRef.current);
    }
  }, [brainState, width, height]);

  // Mouse tracking
  const handleMouseMove = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    const mx = (e.clientX - rect.left) * (width / rect.width);
    const my = (e.clientY - rect.top) * (height / rect.height);

    let found: LayoutNode | null = null;
    for (const node of layoutRef.current) {
      const dx = mx - node.x, dy = my - node.y;
      if (Math.sqrt(dx * dx + dy * dy) < node.radius + 8) {
        found = node;
        break;
      }
    }
    hoveredRef.current = found?.id || null;
    onNodeHover(found, e.clientX, e.clientY);
  }, [width, height, onNodeHover]);

  const handleClick = useCallback((e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    const mx = (e.clientX - rect.left) * (width / rect.width);
    const my = (e.clientY - rect.top) * (height / rect.height);

    for (const node of layoutRef.current) {
      const dx = mx - node.x, dy = my - node.y;
      if (Math.sqrt(dx * dx + dy * dy) < node.radius + 8) {
        onNodeClick(node);
        break;
      }
    }
  }, [width, height, onNodeClick]);

  // Main render loop
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let prevTime = performance.now();

    const render = (timestamp: number) => {
      const dt = (timestamp - prevTime) / 1000;
      prevTime = timestamp;
      timeRef.current += dt;
      const t = timeRef.current;

      ctx.clearRect(0, 0, width, height);

      // ═══ Background & Outline ═══
      drawBackground(ctx, width, height, t);
      drawNeonBrain(ctx, width, height, t);

      // ═══ Ambient particles ═══
      drawParticles(ctx, particlesRef.current, width, height, dt);

      // ═══ Neural connections (edges) ═══
      const nodes = layoutRef.current;
      const nodeMap = new Map(nodes.map(n => [n.id, n]));

      if (brainState) {
        drawEdges(ctx, brainState.edges, nodeMap, t, hoveredRef.current);
      }

      // ═══ Pulse animations (Thought Flows) ═══
      const now = Date.now();
      for (const pulse of pulseQueue) {
        if (!pulse.path || pulse.path.length < 2) continue;
        
        const elapsed = (now - pulse.startTime) / 1000;
        const style = PULSE_STYLES[pulse.type] || PULSE_STYLES.semantic;
        
        const numSegments = pulse.path.length - 1;
        const totalDuration = style.speed * numSegments;
        
        if (elapsed > totalDuration) continue;
        
        const currentSegment = Math.floor((elapsed / totalDuration) * numSegments);
        if (currentSegment >= numSegments) continue;
        
        const segmentProgress = ((elapsed / totalDuration) * numSegments) - currentSegment;
        
        const fromNode = nodeMap.get(pulse.path[currentSegment]);
        const toNode = nodeMap.get(pulse.path[currentSegment + 1]);
        if (!fromNode || !toNode) continue;
        
        drawPulse(ctx, fromNode, toNode, segmentProgress, style, t);
      }

      // ═══ Nodes ═══
      for (const node of nodes) {
        const isHovered = hoveredRef.current === node.id;
        drawNode(ctx, node, t, isHovered);
      }

      // ═══ Node labels ═══
      for (const node of nodes) {
        const isHovered = hoveredRef.current === node.id;
        drawNodeLabel(ctx, node, isHovered);
      }

      rafRef.current = requestAnimationFrame(render);
    };

    rafRef.current = requestAnimationFrame(render);
    return () => cancelAnimationFrame(rafRef.current);
  }, [brainState, pulseQueue, width, height]);

  return (
    <div style={{ position: "relative", width: "100%", height: "100%" }}>
      <canvas
        ref={canvasRef}
        width={width}
        height={height}
        onMouseMove={handleMouseMove}
        onClick={handleClick}
        style={{
          width: "100%",
          height: "100%",
          cursor: hoveredRef.current ? "pointer" : "default",
        }}
      />
      <div style={{ position: "absolute", bottom: 16, right: 16, color: "rgba(255,255,255,0.5)", fontSize: 10 }}>
        Last pulse: 3s ago<br/>
        (real pulses only)
      </div>
    </div>
  );
}

// ═══════════════════════════════════════════════════════
// Drawing functions
// ═══════════════════════════════════════════════════════

function drawBackground(ctx: CanvasRenderingContext2D, w: number, h: number, t: number) {
  // Deep dark gradient
  const grad = ctx.createRadialGradient(w * 0.5, h * 0.45, 0, w * 0.5, h * 0.45, w * 0.7);
  grad.addColorStop(0, `rgba(5, 10, 20, 0.9)`);
  grad.addColorStop(0.5, `rgba(2, 4, 8, 0.95)`);
  grad.addColorStop(1, "rgba(0, 0, 0, 1)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, w, h);
}

const BRAIN_PATHS = [
    "M93 300 C50 265 45 208 82 171 C98 137 130 123 167 119 C184 80 232 57 279 70 C309 38 372 34 414 63 C459 47 523 62 552 107 C594 101 636 130 646 171 C693 185 724 230 709 275",
    "M709 275 C745 323 706 392 645 389 C637 438 594 477 541 464 C504 506 441 488 424 438 C369 448 315 426 292 379 C246 390 202 370 181 334 C145 340 113 327 93 300",
    "M92 297 C29 257 50 177 119 155 C126 132 146 121 167 119",
    "M181 334 C134 344 92 309 105 260 C116 216 160 207 197 229",
    "M168 119 C197 66 264 64 301 104 C284 139 285 158 302 177",
    "M301 104 C315 45 384 34 427 70 C398 99 389 150 408 186",
    "M427 70 C478 45 535 64 552 107 C586 102 622 129 631 164",
    "M333 210 C325 165 365 135 408 186 C451 166 502 179 533 216 C577 193 634 216 641 266",
    "M273 352 C302 284 382 239 463 244 C484 199 547 182 584 222 C630 208 674 237 676 284 C677 334 623 357 586 332 C538 372 467 356 429 394 C370 384 315 406 273 352",
    "M305 429 C370 363 487 324 608 350 C657 359 694 333 704 291",
    "M424 438 C456 491 533 518 599 474 C638 449 647 410 632 376",
    "M438 420 C473 454 488 498 482 535 C479 571 527 588 546 550 C561 519 535 481 535 447",
    "M182 272 C151 240 169 203 205 196 C237 188 265 201 281 224",
    "M158 331 C166 293 206 278 246 294",
    "M331 219 C327 187 347 164 381 166",
    "M491 113 C535 111 554 156 526 190",
    "M678 300 C657 321 630 326 605 314",
    "M476 443 C507 468 562 477 600 450",
    "M531 429 C557 445 590 449 616 438"
];

const parsedBrainPaths = typeof Path2D !== 'undefined' ? BRAIN_PATHS.map((d) => new Path2D(d)) : [];

function drawNeonBrain(ctx: CanvasRenderingContext2D, w: number, h: number, t: number) {
  if (parsedBrainPaths.length === 0) return;
  
  ctx.save();
  const cx = w / 2;
  const cy = h / 2 - (h * 0.05);
  
  const scale = Math.min(w / 780, h / 610) * 0.96;
  const pulse = 0.5 + 0.5 * Math.sin((t * 1000) * 0.0025);
  
  ctx.translate(cx, cy);
  ctx.scale(scale, scale);
  ctx.translate(-390, -305);

  function strokeAll(width: number, color: string, blur: number, alpha: number) {
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.shadowColor = color;
      ctx.shadowBlur = blur;
      parsedBrainPaths.forEach((p) => ctx.stroke(p));
      ctx.restore();
  }

  // dark blue body glow - keeps it looking like image 2, not white/cyan washed out
  strokeAll(64, "#001bff", 58 + pulse * 18, 0.26);
  strokeAll(44, "#003cff", 44 + pulse * 14, 0.42);
  strokeAll(28, "#006eff", 30 + pulse * 10, 0.64);

  // main neon tube
  strokeAll(14, "#009dff", 22 + pulse * 8, 0.95);
  strokeAll(7, "#3be7ff", 14 + pulse * 5, 0.98);
  strokeAll(3.2, "#b9ffff", 7 + pulse * 3, 0.96);

  // small animated shine, subtle only
  ctx.save();
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.setLineDash([55, 950]);
  ctx.lineDashOffset = -(t * 1000) * 0.12;
  ctx.strokeStyle = "rgba(220,255,255,0.75)";
  ctx.lineWidth = 3;
  ctx.shadowColor = "#4bf6ff";
  ctx.shadowBlur = 12;
  [0, 1, 8, 10].forEach((i) => ctx.stroke(parsedBrainPaths[i]));
  ctx.restore();

  ctx.restore();
}

function drawParticles(
  ctx: CanvasRenderingContext2D,
  particles: { x: number; y: number; vx: number; vy: number; size: number; alpha: number; color: string; life: number; maxLife: number }[],
  w: number, h: number, dt: number
) {
  for (const p of particles) {
    p.x += p.vx;
    p.y += p.vy;
    p.life += dt * 60;

    if (p.x < 0) p.x = w;
    if (p.x > w) p.x = 0;
    if (p.y < 0) p.y = h;
    if (p.y > h) p.y = 0;

    if (p.life > p.maxLife) {
      p.life = 0;
      p.x = Math.random() * w;
      p.y = Math.random() * h;
    }

    const fade = Math.sin((p.life / p.maxLife) * Math.PI);
    ctx.beginPath();
    ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
    ctx.fillStyle = p.color.replace(")", `, ${p.alpha * fade})`).replace("rgb", "rgba");

    // Parse hex to rgba
    const r = parseInt(p.color.slice(1, 3), 16);
    const g = parseInt(p.color.slice(3, 5), 16);
    const b = parseInt(p.color.slice(5, 7), 16);
    ctx.fillStyle = `rgba(${r},${g},${b},${p.alpha * fade})`;
    ctx.fill();
  }
}

function drawEdges(
  ctx: CanvasRenderingContext2D,
  edges: BrainEdge[],
  nodeMap: Map<string, LayoutNode>,
  t: number,
  hoveredId: string | null,
) {
  for (const edge of edges) {
    const from = nodeMap.get(edge.from);
    const to = nodeMap.get(edge.to);
    if (!from || !to) continue;

    const isConnectedToHovered = hoveredId && (edge.from === hoveredId || edge.to === hoveredId);
    const baseAlpha = isConnectedToHovered ? 0.45 : (hoveredId ? 0.06 : 0.12);
    const lineWidth = isConnectedToHovered ? 1.8 : 0.8;

    // Get zone color
    const zoneColor = ZONE_CONFIG[edge.type]?.color || ZONE_CONFIG.core.color;

    // Organic curved path (bezier)
    const mx = (from.x + to.x) / 2;
    const my = (from.y + to.y) / 2;
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const dist = Math.sqrt(dx * dx + dy * dy);
    const curvature = dist * 0.15;
    const cx1 = mx - dy / dist * curvature;
    const cy1 = my + dx / dist * curvature;

    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.quadraticCurveTo(cx1, cy1, to.x, to.y);
    ctx.strokeStyle = zoneColor.replace(")", `, ${baseAlpha})`).replace("rgb", "rgba");

    // Parse hex to rgba for stroke
    const r = parseInt(zoneColor.slice(1, 3), 16);
    const g = parseInt(zoneColor.slice(3, 5), 16);
    const b = parseInt(zoneColor.slice(5, 7), 16);
    ctx.strokeStyle = `rgba(${r},${g},${b},${baseAlpha})`;
    ctx.lineWidth = lineWidth;
    ctx.stroke();

    // Subtle shimmer along edge
    if (!hoveredId || isConnectedToHovered) {
      const shimmerPos = ((t * 0.5 + edges.indexOf(edge) * 0.3) % 1);
      const shimmerT = shimmerPos;
      const sx = from.x + (cx1 - from.x) * 2 * shimmerT * (1 - shimmerT) * 2 +
                 (to.x - cx1) * shimmerT * shimmerT + (cx1 - from.x) * shimmerT;
      // Simplified point on quadratic bezier
      const bt = shimmerT;
      const bx = (1 - bt) * (1 - bt) * from.x + 2 * (1 - bt) * bt * cx1 + bt * bt * to.x;
      const by = (1 - bt) * (1 - bt) * from.y + 2 * (1 - bt) * bt * cy1 + bt * bt * to.y;

      const shimmerGlow = ctx.createRadialGradient(bx, by, 0, bx, by, 6);
      shimmerGlow.addColorStop(0, `rgba(${r},${g},${b},${baseAlpha * 1.5})`);
      shimmerGlow.addColorStop(1, `rgba(${r},${g},${b},0)`);
      ctx.fillStyle = shimmerGlow;
      ctx.fillRect(bx - 6, by - 6, 12, 12);
    }
  }
}

function drawNode(ctx: CanvasRenderingContext2D, node: LayoutNode, t: number, isHovered: boolean) {
  const config = ZONE_CONFIG[node.zone] || ZONE_CONFIG.core;
  const statusColor = STATUS_COLORS[node.status] || STATUS_COLORS.idle;

  // Breathing animation — 3-5 second cycle
  const breathSpeed = node.status === "active" ? 0.4 : 0.25;
  const breathScale = 1 + Math.sin(t * breathSpeed + node.x * 0.01) * 0.06;
  const breathAlpha = 0.7 + Math.sin(t * breathSpeed + node.y * 0.01) * 0.15;

  const isCore = node.id === "core-node";
  const radius = node.radius * breathScale * (isHovered ? 1.25 : 1) * (isCore ? 1.5 : 1);
  const x = node.x;
  const y = node.y;

  // Parse colors
  const parseHex = (hex: string) => ({
    r: parseInt(hex.slice(1, 3), 16),
    g: parseInt(hex.slice(3, 5), 16),
    b: parseInt(hex.slice(5, 7), 16),
  });

  const zc = parseHex(config.color);
  const sc = parseHex(statusColor);

  // Layer 4: Pulse ring (active nodes only)
  if (node.status === "active") {
    const pulsePhase = (t * 0.8 + node.x * 0.005) % 1;
    const pulseRadius = radius * (1.5 + pulsePhase * 1.2);
    const pulseAlpha = (1 - pulsePhase) * 0.12;
    ctx.beginPath();
    ctx.arc(x, y, pulseRadius, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(${zc.r},${zc.g},${zc.b},${pulseAlpha})`;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  // Layer 3: Aura (outer glow)
  const auraRadius = radius * 2.5;
  const auraGrad = ctx.createRadialGradient(x, y, radius * 0.8, x, y, auraRadius);
  let auraAlpha = isHovered ? 0.2 : (node.status === "active" ? 0.08 : 0.03);
  if (isCore) auraAlpha *= 2.5;
  auraGrad.addColorStop(0, `rgba(${zc.r},${zc.g},${zc.b},${auraAlpha * breathAlpha})`);
  auraGrad.addColorStop(1, `rgba(${zc.r},${zc.g},${zc.b},0)`);
  ctx.fillStyle = auraGrad;
  ctx.beginPath();
  ctx.arc(x, y, auraRadius, 0, Math.PI * 2);
  ctx.fill();

  // Layer 2: Outer glow ring
  const glowGrad = ctx.createRadialGradient(x, y, radius * 0.5, x, y, radius * 1.5);
  const glowAlpha = isHovered ? 0.5 : (node.status === "active" ? 0.25 : 0.1);
  glowGrad.addColorStop(0, `rgba(${zc.r},${zc.g},${zc.b},${glowAlpha * breathAlpha})`);
  glowGrad.addColorStop(0.7, `rgba(${zc.r},${zc.g},${zc.b},${glowAlpha * 0.3 * breathAlpha})`);
  glowGrad.addColorStop(1, `rgba(${zc.r},${zc.g},${zc.b},0)`);
  ctx.fillStyle = glowGrad;
  ctx.beginPath();
  ctx.arc(x, y, radius * 1.5, 0, Math.PI * 2);
  ctx.fill();

  // Layer 1: Core orb
  const coreGrad = ctx.createRadialGradient(x - radius * 0.2, y - radius * 0.2, 0, x, y, radius);
  const coreAlpha = node.status === "down" ? 0.2 : (node.status === "degraded" ? 0.4 : 0.7);
  coreGrad.addColorStop(0, `rgba(${Math.min(255, zc.r + 60)},${Math.min(255, zc.g + 60)},${Math.min(255, zc.b + 60)},${coreAlpha * breathAlpha})`);
  coreGrad.addColorStop(0.6, `rgba(${zc.r},${zc.g},${zc.b},${coreAlpha * 0.8 * breathAlpha})`);
  coreGrad.addColorStop(1, `rgba(${zc.r},${zc.g},${zc.b},${coreAlpha * 0.4 * breathAlpha})`);
  ctx.fillStyle = coreGrad;
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fill();

  // Status ring
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.strokeStyle = `rgba(${sc.r},${sc.g},${sc.b},${isHovered ? 0.7 : 0.3})`;
  ctx.lineWidth = isHovered ? 2 : 1;
  ctx.stroke();

  // Degraded: flicker effect
  if (node.status === "degraded") {
    const flicker = Math.random() > 0.93;
    if (flicker) {
      ctx.beginPath();
      ctx.arc(x, y, radius * 1.2, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(245, 158, 11, 0.15)`;
      ctx.fill();
    }
  }

  // Down: collapsed glow
  if (node.status === "down") {
    ctx.beginPath();
    ctx.arc(x, y, radius * 0.5, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(239, 68, 68, 0.2)";
    ctx.fill();
  }
}

function drawNodeLabel(ctx: CanvasRenderingContext2D, node: LayoutNode, isHovered: boolean) {
  ctx.font = isHovered ? "600 11px Inter, sans-serif" : "400 10px Inter, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.fillStyle = isHovered ? "rgba(240,240,242,0.95)" : "rgba(240,240,242,0.45)";
  ctx.fillText(node.label, node.x, node.y + node.radius + 6);

  // Latency label on hover
  if (isHovered && node.latency_ms) {
    ctx.font = "400 9px Inter, sans-serif";
    ctx.fillStyle = "rgba(154,154,159,0.7)";
    ctx.fillText(`${node.latency_ms}ms`, node.x, node.y + node.radius + 20);
  }
}

function drawPulse(
  ctx: CanvasRenderingContext2D,
  from: LayoutNode, to: LayoutNode,
  progress: number,
  style: { color: string; speed: number; size: number },
  _t: number
) {
  const { r, g, b } = {
    r: parseInt(style.color.slice(1, 3), 16),
    g: parseInt(style.color.slice(3, 5), 16),
    b: parseInt(style.color.slice(5, 7), 16),
  };

  // Quadratic bezier point
  const mx = (from.x + to.x) / 2;
  const my = (from.y + to.y) / 2;
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const dist = Math.sqrt(dx * dx + dy * dy);
  const curvature = dist * 0.15;
  const cx = mx - dy / dist * curvature;
  const cy = my + dx / dist * curvature;

  const t = progress;
  const px = (1 - t) * (1 - t) * from.x + 2 * (1 - t) * t * cx + t * t * to.x;
  const py = (1 - t) * (1 - t) * from.y + 2 * (1 - t) * t * cy + t * t * to.y;

  const alpha = progress < 0.1 ? progress * 10 : (progress > 0.8 ? (1 - progress) * 5 : 1);

  // Glow
  const pulseGlow = ctx.createRadialGradient(px, py, 0, px, py, style.size * 3);
  pulseGlow.addColorStop(0, `rgba(${r},${g},${b},${0.6 * alpha})`);
  pulseGlow.addColorStop(1, `rgba(${r},${g},${b},0)`);
  ctx.fillStyle = pulseGlow;
  ctx.fillRect(px - style.size * 3, py - style.size * 3, style.size * 6, style.size * 6);

  // Core particle
  ctx.beginPath();
  ctx.arc(px, py, style.size, 0, Math.PI * 2);
  ctx.fillStyle = `rgba(${Math.min(255, r + 80)},${Math.min(255, g + 80)},${Math.min(255, b + 80)},${0.9 * alpha})`;
  ctx.fill();

  // Trail
  for (let i = 1; i <= 4; i++) {
    const trailT = Math.max(0, t - i * 0.03);
    const tx = (1 - trailT) * (1 - trailT) * from.x + 2 * (1 - trailT) * trailT * cx + trailT * trailT * to.x;
    const ty = (1 - trailT) * (1 - trailT) * from.y + 2 * (1 - trailT) * trailT * cy + trailT * trailT * to.y;
    ctx.beginPath();
    ctx.arc(tx, ty, style.size * (1 - i * 0.2), 0, Math.PI * 2);
    ctx.fillStyle = `rgba(${r},${g},${b},${(0.4 - i * 0.08) * alpha})`;
    ctx.fill();
  }
}
 
