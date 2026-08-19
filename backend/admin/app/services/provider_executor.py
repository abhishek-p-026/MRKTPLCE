"""Generic platform-internal provider executor.

Executes a tool from a provider config (``MCPServer.config``) against the
provider's REST API via ``httpx``. Auth is applied per ``auth_scheme``:
  - ``oauth2_auth_code`` → ``Authorization: Bearer <access_token>`` (401 → TokenExpiredError)
  - ``api_key``           → ``<header_name>: <header_prefix><key>`` (key decrypted)
  - ``none``              → no auth

The HTTP request is built by ``provider_config.render_http`` (template +
substitution + extra_query merge). This module is provider-agnostic: there is
no provider-name branching. QuickBooks works purely from its preset config.
"""
from __future__ import annotations

import base64
import json
import logging
from typing import Any

import httpx

from app.core.crypto import cipher
from app.models.mcp import MCPServer
from app.models.provider_connection import ProviderConnection
from app.services import provider_config

logger = logging.getLogger(__name__)


class TokenExpiredError(Exception):
    """Raised on 401 for an oauth2 provider, signaling the gateway to refresh+retry."""


def _oauth_access_token(conn: ProviderConnection) -> str:
    tokens = conn.tokens_encrypted or {}
    enc = tokens.get("access_token", "")
    return cipher.decrypt(enc) if enc else ""


def _api_key_value(conn: ProviderConnection, config: dict) -> str:
    auth_cfg = config.get("auth") or {}
    field = auth_cfg.get("credential_field") or _first_secret_field(config)
    if not field:
        return ""
    enc = (conn.credentials_encrypted or {}).get(field, "")
    return cipher.decrypt(enc) if enc else enc or ""


def _first_secret_field(config: dict) -> str | None:
    for f in provider_config.get_credentials_fields(config):
        if f.get("secret"):
            return f.get("name")
    return None


async def execute_provider_tool(
    mcp: MCPServer,
    tool_name: str,
    arguments: dict | None,
    conn: ProviderConnection,
) -> dict[str, Any]:
    """Execute one provider tool and return a normalized envelope."""
    try:
        config = provider_config.load_provider_config(mcp)
    except provider_config.ProviderConfigError as e:
        return {"isError": True, "error": f"Invalid provider config: {e}"}

    tool = provider_config.get_tool(config, tool_name)
    if not tool:
        return {"isError": True, "error": f"Unknown tool: {tool_name}"}

    rendered = provider_config.render_http(tool, arguments, conn, config)
    headers: dict[str, str] = {"Accept": "application/json"}
    headers.update(rendered["headers"])

    auth_scheme = config.get("auth_scheme")
    retry_on_401 = config.get("auth", {}).get("retry_on_401", True)

    if auth_scheme == "oauth2_auth_code":
        token = _oauth_access_token(conn)
        headers["Authorization"] = f"Bearer {token}"
        if "Content-Type" not in headers and rendered["json_body"] is not None:
            headers["Content-Type"] = "application/json"
    elif auth_scheme == "api_key":
        key = _api_key_value(conn, config)
        auth_cfg = config.get("auth") or {}
        header_name = auth_cfg.get("header_name", "Authorization")
        prefix = auth_cfg.get("header_prefix", "")
        headers[header_name] = f"{prefix}{key}"
        if "Content-Type" not in headers and rendered["json_body"] is not None:
            headers["Content-Type"] = "application/json"
    # none → nothing

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                rendered["method"],
                rendered["url"],
                headers=headers,
                params=rendered["params"] or None,
                json=rendered["json_body"],
            )
    except httpx.HTTPError as e:
        return {"isError": True, "error": f"HTTP transport error: {e}"}

    if resp.status_code == 401 and auth_scheme == "oauth2_auth_code" and retry_on_401:
        raise TokenExpiredError("Provider access token expired or invalid")

    if resp.status_code >= 400:
        return {"isError": True, "status": resp.status_code, "error": _safe_json(resp)}

    result = _safe_json(resp)
    transform = (tool.get("http") or {}).get("transform")
    if transform and callable(_TRANSFORMS.get(transform)):
        try:
            result = _TRANSFORMS[transform](result)
        except Exception as e:  # noqa: BLE001
            logger.warning("provider response transform %s failed: %s", transform, e)

    return {"result": result, "tool": tool_name, "status": resp.status_code}


def _b64url_decode(data: str) -> str:
    """Decode a base64url string (Gmail uses base64url, may lack padding)."""
    data = data.replace("-", "+").replace("_", "/")
    data += "=" * ((4 - len(data) % 4) % 4)
    return base64.b64decode(data).decode("utf-8", errors="replace")


def _gmail_parts_text(payload: Any, out: list[str]) -> None:
    """Recursively walk Gmail payload parts, collecting text content."""
    if not isinstance(payload, dict):
        return
    mime = payload.get("mimeType", "")
    body = payload.get("body") or {}
    data = body.get("data")
    if mime.startswith("text/") and data:
        out.append(_b64url_decode(data))
    for part in payload.get("parts") or []:
        _gmail_parts_text(part, out)


def _transform_gmail_message_content(raw: Any) -> dict[str, Any]:
    """Turn a Gmail Users.messages resource into readable content + key headers."""
    if not isinstance(raw, dict):
        return {"content": raw}
    payload = raw.get("payload") or {}
    headers = {h.get("name"): h.get("value") for h in payload.get("headers") or []}
    parts: list[str] = []
    _gmail_parts_text(payload, parts)
    return {
        "id": raw.get("id"),
        "threadId": raw.get("threadId"),
        "subject": headers.get("Subject", ""),
        "from": headers.get("From", ""),
        "to": headers.get("To", ""),
        "date": headers.get("Date", ""),
        "snippet": raw.get("snippet", ""),
        "content": "\n\n".join(parts),
    }


_TRANSFORMS = {
    "gmail_message_content": _transform_gmail_message_content,
}


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return resp.text