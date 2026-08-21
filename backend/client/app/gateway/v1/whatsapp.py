"""WhatsApp bridge endpoints (per-client QR linking)."""
import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_client_credential
from app.core.database import get_client_db, get_db
from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer
from app.services import mcp_runtime

from app.gateway.v1.helpers import (
    _ensure_whatsapp_connection,
    _get_client_provider_connection,
    _is_whatsapp_bridge,
    _sync_whatsapp_status,
    _whatsapp_bridge_session_url,
)

router = APIRouter(prefix="/client/mcps", tags=["Client WhatsApp"])


@router.post("/{mcp_id}/whatsapp/link")
async def whatsapp_link(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not _is_whatsapp_bridge(mcp):
        raise HTTPException(status_code=400, detail="This server does not use the WhatsApp bridge")
    await _ensure_whatsapp_connection(client_db, cred, mcp)
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(f"{_whatsapp_bridge_session_url(cred.id)}/link")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"WhatsApp bridge error: {resp.text}")
    data = resp.json()
    linked = bool(data.get("linked"))
    if linked:
        conn = await _get_client_provider_connection(client_db, cred.id, mcp.id)
        if conn and not conn.is_connected:
            conn.is_connected = True
            await client_db.commit()
    return {"linked": linked, "qr_ready": bool(data.get("qr_ready"))}


@router.get("/{mcp_id}/whatsapp/qr")
async def whatsapp_qr(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{_whatsapp_bridge_session_url(cred.id)}/qr")
    if resp.status_code != 200:
        raise HTTPException(status_code=404, detail="QR not ready — start linking first")
    return Response(content=resp.content, media_type="image/png")


@router.get("/{mcp_id}/whatsapp/status")
async def whatsapp_status(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    conn = await _ensure_whatsapp_connection(client_db, cred, mcp)
    return await _sync_whatsapp_status(client_db, conn)


@router.post("/{mcp_id}/whatsapp/unlink")
async def whatsapp_unlink(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{_whatsapp_bridge_session_url(cred.id)}/unlink")
    except httpx.HTTPError:
        resp = None
    if resp is not None and resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"WhatsApp bridge error: {resp.text}")
    conn = await _get_client_provider_connection(client_db, cred.id, mcp.id)
    if conn:
        conn.is_connected = False
        await client_db.commit()
    await mcp_runtime.evict_client_session(mcp.id, cred.id)
    return {"status": "unlinked"}