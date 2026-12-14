"""Opportunity Playbook API — Battlecard ανά διαγωνισμό."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from backend.core.investsense.playbook import (
    build_battlecard,
    build_post_mortem,
    build_proposal_qa,
)
from backend.db.mongo import get_db
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/playbook", tags=["playbook"])


@router.get("/{tender_id}/battlecard")
async def battlecard(tender_id: str,
                     user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Battlecard: ανταγωνιστές, σχήματα, τιμές — από δημόσια δεδομένα."""
    try:
        return await build_battlecard(get_db(), tender_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/{tender_id}/proposal-qa")
async def proposal_qa(tender_id: str,
                      user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Deterministic QA του Draft Package: blockers, warnings, score."""
    try:
        return await build_proposal_qa(get_db(), tender_id, user.id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/{tender_id}/post-mortem")
async def post_mortem(tender_id: str,
                      user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Post-mortem από τα ΥΠΑΡΧΟΝΤΑ bid_outcomes + matches + thumbs."""
    try:
        return await build_post_mortem(get_db(), tender_id, user.id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
