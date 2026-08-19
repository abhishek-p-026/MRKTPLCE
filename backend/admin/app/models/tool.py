from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from sqlalchemy import String, Text, Boolean, DateTime, Enum as SQLEnum, JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base

class ExecutionType(str, Enum):
    PYTHON_SCRIPT = "python_script"
    BUILTIN_FUNCTION = "builtin_function"
    DOCKER_CONTAINER = "docker_container"

class ToolStatus(str, Enum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    MAINTENANCE = "maintenance"

class OpenSourceTool(Base):
    __tablename__ = "open_source_tools"

    id: Mapped[int] = mapped_column(primary_key=True, index=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(100), default="General", nullable=False)
    execution_type: Mapped[ExecutionType] = mapped_column(SQLEnum(ExecutionType), default=ExecutionType.PYTHON_SCRIPT, nullable=False)
    code_snippet: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parameters_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[ToolStatus] = mapped_column(SQLEnum(ToolStatus), default=ToolStatus.ACTIVE, nullable=False)
    is_official: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
