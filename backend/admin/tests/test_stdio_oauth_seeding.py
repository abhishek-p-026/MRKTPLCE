"""Handing OAuth results to a locally spawned (stdio) MCP server.

A local server can't be sent through a browser, so the platform runs the OAuth
flow for the client and passes the *results* — refresh token and tenant id — into
that client's own process as environment variables. These tests pin the parts
that are easy to get subtly wrong: which values reach which process, that the
platform stops refreshing once the child owns a rotating token, and that the
token store path is per-client and made usable before the spawn.
"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import shutil
import tempfile

import pytest

from app.core.crypto import cipher
from app.models.mcp import MCPServer, MCPTransportType
from app.models.provider_connection import ProviderConnection
from app.services import mcp_runtime, provider_auth


def _qb_stdio_server(token_store_dir="/tmp/qbo-test"):
    """A stdio server registered the way the admin form saves an OAuth provider."""
    return MCPServer(
        id=77, name="QuickBooks", description="", transport_type=MCPTransportType.STDIO,
        server_url_or_cmd="node /mcp-servers/quickbooks-online-mcp-server/dist/index.js",
        provider="quickbooks",
        config={
            "provider": "quickbooks",
            "auth_scheme": "oauth2_auth_code",
            "auth": {
                "authorize_url": "https://appcenter.intuit.com/app/connect/oauth2",
                "token_url": "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
                # The client types neither of these — they come out of the flow.
                "refresh_token_env": "QUICKBOOKS_REFRESH_TOKEN",
                "realm_id_env": "QUICKBOOKS_REALM_ID",
                "token_store_env": "QUICKBOOKS_TOKEN_STORE_PATH",
            },
            "credentials_fields": [
                {"name": "client_id", "label": "Client ID", "secret": False,
                 "env": "QUICKBOOKS_CLIENT_ID"},
                {"name": "client_secret", "label": "Client Secret", "secret": True,
                 "env": "QUICKBOOKS_CLIENT_SECRET"},
            ],
            "tools": [],
        },
        env_vars={
            "QUICKBOOKS_ENVIRONMENT": "production",
            "QUICKBOOKS_TOKEN_STORE_PATH": token_store_dir + "/{client_id}.env",
        },
        capabilities={},
    )


def _connection(client_id, refresh="REFRESH_A", realm="REALM_A", secret="SECRET_A"):
    return ProviderConnection(
        client_credential_id=client_id, mcp_id=77, provider="quickbooks",
        auth_scheme="oauth2_auth_code",
        credentials_encrypted={
            "client_id": "APP_ID",
            "client_secret": cipher.encrypt(secret),
        },
        tokens_encrypted={
            "access_token": cipher.encrypt("ACCESS_A"),
            "refresh_token": cipher.encrypt(refresh),
        },
        realm_id=realm, is_connected=True,
    )


def test_oauth_results_are_handed_to_the_process():
    env = mcp_runtime._build_auth_env(_qb_stdio_server(), _connection(7))
    assert env["QUICKBOOKS_REFRESH_TOKEN"] == "REFRESH_A", "the flow's refresh token"
    assert env["QUICKBOOKS_REALM_ID"] == "REALM_A", "the realm from the callback"
    assert env["QUICKBOOKS_CLIENT_ID"] == "APP_ID"
    assert env["QUICKBOOKS_CLIENT_SECRET"] == "SECRET_A", "decrypted for the child"


def test_no_access_token_is_leaked_unless_asked_for():
    """The QuickBooks server derives its own access tokens; handing it one would
    be dead weight, so it is only emitted when a config names an env var."""
    env = mcp_runtime._build_auth_env(_qb_stdio_server(), _connection(7))
    assert "ACCESS_A" not in env.values()

    srv = _qb_stdio_server()
    srv.config["auth"]["access_token_env"] = "SOME_ACCESS_TOKEN"
    env = mcp_runtime._build_auth_env(srv, _connection(7))
    assert env["SOME_ACCESS_TOKEN"] == "ACCESS_A"


def test_each_client_gets_its_own_tokens_and_token_store():
    srv = _qb_stdio_server()
    a = mcp_runtime._build_auth_env(srv, _connection(7, refresh="REFRESH_A", realm="REALM_A"))
    b = mcp_runtime._build_auth_env(srv, _connection(9, refresh="REFRESH_B", realm="REALM_B"))
    assert a["QUICKBOOKS_REFRESH_TOKEN"] != b["QUICKBOOKS_REFRESH_TOKEN"]
    assert a["QUICKBOOKS_REALM_ID"] == "REALM_A" and b["QUICKBOOKS_REALM_ID"] == "REALM_B"

    assert mcp_runtime.token_store_paths(srv, _connection(7)) == ["/tmp/qbo-test/7.env"]
    assert mcp_runtime.token_store_paths(srv, _connection(9)) == ["/tmp/qbo-test/9.env"]


def test_no_connection_means_no_credentials():
    env = mcp_runtime._build_auth_env(_qb_stdio_server(), None)
    assert env == {}


def test_a_rotated_token_forces_a_new_session():
    """The pool must not keep serving a process started with a dead token."""
    srv = _qb_stdio_server()
    before = mcp_runtime._auth_fingerprint({}, mcp_runtime._build_auth_env(srv, _connection(7, refresh="OLD")))
    after = mcp_runtime._auth_fingerprint({}, mcp_runtime._build_auth_env(srv, _connection(7, refresh="NEW")))
    assert before != after


def test_platform_stops_refreshing_once_the_child_owns_the_token():
    """Intuit rotates refresh tokens, so a second refresher would revoke the
    first. Handing the token to the child makes the child the sole owner."""
    srv = _qb_stdio_server()
    assert mcp_runtime.child_owns_refresh_token(srv.config) is True

    # A provider we call over HTTP keeps its token on the platform side.
    http_config = {"auth_scheme": "oauth2_auth_code", "auth": {"authorize_url": "x", "token_url": "y"}}
    assert mcp_runtime.child_owns_refresh_token(http_config) is False


@pytest.mark.asyncio
async def test_ensure_valid_token_is_a_noop_when_the_child_owns_it(monkeypatch):
    refreshed = []

    async def boom(conn, db, config):
        refreshed.append(True)
        return conn

    monkeypatch.setattr(provider_auth, "ensure_valid_token", boom)

    conn = _connection(7)
    await provider_auth.ensure_valid_token_for_server(conn, None, _qb_stdio_server())
    assert refreshed == [], "platform must not refresh a token the child rotates"

    # Without the handover, the platform is still responsible for refreshing.
    http_server = _qb_stdio_server()
    http_server.config["auth"].pop("refresh_token_env")
    await provider_auth.ensure_valid_token_for_server(conn, None, http_server)
    assert refreshed == [True]


@pytest.mark.asyncio
async def test_token_store_directory_is_created_before_spawn():
    """A missing directory makes the server's rotation write throw, and it only
    logs that — so every rotation would be lost and the token frozen forever."""
    base = tempfile.mkdtemp()
    target = os.path.join(base, "nested", "deeper")
    shutil.rmtree(base)  # nothing exists yet, not even the base
    srv = _qb_stdio_server(token_store_dir=target)
    srv.server_url_or_cmd = "/nonexistent-binary-for-this-test"

    try:
        with pytest.raises(Exception):
            # The spawn itself fails; we only care that the path was prepared first.
            await mcp_runtime._create_pooled(srv, _connection(7))
        assert os.path.isdir(target), "token store directory should have been created"
    finally:
        shutil.rmtree(base, ignore_errors=True)
