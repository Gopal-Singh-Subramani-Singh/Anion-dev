# backend.py
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Dict, List, Callable, Optional
import psutil
from collections import deque
import time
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
    QThread,
)
import json
import urllib.request
from aniond_client import call as daemon_call, DEFAULT_SOCK  # uses daemon RPC contract
from anion_assistant import (
    QUERY_COMMAND,
    QUERY_HYBRID,
    QUERY_QUERY,
    AssistantSessionMemory,
    build_assistant_suggestions,
    build_grounded_response,
    classify_message,
    sanitize_user_message,
)

# Phase A: Alive Core imports
try:
    from assistant.personality import ANION_SYSTEM_PROMPT
    from assistant.nudges import NudgeEngine, NudgeEvent
    from assistant.suggestions import SuggestionEngine, SuggestionChip
    from assistant.plan_formatter import format_plan_conversational
    from assistant.cache import AssistantCache
    HAS_PHASE_A = True
except ImportError:
    HAS_PHASE_A = False
    NudgeEngine = None
    SuggestionEngine = None

# Phase 13: Presence state engine
try:
    from anion_presence import PresenceEngine, PresenceState, PresenceEvent, VISUAL_TOKENS
    HAS_PRESENCE = True
except ImportError:
    HAS_PRESENCE = False
    PresenceEngine = None
    PresenceState = None

# Phase 8A: D-Bus integration bridge
try:
    from anion_dbus_bridge import DBusBridge
    HAS_DBUS_BRIDGE = True
except ImportError:
    HAS_DBUS_BRIDGE = False
    DBusBridge = None

# Phase E: Ambient Presence formatting helpers
try:
    from assistant.presence_formatter import (
        format_session_duration,
        format_focus_context,
        format_workspace_label,
        format_nudge_preview,
        format_anion_status,
    )
    HAS_PRESENCE_FMT = True
except ImportError:
    HAS_PRESENCE_FMT = False
    def format_session_duration(m): return f"{int(m)}m"
    def format_focus_context(c, max_len=28): return (c or "")[:max_len]
    def format_workspace_label(n, max_len=18): return (n or "default")[:max_len]
    def format_nudge_preview(t, max_len=48): return (t or "")[:max_len]
    def format_anion_status(**kw): return "available"

# Phase M: Model Hub
try:
    from model_hub import ModelHub, ROLE_DEFINITIONS, get_system_hardware
    HAS_MODEL_HUB = True
except ImportError:
    HAS_MODEL_HUB = False
    ModelHub = None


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
# Phase 5 UI Hardening: Signal Coalescing
# -----------------------------
class CoalescingTimer:
    """
    Buffers rapid data updates and applies them in a single model reset.
    Prevents UI thrashing when many events arrive in bursts.
    Usage:
        ct = CoalescingTimer(model.set_items, interval_ms=150)
        ct.schedule(new_data)  # called many times rapidly
        # → model.set_items(latest_data) called once after 150ms
    """
    def __init__(self, apply_fn: Callable, interval_ms: int = 150):
        self._apply_fn = apply_fn
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._flush)
        self._pending = None

    def schedule(self, data):
        """Buffer data for coalesced application."""
        self._pending = data
        if not self._timer.isActive():
            self._timer.start()

    def _flush(self):
        """Apply the latest buffered data."""
        if self._pending is not None:
            try:
                self._apply_fn(self._pending)
            except Exception:
                pass  # model safety — never crash the UI loop
            self._pending = None

    def force_flush(self):
        """Immediately apply pending data (for tab switches)."""
        self._timer.stop()
        self._flush()


# -----------------------------
# Phase 5 UI Hardening: Execution State Machine
# -----------------------------
class ExecutionState:
    """Strict lifecycle for intent/plan execution visualization."""
    CREATED = "created"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    REVERTED = "reverted"
    VALID = {CREATED, APPROVED, EXECUTING, COMPLETED, FAILED, REVERTED}

    # Map free-form daemon status strings → canonical states
    _ALIASES = {
        "CREATED": CREATED, "created": CREATED, "planned": CREATED,
        "PENDING": CREATED, "pending": CREATED, "new": CREATED,
        "APPROVED": APPROVED, "approved": APPROVED,
        "EXECUTING": EXECUTING, "executing": EXECUTING, "running": EXECUTING,
        "in_progress": EXECUTING, "active": EXECUTING,
        "COMPLETED": COMPLETED, "completed": COMPLETED, "done": COMPLETED,
        "success": COMPLETED, "succeeded": COMPLETED,
        "FAILED": FAILED, "failed": FAILED, "error": FAILED,
        "REVERTED": REVERTED, "reverted": REVERTED, "undone": REVERTED,
        "rolled_back": REVERTED,
    }

    @classmethod
    def normalize(cls, raw: str) -> str:
        """Normalize a free-form status string to a canonical state."""
        raw = (raw or "").strip()
        return cls._ALIASES.get(raw, cls.CREATED)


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

class PinnedModel(QAbstractListModel):
    PathRole = Qt.UserRole + 1
    TitleRole = Qt.UserRole + 2

    def __init__(self):
        super().__init__()
        self._items = []  # [{"path": "...", "title":"..."}]

    def roleNames(self):
        return {
            self.PathRole: b"path",
            self.TitleRole: b"title",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role):
        if not index.isValid():
            return None
        item = self._items[index.row()]
        if role == self.PathRole:
            return item.get("path", "")
        if role == self.TitleRole:
            return item.get("title", item.get("path", ""))
        return None

    def items(self):
        return list(self._items)

    def add(self, path: str):
        path = (path or "").strip()
        if not path:
            return
        # de-dupe
        for it in self._items:
            if it.get("path") == path:
                return
        self.beginInsertRows(QModelIndex(), len(self._items), len(self._items))
        self._items.append({"path": path, "title": os.path.basename(path) or path})
        self.endInsertRows()

    def removeAt(self, idx: int):
        if idx < 0 or idx >= len(self._items):
            return
        self.beginRemoveRows(QModelIndex(), idx, idx)
        self._items.pop(idx)
        self.endRemoveRows()

    def clear(self):
        if not self._items:
            return
        self.beginResetModel()
        self._items = []
        self.endResetModel()

# ---- Goal / Memory / Plan models ----

@dataclass
class GoalRow:
    goal_id: int = 0
    title: str = ""
    description: str = ""
    status: str = "active"
    priority: int = 5

class GoalModel(QAbstractListModel):
    IdRole      = Qt.UserRole + 1
    TitleRole   = Qt.UserRole + 2
    DescRole    = Qt.UserRole + 3
    StatusRole  = Qt.UserRole + 4
    PriorityRole = Qt.UserRole + 5

    def __init__(self):
        super().__init__()
        self._items: List[GoalRow] = []

    def roleNames(self):
        return {
            self.IdRole: b"goalId",
            self.TitleRole: b"title",
            self.DescRole: b"description",
            self.StatusRole: b"status",
            self.PriorityRole: b"priority",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.IdRole:       return it.goal_id
        if role == self.TitleRole:    return it.title
        if role == self.DescRole:     return it.description
        if role == self.StatusRole:   return it.status
        if role == self.PriorityRole: return it.priority
        return None

    def set_items(self, goals: List[Dict[str, Any]]):
        items = []
        for g in (goals or []):
            items.append(GoalRow(
                goal_id=int(g.get("id") or 0),
                title=str(g.get("title") or ""),
                description=str(g.get("description") or ""),
                status=str(g.get("status") or "active"),
                priority=int(g.get("priority") or 5),
            ))
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class MemoryRow:
    key: str = ""
    value: str = ""
    category: str = ""
    updated_at: str = ""

class MemoryModel(QAbstractListModel):
    KeyRole      = Qt.UserRole + 1
    ValueRole    = Qt.UserRole + 2
    CategoryRole = Qt.UserRole + 3
    UpdatedRole  = Qt.UserRole + 4

    def __init__(self):
        super().__init__()
        self._items: List[MemoryRow] = []

    def roleNames(self):
        return {
            self.KeyRole:      b"memKey",
            self.ValueRole:    b"memValue",
            self.CategoryRole: b"category",
            self.UpdatedRole:  b"updatedAt",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.KeyRole:      return it.key
        if role == self.ValueRole:    return it.value
        if role == self.CategoryRole: return it.category
        if role == self.UpdatedRole:  return it.updated_at
        return None

    def set_items(self, rows: List[Dict[str, Any]]):
        items = []
        for r in (rows or []):
            items.append(MemoryRow(
                key=str(r.get("key") or ""),
                value=str(r.get("value") or ""),
                category=str(r.get("category") or ""),
                updated_at=str(r.get("updated_at") or r.get("updated") or ""),
            ))
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class PlanStepRow:
    step_id: int = 0
    goal_id: int = 0
    seq: int = 0
    action_type: str = ""
    command: str = ""
    status: str = "pending"
    result: str = ""

class PlanStepModel(QAbstractListModel):
    StepIdRole  = Qt.UserRole + 1
    GoalIdRole  = Qt.UserRole + 2
    SeqRole     = Qt.UserRole + 3
    TypeRole    = Qt.UserRole + 4
    CmdRole     = Qt.UserRole + 5
    StatusRole  = Qt.UserRole + 6
    ResultRole  = Qt.UserRole + 7

    def __init__(self):
        super().__init__()
        self._items: List[PlanStepRow] = []

    def roleNames(self):
        return {
            self.StepIdRole: b"stepId",
            self.GoalIdRole: b"goalId",
            self.SeqRole:    b"seq",
            self.TypeRole:   b"actionType",
            self.CmdRole:    b"command",
            self.StatusRole: b"stepStatus",
            self.ResultRole: b"result",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.StepIdRole:  return it.step_id
        if role == self.GoalIdRole:  return it.goal_id
        if role == self.SeqRole:     return it.seq
        if role == self.TypeRole:    return it.action_type
        if role == self.CmdRole:     return it.command
        if role == self.StatusRole:  return it.status
        if role == self.ResultRole:  return it.result
        return None

    def set_items(self, steps: List[Dict[str, Any]]):
        items = []
        for s in (steps or []):
            items.append(PlanStepRow(
                step_id=int(s.get("id") or 0),
                goal_id=int(s.get("goal_id") or 0),
                seq=int(s.get("seq") or 0),
                action_type=str(s.get("action_type") or s.get("type") or ""),
                command=str(s.get("command") or s.get("cmd") or ""),
                status=str(s.get("status") or "pending"),
                result=str(s.get("result") or ""),
            ))
        self.beginResetModel()
        self._items = items
        self.endResetModel()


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
        # Phase 5.1: Cap to 100 most recent events
        items = items[:100]
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class UndoHint:
    command: str = ""


class UndoModel(QAbstractListModel):
    # (unchanged from original)
    UndoRole = Qt.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        if role == self.UndoRole:
            return self._items[index.row()]
        return None

    def roleNames(self):
        return {self.UndoRole: b"command"}

    def set_items(self, items):
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def clear(self):
        self.set_items([])


class EventModel(QAbstractListModel):
    IdRole = Qt.UserRole + 1
    TimestampRole = Qt.UserRole + 2
    SourceRole = Qt.UserRole + 3
    EventRole = Qt.UserRole + 4
    MetaRole = Qt.UserRole + 5

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == self.IdRole: return item.get("id", "")
        if role == self.TimestampRole:
            ts = item.get("timestamp", "")
            return ts.replace("T", " ").split("+")[0] if isinstance(ts, str) else str(ts)
        if role == self.SourceRole: return item.get("source", "")
        if role == self.EventRole: return item.get("event", "")
        if role == self.MetaRole:
            m = item.get("metadata", "")
            if isinstance(m, (bytes, bytearray)): m = m.decode("utf-8", "ignore")
            if isinstance(m, dict): m = json.dumps(m)
            return (m or "")[:200]
        return None

    def roleNames(self):
        return {
            self.IdRole: b"eventId",
            self.TimestampRole: b"timestamp",
            self.SourceRole: b"source",
            self.EventRole: b"event",
            self.MetaRole: b"meta",
        }

    def set_items(self, items):
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def clear(self):
        self.set_items([])


class SummaryModel(QAbstractListModel):
    IdRole = Qt.UserRole + 1
    CreatedAtRole = Qt.UserRole + 2
    SummaryRole = Qt.UserRole + 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == self.IdRole: return item.get("id", "")
        if role == self.CreatedAtRole:
            ts = item.get("created_at", "")
            return ts.replace("T", " ").split("+")[0] if isinstance(ts, str) else str(ts)
        if role == self.SummaryRole: return item.get("summary", "")
        return None

    def roleNames(self):
        return {
            self.IdRole: b"summaryId",
            self.CreatedAtRole: b"createdAt",
            self.SummaryRole: b"summary",
        }

    def set_items(self, items):
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def clear(self):
        self.set_items([])


@dataclass
class AssistantChatRow:
    sender: str = "assistant"      # user | assistant | system
    kind: str = "assistant"        # user | assistant | system_action | suggestion
    text: str = ""
    ts: str = ""
    query_type: str = ""
    why: str = ""
    confidence: float = 0.0
    plan_id: str = ""


class AssistantChatModel(QAbstractListModel):
    SenderRole = Qt.UserRole + 1
    KindRole = Qt.UserRole + 2
    TextRole = Qt.UserRole + 3
    TsRole = Qt.UserRole + 4
    QueryTypeRole = Qt.UserRole + 5
    WhyRole = Qt.UserRole + 6
    ConfidenceRole = Qt.UserRole + 7
    PlanIdRole = Qt.UserRole + 8

    def __init__(self) -> None:
        super().__init__()
        self._items: List[AssistantChatRow] = []

    def roleNames(self):
        return {
            self.SenderRole: b"chatSender",
            self.KindRole: b"chatKind",
            self.TextRole: b"chatText",
            self.TsRole: b"chatTs",
            self.QueryTypeRole: b"chatQueryType",
            self.WhyRole: b"chatWhy",
            self.ConfidenceRole: b"chatConfidence",
            self.PlanIdRole: b"chatPlanId",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        it = self._items[index.row()]
        if role == self.SenderRole: return it.sender
        if role == self.KindRole: return it.kind
        if role == self.TextRole: return it.text
        if role == self.TsRole: return it.ts
        if role == self.QueryTypeRole: return it.query_type
        if role == self.WhyRole: return it.why
        if role == self.ConfidenceRole: return float(it.confidence)
        if role == self.PlanIdRole: return it.plan_id
        return None

    def append(self, row: AssistantChatRow) -> None:
        # Keep this model bounded so rapid input does not degrade UI responsiveness.
        if len(self._items) >= 200:
            self.beginRemoveRows(QModelIndex(), 0, 0)
            self._items.pop(0)
            self.endRemoveRows()
        pos = len(self._items)
        self.beginInsertRows(QModelIndex(), pos, pos)
        self._items.append(row)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._items = []
        self.endResetModel()

    def update_last_text(self, text: str) -> None:
        """Phase A: Update the text of the last row (for streaming)."""
        if not self._items:
            return
        idx = len(self._items) - 1
        self._items[idx].text = text
        model_idx = self.index(idx, 0)
        self.dataChanged.emit(model_idx, model_idx, [self.TextRole])

class UndoHintModel(QAbstractListModel):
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


# ── Phase 10 Triage Model ──

@dataclass
class TriageItemRow:
    item_type: str = ""        # "duplicate", "old_file", "temp_file", "suggestion", "action"
    path: str = ""
    message: str = ""
    size: int = 0
    detail: str = ""
    action_id: int = 0
    group_hash: str = ""
    status: str = ""

class TriageItemModel(QAbstractListModel):
    TypeRole     = Qt.UserRole + 1
    PathRole     = Qt.UserRole + 2
    MessageRole  = Qt.UserRole + 3
    SizeRole     = Qt.UserRole + 4
    DetailRole   = Qt.UserRole + 5
    ActionIdRole = Qt.UserRole + 6
    GroupRole    = Qt.UserRole + 7
    StatusRole   = Qt.UserRole + 8

    def __init__(self):
        super().__init__()
        self._items: List[TriageItemRow] = []

    def roleNames(self):
        return {
            self.TypeRole:     b"triageType",
            self.PathRole:     b"triagePath",
            self.MessageRole:  b"triageMessage",
            self.SizeRole:     b"triageSize",
            self.DetailRole:   b"triageDetail",
            self.ActionIdRole: b"triageActionId",
            self.GroupRole:    b"triageGroup",
            self.StatusRole:   b"triageStatus",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.TypeRole:     return it.item_type
        if role == self.PathRole:     return it.path
        if role == self.MessageRole:  return it.message
        if role == self.SizeRole:     return it.size
        if role == self.DetailRole:   return it.detail
        if role == self.ActionIdRole: return it.action_id
        if role == self.GroupRole:    return it.group_hash
        if role == self.StatusRole:   return it.status
        return None

    def set_items(self, rows: List[Dict[str, Any]]):
        items = []
        for r in (rows or []):
            items.append(TriageItemRow(
                item_type=str(r.get("type") or r.get("item_type") or ""),
                path=str(r.get("path") or r.get("source_path") or ""),
                message=str(r.get("message") or ""),
                size=int(r.get("size") or r.get("waste_bytes") or 0),
                detail=str(r.get("detail") or r.get("days_unused") or ""),
                action_id=int(r.get("action_id") or r.get("id") or 0),
                group_hash=str(r.get("group_hash") or r.get("group") or ""),
                status=str(r.get("status") or ""),
            ))
        self.beginResetModel()
        self._items = items
        self.endResetModel()


# ── Phase 8A Models ──

@dataclass
class WorkspaceRow:
    ws_id: int = 0
    name: str = ""
    status: str = "active"
    is_active: int = 0
    is_pinned: int = 0
    active_score: float = 0.0
    entity_count: int = 0

class WorkspaceListModel(QAbstractListModel):
    IdRole      = Qt.UserRole + 1
    NameRole    = Qt.UserRole + 2
    StatusRole  = Qt.UserRole + 3
    ActiveRole  = Qt.UserRole + 4
    PinnedRole  = Qt.UserRole + 5
    ScoreRole   = Qt.UserRole + 6
    CountRole   = Qt.UserRole + 7

    def __init__(self):
        super().__init__()
        self._items: List[WorkspaceRow] = []

    def roleNames(self):
        return {
            self.IdRole:     b"wsId",
            self.NameRole:   b"wsName",
            self.StatusRole: b"wsStatus",
            self.ActiveRole: b"wsActive",
            self.PinnedRole: b"wsPinned",
            self.ScoreRole:  b"wsScore",
            self.CountRole:  b"wsEntityCount",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.IdRole:     return it.ws_id
        if role == self.NameRole:   return it.name
        if role == self.StatusRole: return it.status
        if role == self.ActiveRole: return it.is_active
        if role == self.PinnedRole: return it.is_pinned
        if role == self.ScoreRole:  return float(it.active_score)
        if role == self.CountRole:  return it.entity_count
        return None

    def set_items(self, rows: List[Dict[str, Any]]):
        items = []
        for r in (rows or []):
            items.append(WorkspaceRow(
                ws_id=int(r.get("id") or 0),
                name=str(r.get("name") or "Workspace"),
                status=str(r.get("status") or "active"),
                is_active=int(r.get("is_active") or 0),
                is_pinned=int(r.get("is_pinned") or 0),
                active_score=float(r.get("active_score") or 0.0),
                entity_count=len(r.get("entities") or []),
            ))
        # Phase 5.1: Cap to 50 workspaces
        items = items[:50]
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class WorkspaceEntityRow:
    entity_id: str = ""
    entity_type: str = "file"
    score: float = 0.0
    role: str = "support_file"

class WorkspaceEntityModel(QAbstractListModel):
    EntityIdRole   = Qt.UserRole + 1
    EntityTypeRole = Qt.UserRole + 2
    ScoreRole      = Qt.UserRole + 3
    RoleRole       = Qt.UserRole + 4

    def __init__(self):
        super().__init__()
        self._items: List[WorkspaceEntityRow] = []

    def roleNames(self):
        return {
            self.EntityIdRole:   b"entityId",
            self.EntityTypeRole: b"entityType",
            self.ScoreRole:      b"entityScore",
            self.RoleRole:       b"entityRole",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.EntityIdRole:   return it.entity_id
        if role == self.EntityTypeRole: return it.entity_type
        if role == self.ScoreRole:      return float(it.score)
        if role == self.RoleRole:       return it.role
        return None

    def set_items(self, rows: List[Dict[str, Any]]):
        items = []
        for r in (rows or []):
            items.append(WorkspaceEntityRow(
                entity_id=str(r.get("entity_id") or ""),
                entity_type=str(r.get("entity_type") or "file"),
                score=float(r.get("score") or 0.0),
                role=str(r.get("role") or "support_file"),
            ))
        # Phase 5.1: Cap to 200 entities
        items = items[:200]
        self.beginResetModel()
        self._items = items
        self.endResetModel()


@dataclass
class SuggestionRow:
    suggestion_type: str = ""
    message: str = ""
    ts: str = ""
    workspace_id: int = 0
    device_id: str = ""
    dismissed: bool = False
    confidence_score: float = 0.0
    source_rule: str = ""
    suggestion_id: str = ""
    # Phase 5.1 Explainability
    explanation: str = ""

class SuggestionListModel(QAbstractListModel):
    TypeRole       = Qt.UserRole + 1
    MessageRole    = Qt.UserRole + 2
    TsRole         = Qt.UserRole + 3
    WsIdRole       = Qt.UserRole + 4
    DevIdRole      = Qt.UserRole + 5
    ConfidenceRole = Qt.UserRole + 6
    RuleRole       = Qt.UserRole + 7
    SugIdRole      = Qt.UserRole + 8
    ExplainRole    = Qt.UserRole + 9

    def __init__(self):
        super().__init__()
        self._items: List[SuggestionRow] = []

    def roleNames(self):
        return {
            self.TypeRole:       b"sugType",
            self.MessageRole:    b"sugMessage",
            self.TsRole:         b"sugTs",
            self.WsIdRole:       b"sugWsId",
            self.DevIdRole:      b"sugDevId",
            self.ConfidenceRole: b"sugConfidence",
            self.RuleRole:       b"sugRule",
            self.SugIdRole:      b"sugId",
            self.ExplainRole:    b"sugExplain",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.TypeRole:       return it.suggestion_type
        if role == self.MessageRole:    return it.message
        if role == self.TsRole:         return it.ts
        if role == self.WsIdRole:       return it.workspace_id
        if role == self.DevIdRole:      return it.device_id
        if role == self.ConfidenceRole: return float(it.confidence_score)
        if role == self.RuleRole:       return it.source_rule
        if role == self.SugIdRole:      return it.suggestion_id
        if role == self.ExplainRole:    return it.explanation
        return None

    def set_items(self, rows: List[Dict[str, Any]], active_ws_id: int = 0):
        items = []
        seen = set()
        now = time.time()
        SUGGESTION_TTL = 3600 # 1 hour
        active_ws = active_ws_id
        
        for r in (rows or []):
            try:
                # 1. Deduplication
                sug_id = str(r.get("suggestion_id") or r.get("id") or "")
                if not sug_id or sug_id in seen:
                    continue
                
                # 2. TTL Check (Part 1.2)
                # If backend provides a numeric 'ts', we check age
                row_ts = r.get("ts")
                if isinstance(row_ts, (int, float)) and (now - row_ts) > SUGGESTION_TTL:
                    continue
                
                # 3. Context/Workspace Binding (Part 1.3)
                # Only show suggestions for the currently active workspace if workspace_id is provided
                row_ws = int(r.get("workspace_id") or 0)
                if row_ws > 0 and active_ws > 0 and row_ws != active_ws:
                    continue

                seen.add(sug_id)
                items.append(SuggestionRow(
                    suggestion_type=str(r.get("type") or ""),
                    message=str(r.get("message") or ""),
                    ts=str(r.get("ts") or ""),
                    workspace_id=int(r.get("workspace_id") or 0),
                    device_id=str(r.get("device_id") or ""),
                    confidence_score=float(r.get("confidence_score") or r.get("confidence") or 0.0),
                    source_rule=str(r.get("source_rule") or ""),
                    suggestion_id=sug_id,
                    explanation=str(r.get("explanation") or r.get("reasoning") or ""),
                ))
            except Exception:
                continue
        # Phase 5.1 Priority sort and truncate
        items.sort(key=lambda x: x.confidence_score, reverse=True)
        items = items[:20]
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def clear(self):
        self.beginResetModel()
        self._items = []
        self.endResetModel()

    def dismiss_at(self, idx: int):
        if 0 <= idx < len(self._items):
            self.beginRemoveRows(QModelIndex(), idx, idx)
            self._items.pop(idx)
            self.endRemoveRows()

    def get_item_at(self, idx: int) -> Optional[SuggestionRow]:
        if 0 <= idx < len(self._items):
            return self._items[idx]
        return None


@dataclass
class IntentPlanRow:
    plan_id: str = ""
    query: str = ""
    intent: str = ""
    intent_class: str = ""
    status: str = "CREATED"
    approved: bool = False
    steps_json: str = "[]"
    explanation: str = ""
    confidence: float = 0.0
    routing_mode: str = "confirm"

class IntentPlanModel(QAbstractListModel):
    PlanIdRole  = Qt.UserRole + 1
    QueryRole   = Qt.UserRole + 2
    IntentRole  = Qt.UserRole + 3
    ClassRole   = Qt.UserRole + 4
    StatusRole  = Qt.UserRole + 5
    ApprovedRole = Qt.UserRole + 6
    StepsRole   = Qt.UserRole + 7
    ExplainRole = Qt.UserRole + 8
    ConfidenceRole = Qt.UserRole + 9
    RoutingRole = Qt.UserRole + 10

    def __init__(self):
        super().__init__()
        self._items: List[IntentPlanRow] = []

    def roleNames(self):
        return {
            self.PlanIdRole:   b"planId",
            self.QueryRole:    b"planQuery",
            self.IntentRole:   b"planIntent",
            self.ClassRole:    b"planClass",
            self.StatusRole:   b"planStatus",
            self.ApprovedRole: b"planApproved",
            self.StepsRole:    b"planSteps",
            self.ExplainRole:  b"planExplain",
            self.ConfidenceRole: b"planConfidence",
            self.RoutingRole: b"planRouting",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.PlanIdRole:   return it.plan_id
        if role == self.QueryRole:    return it.query
        if role == self.IntentRole:   return it.intent
        if role == self.ClassRole:    return it.intent_class
        if role == self.StatusRole:   return it.status
        if role == self.ApprovedRole: return it.approved
        if role == self.StepsRole:    return it.steps_json
        if role == self.ExplainRole:  return it.explanation
        if role == self.ConfidenceRole: return it.confidence
        if role == self.RoutingRole: return it.routing_mode
        return None

    def set_items(self, rows: List[Dict[str, Any]]):
        items = []
        for r in (rows or []):
            try:
                steps = r.get("steps") or r.get("steps_json") or []
                if isinstance(steps, str):
                    try:
                        steps = json.loads(steps)
                    except Exception:
                        steps = []
                items.append(IntentPlanRow(
                    plan_id=str(r.get("id") or r.get("plan_id") or ""),
                    query=str(r.get("query") or ""),
                    intent=str(r.get("intent") or ""),
                    intent_class=str(r.get("intent_class") or ""),
                    status=ExecutionState.normalize(str(r.get("status") or "CREATED")),
                    approved=bool(r.get("approved")),
                    steps_json=json.dumps(steps) if isinstance(steps, list) else str(steps),
                    explanation=str(r.get("explanation") or r.get("reasoning") or ""),
                    confidence=float(r.get("confidence") or 0.0),
                    routing_mode=str(r.get("route") or r.get("routing_mode") or "confirm"),
                ))
            except Exception as e:
                print(f"Error parsing plan row: {e}")
                continue
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def clear(self):
        self.beginResetModel()
        self._items = []
        self.endResetModel()


@dataclass
class ContextSnapshotRow:
    snapshot_id: int = 0
    ts: str = ""
    active_app: str = ""
    window_title: str = ""
    snippet: str = ""
    linked_file: str = ""

class ContextSnapshotModel(QAbstractListModel):
    IdRole      = Qt.UserRole + 1
    TsRole      = Qt.UserRole + 2
    AppRole     = Qt.UserRole + 3
    TitleRole   = Qt.UserRole + 4
    SnippetRole = Qt.UserRole + 5
    FileRole    = Qt.UserRole + 6

    def __init__(self):
        super().__init__()
        self._items: List[ContextSnapshotRow] = []

    def roleNames(self):
        return {
            self.IdRole:      b"snapId",
            self.TsRole:      b"snapTs",
            self.AppRole:     b"snapApp",
            self.TitleRole:   b"snapTitle",
            self.SnippetRole: b"snapSnippet",
            self.FileRole:    b"snapFile",
        }

    def rowCount(self, parent=QModelIndex()):
        return len(self._items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        if role == self.IdRole:      return it.snapshot_id
        if role == self.TsRole:      return it.ts
        if role == self.AppRole:     return it.active_app
        if role == self.TitleRole:   return it.window_title
        if role == self.SnippetRole: return it.snippet
        if role == self.FileRole:    return it.linked_file
        return None

    def set_items(self, rows: List[Dict[str, Any]]):
        items = []
        for r in (rows or []):
            meta = r.get("metadata") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            items.append(ContextSnapshotRow(
                snapshot_id=int(r.get("id") or 0),
                ts=str(r.get("ts") or "").replace("T", " ").split("+")[0],
                active_app=str(r.get("active_app") or ""),
                window_title=str(r.get("active_window_title") or ""),
                snippet=str(r.get("focused_text_snippet") or "")[:200],
                linked_file=str(meta.get("resolved_path") or r.get("full_text_path") or ""),
            ))
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def clear(self):
        self.beginResetModel()
        self._items = []
        self.endResetModel()


# -----------------------------
# Active Window Watcher
# -----------------------------
class ContextWatcher(QThread):
    context_changed = Signal(str)

    def run(self):
        try:
            import subprocess, re
            self.update_context()
            proc = subprocess.Popen(["xprop", "-root", "-spy", "_NET_ACTIVE_WINDOW"], stdout=subprocess.PIPE, text=True)
            for line in iter(proc.stdout.readline, ""):
                if "_NET_ACTIVE_WINDOW" in line:
                    self.update_context()
        except Exception as e:
            print(f"ContextWatcher error: {e}")

    def update_context(self):
        try:
            import subprocess, re
            out = subprocess.check_output(["xprop", "-root", "_NET_ACTIVE_WINDOW"], text=True)
            m = re.search(r"window id # (0x[0-9a-fA-F]+)", out)
            if not m:
                return
            wid = m.group(1)
            
            # Ignore root window 0x0
            if wid == "0x0": return

            out_name = subprocess.check_output(["xprop", "-id", wid, "_NET_WM_NAME"], text=True, stderr=subprocess.DEVNULL)
            m2 = re.search(r'_NET_WM_NAME.*= "(.*)"', out_name)
            if m2:
                self.context_changed.emit(m2.group(1))
            else:
                out_name2 = subprocess.check_output(["xprop", "-id", wid, "WM_NAME"], text=True, stderr=subprocess.DEVNULL)
                m3 = re.search(r'WM_NAME.*= "(.*)"', out_name2)
                if m3:
                    self.context_changed.emit(m3.group(1))
        except Exception:
            pass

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
    pinnedModelChanged = Signal()
    previewModeChanged = Signal()
    perfChanged = Signal()
    contextInfoChanged = Signal()
    suggestionsChanged = Signal()
    goalsModelChanged = Signal()
    memoryModelChanged = Signal()
    planModelChanged = Signal()
    activeTabChanged = Signal()
    eventsModelChanged = Signal()
    summaryModelChanged = Signal()
    activeWindowContextChanged = Signal()
    situationBulletinChanged = Signal()
    notificationTriggered = Signal(str)
    # Phase 8A signals
    workspaceListChanged = Signal()
    workspaceEntitiesChanged = Signal()
    suggestionFeedChanged = Signal()
    intentPlansChanged = Signal()
    contextSnapshotsChanged = Signal()
    activeWorkspaceInfoChanged = Signal()
    pendingPlanChanged = Signal()
    # Phase 10 signals
    triageModelChanged = Signal()
    # Phase 5 UI Hardening signals
    systemActivityChanged = Signal()
    # Phase 12 signals
    assistantChatChanged = Signal()
    assistantPendingPlanChanged = Signal()
    # Phase 13: Presence Layer signals
    presenceStateChanged = Signal()
    presencePulseTriggered = Signal()
    # Phase A: Alive Core signals
    assistantStreamToken = Signal(str)
    assistantGreetingChanged = Signal()
    assistantSuggestionChipChanged = Signal()
    assistantNudgeReceived = Signal(str)
    # Phase E: Ambient Presence Layer signals
    ambientPresenceChanged = Signal()
    ambientNudgeChanged = Signal()
    # Phase M: Model Hub signals
    modelHubChanged = Signal()
    modelHubTestResultReady = Signal(str)
    modelHubActionFinished = Signal(str, str, bool, str)  # modelId, action, success, message


    def __init__(self, sock_path: str = DEFAULT_SOCK) -> None:
        super().__init__()
        self.sock_path = sock_path
        self._status = "Connecting…"
        self._preview = ""
        self._intent_text = ""
        self._selected_path = ""
        self._pinned_paths = [] # Added from instruction
        self._active_window_context = "Desktop"
        self._situation_bulletin = "Scanning system awareness..."

        # ── Phase 5: Transparency layer ──
        self._system_activity = ""  # "What is happening right now"

        # ── Phase 5: Graceful degradation ──
        self._service_health = {
            "daemon": False,
            "ollama": False,
            "dbus": False,
        }
        self._was_disconnected = True  # Track reconnection for auto-refresh

        self._context_watcher = ContextWatcher()
        self._context_watcher.context_changed.connect(self._set_active_window_context)
        self._context_watcher.start()

        # New Context Tree models
        self._events_model = EventModel()
        self._summary_model = SummaryModel()

        self._results_model = FileResultsModel() # Changed from instruction: self.resultsModel to self._results_model, and FileResultsModel to ResultsModel (assuming ResultsModel is the new name for FileResultsModel based on later usage in searchCT)
        self.activityModel = ActivityModel()
        self.undoModel = UndoModel()

        # ---- New feature models ----
        self._goals_model = GoalModel()
        self._memory_model = MemoryModel()
        self._plan_model = PlanStepModel()
        self._active_tab = 0  # 0=Spotlight, 1=Goals, 2=Memory, 3=Context, 4=Workspace, 5=Suggestions, 6=Assistant

        # ── Phase 8A models ──
        self._workspace_list_model = WorkspaceListModel()
        self._workspace_entity_model = WorkspaceEntityModel()
        self._suggestion_feed_model = SuggestionListModel()
        self._intent_plan_model = IntentPlanModel()
        self._context_snapshot_model = ContextSnapshotModel()
        self._active_workspace_name = ""
        self._active_workspace_id = 0
        self._pending_plan_id = ""
        self._pending_plan_data = {}

        # ── Phase 12: Conversational assistant state ──
        self._assistant_chat_model = AssistantChatModel()
        self._assistant_session = AssistantSessionMemory(max_messages=30, max_actions=15)
        self._assistant_pending_plan_id = ""
        self._assistant_chat_opened_once = False

        # ── Phase A: Alive Core state ──
        self._nudge_engine = NudgeEngine(
            on_nudge=self._on_nudge_fired,
        ) if HAS_PHASE_A and NudgeEngine else None
        self._suggestion_engine = SuggestionEngine() if HAS_PHASE_A and SuggestionEngine else None
        self._current_suggestion: Optional[dict] = None
        self._assistant_streaming = False
        self._assistant_greeting_text = ""

        # ── Phase 13: Presence engine ──
        self._presence_engine = PresenceEngine(
            event_callback=self._on_presence_event,
        ) if HAS_PRESENCE else None

        # ── Phase E: Ambient Presence Layer state ──
        self._session_start_time = time.monotonic()
        self._ambient_workspace_label = "default"
        self._ambient_focus_context = "Desktop"
        self._ambient_session_duration = "just now"
        self._ambient_anion_status = "available"
        self._ambient_has_nudge = False
        self._ambient_nudge_preview = ""
        self._ambient_is_thinking = False
        self._ambient_last_attention_ts = 0.0

        # ── Phase 10: Triage model ──
        self._triage_model = TriageItemModel()

        # ── Phase 8A: D-Bus bridge ──
        self._dbus_bridge = DBusBridge() if HAS_DBUS_BRIDGE else None

        # ── Phase M: Model Hub ──
        self._model_hub = None
        self._model_hub_filtered = []
        self._model_hub_installed = []
        self._model_hub_roles = []
        self._model_hub_installed_names = []
        self._model_hub_hardware_info = ""
        self._model_hub_test_output = ""
        self._model_hub_test_latency = ""
        if HAS_MODEL_HUB and ModelHub:
            self._model_hub = ModelHub(
                on_progress=self._on_model_hub_progress,
                on_action_done=self._on_model_hub_action_done,
            )

        self._pool = QThreadPool.globalInstance()
        self._workers = set()
        self._current_model = os.environ.get("ANION_LLM_MODEL", "")
        QTimer.singleShot(300, self.refreshModels)  # populate on startup
        self._model_list = []
        self._llm_models = []
        self._embed_models = []

        # ── Phase 5: Signal coalescing for high-frequency models ──
        self._activity_coalescer = CoalescingTimer(self.activityModel.set_items, interval_ms=200)
        
        # Phase 5.1: Pass self._active_workspace_id as an extra argument to set_items
        def _suggestion_setter(items):
            self._suggestion_feed_model.set_items(items, active_ws_id=self._active_workspace_id)
        
        self._suggestion_coalescer = CoalescingTimer(_suggestion_setter, interval_ms=250)
        self._context_snap_coalescer = CoalescingTimer(self._context_snapshot_model.set_items, interval_ms=300)
        self._bulletin_coalescer = CoalescingTimer(self._apply_bulletin, interval_ms=500)

        # Pollers (Phase 5: reduced intervals to prevent UI thrashing)
        self._activity_timer = QTimer(self)
        self._activity_timer.setInterval(3000)  # was 1200ms

        self._undo_timer = QTimer(self)
        self._undo_timer.setInterval(8000)  # was 2500ms

        self._goals_timer = QTimer(self)
        self._goals_timer.setInterval(15000)  # was 5000ms

        self._connect_timer = QTimer(self)
        self._connect_timer.setInterval(1500)  # keep — critical for daemon reconnection

        self._connect_timer.timeout.connect(self._ping_and_start)
        self._activity_timer.timeout.connect(self.refreshActivity)
        self._undo_timer.timeout.connect(self.refreshUndo)
        self._goals_timer.timeout.connect(self.refreshGoals)

        # Proactive Agent Timer (every 2 minutes for now for testing, can be 5-10 later)
        self._proactive_timer = QTimer(self)
        self._proactive_timer.setInterval(120000) 
        self._proactive_timer.timeout.connect(self.refreshProactiveBulletin)
        self._proactive_timer.start()

        # Phase 8A: D-Bus pollers (Phase 5: reduced intervals)
        self._workspace_timer = QTimer(self)
        self._workspace_timer.setInterval(12000)  # was 5000ms
        self._workspace_timer.timeout.connect(self.refreshWorkspaces)

        self._suggestion_timer = QTimer(self)
        self._suggestion_timer.setInterval(20000)  # was 10000ms
        self._suggestion_timer.timeout.connect(self.refreshSuggestionFeed)

        self._context_snap_timer = QTimer(self)
        self._context_snap_timer.setInterval(15000)  # was 8000ms
        self._context_snap_timer.timeout.connect(self.refreshContextSnapshots)

        self._connect_timer.start()
        QTimer.singleShot(5000, self.refreshProactiveBulletin) # Initial scan after startup

        # Phase 13: Auto-clear timer for transient presence states (every 2s)
        if self._presence_engine:
            self._presence_autoclear_timer = QTimer(self)
            self._presence_autoclear_timer.setInterval(2000)
            self._presence_autoclear_timer.timeout.connect(self._presence_auto_clear)
            self._presence_autoclear_timer.start()

            # Phase 13.1: Focus state sync timer (every 10s, lightweight D-Bus query)
            self._presence_focus_timer = QTimer(self)
            self._presence_focus_timer.setInterval(10000)
            self._presence_focus_timer.timeout.connect(self._presence_sync_focus)
            self._presence_focus_timer.start()
            self._last_behavior_focus_state = "active"  # default: non-suppressed

        # Phase E: Ambient presence aggregation timer (every 10s, lightweight)
        self._ambient_timer = QTimer(self)
        self._ambient_timer.setInterval(10000)
        self._ambient_timer.timeout.connect(self._refresh_ambient_presence)
        self._ambient_timer.start()
        # Initial ambient refresh after 2s
        QTimer.singleShot(2000, self._refresh_ambient_presence)
        # ---- System monitor ----
        self._cpu_series = deque(maxlen=60)
        self._ram_series = deque(maxlen=60)
        self._bat_series = deque(maxlen=60)

        self._cpu_text = "—"
        self._ram_text = "—"
        self._bat_text = "—"
        self._has_battery = False

        # Phase 5.1 Dataset versioning timestamps
        self._last_signal_ts = {
            "suggestions": 0.0,
            "plans": 0.0,
            "activity": 0.0
        }
        self._plan_step_status_cache: Dict[str, Dict[str, str]] = {}
        self._plan_status_cache: Dict[str, str] = {}
        self._plan_display_cache: Dict[str, tuple] = {}

        self._sys_timer = QTimer(self)
        self._sys_timer.setInterval(1000)
        self._sys_timer.timeout.connect(self._update_system_stats)
        self._sys_timer.start()
        self._pinned_model = PinnedModel()
        self._max_pins = 5
        self._preview_mode = "READY"   # READY | FILE | FOLDER | AI | ERROR | SYMBOL
        self._perf = {"lastOp": "", "ms": 0, "ctxLines": 0, "ctxChars": 0}
        self._ctx = {"pinned": 0, "model": (self._current_model or ""), "mode": self._preview_mode}
        self._suggestions = []  # list[str]

        # optional: timeline uses existing activityModel (events_tail)
        self._timeline_enabled = False

        # ── Phase 5: Start only tab-0 (Spotlight) pollers initially ──
        self._activate_tab_timers(0)

    @Property(str, notify=situationBulletinChanged)
    def situationBulletin(self) -> str:
        return self._situation_bulletin

    def _set_situation_bulletin(self, text: str):
        if self._situation_bulletin != text:
            self._situation_bulletin = text
            self.situationBulletinChanged.emit()

    def _apply_bulletin(self, text: str):
        """Called by the bulletin coalescer to apply the latest text."""
        self._set_situation_bulletin(text if isinstance(text, str) else str(text))

    # ── Phase 13: Presence Layer Properties ──

    @Property(str, notify=presenceStateChanged)
    def presenceState(self) -> str:
        if self._presence_engine:
            return self._presence_engine.state.value
        return "idle"

    @Property(str, notify=presenceStateChanged)
    def presenceAccentColor(self) -> str:
        if self._presence_engine:
            return self._presence_engine.visual.accent_color
        return "#4a8cff"

    @Property(float, notify=presenceStateChanged)
    def presenceGlowIntensity(self) -> float:
        if self._presence_engine:
            return self._presence_engine.visual.glow_intensity
        return 0.15

    @Property(float, notify=presenceStateChanged)
    def presenceScale(self) -> float:
        if self._presence_engine:
            return self._presence_engine.visual.scale
        return 1.0

    @Property(float, notify=presenceStateChanged)
    def presenceOpacity(self) -> float:
        if self._presence_engine:
            return self._presence_engine.visual.opacity
        return 0.7

    @Property(str, notify=presenceStateChanged)
    def presenceLabel(self) -> str:
        if self._presence_engine:
            return self._presence_engine.visual.label
        return "idle"

    @Property(bool, notify=presenceStateChanged)
    def presenceDegraded(self) -> bool:
        if self._presence_engine:
            return self._presence_engine.degraded
        return False

    def _on_presence_event(self, event) -> None:
        """Callback from the PresenceEngine when state changes or events fire."""
        if not event:
            return
        if event.event_type == "presence.state_changed":
            self.presenceStateChanged.emit()
        elif event.event_type == "presence.attention_triggered":
            self.presencePulseTriggered.emit()
        # Phase 13.1: suppressed events are logged but NOT emitted to UI
        # (that's the whole point — the orb stays calm)

        # Log observability event to daemon
        self._log_ui_event(event.event_type, {
            "state": event.state,
            "trigger": event.trigger,
            "previous_state": getattr(event, "previous_state", ""),
        })

    def _presence_auto_clear(self) -> None:
        """Periodic check to auto-clear transient presence states."""
        if self._presence_engine:
            self._presence_engine.check_auto_clear()

    def _presence_sync_focus(self) -> None:
        """Phase 13.1: Poll behavior engine focus state via D-Bus.

        Lightweight: single D-Bus call, constant-time processing.
        Fail-open: if behavior state is unavailable, defaults to non-suppressed.
        Only calls set_focused when state actually changes.
        """
        if not self._presence_engine:
            return

        focus_state = "active"  # fail-open default
        try:
            if self._dbus_bridge:
                behavior = self._dbus_bridge.get_behavior_state()
                if isinstance(behavior, dict):
                    focus_state = behavior.get("focus_state", "active") or "active"
        except Exception:
            pass  # fail-open: non-suppressed behavior

        # Only call on_focus_changed if state actually changed
        if focus_state != self._last_behavior_focus_state:
            self._last_behavior_focus_state = focus_state
            self._presence_engine.on_focus_changed(focus_state)

    @Slot()
    def presenceOrbClicked(self) -> None:
        """Handle click on the presence orb — open assistant panel."""
        if self._presence_engine:
            self._presence_engine.record_interaction("click")
        # Switch to assistant tab
        self.setActiveTab(6)

    # ══════════════════════════════════════════════════════════════
    # Phase E: Ambient Presence Layer — Properties & Logic
    # ══════════════════════════════════════════════════════════════

    @Property(str, notify=ambientPresenceChanged)
    def ambientAnionStatus(self) -> str:
        return self._ambient_anion_status

    @Property(str, notify=ambientPresenceChanged)
    def ambientWorkspaceLabel(self) -> str:
        return self._ambient_workspace_label

    @Property(str, notify=ambientPresenceChanged)
    def ambientSessionDuration(self) -> str:
        return self._ambient_session_duration

    @Property(str, notify=ambientPresenceChanged)
    def ambientFocusContext(self) -> str:
        return self._ambient_focus_context

    @Property(bool, notify=ambientNudgeChanged)
    def ambientHasNudge(self) -> bool:
        return self._ambient_has_nudge

    @Property(str, notify=ambientNudgeChanged)
    def ambientNudgePreview(self) -> str:
        return self._ambient_nudge_preview

    @Property(bool, notify=ambientPresenceChanged)
    def ambientIsThinking(self) -> bool:
        return self._ambient_is_thinking

    @Property(str, notify=ambientPresenceChanged)
    def ambientPresenceColor(self) -> str:
        """Accent color for the ambient bar status dot."""
        if self._presence_engine:
            return self._presence_engine.visual.accent_color
        return "#4a8cff"

    def _refresh_ambient_presence(self) -> None:
        """Lightweight periodic aggregation of ambient presence state.

        Pulls from existing cached data only — no new daemon calls.
        Event-driven updates happen via _on_ambient_nudge / _on_ambient_thinking.
        """
        changed = False

        # 1. Session duration
        elapsed_min = (time.monotonic() - self._session_start_time) / 60.0
        new_dur = format_session_duration(elapsed_min)
        if new_dur != self._ambient_session_duration:
            self._ambient_session_duration = new_dur
            changed = True

        # 2. Focus context — reuse existing active window context
        new_focus = format_focus_context(self._active_window_context)
        if new_focus != self._ambient_focus_context:
            self._ambient_focus_context = new_focus
            changed = True

        # 3. Workspace label — reuse existing cached workspace name
        ws_name = self._active_workspace_name or ""
        new_ws = format_workspace_label(ws_name)
        if new_ws != self._ambient_workspace_label:
            self._ambient_workspace_label = new_ws
            changed = True

        # 4. Anion status
        pe = self._presence_engine
        new_status = format_anion_status(
            is_thinking=self._ambient_is_thinking,
            has_nudge=self._ambient_has_nudge,
            is_degraded=(pe.degraded if pe else False),
            presence_state=(pe.state.value if pe else "idle"),
        )
        if new_status != self._ambient_anion_status:
            self._ambient_anion_status = new_status
            changed = True

        # 5. Nudge state — check from nudge engine
        has_nudge = False
        nudge_text = ""
        if self._nudge_engine and self._nudge_engine.active_nudge:
            has_nudge = True
            nudge_text = format_nudge_preview(
                self._nudge_engine.active_nudge.text
            )
        if has_nudge != self._ambient_has_nudge or nudge_text != self._ambient_nudge_preview:
            self._ambient_has_nudge = has_nudge
            self._ambient_nudge_preview = nudge_text
            self.ambientNudgeChanged.emit()

        if changed:
            self.ambientPresenceChanged.emit()

    @Slot()
    def ambientBarClicked(self) -> None:
        """Handle click on the ambient presence bar — open full assistant."""
        self._log_ui_event("ambient.bar_clicked", {})
        if self._presence_engine:
            self._presence_engine.record_interaction("ambient_bar_click")
        # Clear nudge indicator
        if self._ambient_has_nudge:
            self._ambient_has_nudge = False
            self._ambient_nudge_preview = ""
            self.ambientNudgeChanged.emit()
        # Open assistant
        self.openAssistantChat()
        self.setActiveTab(6)

    @Slot()
    def dismissAmbientNudge(self) -> None:
        """Dismiss the ambient nudge indicator without opening assistant."""
        if self._nudge_engine:
            self._nudge_engine.dismiss_nudge()
        self._ambient_has_nudge = False
        self._ambient_nudge_preview = ""
        self.ambientNudgeChanged.emit()
        self._log_ui_event("ambient.nudge_dismissed", {})

    # ── Phase 5: Transparency Layer ──

    @Property(str, notify=systemActivityChanged)
    def systemActivity(self) -> str:
        return self._system_activity

    def _set_system_activity(self, text: str):
        """Set what the system is currently doing (shown in footer)."""
        text = (text or "").strip()
        if self._system_activity != text:
            self._system_activity = text
            self.systemActivityChanged.emit()

    # ── Phase 5: Tab-Aware Timer Management ──

    def _stop_all_tab_timers(self):
        """Stop all tab-specific background pollers."""
        for t in (self._activity_timer, self._undo_timer, self._goals_timer,
                  self._workspace_timer, self._suggestion_timer,
                  self._context_snap_timer):
            t.stop()

    def _activate_tab_timers(self, tab_idx: int):
        """Start only the timers relevant to the active tab."""
        self._stop_all_tab_timers()
        if tab_idx == 0:  # Spotlight
            self._activity_timer.start()
            self._undo_timer.start()
        elif tab_idx == 1:  # Goals
            self._goals_timer.start()
        elif tab_idx == 2:  # Memory
            pass  # Memory is on-demand only
        elif tab_idx == 3:  # Context
            self._context_snap_timer.start()
        elif tab_idx == 4:  # Workspace
            self._workspace_timer.start()
        elif tab_idx == 5:  # Suggestions
            self._suggestion_timer.start()
        elif tab_idx == 6:  # Assistant
            pass
        elif tab_idx == 7:  # Model Hub
            self.refreshModelHub()

    # ── Phase 5: UI Event Logging ──

    def _log_ui_event(self, event: str, meta: dict = None):
        """Log a ui.* namespaced event to the daemon for observability."""
        try:
            self._call("events_log", {
                "source": "ui",
                "event": event,
                "metadata": meta or {},
            }, timeout=2.0)
        except Exception:
            pass  # Never crash the UI for logging

    def _sanitize_command_input(self, text: str) -> str:
        """Normalize user command text for safe intent parsing."""
        raw = str(text or "")
        cleaned = raw.replace("\x00", "")
        cleaned = "".join(ch for ch in cleaned if ch.isprintable() or ch in ("\n", "\t"))
        cleaned = cleaned.strip()
        if len(cleaned) > 500:
            cleaned = cleaned[:500]
        return cleaned

    # ── Phase 5: Graceful Degradation ──

    def _update_service_health(self, service: str, healthy: bool):
        """Track service health and trigger recovery on reconnection."""
        was_healthy = self._service_health.get(service, False)
        self._service_health[service] = healthy
        # Detect reconnection
        if service == "daemon" and healthy and not was_healthy and self._was_disconnected:
            self._was_disconnected = False
            self.notificationTriggered.emit("✅ Daemon reconnected")
            # Auto-refresh active tab data
            self._activate_tab_timers(self._active_tab)
            # Phase 13: Mark presence as recovered
            if self._presence_engine:
                self._presence_engine.on_backend_connected()
        elif service == "daemon" and not healthy:
            self._was_disconnected = True
            # Phase 13: Mark presence as degraded
            if self._presence_engine:
                self._presence_engine.on_backend_disconnected()

    @Slot()
    def refreshProactiveBulletin(self) -> None:
        """
        Background worker that pulls recent activity, 
        summarizes it, and updates the bulletin.
        """
        def fn():
            try:
                # 1. Fetch recent events (last 30)
                res = self._call("events_tail", {"n": 30}, timeout=5.0)
                if not isinstance(res, dict) or not res.get("ok"):
                    return "System awareness offline (DAEMON_RES_ERR)."
                
                # Handle the "rows" wrapper from the daemon
                data = res.get("data") or {}
                events = data.get("rows") if isinstance(data, dict) else None
                
                if not isinstance(events, list) or not events:
                    return "System idle. No recent activity detected."

                # 2. Format a compact context for the LLM
                lines = []
                for ev in events:
                    if not isinstance(ev, dict):
                        # Some logs might be raw strings; skip or convert
                        lines.append(str(ev)[:120])
                        continue
                    e_type = ev.get("event", "unknown")
                    # Handle metadata which might be string or dict
                    meta = ev.get("metadata") or ""
                    if isinstance(meta, dict):
                        # Flatten common fields like 'cmd' or 'path' for the LLM
                        meta_str = meta.get("cmd") or meta.get("path") or json.dumps(meta)
                    else:
                        meta_str = str(meta)
                    lines.append(f"[{e_type}] {meta_str[:120]}")
                
                ctx = "\n".join(lines)
                
                # 3. Prompt the LLM for a Situational Insight
                model = self._current_model or os.environ.get("ANION_LLM_MODEL", "llama3.2:3b")
                # Ensure model is a string
                model = str(model)
                
                prompt = (
                    "You are ANION OS Proactive Intelligence.\n"
                    "CONTEXT (Recent System Activity):\n"
                    f"{ctx}\n\n"
                    "TASK:\n"
                    "Write a single, proactive 'Bulletin' sentence about what the user is doing.\n"
                    "RULES:\n"
                    "- Be concise (one sentence, max 20 words).\n"
                    "- Use 'Anion' as the subject.\n"
                    "- Output ONLY the sentence."
                )
                
                insight = self._ollama_chat(prompt, model)
                if not isinstance(insight, str):
                    insight = str(insight)
                return (insight or "System state normal.").strip()
            except Exception as e:
                return f"Intelligence error: {str(e)}"

        def done(insight: str):
            old = self._situation_bulletin
            self._set_situation_bulletin(insight)
            
            # Phase 12: Trigger Notification if the insight is "interesting"
            # (Crude heuristic: if it mentions ERROR, BLOCKED, or is significantly different)
            interesting = any(word in insight.upper() for word in ["ERROR", "BLOCKED", "FAIL", "ALERT", "SUCCESS"])
            if interesting:
                self.notificationTriggered.emit(insight)

        def err(msg: str):
            self._set_situation_bulletin(f"Proactive Error: {msg}")

        self._start_worker(fn, done, err)


    # ---------- properties ----------
    def _dedupe_repeat_blocks(self, text: str) -> str:
        t = (text or "").strip()
        if not t:
            return t
        mid = len(t) // 2
        if len(t) > 200 and t[:mid].strip() == t[mid:].strip():
            return t[:mid].strip()
        return t
    def _extract_symbol(self, q: str) -> str:
        import re
        q = (q or "").strip()
        # main(), def main, function main, class Foo, Foo()
        m = re.search(r"\b(main)\s*\(\s*\)", q, flags=re.I)
        if m: return "main"
        m = re.search(r"\bdef\s+([A-Za-z_][A-Za-z0-9_]*)\b", q)
        if m: return m.group(1)
        m = re.search(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\b", q)
        if m: return m.group(1)
        m = re.search(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", q)
        # weak fallback: only if query contains "function" or "class"
        if m and re.search(r"\b(function|method|class)\b", q, flags=re.I):
            return m.group(1)
        return ""
    def _extract_symbol_from_question(self, q: str) -> str:
        """
        Extract a likely python symbol the user is asking about.
        Supports: `foo`, foo(), "foo", function foo, class Foo, _private_name.
        """
        import re
        q = (q or "").strip()

        # backticks: `symbol`
        m = re.search(r"`([A-Za-z_][A-Za-z0-9_]*)`", q)
        if m:
            return m.group(1)

        # quotes: "symbol" / 'symbol'
        m = re.search(r"['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", q)
        if m:
            return m.group(1)

        # symbol(...)
        m = re.search(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", q)
        if m:
            return m.group(1)

        # "function foo" / "method foo" / "class Foo"
        m = re.search(r"\b(function|method|class)\s+([A-Za-z_][A-Za-z0-9_]*)\b", q, flags=re.I)
        if m:
            return m.group(2)

        # private-ish: _maybe_handle_remove_intent
        m = re.search(r"\b(_[A-Za-z_][A-Za-z0-9_]*)\b", q)
        if m:
            return m.group(1)

        return ""
    def _find_def_line(self, path: str, name: str, max_scan: int = 4500, chunk: int = 450) -> int:
        import re
        pat = re.compile(rf"^\s*def\s+{re.escape(name)}\s*\(", re.M)
        start = 1
        while start <= max_scan:
            r = self._call("files_open_snippet", {"path": path, "start_line": start, "n_lines": chunk}, timeout=6.0)
            if not r.get("ok"):
                return -1
            d = r.get("data") or {}
            txt = d.get("text") or ""
            if not txt:
                return -1
            m = pat.search(txt)
            if m:
                # compute absolute line number
                rel = txt[:m.start()].count("\n")
                return start + rel
            start += chunk
        return -1
    def _refresh_suggestions_from_text(self, seed: str):
        s = (seed or "").strip()
        items = []
        if self._selected_path:
            items += [
                "Explain selected file (Ask AI)",
                "List imports of selected file",
                "Go to definition: main",
                "Where used: handle_request",
            ]
        if s:
            items += [
                f"Go to definition: {s}",
                f"Where used: {s}",
                f"Search files for: {s}",
            ]
        items += ["Toggle Timeline", "Refresh Models", "Clear Pins"]
        self._set_suggestions(items)
    def _fetch_anchor(self, path: str, center_line: int, before: int = 120, n_lines: int = 260) -> str:
        start = max(1, int(center_line) - int(before))
        r = self._call("files_open_snippet", {"path": path, "start_line": start, "n_lines": n_lines}, timeout=6.0)
        if not r.get("ok"):
            return ""
        d = r.get("data") or {}
        return f"{d.get('path', path)} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n{d.get('text','')}"

    def _find_symbol_block_in_file(self, path: str, symbol: str,
                                   *, max_scan_lines: int = 5000,
                                   chunk_lines: int = 420,
                                   context_before: int = 40,
                                   context_after: int = 260) -> dict:
        """
        Deterministically find a python def/class block for `symbol` by scanning the file in chunks.
        Returns dict with:
          { "found": bool, "path": str, "start_line": int, "end_line": int, "text": str, "kind": "def"/"class"/"" }
        """
        import re
        path = (path or "").strip()
        symbol = (symbol or "").strip()
        if not path or not symbol:
            return {"found": False, "path": path, "start_line": 0, "end_line": 0, "text": "", "kind": ""}

        # Regex: def symbol(... or class Symbol(...
        pat = re.compile(rf"^\s*(def|class)\s+{re.escape(symbol)}\b")

        # Scan chunks starting at 1, 1+chunk, ...
        start = 1
        while start <= max_scan_lines:
            r = self._call("files_open_snippet",
                           {"path": path, "start_line": start, "n_lines": chunk_lines},
                           timeout=6.0)
            if not r.get("ok"):
                break

            d = r.get("data") or {}
            txt = d.get("text") or ""
            if not txt:
                break

            lines = txt.splitlines()
            hit_rel = -1
            hit_kind = ""
            for i, ln in enumerate(lines):
                m = pat.match(ln)
                if m:
                    hit_rel = i  # 0-based within chunk
                    hit_kind = m.group(1)
                    break

            if hit_rel != -1:
                abs_line = int(d.get("start_line", start)) + hit_rel

                # Open a nicer bounded context around the def/class line
                open_start = max(1, abs_line - context_before)
                open_n = context_before + context_after

                r2 = self._call("files_open_snippet",
                                {"path": path, "start_line": open_start, "n_lines": open_n},
                                timeout=7.0)
                if not r2.get("ok"):
                    return {"found": True, "path": path, "start_line": abs_line, "end_line": abs_line,
                            "text": f"{path} (found {hit_kind} {symbol} at line {abs_line}, but snippet open failed)",
                            "kind": hit_kind}

                d2 = r2.get("data") or {}
                return {
                    "found": True,
                    "path": d2.get("path") or path,
                    "start_line": int(d2.get("start_line", open_start)),
                    "end_line": int(d2.get("end_line", open_start + open_n - 1)),
                    "text": d2.get("text") or "",
                    "kind": hit_kind
                }

            # next chunk
            start += chunk_lines

        return {"found": False, "path": path, "start_line": 0, "end_line": 0, "text": "", "kind": ""}
    def _expand_symbol_from_pins(self, user_q: str) -> dict:
        """
        Try to expand a symbol definition from pinned files.
        Returns the same dict as _find_symbol_block_in_file.
        """
        symbol = self._extract_symbol_from_question(user_q)
        if not symbol:
            return {"found": False, "path": "", "start_line": 0, "end_line": 0, "text": "", "kind": ""}

        items = []
        try:
            if hasattr(self, "_pinned_model"):
                items = self._pinned_model.items()
            elif hasattr(self, "pinnedModel") and hasattr(self.pinnedModel, "items"):
                items = self.pinnedModel.items()
        except Exception:
            items = []

        for it in (items or [])[:5]:
            p = (it.get("path") or "").strip()
            if not p:
                continue
            block = self._find_symbol_block_in_file(p, symbol)
            if block.get("found"):
                # attach symbol for convenience
                block["symbol"] = symbol
                return block

        return {"found": False, "path": "", "start_line": 0, "end_line": 0, "text": "", "kind": "", "symbol": symbol}
    def _find_def_line_in_file(self, path: str, name: str, max_scan: int = 20000, chunk: int = 400) -> int:
        import re
        start = 1
        pat = re.compile(rf"^\s*(def|class)\s+{re.escape(name)}\b", re.M)
        while start <= max_scan:
            r = self._call("files_open_snippet", {"path": path, "start_line": start, "n_lines": chunk}, timeout=6.0)
            if not r.get("ok"):
                return -1
            txt = (r.get("data") or {}).get("text") or ""
            if not txt:
                return -1
            m = pat.search(txt)
            if m:
                # compute absolute line: count newlines before match plus start
                rel_line = txt[:m.start()].count("\n")
                return start + rel_line
            start += chunk
        return -1

    def _find_def_line_in_text(self, text: str, symbol: str) -> int:
        if not text or not symbol:
            return -1
        import re
        lines = text.splitlines()
        pat = re.compile(rf"^\s*(def|class)\s+{re.escape(symbol)}\b")
        for i, ln in enumerate(lines, start=1):
            if pat.search(ln):
                return i
        return -1
    def _get_pinned_context_smart(self, user_q: str) -> str:
        items = self._pinned_model.items() if hasattr(self, "_pinned_model") else []
        if not items:
            return ""
        blocks = []
        for it in items[:5]:
            p = (it.get("path") or "").strip()
            if not p:
                continue
            blocks.append(self._smart_file_context(p, user_q))
        return "\n\n---\n\n".join([b for b in blocks if b]).strip()

    def _smart_file_context(self, path: str, user_q: str) -> str:
        path = (path or "").strip()
        if not path:
            return ""

        # binaries: metadata only
        ext = (os.path.splitext(path)[1] or "").lower()
        if ext in BINARY_EXTS:
            try:
                st = os.stat(path)
                mtype = mimetypes.guess_type(path)[0] or "application/octet-stream"
                return (
                    f"{path} (binary)\n"
                    f"Type: {mtype}\n"
                    f"Size: {_human_size(int(st.st_size))}\n"
                )
            except Exception:
                return f"{path} (binary)\n"

        # 1) top snippet (docstring/imports/overview)
        top = self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": 260}, timeout=5.0)
        if not top.get("ok"):
            return f"{path}\n(snippet failed)\n"
        dtop = top.get("data") or {}
        top_text = dtop.get("text") or ""

        # 2) outline (lightweight)
        outline = []
        for ln in top_text.splitlines():
            s = ln.strip()
            if s.startswith("def ") or s.startswith("class "):
                outline.append(s.split(":")[0].strip())
        outline_txt = "\n".join(outline[:40])

        # 3) symbol-targeted snippet if needed
        symbol = self._extract_symbol(user_q)
        extra_block = ""
        if symbol:
            # try locate symbol within top snippet first
            rel = self._find_def_line_in_text(top_text, symbol)
            if rel != -1:
                # convert to absolute line
                abs_line = int(dtop.get("start_line", 1)) + rel - 1
            else:
                # fallback: keyword search for symbol in file index, then open around first hit
                # (cheap: search in file database)
                sr = self._call("files_search", {"query": f"{symbol}", "k": 8, "mode": "keyword"}, timeout=4.0)
                abs_line = -1
                if sr.get("ok"):
                    rows = (sr.get("data") or {}).get("rows") or []
                    for r in rows:
                        if (r.get("path") or "") == path:
                            # we don't get line numbers from search, so just open later chunk
                            abs_line = 300
                            break

            if abs_line != -1:
                start = max(1, abs_line - 80)
                ex = self._call("files_open_snippet", {"path": path, "start_line": start, "n_lines": 260}, timeout=5.0)
                if ex.get("ok"):
                    dex = ex.get("data") or {}
                    extra_block = (
                        f"\n\n[Targeted snippet for '{symbol}']\n"
                        f"{dex.get('path','')} (lines {dex.get('start_line','?')}-{dex.get('end_line','?')})\n"
                        f"{dex.get('text','')}"
                    )

        return (
            f"{dtop.get('path', path)} (lines {dtop.get('start_line','?')}-{dtop.get('end_line','?')})\n"
            f"{top_text}\n"
            f"\n[Outline]\n{outline_txt if outline_txt else '(no defs/classes found in top snippet)'}"
            f"{extra_block}"
        ).strip()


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
            You are ANION OS, an Intelligent Operating System layer. You write grounded, technical descriptions.

            STRICT RULES:
            - Use ONLY the facts in VERIFIED FILESYSTEM FACTS. 
            - Do NOT guess. Do NOT claim this is an "Anki plugin", "medical software", or anything else not in the facts.
            - If a detail is not in the facts, say "NOT SHOWN IN EVIDENCE".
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
    def _extract_symbol(self, q: str) -> str:
        import re
        q = (q or "").strip()
        m = re.search(r"\b_?[A-Za-z_][A-Za-z0-9_]*\b", q)
        return m.group(0) if m else ""
    def _find_symbol_in_pinned(self, symbol: str) -> str:
        if not symbol:
            return ""

        items = self._pinned_model.items()
        for it in items:
            path = it.get("path")
            if not path:
                continue

            # search for symbol in file
            sr = self._call(
                "files_search",
                {"query": symbol, "k": 5, "mode": "keyword"},
                timeout=4.0,
            )
            if not sr.get("ok"):
                continue

            rows = (sr.get("data") or {}).get("rows") or []
            for r in rows:
                if r.get("path") != path:
                    continue

                # open around match
                osn = self._call(
                    "files_open_snippet",
                    {"path": path, "start_line": 1, "n_lines": 500},
                    timeout=5.0,
                )
                if osn.get("ok"):
                    d = osn.get("data") or {}
                    text = d.get("text") or ""
                    if symbol in text:
                        return (
                            f"{d.get('path')} (lines {d.get('start_line')}-{d.get('end_line')})\n"
                            + text
                        )
        return ""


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
        with urllib.request.urlopen(req, timeout=800) as r:
            r.read()

    def _ollama_generate_text(self, prompt: str, model: str, num_predict: int = 500) -> str:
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
            with urllib.request.urlopen(req, timeout=800.0) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected response type {type(data).__name__}"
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
            with urllib.request.urlopen(req, timeout=800) as r:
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
            with urllib.request.urlopen(req, timeout=800.0) as r:
                data = json.loads(r.read().decode("utf-8"))
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected data type {type(data).__name__}"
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
    def _get_pinned_context(self, max_lines_per_file: int = 200) -> str:
        items = self.pinnedModel.items()
        if not items:
            return ""

        blocks = []
        for it in items[: self._max_pins]:
            path = (it.get("path") or "").strip()
            if not path:
                continue

            ext = (os.path.splitext(path)[1] or "").lower()
            if ext in BINARY_EXTS:
                try:
                    st = os.stat(path)
                    mtype = mimetypes.guess_type(path)[0] or "application/octet-stream"
                    blocks.append(
                        f"{path} (binary)\n"
                        f"Type: {mtype}\n"
                        f"Size: {_human_size(int(st.st_size))}\n"
                    )
                except Exception:
                    blocks.append(f"{path} (binary)\n")
                continue

            r = self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": max_lines_per_file}, timeout=4.5)
            if not r.get("ok"):
                blocks.append(f"{path}\n(snippet failed)\n")
                continue
            d = r.get("data") or {}
            blocks.append(
                f"{d.get('path','')} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n"
                f"{d.get('text','')}"
            )

        return "\n\n---\n\n".join(blocks).strip()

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
            # Proactive agent doesn't want to hang the thread pool for 13 minutes.
            # 45s is plenty for a single sentence summary.
            with urllib.request.urlopen(req, timeout=800.0) as r:
                resp_bytes = r.read()
                data = json.loads(resp_bytes.decode("utf-8", errors="replace"))
            
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected response type {type(data).__name__}"
            
            return (data.get("response") or "").strip()

        except urllib.error.HTTPError as e:
            # ✅ Specific HTTP error details (e.g. model not found)
            try:
                detail = e.read().decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            return f"__ERR_AI__: HTTP {e.code}: {detail or str(e)}"
        except urllib.error.URLError as e:
            return f"__ERR_AI__: local LLM unreachable ({str(e)})"
        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {str(e)}"

    # ----- backend.py (inside AnionBackend) -----
    def _wants_file_overview(self, q: str) -> bool:
        ql = (q or "").strip().lower()
        triggers = [
            "what does this file do",
            "what does the file do",
            "what does this module do",
            "explain this file",
            "file overview",
            "summarize this file",
            "responsibility of this file",
            "what is this file responsible for",
            "what does aniond.py do",
        ]
        return any(t in ql for t in triggers)

    def _fetch_file_header(self, path: str, n_lines: int = 260) -> dict:
        r = self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": n_lines}, timeout=6.0)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error") or "files_open_snippet failed"}
        return {"ok": True, "data": r.get("data") or {}}

    def _build_file_outline(self, path: str, max_scan_lines: int = 2200, chunk_lines: int = 420) -> dict:
        import re
        classes = []
        funcs = []
        seen_c = set()
        seen_f = set()

        start = 1
        while start <= max_scan_lines:
            r = self._call("files_open_snippet", {"path": path, "start_line": start, "n_lines": chunk_lines}, timeout=6.0)
            if not r.get("ok"):
                break
            d = r.get("data") or {}
            txt = d.get("text") or ""
            if not txt:
                break

            for ln in txt.splitlines():
                m = re.match(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)\b", ln)
                if m:
                    name = m.group(1)
                    if name not in seen_c:
                        seen_c.add(name)
                        classes.append(name)
                        continue

                m = re.match(r"^\s*def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", ln)
                if m:
                    name = m.group(1)
                    if name not in seen_f:
                        seen_f.add(name)
                        funcs.append(name)

            # stop early if we have enough
            if len(classes) >= 14 and len(funcs) >= 18:
                break

            start += chunk_lines

        return {"classes": classes[:14], "functions": funcs[:18], "scanned": min(max_scan_lines, start + chunk_lines)}

    def _infer_file_signals(self, header_text: str) -> list[str]:
        t = (header_text or "").lower()
        signals = []
        checks = [
            ("daemon", ["daemon", "service", "systemctl"]),
            ("ipc/socket", ["socket", "unix", "sock_path"]),
            ("rpc/ops", ["op", "dispatch", "handler", "rpc"]),
            ("policy/safety", ["policy", "deny", "allow", "risk"]),
            ("context/ct", ["context", "events", "summaries", "sqlite"]),
            ("filesystem/fs", ["files_search", "files_open_snippet", "index_roots"]),
            ("ui integration", ["qml", "pyside", "qt", "tkinter"]),
            ("ollama/llm", ["ollama", "11434", "llm", "model"]),
        ]
        for label, words in checks:
            if any(w in t for w in words):
                signals.append(label)
        return signals[:8]

    def _render_file_summary(self, path: str, meta: dict, outline: dict, signals: list[str], header_block: str) -> str:
        import os, mimetypes
        try:
            st = os.stat(path)
            size = st.st_size
        except Exception:
            size = None
        is_large = size is not None and size > 20_000  # ~20KB threshold
        mtype = mimetypes.guess_type(path)[0] or "unknown"
        lines = []
        lines.append(f"File summary for: {path}")
        lines.append("")
        lines.append(f"Type: {mtype}")
        if size is not None:
            lines.append(f"Size: {size} bytes")
        if signals:
            lines.append(f"Signals: {', '.join(signals)}")
        lines.append("")

        cls = outline.get("classes") or []
        fn = outline.get("functions") or []
        lines.append("Outline:")
        lines.append(f"  Classes ({len(cls)}): " + (", ".join(cls) if cls else "(none found)"))
        lines.append(f"  Functions ({len(fn)}): " + (", ".join(fn) if fn else "(none found)"))
        lines.append("")
        lines.append("Header (bounded snippet):")
        lines.append(header_block if header_block else "(no header snippet)")
        return "\n".join(lines)


    def _search_symbol_locations(self, symbol: str, k: int = 12) -> list[dict]:
        """
        Deterministic search for files likely defining the symbol.
        Uses files_search keyword first (fast).
        Returns list of hit dicts (path, score, lane, text maybe empty).
        """
        symbol = (symbol or "").strip()
        if not symbol:
            return []

        # 1) try keyword looking for "def symbol" and name occurrences
        qlist = [f"def {symbol}", f"class {symbol}", symbol]
        seen = {}
        out = []

        for q in qlist:
            try:
                resp = self._call("files_search", {"query": q, "k": k, "mode": "keyword"}, timeout=4.0)
            except Exception:
                continue
            if not resp.get("ok"):
                continue
            rows = (resp.get("data") or {}).get("rows") or (resp.get("data") or {}).get("results") or []
            for r in rows:
                p = (r.get("path") or "").strip()
                if not p or p in seen:
                    continue
                seen[p] = True
                out.append(r)
                if len(out) >= k:
                    return out
        return out


    def _present_symbol_search_results(self, symbol: str, hits: list[dict]) -> None:
        """
        Populate UI with search results for a symbol and a short deterministic preview message
        suggesting the user pin/open one of them. This is used when symbol not found in pinned files.
        """
        # populate results list (so user can click a file)
        self._results_model.set_items(hits or []) # Changed from self.resultsModel
        self._set_status(f"Search hits: {len(hits)}")

        if hits:
            # build deterministic preview text giving first few candidates
            lines = [f"Symbol '{symbol}' not found in pinned files. Possible locations (click to preview / pin):"]
            for i, h in enumerate(hits[:8]):
                p = h.get("path") or "<unknown>"
                lane = h.get("lane") or ""
                score = float(h.get("score") or 0.0)
                lines.append(f"{i+1}. {p}  [{lane}]  score={score:.2f}")
            lines.append("\nTip: Select a result and press 'Pin Selected' or click Open to view snippet.")
            self._set_preview("\n".join(lines))
            # auto-select first result for convenience (but don't open snippet yet)
            first_path = (hits[0].get("path") or "").strip()
            if first_path:
                self._set_selected_path(first_path)
        else:
            # deterministic fallback message
            self._set_preview(
                f"Symbol '{symbol}' was not found in pinned files or by a quick search.\n\n"
                "Try:\n"
                "- Expand search roots (Settings)\n"
                "- Pin the file you believe defines this symbol\n"
                "- Ask: 'where is <symbol> defined?' to run a broader search"
            )
            self._set_selected_path("")
            self._set_status("Ready")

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

    @Property(str, notify=activeWindowContextChanged)
    def activeWindowContext(self) -> str:
        return self._active_window_context

    def _set_active_window_context(self, ctx: str):
        if self._active_window_context != ctx:
            self._active_window_context = ctx
            self.activeWindowContextChanged.emit()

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
    @Property(QObject, notify=pinnedModelChanged)
    def pinnedModel(self):
        return self._pinned_model

    @Property(QObject, notify=goalsModelChanged)
    def goalsModel(self):
        return self._goals_model

    @Property(QObject, notify=memoryModelChanged)
    def memoryModel(self):
        return self._memory_model

    @Property(QObject, notify=planModelChanged)
    def planModel(self):
        return self._plan_model

    @Property(int, notify=activeTabChanged)
    def activeTab(self):
        return self._active_tab
    @Property(str, notify=previewModeChanged)
    def previewMode(self):
        return self._preview_mode

    @Property("QVariantMap", notify=perfChanged)
    def perf(self):
        return self._perf

    @Property("QVariantMap", notify=contextInfoChanged)
    def contextInfo(self):
        # pinnedModel should exist; count via rowCount() if QAbstractListModel
        try:
            pinned = int(self.pinnedModel.rowCount())
        except Exception:
            pinned = 0
        self._ctx = {
            "pinned": pinned,
            "model": (self._current_model or ""),
            "mode": self._preview_mode
        }
        return self._ctx

    @Property("QVariantList", notify=suggestionsChanged)
    def suggestions(self):
        return self._suggestions


    # ---------- daemon calls ----------
    def _set_mode(self, m: str):
        m = (m or "READY").strip()
        if m != self._preview_mode:
            self._preview_mode = m
            self.previewModeChanged.emit()
            self.contextInfoChanged.emit()

    def _set_perf(self, lastOp: str, t0: float, ctx_text: str = ""):
        ms = int((time.time() - t0) * 1000)
        ctx_lines = ctx_text.count("\n") + (1 if ctx_text else 0)
        ctx_chars = len(ctx_text or "")
        self._perf = {"lastOp": lastOp, "ms": ms, "ctxLines": ctx_lines, "ctxChars": ctx_chars}
        self.perfChanged.emit()

    def _set_suggestions(self, items: list[str]):
        items = [x.strip() for x in (items or []) if x and x.strip()]
        self._suggestions = items[:8]
        self.suggestionsChanged.emit()
    def _call(self, op: str, payload: Dict[str, Any], timeout: float = 800.0) -> Dict[str, Any]:
        if op != "ping":
            timeout = max(timeout, 15.0)
        return daemon_call(op, payload, sock_path=self.sock_path, timeout=timeout)

    def _ping_and_start(self) -> None:
        # Only show connecting message if we are actively disconnected
        if not self._service_health.get("daemon", False):
            self._set_system_activity("Connecting to daemon…")
            
        def fn():
            return self._call("ping", {}, timeout=1.2)

        def done(resp: Dict[str, Any]):
            if resp.get("ok"):
                self._set_status("Daemon: connected")
                # Phase 5: If we just reconnected, start timers
                if not self._service_health.get("daemon", False):
                    self._activate_tab_timers(self._active_tab)
                    self._update_service_health("daemon", True)
                    self._set_system_activity("")
            else:
                self._set_status("Daemon: not reachable")
                self._update_service_health("daemon", False)
                self._set_system_activity("")

        def err(_msg: str):
            self._set_status("Daemon: not reachable")
            self._update_service_health("daemon", False)
            self._set_system_activity("")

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
    @Slot()
    def pinSelected(self):
        p = (self._selected_path or "").strip()
        if not p:
            self.errorToast.emit("No file selected to pin")
            return
        if self._pinned_model.rowCount() >= self._max_pins:
            self.errorToast.emit(f"Pin limit: {self._max_pins}")
            return
        self._pinned_model.add(p)
        self.errorToast.emit(f"Pinned: {os.path.basename(p) or p}")

    @Slot(int)
    def unpinAt(self, idx: int):
        self._pinned_model.removeAt(idx)

    @Slot()
    def clearPins(self):
        self._pinned_model.clear()

    @Slot(str)
    def askAI(self, question: str):
        q = (question or "").strip()
        if not q:
            self.errorToast.emit("Ask AI: empty question")
            return

        self._set_mode("AI")
        self._set_status("AI…")
        t0 = time.time()

        def fn():
            # build grounded context: pinned + selected file snippet
            pinned = self._get_pinned_context_smart(q)  # you already have this concept
            selected = (self._selected_path or "").strip()

            selected_snip = ""
            if selected:
                osn = self._call("files_open_snippet", {"path": selected, "start_line": 1, "n_lines": 220}, timeout=6.0)
                if osn.get("ok"):
                    d = osn.get("data") or {}
                    selected_snip = f"{d.get('path','')} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n{d.get('text','')}"

            ctx = (
                "=== SELECTED FILE (if any) ===\n" + (selected_snip or "(none)") + "\n\n"
                "=== PINNED CONTEXT ===\n" + (pinned or "(none)") + "\n"
            )

            model = (self._current_model or "").strip() or os.environ.get("ANION_LLM_MODEL", "")
            prompt = (
                "You are ANION.\n"
                "Answer using ONLY the CONTEXT below.\n"
                "Rules:\n"
                "- No outside knowledge.\n"
                "- If answer is missing, reply: NOT IN CONTEXT. Need: <file> <symbol> or <line range>.\n\n"
                f"{ctx}\n"
                "=== QUESTION ===\n"
                f"{q}\n"
            )
            out = self._ollama_chat(prompt, model)
            return {"out": (out or "").strip(), "ctx": ctx}

        def done(res):
            out = (res or {}).get("out") or "(no response)"
            ctx = (res or {}).get("ctx") or ""
            self._set_perf("askAI", t0, ctx)
            self._set_preview(out)
            self._set_status("Ready")
            self._set_mode("AI")
            self._refresh_suggestions_from_text(q)

        def err(msg):
            self._set_preview(f"AI error: {msg}")
            self._set_status("Ready")
            self._set_mode("ERROR")

        self._start_worker(fn, done, err)
    @Slot(bool)
    def setTimelineEnabled(self, on: bool):
        self._timeline_enabled = bool(on)
        if self._timeline_enabled:
            self._activity_timer.setInterval(800)
            self.refreshActivity()
        else:
            self._activity_timer.setInterval(1200)
            self.refreshActivity()
    @Slot(str)
    def goToDefinition(self, symbol: str):
        sym = (symbol or "").strip()
        if not sym:
            self.errorToast.emit("No symbol")
            return
        self._set_status("Go to definition…")
        self._set_mode("SYMBOL")
        t0 = time.time()

        def fn():
            # fast keyword search across code
            pat = f"def {sym}"  # also support class
            r = self._call("files_search", {"query": pat, "k": 30, "mode": "keyword"}, timeout=6.0)
            if not r.get("ok"):
                return {"rows": []}
            rows = (r.get("data") or {}).get("rows") or (r.get("data") or {}).get("results") or []
            return {"rows": rows}

        def done(res):
            rows = (res or {}).get("rows") or []
            self._results_model.set_items(rows) # Changed from self.resultsModel
            self._set_perf("goToDefinition", t0, "\n".join([x.get("path","") for x in rows[:10]]))
            self._set_status(f"Results: {len(rows)}")
            if rows:
                self._set_selected_path((rows[0].get("path") or "").strip())
                self.openResultAt(0)
            else:
                self._set_preview(f"No definition found for: {sym}")
                self._set_mode("ERROR")
            self._refresh_suggestions_from_text(sym)

        def err(msg):
            self._set_preview(f"GoToDefinition error: {msg}")
            self._set_mode("ERROR")
            self._set_status("Ready")

        self._start_worker(fn, done, err)


    @Slot(str)
    def whereUsed(self, symbol: str):
        sym = (symbol or "").strip()
        if not sym:
            self.errorToast.emit("No symbol")
            return
        self._set_status("Where used…")
        self._set_mode("SYMBOL")
        t0 = time.time()

        def fn():
            # broad keyword use
            r = self._call("files_search", {"query": sym, "k": 60, "mode": "keyword"}, timeout=7.0)
            if not r.get("ok"):
                return {"rows": []}
            rows = (r.get("data") or {}).get("rows") or (r.get("data") or {}).get("results") or []
            return {"rows": rows}

        def done(res):
            rows = (res or {}).get("rows") or []
            self._results_model.set_items(rows) # Changed from self.resultsModel
            self._set_perf("whereUsed", t0, "\n".join([x.get("path","") for x in rows[:10]]))
            self._set_status(f"Results: {len(rows)}")
            if rows:
                self._set_selected_path((rows[0].get("path") or "").strip())
                self.openResultAt(0)
            else:
                self._set_preview(f"No references found for: {sym}")
                self._set_mode("ERROR")
            self._refresh_suggestions_from_text(sym)

        def err(msg):
            self._set_preview(f"WhereUsed error: {msg}")
            self._set_mode("ERROR")
            self._set_status("Ready")

        self._start_worker(fn, done, err)
    @Slot(str)
    def searchFiles(self, query: str) -> None:
        q = (query or "").strip()
        if not q:
            self._results_model.clear() # Changed from self.resultsModel
            self._set_preview("")
            self._set_selected_path("")
            self._set_status("Ready")
            return

        self._set_status("Searching files…")

        def fn():
            return self._call("files_search", {"query": q, "k": 30, "mode": "keyword"}, timeout=15.0)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "files_search failed")
                self._set_status("Search failed")
                self._results_model.clear() # Changed from self.resultsModel
                self._set_preview("")
                self._set_selected_path("")
                return

            data = resp.get("data") or {}
            hits = data.get("results") or data.get("rows") or []
            self._results_model.set_items(hits) # Changed from self.resultsModel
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
            with urllib.request.urlopen(req, timeout=15.0) as r:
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
    def openPinnedAt(self, index: int) -> None:
        items = self.pinnedModel.items()
        if index < 0 or index >= len(items):
            return
        path = (items[index].get("path") or "").strip()
        if not path:
            return

        # show snippet in Preview panel (read-only)
        self._set_selected_path(path)
        self._set_status("Opening snippet…")

        def fn():
            return self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": 220}, timeout=4.0)

        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "open snippet failed")
                self._set_status("Ready")
                return
            d = resp.get("data") or {}
            header = f"{d.get('path','')}  (lines {d.get('start_line','?')}-{d.get('end_line','?')})"
            txt = d.get("text") or ""
            self._set_preview(header + "\n\n" + txt)
            self._set_status("Ready")

        def err(msg):
            self.errorToast.emit(msg)
            self._set_status("Ready")

        self._start_worker(fn, done, err)

    @Slot(int)
    def openResultAt(self, index: int) -> None:
        if index < 0 or index >= self._results_model.rowCount(): # Changed from self.resultsModel
            return

        mi = self._results_model.index(index, 0) # Changed from self.resultsModel
        path = self._results_model.data(mi, FileResultsModel.PathRole) or "" # Changed from self.resultsModel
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
            return self._call("files_search", {"query": q, "k": 30, "mode": "hybrid"}, timeout=20.0)

        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(resp.get("error") or "semantic search failed")
                self._set_status("Search failed")
                return
            data = resp.get("data") or {}
            hits = data.get("results") or data.get("rows") or []
            self._results_model.set_items(hits) # Changed from self.resultsModel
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
        import sys
        
        if not t:
            self._set_intent_text("")
            return

        self._set_system_activity("Processing intent…")
        # Phase 13: Presence → thinking on intent processing
        if self._presence_engine:
            self._presence_engine.on_llm_processing()
        # Phase E: Ambient bar → thinking
        self._ambient_is_thinking = True
        self.ambientPresenceChanged.emit()
        # Log safe telemetry (just length, not raw query)
        self._log_ui_event("ui.intent_submitted", {"query_len": len(t)})

        # ----------------------------
        # NEW PHASE 8: Visual Screen Context Interception
        # ----------------------------
        lower_t = t.lower()
        if "my screen" in lower_t or "on screen" in lower_t or "what am i looking at" in lower_t:
            self._set_status("Analyzing screen…")
            self._set_intent_text("Taking a screenshot and consulting the Vision API...\n(This utilizes ollamafreeapi)")
            
            def fn_vision():
                try:
                    import anion_vision
                    return anion_vision.ask_vision_api(t)
                except Exception as e:
                    import traceback
                    return f"Error importing anion_vision:\n{traceback.format_exc()}"
            
            def done_vision(resp_text: str):
                self._set_status("Ready")
                self._set_intent_text(f"VISION ANALYSIS:\n\n{resp_text}")
                # Log the vision analysis to the Context Tree
                self._call("log_event", {
                    "source": "vision",
                    "event": "Screen analysis",
                    "metadata": {"analysis": resp_text}
                }, timeout=5.0)
                
            def err_vision(msg: str):
                self._set_status("Ready")
                self._set_intent_text(f"[VISION ERROR] {msg}")
                self.errorToast.emit(msg)
                
            self._start_worker(fn_vision, done_vision, err_vision)
            return

        # ----------------------------
        # Fast path for "definitions" -> symbol search MVP
        # ----------------------------
        import os
        import re
        from typing import Dict, Any, List, Tuple

        # ----------------------------
        # Import-question detector
        # ----------------------------
        def _extract_import_module(q: str) -> str:
            if not q:
                return ""
            q = q.strip()

            patterns = [
                r"\bwhich\s+file\s+imports?\s+([A-Za-z0-9_\.]+)\b",
                r"\bwhere\s+is\s+([A-Za-z0-9_\.]+)\s+imported\b",
                r"\bfind\s+imports?\s+of\s+([A-Za-z0-9_\.]+)\b",
                r"\bimports?\s+([A-Za-z0-9_\.]+)\b",
            ]
            for pat in patterns:
                m = re.search(pat, q, flags=re.I)
                if m:
                    return (m.group(1) or "").strip()

            # fallback: single token like "watchdog"
            if re.fullmatch(r"[A-Za-z0-9_\.]+", q):
                return q.strip()
            return ""

        def _find_import_lines(snippet_text: str, mod: str) -> List[Tuple[int, str]]:
            """
            Return list of (line_index_1based_in_snippet, line_text) where import appears.
            We scan for:
              - import mod
              - from mod import
            """
            out = []
            if not snippet_text:
                return out
            # simple containment checks; robust enough for MVP
            pat1 = re.compile(rf"^\s*import\s+{re.escape(mod)}(\s|$|,)", re.I)
            pat2 = re.compile(rf"^\s*from\s+{re.escape(mod)}\s+import\s+", re.I)
            for i, ln in enumerate(snippet_text.splitlines(), start=1):
                if pat1.search(ln) or pat2.search(ln):
                    out.append((i, ln.strip()))
            return out

        mod = _extract_import_module(t)

        # ----------------------------
        # NEW: deterministic handler for import queries
        # ----------------------------
        if mod:
            self._set_status(f"Searching imports of {mod}…")

            # Prefer exact import patterns; then fallback to module token
            queries = [
                f"import {mod}",
                f"from {mod} import",
                mod,
            ]

            def fn_import():
                # Step 1: get candidate files
                hits = []
                for qx in queries:
                    r = self._call("files_search", {"query": qx, "k": 60, "mode": "keyword"}, timeout=6.0)
                    if r.get("ok"):
                        rows = (r.get("data") or {}).get("rows") or (r.get("data") or {}).get("results") or []
                        if rows:
                            hits = rows
                            break

                # Step 2: if still nothing, try hybrid
                if not hits:
                    r2 = self._call("files_search", {"query": mod, "k": 60, "mode": "hybrid"}, timeout=8.0)
                    if r2.get("ok"):
                        hits = (r2.get("data") or {}).get("rows") or (r2.get("data") or {}).get("results") or []

                # Step 3: open snippets for top N and locate import lines
                locations = []  # list of dicts: {path, matches:[(abs_line, text)]}
                # Limit to avoid UI freeze; keep safe + fast
                top = hits[:12]

                for row in top:
                    path = (row.get("path") or "").strip()
                    if not path:
                        continue
                    # open first 260 lines (imports are usually near top)
                    osn = self._call(
                        "files_open_snippet",
                        {"path": path, "start_line": 1, "n_lines": 260},
                        timeout=4.5
                    )
                    if not osn.get("ok"):
                        continue
                    d = osn.get("data") or {}
                    txt = d.get("text") or ""
                    start_line = int(d.get("start_line") or 1)

                    matches = _find_import_lines(txt, mod)
                    if matches:
                        abs_matches = [(start_line + (i - 1), line) for (i, line) in matches]
                        locations.append({"path": path, "matches": abs_matches})

                return {"hits": hits, "locations": locations}

            def done_import(res: Dict[str, Any]):
                hits = res.get("hits") or []
                locations = res.get("locations") or []

                # Always populate list if we have candidates
                self._results_model.set_items(hits or []) # Changed from self.resultsModel
                self._set_status(f"Results: {len(hits)}")

                # If we found actual import matches, show a grounded answer in Preview
                if locations:
                    lines = [f"Import locations for: {mod}", ""]
                    for loc in locations[:10]:
                        p = loc.get("path") or ""
                        ms = loc.get("matches") or []
                        for (lnum, ltxt) in ms[:5]:
                            lines.append(f"- {p}:{lnum}  {ltxt}")
                    if len(locations) > 10:
                        lines.append(f"\n(+ {len(locations) - 10} more files)")

                    self._set_preview("\n".join(lines))

                    # Also auto-select/open the first matched file
                    first_path = (locations[0].get("path") or "").strip()
                    if first_path:
                        self._set_selected_path(first_path)
                        # find index in hits list to open preview
                        idx = 0
                        for i, r in enumerate(hits):
                            if (r.get("path") or "").strip() == first_path:
                                idx = i
                                break
                        self.openResultAt(idx)
                    self._set_status("Ready")
                    return

                # No exact import matches found inside snippets
                if hits:
                    # still open top file so user can inspect
                    p0 = (hits[0].get("path") or "").strip()
                    if p0:
                        self._set_selected_path(p0)
                        self.openResultAt(0)
                    self._set_preview(
                        f"No direct import statement for '{mod}' found in the top results.\n"
                        f"I listed the most relevant files; open them to inspect.\n\n"
                        f"Tip: try searching exact text: `import {mod}` or `from {mod} import`."
                    )
                    self._set_status("Ready")
                    return

                # Nothing at all
                self._set_preview(
                    f"No files found mentioning '{mod}'.\n\n"
                    "Try:\n"
                    f"- Ensure the folder is indexed (INDEX_ROOTS)\n"
                    f"- Search again with a smaller token (e.g. '{mod.split('.')[0]}')\n"
                    "- Use semantic search (Ctrl+Enter)"
                )
                self._set_status("Ready")

            def err_import(msg: str):
                self.errorToast.emit(msg)
                self._set_status("Ready")

            self._start_worker(fn_import, done_import, err_import)
            return

        # ----------------------------
        # Existing intent_v1 pipeline (unchanged)
        # ----------------------------
        self._set_status("intent_v1…")

        def fn():
            return self._call("intent_v1", {"text": t, "client": "ui"}, timeout=800.0)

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
                    qx = args[0] if len(args) >= 1 and args[0] else t
                    k = int(args[1]) if len(args) >= 2 and str(args[1]).isdigit() else 30
                    mode = args[2].strip() if len(args) >= 3 else "hybrid"

                    self._set_status("Searching files…")

                    def fn2():
                        return self._call("files_search", {"query": qx, "k": k, "mode": mode}, timeout=6.0)

                    def done2(resp2: Dict[str, Any]):
                        if not resp2.get("ok"):
                            self.errorToast.emit(resp2.get("error") or "files_search failed")
                            self._set_status("Search failed")
                            return

                        data2 = resp2.get("data") or {}
                        summ = data2.get("summary") or {}
                        hits2 = data2.get("results") or data2.get("rows") or []

                        # Populate results list (even if empty)
                        self._results_model.set_items(hits2 or []) # Changed from self.resultsModel

                        # Folder summary path (terminal-like + AI summary)
                        if summ:
                            base = self._render_folder_summary(summ)
                            self._set_preview(base)
                            self._set_selected_path((summ.get("path") or "").strip())
                            self._set_status("Ready")

                            if os.environ.get("ANION_FS_AI_SUMMARY", "1") == "1":
                                self._set_status("AI summary…")
                                # Choose model (prefer UI-selected, fallback to env)
                                model = (self._current_model or "").strip() or os.environ.get("ANION_LLM_MODEL", "")

                                def fn_ai():
                                    model2 = (self._current_model or "").strip() or os.environ.get("ANION_LLM_MODEL", "")
                                    if model2 in getattr(self, "_embed_models", []):
                                        # Embedding-only: raise so err_ai handles it gracefully
                                        raise RuntimeError("Current model is embedding-only. Select an LLM for AI summaries.")

                                    prompt = self._build_grounded_fs_prompt(summ)

                                    # Decide short vs long form based on user's query intent (t from outer scope)
                                    user_q = (t or "").strip().lower()
                                    long_form = any(k in user_q for k in [
                                        "explain", "describe", "break down", "walk me through",
                                        "what does", "how does", "why does", "tell me about"
                                    ])

                                    # Generate text (same generator; we will format differently)
                                    ai_text = self._ollama_generate_text(prompt, model2)
                                    ai_text = self._dedupe_repeat_blocks(ai_text or "")

                                    if long_form:
                                        # Return raw long-form (no bullet filtering)
                                        return ai_text.strip()

                                    # Default: short bullet summary — try to extract bullets
                                    bullets = [ln.strip() for ln in ai_text.splitlines() if ln.strip().startswith("-")]
                                    if not bullets:
                                        raw = [ln.strip() for ln in ai_text.splitlines() if ln.strip()]
                                        raw = raw[:12]
                                        bullets = [f"- {ln.lstrip('-').strip()}" for ln in raw]
                                    return "\n".join(bullets[:12]).strip()

                                def done_ai(ai_text: str):
                                    if not ai_text:
                                        ai_text = "(no AI summary)"

                                    # Inspect user intent again to format nicely
                                    user_q = (t or "").strip().lower()
                                    long_form = any(k in user_q for k in [
                                        "explain", "describe", "break down", "walk me through",
                                        "what does", "how does", "why does", "tell me about"
                                    ])

                                    if isinstance(ai_text, str) and ai_text.startswith("__ERR_AI__"):
                                        merged = "AI Summary: " + ai_text + "\n\n" + base
                                    else:
                                        if long_form:
                                            # Show as a full grounded answer (preserve paragraphs)
                                            merged = "AI Answer (grounded):\n\n" + (ai_text or "").strip() + "\n\n" + base
                                        else:
                                            # Show as bullets (indent for readability)
                                            merged = "AI Summary (grounded):\n" + "\n".join(
                                                [f"  {ln}" for ln in (ai_text or "").splitlines()]
                                            ) + "\n\n" + base
                                    self._set_preview(merged)
                                    self._set_status("Ready")

                                def err_ai(msg: str):
                                    # If embedding-only or other error, show it inline
                                    self._set_preview(base + f"\n\nAI Summary: __ERR_AI__: {msg}")
                                    self._set_status("Ready")

                                # start AI worker
                                self._start_worker(fn_ai, done_ai, err_ai)

                            return

                        # Normal file results path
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
                    import re

                    # --- helpers (local, minimal) ---
                    def _extract_symbol(q: str) -> str:
                        """
                        Try to extract a specific symbol the user is asking about.
                        Examples: _maybe_handle_remove_intent, main, handleIntent, FooBar
                        """
                        q = (q or "").strip()

                        # Prefer explicit mentions: backticks, quotes, or parentheses call style
                        m = re.search(r"`([A-Za-z_][A-Za-z0-9_]*)`", q)
                        if m:
                            return m.group(1)
                        m = re.search(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", q)  # symbol(...)
                        if m:
                            return m.group(1)

                        # If question contains "function/method/class" take the next identifier
                        m = re.search(r"\b(function|method|class)\s+([A-Za-z_][A-Za-z0-9_]*)\b", q, flags=re.I)
                        if m:
                            return m.group(2)

                        # Last resort: if it contains a "private" style name, grab it
                        m = re.search(r"\b(_[A-Za-z_][A-Za-z0-9_]*)\b", q)
                        if m:
                            return m.group(1)

                        return ""

                    def _find_symbol_snippet_in_pins(symbol: str) -> str:
                        """
                        Best-effort: for each pinned file, try to find a good snippet
                        containing the symbol (definition or usage). Keeps read-only.
                        """
                        if not symbol:
                            return ""

                        # Prefer real pinned list if you have it; else fall back to smart pinned ctx only.
                        items = []
                        try:
                            if hasattr(self, "_pinned_model"):
                                items = self._pinned_model.items()
                            elif hasattr(self, "pinnedModel") and hasattr(self.pinnedModel, "items"):
                                items = self.pinnedModel.items()
                        except Exception:
                            items = []

                        # If we can't enumerate pins, just return nothing and rely on pinned context.
                        if not items:
                            return ""

                        for it in items[:5]:
                            path = (it.get("path") or "").strip()
                            if not path:
                                continue

                            # 1) try top snippet first (cheap)
                            top = self._call("files_open_snippet", {"path": path, "start_line": 1, "n_lines": 420}, timeout=5.0)
                            if top.get("ok"):
                                d = top.get("data") or {}
                                txt = d.get("text") or ""
                                if symbol in txt:
                                    return (
                                        f"{d.get('path', path)} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n"
                                        f"{txt}"
                                    )

                            # 2) keyword search by symbol, but constrain to this file by filtering rows
                            sr = self._call("files_search", {"query": symbol, "k": 60, "mode": "keyword"}, timeout=5.5)
                            if not sr.get("ok"):
                                continue
                            rows = (sr.get("data") or {}).get("rows") or (sr.get("data") or {}).get("results") or []
                            rows = [r for r in rows if (r.get("path") or "").strip() == path]

                            if rows:
                                # No line numbers available, so open a later chunk as well (often defs aren't at top)
                                for start_line in (1, 250, 500, 800, 1200):
                                    osn = self._call("files_open_snippet", {"path": path, "start_line": start_line, "n_lines": 420}, timeout=5.0)
                                    if osn.get("ok"):
                                        d = osn.get("data") or {}
                                        txt = d.get("text") or ""
                                        if symbol in txt:
                                            return (
                                                f"{d.get('path', path)} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n"
                                                f"{txt}"
                                            )

                        return ""

                    # --- 0) filename mention support (your existing behavior) ---
                    fname = self._extract_filename(user_q)
                    file_snip = ""
                    if fname:
                        sr = self._call("files_search", {"query": fname, "k": 1, "mode": "name"}, timeout=4.0)
                        if sr.get("ok"):
                            rows = (sr.get("data") or {}).get("rows") or (sr.get("data") or {}).get("results") or []
                            if rows:
                                path0 = (rows[0].get("path") or "").strip()
                                osn = self._call("files_open_snippet", {"path": path0, "start_line": 1, "n_lines": 260}, timeout=5.0)
                                if osn.get("ok"):
                                    d = osn.get("data") or {}
                                    file_snip = (
                                        f"{d.get('path','')} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n"
                                        f"{d.get('text','')}"
                                    )
                   
                    # --- 1) pinned context (primary) ---
                    pinned = self._get_pinned_context_smart(user_q)

                    # NEW: Automatic symbol expansion (function/class)
                    sym = self._expand_symbol_from_pins(user_q)
                    symbol_name = sym.get("symbol")

                    if symbol_name and not sym.get("found"):
                        # Automatic "where is this defined?" expansion (deterministic)
                        try:
                            hits = self._search_symbol_locations(symbol_name, k=20)
                        except Exception as e:
                            hits = []
                        # present results to UI
                        self._present_symbol_search_results(symbol_name, hits)
                        # do NOT call the LLM. Exit early to enforce no-guess rule.
                        return



                    symbol_ctx = ""
                    if sym.get("found"):
                        symbol_ctx = (
                            f"{sym.get('path')} (lines {sym.get('start_line')}-{sym.get('end_line')})\n"
                            f"{sym.get('text')}"
                        )
                    else:
                        # keep this small; we don't want to spam
                        sname = sym.get("symbol") or self._extract_symbol_from_question(user_q)
                        if sname:
                            symbol_ctx = f"(symbol '{sname}' not found in pinned files)"
                    wants_file_overview = self._wants_file_overview(user_q)
                    overview = ""
                    
                    target_file = ""
                    if wants_file_overview:
                        fname = self._extract_filename(user_q)
                        if fname:
                            sr = self._call("files_search", {"query": fname, "k": 1, "mode": "name"}, timeout=4.0)
                            if sr.get("ok"):
                                rows = (sr.get("data") or {}).get("rows") or (sr.get("data") or {}).get("results") or []
                                if rows:
                                    target_file = (rows[0].get("path") or "").strip()
                        if not target_file:
                            target_file = (self._selected_path or "").strip()
                        if not target_file:
                            pin_items = []
                            try:
                                if hasattr(self, "_pinned_model"):
                                    pin_items = self._pinned_model.items()
                            except Exception:
                                pin_items = []
                            if pin_items:
                                target_file = (pin_items[0].get("path") or "").strip()

                    if wants_file_overview and target_file:
                        r = self._call("files_open_snippet", {"path": target_file, "start_line": 1, "n_lines": 260}, timeout=6.0)
                        if r.get("ok"):
                            d = r.get("data") or {}
                            overview = f"{d.get('path')} (lines {d.get('start_line')}-{d.get('end_line')})\n{d.get('text')}"

                    if wants_file_overview and not overview:
                        return "No file specified, selected, or pinned. Open or pin a file first, then ask again."
                    # 0) If user asks file overview: deterministic file summary first

                    context_parts = []

                    # 1) Symbol expansion (highest priority)
                    if symbol_ctx:
                        context_parts.append(
                            "=== SYMBOL CONTEXT ===\n" + symbol_ctx
                        )

                    # 2) Pinned context (smart / structured)
                    if pinned:
                        context_parts.append(
                            "=== PINNED CONTEXT ===\n" + pinned
                        )

                    # 3) Filename snippet (secondary)
                    if file_snip:
                        context_parts.append(
                            "=== FILENAME SNIPPET ===\n" + file_snip
                        )
                    if overview:
                        context_parts.append(
                            "=== OVERVIEW ===\n" + overview
                        )
                    # Final verified context string
                    context = "\n\n---\n\n".join(context_parts).strip()
                    if not context:
                        return (
                            "No verified context is available to answer this question.\n\n"
                            "Pin a file, ask about a specific symbol, or run a search (Ctrl+Enter)."
                        )
                    if wants_file_overview:
                        p0 = target_file
                        hdr = self._fetch_file_header(p0, n_lines=260)
                        if not hdr.get("ok"):
                            return f"Failed to read file header: {hdr.get('error')}"

                        anchors = ""
                        try:
                            size = os.path.getsize(p0)
                        except Exception:
                            size = 0
                        outline = self._build_file_outline(p0, max_scan_lines=2200, chunk_lines=420)
                        d = hdr.get("data") or {}
                        header_text = d.get("text") or ""
                        signals = self._infer_file_signals(header_text)
                        
                        
                        header_block = f"{d.get('path', p0)} (lines {d.get('start_line','?')}-{d.get('end_line','?')})\n{header_text}"
                        signals_txt = ", ".join(signals) if signals else "(none)"

                        outline_txt = (
                            f"Classes: {', '.join(outline.get('classes') or [])}\n"
                            f"Functions: {', '.join(outline.get('functions') or [])}"
                        )
                        base = self._render_file_summary(p0, {}, outline, signals, header_block)
                        # show deterministic summary immediately


                        self._set_preview(base)

                        model2 = (self._current_model or "").strip() or os.environ.get("ANION_LLM_MODEL", "")
                        if model2 in getattr(self, "_embed_models", []):
                            return "AI Summary (grounded):\n  (current model is embedding-only; select an LLM)\n\n" + base

                        # If the file is large, attempt to anchor the __init__ or main logic
                        anchor_main = ""
                        ln = self._find_def_line_in_file(p0, "main")
                        if ln > 0:
                            anchor_main = self._fetch_anchor(p0, ln, before=120, n_lines=260)
                            
                        anchor_init = ""
                        ln = self._find_def_line_in_file(p0, "__init__")
                        if ln > 0:
                            anchor_init = self._fetch_anchor(p0, ln, before=120, n_lines=260)

                        prompt = (
                            "You are ANION OS, an Intelligent Operating System layer.\n\n"
                            "TASK:\n"
                            "Summarize what this file is responsible for using ONLY the evidence blocks below.\n\n"
                            "STRICT RULES:\n"
                            "- Do NOT guess. Do NOT assume this is third-party software (like Anki or medical tools).\n"
                            "- Do NOT infer responsibilities not shown in evidence.\n"
                            "- Each bullet MUST include the evidence tag(s) used.\n"
                            "- If something cannot be concluded, respond: \"NOT SHOWN IN EVIDENCE\".\n"
                            "- Output 5–8 bullets maximum.\n\n"
                            "\nEVIDENCE:\n"
                            "=== [Signals] ===\n"
                            f"{signals_txt}\n\n"
                            "=== [Outline] ===\n"
                            f"{outline_txt}\n\n"
                            "=== [Header] ===\n"
                            f"{header_block}\n\n"
                            "=== [Anchor:main] ===\n"
                            f"{anchor_main or '(missing)'}\n\n"
                            "=== [Anchor:__init__] ===\n"
                            f"{anchor_init or '(missing)'}\n\n"
                            "RESPONSE FORMAT:\n"
                            "- <responsibility>  [evidence: Header | Outline | Signals | Anchor:main (lines c-d) | Anchor:__init__ (lines e-f)]\n"
                        )


                        ai = self._ollama_chat(prompt, model2)
                        if not ai:
                            ai = "(no AI summary)"
                        ai = (ai or "").replace("•", "-").strip()
                        ai = ai.rstrip("\\").strip()

                        ai_text = "\n".join([f"  {ln}" for ln in ai.splitlines() if ln.strip()])
                        return f"AI Summary (grounded):\n{ai_text}\n\n" + base

                    prompt = (
                        "You are ANION OS, an Intelligent Operating System layer.\n"
                        "Answer the question using ONLY the evidence in CONTEXT.\n\n"
                        "STRICT RULES:\n"
                        "- Use ONLY CONTEXT. No outside knowledge or generic software assumptions.\n"
                        "- Quote or point to an exact snippet when possible.\n"
                        "- If the answer is not present, reply exactly:\n"
                        "  NOT IN CONTEXT. Please search or pin relevant files.\n"
                        "- Do NOT give generic explanations or guess the software type.\n\n"
                        "=== CONTEXT ===\n"
                        f"{context if context else '(empty)'}\n\n"
                        "=== QUESTION ===\n"
                        f"{user_q}\n"
                    )


                    return self._ollama_chat(prompt, model)

                def done_chat(res):
                    if isinstance(res, dict) and res.get("kind") == "symbol_hits":
                        self._present_symbol_search_results(res["symbol"], res.get("hits") or [])
                        self._set_status("Ready")
                        return
                    text_out = res.get("text") if isinstance(res, dict) else str(res)
                    self._set_preview(text_out or "(no response)")
                    self._set_status("Ready")

                def err_chat(msg: str):
                    self.errorToast.emit(f"AI failed: {msg}")
                    self._set_status("Ready")

                self._start_worker(fn_chat, done_chat, err_chat)
                return

            self._set_preview(str(acontent))
            self._set_status("Ready")

        def err(msg: str):
            self.errorToast.emit(msg)
            self._set_status("intent error")

        self._start_worker(fn, done, err)

    @Slot(int)
    def pinResultAt(self, index: int) -> None:
        # Pin from results list selection (more reliable than selectedPath)
        if index < 0 or index >= self._results_model.rowCount(): # Changed from self.resultsModel
            self.errorToast.emit("No result selected to pin")
            return

        mi = self._results_model.index(index, 0) # Changed from self.resultsModel
        path = self._results_model.data(mi, FileResultsModel.PathRole) or "" # Changed from self.resultsModel
        path = str(path).strip()

        if not path:
            self.errorToast.emit("Selected result has no path")
            return

        if self._pinned_model.rowCount() >= getattr(self, "_max_pins", 5):
            self.errorToast.emit(f"Pin limit: {getattr(self, '_max_pins', 5)}")
            return

        self._pinned_model.add(path)
        self.errorToast.emit(f"Pinned: {os.path.basename(path) or path}")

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
            
            update_ts = time.time()
            if update_ts < self._last_signal_ts["activity"]:
                self._log_ui_event("ui.signal_ignored", {"reason": "stale_poll", "dataset": "activity"})
                return
            self._last_signal_ts["activity"] = update_ts

            data = resp.get("data") or {}
            rows = data.get("rows") or []
            # Phase 5: coalesce rapid activity updates
            self._activity_coalescer.schedule(rows)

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

    def _ollama_generate_v2(self, prompt: str, model: str) -> str:
        """
        Hardened generator for general tasks.
        """
        import json, urllib.request
        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.2,
                "num_ctx": 8192,
            },
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=800.0) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected response type {type(data).__name__}"
            return (data.get("response") or "").strip()
        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"

    def _ollama_query_symbol(self, prompt: str, model: str) -> str:
        """
        Specialized for symbol-search questions.
        """
        import json, urllib.request, urllib.error
        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_ctx": 4096,
                "temperature": 0.1,
            },
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=800.0) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected response type {type(data).__name__}"
            return (data.get("response") or "").strip()

        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            return f"__ERR_AI__: HTTPError {e.code}: {detail.strip() or str(e)}"

        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"

    def _ollama_analyze_file(self, prompt: str, model: str) -> str:
        """
        Specialized for file analysis questions.
        """
        import json, urllib.request, urllib.error
        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_ctx": 4096,
                "temperature": 0.1,
            },
        }

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=800.0) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected response type {type(data).__name__}"
            return (data.get("response") or "").strip()

        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            return f"__ERR_AI__: HTTPError {e.code}: {detail.strip() or str(e)}"

        except Exception as e:
            return f"__ERR_AI__: {type(e).__name__}: {e}"

    def _ollama_generate_explain(self, prompt: str, model: str) -> str:
        import json, urllib.request, urllib.error
        url = "http://127.0.0.1:11434/api/generate"
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_predict": 900,
                "temperature": 0.2,
            },
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=800.0) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return f"__ERR_AI__: unexpected response type {type(data).__name__}"
            return (data.get("response") or "").strip()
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

        # ── Set model IMMEDIATELY so AI calls work right away ──
        self._current_model = new_model
        self.currentModelChanged.emit()
        self._set_status(f"Switching model → {new_model}…")
        self._log_ui_event("ui.model_switched", {"old_model": old_model, "new_model": new_model})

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
            except Exception:
                pass  # non-fatal; model may still work

            # 3) write daemon env + restart daemon (best-effort)
            try:
                self._write_systemd_llm_conf(new_model)
            except Exception:
                pass
            try:
                subprocess.check_call(["systemctl", "--user", "daemon-reload"])
                subprocess.check_call(["systemctl", "--user", "restart", "aniond.service"])
            except Exception:
                pass  # daemon restart is optional

            return True

        def done(_ok):
            self._set_status("Ready")
            self.errorToast.emit(f"Switched model: {new_model}")

        def err(msg):
            self.errorToast.emit(f"Model switch warning: {msg}")
            self._set_status("Ready")

        self._start_worker(fn, done, err)

    # ----------------------------------------------------------------
    # Goals / Memory / Plan  —  New Feature Slots
    # ----------------------------------------------------------------

    @Property(QObject, notify=eventsModelChanged)
    def eventsModel(self) -> QObject: return self._events_model

    @Property(QObject, notify=summaryModelChanged)
    def summaryModel(self) -> QObject: return self._summary_model

    @Slot(int)
    def setActiveTab(self, idx: int) -> None:
        if idx != self._active_tab:
            self._active_tab = idx
            self.activeTabChanged.emit()
            # Phase 5: Tab-aware polling — only poll for the active tab
            self._activate_tab_timers(idx)
            self._log_ui_event("ui.tab_switched", {"tab": idx})
            if idx == 6:
                self.openAssistantChat()

    def _assistant_append_message(
        self,
        sender: str,
        kind: str,
        text: str,
        query_type: str = "",
        why: str = "",
        confidence: float = 0.0,
        plan_id: str = "",
    ) -> None:
        ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        self._assistant_chat_model.append(AssistantChatRow(
            sender=sender,
            kind=kind,
            text=(text or "").strip(),
            ts=ts,
            query_type=query_type,
            why=(why or "").strip(),
            confidence=float(confidence or 0.0),
            plan_id=(plan_id or "").strip(),
        ))
        self.assistantChatChanged.emit()

    def _assistant_collect_context(self, message: str) -> Dict[str, Any]:
        msg = (message or "").strip()
        out: Dict[str, Any] = {
            "events": [],
            "memory": [],
            "files": [],
            "behavior": [],
            "workspace": "",
            "system_metrics": {
                "cpu": self.cpuText,
                "ram": self.ramText,
                "battery": self.batText if self.hasBattery else "N/A"
            }
        }

        try:
            r = self._call("events_tail", {"n": 24, "exclude_telemetry": True}, timeout=4.0)
            if r.get("ok"):
                out["events"] = ((r.get("data") or {}).get("rows") or [])[:12]
        except Exception:
            pass

        try:
            r = self._call("memory_recall", {"limit": 12}, timeout=4.0)
            if r.get("ok"):
                out["memory"] = ((r.get("data") or {}).get("rows") or [])[:8]
        except Exception:
            pass

        try:
            r = self._call("files_search", {"query": msg, "k": 8, "mode": "hybrid"}, timeout=6.0)
            if r.get("ok"):
                data = r.get("data") or {}
                out["files"] = (data.get("results") or data.get("rows") or [])[:8]
        except Exception:
            pass

        try:
            r = self._call("coordinator_suggestions", {"limit": 6}, timeout=5.0)
            if r.get("ok"):
                data = r.get("data") or {}
                out["behavior"] = (data.get("suggestions") or data.get("rows") or [])[:6]
        except Exception:
            pass

        try:
            if self._dbus_bridge:
                ws = self._dbus_bridge.get_active_workspace() or {}
                out["workspace"] = str(ws.get("name") or "")
            if not out["workspace"]:
                r = self._call("workspace_list", {}, timeout=4.0)
                if r.get("ok"):
                    for ws in ((r.get("data") or {}).get("workspaces") or []):
                        if ws.get("is_active"):
                            out["workspace"] = str(ws.get("name") or "")
                            break
        except Exception:
            pass

        return out

    def _assistant_llm_explain(self, user_msg: str, grounded_text: str) -> str:
        model = (self._current_model or "").strip() or os.environ.get("ANION_LLM_MODEL", "")
        if not model:
            return ""
        prompt = (
            "You are Anion assistant. Use ONLY the grounded facts below.\n"
            "If the facts are insufficient, reply exactly: I don't have enough context.\n\n"
            f"User message:\n{user_msg}\n\n"
            f"Grounded facts:\n{grounded_text}\n\n"
            "Respond in 4-8 concise lines, clear and structured."
        )
        ans = self._ollama_generate_text(prompt, model, num_predict=220)
        if not ans or ans.startswith("__ERR_AI__"):
            return ""
        return ans.strip()

    @Slot()
    def openAssistantChat(self) -> None:
        self._log_ui_event("assistant.chat_opened", {"tab": self._active_tab})
        if not self._assistant_chat_opened_once:
            self._assistant_chat_opened_once = True
            # Phase A: Context-aware greeting instead of static message
            greeting = self._build_assistant_greeting()
            self._assistant_append_message(
                sender="assistant",
                kind="assistant",
                text=greeting,
            )
        # Phase A: Generate suggestion chip on open
        self._update_suggestion_chip()
        # Phase A: Start nudge evaluation timer
        self._start_nudge_timer()

    @Slot(str)
    def sendAssistantMessage(self, text: str) -> None:
        raw = (text or "").strip()
        if not raw:
            return

        msg = sanitize_user_message(raw)
        qtype = classify_message(msg)
        self._assistant_session.push_message("user", msg, qtype)
        self._assistant_append_message("user", "user", msg, query_type=qtype)

        self._log_ui_event("assistant.message_sent", {"query_type": qtype, "len": len(msg)})
        self._log_ui_event("assistant.query_received", {"query_type": qtype})
        self._set_system_activity("Assistant responding…")
        # Phase 13: Presence → thinking while assistant processes
        if self._presence_engine:
            self._presence_engine.on_llm_processing()
        # Phase E: Ambient bar → thinking
        self._ambient_is_thinking = True
        self.ambientPresenceChanged.emit()

        def fn():
            t0 = time.time()
            res = {}
            if self._dbus_bridge:
                res = self._dbus_bridge.ask_assistant(msg)
            
            # Map the D-Bus assistant payload to what the UI expects
            plan_data = res.get("plan") or {}
            plan_id = str(plan_data.get("id") or plan_data.get("plan_id") or "")
            
            latency_ms = int((time.time() - t0) * 1000)

            return {
                "query_type": res.get("type", qtype),
                "response_text": res.get("content", ""),
                "plan": plan_data,
                "plan_id": plan_id,
                "suggestions": res.get("suggestions", []),
                "llm_failed": False,
                "latency_ms": latency_ms,
            }

        def done(res: Dict[str, Any]):
            qtype_local = res.get("query_type") or QUERY_QUERY
            response_text = (res.get("response_text") or "").strip() or "I don't have enough context."
            plan = res.get("plan") or {}
            plan_id = str(res.get("plan_id") or "")
            latency_ms = int(res.get("latency_ms") or 0)

            self._assistant_session.push_message("assistant", response_text, qtype_local)
            self._assistant_append_message(
                sender="assistant",
                kind="assistant",
                text=response_text,
                query_type=qtype_local,
                why="Response grounded in current memory, semantic, history, and behavior data.",
            )
            self._log_ui_event("assistant.message_received", {"query_type": qtype_local})

            if plan:
                plan_lines = []
                goal = str(plan.get("intent") or plan.get("goal") or "action plan")

                # Phase A: Use conversational plan formatter
                if HAS_PHASE_A:
                    human_text = plan.get("human_text") or format_plan_conversational(plan)
                    plan_lines.append(human_text)
                else:
                    plan_lines.append(f"Proposed plan: {goal}")
                    steps = plan.get("steps") or plan.get("plan") or []
                    if isinstance(steps, list):
                        for s in steps[:5]:
                            if isinstance(s, dict):
                                label = s.get("tool") or s.get("command") or s.get("type") or "step"
                                plan_lines.append(f"- {label}")
                            else:
                                plan_lines.append(f"- {s}")
                if plan_id:
                    plan_lines.append(f"plan_id: {plan_id}")

                self._assistant_pending_plan_id = plan_id
                
                # Phase G: Capture the full plan dictionary for interception
                self._assistant_pending_plan_data = plan

                self.assistantPendingPlanChanged.emit()
                self._assistant_session.push_action(goal, plan_id=plan_id, confidence=float(plan.get("confidence") or 0.0))
                self._assistant_append_message(
                    sender="system",
                    kind="system_action",
                    text="\n".join(plan_lines),
                    query_type=qtype_local,
                    plan_id=plan_id,
                )

            for s in (res.get("suggestions") or []):
                self._assistant_append_message(
                    sender="assistant",
                    kind="suggestion",
                    text=s.text,
                    why=s.reason,
                    confidence=s.confidence,
                    query_type=qtype_local,
                )
                self._log_ui_event("assistant.suggestion_shown", {
                    "query_type": qtype_local,
                    "confidence": float(s.confidence),
                    "suggestion_type": s.suggestion_type,
                    "latency_ms": latency_ms,
                })

            if res.get("llm_failed"):
                self._log_ui_event("assistant.response_failed", {
                    "query_type": qtype_local,
                    "reason": "llm_fallback",
                    "latency_ms": latency_ms,
                })

            self._log_ui_event("assistant.response_generated", {
                "query_type": qtype_local,
                "latency_ms": latency_ms,
            })
            if qtype_local in (QUERY_COMMAND, QUERY_HYBRID):
                self._log_ui_event("assistant.command_validated", {
                    "command": msg,
                    "success": not res.get("llm_failed", False),
                    "latency_ms": latency_ms,
                })
            if qtype_local in (QUERY_QUERY, QUERY_HYBRID):
                self._log_ui_event("assistant.query_validated", {
                    "query_type": qtype_local,
                    "success": not res.get("llm_failed", False),
                    "latency_ms": latency_ms,
                })
            self._set_system_activity("")
            # Phase 13: Presence → idle after assistant response completes
            if self._presence_engine:
                self._presence_engine.on_execution_completed()
            # Phase E: Ambient bar → not thinking
            self._ambient_is_thinking = False
            self.ambientPresenceChanged.emit()

        def err(msg_err: str):
            self._assistant_append_message(
                sender="system",
                kind="assistant",
                text="I don't have enough context.",
                why=msg_err,
            )
            self._log_ui_event("assistant.response_failed", {
                "query_type": "unknown",
                "reason": msg_err,
            })
            self._set_system_activity("")
            # Phase 13: Presence → needs_attention on assistant error
            if self._presence_engine:
                self._presence_engine.on_execution_failed()
            # Phase E: Ambient bar → not thinking
            self._ambient_is_thinking = False
            self.ambientPresenceChanged.emit()

        self._start_worker(fn, done, err)

    @Slot()
    def approveAssistantPendingPlan(self) -> None:
        pid = (self._assistant_pending_plan_id or "").strip()
        if not pid or not self._dbus_bridge:
            return

        self._set_system_activity("Approving plan…")
        # Phase 13: Presence → acting during plan approval
        if self._presence_engine:
            self._presence_engine.on_execution_started()
        def fn():
            # Phase G Interception: Check if this is an environment plan
            plan_data = getattr(self, "_assistant_pending_plan_data", {})
            if plan_data and plan_data.get("intent_class") == "environment":
                return True # Environment plans are approved locally when executed
            
            # Normal plan
            return self._dbus_bridge.approve_plan(pid)

        def done(ok: bool):
            if ok:
                self._assistant_append_message(
                    sender="system",
                    kind="system_action",
                    text=f"Plan approved: {pid}",
                    plan_id=pid,
                )
            else:
                self._assistant_append_message(
                    sender="system",
                    kind="assistant",
                    text="Plan approval failed.",
                    plan_id=pid,
                )
            self._set_system_activity("")

        def err(msg: str):
            self._assistant_append_message(sender="system", kind="assistant", text=f"Plan approval error: {msg}")
            self._set_system_activity("")

        self._start_worker(fn, done, err)

    @Slot()
    def executeAssistantPendingPlan(self) -> None:
        pid = (self._assistant_pending_plan_id or "").strip()
        if not pid or not self._dbus_bridge:
            return

        self._set_system_activity("Executing approved plan…")
        # Phase 13: Presence → acting during plan execution
        if self._presence_engine:
            self._presence_engine.on_execution_started()
        def fn():
            # Phase G Interception: Execute desktop environment plans locally
            plan_data = getattr(self, "_assistant_pending_plan_data", {})
            if plan_data and (plan_data.get("intent_class") == "environment" or "env_" in pid or any(s.get("action_type") for s in plan_data.get("steps", []))):
                try:
                    from anion_desktop import WindowManager
                    from anion_desktop_actions import DesktopActionExecutor
                    wm = WindowManager()
                    executor = DesktopActionExecutor(wm=wm)
                    
                    # Create and approve a temporary plan in the executor
                    p = executor.create_plan(
                        intent=plan_data.get("intent", "Environment Action"),
                        description=plan_data.get("description", ""),
                        steps=plan_data.get("steps", [])
                    )
                    executor.approve_plan(p.plan_id)
                    results = executor.execute_plan(p.plan_id)
                    
                    return all(r.success for r in results) if results else False
                except Exception as e:
                    print(f"Environment Execution failed: {e}")
                    return False

            return self._dbus_bridge.execute_plan(pid)

        def done(ok: bool):
            if ok:
                self._assistant_append_message(
                    sender="system",
                    kind="system_action",
                    text=f"Execution started via intent pipeline: {pid}",
                    plan_id=pid,
                )
            else:
                self._assistant_append_message(
                    sender="system",
                    kind="assistant",
                    text="Execution was not started. Confirm approval and pipeline status.",
                    plan_id=pid,
                )
            self._set_system_activity("")

        def err(msg: str):
            self._assistant_append_message(sender="system", kind="assistant", text=f"Execution error: {msg}")
            self._set_system_activity("")

        self._start_worker(fn, done, err)

    # ── Phase D: Cancel pending plan (delegates to rejectPlan) ──
    @Slot()
    def cancelAssistantPendingPlan(self) -> None:
        pid = (self._assistant_pending_plan_id or "").strip()
        if not pid:
            return
        self.rejectPlan(pid)
        self._assistant_pending_plan_id = ""
        self.assistantPendingPlanChanged.emit()
        self._assistant_append_message(
            sender="system",
            kind="system_action",
            text="Plan cancelled.",
            plan_id=pid,
        )

    # ── Phase D: Session summary on demand ──
    @Slot()
    def requestSessionSummary(self) -> None:
        """Generate and display an inline session summary."""
        def fn():
            try:
                from anion_continuity import ContinuityEngine
                ce = ContinuityEngine()
                summary = ce.generate_session_summary()
                return summary or "No session activity to summarize."
            except Exception as e:
                return f"Session summary: {e}"

        def done(text: str):
            self._assistant_append_message(
                sender="assistant",
                kind="assistant",
                text=text,
                why="session_summary",
            )

        def err(msg: str):
            self._assistant_append_message(
                sender="assistant",
                kind="assistant",
                text=f"Could not generate summary: {msg}",
            )

        self._start_worker(fn, done, err)

    # ── Phase A: Alive Core Helpers ──

    def _build_assistant_greeting(self) -> str:
        """Build context-aware greeting for assistant open."""
        try:
            from assistant.greeting import build_session_greeting
            ctx = self._assistant_collect_context("")
            context = {
                "workspace": ctx.get("workspace", ""),
                "files": ctx.get("files", []),
                "events": ctx.get("events", []),
                "system_metrics": ctx.get("system_metrics", {}),
            }
            memory = {}
            # Try to get last session facts
            try:
                r = self._call("memory_recall", {"limit": 5}, timeout=3.0)
                if r.get("ok"):
                    facts = ((r.get("data") or {}).get("rows") or [])[:5]
                    memory["relevant_facts"] = facts
            except Exception:
                pass
            greeting = build_session_greeting(context, memory)
            self._assistant_greeting_text = greeting
            self.assistantGreetingChanged.emit()
            return greeting
        except Exception as e:
            return "Ready when you are."

    def _update_suggestion_chip(self) -> None:
        """Generate and emit a suggestion chip."""
        if not self._suggestion_engine:
            return
        try:
            ctx = self._assistant_collect_context("")
            context = {
                "workspace": ctx.get("workspace", ""),
                "files": ctx.get("files", []),
                "session_duration_minutes": 0,
                "most_returned_file": "",
            }
            memory = {}
            chip = self._suggestion_engine.generate(context, memory)
            if chip:
                self._current_suggestion = {
                    "label": chip.label,
                    "action_type": chip.action_type,
                    "payload": chip.payload,
                    "confidence": chip.confidence,
                }
                self.assistantSuggestionChipChanged.emit()
                self._log_ui_event("assistant_suggestion", {
                    "label": chip.label,
                    "action_type": chip.action_type,
                    "confidence": chip.confidence,
                })
        except Exception:
            pass

    def _start_nudge_timer(self) -> None:
        """Start periodic nudge evaluation (every 60 seconds)."""
        if not self._nudge_engine:
            return
        if not hasattr(self, "_nudge_timer_started"):
            self._nudge_timer_started = True
            nudge_timer = QTimer(self)
            nudge_timer.setInterval(60000)  # 60 seconds
            nudge_timer.timeout.connect(self._evaluate_nudges)
            nudge_timer.start()

    def _evaluate_nudges(self) -> None:
        """Periodically evaluate nudge triggers."""
        if not self._nudge_engine:
            return
        try:
            ctx = self._assistant_collect_context("")
            context = {
                "workspace": ctx.get("workspace", ""),
                "session_duration_minutes": 0,
                "session_active": True,
                "idle_minutes": 0,
                "files": ctx.get("files", []),
            }
            self._nudge_engine.evaluate(context)
        except Exception:
            pass

    def _on_nudge_fired(self, nudge) -> None:
        """Handle a nudge event from the nudge engine."""
        try:
            self._assistant_append_message(
                sender="assistant",
                kind="assistant",
                text=nudge.text,
                why=f"nudge:{nudge.nudge_type}",
                confidence=nudge.confidence,
            )
            self.assistantNudgeReceived.emit(nudge.text)
            self._log_ui_event("assistant_nudge", {
                "type": nudge.nudge_type,
                "text": nudge.text,
                "confidence": nudge.confidence,
            })
            # Phase E: Surface nudge in ambient bar
            self._ambient_has_nudge = True
            self._ambient_nudge_preview = format_nudge_preview(nudge.text)
            self.ambientNudgeChanged.emit()
            # Update status to reflect nudge
            self._ambient_anion_status = "has nudge"
            self.ambientPresenceChanged.emit()
        except Exception:
            pass

    @Slot(str)
    def dismissSuggestionChip(self, label: str) -> None:
        """Dismiss a suggestion chip."""
        if self._suggestion_engine:
            self._suggestion_engine.dismiss(label)
        self._current_suggestion = None
        self.assistantSuggestionChipChanged.emit()

    @Slot(result=str)
    def getSuggestionChip(self) -> str:
        """Get current suggestion chip as JSON."""
        if self._current_suggestion:
            return json.dumps(self._current_suggestion)
        return ""

    @Slot(str)
    def applySuggestionChip(self, payload: str) -> None:
        """Apply a suggestion chip by sending it as an assistant message."""
        if payload:
            self.sendAssistantMessage(payload)
        self._current_suggestion = None
        self.assistantSuggestionChipChanged.emit()

    @Slot()
    def refreshGoals(self) -> None:
        def fn():
            return self._call("goals_list", {"limit": 100}, timeout=8.0)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                return
            goals = (resp.get("data") or {}).get("goals", [])
            self._goals_model.set_items(goals)

        def err(_msg: str):
            pass

        self._start_worker(fn, done, err)

    @Slot(str, int)
    def addGoal(self, title: str, priority: int = 5) -> None:
        title = (title or "").strip()
        if not title:
            self.errorToast.emit("Goal title cannot be empty")
            return

        def fn():
            return self._call("goal_add", {"title": title, "priority": priority}, timeout=8.0)

        def done(resp: Dict[str, Any]):
            if resp.get("ok"):
                self.errorToast.emit(f"Goal added: {title}")
                self.refreshGoals()
            else:
                self.errorToast.emit(f"goal_add failed: {(resp.get('error') or '?')}")

        def err(msg: str):
            self.errorToast.emit(f"goal_add error: {msg}")

        self._start_worker(fn, done, err)

    @Slot(int)
    def markGoalDone(self, goal_id: int) -> None:
        def fn():
            return self._call("goal_update", {"goal_id": goal_id, "status": "done"}, timeout=8.0)

        def done(resp: Dict[str, Any]):
            if resp.get("ok"):
                self.errorToast.emit("Goal marked done")
                self.refreshGoals()
            else:
                self.errorToast.emit(f"goal_update failed: {(resp.get('error') or '?')}")

        def err(msg: str):
            self.errorToast.emit(f"goal_update error: {msg}")

        self._start_worker(fn, done, err)

    @Slot(int)
    def planGoal(self, goal_id: int) -> None:
        """Generate a plan for the given goal via plan_goal RPC, then populate planModel."""
        # First get goal text from goals model
        goal_text = ""
        for i in range(self._goals_model.rowCount()):
            mi = self._goals_model.index(i, 0)
            gid = self._goals_model.data(mi, GoalModel.IdRole)
            if gid == goal_id:
                goal_text = str(self._goals_model.data(mi, GoalModel.TitleRole) or "")
                break
        if not goal_text:
            goal_text = f"Goal #{goal_id}"

        self._set_status(f"Planning goal #{goal_id}…")

        def fn():
            return self._call("plan_goal", {"goal_id": goal_id, "goal_text": goal_text}, timeout=800.0)

        def done(resp: Dict[str, Any]):
            if resp.get("ok"):
                steps = (resp.get("data") or {}).get("steps", [])
                self._plan_model.set_items(steps)
                self.errorToast.emit(f"Plan: {len(steps)} step(s)")
            else:
                self.errorToast.emit(f"plan_goal failed: {(resp.get('error') or '?')}")
            self._set_status("Daemon: connected")

        def err(msg: str):
            self.errorToast.emit(f"plan_goal error: {msg}")
            self._set_status("Daemon: connected")

        self._start_worker(fn, done, err)

    @Slot()
    def refreshMemory(self) -> None:
        def fn():
            return self._call("memory_recall", {"limit": 100}, timeout=8.0)

        def done(resp: Dict[str, Any]):
            if not resp.get("ok"):
                return
            rows = (resp.get("data") or {}).get("rows", [])
            self._memory_model.set_items(rows)

        def err(_msg: str):
            pass

        self._start_worker(fn, done, err)

    @Slot(str, str, str)
    def addMemory(self, key: str, value: str, category: str = "general") -> None:
        key = (key or "").strip()
        value = (value or "").strip()
        if not key:
            self.errorToast.emit("Memory key cannot be empty")
            return

        def fn():
            return self._call("memory_write", {"key": key, "value": value, "category": category or "general"}, timeout=8.0)

        def done(resp: Dict[str, Any]):
            if resp.get("ok"):
                self.errorToast.emit(f"Memory saved: {key}")
                self.refreshMemory()
            else:
                self.errorToast.emit(f"memory_write failed: {(resp.get('error') or '?')}")

        def err(msg: str):
            self.errorToast.emit(f"memory_write error: {msg}")

        self._start_worker(fn, done, err)

    @Slot(str)
    def deleteMemory(self, key: str) -> None:
        key = (key or "").strip()
        if not key:
            return

        self._set_status(f"Deleting memory '{key}'...")
        def fn():
            return self._call("memory_delete", {"key": key}, timeout=8.0)
        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(f"Delete memory failed: {resp.get('error')}")
                # Don't show technical JSON string to user, keep it clean
            self.refreshMemory()
            self._set_status("Memory entry deleted")
        def err(msg):
            self.errorToast.emit(msg)
            self._set_status("Error deleting memory")
        self._start_worker(fn, done, err)
        
    # =============================================================
    # Context Tree Operations
    # =============================================================

    @Slot()
    def refreshEvents(self) -> None:
        def fn():
            return self._call("events_tail", {"n": 50}, timeout=8.0)
        def done(resp):
            if not isinstance(resp, dict) or not resp.get("ok"):
                return
            data = resp.get("data") or {}
            self._events_model.set_items(data.get("rows") or [])
        def err(msg):
            self.errorToast.emit(f"Failed to fetch events: {msg}")
        self._start_worker(fn, done, err)

    @Slot()
    def refreshSummaries(self) -> None:
        def fn():
            return self._call("summaries_latest", {"limit": 20}, timeout=8.0)
        def done(resp):
            if resp.get("ok"):
                data = resp.get("data") or {}
                self._summary_model.set_items(data.get("items") or [])
        def err(msg):
            self.errorToast.emit(f"Failed to fetch summaries: {msg}")
        self._start_worker(fn, done, err)

    @Slot()
    def previewContext(self) -> None:
        self._set_status("Fetching recent context...")
        def fn():
            return self._call("context_pack", {
                "max_terminal": 20,
                "max_errors": 10, 
                "max_undo": 10,
                "max_summaries": 5
            }, timeout=12.0)
        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(f"Failed to build context: {resp.get('error')}")
                self._set_status("Context preview failed")
                return
            data = resp.get("data") or {}
            self._set_preview(data.get("text") or "(empty context)")
            self._set_status("Context ready")
        def err(msg):
            self.errorToast.emit(msg)
            self._set_status("Context error")
        self._start_worker(fn, done, err)

    @Slot(str, str)
    def searchCT(self, query: str, mode: str = "keyword") -> None:
        q = (query or "").strip()
        if not q: return
        self._set_status(f"CT Search ({mode})...")
        def fn():
            # For hybrid we give it more time for embedding
            # Increase timeout for complex searches
            t = 800.0 if mode == "hybrid" else 1000.0
            return self._call("search", {"query": q, "k": 30, "mode": mode}, timeout=t)
        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(f"CT Search failed: {resp.get('error')}")
                self._set_status("Search failed")
                return
            data = resp.get("data") or {}
            
            # Repurpose the File Results model to show these hits
            hits = data.get("rows") or []
            
            # Map CT hits to the file results format so QML doesn't need a 3rd model
            mapped = []
            for h in hits:
                ts = h.get("timestamp") or h.get("ts") or ""
                ev = h.get("event") or ""
                src = h.get("source") or ""
                sc = h.get("score") or h.get("kw") or h.get("embed") or 0.0
                mapped.append({
                    "path": f"[{ts}] {ev}",
                    "score": float(sc),
                    "role": src,
                    "language": ""
                })
                
            self._results_model.set_items(mapped)
            self._set_status(f"CT Results: {len(mapped)}")
        def err(msg):
            self.errorToast.emit(msg)
            self._set_status("Search error")
        self._start_worker(fn, done, err)

    # ═══════════════════════════════════════════════════════════════════════════
    # PHASE 8A: PROPERTIES + SLOTS
    # ═══════════════════════════════════════════════════════════════════════════

    # ── Property Accessors ──

    @Property(QObject, notify=workspaceListChanged, constant=False)
    def workspaceListModel(self):
        return self._workspace_list_model

    @Property(QObject, notify=workspaceEntitiesChanged, constant=False)
    def workspaceEntityModel(self):
        return self._workspace_entity_model

    @Property(QObject, notify=suggestionFeedChanged, constant=False)
    def suggestionFeedModel(self):
        return self._suggestion_feed_model

    @Property(QObject, notify=intentPlansChanged, constant=False)
    def intentPlanModel(self):
        return self._intent_plan_model

    @Property(QObject, notify=contextSnapshotsChanged, constant=False)
    def contextSnapshotModel(self):
        return self._context_snapshot_model

    @Property(QObject, notify=assistantChatChanged, constant=False)
    def assistantChatModel(self):
        return self._assistant_chat_model

    @Property(str, notify=activeWorkspaceInfoChanged)
    def activeWorkspaceName(self):
        return self._active_workspace_name

    @Property(int, notify=activeWorkspaceInfoChanged)
    def activeWorkspaceId(self):
        return self._active_workspace_id

    @Property(str, notify=pendingPlanChanged)
    def pendingPlanId(self):
        return self._pending_plan_id

    @Property(str, notify=assistantPendingPlanChanged)
    def assistantPendingPlanId(self):
        return self._assistant_pending_plan_id

    # ── Workspace Slots ──

    @Slot()
    def refreshWorkspaces(self) -> None:
        """Fetch workspace list via daemon RPC (workspace_list)."""
        def fn():
            return self._call("workspace_list", {}, timeout=8.0)
        def done(resp):
            if not isinstance(resp, dict) or not resp.get("ok"):
                return
            data = resp.get("data") or {}
            rows = data.get("workspaces") or data.get("rows") or []
            if isinstance(rows, list):
                self._workspace_list_model.set_items(rows)
                self.workspaceListChanged.emit()
                # Find active workspace and update info
                for ws in rows:
                    if ws.get("is_active"):
                        self._active_workspace_id = int(ws.get("id") or 0)
                        self._active_workspace_name = str(ws.get("name") or "")
                        self.activeWorkspaceInfoChanged.emit()
                        break
        def err(msg):
            pass  # Silent fail for background poller
        self._start_worker(fn, done, err)

    @Slot(int)
    def selectWorkspace(self, ws_id: int) -> None:
        """Select a workspace and fetch its entities."""
        def fn():
            return self._call("workspace_get", {"workspace_id": ws_id}, timeout=8.0)
        def done(resp):
            if not isinstance(resp, dict) or not resp.get("ok"):
                self.errorToast.emit(f"Failed to fetch workspace {ws_id}")
                return
            data = resp.get("data") or {}
            entities = data.get("entities") or []
            self._workspace_entity_model.set_items(entities)
            self.workspaceEntitiesChanged.emit()
            self._active_workspace_id = ws_id
            self._active_workspace_name = str(data.get("name") or "")
            self.activeWorkspaceInfoChanged.emit()
        def err(msg):
            self.errorToast.emit(f"Workspace fetch error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(int)
    def switchWorkspace(self, ws_id: int) -> None:
        """Switch the active workspace."""
        def fn():
            return self._call("workspace_switch", {"workspace_id": ws_id}, timeout=8.0)
        def done(resp):
            if resp.get("ok"):
                self.refreshWorkspaces()
            else:
                self.errorToast.emit(f"Switch failed: {resp.get('error', 'unknown')}")
        def err(msg):
            self.errorToast.emit(f"Switch error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(int)
    def resumeWorkspace(self, ws_id: int) -> None:
        """Resume a workspace (activate and load entities)."""
        def fn():
            return self._call("workspace_resume", {"workspace_id": ws_id}, timeout=10.0)
        def done(resp):
            if resp.get("ok"):
                self.refreshWorkspaces()
                self.selectWorkspace(ws_id)
            else:
                self.errorToast.emit(f"Resume failed: {resp.get('error', 'unknown')}")
        def err(msg):
            self.errorToast.emit(f"Resume error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(int)
    def pinWorkspace(self, ws_id: int) -> None:
        """Pin a workspace."""
        def fn():
            return self._call("workspace_pin", {"workspace_id": ws_id}, timeout=5.0)
        def done(resp):
            if resp.get("ok"):
                self.refreshWorkspaces()
        def err(msg):
            self.errorToast.emit(f"Pin error: {msg}")
        self._start_worker(fn, done, err)

    @Slot()
    def unpinWorkspace(self) -> None:
        """Unpin the currently pinned workspace."""
        def fn():
            return self._call("workspace_unpin", {}, timeout=5.0)
        def done(resp):
            if resp.get("ok"):
                self.refreshWorkspaces()
        def err(msg):
            self.errorToast.emit(f"Unpin error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(int)
    def previewWorkspaceEntities(self, ws_id: int) -> None:
        """Preview workspace entities in the preview pane."""
        def fn():
            return self._call("workspace_get", {"workspace_id": ws_id}, timeout=8.0)
        def done(resp):
            if not resp.get("ok"):
                return
            data = resp.get("data") or {}
            entities = data.get("entities") or []
            lines = [f"Workspace: {data.get('name', 'N/A')} (id={ws_id})", ""]
            for e in entities:
                eid = e.get("entity_id", "?")
                role = e.get("role", "")
                score = e.get("score", 0)
                lines.append(f"  [{role}] {eid} (score: {score:.2f})")
            self._set_preview("\n".join(lines))
        def err(msg):
            pass
        self._start_worker(fn, done, err)

    # ── Suggestion Feed Slots ──

    @Slot()
    def refreshSuggestionFeed(self) -> None:
        """Fetch suggestions from the coordinator via daemon RPC."""
        def fn():
            return self._call("coordinator_suggestions", {"limit": 20}, timeout=8.0)
        def done(resp):
            if not isinstance(resp, dict) or not resp.get("ok"):
                return
            
            update_ts = time.time()
            if update_ts < self._last_signal_ts["suggestions"]:
                self._log_ui_event("ui.signal_ignored", {"reason": "stale_poll", "dataset": "suggestions"})
                return
            self._last_signal_ts["suggestions"] = update_ts

            data = resp.get("data") or {}
            rows = data.get("suggestions") or data.get("rows") or []
            if isinstance(rows, list):
                # Phase 5: coalesce rapid suggestion updates
                self._suggestion_coalescer.schedule(rows)
                self.suggestionFeedChanged.emit()
        def err(msg):
            pass  # Silent fail for background poller
        self._start_worker(fn, done, err)

    @Slot(int)
    def dismissSuggestion(self, index: int) -> None:
        """Dismiss a suggestion from the feed and record feedback."""
        item = self._suggestion_feed_model.get_item_at(index)
        self._suggestion_feed_model.dismiss_at(index)
        self.suggestionFeedChanged.emit()
        self._log_ui_event("ui.suggestion_dismissed", {"type": item.suggestion_type if item else "unknown", "id": item.suggestion_id})
        # Record feedback asynchronously
        if item:
            def fn():
                return self._call("suggestion_feedback", {
                    "suggestion_id": item.suggestion_id,
                    "suggestion_type": item.suggestion_type,
                    "action": "dismissed",
                    "source_rule": item.source_rule,
                    "confidence_score": item.confidence_score,
                }, timeout=5.0)
            self._start_worker(fn, lambda r: None, lambda e: None)

    @Slot(int)
    def acceptSuggestion(self, index: int) -> None:
        """Accept a suggestion and record positive feedback."""
        item = self._suggestion_feed_model.get_item_at(index)
        if not item:
            return
        self._log_ui_event("ui.suggestion_accepted", {"type": item.suggestion_type})
        # Record feedback
        def fn():
            return self._call("suggestion_feedback", {
                "suggestion_id": item.suggestion_id,
                "suggestion_type": item.suggestion_type,
                "action": "accepted",
                "source_rule": item.source_rule,
                "confidence_score": item.confidence_score,
            }, timeout=5.0)
        self._start_worker(fn, lambda r: None, lambda e: None)
        # Execute the action based on suggestion type
        if item.suggestion_type in ("resume_workspace", "idle_workspace_resume",
                                     "remote_workspace_available") and getattr(item, 'workspace_id', 0):
            self.resumeWorkspace(item.workspace_id)
        else:
            # Route all generic/AI suggestions to the Intent Engine!
            if item.source_rule and item.source_rule.strip():
                query = item.source_rule.strip()
            else:
                query = f"Execute action for suggestion type '{item.suggestion_type}'. Context: {item.message}"
            
            # Also emit that we are planning it
            self.notificationTriggered.emit(f"Planning suggestion: {item.suggestion_type}...")
            self.createIntentPlan(query)

        # Remove from feed
        self._suggestion_feed_model.dismiss_at(index)
        self.suggestionFeedChanged.emit()

        if item.suggestion_type in ("resume_workspace", "idle_workspace_resume", "remote_workspace_available"):
            self.notificationTriggered.emit(f"Suggestion accepted: {item.suggestion_type}")

    @Slot(int)
    def snoozeSuggestion(self, index: int) -> None:
        """Snooze a suggestion (hide temporarily) and record feedback."""
        item = self._suggestion_feed_model.get_item_at(index)
        self._suggestion_feed_model.dismiss_at(index)
        self.suggestionFeedChanged.emit()
        # Record feedback
        if item:
            def fn():
                return self._call("suggestion_feedback", {
                    "suggestion_id": item.suggestion_id,
                    "suggestion_type": item.suggestion_type,
                    "action": "snoozed",
                    "source_rule": item.source_rule,
                    "confidence_score": item.confidence_score,
                }, timeout=5.0)
            self._start_worker(fn, lambda r: None, lambda e: None)

    # ── Intent / Plan Approval Slots ──

    @Slot()
    def commandSurfaceOpened(self) -> None:
        self._log_ui_event("ui.command_opened", {})

    @Slot(str)
    def submitCommand(self, query: str) -> None:
        q = self._sanitize_command_input(query)
        if not q:
            return
        self._log_ui_event("ui.command_submitted", {"query_len": len(q)})
        self.createIntentPlan(q)

    @Slot(str)
    def createIntentPlan(self, query: str) -> None:
        """Create a new intent plan and show it for approval."""
        q = self._sanitize_command_input(query)
        if not q:
            return
        self._set_status("Creating plan...")
        def fn():
            return self._call("intent_v1", {"text": q}, timeout=30.0)
        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(f"Plan creation failed: {resp.get('error', 'unknown')}")
                self._set_status("Plan failed")
                return
            data = resp.get("data") or {}
            plan_id = str(data.get("plan_id") or data.get("id") or "")
            route = str(data.get("route") or data.get("routing_mode") or "confirm")
            try:
                confidence = float(data.get("confidence") or 0.0)
            except Exception:
                confidence = 0.0
            self._log_ui_event("intent.parsed", {"plan_id": plan_id, "confidence": confidence, "routing_mode": route})
            self._log_ui_event("intent.plan_generated", {"plan_id": plan_id, "confidence": confidence, "routing_mode": route})
            self._pending_plan_id = plan_id
            self._pending_plan_data = data
            self.pendingPlanChanged.emit()
            # Populate the intent plan model
            self._intent_plan_model.set_items([data])
            self.intentPlansChanged.emit()
            self._log_ui_event("ui.plan_displayed", {"plan_id": plan_id, "confidence": confidence, "routing_mode": route})
            self._plan_display_cache[plan_id] = (confidence, route, ExecutionState.normalize(str(data.get("status") or "created")))
            self._set_status(f"Plan ready: {plan_id[:8]}…")
        def err(msg):
            self.errorToast.emit(f"Plan error: {msg}")
            self._set_status("Plan error")
        self._start_worker(fn, done, err)

    @Slot(str)
    def approvePlan(self, plan_id: str) -> None:
        """Approve a pending plan for execution."""
        pid = (plan_id or "").strip()
        if not pid:
            return
        self._set_status("Approving plan...")
        self._log_ui_event("ui.plan_approved", {"plan_id": pid})
        self._log_ui_event("ui.plan_confirmed", {"plan_id": pid})
        def fn():
            return self._call("preflight", {"plan_id": pid, "approve": True}, timeout=10.0)
        def done(resp):
            if resp.get("ok"):
                self._pending_plan_id = ""
                self._pending_plan_data = {}
                self.pendingPlanChanged.emit()
                self._intent_plan_model.clear()
                self.intentPlansChanged.emit()
                self._set_status("Plan approved")
                self.notificationTriggered.emit("✅ Plan approved and executing")
                self._log_ui_event("ui.execution_started", {"plan_id": pid})
            else:
                self.errorToast.emit(f"Approve failed: {resp.get('error', 'unknown')}")
                self._set_status("Approve failed")
        def err(msg):
            self.errorToast.emit(f"Approve error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(str)
    def rejectPlan(self, plan_id: str) -> None:
        """Reject a pending plan."""
        pid = (plan_id or "").strip()
        if not pid:
            return
        self._set_status("Rejecting plan...")
        self._log_ui_event("ui.plan_rejected", {"plan_id": pid})
        self._log_ui_event("ui.plan_cancelled", {"plan_id": pid})
        def fn():
            return self._call("preflight", {"plan_id": pid, "approve": False}, timeout=10.0)
        def done(resp):
            self._pending_plan_id = ""
            self._pending_plan_data = {}
            self.pendingPlanChanged.emit()
            self._intent_plan_model.clear()
            self.intentPlansChanged.emit()
            self._set_status("Plan rejected")
        def err(msg):
            self.errorToast.emit(f"Reject error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(str)
    def requestExplanation(self, target_id: str) -> None:
        """Trigger an explanation request for an action/suggestion."""
        tid = (target_id or "").strip()
        if not tid:
            return
        self._log_ui_event("ui.explain_requested", {"target_id": tid})
        explanation_text = ""
        for i in range(self._intent_plan_model.rowCount()):
            mi = self._intent_plan_model.index(i, 0)
            plan_id = str(self._intent_plan_model.data(mi, IntentPlanModel.PlanIdRole) or "")
            if plan_id == tid:
                explanation_text = str(self._intent_plan_model.data(mi, IntentPlanModel.ExplainRole) or "")
                break
        self._log_ui_event("ui.explain_rendered", {
            "target_id": tid,
            "has_explanation": bool(explanation_text.strip()),
        })

    @Slot(str, str)
    def rollbackPlanStep(self, plan_id: str, step_id: str) -> None:
        """Request a rollback for a specific plan step."""
        pid = (plan_id or "").strip()
        sid = (step_id or "").strip()
        if not pid or not sid:
            return
        self._set_status(f"Rolling back step {sid}...")
        self._log_ui_event("ui.rollback_requested", {"plan_id": pid, "step_id": sid})
        def fn():
            return self._call("plan_rollback_step", {"plan_id": pid, "step_id": sid}, timeout=15.0)
        def done(resp):
            if resp.get("ok"):
                self.notificationTriggered.emit(f"Step {sid} reversed.")
                self._log_ui_event("ui.rollback_completed", {"plan_id": pid, "step_id": sid})
                # We expect the state engine to push a D-Bus signal updating the step to "reverted"
            else:
                self.errorToast.emit(f"Rollback failed: {resp.get('error', 'unknown')}")
                self._log_ui_event("ui.rollback_failed", {"plan_id": pid, "step_id": sid})
        def err(msg):
            self.errorToast.emit(f"Rollback error: {msg}")
            self._log_ui_event("ui.rollback_failed", {"plan_id": pid, "step_id": sid, "error": msg})
        self._start_worker(fn, done, err)

    @Slot()
    def refreshPendingPlans(self) -> None:
        """Fetch recent plans from the daemon."""
        def fn():
            return self._call("plans_list", {"limit": 10}, timeout=8.0)
        def done(resp):
            if not isinstance(resp, dict) or not resp.get("ok"):
                return
            
            update_ts = time.time()
            if update_ts < self._last_signal_ts["plans"]:
                self._log_ui_event("ui.signal_ignored", {"reason": "stale_poll", "dataset": "plans"})
                return
            self._last_signal_ts["plans"] = update_ts

            data = resp.get("data") or {}
            rows = data.get("plans") or data.get("rows") or []
            if isinstance(rows, list):
                self._intent_plan_model.set_items(rows)
                self.intentPlansChanged.emit()
                for p in rows:
                    pid = str(p.get("id") or p.get("plan_id") or "")
                    if not pid:
                        continue
                    route = str(p.get("route") or p.get("routing_mode") or "confirm")
                    try:
                        confidence = float(p.get("confidence") or 0.0)
                    except Exception:
                        confidence = 0.0
                    plan_status = ExecutionState.normalize(str(p.get("status") or "created"))
                    display_key = (confidence, route, plan_status)
                    if self._plan_display_cache.get(pid) != display_key:
                        self._log_ui_event("ui.plan_displayed", {"plan_id": pid, "confidence": confidence, "routing_mode": route})
                        self._plan_display_cache[pid] = display_key
                    prev_plan_status = self._plan_status_cache.get(pid)
                    if prev_plan_status != plan_status and plan_status == ExecutionState.EXECUTING:
                        self._log_ui_event("ui.execution_started", {"plan_id": pid})
                    if prev_plan_status != plan_status and plan_status in (ExecutionState.COMPLETED, ExecutionState.FAILED, ExecutionState.REVERTED):
                        self._log_ui_event("ui.execution_finished", {"plan_id": pid, "status": plan_status})
                    self._plan_status_cache[pid] = plan_status
                    steps = p.get("steps") or p.get("steps_json") or []
                    if isinstance(steps, str):
                        try:
                            steps = json.loads(steps)
                        except Exception:
                            steps = []
                    if not isinstance(steps, list):
                        steps = []
                    step_cache = self._plan_step_status_cache.setdefault(pid, {})
                    for s in steps:
                        if not isinstance(s, dict):
                            continue
                        sid = str(s.get("id") or s.get("step_id") or "")
                        if not sid:
                            continue
                        s_status = ExecutionState.normalize(str(s.get("status") or "pending"))
                        if step_cache.get(sid) != s_status:
                            self._log_ui_event("ui.execution_step_updated", {"plan_id": pid, "step_id": sid, "status": s_status})
                        step_cache[sid] = s_status
                # Check if any pending plans
                for p in rows:
                    if p.get("status") in ("CREATED", "PENDING", "planned"):
                        self._pending_plan_id = str(p.get("id") or p.get("plan_id") or "")
                        self._pending_plan_data = p
                        self.pendingPlanChanged.emit()
                        break
                    elif p.get("status") in ("COMPLETED", "FAILED", "success", "failed"):
                        # If this plan was our pending plan, clear it
                        pid = str(p.get("id") or p.get("plan_id") or "")
                        succeeded = p.get("status") in ("COMPLETED", "success")

                        if pid and pid == self._assistant_pending_plan_id:
                            self._assistant_pending_plan_id = ""
                            self.assistantPendingPlanChanged.emit()
                            if succeeded:
                                self._assistant_append_message(
                                    sender="system",
                                    kind="system_action",
                                    text=f"Execution finished successfully: {pid}",
                                    plan_id=pid
                                )
                            else:
                                self._assistant_append_message(
                                    sender="system",
                                    kind="assistant",
                                    text="Action execution failed.",
                                    plan_id=pid
                                )

                        if pid and pid == self._pending_plan_id:
                            self._pending_plan_id = ""
                            self._pending_plan_data = {}
                            self.pendingPlanChanged.emit()
                            self._intent_plan_model.clear()
                            self.intentPlansChanged.emit()
                            
                            # Emit validation event
                            succeeded = p.get("status") in ("COMPLETED", "success")
                            self._log_ui_event("assistant.command_validated", {
                                "command": p.get("intent"),
                                "normalized_input": p.get("normalized_input", ""),
                                "classified_as": p.get("classified_as", "unknown"),
                                "plan_created": True,
                                "execution_attempted": True,
                                "execution_succeeded": succeeded,
                                "latency_ms": 0
                            })
                            
                            if not succeeded:
                                self.errorToast.emit("Action execution failed.")
                        break
        def err(msg):
            pass
        self._start_worker(fn, done, err)

    # ── Context Snapshot Slots ──

    @Slot()
    def refreshContextSnapshots(self) -> None:
        """Fetch recent context snapshots."""
        def fn():
            return self._call("context_snapshots", {"limit": 30}, timeout=8.0)
        def done(resp):
            if not isinstance(resp, dict) or not resp.get("ok"):
                return
            data = resp.get("data") or {}
            rows = data.get("snapshots") or data.get("rows") or []
            if isinstance(rows, list):
                # Phase 5: coalesce rapid snapshot updates
                self._context_snap_coalescer.schedule(rows)
                self.contextSnapshotsChanged.emit()
        def err(msg):
            pass  # Silent fail
        self._start_worker(fn, done, err)

    @Slot(int)
    def inspectSnapshot(self, snapshot_id: int) -> None:
        """Show a specific context snapshot in the preview pane."""
        def fn():
            return self._call("context_get", {"snapshot_id": snapshot_id}, timeout=8.0)
        def done(resp):
            if not resp.get("ok"):
                self.errorToast.emit(f"Snapshot {snapshot_id} not found")
                return
            data = resp.get("data") or {}
            lines = [
                f"Context Snapshot #{snapshot_id}",
                f"App: {data.get('active_app', 'N/A')}",
                f"Window: {data.get('active_window_title', 'N/A')}",
                f"Time: {data.get('ts', 'N/A')}",
                "",
                "─── Text Content ───",
                str(data.get("focused_text_snippet") or "(empty)")[:500],
            ]
            linked = (data.get("metadata") or {})
            if isinstance(linked, str):
                try:
                    linked = json.loads(linked)
                except Exception:
                    linked = {}
            if linked.get("resolved_path"):
                lines.append(f"\n─── Linked File ───\n{linked['resolved_path']}")
            self._set_preview("\n".join(lines))
        def err(msg):
            self.errorToast.emit(f"Snapshot error: {msg}")
        self._start_worker(fn, done, err)

    # ── Phase 10: Triage Properties & Slots ──

    @Property(QObject, notify=triageModelChanged, constant=False)
    def triageModel(self):
        return self._triage_model

    @Slot()
    def startTriageScan(self) -> None:
        """Trigger a triage scan via D-Bus bridge."""
        if not self._dbus_bridge:
            self.errorToast.emit("D-Bus bridge not available")
            return
        def fn():
            return self._dbus_bridge.start_triage_scan()
        def done(results):
            if isinstance(results, list) and results:
                ok_count = sum(1 for r in results if isinstance(r, dict) and r.get("ok"))
                self._set_status(f"Triage scan done: {ok_count} paths scanned")
                # Auto-refresh triage data after scan
                self.refreshTriageData()
            else:
                self._set_status("Triage scan: no results")
        def err(msg):
            self.errorToast.emit(f"Triage scan error: {msg}")
        self._start_worker(fn, done, err)

    @Slot()
    def refreshTriageData(self) -> None:
        """Fetch cleanup suggestions and populate the triage model."""
        if not self._dbus_bridge:
            return
        def fn():
            suggestions = self._dbus_bridge.get_cleanup_suggestions()
            actions = self._dbus_bridge.list_triage_actions(20, "executed")
            items = []
            for s in (suggestions or []):
                items.append({
                    "type": s.get("type", "suggestion"),
                    "message": s.get("message", ""),
                    "size": (s.get("data") or {}).get("waste_bytes", 0),
                    "detail": str((s.get("data") or {}).get("count", "")),
                })
            for a in (actions or []):
                items.append({
                    "type": "action",
                    "path": a.get("source_path", ""),
                    "message": f"{a.get('action_type', '')} → {os.path.basename(a.get('source_path', ''))}",
                    "id": a.get("id", 0),
                    "status": a.get("status", ""),
                })
            return items
        def done(items):
            if isinstance(items, list):
                self._triage_model.set_items(items)
                self.triageModelChanged.emit()
        def err(msg):
            pass  # Silent
        self._start_worker(fn, done, err)

    @Slot(str, str)
    def resolveDuplicates(self, group_json: str, strategy: str) -> None:
        """Resolve a duplicate group via D-Bus."""
        if not self._dbus_bridge:
            self.errorToast.emit("D-Bus bridge not available")
            return
        def fn():
            import json as _json
            group = _json.loads(group_json) if group_json else []
            return self._dbus_bridge.resolve_duplicates(group, strategy or "keep_newest")
        def done(result):
            if isinstance(result, dict):
                if result.get("ok"):
                    self._set_status(f"Resolved duplicates: kept {os.path.basename(result.get('kept', ''))}")
                    self.refreshTriageData()
                else:
                    self.errorToast.emit(result.get("error", "Dedup failed"))
        def err(msg):
            self.errorToast.emit(f"Dedup error: {msg}")
        self._start_worker(fn, done, err)

    @Slot(int)
    def undoTriageAction(self, action_id: int) -> None:
        """Undo a triage action via D-Bus."""
        if not self._dbus_bridge:
            self.errorToast.emit("D-Bus bridge not available")
            return
        def fn():
            return self._dbus_bridge.undo_triage_action(action_id)
        def done(result):
            if isinstance(result, dict):
                if result.get("ok"):
                    self._set_status(f"Undone action #{action_id}")
                    self.refreshTriageData()
                else:
                    self.errorToast.emit(result.get("error", "Undo failed"))
        def err(msg):
            self.errorToast.emit(f"Undo error: {msg}")
        self._start_worker(fn, done, err)

    # ── Phase 6 Hardening: Semantic Layer Integration ──

    @Slot(str, int, result=str)
    def semanticRelatedFiles(self, file_path: str, limit: int = 10) -> str:
        """Get files semantically related to a given file.

        Safe: returns empty JSON array on any failure.
        Never blocks the UI or crashes.
        """
        try:
            if not self._dbus_bridge:
                return "[]"
            bus = self._dbus_bridge._bus
            if not bus:
                return "[]"
            # Try to call the semantic service via D-Bus
            try:
                sem_srv = bus.get("org.anion.v1.Semantic")
                return sem_srv.PivotSearch(file_path, limit)
            except Exception:
                return "[]"
        except Exception:
            return "[]"

    @Slot(int, result=str)
    def semanticContextFiles(self, limit: int = 10) -> str:
        """Get files related to the current workspace context.

        Safe: returns empty JSON array on any failure.
        """
        try:
            ws_id = self._active_workspace_id
            if not ws_id or not self._dbus_bridge:
                return "[]"
            bus = self._dbus_bridge._bus
            if not bus:
                return "[]"
            try:
                sem_srv = bus.get("org.anion.v1.Semantic")
                return sem_srv.ContextualSearch(ws_id, limit)
            except Exception:
                return "[]"
        except Exception:
            return "[]"

    @Slot(str, int, result=str)
    def semanticSearch(self, query: str, limit: int = 10) -> str:
        """Semantic search for files matching a query.

        Safe: returns empty JSON array on any failure.
        """
        try:
            if not query or not self._dbus_bridge:
                return "[]"
            bus = self._dbus_bridge._bus
            if not bus:
                return "[]"
            try:
                sem_srv = bus.get("org.anion.v1.Semantic")
                return sem_srv.SemanticSearch(query, limit)
            except Exception:
                return "[]"
        except Exception:
            return "[]"

    # ══════════════════════════════════════════════════════════════
    # Phase M: Model Hub — Properties, Slots & Helpers
    # ══════════════════════════════════════════════════════════════

    @Property('QVariantList', notify=modelHubChanged)
    def modelHubFilteredList(self):
        return self._model_hub_filtered

    @Property('QVariantList', notify=modelHubChanged)
    def modelHubInstalledList(self):
        return self._model_hub_installed

    @Property('QVariantList', notify=modelHubChanged)
    def modelHubRolesList(self):
        return self._model_hub_roles

    @Property('QVariantList', notify=modelHubChanged)
    def modelHubInstalledNames(self):
        return self._model_hub_installed_names

    @Property(str, notify=modelHubChanged)
    def modelHubHardwareInfo(self):
        return self._model_hub_hardware_info

    @Property(str, notify=modelHubChanged)
    def modelHubTestOutput(self):
        return self._model_hub_test_output

    @Property(str, notify=modelHubChanged)
    def modelHubTestLatency(self):
        return self._model_hub_test_latency

    @Slot()
    def refreshModelHub(self):
        if not self._model_hub:
            return
        def fn():
            self._model_hub.fetch_installed_models()
            models = self._model_hub.get_available_models()
            roles = self._model_hub.get_roles()
            hw = self._model_hub.get_hardware_info()
            role_defs = self._model_hub.get_role_definitions()
            return {"models": models, "roles": roles, "hw": hw, "role_defs": role_defs}
        def done(data):
            self._apply_model_hub_data(data)
        def err(msg):
            print(f"[ModelHub] Refresh error: {msg}")
        self._start_worker(fn, done, err)

    @Slot()
    def refreshModelHubLibrary(self):
        """Fetch latest models from Ollama library (web), then refresh."""
        if not self._model_hub:
            return
        self._set_system_activity("Syncing Ollama library…")
        def fn():
            count = self._model_hub.refresh_library(force=True)
            self._model_hub.fetch_installed_models()
            models = self._model_hub.get_available_models()
            roles = self._model_hub.get_roles()
            hw = self._model_hub.get_hardware_info()
            role_defs = self._model_hub.get_role_definitions()
            return {"models": models, "roles": roles, "hw": hw, "role_defs": role_defs, "lib_count": count}
        def done(data):
            self._set_system_activity("")
            lib_count = data.pop("lib_count", 0)
            self._apply_model_hub_data(data)
            self.notificationTriggered.emit(f"✓ Synced {lib_count} models from Ollama library")
        def err(msg):
            self._set_system_activity("")
            print(f"[ModelHub] Library sync error: {msg}")
        self._start_worker(fn, done, err)

    @Property(str, notify=modelHubChanged)
    def modelHubLibraryAge(self):
        if not self._model_hub:
            return "Never synced"
        age = self._model_hub.get_library_age_hours()
        if age < 0:
            return "Never synced"
        if age < 1:
            return "Synced just now"
        if age < 24:
            return f"Synced {int(age)}h ago"
        return f"Synced {int(age / 24)}d ago"

    def _apply_model_hub_data(self, data):
        models = data.get("models", [])
        roles = data.get("roles", {})
        hw = data.get("hw", {})
        role_defs = data.get("role_defs", {})
        installed = [m for m in models if m.get("installed")]
        installed_names = [m.get("id", "") for m in installed]
        roles_list = []
        for role_key, role_def in role_defs.items():
            assigned = roles.get(role_key, "")
            suggested = ""
            for m in models:
                if role_key in m.get("recommended_roles", []) and m.get("installed"):
                    suggested = m.get("id", "")
                    break
            if not suggested:
                for m in models:
                    if role_key in m.get("recommended_roles", []):
                        suggested = m.get("id", "") + " (not installed)"
                        break
            roles_list.append({
                "role_key": role_key,
                "name": role_def.get("name", role_key),
                "description": role_def.get("description", ""),
                "icon": role_def.get("icon", "⚙"),
                "assigned_model": assigned,
                "suggested_model": suggested,
            })
        ram_gb = hw.get("ram_gb", 0)
        avail_gb = hw.get("ram_available_gb", 0)
        cpu_count = hw.get("_count", 0)
        hw_str = f"{ram_gb}GB RAM · {avail_gb:.1f}GB free · {cpu_count} cores"
        self._model_hub_filtered = models
        self._model_hub_installed = installed
        self._model_hub_installed_names = installed_names
        self._model_hub_roles = roles_list
        self._model_hub_hardware_info = hw_str
        self.modelHubChanged.emit()

    @Slot(str, str, str)
    def filterModelHub(self, search, filter_tag, sort_mode):
        if not self._model_hub:
            return
        def fn():
            models = self._model_hub.get_available_models()
            sl = (search or "").strip().lower()
            filt = (filter_tag or "all").strip().lower()
            result = []
            for m in models:
                if sl:
                    haystack = (m.get("display_name","")+" "+m.get("id","")+" "+m.get("family","")+" "+" ".join(m.get("purpose_tags",[]))).lower()
                    if sl not in haystack:
                        continue
                if filt == "installed" and not m.get("installed"):
                    continue
                if filt == "not_installed" and m.get("installed"):
                    continue
                if filt == "recommended" and m.get("hw_recommendation") != "recommended":
                    continue
                if filt in ("chat","code","embeddings","vision","fast") and filt not in m.get("purpose_tags",[]):
                    continue
                if filt in ("small","medium","large") and m.get("category") != filt:
                    continue
                result.append(m)
            sb = (sort_mode or "recommended").lower()
            if sb == "alphabetical":
                result.sort(key=lambda x: x.get("display_name","").lower())
            elif sb == "smallest":
                result.sort(key=lambda x: x.get("approximate_size_gb",99))
            elif sb == "largest":
                result.sort(key=lambda x: x.get("approximate_size_gb",0), reverse=True)
            else:
                result.sort(key=lambda x: -(100*(x.get("hw_recommendation")=="recommended")+50*x.get("installed",False)+25*x.get("is_active",False)-50*(x.get("hw_recommendation")=="heavy")))
            return result
        def done(filtered):
            self._model_hub_filtered = filtered
            self.modelHubChanged.emit()
        self._start_worker(fn, done, lambda m: None)

    @Slot(str)
    def installHubModel(self, model_id):
        if not self._model_hub:
            return
        self._set_system_activity(f"Installing {model_id}…")
        result = self._model_hub.install_model(model_id)
        if not result.get("ok"):
            self.errorToast.emit(result.get("error", "Install failed"))
        self.refreshModelHub()

    @Slot(str)
    def deleteHubModel(self, model_id):
        if not self._model_hub:
            return
        result = self._model_hub.delete_model(model_id)
        if not result.get("ok"):
            self.errorToast.emit(result.get("error", "Delete failed"))
        else:
            roles = result.get("warning_roles", [])
            if roles:
                self.notificationTriggered.emit(f"⚠ Model was assigned to: {', '.join(roles)}. Roles cleared.")
        self.refreshModelHub()

    @Slot(str, str)
    def assignHubModelRole(self, role, model_id):
        if not self._model_hub:
            return
        result = self._model_hub.assign_role(role, model_id)
        if result.get("warning"):
            self.notificationTriggered.emit(f"⚠ {result['warning']}")
        self.refreshModelHub()

    @Slot(str)
    def clearHubModelRole(self, role):
        if not self._model_hub:
            return
        self._model_hub.clear_role(role)
        self.refreshModelHub()

    @Slot()
    def restoreDefaultRoles(self):
        if not self._model_hub:
            return
        self._model_hub.restore_defaults()
        self.notificationTriggered.emit("✓ Default role assignments restored")
        self.refreshModelHub()

    @Slot(str)
    def showRoleAssignDialog(self, model_id):
        if not self._model_hub:
            return
        entry = self._model_hub._find_registry_entry(model_id)
        if entry and entry.get("recommended_roles"):
            best_role = entry["recommended_roles"][0]
            self.assignHubModelRole(best_role, model_id)
            from model_hub import ROLE_DEFINITIONS as RD
            role_name = RD.get(best_role, {}).get("name", best_role)
            self.notificationTriggered.emit(f"✓ Set {entry.get('display_name', model_id)} as {role_name}")

    @Slot(str, str)
    def testHubModel(self, model_id, prompt):
        if not self._model_hub:
            self.modelHubTestResultReady.emit("Model Hub not available")
            return
        self._model_hub_test_output = ""
        self._model_hub_test_latency = ""
        self.modelHubChanged.emit()
        def fn():
            return self._model_hub.test_model(model_id, prompt)
        def done(result):
            if result.get("ok"):
                self._model_hub_test_output = result.get("output", "")
                self._model_hub_test_latency = f"{result.get('latency_ms', 0)}ms"
            else:
                self._model_hub_test_output = f"Error: {result.get('error', 'Unknown')}"
                self._model_hub_test_latency = ""
            self.modelHubChanged.emit()
            self.modelHubTestResultReady.emit(self._model_hub_test_output)
        def err(msg):
            self._model_hub_test_output = f"Error: {msg}"
            self.modelHubChanged.emit()
            self.modelHubTestResultReady.emit(self._model_hub_test_output)
        self._start_worker(fn, done, err)

    def _on_model_hub_progress(self, model_id, progress_text):
        self._set_system_activity(f"{model_id}: {progress_text}")

    def _on_model_hub_action_done(self, model_id, action, success, message):
        self._set_system_activity("")
        if success:
            self.notificationTriggered.emit(f"✓ {model_id}: {message}")
        else:
            self.errorToast.emit(f"{model_id}: {message}")
        self.modelHubActionFinished.emit(model_id, action, success, message)
        QTimer.singleShot(500, self.refreshModelHub)
