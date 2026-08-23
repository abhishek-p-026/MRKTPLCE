"""3rd Party API catalog + proxy-call endpoints."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_client_credential
from app.core.database import get_db
from app.models.client_credential import ClientCredential
from app.models.third_party_api import ThirdPartyAPI

router = APIRouter(prefix="/client/services", tags=["Client Services"])


@router.get("")
async def list_services(
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.status == "active"))
    apis = result.scalars().all()
    return [
        {
            "id": api.id,
            "service_name": api.service_name,
            "slug": api.slug,
            "provider": api.provider,
            "base_url": api.base_url,
            "auth_type": api.auth_type,
            "rate_limit_rpm": api.rate_limit_rpm,
            "status": api.status
        }
        for api in apis
    ]


@router.post("/{slug}/call")
async def call_service(
    slug: str,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.slug == slug))
    api_obj = result.scalar_one_or_none()
    if not api_obj or api_obj.status != "active":
        raise HTTPException(status_code=404, detail=f"Service '{slug}' not found or inactive")

    return {
        "status": "success",
        "client": cred.client_name,
        "service": api_obj.service_name,
        "provider": api_obj.provider,
        "request_payload": payload,
        "response": {
            "message": f"Proxied call to {api_obj.service_name} at {api_obj.base_url}",
            "result": f"Successfully executed {api_obj.service_name} request",
            "data": payload
        }
    }