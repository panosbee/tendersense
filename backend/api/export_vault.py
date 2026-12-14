"""📓 Vault Export API — ο «δεύτερος εγκέφαλος» ως HTTP (sync/plugin-ready!).

GET  /api/export/vault  → ολόκληρο το vault του χρήστη (JSON: path → md!)
POST /api/export/notes  → οι σημειώσεις/αποφάσεις του vault → πίσω (labels!)

TENANT-SAFE: μόνο τα δικά του — όπως ακριβώς το /darkroom για tenants.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response as FastResponse
from pydantic import BaseModel, Field

from backend.db.mongo import get_db
from backend.deps import require_obsidian_vault
from backend.models.user import User

router = APIRouter(prefix="/api/export", tags=["export"])


@router.get("/vault")
async def export_vault(
    user: User = Depends(require_obsidian_vault()),
) -> dict[str, Any]:
    """📓 Το vault (INTERNAL tool — απόφαση 13/10: operator μόνο!).

    Enterprise/Enterprise+/FundSense + ADMIN-ONLY (εκτός πελατών!).
    """
    if not getattr(user, "is_admin", False):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "INTERNAL tool.")
    from backend.core.obsidian_vault import build_vault

    db = get_db()
    udoc = await db["users"].find_one(
        {"_id": user.id}, {"company_name": 1, "email": 1})
    return await build_vault(db, {"_id": user.id, **(udoc or {})})


class NoteItem(BaseModel):
    tender_id: str = Field(default="", max_length=40)
    notes: str = ""
    decision: str = Field(default="", max_length=20)


class NotesPayload(BaseModel):
    items: list[NoteItem] = Field(default_factory=list)


@router.post("/notes")
async def export_notes(
    payload: NotesPayload,
    user: User = Depends(require_obsidian_vault()),
) -> dict[str, Any]:
    """Οι σημειώσεις (INTERNAL tool — operator μόνο!)."""
    if not getattr(user, "is_admin", False):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "INTERNAL tool.")
    from backend.core.obsidian_vault import save_user_notes

    if not payload.items:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Χωρίς σημειώσεις.")
    items = [it.model_dump() for it in payload.items]
    return await save_user_notes(get_db(), user.id, items)


# ── 🔒 /vault/ nginx auth_request (per-user! ΜΟΝΟ το δικό του!) ─────────────

@router.get("/vault/verify")
async def vault_verify(request: Request) -> FastResponse:
    """nginx auth_request: ADMIN-ONLY (operator tool — όχι πελάτες!).

    Απόφαση χρήστη (13/10): το Obsidian δεν εντυπωσίασε → εκτός sidebar,
    εκτός πελατών — μένει INTERNAL για τον operator! 200=admin, 401/403=έξω.
    """
    from bson import ObjectId

    from backend.db.mongo import get_db
    from backend.security import decode_token

    tok = request.cookies.get("ts_vault") or ""
    if not tok:
        return FastResponse(status_code=401)
    try:
        payload = decode_token(tok)
        uid = ObjectId(str(payload.get("sub") or ""))
    except Exception:  # noqa: BLE001
        return FastResponse(status_code=401)

    u = await get_db()["users"].find_one(
        {"_id": uid}, {"is_admin": 1, "token_version": 1})
    if not u:
        return FastResponse(status_code=401)
    from backend.deps import token_version_ok

    if not token_version_ok(payload, u):
        return FastResponse(status_code=401)
    if u.get("is_admin"):
        return FastResponse(status_code=200)  # ΜΟΝΟ ο operator!
    return FastResponse(status_code=403)
