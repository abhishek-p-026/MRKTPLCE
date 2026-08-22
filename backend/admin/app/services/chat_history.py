"""Persistent chat history for the client gateway (data plane).

The NLP chat *task* registry in ``backend/admin/app/services/chat_tasks.py`` is
in-memory and short-lived (600 s TTL, wiped on restart). This module is the
durable record: every user / assistant / error message is stored per client
credential on ``agent_client.db`` (``chat_threads`` + ``chat_messages``), so a
client can read back full conversations and resume a thread by ``thread_id``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage, ChatThread

logger = logging.getLogger(__name__)

VALID_ROLES = ("user", "assistant", "error")


class ChatHistoryError(Exception):
    """Raised for unknown/foreign thread access, invalid roles, etc."""


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


async def get_or_create_thread(
    client_db: AsyncSession,
    client_credential_id: int,
    thread_id: str | None = None,
    title: str = "",
) -> str:
    """Return the existing thread id, or create a fresh one for this client.

    If ``thread_id`` is given it must belong to ``client_credential_id`` — a
    foreign id is rejected (tenant isolation), not silently reused.
    """
    if thread_id:
        result = await client_db.execute(
            select(ChatThread).where(
                ChatThread.thread_id == thread_id,
                ChatThread.client_credential_id == client_credential_id,
            )
        )
        if result.scalar_one_or_none() is None:
            raise ChatHistoryError("Thread not found or does not belong to this client")
        return thread_id

    new_id = uuid.uuid4().hex
    client_db.add(
        ChatThread(
            thread_id=new_id,
            client_credential_id=client_credential_id,
            title=(title or "")[:255],
        )
    )
    await client_db.commit()
    return new_id


async def add_message(
    client_db: AsyncSession,
    client_credential_id: int,
    thread_id: str,
    role: str,
    content: str,
    tool_calls: list | None = None,
    tool_results: list | None = None,
    suggested_connection: str | None = None,
) -> ChatMessage:
    """Persist one message and bump the thread's last-activity timestamp.

    The thread title is auto-derived from the first user message when empty.
    """
    if role not in VALID_ROLES:
        raise ChatHistoryError(f"Invalid message role: {role!r}")

    message = ChatMessage(
        thread_id=thread_id,
        client_credential_id=client_credential_id,
        role=role,
        content=content or "",
        tool_calls=tool_calls or [],
        tool_results=tool_results or [],
        suggested_connection=suggested_connection,
    )
    client_db.add(message)

    result = await client_db.execute(
        select(ChatThread).where(
            ChatThread.thread_id == thread_id,
            ChatThread.client_credential_id == client_credential_id,
        )
    )
    thread = result.scalar_one_or_none()
    if thread is None:
        await client_db.rollback()
        raise ChatHistoryError("Thread not found or does not belong to this client")
    thread.updated_at = datetime.now(timezone.utc)
    if not thread.title and role == "user" and content:
        thread.title = content[:255]

    await client_db.commit()
    await client_db.refresh(message)
    return message


async def list_threads(
    client_db: AsyncSession,
    client_credential_id: int,
) -> list[dict[str, Any]]:
    """List this client's threads, newest-activity first, with counts + preview."""
    result = await client_db.execute(
        select(ChatThread)
        .where(ChatThread.client_credential_id == client_credential_id)
        .order_by(ChatThread.updated_at.desc())
    )
    threads = result.scalars().all()

    out: list[dict[str, Any]] = []
    for thread in threads:
        count = (
            await client_db.execute(
                select(func.count(ChatMessage.id)).where(ChatMessage.thread_id == thread.thread_id)
            )
        ).scalar_one() or 0
        last = (
            await client_db.execute(
                select(ChatMessage.content)
                .where(ChatMessage.thread_id == thread.thread_id)
                .order_by(ChatMessage.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        out.append(
            {
                "thread_id": thread.thread_id,
                "title": thread.title,
                "message_count": count,
                "last_message": last,
                "created_at": _iso(thread.created_at),
                "updated_at": _iso(thread.updated_at),
            }
        )
    return out


async def list_messages(
    client_db: AsyncSession,
    client_credential_id: int,
    thread_id: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Return a thread's messages oldest-first. Foreign thread ids raise 404."""
    result = await client_db.execute(
        select(ChatThread).where(
            ChatThread.thread_id == thread_id,
            ChatThread.client_credential_id == client_credential_id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise ChatHistoryError("Thread not found or does not belong to this client")

    messages = (
        await client_db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.thread_id == thread_id,
                ChatMessage.client_credential_id == client_credential_id,
            )
            .order_by(ChatMessage.id.asc())
            .limit(limit)
        )
    ).scalars().all()

    return [
        {
            "id": message.id,
            "role": message.role,
            "content": message.content,
            "tool_calls": message.tool_calls,
            "tool_results": message.tool_results,
            "suggested_connection": message.suggested_connection,
            "created_at": _iso(message.created_at),
        }
        for message in messages
    ]


async def delete_thread(
    client_db: AsyncSession,
    client_credential_id: int,
    thread_id: str,
) -> bool:
    """Delete a thread and all its messages. Returns False if not found/foreign."""
    result = await client_db.execute(
        select(ChatThread).where(
            ChatThread.thread_id == thread_id,
            ChatThread.client_credential_id == client_credential_id,
        )
    )
    thread = result.scalar_one_or_none()
    if thread is None:
        return False

    await client_db.execute(
        delete(ChatMessage).where(
            ChatMessage.thread_id == thread_id,
            ChatMessage.client_credential_id == client_credential_id,
        )
    )
    await client_db.delete(thread)
    await client_db.commit()
    return True