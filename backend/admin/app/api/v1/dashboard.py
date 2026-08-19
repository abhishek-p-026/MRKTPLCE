from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.core.database import get_db
from app.models.user import User
from app.models.tool import OpenSourceTool
from app.models.mcp import MCPServer
from app.models.third_party_api import ThirdPartyAPI
from app.models.client_credential import ClientCredential
from app.api.deps import get_current_user

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

@router.get("/stats")
async def get_dashboard_stats(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    users_count = (await db.execute(select(func.count(User.id)))).scalar() or 0
    tools_count = (await db.execute(select(func.count(OpenSourceTool.id)))).scalar() or 0
    mcps_count = (await db.execute(select(func.count(MCPServer.id)))).scalar() or 0
    apis_count = (await db.execute(select(func.count(ThirdPartyAPI.id)))).scalar() or 0
    creds_count = (await db.execute(select(func.count(ClientCredential.id)))).scalar() or 0

    return {
        "users": {
            "total": users_count,
        },
        "tools": {
            "total": tools_count,
        },
        "mcp_servers": {
            "total": mcps_count,
        },
        "third_party_apis": {
            "total": apis_count,
        },
        "client_credentials": {
            "total": creds_count,
        },
        "system_status": "operational"
    }
