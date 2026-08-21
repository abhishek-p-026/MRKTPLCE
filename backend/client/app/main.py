from contextlib import asynccontextmanager

import os
import re
import sys
import time
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

# Ensure admin models, services, and deps can be imported (shared code lives in backend/admin).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../..", "backend/admin")))

from app.core.database import (
    engine, engine_client, init_db,
)
from app.core.logging import setup_logging
from app.api.v1.providers import router as providers_router

# Client-owned modular routers (see app/gateway/ for the split). Resolved under
# the merged `app` namespace like admin's app.api.v1 — admin has no `app.gateway`
# subpackage, so this always picks up the client's copy.
from app.gateway.v1 import api_router as client_api_router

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
        # Chat task status polls (GET /api/v1/client/chat/{task_id}) are fired by
        # the frontend every ~2s while a task runs — logging one line per poll
        # just floods the logs. Skip them entirely; the POST /chat line plus the
        # task-done line carry the actual signal.
        if request.method == "GET" and re.match(r"^/api/v1/client/chat/[0-9a-f]{32}$", path):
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
# Client gateway routers (auth, services, mcps, whatsapp, tools, chat).
app.include_router(client_api_router, prefix="/api/v1")


@app.get("/")
async def root():
    return {
        "message": "Agent Client Gateway API Service",
        "status": "operational",
        "docs": "/docs"
    }