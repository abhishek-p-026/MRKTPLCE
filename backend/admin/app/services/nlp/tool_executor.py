"""Tool execution for the NLP planner.

Executes one tool exactly like the gateway ``/mcps/{id}/call`` endpoint
(platform-internal → provider executor, otherwise → MCP runtime) and flattens
the result for the summarizer LLM.
"""
from __future__ import annotations

import json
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


def _tool_result_text(result: dict[str, Any]) -> str:
    """Flatten an execution envelope into a plain string for the LLM summary."""
    if result.get("isError"):
        return json.dumps({"error": result.get("error", "unknown error")}, ensure_ascii=False)
    content = result.get("content")
    if isinstance(content, list):
        parts = []
        for block in content:
            text = block.get("text") if isinstance(block, dict) else None
            if text:
                parts.append(text)
        if parts:
            return "\n".join(parts)
    return json.dumps(result, ensure_ascii=False, default=str)


def _ready_message(result_text: str) -> str | None:
    """If a single tool result is a simple action confirmation (JSON carrying a
    human-readable ``message`` string, e.g. WhatsApp send tools), return that
    message so we can reply without an extra summarizer LLM round-trip."""
    if not isinstance(result_text, str):
        return None
    try:
        data = json.loads(result_text)
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("message"), str) and data.get("message"):
        return data["message"]
    return None