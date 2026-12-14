"""API — data-quality report (κάτω από το /today)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/data-quality", tags=["data-quality"])


@router.get("/report")
async def data_quality_report(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.core.data_quality.report import get_report

    return await get_report()
