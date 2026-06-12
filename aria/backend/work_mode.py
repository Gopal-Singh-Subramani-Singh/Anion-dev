"""Background work mode for ARIA.

When the user asks for a long-running operation (research, build a site,
deep analysis), we don't want to block the voice loop. ``WorkModeManager``
runs a coroutine asynchronously and broadcasts progress over the WebSocket.

Each task gets a short id (``id``), a status (``queued|running|done|error``),
and incremental log entries. The voice pipeline stays responsive because
these tasks live on the asyncio event loop, not in the request path.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("aria.work")


# Sink callback receives a dict-shaped event ready to send over the WebSocket.
ProgressSink = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class WorkTask:
    id: str
    label: str
    status: str = "queued"  # queued | running | done | error
    started_at: float = 0.0
    finished_at: float = 0.0
    result: Any = None
    error: str | None = None
    log_lines: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "error": self.error,
            "log": list(self.log_lines),
        }


class WorkModeManager:
    """Manages background tasks. One instance per server process."""

    def __init__(self) -> None:
        self._tasks: dict[str, WorkTask] = {}
        self._futures: dict[str, asyncio.Task] = {}
        self._sinks: list[ProgressSink] = []

    # ── sinks (broadcast hooks) ────────────────────────────────────────────

    def add_sink(self, sink: ProgressSink) -> None:
        self._sinks.append(sink)

    def remove_sink(self, sink: ProgressSink) -> None:
        try:
            self._sinks.remove(sink)
        except ValueError:
            pass

    async def _broadcast(self, event: dict[str, Any]) -> None:
        for sink in list(self._sinks):
            try:
                await sink(event)
            except Exception as err:
                log.warning("work_mode sink failed: %s", err)

    # ── task lifecycle ─────────────────────────────────────────────────────

    def submit(
        self,
        label: str,
        runner: Callable[[WorkTask], Awaitable[Any]],
    ) -> WorkTask:
        """Schedule ``runner(task)`` and return the WorkTask handle."""
        task = WorkTask(id=uuid.uuid4().hex[:8], label=label)
        self._tasks[task.id] = task
        self._futures[task.id] = asyncio.create_task(self._run(task, runner))
        return task

    async def _run(self, task: WorkTask,
                   runner: Callable[[WorkTask], Awaitable[Any]]) -> None:
        task.status = "running"
        task.started_at = time.time()
        await self._broadcast({"type": "work_started", "task": task.to_dict()})
        try:
            result = await runner(task)
            task.result = result
            task.status = "done"
        except asyncio.CancelledError:
            task.status = "error"
            task.error = "cancelled"
            raise
        except Exception as err:
            log.exception("work task %s failed", task.id)
            task.status = "error"
            task.error = f"{err.__class__.__name__}: {err}"
        finally:
            task.finished_at = time.time()
            await self._broadcast({"type": "work_finished", "task": task.to_dict()})

    async def append_log(self, task: WorkTask, line: str) -> None:
        line = (line or "").strip()
        if not line:
            return
        task.log_lines.append(line)
        await self._broadcast({
            "type": "work_log",
            "task_id": task.id,
            "line": line,
        })

    # ── inspection ─────────────────────────────────────────────────────────

    def get(self, task_id: str) -> WorkTask | None:
        return self._tasks.get(task_id)

    def list_all(self, statuses: Iterable[str] | None = None) -> list[WorkTask]:
        if statuses is None:
            return list(self._tasks.values())
        wanted = set(statuses)
        return [t for t in self._tasks.values() if t.status in wanted]

    async def cancel(self, task_id: str) -> bool:
        fut = self._futures.get(task_id)
        if fut is None or fut.done():
            return False
        fut.cancel()
        return True

    async def shutdown(self) -> None:
        for fut in list(self._futures.values()):
            if not fut.done():
                fut.cancel()
        for fut in list(self._futures.values()):
            try:
                await fut
            except (asyncio.CancelledError, Exception):
                pass


_manager: WorkModeManager | None = None


def get_work_mode() -> WorkModeManager:
    global _manager
    if _manager is None:
        _manager = WorkModeManager()
    return _manager


async def shutdown_work_mode() -> None:
    global _manager
    if _manager is not None:
        await _manager.shutdown()
        _manager = None
