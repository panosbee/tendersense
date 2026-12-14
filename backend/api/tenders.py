"""Tenders API — public list/detail (read-only for now)."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.core.ai.service import get_or_create_tender_summary
from backend.db.mongo import get_db
from backend.db.repositories import tender_repo
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/tenders", tags=["tenders"])


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        else:
            out[k] = v
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


@router.get("")
async def list_tenders(
    status_filter: str | None = Query(None, alias="status"),
    source: str | None = None,
    q: str | None = Query(None, description="Free-text search in title"),
    authority_id: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    skip: int = Query(0, ge=0),
) -> dict[str, Any]:
    from backend.core.ttl_cache import ttl_get, ttl_set

    cache_key = (f"tenders:{status_filter}:{source}:{q}:"
                 f"{authority_id}:{limit}:{skip}")
    cached = ttl_get(cache_key)
    if cached is not None:
        return cached
    result = await _list_tenders_inner(
        status_filter=status_filter, source=source, q=q,
        authority_id=authority_id, limit=limit, skip=skip)
    ttl_set(cache_key, result, 60)
    return result


async def _list_tenders_inner(
    *,
    status_filter: str | None,
    source: str | None,
    q: str | None,
    authority_id: str | None,
    limit: int,
    skip: int,
) -> dict[str, Any]:
    aid: ObjectId | None = None
    if authority_id:
        if not ObjectId.is_valid(authority_id):
            raise HTTPException(status_code=400, detail="invalid authority_id")
        aid = ObjectId(authority_id)
    items, total = await tender_repo.list_tenders(
        status=status_filter,
        authority_id=aid,
        source=source,
        text_query=q,
        limit=limit,
        skip=skip,
    )
    return {
        "total": total,
        "limit": limit,
        "skip": skip,
        "items": [_serialize(d) for d in items],
    }


@router.get("/{tender_id}")
async def get_tender(tender_id: str) -> dict[str, Any]:
    doc = await tender_repo.get_by_id(tender_id)
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")
    return _serialize(doc)


@router.get("/{tender_id}/win-intelligence")
async def win_intelligence(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Rank-only market winner intelligence for one tender."""
    from backend.core.graph.win_intel import build_win_intelligence

    try:
        out = await build_win_intelligence(get_db(), tender_id, user.id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))
    if not out:
        raise HTTPException(status_code=404, detail="Tender not found")
    return out


@router.post("/{tender_id}/summary")
async def generate_summary(
    tender_id: str,
    force: bool = Query(False),
    _: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate (or fetch cached) AI summary for a single tender."""
    try:
        return await get_or_create_tender_summary(tender_id, force=force)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
