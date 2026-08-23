from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.models.user import User
from app.models.mcp import MCPServer, MCPTransportType
from app.schemas.mcp import MCPCreate, MCPUpdate, MCPResponse, MCPPingResponse
from app.api.deps import get_current_user
from app.services import mcp_runtime
from app.services import provider_config

router = APIRouter(prefix="/mcps", tags=["Model Context Protocol Servers"])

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

    # Generate orchestration metadata via LLM for the preview (even for transient servers)
    metadata_to_save = server.orchestration_metadata
    if not metadata_to_save:
        from app.services.nlp.llm_client import _llm_json
        from app.services.nlp.prompts import render_orchestration_generation_prompt
        import json
        
        prompt = render_orchestration_generation_prompt(
            server.name, server.description, json.dumps(caps)[:2000]
        )
        try:
            metadata = await _llm_json([
                {"role": "system", "content": "You are a technical analyst. Output ONLY valid JSON matching the exact requested schema."},
                {"role": "user", "content": prompt}
            ])
            if isinstance(metadata, dict):
                metadata_to_save = metadata
        except Exception as ex:
            import logging
            logging.getLogger(__name__).warning("Failed to auto-generate orchestration metadata: %s", ex)
            metadata_to_save = {}

    # Persist discovered capabilities onto a stored server (skip transient id=0).
    if server.id and server.id > 0:
        from sqlalchemy import update
        await db.execute(
            update(MCPServer)
            .where(MCPServer.id == server.id)
            .values(capabilities=caps, orchestration_metadata=metadata_to_save)
        )
        await db.commit()

    return {
        "status": "discovered", 
        "transport_type": server.transport_type, 
        "capabilities": caps,
        "orchestration_metadata": metadata_to_save
    }


