from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, ConfigDict
from app.models.tool import ExecutionType, ToolStatus

class ToolBase(BaseModel):
    name: str
    slug: str
    description: str
    category: str = "General"
    execution_type: ExecutionType = ExecutionType.PYTHON_SCRIPT
    code_snippet: Optional[str] = None
    parameters_schema: Dict[str, Any] = {}
    status: ToolStatus = ToolStatus.ACTIVE
    is_official: bool = True

class ToolCreate(ToolBase):
    pass

class ToolUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    execution_type: Optional[ExecutionType] = None
    code_snippet: Optional[str] = None
    parameters_schema: Optional[Dict[str, Any]] = None
    status: Optional[ToolStatus] = None
    is_official: Optional[bool] = None

class ToolResponse(ToolBase):
    id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class ToolTestRequest(BaseModel):
    params: Dict[str, Any] = {}
