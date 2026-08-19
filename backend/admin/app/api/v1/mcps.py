import time
import os
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

import httpx

from app.core.database import get_db
from app.models.user import User
from app.models.mcp import MCPServer, MCPTransportType
from app.schemas.mcp import MCPCreate, MCPUpdate, MCPResponse, MCPPingResponse
from app.api.deps import get_current_user
from app.services import mcp_runtime
from app.services import provider_config

router = APIRouter(prefix="/mcps", tags=["Model Context Protocol Servers"])

# Bridge container that owns the WhatsApp session (see docker-compose.yml).
WHATSAPP_BRIDGE_CONTAINER = "mrktplc_whatsapp_bridge"
# Session DB written by the bridge; deleting it forces a fresh QR pairing.
WHATSAPP_SESSION_DB = "/mcp-servers/whatsapp-mcp/whatsapp-bridge/store/whatsapp.db"
DOCKER_SOCKET = "/var/run/docker.sock"

@router.get("", response_model=List[MCPResponse])
async def list_mcp_servers(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(MCPServer).order_by(MCPServer.id.desc()))
    return result.scalars().all()

@router.post("", response_model=MCPResponse, status_code=status.HTTP_201_CREATED)
async def create_mcp_server(
    mcp_in: MCPCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    existing = await db.execute(select(MCPServer).where(MCPServer.name == mcp_in.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"MCP server with name '{mcp_in.name}' already exists")

    mcp = MCPServer(**mcp_in.model_dump())
    db.add(mcp)
    await db.commit()
    await db.refresh(mcp)
    return mcp

@router.get("/{mcp_id}", response_model=MCPResponse)
async def get_mcp_server(
    mcp_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server not found")
    return mcp

@router.put("/{mcp_id}", response_model=MCPResponse)
async def update_mcp_server(
    mcp_id: int,
    mcp_in: MCPUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server not found")

    update_data = mcp_in.model_dump(exclude_unset=True)
    for field, val in update_data.items():
        setattr(mcp, field, val)

    await db.commit()
    await db.refresh(mcp)
    return mcp

@router.delete("/{mcp_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mcp_server(
    mcp_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server not found")

    await db.delete(mcp)
    await db.commit()

@router.post("/{mcp_id}/ping", response_model=MCPPingResponse)
async def ping_mcp_server(
    mcp_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server not found")

    # Platform-internal servers don't have a network process to ping; validate config.
    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            tools = provider_config.get_tool_catalog(provider_config.load_provider_config(mcp))
            tool_names = [t["name"] for t in tools]
        except provider_config.ProviderConfigError:
            tool_names = []
        return MCPPingResponse(
            mcp_id=mcp.id,
            status="healthy",
            latency_ms=0.0,
            capabilities_discovered={"tools": tool_names},
        )

    try:
        pong = await mcp_runtime.ping(mcp)
    except mcp_runtime.MCPRuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        return MCPPingResponse(
            mcp_id=mcp.id,
            status="error",
            latency_ms=0.0,
            capabilities_discovered={"error": str(e)},
        )
    return MCPPingResponse(
        mcp_id=mcp.id,
        status=pong["status"],
        latency_ms=pong["latency_ms"],
        capabilities_discovered=pong["capabilities_discovered"],
    )

@router.post("/discover")
async def discover_mcp_capabilities(
    payload: dict,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    # Prefer an existing server id; fall back to transient params for ad-hoc discovery.
    mcp_id = payload.get("mcp_id")
    server: MCPServer | None = None
    if mcp_id is not None:
        result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
        server = result.scalar_one_or_none()
        if not server:
            raise HTTPException(status_code=404, detail="MCP server not found")
    else:
        cmd_or_url = payload.get("server_url_or_cmd", "")
        transport = payload.get("transport_type", "stdio")
        if not cmd_or_url and MCPTransportType(transport) != MCPTransportType.PLATFORM_INTERNAL:
            raise HTTPException(status_code=400, detail="mcp_id or server_url_or_cmd is required")
        server = MCPServer(
            id=0,
            name="_transient",
            description="",
            transport_type=MCPTransportType(transport),
            server_url_or_cmd=cmd_or_url,
            env_vars=payload.get("env_vars") or {},
        )

    if MCPTransportType(server.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            tools = provider_config.get_tool_catalog(provider_config.load_provider_config(server))
        except provider_config.ProviderConfigError:
            tools = []
        return {
            "status": "discovered",
            "transport_type": server.transport_type,
            "capabilities": {"tools": tools, "prompts": [], "resources": []},
        }

    try:
        caps = await mcp_runtime.discover_tools(server)
    except mcp_runtime.MCPRuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"MCP discovery failed: {e}")

    # Persist discovered capabilities onto a stored server (skip transient id=0).
    if server.id and server.id > 0:
        server.capabilities = caps
        await db.commit()

    return {"status": "discovered", "transport_type": server.transport_type, "capabilities": caps}


def _is_whatsapp_bridge(mcp: MCPServer) -> bool:
    return "whatsapp-mcp" in (mcp.server_url_or_cmd or "")


async def _restart_container(container: str) -> None:
    """Restart a docker container over the unix socket (Docker Engine API)."""
    if not os.path.exists(DOCKER_SOCKET):
        raise RuntimeError(
            "Docker socket not available; mount it into this container "
            "(add '/var/run/docker.sock:/var/run/docker.sock') to restart the bridge"
        )
    transport = httpx.AsyncHTTPTransport(uds=DOCKER_SOCKET)
    async with httpx.AsyncClient(transport=transport, timeout=60.0) as client:
        resp = await client.post(f"http://localhost/containers/{container}/restart")
        if resp.status_code not in (204, 200):
            raise RuntimeError(
                f"Docker restart failed for {container}: HTTP {resp.status_code} - {resp.text}"
            )


@router.post("/{mcp_id}/unlink-device")
async def unlink_whatsapp_device(
    mcp_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Unlink the WhatsApp device (option 3): delete the bridge session DB so
    the next start shows a fresh QR, then restart the bridge container."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server not found")
    if not _is_whatsapp_bridge(mcp):
        raise HTTPException(status_code=400, detail="This MCP server is not a WhatsApp bridge")

    session_removed = False
    if os.path.exists(WHATSAPP_SESSION_DB):
        try:
            os.remove(WHATSAPP_SESSION_DB)
            session_removed = True
        except OSError as e:  # pragma: no cover
            raise HTTPException(status_code=500, detail=f"Failed to remove session DB: {e}")

    try:
        await _restart_container(WHATSAPP_BRIDGE_CONTAINER)
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "status": "unlinked",
        "mcp_id": mcp_id,
        "session_db_removed": session_removed,
        "message": (
            "WhatsApp device unlinked. The bridge has restarted — a fresh QR code is "
            "showing now (docker logs -f mrktplc_whatsapp_bridge). Scan it to reconnect."
        ),
    }


