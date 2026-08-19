from datetime import datetime, timezone
from sqlalchemy import String, Text, Boolean, DateTime, Integer, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ProviderConnection(Base):
    """Generic per-client-credential connection state for a registered
    ``platform_internal`` MCPServer. The provider contract (auth scheme,
    credential fields, environments, tools) lives on ``MCPServer.config``;
    this model stores only the per-client mutable state: the encrypted
    credentials the client supplied, encrypted OAuth tokens (if any), the
    resolved environment/realm, and token expiries.

    One connection per (client_credential_id, mcp_id).
    """

    __tablename__ = "provider_connections"
    __table_args__ = (
        UniqueConstraint("client_credential_id", "mcp_id", name="uq_prov_conn_cred_mcp"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    client_credential_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    mcp_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)

    # Provider slug + auth scheme (copied from MCPServer.config at connect time
    # so the connection row is self-describing even if the server config changes).
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    auth_scheme: Mapped[str] = mapped_column(String(40), nullable=False)

    # JSON dict {field_name: value}. Secret fields are Fernet-encrypted values;
    # non-secret fields are stored plaintext for readability.
    credentials_encrypted: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # JSON dict {access_token?, refresh_token?} — values Fernet-encrypted (oauth2 only).
    tokens_encrypted: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    # Tenant id (Intuit "realm_id") / company id for providers that carry one.
    realm_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # Plain string, validated against config.environments at call time (no enum).
    environment: Mapped[str] = mapped_column(String(40), default="", nullable=False)

    token_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    refresh_token_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    scope: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_connected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    connected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )