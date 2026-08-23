"""Per-client MCP access control.

A client can disconnect (disable) an integration from their portal. A missing
``ClientMCPAccess`` row means enabled by default, so existing data keeps working.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client_mcp_access import ClientMCPAccess


async def get_mcp_access(
    client_db: AsyncSession,
    client_credential_id: int,
    mcp_id: int,
) -> bool:
    """Return whether a client currently has access to an MCP (default True).

    ``client_db`` is the data-plane session (→ agent_client.db).
    """
    result = await client_db.execute(
        select(ClientMCPAccess).where(
            ClientMCPAccess.client_credential_id == client_credential_id,
            ClientMCPAccess.mcp_id == mcp_id,
        )
    )
    row = result.scalar_one_or_none()
    return row.enabled if row else True


async def set_mcp_access(
    client_db: AsyncSession,
    client_credential_id: int,
    mcp_id: int,
    enabled: bool,
) -> None:
    """Enable/disable an MCP for a client. Enabling removes the row (default state).

    ``client_db`` is the data-plane session (→ agent_client.db).
    """
    result = await client_db.execute(
        select(ClientMCPAccess).where(
            ClientMCPAccess.client_credential_id == client_credential_id,
            ClientMCPAccess.mcp_id == mcp_id,
        )
    )
    row = result.scalar_one_or_none()
    if enabled:
        if row:
            await client_db.delete(row)
    else:
        if not row:
            client_db.add(
                ClientMCPAccess(
                    client_credential_id=client_credential_id,
                    mcp_id=mcp_id,
                    enabled=False,
                )
            )
        else:
            row.enabled = False
    await client_db.commit()