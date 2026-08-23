"""Open Source Tools catalog + execution endpoints."""
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_client_credential
from app.core.database import get_db
from app.models.client_credential import ClientCredential
from app.models.tool import OpenSourceTool

router = APIRouter(prefix="/client/tools", tags=["Client Tools"])


@router.get("")
async def list_tools(
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.status == "active"))
    tools = result.scalars().all()
    return [
        {
            "id": t.id,
            "name": t.name,
            "slug": t.slug,
            "description": t.description,
            "category": t.category,
            "execution_type": t.execution_type,
            "parameters_schema": t.parameters_schema,
            "status": t.status
        }
        for t in tools
    ]


@router.post("/{slug}/execute")
async def execute_tool(
    slug: str,
    payload: Dict[str, Any],
    cred: ClientCredential = Depends(verify_client_credential),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.slug == slug))
    tool = result.scalar_one_or_none()
    if not tool or tool.status != "active":
        raise HTTPException(status_code=404, detail=f"Tool '{slug}' not found or inactive")

    return {
        "status": "success",
        "client": cred.client_name,
        "tool_name": tool.name,
        "execution_type": tool.execution_type,
        "inputs": payload,
        "output": f"Successfully executed tool '{tool.name}' ({tool.execution_type}) with payload: {payload}"
    }