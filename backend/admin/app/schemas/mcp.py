from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, ConfigDict
from app.models.mcp import MCPTransportType, MCPServerStatus

class MCPBase(BaseModel):
    name: str
    description: str
    transport_type: MCPTransportType = MCPTransportType.STDIO
    server_url_or_cmd: str = ""
    provider: str = "custom"
    base_url: Optional[str] = None
    config: Dict[str, Any] = {}
    env_vars: Dict[str, str] = {}
    capabilities: Dict[str, Any] = {}
    orchestration_metadata: Dict[str, Any] = {}
    status: MCPServerStatus = MCPServerStatus.ACTIVE

class MCPCreate(MCPBase):
    pass

class MCPUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    transport_type: Optional[MCPTransportType] = None
    server_url_or_cmd: Optional[str] = None
    provider: Optional[str] = None
    base_url: Optional[str] = None
    config: Optional[Dict[str, Any]] = None
    env_vars: Optional[Dict[str, str]] = None
    capabilities: Optional[Dict[str, Any]] = None
    orchestration_metadata: Optional[Dict[str, Any]] = None
    status: Optional[MCPServerStatus] = None

class MCPResponse(MCPBase):
    id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class MCPPingResponse(BaseModel):
    mcp_id: int
    status: str
    latency_ms: float
    capabilities_discovered: Dict[str, Any]