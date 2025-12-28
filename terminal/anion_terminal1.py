#!/usr/bin/env python3
# ANION — AI Shell Wrapper (Local-Only, Smarter Install + Self-Heal)
SUPPRESS_RAW_IF_FILE_TABLE = True   # hide raw lines when table is shown
MAX_TABLE_ROWS = 200                # cap rows (for speed/clarity)
import os, re, json, time, signal, getpass, subprocess
from datetime import datetime
from typing import Dict, Any, Optional, List
import requests
import glob, pathlib, mimetypes, shutil, threading
from rich.live import Live
from rich.panel import Panel
from rich.layout import Layout
from rich.progress import Progress
from rich.align import Align
from rich.table import Table
from rich import box
import psutil
import difflib
import importlib.util, traceback, multiprocessing as mp, uuid, textwrap
from pathlib import Path
from rich.console import Console
from rich.table import Table
from rich import box
from datetime import datetime as _dt
import mimetypes, pathlib, shutil
try:
    from anion_ct import EventLogger
except ImportError:
    print("WARNING: anion_ct.py not found. Context Engine logging is disabled.")
    EventLogger = None

PLUGINS_DIR = Path(os.path.expanduser("~/.anion_plugins"))
PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
PLUGINS_CONFIG = PLUGINS_DIR / "config.json"

_console = Console()

def _human_size(bytes_: int) -> str:
    suffixes = ["B","KB","MB","GB","TB"]
    i, f = 0, float(bytes_)
    while f >= 1024 and i < len(suffixes)-1:
        f /= 1024.0; i += 1
    return f"{f:.1f} {suffixes[i]}"

def _shorten(p: str, maxlen=60) -> str:
    if len(p) <= maxlen: return p
    head = maxlen // 2 - 2
    tail = maxlen - head - 3
    return p[:head] + "..." + p[-tail:]

def parse_paths_from_output(stdout: str) -> list[str]:
    paths = []
    for line in stdout.splitlines():
        s = line.strip()
        if not s or s.startswith(("⏱","↪")): continue
        # allow leading ./ from find
        if s.startswith("./"): s = s[2:]
        if os.path.exists(s):
            # keep original relative path when possible
            paths.append(s)
    return paths

def show_files_table(paths: list[str]) -> None:
    table = Table(show_header=True, header_style="bold cyan", box=box.SIMPLE_HEAVY)
    table.add_column("#", justify="right", width=3)
    table.add_column("Name", style="bold")
    table.add_column("Path", overflow="fold")
    table.add_column("Size", justify="right")
    table.add_column("Modified", justify="right")
    table.add_column("Type", justify="right")

    for idx, p in enumerate(paths, 1):
        try:
            st = os.stat(p)
            size = _human_size(st.st_size)
            mtime = _dt.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
            name = os.path.basename(p) or p
            mtype = mimetypes.guess_type(p)[0] or ("dir" if os.path.isdir(p) else "file")
            table.add_row(str(idx), name, _shorten(p), size, mtime, mtype)
        except Exception:
            table.add_row(str(idx), os.path.basename(p) or p, _shorten(p), "?", "?", "?")

    _console.print(table)

def file_actions_menu(paths: list[str]) -> None:
    if not paths:
        return
    while True:
        _console.print("[dim][o]pen  [r]eveal  [v]iew  [c]opy path  [s]ave list  [n]ext  [q]uit[/dim]")
        choice = input("[file-actions] > ").strip().lower()

        # Exit conditions
        if choice in ("", "n", "q", "quit", "back"):
            break

        try:
            if choice in ("o", "r", "v", "c"):
                sel = input("index (or range like 1-3, or comma list) > ").strip()
                idxs = _expand_indices(sel, len(paths))
                targets = [paths[i - 1] for i in idxs]

            if choice == "o":
                for p in targets:
                    _open_file(p)
            elif choice == "r":
                for p in targets:
                    _reveal_in_folder(p)
            elif choice == "v":
                for p in targets:
                    _view_file_inline(p)
            elif choice == "c":
                joined = "\n".join(os.path.abspath(p) for p in targets)
                _console.print(joined)
            elif choice == "s":
                out = os.path.join(os.path.expanduser("~/.anion_logs"), f"file_list_{int(time.time())}.txt")
                with open(out, "w", encoding="utf-8") as f:
                    for p in paths:
                        f.write(p + "\n")
                _console.print(f"[green]saved → {out}[/green]")
            else:
                _console.print("[yellow]unknown action[/yellow]")

        except Exception as e:
            _console.print(f"[red]{e}[/red]")


def _expand_indices(text: str, maxn: int) -> list[int]:
    res = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            a,b = part.split("-",1)
            a,b = int(a), int(b)
            for i in range(max(1,a), min(maxn,b)+1): res.add(i)
        elif part.isdigit():
            i = int(part)
            if 1 <= i <= maxn: res.add(i)
    return sorted(res)

def _open_file(path: str):
    # Use xdg-open on Linux
    if shutil.which("xdg-open"): subprocess.Popen(["xdg-open", os.path.abspath(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: _console.print("[yellow]xdg-open not found[/yellow]")

def _reveal_in_folder(path: str):
    folder = path if os.path.isdir(path) else os.path.dirname(path) or "."
    if shutil.which("xdg-open"): subprocess.Popen(["xdg-open", os.path.abspath(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: _console.print("[yellow]xdg-open not found[/yellow]")

def _view_file_inline(path: str, max_bytes: int = 200_000):
    if os.path.isdir(path):
        _console.print("[yellow]directory[/yellow]"); return
    try:
        if os.path.getsize(path) > max_bytes:
            _console.print("[yellow]file too large to view inline[/yellow]"); return
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        _console.rule(f"[dim]{path}[/dim]")
        _console.print(content)
        _console.rule()
    except Exception as e:
        _console.print(f"[red]{e}[/red]")


# ----------------------- Config -----------------------
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
GENERATE_ENDPOINT = f"{OLLAMA_URL}/api/generate"
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "llama3.2:3b")
HISTORY_PATH = os.path.expanduser("~/.anion_history.jsonl")
LOG_DIR = os.path.expanduser("~/.anion_logs")
os.makedirs(LOG_DIR, exist_ok=True)

DANGEROUS_PATTERNS = [
    r"\brm\s+-rf\s+/(\\s|$)", r"\brm\s+-rf\s+~(\\s|$)", r"\brm\s+-rf\s+\*\b",
    r"\bmkfs\.", r"\bdd\s+if=.+\s+of=/dev/sd\w", r"\bwipefs\b",
    r"\bnvme\s+format\b", r"\b:\(\)\{:\|:&\};:\b", r"\bchmod\s+-R\s+777\s+/\b"
]
ANSI = {"reset":"\033[0m","dim":"\033[2m","red":"\033[31m","green":"\033[32m","yellow":"\033[33m","blue":"\033[34m","magenta":"\033[35m","cyan":"\033[36m","bold":"\033[1m"}

def printc(text, color="reset", end="\n"): print(f"{ANSI.get(color,'')}{text}{ANSI['reset']}", end=end)
def now_iso(): return datetime.now().isoformat(timespec="seconds")

def append_history(entry: Dict[str, Any]):
    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def load_history(n: int = 15):
    if not os.path.exists(HISTORY_PATH): return []
    rows = []
    with open(HISTORY_PATH, "r", encoding="utf-8") as f:
        for line in f: 
            line=line.strip()
            if line: rows.append(json.loads(line))
    return rows[-n:]

def sanitize_ai_output(text: str) -> str:
    if not text: return ""
    text = re.sub(r"```[a-zA-Z]*", "", text).replace("```","").strip()
    first = next((ln for ln in text.splitlines() if ln.strip()), "").strip()
    first = re.sub(r"^\$\s*", "", first)
    first = re.sub(r"^bash\s+-lc\s+", "", first)
    first = re.sub(r"\s+", " ", first).strip()
    return first

def is_dangerous(cmd: str) -> bool:
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, cmd): return True
    return False

# -------------------- Shell Helpers -------------------
def monitor_live(refresh=0.5, exit_key="q"):
    """
    Live Rich dashboard. Exit by pressing 'q' (default).
    We temporarily ignore Ctrl-C (SIGINT) while in monitor so ANION isn't killed.
    """
    import sys, select, termios, tty, signal

    # set terminal to cbreak so we can read single chars without Enter
    fd = sys.stdin.fileno()
    old_term = termios.tcgetattr(fd)
    tty.setcbreak(fd)

    # temporarily ignore SIGINT while in monitor
    old_sigint = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, lambda *_: None)

    try:
        layout = Layout()
        layout.split_column(
            Layout(name="top", ratio=1),
            Layout(name="procs", ratio=2),
        )

        def top_panel():
            cpu = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            txt = (f"CPU: {cpu:.1f}%   MEM: {mem.percent:.1f}%   "
                   f"DISK: {disk.percent:.1f}% ({_human_size(disk.used)}/{_human_size(disk.total)})")
            return Panel(Align.center(txt), title=f"System  (press '{exit_key}' to exit)", border_style="cyan")

        def procs_table():
            table = Table(title="Top Processes (CPU%)", box=box.SIMPLE_HEAVY, header_style="bold cyan")
            table.add_column("PID", justify="right", width=6)
            table.add_column("Name")
            table.add_column("CPU%", justify="right", width=6)
            table.add_column("MEM%", justify="right", width=6)
            procs = []
            for p in psutil.process_iter(["pid","name","cpu_percent","memory_percent"]):
                procs.append((p.info.get("cpu_percent") or 0.0, p))
            procs.sort(key=lambda t: t[0], reverse=True)
            for _, p in procs[:20]:
                info = p.as_dict(attrs=["pid","name","cpu_percent","memory_percent"])
                table.add_row(str(info["pid"]), info.get("name") or "?", 
                              f"{(info.get('cpu_percent') or 0):.1f}", f"{(info.get('memory_percent') or 0):.1f}")
            return table

        with Live(layout, refresh_per_second=max(2, int(1/max(0.05, refresh))), screen=False):
            while True:
                layout["top"].update(top_panel())
                layout["procs"].update(procs_table())

                # wait up to `refresh` seconds for a key; update screen either way
                rlist, _, _ = select.select([sys.stdin], [], [], refresh)
                if rlist:
                    ch = sys.stdin.read(1)
                    if ch.lower() == exit_key:
                        break

    finally:
        # restore terminal + SIGINT handler
        termios.tcsetattr(fd, termios.TCSADRAIN, old_term)
        signal.signal(signal.SIGINT, old_sigint)


def history_recall(query: str, limit: int = 10):
    rows = load_history(1000)  # look back over last N commands
    q = query.lower()
    scored = []
    for e in rows:
        blob = (e.get("nl","") + " " + e.get("command","")).lower()
        # simple score: keyword hits + fuzzy ratio
        kw = sum(1 for w in q.split() if w in blob)
        ratio = difflib.SequenceMatcher(None, q, blob).ratio()
        score = kw*2 + ratio
        scored.append((score, e))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [e for _, e in scored[:limit]]

def _human_size(n: int) -> str:
    units = ["B","KB","MB","GB","TB"]
    f, i = float(max(n,0)), 0
    while f >= 1024 and i < len(units)-1:
        f /= 1024.0; i += 1
    return f"{f:.1f} {units[i]}"

def list_files_table(paths: list[str], title="Files") -> None:
    table = Table(title=title, box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("#", justify="right", width=3)
    table.add_column("Name", style="bold")
    table.add_column("Path", overflow="fold")
    table.add_column("Size", justify="right")
    table.add_column("Modified", justify="right")
    table.add_column("Type", justify="right")
    for idx, p in enumerate(paths[:MAX_TABLE_ROWS], 1):
        try:
            st = os.stat(p)
            name = os.path.basename(p) or p
            mtype = mimetypes.guess_type(p)[0] or ("dir" if os.path.isdir(p) else "file")
            table.add_row(str(idx), name, p, _human_size(st.st_size),
                          datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"), mtype)
        except Exception:
            table.add_row(str(idx), os.path.basename(p) or p, p, "?", "?", "?")
    _console.print(table)

def files_find(query: str, root: str = ".") -> list[str]:
    matches = []
    root = root or "."

    # Search by filename
    for p in pathlib.Path(root).rglob("*"):
        if query.lower() in p.name.lower():
            matches.append(str(p))

    # If rg (ripgrep) is available, search content
    if have("rg"):
        r = sh(f"rg -i -l {shlex_escape(query)} {shlex_escape(root)} || true", timeout=120)
        for ln in r["stdout"].splitlines():
            if os.path.isfile(ln):
                matches.append(ln)

    # Deduplicate
    seen = set()
    results = []
    for p in matches:
        if p not in seen:
            seen.add(p)
            results.append(p)
    return results


def files_delete_preview(glob_expr: str, root=".") -> list[str]:
    root = root or "."
    paths = glob.glob(os.path.join(root, glob_expr), recursive=True)
    # Include recursive rglob if pattern has **
    if "**" in glob_expr:
        # glob already handles recursive when recursive=True
        pass
    return [p for p in paths if os.path.exists(p)]

def files_delete(paths: list[str]) -> tuple[int, list[str], list[str]]:
    deleted, ok, fail = 0, [], []
    for p in paths:
        try:
            if os.path.isdir(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
            deleted += 1; ok.append(p)
        except Exception:
            fail.append(p)
    return deleted, ok, fail

def summarize_text_with_model(model: str, text: str, title: str = "") -> str:
    prompt = (f"Summarize the following log excerpt {('for ' + title) if title else ''}. "
              "Point out frequent errors, warnings, and likely root causes. Keep it concise.\n\n" + text)
    try:
        return ollama_generate(prompt, model)
    except Exception as e:
        return f"(summarize error: {e})"

def logs_tail(path: str, n: int = 200) -> str:
    if not os.path.exists(path): return ""
    r = sh(f"tail -n {n} {shlex_escape(path)} || true", timeout=30)
    return r["stdout"]


def render_file_listing_or_stdout(stdout: str, stderr: str):
    """
    If stdout mostly looks like file paths, show the pretty table instead of raw lines.
    Otherwise, print stdout normally. Always print stderr (in red) if present.
    """
    paths = parse_paths_from_output(stdout)
    if paths:
        # cap rows for nicer UX
        clipped = paths[:MAX_TABLE_ROWS]
        if SUPPRESS_RAW_IF_FILE_TABLE:
            # don't print raw stdout lines
            pass
        else:
            # keep raw if you ever want both
            print(stdout.rstrip())
        show_files_table(clipped)
        file_actions_menu(clipped)
    else:
        if stdout:
            print(stdout.rstrip())

    if stderr:
        printc(stderr.rstrip(), "red")

def sh(command: str, timeout: int = 300) -> Dict[str, Any]:
    start = time.time()
    try:
        proc = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout)
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "duration": time.time()-start
        }
    except subprocess.TimeoutExpired as e:
        return {"returncode": 124, "stdout": e.stdout or "", "stderr": e.stderr or "(timeout)", "duration": time.time()-start}

def have(cmd: str) -> bool:
    return sh(f"command -v {cmd} >/dev/null 2>&1")["returncode"] == 0

def distro() -> str:
    try:
        data = open("/etc/os-release","r",encoding="utf-8").read().lower()
        if "ubuntu" in data or "debian" in data or "mint" in data: return "debian"
        if "fedora" in data: return "fedora"
        if "centos" in data or "rhel" in data: return "rhel"
        if "arch" in data or "manjaro" in data: return "arch"
    except Exception: pass
    return "unknown"

# -------------------- Ollama Calls -------------------
def ollama_generate(prompt: str, model: str) -> str:
    payload = {"model": model, "prompt": prompt, "stream": False}
    resp = requests.post(GENERATE_ENDPOINT, json=payload, timeout=120)
    resp.raise_for_status()
    raw = resp.text.strip().splitlines()[-1]
    data = json.loads(raw)
    return data.get("response","").strip()

def nl_to_command(model: str, nl: str, history_tail: str = "") -> str:
    system = ("You are ANION, a strict Linux shell translator. "
              "Convert the user's request into exactly ONE POSIX shell command. "
              "Rules: 1) Output ONLY the command, 2) single line, 3) avoid sudo unless needed, "
              "4) do NOT suggest installs, 5) no markdown, 6) prefer portable flags.")
    fewshot = ("User: list 10 largest files here\n"
               "Command: du -ah . | sort -rh | head -n 10\n\n"
               "User: count 'error' in app.log\n"
               "Command: grep -i \"error\" app.log | wc -l\n\n")
    prompt = f"{system}\n\nRecent context:\n{history_tail}\n\n{fewshot}User: {nl}\nCommand:"
    try:
        reply = ollama_generate(prompt, model)
        return sanitize_ai_output(reply)
    except Exception as e:
        return f"__ERR_AI__: {e}"

def explain_command(model: str, cmd: str) -> str:
    try:
        return ollama_generate(f"Explain concisely what this command does and any risks:\n{cmd}\n", model)
    except Exception as e:
        return f"(explain error: {e})"

def suggest_fix(model: str, cmd: str, stderr: str) -> str:
    try:
        reply = ollama_generate(
            "Given a shell command and its error output, propose ONE corrected command. "
            "Output ONLY the corrected command, single line, no markdown.\n"
            f"Command: {cmd}\nError: {stderr}\nCorrected:", model)
        return sanitize_ai_output(reply)
    except Exception:
        return ""

# ---------------- Smarter Install/Uninstall ----------

class SmartPackageOps:
    def __init__(self):
        self.distro = distro()
        self.pm_order = self.detect_pm_order()

    def detect_pm_order(self) -> List[str]:
        order = []
        if self.distro == "debian":
            if have("apt"): order.append("apt")
            if have("snap"): order.append("snap")
            if have("flatpak"): order.append("flatpak")
        elif self.distro == "fedora" or self.distro == "rhel":
            if have("dnf"): order.append("dnf")
            if have("flatpak"): order.append("flatpak")
        elif self.distro == "arch":
            if have("pacman"): order.append("pacman")
            if have("yay"): order.append("yay")
            if have("flatpak"): order.append("flatpak")
        else:
            # generic best-effort
            for pm in ("apt","dnf","pacman","yay","snap","flatpak"):
                if have(pm): order.append(pm)
        return order

    # --- APT helpers ---

    def apt_update_if_needed(self):
        # quick check of cache age; here we simply ensure lists exist then update on 404 errors later
        return

    def apt_search(self, query: str) -> List[str]:
        res = sh(f"apt-cache search -n '^{query}$' || true")
        names = []
        for line in res["stdout"].splitlines():
            if " - " in line:
                pkg = line.split(" - ",1)[0].strip()
                names.append(pkg)
        if names: return names
        # fallback fuzzy search
        res = sh(f"apt-cache search {shlex_escape(query)} || true")
        names = []
        for line in res["stdout"].splitlines():
            if " - " in line:
                pkg = line.split(" - ",1)[0].strip()
                names.append(pkg)
        return names[:5]

    def apt_install(self, pkg: str) -> Dict[str, Any]:
        # Try without sudo first; if permission errors, retry with sudo
        cmds = [f"apt-get install -y {shlex_escape(pkg)}"]
        for c in cmds:
            r = sh(c)
            if r["returncode"] == 0: return r
            if "Permission denied" in r["stderr"] or "are you root" in r["stderr"]:
                r = sh(f"sudo {c}")
                if r["returncode"] == 0: return r
            if ("Unable to locate package" in r["stderr"]) or ("E: Unable to locate package" in r["stdout"]):
                return r
            if "Could not open lock file" in r["stderr"] or "dpkg frontend lock" in r["stderr"]:
                time.sleep(3)
                r2 = sh(f"sudo {c}")
                return r2
        return r

    def apt_remove(self, pkg: str) -> Dict[str, Any]:
        r = sh(f"sudo apt-get remove -y {shlex_escape(pkg)}")
        if r["returncode"] != 0 and "Could not open lock file" in r["stderr"]:
            time.sleep(3)
            r = sh(f"sudo apt-get remove -y {shlex_escape(pkg)}")
        return r

    # --- SNAP helpers ---
    def snap_search(self, query: str) -> List[str]:
        r = sh(f"snap find {shlex_escape(query)} || true", timeout=120)
        names = []
        for line in r["stdout"].splitlines()[1:]:
            parts = line.split()
            if parts: names.append(parts[0])
        return names[:5]

    def snap_install(self, pkg: str, classic: bool=False) -> Dict[str, Any]:
        flag = " --classic" if classic else ""
        return sh(f"sudo snap install {shlex_escape(pkg)}{flag}", timeout=600)

    def snap_remove(self, pkg: str) -> Dict[str, Any]:
        return sh(f"sudo snap remove {shlex_escape(pkg)}")

    # --- FLATPAK helpers ---
    def flatpak_search(self, query: str) -> List[str]:
        r = sh(f"flatpak search --columns=application {shlex_escape(query)} || true")
        names = [ln.strip() for ln in r["stdout"].splitlines() if ln.strip()]
        return names[:5]

    def flatpak_install(self, app_id: str) -> Dict[str, Any]:
        return sh(f"flatpak install -y flathub {shlex_escape(app_id)}", timeout=600)

    def flatpak_remove(self, app_id: str) -> Dict[str, Any]:
        return sh(f"flatpak uninstall -y {shlex_escape(app_id)}")

    # --- DNF/PACMAN/YAY minimal helpers (best-effort) ---
    def dnf_install(self, pkg: str): return sh(f"sudo dnf install -y {shlex_escape(pkg)}", timeout=600)
    def dnf_remove(self, pkg: str): return sh(f"sudo dnf remove -y {shlex_escape(pkg)}")
    def pacman_install(self, pkg: str): return sh(f"sudo pacman -S --noconfirm {shlex_escape(pkg)}", timeout=600)
    def pacman_remove(self, pkg: str): return sh(f"sudo pacman -R --noconfirm {shlex_escape(pkg)}")
    def yay_install(self, pkg: str): return sh(f"yay -S --noconfirm {shlex_escape(pkg)}", timeout=600)
    def yay_remove(self, pkg: str): return sh(f"yay -R --noconfirm {shlex_escape(pkg)}")

    # --- Public API ---
    def smart_install(self, raw: str) -> Dict[str, Any]:
        """
        Try to install by discovering the correct package across available managers.
        No static map; we probe locally (search) and choose a viable path.
        """
        q = raw.strip().lower()
        # VS Code heuristic: try 'code' on apt, else snap 'code --classic', else flatpak 'com.visualstudio.code'
        candidate_names = []
        if "vscode" in q or "visual studio code" in q:
            candidate_names = ["code", "visual-studio-code", "visual-studio-code-insiders"]

        # Otherwise generate candidates from the query itself (split on spaces, prefer last token)
        if not candidate_names:
            tokens = [t for t in re.split(r"[^a-z0-9+.-]+", q) if t]
            if tokens:
                # prefer exact token and last token
                candidate_names = list(dict.fromkeys([tokens[-1]] + tokens))

        # Iterate PMs by distro preference
        for pm in self.pm_order:
            if pm == "apt":
                # discover name
                names = []
                for cand in candidate_names:
                    names += self.apt_search(cand)
                names = list(dict.fromkeys(names))
                if not names and ("code" not in candidate_names):
                    # If query sounded like vscode, inject 'code'
                    if "vscode" in q or "visual studio code" in q:
                        names = self.apt_search("code")
                # try install first viable
                for pkg in names or candidate_names:
                    r = self.apt_install(pkg)
                    if r["returncode"] == 0: return {"pm":"apt","pkg":pkg, **r}
            if pm == "snap":
                names = []
                for cand in candidate_names:
                    names += self.snap_search(cand)
                names = list(dict.fromkeys(names))
                # Prefer 'code --classic' for vscode
                if "code" in names:
                    r = self.snap_install("code", classic=True)
                    if r["returncode"] == 0: return {"pm":"snap","pkg":"code","classic":True, **r}
                # otherwise first snap name
                for pkg in names or candidate_names:
                    r = self.snap_install(pkg)
                    if r["returncode"] == 0: return {"pm":"snap","pkg":pkg, **r}
            if pm == "flatpak":
                names = []
                for cand in candidate_names:
                    names += self.flatpak_search(cand)
                names = list(dict.fromkeys(names))
                # vscode common app id
                if not names and ("vscode" in q or "visual studio code" in q):
                    names = ["com.visualstudio.code"]
                for app_id in names or candidate_names:
                    r = self.flatpak_install(app_id)
                    if r["returncode"] == 0: return {"pm":"flatpak","pkg":app_id, **r}
            if pm == "dnf":
                for pkg in candidate_names:
                    r = self.dnf_install(pkg)
                    if r["returncode"] == 0: return {"pm":"dnf","pkg":pkg, **r}
            if pm == "pacman":
                for pkg in candidate_names:
                    r = self.pacman_install(pkg)
                    if r["returncode"] == 0: return {"pm":"pacman","pkg":pkg, **r}
            if pm == "yay":
                for pkg in candidate_names:
                    r = self.yay_install(pkg)
                    if r["returncode"] == 0: return {"pm":"yay","pkg":pkg, **r}
        # If we reach here, nothing succeeded
        return {"returncode": 2, "stdout":"", "stderr":"No viable package candidate found across available managers.", "duration":0.0}

    def smart_remove(self, raw: str) -> Dict[str, Any]:
        q = raw.strip().lower()
        candidate_names = [q] + list(dict.fromkeys(re.split(r"[^a-z0-9+.-]+", q)))
        for pm in self.pm_order:
            if pm == "apt":
                for pkg in candidate_names:
                    r = self.apt_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"apt","pkg":pkg, **r}
            if pm == "snap":
                for pkg in candidate_names:
                    r = self.snap_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"snap","pkg":pkg, **r}
            if pm == "flatpak":
                for app_id in candidate_names:
                    r = self.flatpak_remove(app_id)
                    if r["returncode"] == 0: return {"pm":"flatpak","pkg":app_id, **r}
            if pm == "dnf":
                for pkg in candidate_names:
                    r = self.dnf_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"dnf","pkg":pkg, **r}
            if pm == "pacman":
                for pkg in candidate_names:
                    r = self.pacman_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"pacman","pkg":pkg, **r}
            if pm == "yay":
                for pkg in candidate_names:
                    r = self.yay_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"yay","pkg":pkg, **r}
        return {"returncode": 2, "stdout":"", "stderr":"No matching installed package found to remove.", "duration":0.0}
def in_git_repo() -> bool:
    return sh("git rev-parse --is-inside-work-tree 2>/dev/null")["returncode"] == 0


def _json_load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default

def _json_save(path: Path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")

class PluginManager:
    """
    Loads plugins from ~/.anion_plugins/*.py
    Features:
      - enable/disable per plugin
      - reload one/all
      - per-plugin config in ~/.anion_plugins/config.json
      - guarded execution with timeout + safe context (ctx)
    """
    def __init__(self, shell):
        self.shell = shell
        self.reg = {}  # name -> module
        self.meta = {} # name -> META dict
        self.enabled = {} # name -> bool
        self.cfg = _json_load(PLUGINS_CONFIG, {"enabled": {}, "plugin_cfg": {}})
        self.reload_all()

    # ---------- loading ----------
    def _load_file(self, path: Path):
        name = path.stem
        spec = importlib.util.spec_from_file_location(f"anion_plugin_{name}", str(path))
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)  # type: ignore
        except Exception as e:
            printc(f"[Plugin load error] {name}: {e}", "red")
            traceback.print_exc()
            return None
        return mod

    def reload_all(self):
        self.reg.clear(); self.meta.clear()
        for f in PLUGINS_DIR.glob("*.py"):
            mod = self._load_file(f)
            if not mod or not hasattr(mod, "run"):
                continue
            name = f.stem
            self.reg[name] = mod
            self.meta[name] = getattr(mod, "META", {"name": name, "version":"0.0.0", "description":""})
            self.enabled[name] = bool(self.cfg["enabled"].get(name, True))

    def reload_one(self, name: str):
        f = PLUGINS_DIR / f"{name}.py"
        if not f.exists():
            return f"no such plugin: {name}"
        mod = self._load_file(f)
        if not mod or not hasattr(mod, "run"):
            return f"failed to load plugin: {name}"
        self.reg[name] = mod
        self.meta[name] = getattr(mod, "META", {"name": name, "version":"0.0.0", "description":""})
        return f"reloaded {name}"

    # ---------- config / enable ----------
    def set_enabled(self, name: str, val: bool):
        if name not in self.reg:
            return f"no such plugin: {name}"
        self.enabled[name] = val
        self.cfg["enabled"][name] = val
        _json_save(PLUGINS_CONFIG, self.cfg)
        return f"{'enabled' if val else 'disabled'} {name}"

    def get_plugin_cfg(self, name: str):
        return self.cfg["plugin_cfg"].setdefault(name, {})

    def set_plugin_cfg(self, name: str, key: str, value: str):
        if name not in self.reg:
            return f"no such plugin: {name}"
        self.cfg["plugin_cfg"].setdefault(name, {})[key] = value
        _json_save(PLUGINS_CONFIG, self.cfg)
        return f"set {name}.{key} = {value}"

    # ---------- execution ----------
    def _make_ctx(self, name: str):
        # safe helpers routed through ANION shell
        def sh_cmd(cmd, timeout=120):
            return sh(cmd, timeout=timeout)

        return {
            "version": "1",
            "cwd": os.getcwd(),
            "user": getpass.getuser(),
            "model": self.shell.model,
            "dryrun": getattr(self.shell, "dryrun", False),
            "safe": getattr(self.shell, "safe", True),
            "config": self.get_plugin_cfg(name),
            "sh": sh_cmd,
            "ollama_generate": lambda prompt: ollama_generate(prompt, self.shell.model),
            "log_dir": str(LOG_DIR),
        }

    @staticmethod
    def _worker(module_path: str, plugin_name: str, args: list, ctx: dict, q: mp.Queue):
        # run plugin in a sandboxed process
        try:
            spec = importlib.util.spec_from_file_location("worker_mod", module_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore
            if not hasattr(mod, "run"):
                q.put(("[error]", f"{plugin_name}: missing run()"))
                return
            out = mod.run(args, ctx) if mod.run.__code__.co_argcount >= 2 else mod.run(args)  # backward compat
            q.put(("[ok]", out if out is not None else ""))
        except Exception as e:
            q.put(("[error]", f"{plugin_name} crashed:\n{traceback.format_exc()}"))

    def call(self, name: str, args: list[str], timeout=180):
        if name not in self.reg:
            return False, f"no such plugin: {name}"
        if not self.enabled.get(name, True):
            return False, f"plugin '{name}' is disabled"

        mod = self.reg[name]
        module_path = mod.__file__
        ctx = self._make_ctx(name)

        q: mp.Queue = mp.Queue()
        p = mp.Process(target=PluginManager._worker, args=(module_path, name, args, ctx, q))
        p.daemon = True
        p.start()
        p.join(timeout)
        if p.is_alive():
            p.terminate()
            return False, f"{name}: timed out after {timeout}s"
        try:
            status, payload = q.get_nowait()
        except Exception:
            return False, f"{name}: no output"
        return (status == "[ok]"), payload

def git_table_status():
    r = sh("git status --porcelain=v1")
    table = Table(title="Git Status", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("State", width=6)
    table.add_column("Path", overflow="fold")
    for ln in r["stdout"].splitlines():
        if not ln.strip(): continue
        state, path = ln[:2].strip(), ln[3:].strip()
        table.add_row(state or "?", path)
    _console.print(table)

def git_table_log(n=10):
    r = sh(f"git log --oneline -n {n}")
    table = Table(title=f"Git Log (last {n})", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("#", width=3, justify="right")
    table.add_column("Commit")
    for i, ln in enumerate(r["stdout"].splitlines(), 1):
        table.add_row(str(i), ln)
    _console.print(table)
def git_mode():
    if not in_git_repo():
        printc("not inside a git repo", "yellow"); return
    _console.print("[bold cyan]GIT MODE[/bold cyan]  (s=status, d=diff, l=log, a=add all, c=commit, p=push, b=branches, co=checkout, q=quit)")
    while True:
        cmd = input("[git] > ").strip()
        if cmd in ("q","quit","exit","back",""): break
        try:
            if cmd == "s":
                git_table_status()
            elif cmd == "d":
                r = sh("git --no-pager diff --stat")
                print(r["stdout"] or "(no diff)")
            elif cmd.startswith("l"):
                parts = cmd.split()
                n = int(parts[1]) if len(parts)>1 and parts[1].isdigit() else 10
                git_table_log(n)
            elif cmd == "a":
                print(sh("git add -A")["stdout"])
            elif cmd.startswith("c"):
                msg = cmd[1:].strip() or input("commit message > ")
                msg = msg.strip().strip('"').strip("'")
                print(sh(f"git commit -m {shlex_escape(msg)}")["stdout"])
            elif cmd == "p":
                print(sh("git push")["stdout"])
            elif cmd == "b":
                print(sh("git branch -vv")["stdout"])
            elif cmd.startswith("co"):
                br = cmd.split(maxsplit=1)[1] if " " in cmd else input("branch > ")
                print(sh(f"git checkout {shlex_escape(br)}")["stdout"])
            else:
                printc("unknown (s,d,l [N], a, c [msg], p, b, co [branch], q)", "yellow")
        except Exception as e:
            printc(str(e), "red")


def shlex_escape(s: str) -> str:
    # minimal portable escape
    if not s: return "''"
    if re.search(r"[^\w@%+=:,./-]", s):
        return "'" + s.replace("'", "'\"'\"'") + "'"
    return s

import math
import shlex

TIME_RE = re.compile(
    r"""(?ix)
    ^\s*(find|list|show)\s+files\s+
    (?:
        (?:modified|changed|updated)\s+
        (?:
            (?:in\s+the\s+last|within)\s+(\d+)\s*(minutes?|hours?|days?) |
            (?:today)
        )
      |
        (?:older\s+than|before)\s+(\d+)\s*(minutes?|hours?|days?)
    )
    (?:\s+in\s+(.*))?   # optional path
    \s*$
    """
)

def deterministic_nl_to_find(nl: str) -> Optional[str]:
    """
    Handles common 'find files modified ...' intents deterministically to avoid LLM mistakes.
    Returns a shell command string or None to fall back to the model.
    """
    m = TIME_RE.match(nl)
    if not m:
        return None

    verb = m.group(1)  # find/list/show
    last_n, last_unit = m.group(2), m.group(3)
    older_n, older_unit = m.group(4), m.group(5)
    path = (m.group(6) or ".").strip() or "."

    # Normalize path safely
    path = shlex.quote(path)

    def to_minutes(n: int, unit: str) -> int:
        unit = unit.lower()
        if unit.startswith("min"): return n
        if unit.startswith("hour"): return n * 60
        if unit.startswith("day"): return n * 60 * 24
        return n

    # “in the last …”  => negative threshold (newer than)
    if last_n and last_unit:
        n = int(last_n)
        unit = last_unit.lower()
        if unit.startswith("min"):
            return f"find {path} -type f -mmin -{n} -print"
        # hours: convert to minutes for more precise results
        if unit.startswith("hour"):
            return f"find {path} -type f -mmin -{n*60} -print"
        # days
        return f"find {path} -type f -mtime -{n} -print"

    # “older than …”   => positive threshold (older than)
    if older_n and older_unit:
        n = int(older_n)
        unit = older_unit.lower()
        if unit.startswith("min"):
            return f"find {path} -type f -mmin +{n} -print"
        if unit.startswith("hour"):
            return f"find {path} -type f -mmin +{n*60} -print"
        return f"find {path} -type f -mtime +{n} -print"

    # “modified today”
    if "today" in nl.lower():
        # newer than midnight: use mmin from midnight as approximation
        minutes_since_midnight = int((time.time() - time.mktime(time.localtime()[:3] + (0,0,0) + time.localtime()[6:])) / 60)
        return f"find {path} -type f -mmin -{minutes_since_midnight} -print"

    return None


# -------------------- Core Shell ----------------------
class AnionShell:
    def __init__(self, model: str = DEFAULT_MODEL):
        self.model = model
        self.safe = True
        self.dryrun = False
        self.last_cmd: Optional[str] = None
        self.pkg = SmartPackageOps()
        self.plugins = PluginManager(self)

    def banner(self):
        user = getpass.getuser()
        printc(f"ANION — AI Shell (model: {self.model})", "cyan")
        printc(f"Hello, {user}. Type :help for internal commands.\n", "dim")

    def handle_internal(self, line: str) -> bool:
        parts = line.split()
        if not parts: return True
        cmd = parts[0]
        if cmd in (":quit", ":exit"): raise SystemExit(0)
        if cmd == ":help":
            print("""Internal commands:
          :history [n]       Show last n entries
          :dryrun on|off     Toggle dryrun mode
          :safe on|off       Toggle safety guard
          :model <name>      Switch Ollama model
          :last              Show last AI-suggested command
          :raw on|off        Toggle raw stdout when table is shown
          :maxrows <n>       Limit number of rows in file tables
          :help              This help
          :quit / :exit      Exit
        """); return True

        if cmd == ":history":
            n = int(parts[1]) if len(parts)>1 and parts[1].isdigit() else 15
            entries = load_history(n)
            if not entries: printc("(no history)", "dim"); return True
            for e in entries:
                printc(f"[{e.get('time','?')}] {e.get('nl','')}\n  ⮕ {e.get('command','')}\n  ↳ exit={e.get('returncode')}", "dim")
            return True
        if cmd == ":plugins":
            # :plugins            -> list
            # :plugins info NAME  -> show meta + enabled + cfg
            # :plugins reload [NAME|all]
            # :plugins enable NAME / disable NAME
            # :plugins set NAME KEY VALUE
            pm = self.plugins
            if len(parts) == 1:
                rows = []
                for name in sorted(pm.reg.keys()):
                    meta = pm.meta.get(name, {})
                    rows.append(f"{'[x]' if pm.enabled.get(name, True) else '[ ]'}  {name}  v{meta.get('version','?')}  {meta.get('description','')}")
                print("\n".join(rows) or "(no plugins)")
                return True

            sub = parts[1]
            if sub == "info" and len(parts)>2:
                name = parts[2]
                meta = pm.meta.get(name, {})
                cfg = pm.get_plugin_cfg(name)
                en = pm.enabled.get(name, False)
                print(json.dumps({"name": name, "enabled": en, "meta": meta, "config": cfg}, indent=2))
                return True
            if sub == "reload":
                if len(parts)>2 and parts[2] != "all":
                    print(pm.reload_one(parts[2])); return True
                pm.reload_all(); print("reloaded all"); return True
            if sub == "enable" and len(parts)>2:
                print(pm.set_enabled(parts[2], True)); return True
            if sub == "disable" and len(parts)>2:
                print(pm.set_enabled(parts[2], False)); return True
            if sub == "set" and len(parts)>4:
                print(pm.set_plugin_cfg(parts[2], parts[3], " ".join(parts[4:])))
                return True
            printc("usage: :plugins | :plugins info NAME | :plugins reload [NAME|all] | :plugins enable NAME | :plugins disable NAME | :plugins set NAME KEY VALUE", "yellow")
            return True

        if cmd == ":dryrun" and len(parts)>1:
            self.dryrun = parts[1].lower()=="on"
            printc(f"dryrun = {self.dryrun}", "yellow"); return True
        if cmd == ":safe" and len(parts)>1:
            self.safe = parts[1].lower()=="on"
            printc(f"safety = {self.safe}", "yellow"); return True
        if cmd == ":model" and len(parts)>1:
            self.model = parts[1]; printc(f"model = {self.model}", "yellow"); return True
        if cmd == ":last":
            printc(self.last_cmd or "(no last command)","cyan"); return True
        if cmd == ":raw" and len(parts) > 1:
            globals()["SUPPRESS_RAW_IF_FILE_TABLE"] = (parts[1].lower() == "on")
            printc(f"table-only mode = {SUPPRESS_RAW_IF_FILE_TABLE}", "yellow")
            return True
        if cmd == ":maxrows" and len(parts) > 1 and parts[1].isdigit():
            globals()["MAX_TABLE_ROWS"] = int(parts[1])
            printc(f"max table rows = {MAX_TABLE_ROWS}", "yellow")
            return True
        if cmd == ":git":
            git_mode()
            return True


        return False

    def run_shell(self, command: str) -> Dict[str, Any]:
        return sh(command)

    # --------- Intelligent intent handlers ----------
    def maybe_handle_install_intent(self, line: str) -> Optional[Dict[str, Any]]:
        m = re.match(r"^(install|add|setup)\s+(.+)$", line.strip(), re.I)
        if not m: return None
        target = m.group(2).strip()
        printc(f"[smart-install] resolving '{target}' across: {', '.join(self.pkg.pm_order)}", "dim")
        if self.dryrun:
            printc(f"(dry-run) would attempt smart install of: {target}", "yellow")
            return {"returncode":0,"stdout":"(dry-run)","stderr":"","duration":0.0,"pm":"(auto)","pkg":target}
        r = self.pkg.smart_install(target)
        return r

    def maybe_handle_remove_intent(self, line: str) -> Optional[Dict[str, Any]]:
        m = re.match(r"^(uninstall|remove|delete)\s+(.+)$", line.strip(), re.I)
        if not m: return None
        target = m.group(2).strip()
        printc(f"[smart-remove] resolving '{target}' across: {', '.join(self.pkg.pm_order)}", "dim")
        if self.dryrun:
            printc(f"(dry-run) would attempt smart removal of: {target}", "yellow")
            return {"returncode":0,"stdout":"(dry-run)","stderr":"","duration":0.0,"pm":"(auto)","pkg":target}
        r = self.pkg.smart_remove(target)
        return r

    # -------------- Main loop -----------------------
    def loop(self):
        self.banner()
        while True:
            try:
                line = input("ANION > ").strip()
                if not line: 
                    continue
                if line.startswith(":"):
                    if self.handle_internal(line): 
                        continue
                if line.startswith("plugin "):
                        _, pname, *pargs = line.split()
                        ok, out = self.plugins.call(pname, pargs)
                        if ok:
                            print(out if out else "(no output)")
                        else:
                            printc(out, "red")
                        continue

                # 1) Smart install/remove
                smart_result = self.maybe_handle_install_intent(line) or self.maybe_handle_remove_intent(line)
                if smart_result is not None:
                    rc = smart_result.get("returncode", 1)
                    stdout = smart_result.get("stdout","")
                    stderr = smart_result.get("stderr","")
                    if rc == 0: 
                        printc("✓ smart operation succeeded", "green")
                    if stdout: 
                        print(stdout.rstrip())
                    if stderr: 
                        printc(stderr.rstrip(), "red")

                    


                    # 🎨 Try file UI
                    paths = parse_paths_from_output(stdout)
                    if paths:
                        show_files_table(paths)
                        file_actions_menu(paths)

                    append_history({
                        "time": now_iso(), "nl": line, "command": f"(smart) {line}",
                        "returncode": rc, "stdout": stdout[:4000], "stderr": stderr[:4000],
                        "model": self.model
                    })
                    continue
                # --- Smarter File Ops commands ---
                # Find by name/content
                m = re.match(r"^files\s+find\s+(.+?)(?:\s+in\s+(.+))?$", line, re.I)
                if m:
                    q = m.group(1).strip()
                    root = (m.group(2) or ".").strip()
                    _console.print(f"[dim]searching for '{q}' in {root} ...[/dim]")
                    paths = files_find(q, root)
                    if not paths:
                        printc("no matches", "yellow"); continue
                    render_file_listing_or_stdout("\n".join(paths), "")
                    continue

                # Batch delete with preview (safe)
                m = re.match(r"^files\s+delete\s+(.+?)(?:\s+in\s+(.+))?$", line, re.I)
                if m:
                    pattern = m.group(1).strip()
                    root = (m.group(2) or ".").strip()
                    paths = files_delete_preview(pattern, root)
                    if not paths:
                        printc("no matches to delete", "yellow"); continue
                    list_files_table(paths, title=f"Delete preview: {pattern} in {root}")
                    ans = input("Proceed to delete? (y/N) > ").strip().lower()
                    if ans != "y":
                        printc("aborted", "yellow"); continue
                    deleted, ok, fail = files_delete(paths)
                    printc(f"deleted {deleted} item(s)", "green")
                    if fail:
                        printc(f"failed: {len(fail)}", "red")
                    continue
                # --- Log Summarizer command ---
                m = re.match(r"^logs\s+summarize\s+(.+?)(?:\s+--lines\s+(\d+))?$", line, re.I)
                if m:
                    p = m.group(1).strip()
                    n = int(m.group(2) or 200)
                    text = logs_tail(p, n)
                    if not text:
                        printc("no log content (path missing or empty)", "yellow")
                        continue
                    _console.rule(f"[dim]{p} (last {n})[/dim]")
                    print(text.strip()[:8000])  # optional: show raw excerpt
                    _console.rule()
                    summ = summarize_text_with_model(self.model, text, title=os.path.basename(p))
                    _console.print(Panel(summ, title="Log Summary", border_style="cyan"))
                    continue

                # --- Semantic History Recall ---
                m = re.match(r"^recall\s+(.+)$", line, re.I)
                if m:
                    q = m.group(1).strip()
                    best = history_recall(q, limit=10)
                    if not best:
                        printc("no similar history", "yellow")
                        continue
                    table = Table(title=f"Recall: {q}", box=box.SIMPLE_HEAVY, header_style="bold cyan")
                    table.add_column("#", justify="right", width=3)
                    table.add_column("When")
                    table.add_column("NL")
                    table.add_column("Command")
                    table.add_column("Exit", width=6, justify="right")
                    for i, e in enumerate(best, 1):
                        table.add_row(str(i), e.get("time",""), e.get("nl","")[:60], e.get("command","")[:80], str(e.get("returncode","")))
                    _console.print(table)
                    continue
                if line.strip().lower() == "monitor":
                    _console.print("[dim]Press 'q' to exit monitor[/dim]")
                    monitor_live()
                    continue


                # 2) Deterministic handlers (e.g. "find files modified …")
                det_cmd = deterministic_nl_to_find(line)
                if det_cmd:
                    self.last_cmd = det_cmd
                    printc(f"↪ {det_cmd}", "cyan")
                    if self.safe and is_dangerous(det_cmd):
                        printc("[BLOCKED] dangerous command.", "red")
                        append_history({"time":now_iso(),"nl":line,"command":det_cmd,"returncode":0,"stdout":"","stderr":"BLOCKED","model":self.model})
                        continue

                    result = self.run_shell(det_cmd) if not self.dryrun else {"returncode":0,"stdout":"","stderr":"","duration":0.0}
                    rc, stdout, stderr, dur = result["returncode"], result.get("stdout",""), result.get("stderr",""), result.get("duration",0.0)
                    printc(f"⏱  {dur:.2f}s   exit={rc}", "dim")
                    render_file_listing_or_stdout(stdout, stderr)


                    # 🎨 Try file UI
                    paths = parse_paths_from_output(stdout)
                    if paths:
                        show_files_table(paths)
                        file_actions_menu(paths)

                    append_history({"time":now_iso(),"nl":line,"command":det_cmd,"returncode":rc,"stdout":stdout[:4000],"stderr":stderr[:4000],"model":self.model})
                    continue

                # 3) General NL → command via model
                recent = load_history(6)
                tail = [f"User: {e.get('nl','')}\nCmd: {e.get('command','')}\nExit: {e.get('returncode')}" for e in recent]
                history_tail = "\n\n".join(tail)

                cmd = nl_to_command(self.model, line, history_tail)
                if cmd.startswith("__ERR_AI__"):
                    printc(cmd,"red"); 
                    continue

                self.last_cmd = cmd
                printc(f"↪ {cmd}", "cyan")

                if self.safe and is_dangerous(cmd):
                    printc("[BLOCKED] dangerous command.", "red")
                    append_history({"time":now_iso(),"nl":line,"command":cmd,"returncode":0,"stdout":"","stderr":"BLOCKED","model":self.model})
                    continue

                result = self.run_shell(cmd) if not self.dryrun else {"returncode":0,"stdout":"","stderr":"","duration":0.0}
                rc, stdout, stderr, dur = result["returncode"], result["stdout"], result["stderr"], result["duration"]

                printc(f"⏱  {dur:.2f}s   exit={rc}", "dim")
                render_file_listing_or_stdout(stdout, stderr)


                # 🎨 Try file UI
                paths = parse_paths_from_output(stdout)
                if paths:
                    show_files_table(paths)
                    file_actions_menu(paths)

                append_history({"time":now_iso(),"nl":line,"command":cmd,"returncode":rc,
                                "stdout":stdout[:4000],"stderr":stderr[:4000],"model":self.model})

            except EOFError:
                print(); break
            except KeyboardInterrupt:
                printc("^C","dim"); continue


def main():
    shell = AnionShell(model=DEFAULT_MODEL)
    shell.loop()

if __name__ == "__main__":
    main()

