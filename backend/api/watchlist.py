"""Watchlist API — «Ακολουθώ» φορείς/εταιρείες/CPV + feed κινήσεων.

Endpoints:
  GET    /api/watchlist            — τα items του χρήστη
  POST   /api/watchlist            — προσθήκη (idempotent)
  DELETE /api/watchlist/{item_id}  — soft delete
  GET    /api/watchlist/check      — «το ακολουθώ?» (για κουμπιά UI)
  GET    /api/watchlist/feed       — οι κινήσεις (unread count μαζί)
  POST   /api/watchlist/feed/read  — σήμανε ως διαβασμένα
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.core.watchlist.matching import (
    MAX_ITEMS_PER_USER,
    WatchlistError,
    prepare_item,
)
from backend.db.repositories import watchlist_repo as repo
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


class WatchlistAdd(BaseModel):
    kind: str = Field(description="authority | company | cpv")
    name: str = Field(min_length=2, max_length=300)
    label: str | None = Field(default=None, max_length=120)


class FeedRead(BaseModel):
    ids: list[str] | None = None
    all: bool = False


@router.get("")
async def watchlist_list(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    items = await repo.list_items(user.id)
    return {"items": items, "count": len(items),
            "max_items": MAX_ITEMS_PER_USER}


@router.post("", status_code=201)
async def watchlist_add(
    payload: WatchlistAdd,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        norm = prepare_item(payload.kind, payload.name, payload.label)
        item, created = await repo.add_item(
            user_id=user.id, kind=norm["kind"], key=norm["key"],
            label=norm["label"])
    except WatchlistError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"item": item, "created": created}


@router.delete("/{item_id}")
async def watchlist_delete(
    item_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        ok = await repo.deactivate_item(item_id, user.id)
    except WatchlistError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="Το item δεν βρέθηκε")
    return {"ok": True}


@router.get("/check")
async def watchlist_check(
    kind: str = Query(min_length=2, max_length=20),
    name: str = Query(min_length=2, max_length=300),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        norm = prepare_item(kind, name)
    except WatchlistError:
        return {"watched": False, "item_id": None}
    found = await repo.find_item(user.id, norm["kind"], norm["key"])
    return {"watched": bool(found),
            "item_id": str(found["_id"]) if found else None}


@router.get("/feed")
async def watchlist_feed(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    unread_only: bool = Query(default=False),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    items, unread = await repo.list_feed(
        user.id, limit=limit, offset=offset, unread_only=unread_only)
    return {"items": items, "unread": unread}


@router.post("/feed/read")
async def watchlist_feed_read(
    payload: FeedRead,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    marked = await repo.mark_read(user.id, ids=payload.ids, all_=payload.all)
    return {"marked": marked}
