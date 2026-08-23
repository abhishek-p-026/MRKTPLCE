"""MCP catalog + per-client connect/disconnect/discover/call endpoints."""
import json
import logging
from typing import Any, Dict

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_client_credential
from app.core.database import get_client_db, get_db
from app.models.client_credential import ClientCredential
from app.models.client_mcp_access import ClientMCPAccess
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import mcp_runtime, provider_auth, provider_config, provider_executor
from app.services.client_mcp_access import get_mcp_access, set_mcp_access

from app.gateway.v1.helpers import (
    _get_client_provider_connection,
    _is_provider_actually_connected,
    _is_whatsapp_bridge,
    _live_catalog_for_mcp,
    _requires_client_credentials,
    _sync_whatsapp_status,
    _whatsapp_bridge_session_url,
)

router = APIRouter(prefix="/client/mcps", tags=["Client MCPs"])


@router.get("")
async def list_mcps(
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.status == "active"))
    mcps = result.scalars().all()
    disabled_ids = set()
    provider_conns = {}
    if mcps:
        acc_result = await client_db.execute(
            select(ClientMCPAccess).where(
                ClientMCPAccess.client_credential_id == cred.id,
                ClientMCPAccess.enabled == False,  # noqa: E712
            )
        )
        disabled_ids = {a.mcp_id for a in acc_result.scalars().all()}

        conn_result = await client_db.execute(
            select(ProviderConnection).where(
                ProviderConnection.client_credential_id == cred.id
            )
        )
        for c in conn_result.scalars().all():
            provider_conns[c.mcp_id] = c

    response = []
    for m in mcps:
        req_cred = _requires_client_credentials(m)
        conn = provider_conns.get(m.id)
        if conn and _is_whatsapp_bridge(m):
            await _sync_whatsapp_status(client_db, conn)

        prov_conn = _is_provider_actually_connected(conn, m)

        response.append({
            "id": m.id,
            "name": m.name,
            "description": m.description,
            "transport_type": m.transport_type,
            "provider": m.provider,
            "capabilities": {"tools": _live_catalog_for_mcp(m, db)},
            "status": m.status,
            "enabled": m.id not in disabled_ids,
            "requires_credentials": req_cred,
            "provider_connected": prov_conn if req_cred else True,
        })
    return response


@router.get("/{mcp_id}/tools")
async def list_mcp_tools(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not await get_mcp_access(client_db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")
    return {"tools": _live_catalog_for_mcp(mcp, db)}


@router.post("/{mcp_id}/disconnect")
async def disconnect_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    # Revoke any stored OAuth / provider token for this client.
    conn_result = await client_db.execute(
        select(ProviderConnection).where(
            ProviderConnection.client_credential_id == cred.id,
            ProviderConnection.mcp_id == mcp.id,
        )
    )
    conn = conn_result.scalar_one_or_none()
    if conn and conn.is_connected:
        conn.is_connected = False
        conn.tokens_encrypted = {}
        await client_db.commit()
    await set_mcp_access(client_db, cred.id, mcp.id, enabled=False)
    # Free the spawned process and remove the per-client credential files that
    # pasted secrets materialized (e.g. Gmail keys/tokens), so they don't linger.
    await mcp_runtime.evict_client_session(mcp.id, cred.id)
    mcp_runtime.remove_cred_files(mcp.config or {}, cred.id)
    # For the WhatsApp bridge, also unlink this client's number in the bridge.
    if _is_whatsapp_bridge(mcp):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(f"{_whatsapp_bridge_session_url(cred.id)}/unlink")
        except httpx.HTTPError:
            pass
    return {"status": "disconnected", "mcp_id": mcp_id, "name": mcp.name}


@router.post("/{mcp_id}/connect")
async def connect_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    await set_mcp_access(client_db, cred.id, mcp.id, enabled=True)
    return {"status": "connected", "mcp_id": mcp_id, "name": mcp.name}


@router.post("/{mcp_id}/discover")
async def discover_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not await get_mcp_access(client_db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")

    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            tools = provider_config.get_tool_catalog(provider_config.load_provider_config(mcp))
        except provider_config.ProviderConfigError:
            tools = []
        return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": {"tools": tools, "prompts": [], "resources": []}}

    conn = None
    if _requires_client_credentials(mcp):
        conn = await _get_client_provider_connection(client_db, cred.id, mcp.id)
        if conn and _is_whatsapp_bridge(mcp):
            await _sync_whatsapp_status(client_db, conn)
        if not conn or not conn.is_connected:
            raise HTTPException(status_code=401, detail="Provider not connected for this client")
        try:
            await provider_auth.ensure_valid_token_for_server(conn, client_db, mcp)
        except provider_auth.ReconnectRequiredError as e:
            raise HTTPException(status_code=401, detail=str(e))

    try:
        caps = await mcp_runtime.discover_tools(mcp, conn=conn)
    except mcp_runtime.MCPRuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"MCP discovery failed: {e}")
    # Cache discovered tools on the control-plane MCPServer row (→ agent_admin.db).
    # Also generate/persist orchestration_metadata via LLM so the orchestrator has a
    # tool-schema snapshot — mirrors the logic previously duplicated in the admin
    # gateway's client_discover_mcp (now the single source of truth lives here).
    metadata_to_save = mcp.orchestration_metadata
    if not metadata_to_save:
        from app.services.nlp.llm_client import _llm_json
        from app.services.nlp.prompts import render_orchestration_generation_prompt

        prompt = render_orchestration_generation_prompt(
            mcp.name, mcp.description, json.dumps(caps)[:2000]
        )
        try:
            metadata = await _llm_json([
                {"role": "system", "content": "You are a technical analyst. Output ONLY valid JSON matching the exact requested schema."},
                {"role": "user", "content": prompt}
            ])
            if isinstance(metadata, dict):
                metadata_to_save = metadata
        except Exception as ex:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "Failed to auto-generate orchestration metadata for mcp id=%s: %s", mcp.id, ex
            )

    mcp.capabilities = caps
    mcp.orchestration_metadata = metadata_to_save or {}
    await db.commit()
    return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": caps}


@router.post("/{mcp_id}/call")
async def call_mcp_tool(
    mcp_id: int,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not await get_mcp_access(client_db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")

    tool_name = payload.get("tool_name", "default_tool")
    params = payload.get("params", {}) or {}

    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        # Generic platform-internal execution driven entirely by the provider config.
        try:
            config = provider_config.load_provider_config(mcp)
        except provider_config.ProviderConfigError as e:
            raise HTTPException(status_code=400, detail=f"Invalid provider config: {e}")
        conn_result = await client_db.execute(
            select(ProviderConnection).where(
                ProviderConnection.client_credential_id == cred.id,
                ProviderConnection.mcp_id == mcp.id,
            )
        )
        conn = conn_result.scalar_one_or_none()
        if not conn or not conn.is_connected:
            raise HTTPException(status_code=401, detail="Provider not connected for this client")
        if provider_config.requires_redirect(config):
            try:
                await provider_auth.ensure_valid_token(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                raise HTTPException(status_code=401, detail=str(e))
        try:
            mcp_response = await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
        except provider_executor.TokenExpiredError:
            try:
                await provider_auth.refresh_tokens(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                raise HTTPException(status_code=401, detail=str(e))
            mcp_response = await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
    else:
        conn = None
        if _requires_client_credentials(mcp):
            conn = await _get_client_provider_connection(client_db, cred.id, mcp.id)
            if conn and _is_whatsapp_bridge(mcp):
                await _sync_whatsapp_status(client_db, conn)
            if not conn or not conn.is_connected:
                raise HTTPException(status_code=401, detail="Provider not connected for this client")
            try:
                await provider_auth.ensure_valid_token_for_server(conn, client_db, mcp)
            except provider_auth.ReconnectRequiredError as e:
                raise HTTPException(status_code=401, detail=str(e))
        try:
            mcp_response = await mcp_runtime.call_tool(mcp, tool_name, params, conn=conn)
        except mcp_runtime.MCPRuntimeError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"MCP call failed: {e}")

    return {
        "status": "success",
        "client": cred.client_name,
        "mcp_server": mcp.name,
        "transport_type": mcp.transport_type,
        "executed_tool": tool_name,
        "input_params": params,
        "mcp_response": mcp_response,
    }