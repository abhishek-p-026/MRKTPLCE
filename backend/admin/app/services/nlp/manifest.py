"""MCP catalog loading + compact tool-manifest building for the LLM prompt.

Also owns fuzzy tool-name resolution (``_resolve_tool_name``), which is
catalog-driven and belongs with the catalog helpers.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer, MCPTransportType
from app.services import provider_config
from app.services.nlp.constants import _NORM_NOISE, _VERB_MAP


_CAMEL_TOKEN = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z0-9]+|[A-Z]+")


def _identity_in_text(name: str, provider: str, text_lower: str) -> bool:
    """True if a distinctive word of an integration's identity appears in text.

    Tokenizes name/provider on separators AND camelCase boundaries
    ('notionApi' -> 'notion' + 'api', 'G-mail MCP' -> 'g' + 'mail' + 'mcp'),
    so an integration the USER names in their own words ('create a notion
    page') is recognized even though the literal name 'notionApi' never
    appears verbatim. Used by (a) the pre-selector top-K rescue net here in
    ``_load_active_mcps_partitioned`` and (b) the stage-A force-include net.
    """
    candidates = {(name or "").lower(), (provider or "").lower()}
    for src in ((name or ""), (provider or "")):
        candidates.update(tok.lower() for tok in _CAMEL_TOKEN.findall(src) if len(tok) >= 4)
    return any(c and len(c) >= 4 and c in text_lower for c in candidates)


def _score_mcp(mcp: MCPServer, query_tokens: set[str]) -> int:
    """Rank one MCP against query tokens.

    Identity surfaces (integration name, provider, tool NAMES) weigh 3x;
    free-text descriptions weigh 1x — so distinctive tokens like 'notion' or
    'tavily' outrank generic prose ('and', 'use', 'under') that appears in
    every integration's boilerplate.
    """
    identity = f"{mcp.name} {mcp.provider}".lower()
    catalog = _tool_catalog_for(mcp)
    tool_names = " ".join(t.get("name", "") for t in catalog).lower()
    descriptions = f"{mcp.description or ''} " + " ".join(
        t.get("description", "") for t in catalog
    ).lower()
    score = 0
    for token in query_tokens:
        if token in identity or token in tool_names:
            score += 3
        elif token in descriptions:
            score += 1
    return score


async def _load_active_mcps_partitioned(
    db: AsyncSession, client_db: AsyncSession, cred: ClientCredential, query: str = ""
) -> dict[str, list[MCPServer]]:
    """Load active MCPs, filter by relevance, and partition by client access status."""
    # MCPServer is control-plane → db (agent_admin.db); ClientMCPAccess is
    # data-plane → client_db (agent_client.db).
    result = await db.execute(select(MCPServer).where(MCPServer.status == "active"))
    mcps = list(result.scalars().all())
    
    if query:
        msg_lower = query.lower()
        query_tokens = set(re.findall(r'\w+', query.lower()))
        query_tokens = {t for t in query_tokens if len(t) > 2}

        ranked = [(_score_mcp(mcp, query_tokens), i, mcp) for i, mcp in enumerate(mcps)]
        ranked.sort(key=lambda x: (-x[0], x[1]))
        # Keep the top 5 scoring > 0 ...
        top_mcps = [m for score, _i, m in ranked[:5] if score > 0]
        # ... but NEVER pre-filter an integration the user explicitly named
        # (identity net). Live case: 'create a notion page' scored notionApi
        # into a 3-way tie that stable order lost to whatsapp, dropping Notion
        # BEFORE the stage-A selector ever saw it. The user's own words
        # outrank any heuristic ranking.
        forced_mcps = [
            m for m in mcps
            if m not in top_mcps and _identity_in_text(m.name, getattr(m, "provider", ""), msg_lower)
        ]
        picked = top_mcps + forced_mcps
        if picked:
            mcps = picked

    from app.services import client_mcp_access
    
    connected = []
    unconnected = []
    for m in mcps:
        if await client_mcp_access.get_mcp_access(client_db, cred.id, m.id):
            connected.append(m)
        else:
            unconnected.append(m)
    return {"connected": connected, "unconnected": unconnected}


def _tool_catalog_for(mcp: MCPServer) -> list[dict]:
    """Public tool catalog [{name, description, input_schema}] for one server."""
    if MCPTransportType(mcp.transport_type) == MCPTransportType.PLATFORM_INTERNAL:
        try:
            config = provider_config.load_provider_config(mcp)
            return provider_config.get_tool_catalog(config)
        except provider_config.ProviderConfigError:
            return []
    caps = mcp.capabilities or {}
    return [t for t in (caps.get("tools") or []) if isinstance(t, dict)]


def _build_mcp_index(mcps: list[MCPServer]) -> list[dict]:
    """One-line-per-integration index for the cheap stage-A selector.

    Deliberately EXCLUDES tool schemas — stage A only decides WHICH
    integrations matter; stage B receives their full manifests. This keeps
    the selector prompt to a few KB instead of shipping every tool schema
    (~136 KB at 180 tools) on every query.
    """
    index = []
    for mcp in mcps:
        meta = mcp.orchestration_metadata or {}
        caps = ", ".join(meta.get("supported_capabilities") or [])
        # Compact tool-name list: the strongest signal for the selector (a
        # server whose auto-generated capabilities are narrow — e.g. Notion's
        # say only "User Profile Retrieval" — still exposes API-post-page).
        # 40 names: big catalogs (QuickBooks = 142 tools) group CRUD families
        # 5-at-a-time, so the first 15 stopped mid-family and hid whole
        # domains (invoices started at name #16).
        tool_names = [t.get("name") for t in _tool_catalog_for(mcp) if t.get("name")]
        tools_brief = ", ".join(tool_names[:40])
        if len(tool_names) > 40:
            tools_brief += ", …"
        index.append({
            "mcp_id": mcp.id,
            "name": mcp.name,
            "provider": mcp.provider,
            "description": (mcp.description or "")[:140],
            "capabilities": caps[:220],
            "tools_count": len(tool_names),
            "tools": tools_brief,
        })
    return index


def _build_manifest(mcps: list[MCPServer]) -> list[dict]:
    """Compact tool manifest for the LLM prompt.

    Tool names that collide across integrations (Gmail and WhatsApp both expose
    ``send_message``) are prefixed with the MCP name so the LLM can disambiguate
    them (``Gmail.send_message`` vs ``WhatsApp (Personal).send_message``). The
    raw names stay unprefixed for lookups — ``_split_qualified`` splits the
    qualified form back into (mcp_name, tool_name).
    """
    catalog = [(mcp, _tool_catalog_for(mcp)) for mcp in mcps]
    counts: dict[str, int] = {}
    for _mcp, tools in catalog:
        for t in tools:
            name = t.get("name")
            if name:
                counts[name] = counts.get(name, 0) + 1

    manifest = []
    for mcp, tools in catalog:
        if not tools:
            continue
        entry_tools = []
        for t in tools:
            name = t.get("name")
            if name and counts.get(name, 0) > 1:
                name = f"{mcp.name}.{name}"
            entry_tools.append({
                "name": name,
                "description": (t.get("description") or "")[:400],
                "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
            })
        manifest.append({
            "mcp_id": mcp.id,
            "mcp_name": mcp.name,
            "transport_type": mcp.transport_type,
            "orchestration_metadata": mcp.orchestration_metadata or {},
            "tools": entry_tools,
        })
    return manifest


def _norm_tool_tokens(name: str) -> tuple[str, ...]:
    """Canonical token key for a tool name, used for safe fuzzy matching."""
    t = re.sub(r"^api[-_.]", "", (name or "").lower())
    out: list[str] = []
    for tok in re.split(r"[-_.]+", t):
        if not tok or tok in _NORM_NOISE or tok.isdigit():
            continue
        if tok.endswith("_id") or tok == "id":
            continue
        tok = _VERB_MAP.get(tok, tok)
        # singularize simple plurals (blocks -> block); leave -ss (e.g. "class").
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        out.append(tok)
    return tuple(sorted(set(out)))


def _resolve_tool_name(mcp: MCPServer, tool_name: str) -> str | None:
    """Return the real tool name on ``mcp`` for an LLM-emitted ``tool_name``.

    Exact match wins. Otherwise the normalized form is matched against the
    catalog; a UNIQUE match is corrected (LLM name drift like
    API-patch-blocks-block_id-children -> API-patch-block-children). Ambiguous
    or no matches return None so the caller can surface the real names and let
    the router retry with an exact name.
    """
    names = [t.get("name") for t in _tool_catalog_for(mcp) if t.get("name")]
    if tool_name in names:
        return tool_name
    key = _norm_tool_tokens(tool_name)
    if not key:
        return None
    matches = [n for n in names if _norm_tool_tokens(n) == key]
    if len(matches) == 1:
        return matches[0]
    return None