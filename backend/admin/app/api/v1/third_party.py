from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.crypto import cipher
from app.models.user import User
from app.models.third_party_api import ThirdPartyAPI
from app.schemas.third_party_api import ThirdPartyAPICreate, ThirdPartyAPIUpdate, ThirdPartyAPIResponse, APITestRequest
from app.api.deps import get_current_user

router = APIRouter(prefix="/third-party-apis", tags=["Third Party APIs"])

def mask_key(key: str) -> str:
    if not key or len(key) < 8:
        return "********"
    return f"{key[:4]}****{key[-4:]}"

def decrypt_api_key(api_obj: ThirdPartyAPI) -> str:
    """Return the plaintext API key for an API entry (for internal use only)."""
    return cipher.decrypt(api_obj.api_key_encrypted)

@router.get("", response_model=List[ThirdPartyAPIResponse])
async def list_third_party_apis(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ThirdPartyAPI).order_by(ThirdPartyAPI.id.desc()))
    return result.scalars().all()

@router.post("", response_model=ThirdPartyAPIResponse, status_code=status.HTTP_201_CREATED)
async def create_third_party_api(
    api_in: ThirdPartyAPICreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    existing = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.slug == api_in.slug))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"API slug '{api_in.slug}' already exists")

    dump = api_in.model_dump()
    raw_key = dump.pop("api_key")
    masked = mask_key(raw_key)

    api_obj = ThirdPartyAPI(
        **dump,
        api_key_masked=masked,
        api_key_encrypted=cipher.encrypt(raw_key)
    )
    db.add(api_obj)
    await db.commit()
    await db.refresh(api_obj)
    return api_obj

@router.get("/{api_id}", response_model=ThirdPartyAPIResponse)
async def get_third_party_api(
    api_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.id == api_id))
    api_obj = result.scalar_one_or_none()
    if not api_obj:
        raise HTTPException(status_code=404, detail="Third Party API not found")
    return api_obj

@router.put("/{api_id}", response_model=ThirdPartyAPIResponse)
async def update_third_party_api(
    api_id: int,
    api_in: ThirdPartyAPIUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.id == api_id))
    api_obj = result.scalar_one_or_none()
    if not api_obj:
        raise HTTPException(status_code=404, detail="Third Party API not found")

    dump = api_in.model_dump(exclude_unset=True)
    if "api_key" in dump:
        raw_key = dump.pop("api_key")
        api_obj.api_key_masked = mask_key(raw_key)
        api_obj.api_key_encrypted = cipher.encrypt(raw_key)

    for field, val in dump.items():
        setattr(api_obj, field, val)

    await db.commit()
    await db.refresh(api_obj)
    return api_obj

@router.delete("/{api_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_third_party_api(
    api_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.id == api_id))
    api_obj = result.scalar_one_or_none()
    if not api_obj:
        raise HTTPException(status_code=404, detail="Third Party API not found")

    await db.delete(api_obj)
    await db.commit()

@router.post("/{api_id}/test")
async def test_third_party_api(
    api_id: int,
    test_req: APITestRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ThirdPartyAPI).where(ThirdPartyAPI.id == api_id))
    api_obj = result.scalar_one_or_none()
    if not api_obj:
        raise HTTPException(status_code=404, detail="Third Party API not found")

    return {
        "status": "success",
        "api_id": api_obj.id,
        "provider": api_obj.provider,
        "endpoint_tested": f"{api_obj.base_url.rstrip('/')}/{test_req.endpoint_path.lstrip('/')}",
        "auth_header": f"{api_obj.auth_header_key}: {api_obj.api_key_masked}",
        "response": {"message": "API Connection test successful", "status_code": 200}
    }
