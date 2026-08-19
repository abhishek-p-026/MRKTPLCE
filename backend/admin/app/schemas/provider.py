from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel


class ProviderCredentialsField(BaseModel):
    """One credential the client must supply at connect time."""
    name: str
    label: str = ""
    type: str = "text"  # "text" | "password" | "select"
    secret: bool = False
    options: Optional[List[str]] = None


class ProviderEnvironment(BaseModel):
    name: str
    base_url: str


class ProviderToolPublic(BaseModel):
    """Public tool descriptor (no secrets; http templates have none)."""
    name: str
    description: str = ""
    input_schema: Dict[str, Any] = {}


class ProviderConfigResponse(BaseModel):
    """Public-safe provider config returned to the client UI so it can render
    the connect panel dynamically. Contains NO secret values."""
    provider: str
    name: Optional[str] = None
    auth_scheme: str
    requires_redirect: bool
    credentials_fields: List[ProviderCredentialsField] = []
    environments: List[ProviderEnvironment] = []
    default_environment: Optional[str] = None
    tools: List[ProviderToolPublic] = []


class ProviderConnectRequest(BaseModel):
    credentials: Dict[str, Any]
    environment: Optional[str] = None


class ProviderConnectResponse(BaseModel):
    authorization_url: Optional[str] = None
    state: Optional[str] = None
    connected: Optional[bool] = None


class ProviderStatus(BaseModel):
    connected: bool
    environment: Optional[str] = None
    realm_id: Optional[str] = None
    token_expires_at: Optional[datetime] = None
    refresh_token_expires_at: Optional[datetime] = None


class ProviderRefreshResponse(BaseModel):
    status: str
    token_expires_at: Optional[datetime] = None
    refresh_token_expires_at: Optional[datetime] = None