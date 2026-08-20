import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
import pytest_asyncio
from datetime import datetime, timedelta, timezone
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.main import app
from app.core.database import Base, get_db, get_client_db
from app.core.security import get_password_hash
from app.core.crypto import cipher
from app.models.user import User, UserRole
from app.models.client_credential import ClientCredential, generate_client_api_key
from app.models.mcp import MCPServer, MCPTransportType, MCPServerStatus
from app.models.provider_connection import ProviderConnection
from tests.fixtures.presets import load_preset

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"
engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestingSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


async def override_get_db():
    async with TestingSessionLocal() as session:
        yield session


# Two-engine split: the app now has get_db (control) + get_client_db (data). In
# tests both resolve to the SAME in-memory engine so every row (control or data)
# is visible to both deps — keeping the row-insert code below unchanged.
async def override_get_client_db():
    async with TestingSessionLocal() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    original_db = app.dependency_overrides.get(get_db)
    original_client_db = app.dependency_overrides.get(get_client_db)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_client_db] = override_get_client_db
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with TestingSessionLocal() as session:
        session.add(User(
            email="testadmin@mrktplc.com", full_name="Test Admin",
            hashed_password=get_password_hash("TestAdmin123"),
            role=UserRole.ADMIN, is_active=True,
        ))
        await session.commit()
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    for dep, orig in ((get_db, original_db), (get_client_db, original_client_db)):
        if orig is not None:
            app.dependency_overrides[dep] = orig
        else:
            app.dependency_overrides.pop(dep, None)


def _qb_mcp():
    return MCPServer(
        name="QuickBooks (Sandbox)", description="QBO sandbox",
        transport_type=MCPTransportType.PLATFORM_INTERNAL,
        server_url_or_cmd="", provider="quickbooks",
        config=load_preset("quickbooks"), status=MCPServerStatus.ACTIVE,
    )


def _qb_conn(cred_id, mcp_id):
    return ProviderConnection(
        client_credential_id=cred_id, mcp_id=mcp_id,
        provider="quickbooks", auth_scheme="oauth2_auth_code",
        credentials_encrypted={"client_id": "CID", "client_secret": cipher.encrypt("CS")},
        tokens_encrypted={
            "access_token": cipher.encrypt("AT"),
            "refresh_token": cipher.encrypt("RT"),
        },
        environment="sandbox", realm_id="REALM1",
        token_expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        refresh_token_expires_at=datetime.now(timezone.utc) + timedelta(days=10),
        is_connected=True,
    )


@pytest.mark.asyncio
async def test_provider_platform_internal_discover_and_call():
    async with TestingSessionLocal() as session:
        mcp = _qb_mcp()
        session.add(mcp)
        raw_key = generate_client_api_key()
        cred = ClientCredential(
            client_name="TestClient", api_key_raw=raw_key,
            api_key_masked="mrktplc_ck_****", user_id=1, is_active=True,
        )
        session.add(cred)
        await session.commit()
        await session.refresh(mcp)
        await session.refresh(cred)

        session.add(_qb_conn(cred.id, mcp.id))
        await session.commit()
        mcp_id = mcp.id

    headers = {"X-Client-Key": raw_key}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Discover returns the platform-internal catalog (driven by config, no QB code).
        disc = await ac.post(f"/api/v1/client/mcps/{mcp_id}/discover", headers=headers)
        assert disc.status_code == 200
        tool_names = {t["name"] for t in disc.json()["capabilities"]["tools"]}
        assert "list_customers" in tool_names

        # Real call dispatches to the generic provider executor. Mock it to avoid network.
        import app.api.v1.client_gateway as gw
        async def fake_exec(mcp, tool_name, arguments, conn):
            return {"result": {"called": tool_name, "params": arguments}, "tool": tool_name, "status": 200}
        orig = gw.provider_executor.execute_provider_tool
        gw.provider_executor.execute_provider_tool = fake_exec
        try:
            call = await ac.post(
                f"/api/v1/client/mcps/{mcp_id}/call",
                headers=headers,
                json={"tool_name": "list_customers", "params": {"limit": 3}},
            )
        finally:
            gw.provider_executor.execute_provider_tool = orig
        assert call.status_code == 200
        body = call.json()
        assert body["status"] == "success"
        assert body["executed_tool"] == "list_customers"
        assert body["mcp_response"]["result"]["called"] == "list_customers"


@pytest.mark.asyncio
async def test_provider_call_requires_connection():
    async with TestingSessionLocal() as session:
        mcp = _qb_mcp()
        session.add(mcp)
        raw_key = generate_client_api_key()
        cred = ClientCredential(client_name="c", api_key_raw=raw_key, api_key_masked="****", user_id=1, is_active=True)
        session.add(cred)
        await session.commit()
        await session.refresh(mcp)
        await session.refresh(cred)
        mcp_id = mcp.id

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        call = await ac.post(
            f"/api/v1/client/mcps/{mcp_id}/call",
            headers={"X-Client-Key": raw_key},
            json={"tool_name": "list_customers", "params": {}},
        )
        assert call.status_code == 401  # not connected


@pytest.mark.asyncio
async def test_api_key_provider_gateway_call():
    """An api_key provider connects immediately and dispatches via the same generic path."""
    async with TestingSessionLocal() as session:
        mcp = MCPServer(
            name="API Key Example", description="",
            transport_type=MCPTransportType.PLATFORM_INTERNAL,
            server_url_or_cmd="", provider="api_key_example",
            config=load_preset("api_key_example"), status=MCPServerStatus.ACTIVE,
        )
        session.add(mcp)
        raw_key = generate_client_api_key()
        cred = ClientCredential(client_name="c2", api_key_raw=raw_key, api_key_masked="****", user_id=1, is_active=True)
        session.add(cred)
        await session.commit()
        await session.refresh(mcp)
        await session.refresh(cred)
        session.add(ProviderConnection(
            client_credential_id=cred.id, mcp_id=mcp.id,
            provider="api_key_example", auth_scheme="api_key",
            credentials_encrypted={"api_key": cipher.encrypt("KEY")},
            tokens_encrypted={}, environment="default", realm_id="",
            is_connected=True,
        ))
        await session.commit()
        mcp_id = mcp.id

    headers = {"X-Client-Key": raw_key}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        disc = await ac.post(f"/api/v1/client/mcps/{mcp_id}/discover", headers=headers)
        assert disc.status_code == 200
        assert "get_resource" in {t["name"] for t in disc.json()["capabilities"]["tools"]}

        import app.api.v1.client_gateway as gw
        async def fake_exec(mcp, tool_name, arguments, conn):
            return {"result": {"id": arguments.get("resource_id")}, "tool": tool_name, "status": 200}
        orig = gw.provider_executor.execute_provider_tool
        gw.provider_executor.execute_provider_tool = fake_exec
        try:
            call = await ac.post(
                f"/api/v1/client/mcps/{mcp_id}/call",
                headers=headers,
                json={"tool_name": "get_resource", "params": {"resource_id": "7"}},
            )
        finally:
            gw.provider_executor.execute_provider_tool = orig
        assert call.status_code == 200
        assert call.json()["executed_tool"] == "get_resource"