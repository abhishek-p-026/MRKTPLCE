from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, ConfigDict

class ClientCredentialBase(BaseModel):
    client_name: str
    scopes: Dict[str, Any] = {"tools": ["*"], "mcps": ["*"], "services": ["*"]}
    is_active: bool = True

class ClientCredentialCreate(ClientCredentialBase):
    pass

class ClientCredentialResponse(ClientCredentialBase):
    id: int
    api_key_masked: str
    api_key_raw: Optional[str] = None  # Returned only upon initial creation
    user_id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class ClientCredentialVerifyResponse(BaseModel):
    valid: bool
    client_name: str
    scopes: Dict[str, Any]
