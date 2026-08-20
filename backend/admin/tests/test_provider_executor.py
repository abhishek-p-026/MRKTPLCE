import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from app.services import provider_config, provider_executor
from tests.fixtures.presets import load_preset
from app.core.crypto import cipher
from app.models.mcp import MCPServer, MCPTransportType, MCPServerStatus
from app.models.provider_connection import ProviderConnection


def _qb_server():
    cfg = load_preset("quickbooks")
    return MCPServer(
        id=1, name="QuickBooks (Sandbox)", description="QBO sandbox",
        transport_type=MCPTransportType.PLATFORM_INTERNAL,
        server_url_or_cmd="", provider="quickbooks",
        config=cfg, status=MCPServerStatus.ACTIVE,
    )


def _make_conn(environment="sandbox", realm_id="REALM123"):
    return ProviderConnection(
        id=1, client_credential_id=1, mcp_id=1,
        provider="quickbooks", auth_scheme="oauth2_auth_code",
        credentials_encrypted={"client_id": "CID", "client_secret": cipher.encrypt("CS")},
        tokens_encrypted={
            "access_token": cipher.encrypt("ACCESS-TOKEN"),
            "refresh_token": cipher.encrypt("REFRESH-TOKEN"),
        },
        environment=environment, realm_id=realm_id,
        is_connected=True,
    )


class FakeResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, resp, recorder):
        self._resp = resp
        self._recorder = recorder

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, method, url, headers=None, params=None, json=None):
        self._recorder.append({"method": method, "url": url, "headers": headers, "params": params, "json": json})
        return self._resp


def _patch_httpx(monkeypatch, resp, rec):
    monkeypatch.setattr(
        provider_executor.httpx, "AsyncClient",
        lambda *a, **k: FakeClient(resp, rec),
    )


@pytest.mark.asyncio
async def test_qb_preset_tool_catalog_is_mcp_shaped():
    cfg = provider_config.load_provider_config(_qb_server())
    tools = provider_config.get_tool_catalog(cfg)
    names = {t["name"] for t in tools}
    assert {"list_customers", "get_customer", "create_invoice", "query"} <= names
    for t in tools:
        assert {"name", "description", "input_schema"} <= set(t.keys())
        # http templates are stripped from the public catalog.
        assert "http" not in t


@pytest.mark.asyncio
async def test_qb_preset_executes_via_generic_executor(monkeypatch):
    """QuickBooks works purely from its preset config — no QB-specific code."""
    rec = []
    resp = FakeResp(200, {"QueryResponse": {"Customer": []}})
    _patch_httpx(monkeypatch, resp, rec)

    result = await provider_executor.execute_provider_tool(
        _qb_server(), "list_customers", {"limit": 5}, _make_conn()
    )
    call = rec[0]
    assert call["method"] == "GET"
    assert "sandbox-quickbooks.api.intuit.com/v3/company/REALM123/query" in call["url"]
    assert call["headers"]["Authorization"] == "Bearer ACCESS-TOKEN"
    assert "SELECT * FROM Customer MAXRESULTS 5" in call["params"]["query"]
    # extra_query (minorversion=70) is merged into every call.
    assert call["params"]["minorversion"] == "70"
    assert result["status"] == 200


@pytest.mark.asyncio
async def test_qb_query_tool_uses_query_param(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(200, {"QueryResponse": {}}), rec)
    await provider_executor.execute_provider_tool(
        _qb_server(), "query", {"query": "SELECT COUNT(*) FROM Invoice"}, _make_conn()
    )
    assert rec[0]["params"]["query"] == "SELECT COUNT(*) FROM Invoice"


@pytest.mark.asyncio
async def test_qb_create_customer_posts_body(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(200, {"Customer": {"Id": "1"}}), rec)
    body = {"DisplayName": "Acme"}
    await provider_executor.execute_provider_tool(
        _qb_server(), "create_customer", {"body": body}, _make_conn()
    )
    call = rec[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/customer")
    assert call["json"] == body
    assert call["headers"]["Content-Type"] == "application/json"


@pytest.mark.asyncio
async def test_qb_401_raises_token_expired(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(401, {"error": "invalid_token"}), rec)
    with pytest.raises(provider_executor.TokenExpiredError):
        await provider_executor.execute_provider_tool(
            _qb_server(), "list_customers", {}, _make_conn()
        )


@pytest.mark.asyncio
async def test_qb_production_uses_production_host(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(200, {"QueryResponse": {}}), rec)
    await provider_executor.execute_provider_tool(
        _qb_server(), "list_accounts", {}, _make_conn(environment="production")
    )
    assert "quickbooks.api.intuit.com" in rec[0]["url"]
    assert "sandbox" not in rec[0]["url"]


# --- API-key provider (no OAuth, no refresh, header injection) ---

def _api_key_server():
    cfg = load_preset("api_key_example")
    return MCPServer(
        id=2, name="API Key Example", description="",
        transport_type=MCPTransportType.PLATFORM_INTERNAL,
        server_url_or_cmd="", provider="api_key_example",
        config=cfg, status=MCPServerStatus.ACTIVE,
    )


def _api_key_conn():
    return ProviderConnection(
        id=2, client_credential_id=1, mcp_id=2,
        provider="api_key_example", auth_scheme="api_key",
        credentials_encrypted={"api_key": cipher.encrypt("KEY123")},
        tokens_encrypted={},
        environment="default", realm_id="",
        is_connected=True,
    )


@pytest.mark.asyncio
async def test_api_key_provider_executor(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(200, {"id": "1"}), rec)
    result = await provider_executor.execute_provider_tool(
        _api_key_server(), "get_resource", {"resource_id": "42"}, _api_key_conn()
    )
    call = rec[0]
    assert call["method"] == "GET"
    assert call["url"].endswith("/resources/42")
    # API key injected into the configured header, no Bearer.
    assert call["headers"]["X-API-Key"] == "KEY123"
    assert "Authorization" not in call["headers"]
    # No refresh attempted on 401 for api_key providers.
    assert result["status"] == 200


@pytest.mark.asyncio
async def test_api_key_401_returns_error_envelope(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(401, {"error": "nope"}), rec)
    # Must NOT raise TokenExpiredError (that is oauth2-only).
    result = await provider_executor.execute_provider_tool(
        _api_key_server(), "get_resource", {"resource_id": "1"}, _api_key_conn()
    )
    assert result["isError"] is True
    assert result["status"] == 401


# --- WhatsApp Cloud API preset (non-secret cred in URL, secret as Bearer header) ---

def _whatsapp_server():
    cfg = load_preset("whatsapp")
    return MCPServer(
        id=3, name="WhatsApp Cloud", description="",
        transport_type=MCPTransportType.PLATFORM_INTERNAL,
        server_url_or_cmd="", provider="whatsapp",
        config=cfg, status=MCPServerStatus.ACTIVE,
    )


def _whatsapp_conn():
    return ProviderConnection(
        id=3, client_credential_id=1, mcp_id=3,
        provider="whatsapp", auth_scheme="api_key",
        # access_token is secret (encrypted); phone_number_id is non-secret (plaintext)
        credentials_encrypted={
            "access_token": cipher.encrypt("META_TOKEN_123"),
            "phone_number_id": "PHONENUMID_456",
        },
        tokens_encrypted={}, environment="default", realm_id="",
        is_connected=True,
    )


@pytest.mark.asyncio
async def test_whatsapp_preset_substitutes_phone_id_and_bearer(monkeypatch):
    rec = []
    _patch_httpx(monkeypatch, FakeResp(200, {"success": True}), rec)
    await provider_executor.execute_provider_tool(
        _whatsapp_server(), "send_text", {"to": "15551234567", "body": "hi"}, _whatsapp_conn()
    )
    call = rec[0]
    # Non-secret credential (phone_number_id) is substituted into the base URL.
    assert "graph.facebook.com/v18.0/PHONENUMID_456/messages" in call["url"]
    # Secret credential (access_token) is injected as a Bearer header…
    assert call["headers"]["Authorization"] == "Bearer META_TOKEN_123"
    # …and is NEVER leaked into the URL or query string.
    assert "META_TOKEN_123" not in call["url"]
    assert "META_TOKEN_123" not in str(call["params"])
    # The send_text tool's body template substituted the to/body args into a dict.
    assert call["json"]["to"] == "15551234567"
    assert call["json"]["text"]["body"] == "hi"
    assert call["json"]["messaging_product"] == "whatsapp"