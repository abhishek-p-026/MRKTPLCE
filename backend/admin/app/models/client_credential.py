from datetime import datetime, timezone
from typing import Optional
import secrets
from sqlalchemy import String, Boolean, DateTime, Text, JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class ClientCredential(Base):
    __tablename__ = "client_credentials"

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    client_name: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_masked: Mapped[str] = mapped_column(String(255), nullable=False)  # e.g. "mrktplc_ck_****_8f92"
    api_key_raw: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)  # "mrktplc_ck_..."
    user_id: Mapped[int] = mapped_column(index=True, nullable=False)
    scopes: Mapped[dict] = mapped_column(JSON, default=lambda: {"tools": ["*"], "mcps": ["*"], "services": ["*"]}, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

def generate_client_api_key() -> str:
    random_hex = secrets.token_hex(16)
    return f"mrktplc_ck_{random_hex}"
