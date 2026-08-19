from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from sqlalchemy import String, Text, Boolean, DateTime, Enum as SQLEnum, JSON, Integer
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class AuthType(str, Enum):
    BEARER = "bearer"
    HEADER_API_KEY = "header_api_key"
    QUERY_PARAM = "query_param"
    NONE = "none"

class ThirdPartyAPIStatus(str, Enum):
    ACTIVE = "active"
    DISABLED = "disabled"
    DEPRECATED = "deprecated"

class ThirdPartyAPI(Base):
    __tablename__ = "third_party_apis"

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    service_name: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g., "OpenAI", "Anthropic", "Tavily", "Custom"
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    auth_type: Mapped[AuthType] = mapped_column(SQLEnum(AuthType), default=AuthType.BEARER, nullable=False)
    auth_header_key: Mapped[str] = mapped_column(String(100), default="Authorization", nullable=False)
    api_key_masked: Mapped[str] = mapped_column(String(255), nullable=False)  # e.g., "sk-proj-****-8f92"
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    rate_limit_rpm: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    custom_headers: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    endpoints_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[ThirdPartyAPIStatus] = mapped_column(SQLEnum(ThirdPartyAPIStatus), default=ThirdPartyAPIStatus.ACTIVE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
