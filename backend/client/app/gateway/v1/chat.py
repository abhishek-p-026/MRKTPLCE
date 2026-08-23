"""NLP chat + durable history endpoints.

Durable chat history lives on the data plane (agent_client.db): the user
message and thread are persisted synchronously here, the assistant reply is
written by the background task when nlp_chat finishes (or the error text if it
raises). The in-memory task registry (app.services.chat_tasks) is only for
polling.
"""
from typing import Any, Dict

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_client_credential
from app.core.database import AsyncSessionLocal, ClientSessionLocal, get_client_db
from app.models.client_credential import ClientCredential
from app.services.chat import nlp_chat
from app.services.chat_history import (
    ChatHistoryError,
    add_message,
    delete_thread,
    get_or_create_thread,
    list_messages,
    list_threads,
)
from app.services.chat_tasks import get as get_chat_task
from app.services.chat_tasks import submit as submit_chat_task

router = APIRouter(prefix="/client/chat", tags=["Client Chat"])


@router.post("")
async def nlp_chat_endpoint(
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    client_db: AsyncSession = Depends(get_client_db),
):
    message = (payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    requested_thread = payload.get("thread_id")

    try:
        thread_id = await get_or_create_thread(
            client_db, cred.id, requested_thread, title=message
        )
    except ChatHistoryError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    await add_message(client_db, cred.id, thread_id, "user", message)

    # Correlation key for the whole query flow (input → planner → LLM → MCP →
    # response): every log line from this turn carries this id as ``task=...``
    # so `docker compose logs client_backend | grep <task_id>` shows the full journey.
    trace_id = uuid.uuid4().hex

    async def _run():
        # Open both sessions manually (this route doesn't use Depends): the
        # control-plane session (MCPServer reads) + the data-plane session
        # (ProviderConnection reads + token refresh), per the two-engine split.
        async with AsyncSessionLocal() as session, ClientSessionLocal() as client_session:
            try:
                result = await nlp_chat(session, client_session, cred, message, trace_id=trace_id)
            except Exception as exc:  # noqa: BLE001 — persist the failure for history
                await add_message(client_session, cred.id, thread_id, "error", str(exc))
                raise
            await add_message(
                client_session,
                cred.id,
                thread_id,
                "assistant",
                result.get("reply") or "",
                tool_calls=result.get("tool_calls"),
                tool_results=result.get("tool_results"),
                suggested_connection=result.get("suggested_connection"),
            )
            return result

    task = await submit_chat_task(_run, owner_id=cred.id, trace_id=trace_id)
    return {"task_id": task.task_id, "status": task.status, "thread_id": thread_id}


@router.get("/threads")
async def nlp_chat_threads_endpoint(
    cred: ClientCredential = Depends(verify_client_credential),
    client_db: AsyncSession = Depends(get_client_db),
):
    return await list_threads(client_db, cred.id)


@router.get("/history")
async def nlp_chat_history_endpoint(
    thread_id: str = Query(..., description="Thread to read back"),
    limit: int = Query(100, ge=1, le=500),
    cred: ClientCredential = Depends(verify_client_credential),
    client_db: AsyncSession = Depends(get_client_db),
):
    try:
        return await list_messages(client_db, cred.id, thread_id, limit=limit)
    except ChatHistoryError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/history")
async def nlp_chat_history_delete_endpoint(
    thread_id: str = Query(..., description="Thread to delete"),
    cred: ClientCredential = Depends(verify_client_credential),
    client_db: AsyncSession = Depends(get_client_db),
):
    deleted = await delete_thread(client_db, cred.id, thread_id)
    if not deleted:
        raise HTTPException(
            status_code=404, detail="Thread not found or does not belong to this client"
        )
    return {"status": "deleted", "thread_id": thread_id}


@router.get("/{task_id}")
async def nlp_chat_status_endpoint(
    task_id: str,
    cred: ClientCredential = Depends(verify_client_credential),
):
    task = get_chat_task(task_id, owner_id=cred.id)
    if not task:
        raise HTTPException(status_code=404, detail="Chat task not found or expired")
    return task.to_dict()