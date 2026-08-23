"""Tool execution for the NLP planner.

Executes one tool exactly like the gateway ``/mcps/{id}/call`` endpoint
(platform-internal → provider executor, otherwise → MCP runtime) and returns the
raw execution envelope so the planner can hand it straight back to the user
without any LLM formatting.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import mcp_runtime, provider_config, provider_auth, provider_executor


async def _execute_tool(
    client_db: AsyncSession,
    mcp: MCPServer,
    cred: ClientCredential,
    tool_name: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    """Execute one tool exactly like the gateway /mcps/{id}/call endpoint.

    ``client_db`` is the data-plane session (→ agent_client.db): only
    ``ProviderConnection`` (and token refresh via it) is touched here. ``mcp``
    is an already-loaded control-plane object, so no admin-DB access is needed.
    """
    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            config = provider_config.load_provider_config(mcp)
        except provider_config.ProviderConfigError as e:
            return {"isError": True, "error": f"Invalid provider config: {e}"}
        conn_result = await client_db.execute(
            select(ProviderConnection).where(
                ProviderConnection.client_credential_id == cred.id,
                ProviderConnection.mcp_id == mcp.id,
            )
        )
        conn = conn_result.scalar_one_or_none()
        if not conn or not conn.is_connected:
            return {"isError": True, "error": "Provider not connected for this client"}
        if provider_config.requires_redirect(config):
            try:
                await provider_auth.ensure_valid_token(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                return {"isError": True, "error": str(e)}
        try:
            return await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
        except provider_executor.TokenExpiredError:
            try:
                await provider_auth.refresh_tokens(conn, client_db, config)
            except provider_auth.ReconnectRequiredError as e:
                return {"isError": True, "error": str(e)}
            return await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)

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
            return {"isError": True, "error": "Provider not connected for this client"}
        try:
            await provider_auth.ensure_valid_token_for_server(conn, client_db, mcp)
        except provider_auth.ReconnectRequiredError as e:
            return {"isError": True, "error": str(e)}

    try:
        return await mcp_runtime.call_tool(mcp, tool_name, params, conn=conn)
    except mcp_runtime.MCPRuntimeError as e:
        return {"isError": True, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"isError": True, "error": f"MCP call failed: {e}"}