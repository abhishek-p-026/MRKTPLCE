from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Dict, Any

import os
import sys
import time
import logging
import httpx

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

# Ensure admin models, services, and deps can be imported (shared code lives in backend/admin).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../..", "backend/admin")))

from app.core.database import (
    engine, engine_client, Base, AsyncSessionLocal, ClientSessionLocal, get_db, get_client_db, init_db,
)
from app.core.logging import setup_logging
from app.api.deps import verify_client_credential
from app.models.client_credential import ClientCredential
from app.models.tool import OpenSourceTool
from app.models.mcp import MCPServer, MCPTransportType
from app.models.third_party_api import ThirdPartyAPI
from app.models.provider_connection import ProviderConnection
from app.models.client_mcp_access import ClientMCPAccess
from app.services import mcp_runtime, provider_config, provider_auth, provider_executor
from app.services.client_mcp_access import get_mcp_access, set_mcp_access
from app.services.chat import ChatError, nlp_chat
from app.services.chat_history import (
    ChatHistoryError,
    add_message,
    delete_thread,
    get_or_create_thread,
    list_messages,
    list_threads,
)

# chat_tasks lives in the *client* app/services/ directory, not admin's. Since
# admin's app.services is on sys.path first, a normal import would fail.
import importlib.util as _ilu
_ct_spec = _ilu.spec_from_file_location(
    "chat_tasks",
    os.path.join(os.path.dirname(__file__), "services", "chat_tasks.py"),
)
chat_tasks = _ilu.module_from_spec(_ct_spec)
_ct_spec.loader.exec_module(chat_tasks)
from app.api.v1.providers import router as providers_router

setup_logging()

_request_log = logging.getLogger("http.request")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Partitioned create_all across the two engines (mirrors admin): control-plane
    # tables on `engine` (agent_admin.db), data-plane tables on `engine_client`
    # (agent_client.db). The client backend reads MCPServer/ClientCredential from
    # the control plane and reads/writes ProviderConnection/ClientMCPAccess on
    # the data plane.
    from app.models.user import User
    from app.models.tool import OpenSourceTool
    from app.models.mcp import MCPServer
    from app.models.third_party_api import ThirdPartyAPI
    from app.models.client_credential import ClientCredential
    from app.models.provider_connection import ProviderConnection
    from app.models.client_mcp_access import ClientMCPAccess
    from app.models.chat import ChatThread, ChatMessage

    control_tables = [
        User.__table__, OpenSourceTool.__table__, MCPServer.__table__,
        ThirdPartyAPI.__table__, ClientCredential.__table__,
    ]
    data_tables = [
        ProviderConnection.__table__, ClientMCPAccess.__table__,
        ChatThread.__table__, ChatMessage.__table__,
    ]

    # Fresh-clone safe: init_db creates the file + empty tables only if the
    # database is absent; an existing database is preserved as-is.
    await init_db(engine, control_tables, label="control plane (agent_admin.db)")
    await init_db(engine_client, data_tables, label="data plane (agent_client.db)")
    yield
    await engine.dispose()
    await engine_client.dispose()

app = FastAPI(
    title="Agent Client API Service",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RequestLogMiddleware(BaseHTTPMiddleware):
    """Log every request with method/path/status/duration, plus a truncated
    body for the chat / MCP call endpoints (headers are never logged)."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        # Silently pass through Docker healthcheck pings — they fire every 10s
        # and flood the logs with zero diagnostic value.
        if path == "/" and request.method == "GET":
            return await call_next(request)
        body = b""
        if request.method in ("POST", "PUT", "PATCH"):
            body = await request.body()
        start = time.time()
        response = await call_next(request)
        duration_ms = round((time.time() - start) * 1000, 1)
        if path.startswith("/api/v1/client") and (path.endswith("/chat") or "/mcps/" in path):
            _request_log.info(
                "%s %s %s %sms body=%s",
                request.method, path, response.status_code, duration_ms,
                body[:500].decode("utf-8", "replace"),
            )
        else:
            _request_log.info("%s %s %s %sms", request.method, path, response.status_code, duration_ms)
        return response


app.add_middleware(RequestLogMiddleware)

# Reuse the shared generic provider connection router under the same /api/v1 prefix.
app.include_router(providers_router, prefix="/api/v1")

@app.get("/")
async def root():
    return {
        "message": "Agent Client Gateway API Service",
        "status": "operational",
        "docs": "/docs"
    }

@app.post("/api/v1/client/auth/verify")
async def verify_credential(cred: ClientCredential = Depends(verify_client_credential)):
    return {
        "status": "valid",
        "client_name": cred.client_name,
        "masked_key": cred.api_key_masked,
        "scopes": cred.scopes
    }

# --- 3rd Party APIs Section ---
@app.get("/api/v1/client/services")
async def list_services(
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.status == "active"))
    apis = result.scalars().all()
    return [
        {
            "id": api.id,
            "service_name": api.service_name,
            "slug": api.slug,
            "provider": api.provider,
            "base_url": api.base_url,
            "auth_type": api.auth_type,
            "rate_limit_rpm": api.rate_limit_rpm,
            "status": api.status
        }
        for api in apis
    ]

@app.post("/api/v1/client/services/{slug}/call")
async def call_service(
    slug: str,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.slug == slug))
    api_obj = result.scalar_one_or_none()
    if not api_obj or api_obj.status != "active":
        raise HTTPException(status_code=404, detail=f"Service '{slug}' not found or inactive")

    return {
        "status": "success",
        "client": cred.client_name,
        "service": api_obj.service_name,
        "provider": api_obj.provider,
        "request_payload": payload,
        "response": {
            "message": f"Proxied call to {api_obj.service_name} at {api_obj.base_url}",
            "result": f"Successfully executed {api_obj.service_name} request",
            "data": payload
        }
    }

# --- MCP Integrations Section ---
@app.get("/api/v1/client/mcps")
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
    client_db: AsyncSession, cred: ClientCredential, mcp: MCPServer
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


@app.post("/api/v1/client/mcps/{mcp_id}/whatsapp/link")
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


@app.get("/api/v1/client/mcps/{mcp_id}/whatsapp/qr")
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


@app.get("/api/v1/client/mcps/{mcp_id}/whatsapp/status")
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


@app.post("/api/v1/client/mcps/{mcp_id}/whatsapp/unlink")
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


@app.get("/api/v1/client/mcps/{mcp_id}/tools")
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

@app.post("/api/v1/client/mcps/{mcp_id}/disconnect")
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

@app.post("/api/v1/client/mcps/{mcp_id}/connect")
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

@app.post("/api/v1/client/mcps/{mcp_id}/discover")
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
    mcp.capabilities = caps
    await db.commit()
    return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": caps}

@app.post("/api/v1/client/mcps/{mcp_id}/call")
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

# --- Open Source Tools Section ---
@app.get("/api/v1/client/tools")
async def list_tools(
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
            "execution_type": t.execution_type,
            "parameters_schema": t.parameters_schema,
            "status": t.status
        }
        for t in tools
    ]

@app.post("/api/v1/client/tools/{slug}/execute")
async def execute_tool(
    slug: str,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.slug == slug))
    tool = result.scalar_one_or_none()
    if not tool or tool.status != "active":
        raise HTTPException(status_code=404, detail=f"Tool '{slug}' not found or inactive")

    return {
        "status": "success",
        "client": cred.client_name,
        "tool_name": tool.name,
        "execution_type": tool.execution_type,
        "inputs": payload,
        "output": f"Successfully executed tool '{tool.name}' ({tool.execution_type}) with payload: {payload}"
    }

# --- NLP Chat Section ---
# Durable chat history lives on the data plane (agent_client.db): the user
# message and thread are persisted synchronously here, the assistant reply is
# written by the background task when nlp_chat finishes (or the error text if it
# raises). The in-memory task registry (chat_tasks.py) is only for polling.
@app.post("/api/v1/client/chat")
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

    async def _run():
        # Open both sessions manually (this route doesn't use Depends): the
        # control-plane session (MCPServer reads) + the data-plane session
        # (ProviderConnection reads + token refresh), per the two-engine split.
        async with AsyncSessionLocal() as session, ClientSessionLocal() as client_session:
            try:
                result = await nlp_chat(session, client_session, cred, message)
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
            )
            return result

    task = await chat_tasks.submit(_run, owner_id=cred.id)
    return {"task_id": task.task_id, "status": task.status, "thread_id": thread_id}


@app.get("/api/v1/client/chat/threads")
async def nlp_chat_threads_endpoint(
    cred: ClientCredential = Depends(verify_client_credential),
    client_db: AsyncSession = Depends(get_client_db),
):
    return await list_threads(client_db, cred.id)


@app.get("/api/v1/client/chat/history")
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


@app.delete("/api/v1/client/chat/history")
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


@app.get("/api/v1/client/chat/{task_id}")
async def nlp_chat_status_endpoint(
    task_id: str,
    cred: ClientCredential = Depends(verify_client_credential),
):
    task = chat_tasks.get(task_id, owner_id=cred.id)
    if not task:
        raise HTTPException(status_code=404, detail="Chat task not found or expired")
    return task.to_dict()