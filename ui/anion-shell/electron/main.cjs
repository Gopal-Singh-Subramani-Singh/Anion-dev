// electron/main.js — desktop shell for the Anion / ARIA UI.
//
// Responsibilities:
//   1. Force software-WebGL flags (mirrors the Brave flags that render the
//      orb without a GPU), so the holographic orb works on any machine.
//   2. Serve the built `dist/` over a localhost port (keeps the app's
//      absolute asset paths + /aria_face.html working, same as the browser).
//   3. Spawn the Python HTTP bridge (:9120) if it isn't already running.
//   4. Open a BrowserWindow, grant microphone permission, and tear the
//      backend down on quit.
//
// Dev live-reload: set ELECTRON_RENDERER_URL=http://localhost:1420 and run
// the Vite dev server separately; otherwise the built dist/ is served.

const { app, BrowserWindow, session, ipcMain, screen, Menu } = require("electron");
const { spawn } = require("child_process");
const http = require("http");
const net = require("net");
const fs = require("fs");
const path = require("path");

const SHELL_DIR = path.join(__dirname, "..");
const DIST_DIR = path.join(SHELL_DIR, "dist");
const ANION_ROOT = path.resolve(SHELL_DIR, "..", "..");
const SYSTEM_DIR = path.join(ANION_ROOT, "system");
const BACKEND_PORT = parseInt(process.env.ANION_HTTP_PORT || "9120", 10);

let aniondProc = null;
let agentdProc = null;
let bridgeProc = null;
let staticServer = null;

// ── 1. GPU / WebGL flags (same set verified in Brave) ────────────────────
// no-sandbox: Chromium's SUID sandbox helper on Linux must be root-owned with
// mode 4755, which needs sudo and breaks on every `npm install`. For a local
// app loading only local content we disable it instead. (Secure alternative:
//   sudo chown root node_modules/electron/dist/chrome-sandbox
//   sudo chmod 4755 node_modules/electron/dist/chrome-sandbox )
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.commandLine.appendSwitch("ignore-gpu-blocklist");
app.commandLine.appendSwitch("enable-unsafe-swiftshader");
app.commandLine.appendSwitch("use-gl", "angle");
app.commandLine.appendSwitch("use-angle", "swiftshader");
app.commandLine.appendSwitch("ignore-certificate-errors");
app.commandLine.appendSwitch("log-level", "3");

// Memory & Background Optimizations
app.commandLine.appendSwitch("js-flags", "--expose-gc");
app.commandLine.appendSwitch("disable-renderer-backgrounding");

// Allow background ambient sounds and TTS without requiring a click first
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
app.commandLine.appendSwitch("enable-speech-dispatcher");

// ── 2. Minimal static file server for dist/ ──────────────────────────────
const MIME = {
  ".html": "text/html", ".js": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
  ".jpg": "image/jpeg", ".webp": "image/webp", ".woff": "font/woff",
  ".woff2": "font/woff2", ".ico": "image/x-icon", ".map": "application/json",
};

function startStaticServer() {
  return new Promise((resolve) => {
    staticServer = http.createServer((req, res) => {
      let urlPath = decodeURIComponent((req.url || "/").split("?")[0]);
      if (urlPath === "/") urlPath = "/index.html";
      let filePath = path.join(DIST_DIR, path.normalize(urlPath));
      // Prevent path traversal outside dist/.
      if (!filePath.startsWith(DIST_DIR)) { res.writeHead(403); res.end(); return; }
      fs.readFile(filePath, (err, buf) => {
        if (err) {
          // SPA fallback → index.html for unknown non-asset routes.
          fs.readFile(path.join(DIST_DIR, "index.html"), (e2, idx) => {
            if (e2) { res.writeHead(404); res.end("Not found"); return; }
            res.writeHead(200, { "Content-Type": "text/html" });
            res.end(idx);
          });
          return;
        }
        res.writeHead(200, { "Content-Type": MIME[path.extname(filePath)] || "application/octet-stream" });
        res.end(buf);
      });
    });
    staticServer.listen(38122, "localhost", () => resolve(staticServer.address().port));
    staticServer.on('error', (e) => {
      if (e.code === 'EADDRINUSE') {
        // If 38122 is taken, it might be an old zombie process, but let's fallback to random
        // Note: this will reset localStorage if it happens!
        console.warn('Port 38122 in use, falling back to random port (localStorage will reset)');
        staticServer.listen(0, "localhost", () => resolve(staticServer.address().port));
      }
    });
  });
}

// ── 3. Backend bridge ────────────────────────────────────────────────────
function portUp(port) {
  return new Promise((resolve) => {
    const sock = net.connect(port, "127.0.0.1");
    const done = (up) => { try { sock.destroy(); } catch {} resolve(up); };
    sock.setTimeout(600);
    sock.once("connect", () => done(true));
    sock.once("timeout", () => done(false));
    sock.once("error", () => done(false));
  });
}

function pickPython() {
  const candidates = [
    path.join(SYSTEM_DIR, ".venv", "bin", "python"),
    path.join(ANION_ROOT, ".venv", "bin", "python"),
    "python3",
  ];
  for (const c of candidates) {
    if (c === "python3" || fs.existsSync(c)) return c;
  }
  return "python3";
}

async function ensureBackend() {
  if (await portUp(BACKEND_PORT)) {
    console.log(`[anion] backend already running on :${BACKEND_PORT}`);
    return;
  }

  // If we are in production, try starting the systemd service automatically
  if (app.isPackaged && process.platform === "linux") {
    try {
      console.log("[anion] attempting to auto-start systemd backend services...");
      require("child_process").execSync("systemctl --user start anion.target");
      
      // Wait for port to come up
      for (let i = 0; i < 20; i++) {
        if (await portUp(BACKEND_PORT)) {
          console.log(`[anion] systemd backend successfully started on :${BACKEND_PORT}`);
          return;
        }
        await new Promise((r) => setTimeout(r, 250));
      }
    } catch (e) {
      console.error("[anion] failed to start systemd services automatically:", e.message);
    }
  }

  // Fallback to manual local spawn if systemd isn't working or we are in dev mode
  const py = pickPython();
  
  console.log(`[anion] starting core daemon: ${py} aniond.py`);
  aniondProc = spawn(py, ["aniond.py"], { cwd: SYSTEM_DIR, stdio: "inherit" });
  aniondProc.on("error", (e) => console.error("[anion] aniond spawn failed:", e.message));

  console.log(`[anion] starting agent daemon: ${py} anion_agentd.py`);
  agentdProc = spawn(py, ["anion_agentd.py"], { cwd: SYSTEM_DIR, stdio: "inherit" });
  agentdProc.on("error", (e) => console.error("[anion] anion_agentd spawn failed:", e.message));

  console.log(`[anion] starting HTTP bridge: ${py} anion_http_bridge.py`);
  bridgeProc = spawn(py, ["anion_http_bridge.py"], {
    cwd: SYSTEM_DIR,
    env: { ...process.env, ANION_HTTP_PORT: String(BACKEND_PORT) },
    stdio: "inherit",
  });
  bridgeProc.on("error", (e) => console.error("[anion] backend spawn failed:", e.message));
  
  // Give it a moment to bind the port before the window starts polling.
  for (let i = 0; i < 20; i++) {
    if (await portUp(BACKEND_PORT)) break;
    await new Promise((r) => setTimeout(r, 250));
  }
}

// ── 4. Window ─────────────────────────────────────────────────────────────
let mainWindow = null;
let orbWindow = null;

async function createMainWindow(port) {
  // Grant microphone (voice) without a prompt — this is the user's own app.
  session.defaultSession.setPermissionRequestHandler((_wc, permission, cb) => {
    cb(permission === "media" || permission === "microphone" || permission === "geolocation");
  });
  session.defaultSession.setPermissionCheckHandler(
    (_wc, permission) => permission === "media" || permission === "microphone" || permission === "geolocation",
  );

  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    backgroundColor: "#080b14",
    title: "Anion",
    icon: path.join(__dirname, "../public/anion_icon.png"),
    autoHideMenuBar: true,
    show: true, // Start visible
    webPreferences: { contextIsolation: true, nodeIntegration: false },
  });

  // Allow Firebase OAuth popups to open properly
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.includes("firebaseapp.com") || url.includes("accounts.google.com")) {
      return {
        action: "allow",
        overrideBrowserWindowOptions: {
          width: 500,
          height: 600,
          webPreferences: { contextIsolation: true }
        }
      };
    }
    return { action: "deny" };
  });

  const devUrl = process.env.ELECTRON_RENDERER_URL;
  if (devUrl) {
    mainWindow.loadURL(devUrl);
  } else {
    mainWindow.loadURL(`http://localhost:${port}/`);
  }

  // Intercept close to just hide, so orb can open it again
  mainWindow.on('close', (e) => {
    e.preventDefault();
    mainWindow.hide();
  });
}

async function createOrbWindow(port) {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;
  const orbSize = 90;
  const maxToastWidth = 320;
  const winWidth = orbSize + maxToastWidth;

  orbWindow = new BrowserWindow({
    width: winWidth,
    height: orbSize,
    x: width - winWidth - 24,
    y: height - orbSize - 24,
    transparent: true,
    frame: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    resizable: false,
    hasShadow: false,
    icon: path.join(__dirname, "../public/anion_icon.png"),
    roundedCorners: true,
    webPreferences: {
      contextIsolation: false,
      nodeIntegration: true,
      preload: path.join(__dirname, 'orb-preload.cjs')
    }
  });

  // Build a circular hit region for the orb on the right side
  const r = Math.floor(orbSize / 2);
  const defaultShape = [{ x: maxToastWidth, y: 0, width: orbSize, height: orbSize }];
  orbWindow.setShape(defaultShape);

  const devUrl = process.env.ELECTRON_RENDERER_URL;
  if (devUrl) {
    orbWindow.loadURL(devUrl + '/orb_ambient.html');
  } else {
    orbWindow.loadURL(`http://localhost:${port}/orb_ambient.html`);
  }
}

ipcMain.on('drag-orb', (event, pos) => {
  if (orbWindow) {
    orbWindow.setPosition(Math.round(pos.x), Math.round(pos.y));
  }
});

ipcMain.on('orb-toast', (event, isVisible) => {
  if (orbWindow) {
    const orbSize = 90;
    const maxToastWidth = 320;
    const winWidth = orbSize + maxToastWidth;
    if (isVisible) {
      // Expand shape to include the toast on the left
      orbWindow.setShape([{ x: 0, y: 0, width: winWidth, height: orbSize }]);
    } else {
      // Shrink shape to just the orb
      orbWindow.setShape([{ x: maxToastWidth, y: 0, width: orbSize, height: orbSize }]);
    }
  }
});

ipcMain.on('show-orb-menu', () => {
  const menu = Menu.buildFromTemplate([
    { 
      label: 'Show / Hide Main UI', 
      click: () => {
        if (mainWindow) {
          if (mainWindow.isVisible()) mainWindow.hide();
          else { mainWindow.show(); mainWindow.focus(); }
        }
      } 
    },
    { type: 'separator' },
    { 
      label: 'Minimize Main UI', 
      click: () => { if (mainWindow) mainWindow.minimize(); } 
    },
    { 
      label: 'Maximize Main UI', 
      click: () => { 
        if (mainWindow) {
          if (mainWindow.isMaximized()) mainWindow.unmaximize();
          else mainWindow.maximize();
        }
      } 
    },
    { type: 'separator' },
    {
      label: 'Disable Ambient Orb (Current Session)',
      click: () => {
        if (orbWindow) {
          orbWindow.close();
          orbWindow = null;
        }
      }
    },
    { type: 'separator' },
    { 
      label: 'Quit Anion', 
      click: () => { 
        app.quit(); 
      } 
    }
  ]);
  menu.popup({ window: orbWindow });
});

app.whenReady().then(async () => {
  await ensureBackend();
  let port = BACKEND_PORT;
  if (!process.env.ELECTRON_RENDERER_URL) {
    port = await startStaticServer();
  }
  
  await createMainWindow(port);
  await createOrbWindow(port);
  
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createMainWindow(port);
      createOrbWindow(port);
    }
  });
});

function shutdown() {
  const killProc = (p) => {
    if (p && !p.killed) {
      try { p.kill("SIGTERM"); } catch {}
    }
  };
  killProc(bridgeProc);
  killProc(agentdProc);
  killProc(aniondProc);
  bridgeProc = null;
  agentdProc = null;
  aniondProc = null;
  if (staticServer) { try { staticServer.close(); } catch {} staticServer = null; }
}

app.on("window-all-closed", () => { shutdown(); if (process.platform !== "darwin") app.quit(); });
app.on("before-quit", shutdown);
process.on("exit", shutdown);
