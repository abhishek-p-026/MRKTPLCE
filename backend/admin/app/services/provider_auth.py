"""Generic OAuth2 authorization-code flow helpers for platform-internal providers.

Hand-rolled with ``httpx`` (Intuit-style token endpoint: form-urlencoded POST
with HTTP Basic auth, but ``auth_style`` is configurable per provider) plus
``itsdangerous`` for a signed, timestamped ``state`` parameter (CSRF protection).

Provider-specific values (authorize/token/revoke URLs, scope, refresh-token
rotation, refresh-expiry field name) are read from the provider config, so
this module is provider-agnostic — QuickBooks works purely from its
``MCPServer.config`` provider contract.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import cipher
from app.models.provider_connection import ProviderConnection

logger = logging.getLogger(__name__)

STATE_SALT = "provider-oauth-state"
STATE_MAX_AGE_SECONDS = 600
DEFAULT_SCOPE = ""


class ReconnectRequiredError(Exception):
    """Raised when a token refresh fails and the user must re-authorize."""


class HTTPErrorLike(Exception):
    def __init__(self, status_code: int, body: Any) -> None:
        super().__init__(f"Provider OAuth HTTP {status_code}: {body}")
        self.status_code = status_code
        self.body = body


def _state_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.SECRET_KEY, salt=STATE_SALT)


def make_state(client_credential_id: int, mcp_id: int) -> str:
    return _state_serializer().dumps({"cc": client_credential_id, "m": mcp_id})


def verify_state(state: str) -> dict:
    return _state_serializer().loads(state, max_age=STATE_MAX_AGE_SECONDS)


def _resolve_client_credentials(config: dict, credentials: dict) -> dict:
    """OAuth ``client_id`` / ``client_secret`` for auth and token requests.

    Usually carried directly in ``credentials`` (``client_id``/``client_secret``
    fields). A config with ``auth.keys_file_field`` instead stores the whole
    provider keys file in one paste field (e.g. Google's ``gcp-oauth.keys.json``
    with a ``web``/``installed`` object) — unpack the client creds from it.
    """
    keys_field = (config.get("auth") or {}).get("keys_file_field")
    if keys_field and credentials.get(keys_field):
        raw = credentials.get(keys_field)
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:  # noqa: BLE001
            return {"client_id": "", "client_secret": ""}
        node = (data or {}).get("web") or (data or {}).get("installed") or {}
        if node.get("client_id"):
            return {
                "client_id": node.get("client_id", ""),
                "client_secret": node.get("client_secret", ""),
            }
    return {
        "client_id": credentials.get("client_id", ""),
        "client_secret": credentials.get("client_secret", ""),
    }


def _auth(config: dict, credentials: dict) -> tuple[str | None, tuple | None, dict]:
    """Return (extra_form_data, http_basic_tuple, form_data) for a token request."""
    auth_cfg = config.get("auth") or {}
    style = auth_cfg.get("auth_style", "http_basic")
    creds = _resolve_client_credentials(config, credentials)
    client_id = creds.get("client_id", "")
    client_secret = creds.get("client_secret", "")
    form: dict[str, Any] = {}
    http_basic: tuple | None = None
    if style == "body":
        form["client_id"] = client_id
        if client_secret:
            form["client_secret"] = client_secret
    else:  # http_basic (default)
        http_basic = (client_id, client_secret)
    return form, http_basic


def build_authorization_url(
    config: dict, credentials: dict, redirect_uri: str, state: str
) -> str:
    auth_cfg = config.get("auth") or {}
    creds = _resolve_client_credentials(config, credentials)
    params = {
        "client_id": creds.get("client_id", ""),
        "scope": auth_cfg.get("scope", DEFAULT_SCOPE),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
    }
    # Merge any provider-specific extra authorize params (e.g. Google's
    # access_type=offline / prompt=consent, Slack's user_scope). Entirely
    # config-driven — no provider names or values are hardcoded here.
    for k, v in (auth_cfg.get("extra_authorize_params") or {}).items():
        params[k] = str(v)
    return f"{auth_cfg['authorize_url']}?{urlencode(params)}"


async def exchange_code_for_tokens(
    config: dict, code: str, redirect_uri: str, credentials: dict
) -> dict[str, Any]:
    """Exchange an authorization code for access + refresh tokens."""
    auth_cfg = config.get("auth") or {}
    data, http_basic = _auth(config, credentials)
    data["grant_type"] = "authorization_code"
    data["code"] = code
    data["redirect_uri"] = redirect_uri
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            auth_cfg["token_url"],
            data=data,
            auth=http_basic,
            headers={"Accept": "application/json"},
        )
    if resp.status_code >= 400:
        raise HTTPErrorLike(resp.status_code, _safe_json(resp))
    return _safe_json(resp)


def _decrypted_credentials(conn: ProviderConnection) -> dict:
    creds: dict[str, Any] = {}
    for k, v in (conn.credentials_encrypted or {}).items():
        if isinstance(v, str) and v:
            try:
                creds[k] = cipher.decrypt(v)
                continue
            except Exception:  # noqa: BLE001
                pass
        creds[k] = v
    return creds


async def refresh_tokens(
    conn: ProviderConnection, client_db: AsyncSession, config: dict
) -> ProviderConnection:
    """Refresh the access token. If ``config.auth.token_rotates`` is true (Intuit),
    the new refresh_token is also stored. On failure, marks the connection
    disconnected and raises ``ReconnectRequiredError``.

    ``client_db`` is the data-plane session (→ agent_client.db): a
    ``ProviderConnection`` row is read/mutated/committed here.
    """
    auth_cfg = config.get("auth") or {}
    creds = _decrypted_credentials(conn)
    refresh_token = ""
    tokens = conn.tokens_encrypted or {}
    if tokens.get("refresh_token"):
        refresh_token = cipher.decrypt(tokens["refresh_token"])
    if not refresh_token:
        conn.is_connected = False
        await client_db.commit()
        raise ReconnectRequiredError("No refresh token to refresh")

    data, http_basic = _auth(config, creds)
    data["grant_type"] = "refresh_token"
    data["refresh_token"] = refresh_token
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            auth_cfg["token_url"],
            data=data,
            auth=http_basic,
            headers={"Accept": "application/json"},
        )

    if resp.status_code >= 400:
        conn.is_connected = False
        await client_db.commit()
        raise ReconnectRequiredError(f"Token refresh failed: {_safe_json(resp)}")

    body = _safe_json(resp)
    apply_token_response(conn, body, conn.realm_id, config)
    await client_db.commit()
    await client_db.refresh(conn)
    return conn


async def revoke_tokens(conn: ProviderConnection, config: dict) -> None:
    """Best-effort revoke both tokens at the provider. Ignores network failures."""
    auth_cfg = config.get("auth") or {}
    revoke_url = auth_cfg.get("revoke_url")
    if not revoke_url:
        return
    creds = _decrypted_credentials(conn)
    _, http_basic = _auth(config, creds)
    tokens = conn.tokens_encrypted or {}
    tok_list = []
    for key in ("access_token", "refresh_token"):
        if tokens.get(key):
            try:
                tok_list.append(cipher.decrypt(tokens[key]))
            except Exception:  # noqa: BLE001
                pass
    async with httpx.AsyncClient(timeout=30.0) as client:
        for tok in tok_list:
            try:
                await client.post(
                    revoke_url,
                    data={"token": tok},
                    auth=http_basic,
                    headers={"Accept": "application/json"},
                )
            except httpx.HTTPError:
                continue


def _as_utc(dt: datetime) -> datetime:
    """Normalize a datetime to offset-aware UTC (SQLite may return naive values)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def ensure_valid_token(
    conn: ProviderConnection, client_db: AsyncSession, config: dict
) -> ProviderConnection:
    """Refresh the access token if it expires within 60s. No-op for non-oauth2.

    ``client_db`` is the data-plane session (→ agent_client.db).
    """
    if config.get("auth_scheme") != "oauth2_auth_code":
        return conn
    now = datetime.now(timezone.utc)
    expires = _as_utc(conn.token_expires_at)
    if conn.is_connected and (not expires or expires <= now + timedelta(seconds=60)):
        await refresh_tokens(conn, client_db, config)
    return conn


async def ensure_valid_token_for_server(
    conn: ProviderConnection | None, client_db: AsyncSession, mcp
) -> ProviderConnection | None:
    """Refresh a soon-to-expire OAuth2 access token for a *generic* MCP server
    (stdio/sse/streamable-HTTP) before the runtime opens a connection with it.

    Unlike ``ensure_valid_token`` this reads the raw ``mcp.config`` rather than
    a validated provider config, so it works for servers registered through the
    simple admin form (which carry no ``tools`` catalog). No-op when there is no
    connection or the server does not use oauth2.
    """
    if conn is None:
        return None
    config = mcp.config or {}
    if config.get("auth_scheme") != "oauth2_auth_code":
        return conn
    # Imported here to avoid a circular import at module load.
    from app.services.mcp_runtime import child_owns_refresh_token

    if child_owns_refresh_token(config):
        # The spawned server holds the refresh token and rotates it itself.
        # Refreshing here too would hand out a second rotation of the same
        # token and revoke whichever copy lost the race.
        return conn
    return await ensure_valid_token(conn, client_db, config)


def apply_token_response(
    conn: ProviderConnection, body: dict, realm_id: str, config: dict
) -> None:
    """Populate a connection from a successful auth-code/refresh token response."""
    auth_cfg = config.get("auth") or {}
    now = datetime.now(timezone.utc)
    tokens = dict(conn.tokens_encrypted or {})
    tokens["access_token"] = cipher.encrypt(body["access_token"])
    if body.get("refresh_token"):
        tokens["refresh_token"] = cipher.encrypt(body["refresh_token"])
    conn.tokens_encrypted = tokens
    conn.realm_id = realm_id or conn.realm_id
    conn.scope = body.get("scope", conn.scope or auth_cfg.get("scope", ""))
    conn.token_expires_at = now + timedelta(seconds=int(body.get("expires_in", 3600)))
    refresh_field = auth_cfg.get("refresh_expires_in_field", "x_refresh_token_expires_in")
    refresh_secs = body.get(refresh_field, body.get("refresh_expires_in", 8700000))
    conn.refresh_token_expires_at = now + timedelta(seconds=int(refresh_secs))
    conn.is_connected = True
    conn.connected_at = now


async def get_connection(
    client_db: AsyncSession, client_credential_id: int, mcp_id: int
) -> ProviderConnection | None:
    """Look up a client's provider connection on the data-plane session (→ agent_client.db)."""
    result = await client_db.execute(
        select(ProviderConnection).where(
            ProviderConnection.client_credential_id == client_credential_id,
            ProviderConnection.mcp_id == mcp_id,
        )
    )
    return result.scalar_one_or_none()


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return resp.text