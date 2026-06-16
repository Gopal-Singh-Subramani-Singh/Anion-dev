"""
common.py — Shared primitives for the Phase TEST harness.

Defines:
* `Severity` and `Status` enums understood by every test.
* `TestResult` — the single canonical outcome record produced by every
  check the harness runs.
* `HarnessContext` — runtime configuration (paths, ports, mode, isolation
  root) shared by every module.
* HTTP / daemon helpers that gracefully degrade rather than crash.
* Filesystem helpers for the isolated test root.

Every test module in `system.testing` imports from here so behaviour stays
consistent across the harness.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import enum
import json
import logging
import os
import socket
import sys
import time
import typing as _t
import urllib.error
import urllib.request

# ── Logging ────────────────────────────────────────────────────────────────
LOG = logging.getLogger("anion.testing")
if not LOG.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    LOG.addHandler(_h)
    LOG.setLevel(os.environ.get("ANION_TEST_LOG", "INFO").upper())

# ── Repo locations ─────────────────────────────────────────────────────────
HERE = os.path.abspath(os.path.dirname(__file__))
SYSTEM_DIR = os.path.abspath(os.path.join(HERE, ".."))
REPO_ROOT = os.path.abspath(os.path.join(SYSTEM_DIR, ".."))
UI_SHELL_DIR = os.path.join(REPO_ROOT, "ui", "anion-shell")

# Ensure system/ is importable so the harness can reuse engines like
# `anion_truth_guard` without polluting sys.path elsewhere.
for _p in (SYSTEM_DIR, REPO_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


# ── Enums ─────────────────────────────────────────────────────────────────
class Severity(str, enum.Enum):
    """Criticality level used by the registry and report generator."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class Status(str, enum.Enum):
    """Outcome of a single test."""

    PASS = "pass"
    FAIL = "fail"
    DEGRADED = "degraded"
    SKIPPED = "skipped"
    ERROR = "error"
    BLOCKED = "blocked"


# ── Test result ────────────────────────────────────────────────────────────
@dataclasses.dataclass
class TestResult:
    """Canonical record produced by every check in the harness."""

    test_id: str
    feature: str
    status: Status
    severity: Severity = Severity.MEDIUM
    summary: str = ""
    details: dict[str, _t.Any] = dataclasses.field(default_factory=dict)
    duration_ms: float = 0.0
    started_at: str = dataclasses.field(default_factory=lambda: _utc_now())
    tags: list[str] = dataclasses.field(default_factory=list)

    # ── Convenience constructors ──────────────────────────────────────
    @classmethod
    def pass_(cls, test_id: str, feature: str, summary: str = "ok",
              severity: Severity = Severity.MEDIUM, **kw) -> TestResult:
        return cls(test_id=test_id, feature=feature, status=Status.PASS,
                   severity=severity, summary=summary, **kw)

    @classmethod
    def fail(cls, test_id: str, feature: str, summary: str,
             severity: Severity = Severity.HIGH, **kw) -> TestResult:
        return cls(test_id=test_id, feature=feature, status=Status.FAIL,
                   severity=severity, summary=summary, **kw)

    @classmethod
    def degraded(cls, test_id: str, feature: str, summary: str,
                 severity: Severity = Severity.MEDIUM, **kw) -> TestResult:
        return cls(test_id=test_id, feature=feature, status=Status.DEGRADED,
                   severity=severity, summary=summary, **kw)

    @classmethod
    def skipped(cls, test_id: str, feature: str, reason: str,
                severity: Severity = Severity.LOW, **kw) -> TestResult:
        return cls(test_id=test_id, feature=feature, status=Status.SKIPPED,
                   severity=severity, summary=reason, **kw)

    @classmethod
    def error(cls, test_id: str, feature: str, exc: BaseException,
              severity: Severity = Severity.HIGH, **kw) -> TestResult:
        return cls(test_id=test_id, feature=feature, status=Status.ERROR,
                   severity=severity,
                   summary=f"{type(exc).__name__}: {exc}", **kw)

    def to_dict(self) -> dict[str, _t.Any]:
        d = dataclasses.asdict(self)
        d["status"] = self.status.value
        d["severity"] = self.severity.value
        return d


# ── Harness context ────────────────────────────────────────────────────────
@dataclasses.dataclass
class HarnessContext:
    """Runtime configuration available to every check."""

    test_root: str
    bridge_url: str
    daemon_sock: str
    ollama_url: str
    ui_mode: str = "production"
    quick_mode: bool = False
    online: bool = True
    started_at: str = dataclasses.field(default_factory=lambda: _utc_now())

    @classmethod
    def from_env(cls, *, quick: bool = False) -> HarnessContext:
        ts = _dt.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        root = os.environ.get(
            "ANION_TEST_ROOT",
            os.path.expanduser(f"~/.anion/test_runs/{ts}"),
        )
        os.makedirs(root, exist_ok=True)

        # Tolerate either bridge port: 9120 (default) or 8080 (anion_doctor).
        bridge_port = os.environ.get("ANION_HTTP_PORT", "9120")
        bridge_url = os.environ.get(
            "ANION_BRIDGE_URL",
            f"http://127.0.0.1:{bridge_port}",
        )
        daemon_sock = os.path.expanduser(
            os.environ.get("ANIOND_SOCK", "~/.anion/aniond.sock")
        )
        ollama_url = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")

        ui_mode_path = os.path.expanduser("~/.anion/ui_mode.json")
        ui_mode = "production"
        try:
            if os.path.exists(ui_mode_path):
                with open(ui_mode_path, encoding="utf-8") as f:
                    ui_mode = json.load(f).get("ui_mode", "production")
        except Exception:
            pass

        os.environ.setdefault("ANION_TEST_MODE", "1")
        os.environ.setdefault("ANION_TEST_ROOT", root)

        return cls(
            test_root=root,
            bridge_url=bridge_url,
            daemon_sock=daemon_sock,
            ollama_url=ollama_url,
            ui_mode=ui_mode,
            quick_mode=quick,
        )

    @property
    def report_dir(self) -> str:
        d = os.path.join(self.test_root, "reports")
        os.makedirs(d, exist_ok=True)
        return d

    @property
    def artifact_dir(self) -> str:
        d = os.path.join(self.test_root, "artifacts")
        os.makedirs(d, exist_ok=True)
        return d


# ── HTTP helpers ───────────────────────────────────────────────────────────
def http_get(
    url: str,
    *,
    timeout: float = 4.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, _t.Any | None]:
    """Return (status, raw, parsed_json_or_None). Never raises."""
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec - localhost
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = None
            return status, raw, parsed
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
        except Exception:
            raw = ""
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = None
        return e.code, raw, parsed
    except (TimeoutError, urllib.error.URLError, OSError, ConnectionError) as e:
        return 0, f"{type(e).__name__}: {e}", None


def http_post_json(
    url: str,
    payload: dict[str, _t.Any] | None = None,
    *,
    timeout: float = 6.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, _t.Any | None]:
    """POST JSON. Never raises."""
    body = json.dumps(payload or {}).encode("utf-8")
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec - localhost
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = None
            return resp.status, raw, parsed
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
        except Exception:
            raw = ""
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = None
        return e.code, raw, parsed
    except (TimeoutError, urllib.error.URLError, OSError, ConnectionError) as e:
        return 0, f"{type(e).__name__}: {e}", None


def daemon_call(
    op: str,
    payload: dict[str, _t.Any] | None = None,
    *,
    sock_path: str,
    timeout: float = 4.0,
) -> dict[str, _t.Any]:
    """
    Call aniond via UNIX socket. Returns a dict; on transport failure returns
    {'ok': False, 'error': '<reason>', 'transport_error': True}.
    """
    if not sock_path or not os.path.exists(sock_path):
        return {
            "ok": False,
            "transport_error": True,
            "error": f"socket missing: {sock_path}",
        }
    req = {"op": op, "payload": payload or {}}
    raw = json.dumps(req, ensure_ascii=False).encode("utf-8")
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(sock_path)
        s.sendall(raw)
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        if not buf:
            return {"ok": False, "transport_error": True, "error": "empty response"}
        try:
            return json.loads(buf.decode("utf-8"))
        except json.JSONDecodeError as e:
            return {
                "ok": False,
                "transport_error": True,
                "error": f"non-json response: {e}",
            }
    except (TimeoutError, OSError, ConnectionError) as e:
        return {
            "ok": False,
            "transport_error": True,
            "error": f"{type(e).__name__}: {e}",
        }


# ── Time helpers ──────────────────────────────────────────────────────────
def _utc_now() -> str:
    return _dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


class StopWatch:
    """`with StopWatch() as sw: ...; sw.ms` → elapsed milliseconds.

    `sw.ms` is also readable *inside* the block (returns elapsed-so-far);
    on `__exit__` it is frozen to the final elapsed value.
    """

    def __enter__(self) -> StopWatch:
        self._t0 = time.perf_counter()
        self._frozen: float | None = None
        return self

    def __exit__(self, *exc) -> None:
        self._frozen = (time.perf_counter() - self._t0) * 1000.0

    @property
    def ms(self) -> float:
        if self._frozen is not None:
            return self._frozen
        return (time.perf_counter() - self._t0) * 1000.0


def safe_call(fn: _t.Callable[..., _t.Any], *a, default: _t.Any = None,
              **kw) -> _t.Any:
    """Call `fn`, swallow exceptions, return `default` on error."""
    try:
        return fn(*a, **kw)
    except Exception as e:  # pragma: no cover - by design
        LOG.debug("safe_call(%s) failed: %s", getattr(fn, "__name__", fn), e)
        return default


def unwrap(parsed: _t.Any) -> _t.Any:
    """
    The Anion HTTP bridge wraps every JSON response in
    ``{"ok": true, "data": <payload>}`` (or ``{"ok": false, ...}`` on error).
    Tests want the inner payload. This helper returns the inner ``data``
    when the wrapper is present, otherwise the value unchanged.
    """
    if isinstance(parsed, dict) and "ok" in parsed and "data" in parsed:
        return parsed["data"]
    return parsed


__all__ = [
    "HARNESS_VERSION",
    "HERE",
    "SYSTEM_DIR",
    "REPO_ROOT",
    "UI_SHELL_DIR",
    "Severity",
    "Status",
    "TestResult",
    "HarnessContext",
    "http_get",
    "http_post_json",
    "daemon_call",
    "StopWatch",
    "safe_call",
    "unwrap",
    "LOG",
]

from . import HARNESS_VERSION  # noqa: E402  (re-export)
