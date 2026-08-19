from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.models.user import User
from app.models.client_credential import ClientCredential, generate_client_api_key
from app.schemas.client_credential import ClientCredentialCreate, ClientCredentialResponse
from app.api.deps import get_current_user

router = APIRouter(prefix="/credentials", tags=["Client Credentials Management"])

@router.get("", response_model=List[ClientCredentialResponse])
async def list_client_credentials(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ClientCredential).order_by(ClientCredential.id.desc()))
    return result.scalars().all()

@router.post("", response_model=ClientCredentialResponse, status_code=status.HTTP_201_CREATED)
async def create_client_credential(
    cred_in: ClientCredentialCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    raw_key = generate_client_api_key()
    masked_key = f"{raw_key[:12]}****{raw_key[-4:]}"

    cred = ClientCredential(
        client_name=cred_in.client_name,
        api_key_masked=masked_key,
        api_key_raw=raw_key,
        user_id=user.id,
        scopes=cred_in.scopes,
        is_active=cred_in.is_active
    )
    db.add(cred)
    await db.commit()
    await db.refresh(cred)

    # Return full raw key once upon creation for admin copy-paste
    response = ClientCredentialResponse.model_validate(cred)
    response.api_key_raw = raw_key
    return response

@router.delete("/{cred_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_client_credential(
    cred_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(ClientCredential).where(ClientCredential.id == cred_id))
    cred = result.scalar_one_or_none()
    if not cred:
        raise HTTPException(status_code=404, detail="Client credential not found")

    await db.delete(cred)
    await db.commit()
