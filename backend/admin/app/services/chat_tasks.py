"""In-memory background task registry for the NLP chat pipeline.

``POST /api/v1/client/chat`` returns immediately with a ``task_id``; the real
pipeline (LLM routing + MCP execution + summary) runs in a background task so
the HTTP request is not held open while DB queries and other-service calls
happen. Callers poll ``GET /api/v1/client/chat/{task_id}`` until the task is
``done`` or ``error``.

State is in-memory (single uvicorn process) and reset on restart — acceptable
for chat replies. Completed tasks are evicted after ``_TTL`` seconds.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

_TTL = 600.0  # seconds after the last update a task may be kept
_TASKS: dict[str, "ChatTask"] = {}
_TASKS_LOCK = asyncio.Lock()


class ChatTask:
    def __init__(self, task_id: str, owner_id: int | None = None):
        self.task_id = task_id
        self.owner_id = owner_id
        self.status = "queued"  # queued | running | done | error
        self.reply: str | None = None
        self.tool_calls: list[dict[str, Any]] | None = None
        self.tool_results: list[str] | None = None
        self.tool_call: dict[str, Any] | None = None
        self.tool_result: str | None = None
        self.suggested_connection: str | None = None
        self.error: str | None = None
        self.created_at = time.time()
        self.updated_at = time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "reply": self.reply,
            "tool_calls": self.tool_calls,
            "tool_results": self.tool_results,
            "tool_call": self.tool_call,
            "tool_result": self.tool_result,
            "suggested_connection": self.suggested_connection,
            "error": self.error,
        }

def _cleanup(now: float) -> None:
    dead = [tid for tid, t in _TASKS.items() if now - t.updated_at > _TTL]
    for tid in dead:
        _TASKS.pop(tid, None)


async def submit(run: Callable[[], Awaitable[dict[str, Any]]], owner_id: int | None = None, trace_id: str | None = None) -> ChatTask:
    """Register a background task. ``run`` is a callable returning the coroutine
    that performs the actual chat work (with its own DB session).
    ``owner_id`` is the client_credential_id that owns this task.
    ``trace_id`` (default a fresh uuid) becomes the task id and the log
    correlation key for the whole query flow (input → planner → LLM → MCP →
    response). Pass the same value into ``nlp_chat`` so every downstream module
    logs under one id."""
    _cleanup(time.time())
    task = ChatTask(trace_id or uuid.uuid4().hex, owner_id=owner_id)
    async with _TASKS_LOCK:
        _TASKS[task.task_id] = task
    asyncio.create_task(_execute(task, run()))
    logger.info("chat task %s queued (owner=%s)", task.task_id, owner_id)
    return task


async def _execute(task: ChatTask, coro: Awaitable[dict[str, Any]]) -> None:
    task.status = "running"
    try:
        result = await coro
        task.status = "done"
        task.reply = result.get("reply")
        task.tool_calls = result.get("tool_calls")
        task.tool_results = result.get("tool_results")
        task.tool_call = result.get("tool_call")
        task.tool_result = result.get("tool_result")
        task.suggested_connection = result.get("suggested_connection")
        logger.info("chat task %s done", task.task_id)
    except Exception as e:  # noqa: BLE001
        task.status = "error"
        task.error = str(e)
        logger.exception("chat task %s failed", task.task_id)
    finally:
        task.updated_at = time.time()


def get(task_id: str, owner_id: int | None = None) -> ChatTask | None:
    """Retrieve a task. If ``owner_id`` is provided, only returns the task if
    it belongs to that client (multi-tenant isolation)."""
    _cleanup(time.time())
    task = _TASKS.get(task_id)
    if task and owner_id is not None and task.owner_id != owner_id:
        return None
    return task