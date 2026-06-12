// Three.js particle orb. Reacts to ARIA's voice state and audio level.
//
// States:
//   idle      → slow breathing
//   listening → expand + pulse
//   thinking  → faster rotation, tighter
//   speaking  → audio-reactive scale + color shimmer
//   error     → brief red pulse, then return to idle

import * as THREE from "three";

export type OrbState =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "error";

export class AriaOrb {
  private canvas: HTMLCanvasElement;
  private renderer: THREE.WebGLRenderer;
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private points: THREE.Points;
  private innerCore: THREE.Mesh;
  private state: OrbState = "idle";
  private audioLevel = 0;
  private targetAudioLevel = 0;
  private clock = new THREE.Clock();
  private resizeObserver: ResizeObserver | null = null;
  private animationId: number | null = null;
  private errorTimer: number | null = null;

  private readonly baseColor = new THREE.Color(0x7ea2f6);
  private readonly listenColor = new THREE.Color(0x9ec1ff);
  private readonly thinkColor = new THREE.Color(0xffd29a);
  private readonly speakColor = new THREE.Color(0xb4ff9a);
  private readonly errorColor = new THREE.Color(0xff6b8a);

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas;
    this.renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
    });
    this.renderer.setPixelRatio(window.devicePixelRatio);

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
    this.camera.position.set(0, 0, 3.4);

    this.points = this.buildParticles();
    this.scene.add(this.points);

    this.innerCore = this.buildInnerCore();
    this.scene.add(this.innerCore);

    this.scene.add(new THREE.AmbientLight(0xffffff, 0.6));
    const point = new THREE.PointLight(0xa6c1ff, 0.7, 20);
    point.position.set(2, 3, 5);
    this.scene.add(point);

    this.handleResize();
    if (typeof ResizeObserver !== "undefined") {
      this.resizeObserver = new ResizeObserver(() => this.handleResize());
      this.resizeObserver.observe(canvas);
    } else {
      window.addEventListener("resize", () => this.handleResize());
    }
  }

  // ── public API ───────────────────────────────────────────────────────

  start(): void {
    if (this.animationId !== null) return;
    this.clock.start();
    const tick = () => {
      this.update();
      this.renderer.render(this.scene, this.camera);
      this.animationId = window.requestAnimationFrame(tick);
    };
    tick();
  }

  stop(): void {
    if (this.animationId !== null) {
      window.cancelAnimationFrame(this.animationId);
      this.animationId = null;
    }
  }

  setOrbState(state: OrbState): void {
    if (state === this.state) return;
    this.state = state;
    if (state === "error") {
      if (this.errorTimer !== null) window.clearTimeout(this.errorTimer);
      this.errorTimer = window.setTimeout(() => {
        if (this.state === "error") this.state = "idle";
      }, 1200);
    }
  }

  setAudioLevel(level: number): void {
    this.targetAudioLevel = THREE.MathUtils.clamp(level, 0, 1);
  }

  // ── construction helpers ─────────────────────────────────────────────

  private buildParticles(): THREE.Points {
    const N = 1800;
    const positions = new Float32Array(N * 3);
    const colors = new Float32Array(N * 3);
    const seeds = new Float32Array(N);
    const radius = 1.05;
    for (let i = 0; i < N; i++) {
      // Even sphere distribution.
      const u = Math.random();
      const v = Math.random();
      const theta = 2 * Math.PI * u;
      const phi = Math.acos(2 * v - 1);
      const r = radius * (0.92 + Math.random() * 0.08);
      const x = r * Math.sin(phi) * Math.cos(theta);
      const y = r * Math.sin(phi) * Math.sin(theta);
      const z = r * Math.cos(phi);
      positions[i * 3 + 0] = x;
      positions[i * 3 + 1] = y;
      positions[i * 3 + 2] = z;
      colors[i * 3 + 0] = this.baseColor.r;
      colors[i * 3 + 1] = this.baseColor.g;
      colors[i * 3 + 2] = this.baseColor.b;
      seeds[i] = Math.random() * Math.PI * 2;
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geom.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    geom.setAttribute("seed", new THREE.BufferAttribute(seeds, 1));

    const tex = this.makeDotTexture();
    const mat = new THREE.PointsMaterial({
      size: 0.045,
      vertexColors: true,
      sizeAttenuation: true,
      map: tex,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      opacity: 0.95,
    });
    return new THREE.Points(geom, mat);
  }

  private buildInnerCore(): THREE.Mesh {
    const geom = new THREE.IcosahedronGeometry(0.55, 2);
    const mat = new THREE.MeshStandardMaterial({
      color: 0x3a4d97,
      emissive: 0x1c2862,
      roughness: 0.4,
      metalness: 0.3,
      transparent: true,
      opacity: 0.55,
      flatShading: true,
    });
    return new THREE.Mesh(geom, mat);
  }

  private makeDotTexture(): THREE.Texture {
    const size = 64;
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext("2d")!;
    const grad = ctx.createRadialGradient(
      size / 2,
      size / 2,
      0,
      size / 2,
      size / 2,
      size / 2,
    );
    grad.addColorStop(0, "rgba(255,255,255,1)");
    grad.addColorStop(0.4, "rgba(255,255,255,0.35)");
    grad.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, size, size);
    const tex = new THREE.Texture(canvas);
    tex.needsUpdate = true;
    return tex;
  }

  // ── per-frame update ────────────────────────────────────────────────

  private update(): void {
    const dt = this.clock.getDelta();
    const t = this.clock.getElapsedTime();
    this.audioLevel += (this.targetAudioLevel - this.audioLevel) * 0.18;

    // State-driven targets.
    let targetScale = 1.0;
    let rotateY = 0.05;
    let rotateX = 0.02;
    let targetColor = this.baseColor;

    switch (this.state) {
      case "idle":
        targetScale = 1.0 + Math.sin(t * 0.7) * 0.03;
        rotateY = 0.04;
        rotateX = 0.015;
        targetColor = this.baseColor;
        break;
      case "listening":
        targetScale = 1.12 + Math.sin(t * 2.5) * 0.06;
        rotateY = 0.08;
        rotateX = 0.04;
        targetColor = this.listenColor;
        break;
      case "thinking":
        targetScale = 0.95 + Math.sin(t * 5.5) * 0.04;
        rotateY = 0.35;
        rotateX = 0.18;
        targetColor = this.thinkColor;
        break;
      case "speaking":
        targetScale = 1.0 + 0.18 * this.audioLevel + Math.sin(t * 9) * 0.02;
        rotateY = 0.18 + 0.4 * this.audioLevel;
        rotateX = 0.06;
        targetColor = this.speakColor;
        break;
      case "error":
        targetScale = 0.95;
        rotateY = 0.15;
        rotateX = 0.05;
        targetColor = this.errorColor;
        break;
    }

    this.points.rotation.y += rotateY * dt;
    this.points.rotation.x += rotateX * dt;
    this.innerCore.rotation.y -= rotateY * 0.5 * dt;
    this.innerCore.rotation.z += rotateX * 0.8 * dt;

    this.points.scale.lerp(
      new THREE.Vector3(targetScale, targetScale, targetScale),
      0.12,
    );
    this.innerCore.scale.lerp(
      new THREE.Vector3(targetScale * 0.95, targetScale * 0.95, targetScale * 0.95),
      0.12,
    );

    // Lerp particle colors and inner core color.
    const colors = this.points.geometry.getAttribute("color") as THREE.BufferAttribute;
    const arr = colors.array as Float32Array;
    for (let i = 0; i < arr.length; i += 3) {
      arr[i] += (targetColor.r - arr[i]) * 0.06;
      arr[i + 1] += (targetColor.g - arr[i + 1]) * 0.06;
      arr[i + 2] += (targetColor.b - arr[i + 2]) * 0.06;
    }
    colors.needsUpdate = true;

    const innerMat = this.innerCore.material as THREE.MeshStandardMaterial;
    innerMat.color.lerp(targetColor.clone().multiplyScalar(0.5), 0.1);
    innerMat.emissive.lerp(targetColor.clone().multiplyScalar(0.35), 0.1);
  }

  private handleResize(): void {
    const rect = this.canvas.getBoundingClientRect();
    const width = Math.max(rect.width, 1);
    const height = Math.max(rect.height, 1);
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
  }
}
