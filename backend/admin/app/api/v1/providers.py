"""Generic platform-internal provider connection router (client-facing).

Replaces the QuickBooks-specific ``quickbooks.py``. Every provider behavior is
read from the MCPServer's config (a JSON document stored on the row), so this
router is fully provider-agnostic — no ``provider == "quickbooks"`` branches.

All endpoints are protected by the shared ``verify_client_credential`` dependency
(``X-Client-Key`` header). The client supplies their own credentials; the
platform stores secret values + tokens Fernet-encrypted.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import cipher
from app.core.database import get_db, get_client_db
from app.api.deps import verify_client_credential
from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer
from app.models.provider_connection import ProviderConnection
from app.schemas.provider import (
    ProviderConfigResponse,
    ProviderConnectRequest,
    ProviderConnectResponse,
    ProviderCredentialsField,
    ProviderEnvironment,
    ProviderRefreshResponse,
    ProviderStatus,
    ProviderToolPublic,
)
from app.services import mcp_runtime, provider_auth, provider_config
from app.services.client_mcp_access import set_mcp_access

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/client/providers", tags=["Provider Connections"])


def _resolve_realm_id(config: dict, conn: ProviderConnection, realm_id_query: str) -> str:
    """Resolve the provider realm_id per ``config.realm_id_source``."""
    source = config.get("realm_id_source") or "none"
    if source == "callback_query":
        return realm_id_query or ""
    if str(source).startswith("credentials_field:"):
        field = str(source).split(":", 1)[1]
        return (conn.credentials_encrypted or {}).get(field, "") or ""
    return ""


def _resolve_redirect_uri(config: dict) -> str:
    return config.get("redirect_uri") or provider_config._resolve_redirect_uri(config)


def _clear_token_store(mcp: MCPServer, conn: ProviderConnection) -> None:
    """Drop the file a spawned server persists this client's rotated tokens to.

    That file takes precedence over the credentials we inject, so a stale one
    would silently override a freshly authorized token and leave the client
    connected to nothing. Removing it on (dis)connect makes the next spawn pick
    up whatever the platform just stored.
    """
    for path in mcp_runtime.token_store_paths(mcp, conn):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:  # noqa: BLE001
            logger.warning("could not clear token store %s: %s", path, e)


@router.get("/{mcp_id}/config", response_model=ProviderConfigResponse)
async def get_provider_config(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
):
    """Return the public-safe provider config so the client UI can render the
    connect panel dynamically. Contains NO secret values."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    try:
        config = provider_config.load_provider_config(mcp)
    except provider_config.ProviderConfigError as e:
        raise HTTPException(status_code=400, detail=f"Invalid provider config: {e}")

    return ProviderConfigResponse(
        provider=config.get("provider", mcp.provider or ""),
        name=config.get("name"),
        auth_scheme=config.get("auth_scheme"),
        requires_redirect=provider_config.requires_redirect(config),
        credentials_fields=[
            ProviderCredentialsField(
                name=f.get("name", ""),
                label=f.get("label", ""),
                type=f.get("type", "text"),
                secret=bool(f.get("secret")),
                options=f.get("options"),
            )
            for f in provider_config.get_credentials_fields(config)
        ],
        environments=[
            ProviderEnvironment(name=e.get("name", ""), base_url=e.get("base_url", ""))
            for e in (config.get("environments") or [])
        ],
        default_environment=config.get("default_environment"),
        tools=[
            ProviderToolPublic(
                name=t.get("name", ""),
                description=t.get("description", ""),
                input_schema=t.get("input_schema") or {"type": "object", "properties": {}},
            )
            for t in provider_config.get_tool_catalog(config)
        ],
    )


@router.post("/{mcp_id}/connect", response_model=ProviderConnectResponse)
async def connect_provider(
    mcp_id: int,
    body: ProviderConnectRequest,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    """Store the client's provider credentials and either return the OAuth2
    authorization URL (oauth2_auth_code) or mark the connection connected
    (api_key / none)."""
    result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = result.scalar_one_or_none()
    if not mcp or mcp.status != "active":
        raise HTTPException(status_code=404, detail="MCP server not found or inactive")
    try:
        config = provider_config.load_provider_config(mcp)
    except provider_config.ProviderConfigError as e:
        raise HTTPException(status_code=400, detail=f"Invalid provider config: {e}")

    auth_scheme = config.get("auth_scheme")
    field_names = set(provider_config.get_credentials_field_names(config))
    credentials: dict = {}
    for k, v in (body.credentials or {}).items():
        # Accept only known credential fields; ignore anything else.
        if not field_names or k in field_names:
            credentials[k] = v

    # Encrypt secret credential values; keep non-secret ones plaintext.
    encrypted_creds: dict = {}
    secret_names = {
        f.get("name") for f in provider_config.get_credentials_fields(config) if f.get("secret")
    }
    for k, v in credentials.items():
        if k in secret_names and isinstance(v, str) and v:
            encrypted_creds[k] = cipher.encrypt(v)
        else:
            encrypted_creds[k] = v

    env = body.environment or config.get("default_environment") or ""

    conn = await provider_auth.get_connection(client_db, cred.id, mcp.id)
    if not conn:
        conn = ProviderConnection(
            client_credential_id=cred.id,
            mcp_id=mcp.id,
            provider=config.get("provider", mcp.provider or ""),
            auth_scheme=auth_scheme,
            credentials_encrypted=encrypted_creds,
            environment=env,
            is_connected=False,
        )
        client_db.add(conn)
    else:
        conn.credentials_encrypted = encrypted_creds
        conn.provider = config.get("provider", mcp.provider or "")
        conn.auth_scheme = auth_scheme
        conn.environment = env
    await client_db.commit()

    if provider_config.requires_redirect(config):
        # New auth is pending until the callback completes.
        conn.is_connected = False
        await client_db.commit()
        state = provider_auth.make_state(cred.id, mcp.id)
        redirect_uri = _resolve_redirect_uri(config)
        auth_url = provider_auth.build_authorization_url(config, credentials, redirect_uri, state)
        return ProviderConnectResponse(authorization_url=auth_url, state=state)

    # api_key / none: connected immediately, no OAuth round-trip.
    conn.is_connected = True
    conn.connected_at = datetime.now(timezone.utc)
    await client_db.commit()
    # Successful connect also enables the MCP integration for this client, so
    # the paste-credentials flow works without a separate "Reconnect" click.
    await set_mcp_access(client_db, cred.id, mcp.id, enabled=True)
    # Materialize `file`-template credentials (e.g. Gmail keys/tokens) right
    # away so the per-client files exist at connect time, before any tool call.
    mcp_runtime.materialize_cred_files(config, conn)
    return ProviderConnectResponse(connected=True)


@router.get("/callback", response_class=HTMLResponse)
async def provider_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
    realmId: str = Query(""),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    """OAuth2 authorization-code callback. Hit by the browser (the provider
    popup), not with an X-Client-Key — the link back to a client credential is
    via the signed ``state``."""
    try:
        payload = provider_auth.verify_state(state)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")

    conn = await provider_auth.get_connection(client_db, payload["cc"], payload["m"])
    if not conn:
        raise HTTPException(status_code=404, detail="No pending connection for this state")

    mcp_result = await db.execute(select(MCPServer).where(MCPServer.id == payload["m"]))
    mcp = mcp_result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server no longer exists")
    try:
        config = provider_config.load_provider_config(mcp)
    except provider_config.ProviderConfigError as e:
        raise HTTPException(status_code=400, detail=f"Invalid provider config: {e}")

    realm_id = _resolve_realm_id(config, conn, realmId)
    if config.get("realm_id_source") == "callback_query" and not realm_id:
        raise HTTPException(status_code=400, detail="Provider did not return a realmId")

    credentials = provider_auth._decrypted_credentials(conn)
    redirect_uri = _resolve_redirect_uri(config)
    try:
        token_body = await provider_auth.exchange_code_for_tokens(
            config, code, redirect_uri, credentials
        )
    except provider_auth.HTTPErrorLike as e:
        raise HTTPException(status_code=502, detail=f"Provider token exchange failed: {e.body}")

    provider_auth.apply_token_response(conn, token_body, realm_id=realm_id, config=config)
    await client_db.commit()
    # A spawned server's own token file outranks anything we inject, so clear it
    # here — otherwise this freshly authorized token would never be used.
    _clear_token_store(mcp, conn)
    # Write the per-client credential files right away: the pasted keys file and
    # the tokens file derived from the OAuth result (GongRzhe server needs both).
    mcp_runtime.materialize_cred_files(config, conn)
    mcp_runtime.write_oauth_token_file(conn, config)
    # Any pooled session was spawned without the fresh tokens — tear it down so
    # the next call re-spawns with the files just written.
    await mcp_runtime.evict_client_session(conn.mcp_id, conn.client_credential_id)
    # Complete the integration enable started by connect (OAuth connects on callback).
    await set_mcp_access(client_db, conn.client_credential_id, conn.mcp_id, enabled=True)

    return HTMLResponse(
        "<html><body><script>"
        "window.opener && window.opener.postMessage({status:'connected'}, '*');"
        "window.close();"
        "</script><p>Connected. You may close this window.</p></body></html>"
    )


@router.get("/{mcp_id}/status", response_model=ProviderStatus)
async def provider_status(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    client_db: AsyncSession = Depends(get_client_db),
):
    conn = await provider_auth.get_connection(client_db, cred.id, mcp_id)
    if not conn:
        return ProviderStatus(connected=False)
    return ProviderStatus(
        connected=conn.is_connected,
        environment=conn.environment or None,
        realm_id=conn.realm_id or None,
        token_expires_at=conn.token_expires_at,
        refresh_token_expires_at=conn.refresh_token_expires_at,
    )


@router.post("/{mcp_id}/refresh", response_model=ProviderRefreshResponse)
async def refresh_provider(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    conn = await provider_auth.get_connection(client_db, cred.id, mcp_id)
    if not conn or not conn.is_connected:
        raise HTTPException(status_code=404, detail="No connected provider account")
    mcp_result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = mcp_result.scalar_one_or_none()
    if not mcp:
        raise HTTPException(status_code=404, detail="MCP server not found")
    try:
        config = provider_config.load_provider_config(mcp)
    except provider_config.ProviderConfigError as e:
        raise HTTPException(status_code=400, detail=f"Invalid provider config: {e}")
    if not provider_config.requires_redirect(config):
        raise HTTPException(status_code=400, detail="Provider does not use token refresh")
    try:
        await provider_auth.refresh_tokens(conn, client_db, config)
    except provider_auth.ReconnectRequiredError as e:
        raise HTTPException(status_code=401, detail=str(e))
    return ProviderRefreshResponse(
        status="refreshed",
        token_expires_at=conn.token_expires_at,
        refresh_token_expires_at=conn.refresh_token_expires_at,
    )


@router.post("/{mcp_id}/disconnect", status_code=status.HTTP_200_OK)
async def disconnect_provider(
    mcp_id: int,
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db),
    client_db: AsyncSession = Depends(get_client_db),
):
    conn = await provider_auth.get_connection(client_db, cred.id, mcp_id)
    if not conn:
        return {"status": "not_connected"}
    mcp_result = await db.execute(select(MCPServer).where(MCPServer.id == mcp_id))
    mcp = mcp_result.scalar_one_or_none()
    config = None
    if mcp:
        try:
            config = provider_config.load_provider_config(mcp)
        except provider_config.ProviderConfigError:
            config = None
    if config is not None:
        await provider_auth.revoke_tokens(conn, config)
    conn.is_connected = False
    conn.tokens_encrypted = {}
    conn.token_expires_at = datetime.now(timezone.utc)
    conn.refresh_token_expires_at = datetime.now(timezone.utc)
    await client_db.commit()
    # Leave no rotated copy of the client's credentials behind on disk.
    if mcp is not None:
        _clear_token_store(mcp, conn)
    return {"status": "disconnected"}