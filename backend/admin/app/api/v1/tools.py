from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.models.user import User
from app.models.tool import OpenSourceTool
from app.schemas.tool import ToolCreate, ToolUpdate, ToolResponse, ToolTestRequest
from app.api.deps import get_current_user

router = APIRouter(prefix="/tools", tags=["Open Source Tools"])

@router.get("", response_model=List[ToolResponse])
async def list_tools(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(OpenSourceTool).order_by(OpenSourceTool.id.desc()))
    return result.scalars().all()

@router.post("", response_model=ToolResponse, status_code=status.HTTP_201_CREATED)
async def create_tool(
    tool_in: ToolCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    existing = await db.execute(select(OpenSourceTool).where(OpenSourceTool.slug == tool_in.slug))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail=f"Tool slug '{tool_in.slug}' already exists")

    tool = OpenSourceTool(**tool_in.model_dump())
    db.add(tool)
    await db.commit()
    await db.refresh(tool)
    return tool

@router.get("/{tool_id}", response_model=ToolResponse)
async def get_tool(
    tool_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.id == tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    return tool

@router.put("/{tool_id}", response_model=ToolResponse)
async def update_tool(
    tool_id: int,
    tool_in: ToolUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.id == tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    update_data = tool_in.model_dump(exclude_unset=True)
    for field, val in update_data.items():
        setattr(tool, field, val)

    await db.commit()
    await db.refresh(tool)
    return tool

@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tool(
    tool_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.id == tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    await db.delete(tool)
    await db.commit()

@router.post("/{tool_id}/test")
async def test_tool_execution(
    tool_id: int,
    test_req: ToolTestRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user)
):
    result = await db.execute(select(OpenSourceTool).where(OpenSourceTool.id == tool_id))
    tool = result.scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    # Simulate tool execution result for admin testing
    return {
        "status": "success",
        "tool_id": tool.id,
        "tool_slug": tool.slug,
        "execution_type": tool.execution_type,
        "input_parameters": test_req.params,
        "output": f"Executed tool {tool.name} successfully with parameters: {test_req.params}"
    }
