import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from datetime import datetime, timezone

from app.services import provider_auth
from tests.fixtures.presets import load_preset
from app.core.crypto import cipher


def _qb_config():
    return load_preset("quickbooks")


def test_build_authorization_url_contains_required_params():
    cfg = _qb_config()
    url = provider_auth.build_authorization_url(
        cfg,
        credentials={"client_id": "AB123", "client_secret": "CS"},
        redirect_uri="http://localhost:8001/api/v1/client/providers/callback",
        state="st-xyz",
    )
    assert url.startswith("https://appcenter.intuit.com/app/connect/oauth2")
    assert "client_id=AB123" in url
    assert "response_type=code" in url
    assert "state=st-xyz" in url
    assert "com.intuit.quickbooks.accounting" in url


def test_state_signing_roundtrip():
    state = provider_auth.make_state(42, 7)
    payload = provider_auth.verify_state(state)
    assert payload == {"cc": 42, "m": 7}


def test_build_authorization_url_merges_extra_authorize_params():
    """Provider-specific extra authorize params are merged from config — nothing
    is hardcoded in the code (e.g. Google's access_type=offline / prompt=consent)."""
    cfg = dict(_qb_config())
    cfg["auth"] = dict(cfg["auth"])
    cfg["auth"]["extra_authorize_params"] = {
        "access_type": "offline",
        "prompt": "consent",
    }
    url = provider_auth.build_authorization_url(
        cfg,
        credentials={"client_id": "AB123", "client_secret": "CS"},
        redirect_uri="http://localhost:8001/api/v1/client/providers/callback",
        state="st-xyz",
    )
    assert "access_type=offline" in url
    assert "prompt=consent" in url
    # The original params are still present.
    assert "client_id=AB123" in url
    assert "response_type=code" in url
    state = provider_auth.make_state(1, 2)
    tampered = state[:-2] + "aa"
    with pytest.raises(Exception):
        provider_auth.verify_state(tampered)


class _FakeConn:
    """Minimal stand-in matching the attributes apply_token_response touches."""
    def __init__(self):
        self.tokens_encrypted = {}
        self.credentials_encrypted = {}
        self.realm_id = ""
        self.environment = "sandbox"
        self.scope = ""
        self.token_expires_at = datetime.now(timezone.utc)
        self.refresh_token_expires_at = datetime.now(timezone.utc)
        self.is_connected = False
        self.connected_at = None


def test_apply_token_response_encrypts_and_sets_expiry():
    conn = _FakeConn()
    cfg = _qb_config()
    body = {
        "access_token": "ACCESS-XYZ",
        "refresh_token": "REFRESH-XYZ",
        "expires_in": 3600,
        "x_refresh_token_expires_in": 8700000,
        "scope": "com.intuit.quickbooks.accounting",
    }
    provider_auth.apply_token_response(conn, body, realm_id="462081636000000000", config=cfg)

    assert conn.is_connected is True
    assert conn.realm_id == "462081636000000000"
    assert conn.scope == "com.intuit.quickbooks.accounting"
    # Tokens must be encrypted (not plaintext).
    assert conn.tokens_encrypted["access_token"] != "ACCESS-XYZ"
    assert cipher.decrypt(conn.tokens_encrypted["access_token"]) == "ACCESS-XYZ"
    assert cipher.decrypt(conn.tokens_encrypted["refresh_token"]) == "REFRESH-XYZ"
    # Expiry computed from seconds.
    delta = conn.token_expires_at - datetime.now(timezone.utc)
    assert 3500 < delta.total_seconds() <= 3600
    rdelta = conn.refresh_token_expires_at - datetime.now(timezone.utc)
    assert 8699000 < rdelta.total_seconds() <= 8700000


@pytest.mark.asyncio
async def test_exchange_code_for_tokens_posts_basic_auth(monkeypatch):
    captured = {}
    cfg = _qb_config()

    class FakeResp:
        status_code = 200

        def json(self):
            return {
                "access_token": "A", "refresh_token": "R",
                "expires_in": 3600, "x_refresh_token_expires_in": 8700000,
                "scope": "com.intuit.quickbooks.accounting",
            }

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None, auth=None, headers=None):
            captured["url"] = url
            captured["data"] = data
            captured["auth"] = auth
            return FakeResp()

    monkeypatch.setattr(provider_auth.httpx, "AsyncClient", FakeClient)

    body = await provider_auth.exchange_code_for_tokens(
        cfg, code="CODE",
        redirect_uri="http://localhost:8001/cb",
        credentials={"client_id": "CID", "client_secret": "CSECRET"},
    )
    assert captured["url"] == "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
    assert captured["data"]["grant_type"] == "authorization_code"
    assert captured["data"]["code"] == "CODE"
    assert captured["auth"] == ("CID", "CSECRET")  # auth_style http_basic
    assert body["access_token"] == "A"


@pytest.mark.asyncio
async def test_exchange_code_for_tokens_body_style(monkeypatch):
    """auth_style 'body' puts client_id/secret in the form, not as Basic auth."""
    captured = {}
    cfg = dict(_qb_config())
    cfg["auth"] = dict(cfg["auth"])
    cfg["auth"]["auth_style"] = "body"

    class FakeResp:
        status_code = 200

        def json(self):
            return {"access_token": "A", "expires_in": 3600}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None, auth=None, headers=None):
            captured["data"] = data
            captured["auth"] = auth
            return FakeResp()

    monkeypatch.setattr(provider_auth.httpx, "AsyncClient", FakeClient)
    await provider_auth.exchange_code_for_tokens(
        cfg, code="CODE", redirect_uri="http://localhost:8001/cb",
        credentials={"client_id": "CID", "client_secret": "CSECRET"},
    )
    assert captured["auth"] is None
    assert captured["data"]["client_id"] == "CID"
    assert captured["data"]["client_secret"] == "CSECRET"