from datetime import datetime, timezone
from sqlalchemy import String, Boolean, DateTime, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ClientMCPAccess(Base):
    """Per-client access state for an MCP integration.

    Lets a client disconnect (disable) an integration from their portal without
    the admin having to deactivate it globally. One row per
    (client_credential_id, mcp_id); a missing row means "enabled by default".
    """

    __tablename__ = "client_mcp_access"
    __table_args__ = (
        UniqueConstraint("client_credential_id", "mcp_id", name="uq_client_mcp_access"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    client_credential_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    mcp_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)

    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )