"""Tests for durable chat history (data plane): thread lifecycle, message
persistence with tool traces, listing order/preview, tenant isolation, and
thread deletion. The in-memory task registry (chat_tasks.py) is NOT covered
here — only the persistent ChatThread/ChatMessage storage + chat_history service.
"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.core.database import Base
from app.models.chat import ChatThread, ChatMessage
from app.services.chat_history import (
    ChatHistoryError,
    add_message,
    delete_thread,
    get_or_create_thread,
    list_messages,
    list_threads,
)

engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
TestingSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.mark.asyncio
async def test_create_thread_and_auto_title_from_first_user_message():
    async with TestingSessionLocal() as session:
        tid = await get_or_create_thread(session, 7, None, title="")
        assert tid
        assert len(tid) == 32

        await add_message(session, 7, tid, "user", "Send a WhatsApp text to 919876543210")
        await add_message(session, 7, tid, "assistant", "Sent.")

        threads = await list_threads(session, 7)
        assert len(threads) == 1
        assert threads[0]["thread_id"] == tid
        assert threads[0]["title"] == "Send a WhatsApp text to 919876543210"
        assert threads[0]["message_count"] == 2
        assert threads[0]["last_message"] == "Sent."


@pytest.mark.asyncio
async def test_resume_existing_thread_and_tool_trace_persisted():
    async with TestingSessionLocal() as session:
        tid = await get_or_create_thread(session, 1, None)
        await add_message(session, 1, tid, "user", "hello")
        tool_calls = [{"mcp_id": 2, "mcp_name": "WhatsApp (Personal)", "tool_name": "send_text", "params": {}}]
        tool_results = ['{"result":{"success":true},"status":200}']
        await add_message(session, 1, tid, "assistant", "done", tool_calls=tool_calls, tool_results=tool_results)

        # Resuming with the same thread id keeps the conversation.
        same = await get_or_create_thread(session, 1, tid)
        assert same == tid

        messages = await list_messages(session, 1, tid)
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert messages[1]["tool_calls"] == tool_calls
        assert messages[1]["tool_results"] == tool_results
        assert messages[1]["content"] == "done"


@pytest.mark.asyncio
async def test_threads_ordered_newest_activity_first():
    async with TestingSessionLocal() as session:
        t1 = await get_or_create_thread(session, 1, None)
        t2 = await get_or_create_thread(session, 1, None)
        await add_message(session, 1, t1, "user", "first thread")
        await add_message(session, 1, t2, "user", "second thread")

        threads = await list_threads(session, 1)
        assert [t["thread_id"] for t in threads] == [t2, t1]


@pytest.mark.asyncio
async def test_tenant_isolation_foreign_thread_rejected():
    async with TestingSessionLocal() as session:
        tid = await get_or_create_thread(session, 1, None)

        # A different client cannot read/delete/append to it.
        with pytest.raises(ChatHistoryError):
            await list_messages(session, 999, tid)
        with pytest.raises(ChatHistoryError):
            await add_message(session, 999, tid, "user", "hi")
        with pytest.raises(ChatHistoryError):
            await get_or_create_thread(session, 999, tid)
        assert await delete_thread(session, 999, tid) is False
        assert len(await list_threads(session, 999)) == 0

        # Owner still sees it untouched.
        messages = await list_messages(session, 1, tid)
        assert len(messages) == 0


@pytest.mark.asyncio
async def test_invalid_role_rejected():
    async with TestingSessionLocal() as session:
        tid = await get_or_create_thread(session, 1, None)
        with pytest.raises(ChatHistoryError):
            await add_message(session, 1, tid, "system", "nope")


@pytest.mark.asyncio
async def test_delete_thread_removes_messages():
    async with TestingSessionLocal() as session:
        tid = await get_or_create_thread(session, 1, None)
        await add_message(session, 1, tid, "user", "one")
        await add_message(session, 1, tid, "assistant", "two")

        assert await delete_thread(session, 1, tid) is True
        assert await list_threads(session, 1) == []
        # Messages are gone with it (not orphans).
        from sqlalchemy import select, func
        count = (
            await session.execute(
                select(func.count(ChatMessage.id)).where(ChatMessage.thread_id == tid)
            )
        ).scalar_one()
        assert count == 0