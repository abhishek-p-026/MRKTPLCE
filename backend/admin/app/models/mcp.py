from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from sqlalchemy import String, Text, DateTime, Enum as SQLEnum, JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class MCPTransportType(str, Enum):
    STDIO = "stdio"
    SSE = "sse"
    WEBSOCKET = "websocket"
    PLATFORM_INTERNAL = "platform_internal"

class MCPServerStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"

class MCPServer(Base):
    __tablename__ = "mcp_servers"

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    transport_type: Mapped[MCPTransportType] = mapped_column(SQLEnum(MCPTransportType), default=MCPTransportType.STDIO, nullable=False)
    server_url_or_cmd: Mapped[str] = mapped_column(Text, nullable=False, default="")  # e.g., "npx -y @modelcontextprotocol/server-memory" or "http://localhost:8001/sse"; empty for platform_internal
    # Provider identifier, e.g. "quickbooks" for platform-internal QuickBooks tools, "custom" otherwise.
    provider: Mapped[str] = mapped_column(String(100), default="custom", nullable=False)
    # Optional base URL (informational for platform-internal; the actual Intuit base is resolved from the connection environment at call time).
    base_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # Generic provider-specific static config bag (e.g. {"environment": "sandbox"}).
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    env_vars: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    capabilities: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # e.g. {"tools": [...], "prompts": [...], "resources": [...]}
    orchestration_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[MCPServerStatus] = mapped_column(SQLEnum(MCPServerStatus), default=MCPServerStatus.ACTIVE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
