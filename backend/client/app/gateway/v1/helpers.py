"""Shared helpers for the client gateway routers (moved verbatim from the old
``backend/client/app/main.py`` monolith)."""
import os

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import provider_config


def _is_provider_actually_connected(conn: ProviderConnection | None, mcp: MCPServer) -> bool:
    if not conn or not conn.is_connected:
        return False
    if _is_whatsapp_bridge(mcp):
        return bool(conn.is_connected)

    config = mcp.config or {}
    auth_scheme = config.get("auth_scheme") or (conn.auth_scheme if conn else "")

    if auth_scheme in ("oauth2", "oauth2_auth_code"):
        tokens = conn.tokens_encrypted or {}
        return bool(tokens.get("access_token") or tokens.get("refresh_token"))

    fields = config.get("credentials_fields") or []
    if fields:
        creds = conn.credentials_encrypted or {}
        for f in fields:
            f_name = f.get("name") if isinstance(f, dict) else f
            is_req = f.get("required", True) if isinstance(f, dict) else True
            if is_req and not creds.get(f_name):
                return False
        return True

    return bool(conn.is_connected)


def _live_catalog_for_mcp(mcp: MCPServer, db: AsyncSession) -> list:
    """Return the current tool catalog for an MCP (live, not the stale snapshot)."""
    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            return provider_config.get_tool_catalog(provider_config.load_provider_config(mcp))
        except provider_config.ProviderConfigError:
            return []
    return list((mcp.capabilities or {}).get("tools") or [])


def _requires_client_credentials(mcp: MCPServer) -> bool:
    """True if the admin declared a client credential schema for this server
    (any transport) — the client must connect with their own credential
    before discover/call can reach it. The bundled WhatsApp bridge is also
    per-client (each client links their own number via QR)."""
    return bool((mcp.config or {}).get("credentials_fields")) or _is_whatsapp_bridge(mcp)


def _is_whatsapp_bridge(mcp: MCPServer) -> bool:
    """True for the bundled WhatsApp bridge server (QR-linked per client)."""
    return "whatsapp-mcp" in (mcp.server_url_or_cmd or "")


async def _get_client_provider_connection(
    client_db: AsyncSession, client_credential_id: int, mcp_id: int
) -> ProviderConnection | None:
    result = await client_db.execute(
        select(ProviderConnection).where(
            ProviderConnection.client_credential_id == client_credential_id,
            ProviderConnection.mcp_id == mcp_id,
        )
    )
    return result.scalar_one_or_none()


# --- WhatsApp bridge (per-client QR linking) ---
WHATSAPP_BRIDGE_URL = os.environ.get("WHATSAPP_BRIDGE_URL", "http://whatsapp_bridge:8080/api/sessions")


def _whatsapp_bridge_session_url(client_credential_id: int) -> str:
    return f"{WHATSAPP_BRIDGE_URL}/{client_credential_id}"


async def _ensure_whatsapp_connection(
    client_db: AsyncSession, cred, mcp: MCPServer
) -> ProviderConnection:
    """Create (if missing) the per-client ProviderConnection row that
    `_requires_client_credentials` gates on. The real "linked" state lives in
    the bridge; this row's is_connected mirrors it for discover/call gating."""
    conn = await _get_client_provider_connection(client_db, cred.id, mcp.id)
    if conn is None:
        config = provider_config.load_provider_config(mcp)
        conn = ProviderConnection(
            client_credential_id=cred.id,
            mcp_id=mcp.id,
            provider=config.get("provider", mcp.provider or "whatsapp"),
            auth_scheme="none",
            is_connected=False,
        )
        client_db.add(conn)
        await client_db.commit()
        await client_db.refresh(conn)
    return conn


async def _sync_whatsapp_status(
    client_db: AsyncSession, conn: ProviderConnection
) -> dict:
    """Sync the bridge's link state into conn.is_connected (best-effort)."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{_whatsapp_bridge_session_url(conn.client_credential_id)}/status")
            status = resp.json() if resp.status_code == 200 else {"linked": False, "connected": False}
    except httpx.HTTPError:
        status = {"linked": False, "connected": False}
    linked = bool(status.get("linked"))
    if conn.is_connected != linked:
        conn.is_connected = linked
        await client_db.commit()
    return status