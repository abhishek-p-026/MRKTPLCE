"""Diagram post-processing: surface Excalidraw diagrams as shareable links.

The official Excalidraw MCP renders diagrams as a rich chat widget that plain
clients cannot display, so after a ``create_view`` step we call
``export_to_excalidraw`` and append a shareable URL to the reply.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_credential import ClientCredential
from app.models.mcp import MCPServer
from app.services.nlp.constants import EXCALIDRAW_EXPORT_TOOL
from app.services.nlp.tool_executor import _execute_tool, _tool_result_text

logger = logging.getLogger(__name__)


async def _excalidraw_export_link(
    client_db: AsyncSession,
    mcps: list[MCPServer],
    cred: ClientCredential,
    tool_calls: list[dict[str, Any]],
) -> str | None:
    """If an Excalidraw ``create_view`` was executed, return a shareable URL for
    the last drawn diagram by calling ``export_to_excalidraw`` on the same MCP."""
    for tc in reversed(tool_calls):
        if tc.get("tool_name") != "create_view":
            continue
        mcp = next((m for m in mcps if m.id == int(tc.get("mcp_id") or 0)), None)
        elements = (tc.get("params") or {}).get("elements")
        if not mcp or not elements:
            continue
        # export_to_excalidraw expects a full serialized Excalidraw scene
        # ({"type","version","elements",...}), NOT a bare elements array — a bare
        # array is uploaded as-is and excalidraw.com renders it as a blank canvas.
        try:
            elements_list = json.loads(elements) if isinstance(elements, str) else elements
        except (ValueError, TypeError):
            elements_list = elements
        if not isinstance(elements_list, list):
            elements_list = [elements_list]
        # Some models emit a pseudo "cameraUpdate" element alongside real ones;
        # it is not a valid Excalidraw element type, so drop anything unknown to
        # keep the exported scene clean (Excalidraw ignores unknown types anyway).
        known = [e for e in elements_list
                 if isinstance(e, dict) and e.get("type") in (
                     "rectangle", "ellipse", "diamond", "arrow", "line",
                     "freedraw", "text", "image", "frame", "embed",
                     "magicframe", "selection",
                 )]
        if known:
            elements_list = known
        scene = json.dumps({
            "type": "excalidraw",
            "version": 2,
            "elements": elements_list,
            "appState": {},
            "files": {},
        })
        try:
            res = await _execute_tool(client_db, mcp, cred, EXCALIDRAW_EXPORT_TOOL, {"json": scene})
            text = _tool_result_text(res)
        except Exception as e:  # noqa: BLE001
            logger.info("Excalidraw export_to_excalidraw failed: %s", e)
            continue
        match = re.search(r"https?://\S+", text)
        if match:
            return match.group(0).rstrip(".,)\"'")
    return None


async def _append_diagram_link(
    reply: str,
    client_db: AsyncSession,
    mcps: list[MCPServer],
    cred: ClientCredential,
    tool_calls: list[dict[str, Any]],
) -> str:
    """Append an Excalidraw shareable link to the reply when a diagram was drawn."""
    link = await _excalidraw_export_link(client_db, mcps, cred, tool_calls)
    if link:
        return f"{reply}\n\n🔗 Open diagram: {link}"
    return reply