"""
Registry module for easily adding new Open Source Tools, MCP Servers, 
and Third-Party APIs programmatically with just a few lines of code.
"""

from typing import Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.tool import OpenSourceTool, ExecutionType, ToolStatus
from app.models.mcp import MCPServer, MCPTransportType, MCPServerStatus
from app.models.third_party_api import ThirdPartyAPI, AuthType, ThirdPartyAPIStatus
from app.core.crypto import cipher

async def register_tool(
    db: AsyncSession,
    name: str,
    description: str,
    slug: Optional[str] = None,
    category: str = "General",
    execution_type: ExecutionType = ExecutionType.PYTHON_SCRIPT,
    code_snippet: str = "",
    parameters_schema: Optional[Dict[str, Any]] = None
) -> OpenSourceTool:
    """Register a new Open Source Tool in 1 function call."""
    tool_slug = slug or name.lower().replace(" ", "-")
    existing = await db.execute(select(OpenSourceTool).where(OpenSourceTool.slug == tool_slug))
    tool = existing.scalar_one_or_none()
    
    if not tool:
        tool = OpenSourceTool(
            name=name,
            slug=tool_slug,
            description=description,
            category=category,
            execution_type=execution_type,
            code_snippet=code_snippet,
            parameters_schema=parameters_schema or {"type": "object"},
            status=ToolStatus.ACTIVE,
            is_official=True
        )
        db.add(tool)
        await db.commit()
        await db.refresh(tool)
    return tool

async def register_mcp_server(
    db: AsyncSession,
    name: str,
    description: str,
    server_url_or_cmd: str = "",
    transport_type: MCPTransportType = MCPTransportType.STDIO,
    provider: str = "custom",
    base_url: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    env_vars: Optional[Dict[str, str]] = None,
    capabilities: Optional[Dict[str, Any]] = None
) -> MCPServer:
    """Register a new Model Context Protocol (MCP) server in 1 function call."""
    existing = await db.execute(select(MCPServer).where(MCPServer.name == name))
    mcp = existing.scalar_one_or_none()

    if not mcp:
        mcp = MCPServer(
            name=name,
            description=description,
            transport_type=transport_type,
            server_url_or_cmd=server_url_or_cmd,
            provider=provider,
            base_url=base_url,
            config=config or {},
            env_vars=env_vars or {},
            capabilities=capabilities or {"tools": []},
            status=MCPServerStatus.ACTIVE
        )
        db.add(mcp)
        await db.commit()
        await db.refresh(mcp)
    return mcp

async def register_third_party_api(
    db: AsyncSession,
    service_name: str,
    provider: str,
    base_url: str,
    api_key: str,
    auth_type: AuthType = AuthType.BEARER,
    slug: Optional[str] = None,
    rate_limit_rpm: int = 60
) -> ThirdPartyAPI:
    """Register a new 3rd Party API Key in 1 function call."""
    api_slug = slug or service_name.lower().replace(" ", "-")
    existing = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.slug == api_slug))
    api_obj = existing.scalar_one_or_none()
    
    masked = f"{api_key[:4]}****{api_key[-4:]}" if len(api_key) >= 8 else "********"
    
    if not api_obj:
        api_obj = ThirdPartyAPI(
            service_name=service_name,
            slug=api_slug,
            provider=provider,
            base_url=base_url,
            auth_type=auth_type,
            auth_header_key="Authorization" if auth_type == AuthType.BEARER else "x-api-key",
            api_key_masked=masked,
            api_key_encrypted=cipher.encrypt(api_key),
            rate_limit_rpm=rate_limit_rpm,
            status=ThirdPartyAPIStatus.ACTIVE
        )
        db.add(api_obj)
        await db.commit()
        await db.refresh(api_obj)
    return api_obj
