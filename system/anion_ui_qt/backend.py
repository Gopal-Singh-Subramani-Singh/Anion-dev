# backend.py
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Dict, List, Callable
import psutil
from collections import deque

from PySide6.QtCore import (
    QObject,
    Signal,
    Slot,
    Property,
    QAbstractListModel,
    QModelIndex,
    Qt,
    QTimer,
    QRunnable,
    QThreadPool,
)
import json
import urllib.request
from aniond_client import call as daemon_call, DEFAULT_SOCK  # uses daemon RPC contract


# -----------------------------
# Utilities
# -----------------------------
_TOOL_RE = re.compile(r'^\s*([a-zA-Z_]\w*)\((.*)\)\s*$')


def _parse_tool_call(s: str):
    """
    Parses strings like:
      files_search("aniond.py", 12, "keyword")
      files_open_snippet("/path", 1, 200)
    Returns: (name, args_list) where args are strings (unquoted).
    """
    s = (s or "").strip()
    m = _TOOL_RE.match(s)
    if not m:
        return None, []
    name = m.group(1)
    argblob = m.group(2).strip()

    # Safe arg splitter: handles quoted strings + commas (simple, deterministic)
    args = []
    cur = ""
    in_q = None
    esc = False
    for ch in argblob:
        if esc:
            cur += ch
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if in_q:
            if ch == in_q:
                in_q = None
            else:
                cur += ch
            continue
        if ch in ("'", '"'):
            in_q = ch
            continue
        if ch == ",":
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        args.append(cur.strip())

    return name, [a.strip() for a in args]

import mimetypes
from datetime import datetime

BINARY_EXTS = {
    ".zip",".deb",".rpm",".7z",".rar",".tar",".gz",".bz2",".xz",
    ".mp4",".mkv",".mov",".webm",".mp3",".wav",
    ".png",".jpg",".jpeg",".gif",".webp",
}
def _human_size(n: int) -> str:
    units = ["B","KB","MB","GB","TB"]
    f = float(n)
    i = 0
    while f >= 1024 and i < len(units)-1:
        f /= 1024.0
        i += 1
    return f"{f:.1f} {units[i]}"

def _safe_str(x: Any, maxlen: int = 2000) -> str:
    try:
        s = str(x)
    except Exception:
        s = ""
    if len(s) > maxlen:
        return s[:maxlen] + "…"
    return s


def _short_meta(meta: Any, maxlen: int = 140) -> str:
    if meta is None:
        return ""
    try:
        if isinstance(meta, str):
            s = meta
        else:
            s = json.dumps(meta, ensure_ascii=False)
    except Exception:
        s = str(meta)
    s = s.replace("\n", " ").strip()
    if len(s) > maxlen:
        s = s[:maxlen] + "…"
    return s


class _WorkerSignals(QObject):
    done = Signal(object)
    err = Signal(str)

class _Worker(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = _WorkerSignals()

    @Slot()
    def run(self):
        try:
            res = self.fn()
            self.signals.done.emit(res)
        except Exception as e:
            self.signals.err.emit(f"{type(e).__name__}: {e}")


# -----------------------------
# List Models for QML
# -----------------------------
@dataclass
class FileHit:
    path: str = ""
    score: float = 0.0
    role: str = ""
    language: str = ""
    why: str = ""


class FileResultsModel(QAbstractListModel):
    PathRole = Qt.UserRole + 1
    ScoreRole = Qt.UserRole + 2
    RoleRole = Qt.UserRole + 3
    LanguageRole = Qt.UserRole + 4
    WhyRole = Qt.UserRole + 5

    def __init__(self) -> None:
        super().__init__()
        self._items: List[FileHit] = []

    def roleNames(self) -> Dict[int, bytes]:
        return {
            self.PathRole: b"path",
            self.ScoreRole: b"score",
            self.RoleRole: b"role",
            self.LanguageRole: b"language",
            self.WhyRole: b"why",
        }

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        i = index.row()
        if i < 0 or i >= len(self._items):
            return None
        it = self._items[i]
        if role == self.PathRole:
            return it.path
        if role == self.ScoreRole:
            return float(it.score)
        if role == self.RoleRole:
            return it.role
        if role == self.LanguageRole:
            return it.language
        if role == self.WhyRole:
            return it.why
        return None

    @Slot()
    def clear(self) -> None:
        self.beginResetModel()
        self._items = []
        self.endResetModel()

    def set_items(self, hits: List[Dict[str, Any]]) -> None:
        items: List[FileHit] = []
        for h in hits or []:
            p = (h.get("path") or "").strip()
            if not p:
                continue
            items.append(
                FileHit(
                    path=p,
                    score=float(h.get("score") or 0.0),
                    role=(h.get("role") or "").strip(),
                    language=(h.get("language") or "").strip(),
                    why=(h.get("why") or "").strip(),
                )
            )
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class ActivityRow:
    timestamp: str = ""
    source: str = ""
    event: str = ""
    meta: str = ""


class ActivityModel(QAbstractListModel):
    TimestampRole = Qt.UserRole + 1
    SourceRole = Qt.UserRole + 2
    EventRole = Qt.UserRole + 3
    MetaRole = Qt.UserRole + 4

    def __init__(self) -> None:
        super().__init__()
        self._items: List[ActivityRow] = []

    def roleNames(self) -> Dict[int, bytes]:
        return {
            self.TimestampRole: b"timestamp",
            self.SourceRole: b"source",
            self.EventRole: b"event",
            self.MetaRole: b"meta",
        }

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        i = index.row()
        if i < 0 or i >= len(self._items):
            return None
        it = self._items[i]
        if role == self.TimestampRole:
            return it.timestamp
        if role == self.SourceRole:
            return it.source
        if role == self.EventRole:
            return it.event
        if role == self.MetaRole:
            return it.meta
        return None

    def set_items(self, rows: List[Dict[str, Any]]) -> None:
        items: List[ActivityRow] = []
        for r in rows or []:
            items.append(
                ActivityRow(
                    timestamp=_safe_str(r.get("timestamp") or ""),
                    source=_safe_str(r.get("source") or ""),
                    event=_safe_str(r.get("event") or "", 300),
                    meta=_short_meta(r.get("metadata")),
                )
            )
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class UndoHint:
    command: str = ""


class UndoModel(QAbstractListModel):
    CommandRole = Qt.UserRole + 1

    def __init__(self) -> None:
        super().__init__()
        self._items: List[UndoHint] = []

    def roleNames(self) -> Dict[int, bytes]:
        return {self.CommandRole: b"command"}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        i = index.row()
        if i < 0 or i >= len(self._items):
            return None
        it = self._items[i]
        if role == self.CommandRole:
            return it.command
        return None

    def set_items(self, hints: List[str]) -> None:
        items = [UndoHint(command=str(h)) for h in (hints or []) if str(h).strip()]
        self.beginResetModel()
        self._items = items
        self.endResetModel()


# -----------------------------
# Backend QObject (exposed to QML)
# -----------------------------
class AnionBackend(QObject):
    # Signals for QML
    statusChanged = Signal()
    previewChanged = Signal()
    intentTextChanged = Signal()
    selectedPathChanged = Signal()
    errorToast = Signal(str)


    def __init__(self, sock_path: str = DEFAULT_SOCK) -> None:
        super().__init__()
        self.sock_path = sock_path
        self._status = "Connecting…"
        self._preview = ""
        self._intent_text = ""
        self._selected_path = ""

        self.resultsModel = FileResultsModel()
        self.activityModel = ActivityModel()
        self.undoModel = UndoModel()

        self._pool = QThreadPool.globalInstance()
        self._workers = set()
        self._current_model = os.environ.get("ANION_LLM_MODEL", "")
        QTimer.singleShot(300, self.refreshModels)  # populate on startup
        self._model_list = []
        self._llm_models = []
        self._embed_models = []

        # Pollers
        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(1200)

        self._undo_timer = QTimer(self)
        self._undo_timer.setInterval(2500)

        self._connect_timer = QTimer(self)
        self._connect_timer.setInterval(1500)

        self._connect_timer.timeout.connect(self._ping_and_start)
        self._activity_timer.timeout.connect(self.refreshActivity)
        self._undo_timer.timeout.connect(self.refreshUndo)

        self._connect_timer.start()
        # ---- System monitor ----
        self._cpu_series = deque(maxlen=60)
        self._ram_series = deque(maxlen=60)
        self._bat_series = deque(maxlen=60)

        self._cpu_text = "—"
        self._ram_text = "—"
        self._bat_text = "—"
        self._has_battery = False

        self._sys_timer = QTimer(self)
        self._sys_timer.setInterval(1000)
        self._sys_timer.timeout.connect(self._update_system_stats)
        self._sys_timer.start()


    # ---------- properties ----------
    def _dedupe_repeat_blocks(self, text: str) -> str:
        t = (text or "").strip()
        if not t:
            return t
        mid = len(t) // 2
        if len(t) > 200 and t[:mid].strip() == t[mid:].strip():
            return t[:mid].strip()
        return t
    def _update_system_stats(self):
        # CPU
        cpu = psutil.cpu_percent(interval=None)
        self._cpu_series.append(cpu)
        self._cpu_text = f"{int(cpu)}%"

        # RAM
        vm = psutil.virtual_memory()
        used = vm.used / (1024**3)
        total = vm.total / (1024**3)
        self._ram_series.append(vm.percent)
        self._ram_text = f"{used:.1f}/{total:.1f} GB"

        # Battery (may not exist)
        bat = psutil.sensors_battery()
        if bat is not None:
            self._has_battery = True
            self._bat_series.append(bat.percent)
            status = "⚡" if bat.power_plugged else ""
            self._bat_text = f"{int(bat.percent)}% {status}"
        else:
            self._has_battery = False
            self._bat_text = "—"

        self.systemStatsChanged.emit()

    def _build_grounded_fs_prompt(self, summary: dict) -> str:
        import json
        facts = {
            "path": summary.get("path"),
            "file_count": summary.get("file_count"),
            "top_dirs": summary.get("top_dirs"),
            "signals": summary.get("signals"),
            "languages": summary.get("by_language"),
            "roles": summary.get("by_role"),
            "recent_activity": (summary.get("recent_activity") or [])[:5],
            "heuristic_description": summary.get("description", ""),
        }

        return f"""
            You are Anion OS. You write grounded descriptions.

            STRICT RULES (do not violate):
            - Use ONLY the facts in VERIFIED FILESYSTEM FACTS.
            - Do NOT claim things like "open-source", "operating system", "main entry point", or file locations unless explicitly present in the facts.
            - If a detail is not in the facts, say "unknown" or "not shown in the summary".
            - Do NOT mention any specific filenames unless they appear in recent_activity.
            - Output must be <= 8 bullet points.
            - Do not use headings, markdown titles, or long paragraphs.

            VERIFIED FILESYSTEM FACTS (JSON):
            {json.dumps(facts, indent=2)}

            Write 5–8 bullets:
            - What this folder/repo appears to contain
            - How it is structured (top_dirs)
            - What is likely important (based on signals + recent_activity)
            - One “next step” suggestion
            """

    def _ollama_keepalive(self, model: str, keep_alive: int, prompt: str = "ok") -> None:
        """
        Best-effort warm/unload via Ollama /api/generate keep_alive.
        keep_alive=0 tries to unload.
        """
        import json, urllib.request

        model = (model or "").strip()
        if not model:
            return

        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": int(keep_alive),
            "options": {"num_predict": 1},
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        # best-effort: don't crash switch if this fails
        with urllib.request.urlopen(req, timeout=300) as r:
            r.read()

    def _ollama_generate_text(self, prompt: str, model: str, num_predict: int = 300) -> str:
        """Normal text generation (for AI summary / chat)."""
        import json, urllib.request, urllib.error

        model = (model or "").strip()
        if not model:
            return "__ERR_AI__: model is empty"

        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": int(num_predict)},
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            return (data.get("response") or "").strip()
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            return f"__ERR_AI__: HTTP {e.code}: {detail or str(e)}"
        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"


    def _ollama_set_keepalive(self, model: str, keep_alive: int) -> None:
        """
        Warm/unload a model using keep_alive (seconds).
        keep_alive=0 tries to unload.
        """
        import json, urllib.request, urllib.error

        model = (model or "").strip()
        if not model:
            return

        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": "ok",
            "stream": False,
            "keep_alive": int(keep_alive),
            "options": {"num_predict": 1},
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        # best-effort; ignore errors here (switch still can proceed)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                r.read()
        except Exception:
            pass

    def _ollama_generate(self, prompt: str, model: str) -> str:
        """
        Matches terminal1.py behavior: /api/generate with large ctx.
        Returns response text or __ERR_AI__...
        """
        import json, urllib.request
        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_ctx": 16384,
                "temperature": 0.2,
            },
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.loads(r.read().decode("utf-8"))
            return (data.get("response") or "").strip()
        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"

    def _render_folder_summary(self, summ: Dict[str, Any]) -> str:
        """
        Render anion_fs.folder_summary() output into a human-readable block,
        similar to the terminal UI.
        """
        if not summ:
            return "(no folder summary)"

        lines: list[str] = []

        path = (summ.get("path") or "").strip()
        if path:
            lines.append(f"Folder summary for: {path}")

        desc = (summ.get("description") or "").strip()
        if desc:
            lines.append("")
            lines.append(f"Description: {desc}")

        file_count = summ.get("file_count", None)
        if file_count is not None:
            lines.append(f"Files indexed: {file_count}")

        elapsed = summ.get("elapsed_sec", None)
        if isinstance(elapsed, (int, float)):
            lines.append(f"Scan time: {elapsed:.2f}s")

        by_role = summ.get("by_role") or {}
        if by_role:
            parts = [f"{k}={v}" for k, v in by_role.items()]
            lines.append("By role: " + ", ".join(parts))

        by_lang = summ.get("by_language") or {}
        if by_lang:
            # show top 6
            top = list(by_lang.items())[:6]
            parts = [f"{k}={v}" for k, v in top]
            lines.append("By language: " + ", ".join(parts))

        top_dirs = summ.get("top_dirs") or []
        if top_dirs:
            lines.append("")
            lines.append("Top folders:")
            for d in top_dirs[:8]:
                name = (d.get("name") or "").strip() if isinstance(d, dict) else str(d)
                cnt = d.get("files") if isinstance(d, dict) else None
                if not name:
                    continue
                if cnt is not None:
                    lines.append(f"  • {name} ({cnt} files)")
                else:
                    lines.append(f"  • {name}")

        signals = summ.get("signals") or []
        if signals:
            lines.append("")
            lines.append("Signals:")
            for s in signals:
                lines.append(f"  • {s}")

        newest_path = (summ.get("newest_path") or "").strip()
        if newest_path:
            lines.append("")
            lines.append(f"Newest file: {newest_path}")

        recent = summ.get("recent_activity") or []
        if recent:
            lines.append("")
            lines.append("Recent activity:")
            for r in recent[:6]:
                if isinstance(r, dict):
                    p = (r.get("path") or "").strip()
                else:
                    p = str(r)
                if p:
                    lines.append(f"  • {p}")

        if summ.get("capped"):
            lines.append("")
            lines.append("(Note: scan was capped; more files may exist.)")

        return "\n".join(lines)


    
    def _start_worker(self, fn, done, err):
        w = _Worker(fn)
        self._workers.add(w)  # ✅ keep Python object alive

        def _done(res):
            try:
                done(res)
            finally:
                self._workers.discard(w)  # ✅ release after finish

        def _err(msg):
            try:
                err(msg)
            finally:
                self._workers.discard(w)  # ✅ release after finish

        w.signals.done.connect(_done)
        w.signals.err.connect(_err)
        self._pool.start(w)


    def _extract_filename(self, s: str) -> str:
        import re
        m = re.search(
            r'\b([\w./-]+\.(py|md|txt|json|yaml|yml|log|sh))\b',
            s
        )
        return m.group(1) if m else ""
    def _extract_dir(self, s: str) -> str:
        s = (s or "").strip()
        if s.startswith("./") or s.startswith("/") or s.startswith("~/"):
            p = os.path.expanduser(s)
            if os.path.isdir(p):
                return p
        return ""

    def _build_ai_context(self, user_q: str) -> str:
        parts = []

        # A) Latest daemon summaries (best grounding)
        try:
            r = self._call("summaries_latest", {"n": 3}, timeout=3.5)
            if r.get("ok"):
                data = r.get("data") or {}
                rows = data.get("rows") or data.get("summaries") or []
                if rows:
                    parts.append("Recent summaries:")
                    for s in rows[:3]:
                        # tolerate dict or string
                        if isinstance(s, dict):
                            parts.append(f"- {str(s.get('summary') or s.get('text') or '').strip()}")
                        else:
                            parts.append(f"- {str(s).strip()}")
        except Exception:
            pass

        # B) Small context pack (undo hints / recent terminal etc.)
        try:
            r = self._call("context_pack", {
                "max_terminal": 6,
                "max_errors": 3,
                "max_undo": 3,
                "max_summaries": 0,  # we already pulled summaries_latest
                "exclude_telemetry": True,
            }, timeout=3.5)
            if r.get("ok"):
                blocks = (r.get("data") or {}).get("blocks") or (r.get("data") or {})
                undo = blocks.get("undo_hints") or []
                if undo:
                    parts.append("\nUndo hints (copy-only):")
                    for u in undo[:3]:
                        parts.append(f"- {u}")
        except Exception:
            pass

        # C) Folder summary if user gave a directory path
        q = (user_q or "").strip()
        if ("/" in q or q.startswith(".")) and os.path.isdir(os.path.expanduser(q)):
            try:
                r = self._call("files_search", {"query": q, "k": 12, "mode": "hybrid"}, timeout=4.5)
                if r.get("ok"):
                    summ = (r.get("data") or {}).get("summary")
                    if summ:
                        parts.append("\nFolder summary:")
                        parts.append(f"- path: {summ.get('path')}")
                        parts.append(f"- description: {summ.get('description')}")
                        parts.append(f"- signals: {', '.join(summ.get('signals') or [])}")
                        by_lang = summ.get("by_language") or {}
                        if by_lang:
                            top = list(by_lang.items())[:5]
                            parts.append(f"- by_language: {top}")
            except Exception:
                pass

        return "\n".join([p for p in parts if p.strip()])

    def _ollama_chat(self, prompt: str, model: str) -> str:
        import json, urllib.request, urllib.error

        model = (model or "").strip()
        if not model:
            return "__ERR_AI__: model is empty (pick an LLM in dropdown and press Apply)"

        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": 300},
            "keep_alive": 300
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            return (data.get("response") or "").strip()

        except urllib.error.HTTPError as e:
            # ✅ THIS is what you need: Ollama's real error message
            try:
                detail = e.read().decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            return f"__ERR_AI__: HTTP {e.code}: {detail or str(e)}"

        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"


    def _set_status(self, s: str) -> None:
        if s != self._status:
            self._status = s
            self.statusChanged.emit()
    modelListChanged = Signal()
    currentModelChanged = Signal()

    @Property('QVariantList', notify=modelListChanged)
    def modelList(self):
        return self._model_list

    @Property(str, notify=currentModelChanged)
    def currentModel(self):
        return self._current_model

    @Property(str, notify=statusChanged)
    def status(self) -> str:
        return self._status

    def _set_preview(self, s: str) -> None:
        if s != self._preview:
            self._preview = s
            self.previewChanged.emit()

    @Property(str, notify=previewChanged)
    def preview(self) -> str:
        return self._preview

    def _set_intent_text(self, s: str) -> None:
        if s != self._intent_text:
            self._intent_text = s
            self.intentTextChanged.emit()

    @Property(str, notify=intentTextChanged)
    def intentText(self) -> str:
        return self._intent_text

    def _set_selected_path(self, p: str) -> None:
        p = (p or "").strip()
        if p != self._selected_path:
            self._selected_path = p
            self.selectedPathChanged.emit()

    @Property(str, notify=selectedPathChanged)
    def selectedPath(self) -> str:
        return self._selected_path
    systemStatsChanged = Signal()

    @Property('QVariantList', notify=systemStatsChanged)
    def cpuSeries(self):
        return list(self._cpu_series)

    @Property('QVariantList', notify=systemStatsChanged)
    def ramSeries(self):
        return list(self._ram_series)

    @Property('QVariantList', notify=systemStatsChanged)
    def batSeries(self):
        return list(self._bat_series)

    @Property(str, notify=systemStatsChanged)
    def cpuText(self):
        return self._cpu_text

    @Property(str, notify=systemStatsChanged)
    def ramText(self):
        return self._ram_text

    @Property(str, notify=systemStatsChanged)
    def batText(self):
        return self._bat_text

    @Property(bool, notify=systemStatsChanged)
    def hasBattery(self):
        return self._has_battery


    # ---------- daemon calls ----------
    def _call(self, op: str, payload: Dict[str, Any], timeout: float = 3.0) -> Dict[str, Any]:
        return daemon_call(op, payload, sock_path=self.sock_path, timeout=timeout)

    def _ping_and_start(self) -> None:
        def fn():
            return self._call("ping", {}, timeout=1.2)

        def done(resp: Dict[str, Any]):
            if resp.get("ok"):
                self._set_status("Daemon: connected")
                self._connect_timer.stop()
                self._activity_timer.start()
                self._undo_timer.start()
                self.refreshActivity()
                self.refreshUndo()
            else:
                self._set_status("Daemon: not reachable")

        def err(_msg: str):
            self._set_status("Daemon: not reachable")

        self._start_worker(fn, done, err)



    # ---------- local helpers ----------
    def _xdg_open(self, target: str) -> None:
        target = (target or "").strip()
        if not target:
            return
        try:
            subprocess.Popen(
                ["xdg-open", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            self.errorToast.emit(f"xdg-open failed: {e}")

    # ---------- public slots used by QML ----------
    @Slot()
    def openSelectedFile(self) -> None:
        p = (self._selected_path or "").strip()
        if not p:
            self.errorToast.emit("No file selected")
            return
        self._xdg_open(p)

    @Slot()
    def revealSelectedFile(self) -> None:
        p = (self._selected_path or "").strip()
        if not p:
            self.errorToast.emit("No file selected")
            return
        folder = p if os.path.isdir(p) else (os.path.dirname(p) or ".")
        self._xdg_open(folder)

    @Slot(str)
    def searchFiles(self, query: str) -> None:
        q = (query or "").strip()
        if not q:
            self.resultsModel.clear()
            self._set_preview("")
            self._set_selected_path("")
            self._set_status("Ready")
            return

        self._set_status("Searching files…")

        def fn():
            return self._call("files_search", {"query": q, "k": 30, "mode": "keyword"}, timeout=4.0)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "files_search failed")
                self._set_status("Search failed")
                self.resultsModel.clear()
                self._set_preview("")
                self._set_selected_path("")
                return

            data = resp.get("data") or {}
            hits = data.get("results") or data.get("rows") or []
            self.resultsModel.set_items(hits)
            self._set_status(f"Results: {len(hits)}")

            # Premium UX: auto-preview first result
            if hits:
                p0 = (hits[0].get("path") or "").strip()
                self._set_selected_path(p0)
                self.openResultAt(0)
            else:
                self._set_preview("")
                self._set_selected_path("")

        def err(msg: str):
            self.errorToast.emit(msg)
            self._set_status("Search error")

        self._start_worker(fn, done, err)


    @Slot()
    def refreshModels(self):
        def fn():
            req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
            with urllib.request.urlopen(req, timeout=2.5) as r:
                data = json.loads(r.read().decode("utf-8"))
            models = data.get("models") or []
            names = [m.get("name") for m in models if m.get("name")]
            names.sort()

            # crude but effective classifier
            embed = []
            llm = []
            for n in names:
                ln = n.lower()
                if "embed" in ln or "embedding" in ln or ln.startswith("nomic-embed"):
                    embed.append(n)
                else:
                    llm.append(n)

            return {"all": names, "llm": llm, "embed": embed}


        def done(obj):
            self._model_list = obj.get("all") or []
            self._llm_models = obj.get("llm") or []
            self._embed_models = obj.get("embed") or []
            self.modelListChanged.emit()

            # If current model is not an LLM, pick a sane default LLM
            if (self._current_model or "").strip() not in set(self._llm_models):
                if self._llm_models:
                    self._current_model = self._llm_models[0]
                    self.currentModelChanged.emit()



        def err(msg):
            self.errorToast.emit(f"Ollama not reachable: {msg}")

        self._start_worker(fn, done, err)


    @Slot(int)
    def openResultAt(self, index: int) -> None:
        if index < 0 or index >= self.resultsModel.rowCount():
            return

        mi = self.resultsModel.index(index, 0)
        path = self.resultsModel.data(mi, FileResultsModel.PathRole) or ""
        path = str(path).strip()
        if not path:
            return

        self._set_selected_path(path)
        self._set_status("Opening snippet…")
        ext = (os.path.splitext(path)[1] or "").lower()
        if ext in BINARY_EXTS:
            try:
                st = os.stat(path)
                mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                mtype = mimetypes.guess_type(path)[0] or "application/octet-stream"
                header = f"{path}  (binary preview)"
                body = (
                    f"Type: {mtype}\n"
                    f"Size: {_human_size(int(st.st_size))}\n"
                    f"Modified: {mtime}\n\n"
                    f"This is a binary/non-text file.\n"
                    f"Use Open / Reveal for OS actions (still read-only)."
                )
                self._set_preview(header + "\n\n" + body)
                self._set_status("Ready")
            except Exception as e:
                self._set_preview(f"{path}\n\n(binary)\n\n(stat failed: {e})")
                self._set_status("Ready")
            return

        def fn():
            return self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": 220}, timeout=3.5)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "open snippet failed")
                self._set_status("Open failed")
                return
            d = resp.get("data") or {}
            header = f"{d.get('path','')}  (lines {d.get('start_line','?')}-{d.get('end_line','?')})"
            txt = d.get("text") or ""
            self._set_selected_path(d.get("path") or path)
            self._set_preview(header + "\n\n" + txt)
            self._set_status("Ready")

        def err(msg: str):
            self.errorToast.emit(msg)
            self._set_status("Open error")

        self._start_worker(fn, done, err)

    @Slot(str)
    def searchFilesSemantic(self, query: str) -> None:
        q = (query or "").strip()
        if not q:
            return
        self._set_status("Semantic search…")

        def fn():
            return self._call("files_search", {"query": q, "k": 30, "mode": "hybrid"}, timeout=6.0)

        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "semantic search failed")
                self._set_status("Search failed")
                return
            data = resp.get("data") or {}
            hits = data.get("results") or data.get("rows") or []
            self.resultsModel.set_items(hits)
            self._set_status(f"Results: {len(hits)}")
            if hits:
                self._set_selected_path((hits[0].get("path") or "").strip())
                self.openResultAt(0)

        def err(msg):
            self.errorToast.emit(msg)
            self._set_status("Search error")

        self._start_worker(fn, done, err)
    @Slot(str)
    def runIntent(self, text: str) -> None:
        t = (text or "").strip()
        if not t:
            return

        self._set_status("intent_v1…")

        def fn():
            return self._call("intent_v1", {"text": t, "client": "ui"}, timeout=3.0)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "intent_v1 failed")
                self._set_status("intent failed")
                return

            data = resp.get("data") or {}
            goal = data.get("goal") or ""
            route = data.get("route") or ""
            risk = data.get("risk") or ""
            conf = data.get("confidence")
            plan = data.get("plan") or []
            action = (data.get("action") or {})
            atype = action.get("type") or ""
            acontent = action.get("content") or ""

            # Render intent summary
            lines = []
            if goal:
                lines.append(f"GOAL: {goal}")
            if plan:
                for p in plan[:5]:
                    lines.append(f"PLAN: {p}")
            lines.append(f"RISK: {risk}   ROUTE: {route}   CONF: {conf}")
            if atype:
                lines.append(f"ACTION: {atype}: {acontent}")
            self._set_intent_text("\n".join(lines))

            # ---- MVP v0 dispatcher (read-only) ----
            if atype == "TOOL":
                c = str(acontent).strip()
                name, args = _parse_tool_call(c)

                if name == "files_search":
                    q = args[0] if len(args) >= 1 and args[0] else t
                    k = int(args[1]) if len(args) >= 2 and str(args[1]).isdigit() else 30
                    mode = args[2].strip() if len(args) >= 3 else "hybrid"

                    self._set_status("Searching files…")

                    def fn2():
                        return self._call("files_search", {"query": q, "k": k, "mode": mode}, timeout=6.0)

                    def done2(resp2: Dict[str, Any]):
                        if not resp2.get("ok"):
                            self.errorToast.emit(resp2.get("error") or "files_search failed")
                            self._set_status("Search failed")
                            return

                        data2 = resp2.get("data") or {}
                        summ = data2.get("summary") or {}
                        hits2 = data2.get("results") or data2.get("rows") or []

                        # Always populate list if provided
                        self.resultsModel.set_items(hits2 or [])

                        # --- Folder summary path (terminal-like + AI summary) ---
                        if summ:
                            base = self._render_folder_summary(summ)
                            self._set_preview(base)
                            self._set_selected_path((summ.get("path") or "").strip())
                            self._set_status("Ready")

                            # Optional grounded AI summary (same behavior as terminal1)
                            if os.environ.get("ANION_FS_AI_SUMMARY", "1") == "1":
                                self._set_status("AI summary…")
                                model = self._current_model or os.environ.get("ANION_LLM_MODEL", "")
                            

                                def fn_ai():
                                    model = (self._current_model or "").strip()

                                    # 🚫 BLOCK embedding-only models (e.g. nomic-embed-text)
                                    if model in getattr(self, "_embed_models", []):
                                        raise RuntimeError(
                                            "Current model is embedding-only (e.g. nomic-embed-text). "
                                            "Select a language model to generate AI summaries."
                                        )

                                    prompt = self._build_grounded_fs_prompt(summ)
                                    ai_text = self._ollama_generate_text(prompt, model)
                                    ai_text = self._dedupe_repeat_blocks(ai_text)

                                    # keep only bullet lines like terminal
                                    ai_text = self._dedupe_repeat_blocks(ai_text or "")
                                    bullets = [ln.strip() for ln in ai_text.splitlines() if ln.strip().startswith("-")]

                                    if not bullets:
                                        # Fallback: take first non-empty lines and bulletize them
                                        raw = [ln.strip() for ln in ai_text.splitlines() if ln.strip()]
                                        raw = raw[:8]
                                        bullets = [f"- {ln.lstrip('-').strip()}" for ln in raw]

                                    return "\n".join(bullets[:8]).strip()



                                def done_ai(ai_text: str):
                                    if not ai_text:
                                        ai_text = "(no AI summary)"
                                    if ai_text.startswith("__ERR_AI__"):
                                        merged = base + "\n\nAI Summary: " + ai_text
                                    else:
                                        merged = base + "\n\nAI Summary (grounded):\n" + "\n".join(
                                            [f"  {ln}" for ln in ai_text.splitlines()]
                                        )
                                    self._set_preview(merged)
                                    self._set_status("Ready")

                                def err_ai(msg: str):
                                    self._set_preview(base + f"\n\nAI Summary: __ERR_AI__: {msg}")
                                    self._set_status("Ready")

                                self._start_worker(fn_ai, done_ai, err_ai)

                            return

                        # --- Normal file results path ---
                        self._set_status(f"Results: {len(hits2)}")
                        if hits2:
                            p0 = (hits2[0].get("path") or "").strip()
                            self._set_selected_path(p0)
                            self.openResultAt(0)
                        else:
                            self._set_preview("")
                            self._set_selected_path("")
                            self._set_status("Ready")

                    def err2(msg2: str):
                        self.errorToast.emit(msg2)
                        self._set_status("Search error")

                    self._start_worker(fn2, done2, err2)
                    return

                elif name == "files_open_snippet":
                    path = args[0] if len(args) >= 1 else ""
                    start = int(args[1]) if len(args) >= 2 and str(args[1]).isdigit() else 1
                    n = int(args[2]) if len(args) >= 3 and str(args[2]).isdigit() else 220

                    self._set_status("Opening snippet…")

                    def fn3():
                        return self._call("files_open_snippet", {"path": path, "start_line": start, "n_lines": n}, timeout=3.5)

                    def done3(resp3: Dict[str, Any]):
                        if not resp3.get("ok"):
                            self.errorToast.emit(resp3.get("error") or "open snippet failed")
                            self._set_status("Open failed")
                            return
                        d = resp3.get("data") or {}
                        header = f"{d.get('path','')}  (lines {d.get('start_line','?')}-{d.get('end_line','?')})"
                        txt = d.get("text") or ""
                        self._set_selected_path(d.get("path") or path)
                        self._set_preview(header + "\n\n" + txt)
                        self._set_status("Ready")

                    def err3(msg3: str):
                        self.errorToast.emit(msg3)
                        self._set_status("Open error")

                    self._start_worker(fn3, done3, err3)
                    return

                else:
                    self._set_preview(f"Tool not supported in UI MVP v0:\n{c}")
                    self._set_status("Ready")
                    return

            elif atype == "SHELL":
                self._set_preview("Suggested command (not executed in UI MVP v0):\n\n" + str(acontent))
                self._set_status("Ready")
                return

            elif atype == "CHAT":
                self._set_status("Thinking…")
                user_q = t
                model = self._current_model or os.environ.get("ANION_LLM_MODEL", "")

                def fn_chat():
                    # If filename is mentioned, force a snippet for grounding
                    fname = self._extract_filename(user_q)
                    file_snip = ""
                    if fname:
                        sr = self._call("files_search", {"query": fname, "k": 1, "mode": "name"}, timeout=3.5)
                        if sr.get("ok"):
                            rows = (sr.get("data") or {}).get("rows") or (sr.get("data") or {}).get("results") or []
                            if rows:
                                path = (rows[0].get("path") or "").strip()
                                osn = self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": 200}, timeout=3.5)
                                if osn.get("ok"):
                                    d = osn.get("data") or {}
                                    file_snip = f"{d.get('path','')} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n{d.get('text','')}"

                    prompt = (
                        "You are ANION, an AI OS assistant.\n"
                        "RULES:\n"
                        "- Use ONLY the context provided below.\n"
                        "- Do NOT guess.\n"
                        "- If context is insufficient, say exactly what you need.\n\n"
                        "=== FILE CONTEXT (PRIMARY SOURCE) ===\n"
                        f"{file_snip if file_snip else 'No file snippet available.'}\n\n"
                        "=== USER QUESTION ===\n"
                        f"{user_q}\n"
                    )
                    return self._ollama_chat(prompt, model)

                def done_chat(text_out: str):
                    self._set_preview(text_out or "(no response from model)")
                    self._set_status("Ready")

                def err_chat(msg: str):
                    self.errorToast.emit(f"AI failed: {msg}")
                    self._set_status("Ready")

                self._start_worker(fn_chat, done_chat, err_chat)
                return

            # Default: show the action content
            self._set_preview(str(acontent))
            self._set_status("Ready")

        def err(msg: str):
            self.errorToast.emit(msg)
            self._set_status("intent error")

        self._start_worker(fn, done, err)

    @Slot()
    def refreshActivity(self) -> None:
        def fn():
            return self._call("events_tail", {
                "n": 80,
                "source": "",
                "contains": "",
                "include_telemetry": False
            }, timeout=2.5)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                return
            data = resp.get("data") or {}
            rows = data.get("rows") or []
            self.activityModel.set_items(rows)

        def err(_msg: str):
            pass

        self._start_worker(fn, done, err)
    @Slot()
    def refreshUndo(self) -> None:
        def fn():
            return self._call("context_pack", {
                "max_terminal": 10,
                "max_errors": 5,
                "max_undo": 6,
                "max_summaries": 2,
                "exclude_telemetry": True,
            }, timeout=3.0)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                return
            data = resp.get("data") or {}
            blocks = data.get("blocks") or data  # depending on daemon shape
            hints = blocks.get("undo_hints") or []
            self.undoModel.set_items(hints)

        def err(_msg: str):
            pass

        self._start_worker(fn, done, err)

    def _ollama_generate(self, prompt: str, model: str) -> str:
        import json, urllib.request, urllib.error

        model = (model or "").strip()
        if not model:
            return "__ERR_AI__: model is empty (select a model and press Apply)"

        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.2,
                "num_ctx": 8192,   # safer default; you can raise later
            },
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            return (data.get("response") or "").strip()

        except urllib.error.HTTPError as e:
            # ✅ read Ollama's real error message
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            return f"__ERR_AI__: HTTPError {e.code}: {detail.strip() or str(e)}"

        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"



    def _write_systemd_llm_conf(self, model: str):
        path = os.path.expanduser("~/.config/systemd/user/aniond.service.d/llm.conf")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        txt = (
            "[Service]\n"
            "Environment=ANION_LLM_BASE_URL=http://127.0.0.1:11434\n"
            f"Environment=ANION_LLM_MODEL={model}\n"
        )
        with open(path, "w", encoding="utf-8") as f:
            f.write(txt)

    @Slot(str)
    def switchModel(self, new_model: str):
        new_model = (new_model or "").strip()
        if not new_model:
            return

        # Block embedding-only models
        ln = new_model.lower()
        if "embed" in ln or ln.startswith("nomic-embed"):
            self.errorToast.emit("Embedding models (e.g. nomic-embed-text) cannot be used for chat/summary. Pick an LLM.")
            return
        if new_model in getattr(self, "_embed_models", []):
            self.errorToast.emit("That model is embedding-only (not usable for chat/summary). Pick an LLM.")
            return

        if new_model == self._current_model:
            self.errorToast.emit("Model already selected")
            return

        old_model = (self._current_model or "").strip()
        self._set_status(f"Switching model → {new_model}…")

        def fn():
            # 1) unload old model (best-effort)
            if old_model:
                try:
                    self._ollama_keepalive(old_model, keep_alive=0, prompt="unload")
                except Exception:
                    pass

            # 2) warm new model (best-effort)
            try:
                self._ollama_keepalive(new_model, keep_alive=300, prompt="warmup")
            except Exception as e:
                raise RuntimeError(f"Ollama warmup failed for {new_model}: {type(e).__name__}: {e}")

            # 3) write daemon env + restart daemon
            try:
                self._write_systemd_llm_conf(new_model)
            except Exception as e:
                raise RuntimeError(f"Write systemd llm.conf failed: {type(e).__name__}: {e}")

            try:
                subprocess.check_call(["systemctl", "--user", "daemon-reload"])
                subprocess.check_call(["systemctl", "--user", "restart", "aniond.service"])
            except Exception as e:
                raise RuntimeError(f"Restart daemon failed: {type(e).__name__}: {e}")

            return True

        def done(_ok):
            self._current_model = new_model
            self.currentModelChanged.emit()
            self._set_status("Ready")
            self.errorToast.emit(f"Switched model: {new_model}")

        def err(msg):
            self.errorToast.emit(f"Model switch failed: {msg}")
            self._set_status("Ready")

        self._start_worker(fn, done, err)
