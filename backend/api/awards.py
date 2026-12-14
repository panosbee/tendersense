"""Awards API — pricing intel from Διαύγεια.

Public to authenticated users. All hits go through 24h cache to be polite.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from backend.core.diavgeia.client import (
    aggregate_pricing,
    get_decision,
    search_awards,
)
from backend.db.repositories import award_repo
from backend.deps import require_active_license as get_current_user
from backend.models.user import User


router = APIRouter(prefix="/api/awards", tags=["awards"])


def _ensure_decision_urls(decisions: list[dict[str, Any]]) -> None:
    """Κάθε απόφαση ΠΡΕΠΕΙ να έχει ενεργό link προβολής — από το ΑΔΑ πάντα."""
    for d in decisions:
        ada = d.get("ada")
        if ada and not d.get("url"):
            d["url"] = f"https://diavgeia.gov.gr/decision/view/{ada}"


@router.get("/funding-calls")
async def funding_calls(
    sector: str | None = Query(None, description="Κλάδος ICT (π.χ. cybersecurity, cloud)"),
    limit: int = Query(50, ge=1, le=200),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Προσκλήσεις χρηματοδότησης ΕΣΠΑ / Ελλάδα 2.0 + αποφάσεις ένταξης."""
    from backend.core.crawler.funding_calls import list_funding_calls

    items = await list_funding_calls(sector=sector, limit=limit)
    return {"total": len(items), "items": items}


@router.post("/funding-calls/sweep")
async def sweep_funding_calls(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Χειροκίνητο sweep προσκλήσεων (κανονικά τρέχει ημερήσια 06:00)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    from backend.core.crawler.funding_calls import sweep_funding_calls as _sweep

    return await _sweep()


@router.get("/ted-render/{publication_number}")
async def ted_render(
    publication_number: str,
    format: str = Query("PDF", pattern="^(PDF|HTML)$"),
    language: str = Query("el", pattern="^(el|en)$"),
) -> Response:
    """Επίσημο render TED notice (PDF/HTML) — TED Visualisation API.

    Δημόσιο (χωρίς auth): το περιεχόμενο είναι δημόσια δεδομένα TED.
    """
    from backend.core.crawler.ted_crawler import ted_visualise

    content = await ted_visualise(publication_number, fmt=format, language=language)
    if not content:
        raise HTTPException(status_code=502, detail="TED render απέτυχε (key ή notice)")
    media = "application/pdf" if format == "PDF" else "text/html"
    return Response(content=content, media_type=media)


@router.get("/search")
async def awards_search(
    q: str = Query(..., min_length=2, description="Λέξεις κλειδιά (ελληνικά/αγγλικά)"),
    organization_id: str | None = Query(None, description="Διαύγεια org id (προαιρετικό)"),
    page: int = Query(0, ge=0),
    size: int = Query(20, ge=1, le=50),
    award_only: bool = Query(True, description="Μόνο αναθέσεις/συμβάσεις"),
    refresh: bool = Query(False, description="Παράκαμψη cache"),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cached = None if refresh else await award_repo.get_cached_search(
        q, organization_id, page, size, award_only
    )
    if cached:
        cached["_cached"] = True
        _ensure_decision_urls(cached.get("decisions") or [])
        return cached

    try:
        result = await search_awards(
            q,
            organization_id=organization_id,
            page=page,
            size=size,
            award_only=award_only,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Διαύγεια unavailable: {e}")

    result["pricing"] = aggregate_pricing(result["decisions"])
    _ensure_decision_urls(result["decisions"])
    await award_repo.set_cached_search(q, organization_id, page, size, award_only, result)
    await award_repo.upsert_decisions(result["decisions"])
    result["_cached"] = False
    return result


@router.get("/decision/{ada}")
async def awards_get(ada: str, _user: User = Depends(get_current_user)) -> dict[str, Any]:
    d = await get_decision(ada)
    if not d:
        raise HTTPException(status_code=404, detail="Δεν βρέθηκε ΑΔΑ")
    await award_repo.upsert_decisions([d])
    return d


@router.get("/by-organization/{organization_id}")
async def awards_by_organization(
    organization_id: str,
    limit: int = Query(50, ge=1, le=200),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    docs = await award_repo.find_by_organization(organization_id, limit=limit)
    _ensure_decision_urls(docs)
    return {
        "organization_id": organization_id,
        "count": len(docs),
        "decisions": docs,
        "pricing": aggregate_pricing(docs),
    }
