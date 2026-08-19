from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, ConfigDict
from app.models.third_party_api import AuthType, ThirdPartyAPIStatus

class ThirdPartyAPIBase(BaseModel):
    service_name: str
    slug: str
    provider: str
    base_url: str
    auth_type: AuthType = AuthType.BEARER
    auth_header_key: str = "Authorization"
    rate_limit_rpm: int = 60
    custom_headers: Dict[str, str] = {}
    endpoints_schema: Dict[str, Any] = {}
    status: ThirdPartyAPIStatus = ThirdPartyAPIStatus.ACTIVE

class ThirdPartyAPICreate(ThirdPartyAPIBase):
    api_key: str

class ThirdPartyAPIUpdate(BaseModel):
    service_name: Optional[str] = None
    slug: Optional[str] = None
    provider: Optional[str] = None
    base_url: Optional[str] = None
    auth_type: Optional[AuthType] = None
    auth_header_key: Optional[str] = None
    api_key: Optional[str] = None
    rate_limit_rpm: Optional[int] = None
    custom_headers: Optional[Dict[str, str]] = None
    endpoints_schema: Optional[Dict[str, Any]] = None
    status: Optional[ThirdPartyAPIStatus] = None

class ThirdPartyAPIResponse(ThirdPartyAPIBase):
    id: int
    api_key_masked: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class APITestRequest(BaseModel):
    endpoint_path: str = ""
    method: str = "GET"
    payload: Dict[str, Any] = {}
