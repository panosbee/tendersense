"""🔌 API access για ΟΛΟΥΣ τους οργανισμούς (edition-agnostic — default).

Τα keys/credits του οργανισμού από το Host (subdomain). Ίδιο core με το
InvestSense, αλλά ΧΩΡΙΣ edition/plan gating: κάθε ενεργός enterprise
οργανισμός (advisor ή supplier) έχει REST API + MCP από default.

Fail-closed: χωρίς org host 403· keys μόνο για μέλη του org· assets
(credits) ανά org. ΠΟΤΕ raw key σε list/log.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from backend.deps import OrgContext, require_org

router = APIRouter(prefix="/api", tags=["api-access"])


class ApiKeyRequest(BaseModel):
    name: str = "default"


class CreditsRequest(BaseModel):
    amount: int = 1000


def _public_base(request: Request) -> str:
    """To δημόσιο base URL από το Host (πίσω από nginx/proxy)."""
    host = (request.headers.get("host") or "").split(",")[0].strip()
    proto = (request.headers.get("x-forwarded-proto")
             or request.url.scheme or "https").split(",")[0].strip()
    return f"{proto}://{host}" if host else "https://tendersense.gr"


@router.post("/api-keys", status_code=201)
async def create_api_key(
        payload: ApiKeyRequest,
        ctx: OrgContext = Depends(require_org)) -> dict[str, Any]:
    """Νέο API key — το raw εμφανίζεται ΜΙΑ φορά (hash-only storage)."""
    from backend.core.investsense.api_keys import create_key
    from backend.db.mongo import get_db

    return await create_key(get_db(), ctx.org_id, name=payload.name)


@router.get("/api-keys")
async def list_api_keys(
        request: Request,
        ctx: OrgContext = Depends(require_org)) -> dict[str, Any]:
    """Λίστα keys (prefixes — όχι raw) + credits + MCP URL του host."""
    from backend.core.investsense.api_keys import CREDITS_COLLECTION
    from backend.core.investsense.api_keys import list_keys
    from backend.db.mongo import get_db

    db = get_db()
    cr = await db[CREDITS_COLLECTION].find_one(
        {"org_id": ctx.org_id}) or {}
    return {"keys": await list_keys(db, ctx.org_id),
            "credits": int(cr.get("balance") or 0),
            "mcp_url": _public_base(request) + "/mcp",
            "org": ctx.org.get("name") or ""}


@router.delete("/api-keys/{prefix}")
async def revoke_api_key(
        prefix: str,
        ctx: OrgContext = Depends(require_org)) -> dict[str, Any]:
    from backend.core.investsense.api_keys import revoke_key
    from backend.db.mongo import get_db

    ok = await revoke_key(get_db(), ctx.org_id, prefix)
    if not ok:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Άγνωστο API key")
    return {"ok": True}


@router.post("/api-keys/credits")
async def add_api_credits(
        payload: CreditsRequest,
        ctx: OrgContext = Depends(require_org)) -> dict[str, Any]:
    """Top-up credits — admin ή ιδιοκτήτης του οργανισμού."""
    if not ctx.user.is_admin and str(
            ctx.org.get("owner_user_id")) != str(ctx.user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Μόνο ο ιδιοκτήτης ή admin μπορεί top-up.")
    from backend.core.investsense.api_keys import top_up
    from backend.db.mongo import get_db

    return {"balance": await top_up(get_db(), ctx.org_id, payload.amount)}
