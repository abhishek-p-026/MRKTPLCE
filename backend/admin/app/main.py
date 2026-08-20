from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.logging import setup_logging
from app.core.database import engine, engine_client, Base, AsyncSessionLocal, init_db
from app.api.v1 import api_router
from app.seed import seed_initial_data

setup_logging()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create tables partitioned across the two engines. Control-plane
    # tables (users, tools, mcp_servers, ...) go on `engine` (agent_admin.db);
    # data-plane tables (provider_connections, client_mcp_access) go on
    # `engine_client` (agent_client.db). Partitioning (vs. create_all on both)
    # means a misrouted query fails loudly ("no such table") instead of silently
    # reading an empty shadow table. Models are imported here (already loaded by
    # the router imports above) so the table lists can be built without a circular
    # import — database.py must not import models.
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

    # Seed default users (control-plane) — only inserts if absent, so migrated
    # data is preserved.
    async with AsyncSessionLocal() as session:
        await seed_initial_data(session)

    yield
    # Shutdown
    await engine.dispose()
    await engine_client.dispose()

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan
)

# Set CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_V1_STR)

@app.get("/")
async def root():
    return {
        "message": f"Welcome to {settings.PROJECT_NAME}",
        "docs": "/docs",
        "api_v1": settings.API_V1_STR
    }
