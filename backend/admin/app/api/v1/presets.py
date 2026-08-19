"""Admin-only preset loader router.

Exposes the bundled provider presets (``services/presets/*.json``) to the admin
frontend's "Load Preset" control, so an admin can fill the structured provider
form from a known-good template instead of typing it by hand.
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.services.presets import list_presets, load_preset

router = APIRouter(prefix="/presets", tags=["Provider Presets"])


@router.get("", response_model=List[str])
async def get_presets(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """List available preset names (file stems)."""
    return list_presets()


@router.get("/{name}")
async def get_preset(
    name: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return the full preset config JSON for ``name``."""
    if name not in list_presets():
        raise HTTPException(status_code=404, detail=f"Unknown preset: {name}")
    return load_preset(name)