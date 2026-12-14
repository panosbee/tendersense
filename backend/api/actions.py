"""Typed Actions API — ο άνθρωπος εγκρίνει/απορρίπτει προτάσεις agents."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.core.agent.typed_actions import (
    ActionError,
    approve_action,
    expire_stale,
    list_actions,
    reject_action,
)
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/actions", tags=["actions"])


@router.get("")
async def actions_list(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
):
    """Οι προτάσεις του χρήστη — proposed/approved/rejected/expired."""
    await expire_stale()
    return {"items": await list_actions(user.id, status=status, limit=limit)}


@router.post("/{action_id}/approve")
async def actions_approve(
    action_id: str,
    user: User = Depends(get_current_user),
):
    """Ανθρώπινη έγκριση — μόνο ο ιδιοκτήτης εγκρίνει τη δική του ενέργεια."""
    try:
        return await approve_action(action_id, approved_by=str(user.id), user_id=user.id)
    except ActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{action_id}/reject")
async def actions_reject(
    action_id: str,
    user: User = Depends(get_current_user),
):
    """Ανθρώπινη απόρριψη — μόνο ο ιδιοκτήτης απορρίπτει τη δική του ενέργεια."""
    try:
        return await reject_action(action_id, rejected_by=str(user.id), user_id=user.id)
    except ActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
