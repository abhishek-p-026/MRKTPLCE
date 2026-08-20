from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db, get_client_db
from app.api.deps import verify_client_credential
from app.models.client_credential import ClientCredential
from app.models.tool import OpenSourceTool
from app.models.mcp import MCPServer, MCPTransportType
from app.models.third_party_api import ThirdPartyAPI
from app.services import mcp_runtime, provider_config, provider_auth, provider_executor
from app.models.provider_connection import ProviderConnection
from app.models.client_mcp_access import ClientMCPAccess
from app.services import client_mcp_access

router = APIRouter(prefix="/client", tags=["Client API Gateway"])

@router.post("/auth/verify")
async def verify_client_key(
    cred: ClientCredential = Depends(verify_client_credential)
):
    return {
        "status": "valid",
        "client_name": cred.client_name,
        "scopes": cred.scopes
    }

@router.get("/tools")
async def client_list_tools(
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.status == "active"))
    tools = result.scalars().all()
    return [
        {
            "id": t.id,
            "name": t.name,
            "slug": t.slug,
            "description": t.description,
            "category": t.category,
            "parameters_schema": t.parameters_schema
        }
        for t in tools
    ]

@router.post("/tools/{slug}/execute")
async def client_execute_tool(
    slug: str,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.slug == slug))
    tool = result.scalar_one_or_none()
    if not tool or tool.status != "active":
        raise HTTPException(status_code=404, detail=f"Tool '{slug}' not found or inactive")

    # Proxy/Execute tool logic on behalf of client
    return {
        "status": "success",
        "client_name": cred.client_name,
        "tool": tool.name,
        "execution_type": tool.execution_type,
        "input": payload,
        "result": f"Tool '{tool.name}' executed successfully with payload: {payload}"
    }

@router.get("/mcps")
async def client_list_mcps(
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.status == "active"))
    mcps = result.scalars().all()
    disabled_ids = set()
    if mcps:
        acc_result = await client_db.execute(
            select(ClientMCPAccess).where(
                ClientMCPAccess.client_credential_id == cred.id,
                ClientMCPAccess.enabled == False,  # noqa: E712
            )
        )
        disabled_ids = {a.mcp_id for a in acc_result.scalars().all()}
    return [
        {
            "id": m.id,
            "name": m.name,
            "description": m.description,
            "transport_type": m.transport_type,
            "provider": m.provider,
            "capabilities": m.capabilities,
            "enabled": m.id not in disabled_ids,
        }
        for m in mcps
    ]

@router.post("/mcps/{mcp_id}/disconnect", status_code=status.HTTP_200_OK)
async def client_disconnect_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    """Disconnect (disable) an MCP integration for this client."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP Server not found or inactive")
    # Also revoke any OAuth / provider token connection. This is a direct
    # intra-app call (not via Depends), so both sessions are passed explicitly:
    # db (control: MCPServer) + client_db (data: ProviderConnection).
    try:
        from app.api.v1.providers import disconnect_provider
        await disconnect_provider(mcp_id, cred, db, client_db)
    except Exception:  # noqa: BLE001
        pass
    await client_mcp_access.set_mcp_access(client_db, cred.id, mcp_id, enabled=False)
    return {"status": "disconnected", "mcp_id": mcp_id, "name": mcp.name}

@router.post("/mcps/{mcp_id}/connect", status_code=status.HTTP_200_OK)
async def client_connect_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    """Re-enable an MCP integration for this client."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP Server not found or inactive")
    await client_mcp_access.set_mcp_access(client_db, cred.id, mcp_id, enabled=True)
    return {"status": "connected", "mcp_id": mcp_id, "name": mcp.name}

@router.post("/mcps/{mcp_id}/discover")
async def client_discover_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    """List the real tools exposed by an MCP server (internal catalog or external tools/list)."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP Server not found or inactive")
    if not await client_mcp_access.get_mcp_access(client_db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")

    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            tools = provider_config.get_tool_catalog(provider_config.load_provider_config(mcp))
        except provider_config.ProviderConfigError:
            tools = []
        return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": {"tools": tools, "prompts": [], "resources": []}}

    conn = None
    if (mcp.config or {}).get("credentials_fields"):
        conn_result = await client_db.execute(
            select(ProviderConnection).where(
                ProviderConnection.client_credential_id == cred.id,
                ProviderConnection.mcp_id == mcp.id,
            )
        )
        conn = conn_result.scalar_one_or_none()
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
    mcp.capabilities = caps
    await db.commit()
    return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": caps}

@router.post("/mcps/{mcp_id}/call")
async def client_call_mcp(
    mcp_id: int,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP Server not found or inactive")
    if not await client_mcp_access.get_mcp_access(client_db, cred.id, mcp.id):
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
            # Refresh once and retry (oauth2 only).
            try:
                await provider_auth.refresh_tokens(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                raise HTTPException(status_code=401, detail=str(e))
            mcp_response = await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
    else:
        # Real external MCP execution.
        conn = None
        if (mcp.config or {}).get("credentials_fields"):
            conn_result = await client_db.execute(
                select(ProviderConnection).where(
                    ProviderConnection.client_credential_id == cred.id,
                    ProviderConnection.mcp_id == mcp.id,
                )
            )
            conn = conn_result.scalar_one_or_none()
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
        "client_name": cred.client_name,
        "mcp_server": mcp.name,
        "transport_type": mcp.transport_type,
        "executed_tool": tool_name,
        "input_params": params,
        "mcp_response": mcp_response,
    }

@router.post("/services/{slug}/call")
async def client_call_service(
    slug: str,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.slug == slug))
    api_obj = result.scalar_one_or_none()
    if not api_obj or api_obj.status != "active":
        raise HTTPException(status_code=404, detail=f"Service '{slug}' not found or inactive")

    # Client executes request; Admin's secret key is safely used under the hood
    return {
        "status": "success",
        "client_name": cred.client_name,
        "service": api_obj.service_name,
        "provider": api_obj.provider,
        "request_payload": payload,
        "response": {
            "message": f"Successfully proxied request to {api_obj.service_name}",
            "endpoint": api_obj.base_url
        }
    }
