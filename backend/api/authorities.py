"""Contracting authorities API — read-only listing for the UI."""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query

from backend.db.repositories import authority_repo

router = APIRouter(prefix="/api/authorities", tags=["authorities"])


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: (str(v) if isinstance(v, ObjectId) else v) for k, v in doc.items()}
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


@router.get("")
async def list_authorities(
    has_isupplies: bool = Query(False),
    active_only: bool = Query(True),
    limit: int = Query(200, ge=1, le=1000),
) -> list[dict[str, Any]]:
    docs = await authority_repo.list_authorities(
        active_only=active_only, has_isupplies=has_isupplies, limit=limit
    )
    return [_serialize(d) for d in docs]


@router.get("/{authority_id}")
async def get_authority(authority_id: str) -> dict[str, Any]:
    doc = await authority_repo.get_authority(authority_id)
    if not doc:
        raise HTTPException(status_code=404, detail="not found")
    return _serialize(doc)
