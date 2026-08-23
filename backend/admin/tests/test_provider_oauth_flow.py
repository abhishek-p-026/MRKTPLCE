"""End-to-end OAuth2 connect flow for a client-supplied provider account.

Covers the path a client actually walks for QuickBooks: they supply only the two
values Intuit gives them (client_id / client_secret), authorize in a popup, and
the platform derives the refresh token and realm id from the callback. Intuit's
token endpoint is stubbed at the HTTP layer so the real request construction
(HTTP Basic auth, form body, redirect_uri) is still exercised.
"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from urllib.parse import parse_qs, urlparse

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import select

from app.main import app
from app.core.crypto import cipher
from app.core.database import Base, get_db, get_client_db
from app.models.client_credential import ClientCredential, generate_client_api_key
from app.models.mcp import MCPServer, MCPTransportType, MCPServerStatus
from app.models.provider_connection import ProviderConnection
from app.services import provider_auth
from tests.fixtures.presets import load_preset

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"
engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestingSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

RAW_KEY = None
MCP_ID = None


async def override_get_db():
    async with TestingSessionLocal() as session:
        yield session


# Two-engine split: both deps resolve to the same in-memory engine so the OAuth
# flow's ProviderConnection writes (via get_client_db) are visible to the test's
# direct selects (via TestingSessionLocal) and vice-versa.
async def override_get_client_db():
    async with TestingSessionLocal() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    global RAW_KEY, MCP_ID
    original_db = app.dependency_overrides.get(get_db)
    original_client_db = app.dependency_overrides.get(get_client_db)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_client_db] = override_get_client_db
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    RAW_KEY = generate_client_api_key()
    async with TestingSessionLocal() as session:
        cred = ClientCredential(
            client_name="Acme", api_key_raw=RAW_KEY, api_key_masked="mrktplc_ck_****",
            user_id=1, is_active=True,
        )
        session.add(cred)
        # Registered by an admin straight from the bundled preset — exactly what
        # the "Start from a preset" control saves.
        mcp = MCPServer(
            name="QuickBooks", description="QuickBooks Online",
            transport_type=MCPTransportType.PLATFORM_INTERNAL,
            server_url_or_cmd="", provider="quickbooks",
            config=load_preset("quickbooks"), env_vars={}, capabilities={},
            status=MCPServerStatus.ACTIVE,
        )
        session.add(mcp)
        await session.commit()
        MCP_ID = mcp.id
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    for dep, orig in ((get_db, original_db), (get_client_db, original_client_db)):
        if orig is not None:
            app.dependency_overrides[dep] = orig
        else:
            app.dependency_overrides.pop(dep, None)


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                       headers={"X-Client-Key": RAW_KEY})


class _StubResponse:
    """Minimal stand-in for httpx.Response as provider_auth uses it."""
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"

TOKEN_RESPONSE = {
    "access_token": "ACCESS_1",
    "refresh_token": "REFRESH_1",
    "expires_in": 3600,
    "x_refresh_token_expires_in": 8726400,
    "token_type": "bearer",
}


def stub_intuit_token_endpoint(monkeypatch, captured=None):
    """Stub only Intuit's token endpoint.

    Everything else — including this test's own ASGI calls, which go through the
    same httpx.AsyncClient.post — must still reach the real implementation.
    """
    import httpx

    original_post = httpx.AsyncClient.post

    async def routed_post(self, url, *args, **kwargs):
        if str(url) != TOKEN_URL:
            return await original_post(self, url, *args, **kwargs)
        if captured is not None:
            captured.update(url=str(url), data=kwargs.get("data"), auth=kwargs.get("auth"))
        return _StubResponse(TOKEN_RESPONSE)

    monkeypatch.setattr(httpx.AsyncClient, "post", routed_post)


@pytest.mark.asyncio
async def test_config_asks_only_for_what_intuit_gives_the_client():
    async with _client() as ac:
        res = await ac.get(f"/api/v1/client/providers/{MCP_ID}/config")
    assert res.status_code == 200
    body = res.json()
    assert body["requires_redirect"] is True, "client must be sent through the OAuth popup"
    names = [f["name"] for f in body["credentials_fields"]]
    assert names == ["client_id", "client_secret"], (
        "refresh_token / realm_id are OAuth outputs and must never be asked for"
    )
    assert body["auth_scheme"] == "oauth2_auth_code"
    assert len(body["tools"]) > 0


@pytest.mark.asyncio
async def test_connect_returns_an_intuit_authorization_url():
    async with _client() as ac:
        res = await ac.post(
            f"/api/v1/client/providers/{MCP_ID}/connect",
            json={"credentials": {"client_id": "AB_CID", "client_secret": "AB_SECRET"}},
        )
    assert res.status_code == 200, res.text
    url = res.json()["authorization_url"]
    assert url.startswith("https://appcenter.intuit.com/app/connect/oauth2")
    q = parse_qs(urlparse(url).query)
    assert q["client_id"] == ["AB_CID"]
    assert q["response_type"] == ["code"]
    assert q["scope"] == ["com.intuit.quickbooks.accounting"]
    assert q["redirect_uri"] == ["http://localhost:8001/api/v1/client/providers/callback"]
    # State is signed, so the callback can trust which client it belongs to.
    assert provider_auth.verify_state(q["state"][0]) == {"cc": 1, "m": MCP_ID}

    # The secret is stored encrypted, never in the clear.
    async with TestingSessionLocal() as s:
        conn = (await s.execute(select(ProviderConnection))).scalar_one()
    assert conn.credentials_encrypted["client_secret"] != "AB_SECRET"
    assert cipher.decrypt(conn.credentials_encrypted["client_secret"]) == "AB_SECRET"
    assert conn.is_connected is False, "not connected until the callback completes"


@pytest.mark.asyncio
async def test_callback_derives_refresh_token_and_realm_id(monkeypatch):
    captured = {}
    stub_intuit_token_endpoint(monkeypatch, captured)

    async with _client() as ac:
        await ac.post(
            f"/api/v1/client/providers/{MCP_ID}/connect",
            json={"credentials": {"client_id": "AB_CID", "client_secret": "AB_SECRET"}},
        )
        state = provider_auth.make_state(1, MCP_ID)
        # Intuit redirects the browser back with the company id in `realmId`.
        res = await ac.get(
            "/api/v1/client/providers/callback",
            params={"code": "AUTH_CODE_1", "state": state, "realmId": "9876543210"},
        )
    assert res.status_code == 200, res.text

    # Real request construction was exercised, not bypassed.
    assert captured["url"] == "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
    assert captured["data"]["grant_type"] == "authorization_code"
    assert captured["data"]["code"] == "AUTH_CODE_1"
    assert captured["auth"] == ("AB_CID", "AB_SECRET"), "Intuit wants HTTP Basic"

    async with TestingSessionLocal() as s:
        conn = (await s.execute(select(ProviderConnection))).scalar_one()
    assert conn.is_connected is True
    assert conn.realm_id == "9876543210", "realm id comes from the callback, not the client"
    assert cipher.decrypt(conn.tokens_encrypted["refresh_token"]) == "REFRESH_1"
    assert cipher.decrypt(conn.tokens_encrypted["access_token"]) == "ACCESS_1"
    # Stored encrypted, never as plaintext.
    assert "REFRESH_1" not in str(conn.tokens_encrypted)


@pytest.mark.asyncio
async def test_status_reports_connection_without_leaking_secrets(monkeypatch):
    stub_intuit_token_endpoint(monkeypatch)

    async with _client() as ac:
        await ac.post(
            f"/api/v1/client/providers/{MCP_ID}/connect",
            json={"credentials": {"client_id": "AB_CID", "client_secret": "AB_SECRET"}},
        )
        await ac.get("/api/v1/client/providers/callback", params={
            "code": "C", "state": provider_auth.make_state(1, MCP_ID), "realmId": "9876543210",
        })
        res = await ac.get(f"/api/v1/client/providers/{MCP_ID}/status")

    assert res.status_code == 200
    body = res.json()
    assert body["connected"] is True
    assert body["realm_id"] == "9876543210"
    blob = res.text
    for secret in ("AB_SECRET", "REFRESH_1", "ACCESS_1"):
        assert secret not in blob, f"{secret} leaked through /status"


@pytest.mark.asyncio
async def test_callback_rejects_a_tampered_state(monkeypatch):
    async with _client() as ac:
        state = provider_auth.make_state(1, MCP_ID)
        res = await ac.get("/api/v1/client/providers/callback", params={
            "code": "C", "state": state[:-3] + "aaa", "realmId": "1",
        })
    assert res.status_code == 400
