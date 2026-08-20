from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Dict, Any

import os
import sys
import time
import logging

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

# Ensure admin models, services, and deps can be imported (shared code lives in backend/admin).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../..", "backend/admin")))

from app.core.database import engine, Base, AsyncSessionLocal, get_db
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
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()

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
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.status == "active"))
    mcps = result.scalars().all()
    disabled_ids = set()
    if mcps:
        acc_result = await db.execute(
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
            "capabilities": {"tools": _live_catalog_for_mcp(m, db)},
            "status": m.status,
            "enabled": m.id not in disabled_ids,
            "requires_credentials": _requires_client_credentials(m),
        }
        for m in mcps
    ]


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
    before discover/call can reach it."""
    return bool((mcp.config or {}).get("credentials_fields"))


async def _get_client_provider_connection(
    db: AsyncSession, client_credential_id: int, mcp_id: int
) -> ProviderConnection | None:
    result = await db.execute(
        select(ProviderConnection).where(
            ProviderConnection.client_credential_id == client_credential_id,
            ProviderConnection.mcp_id == mcp_id,
        )
    )
    return result.scalar_one_or_none()


@app.get("/api/v1/client/mcps/{mcp_id}/tools")
async def list_mcp_tools(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not await get_mcp_access(db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")
    return {"tools": _live_catalog_for_mcp(mcp, db)}

@app.post("/api/v1/client/mcps/{mcp_id}/disconnect")
async def disconnect_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    # Revoke any stored OAuth / provider token for this client.
    conn_result = await db.execute(
        select(ProviderConnection).where(
            ProviderConnection.client_credential_id == cred.id,
            ProviderConnection.mcp_id == mcp.id,
        )
    )
    conn = conn_result.scalar_one_or_none()
    if conn and conn.is_connected:
        conn.is_connected = False
        conn.tokens_encrypted = {}
        await db.commit()
    await set_mcp_access(db, cred.id, mcp.id, enabled=False)
    return {"status": "disconnected", "mcp_id": mcp_id, "name": mcp.name}

@app.post("/api/v1/client/mcps/{mcp_id}/connect")
async def connect_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    await set_mcp_access(db, cred.id, mcp.id, enabled=True)
    return {"status": "connected", "mcp_id": mcp_id, "name": mcp.name}

@app.post("/api/v1/client/mcps/{mcp_id}/discover")
async def discover_mcp(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not await get_mcp_access(db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")

    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            tools = provider_config.get_tool_catalog(provider_config.load_provider_config(mcp))
        except provider_config.ProviderConfigError:
            tools = []
        return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": {"tools": tools, "prompts": [], "resources": []}}

    conn = None
    if _requires_client_credentials(mcp):
        conn = await _get_client_provider_connection(db, cred.id, mcp.id)
        if not conn or not conn.is_connected:
            raise HTTPException(status_code=401, detail="Provider not connected for this client")
        try:
            await provider_auth.ensure_valid_token_for_server(conn, db, mcp)
        except provider_auth.ReconnectRequiredError as e:
            raise HTTPException(status_code=401, detail=str(e))

    try:
        caps = await mcp_runtime.discover_tools(mcp, conn=conn)
    except mcp_runtime.MCPRuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"MCP discovery failed: {e}")
    mcp.capabilities = caps
    await db.commit()
    return {"status": "discovered", "transport_type": mcp.transport_type, "capabilities": caps}

@app.post("/api/v1/client/mcps/{mcp_id}/call")
async def call_mcp_tool(
    mcp_id: int,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    if not await get_mcp_access(db, cred.id, mcp.id):
        raise HTTPException(status_code=403, detail="MCP integration is disconnected for this client")

    tool_name = payload.get("tool_name", "default_tool")
    params = payload.get("params", {}) or {}

    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        # Generic platform-internal execution driven entirely by the provider config.
        try:
            config = provider_config.load_provider_config(mcp)
        except provider_config.ProviderConfigError as e:
            raise HTTPException(status_code=400, detail=f"Invalid provider config: {e}")
        conn_result = await db.execute(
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
                await provider_auth.ensure_valid_token(conn, db, config)
            except provider_auth.ReconnectRequiredError as e:
                raise HTTPException(status_code=401, detail=str(e))
        try:
            mcp_response = await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
        except provider_executor.TokenExpiredError:
            try:
                await provider_auth.refresh_tokens(conn, db, config)
            except provider_auth.ReconnectRequiredError as e:
                raise HTTPException(status_code=401, detail=str(e))
            mcp_response = await provider_executor.execute_provider_tool(mcp, tool_name, params, conn)
    else:
        conn = None
        if _requires_client_credentials(mcp):
            conn = await _get_client_provider_connection(db, cred.id, mcp.id)
            if not conn or not conn.is_connected:
                raise HTTPException(status_code=401, detail="Provider not connected for this client")
            try:
                await provider_auth.ensure_valid_token_for_server(conn, db, mcp)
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
@app.post("/api/v1/client/chat")
async def nlp_chat_endpoint(
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
):
    message = (payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")

    async def _run():
        async with AsyncSessionLocal() as session:
            return await nlp_chat(session, cred, message)

    task = await chat_tasks.submit(_run)
    return {"task_id": task.task_id, "status": task.status}


@app.get("/api/v1/client/chat/{task_id}")
async def nlp_chat_status_endpoint(task_id: str):
    task = chat_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Chat task not found or expired")
    return task.to_dict()