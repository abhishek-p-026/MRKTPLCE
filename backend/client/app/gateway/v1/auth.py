"""Client credential verification endpoint."""
from fastapi import APIRouter, Depends

from app.api.deps import verify_client_credential
from app.models.client_credential import ClientCredential

router = APIRouter(prefix="/client/auth", tags=["Client Auth"])


@router.post("/verify")
async def verify_credential(cred: ClientCredential = Depends(verify_client_credential)):
    return {
        "status": "valid",
        "client_name": cred.client_name,
        "masked_key": cred.api_key_masked,
        "scopes": cred.scopes
    }