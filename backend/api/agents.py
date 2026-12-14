"""AI Agents API — Tender Analyzer + Price Intelligence + Proposal Drafter + Competitor Intelligence."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from backend.core.agents.service import (
    get_or_create_bid_no_bid_decision,
    get_or_create_compliance_matrix,
    get_or_create_competitor_intel,
    get_or_create_deep_competitor_research,
    get_or_create_draft_package,
    get_or_create_pricing_analysis,
    get_or_create_proposal_draft,
    get_or_create_tender_analysis,
    list_tender_reports,
)
from backend.deps import require_active_license as get_current_user
from backend.models.user import User

router = APIRouter(prefix="/api/agents", tags=["agents"])


@router.post("/analyze/{tender_id}")
async def run_tender_analyzer(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    use_my_catalog: bool = Query(
        True,
        description="Pass the user's active catalog so the agent fills catalog_matches.",
    ),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Tender Analyzer agent. Πάντα DeepSeek V4-Pro."""
    try:
        return await get_or_create_tender_analysis(
            tender_id,
            user_id=user.id if use_my_catalog else None,
            force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/pricing/{tender_id}")
async def run_price_intelligence(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Price Intelligence agent.

    Συνδυάζει ιστορικά awards από Διαύγεια + DeepSeek V4-Pro για συστάσεις
    τιμής ανά item. Καλό να έχει προηγηθεί Tender Analyzer (για να υπάρχουν
    extracted_items), αλλιώς πέφτει στα items του ίδιου του Tender.
    """
    try:
        return await get_or_create_pricing_analysis(
            tender_id, user_id=user.id, force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/draft/{tender_id}")
async def run_proposal_drafter(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Proposal Drafter agent (DeepSeek V4-Pro).

    Συνθέτει tender-level προσχέδιο πρότασης χρησιμοποιώντας τα reports
    των Tender Analyzer + Price Intelligence + του καταλόγου του χρήστη.
    Αν λείπουν τα προαπαιτούμενα reports, τα τρέχει αυτόματα.
    """
    try:
        return await get_or_create_proposal_draft(
            tender_id, user_id=user.id, force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/proposal/{tender_id}")
async def get_proposal_document(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """«Η προσφορά σου είναι έτοιμη» — το πλήρες έγγραφο πρότασης.

    Φέρνει το cached proposal draft (ή το δημιουργεί — ο drafter τρέχει
    τα προαπαιτούμενα μόνος του) και το επιστρέφει με τα στοιχεία του
    διαγωνισμού και της εταιρείας, έτοιμο για προβολή/εξαγωγή.
    """
    from backend.db.mongo import get_db

    try:
        out = await get_or_create_proposal_draft(
            tender_id, user_id=user.id, force=False,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    db = get_db()
    tender = await db["tenders"].find_one({"_id": ObjectId(tender_id)})
    payload = out.get("payload") or {}
    return {
        "tender_id": tender_id,
        "tender_title": (tender or {}).get("title"),
        "authority_name": (tender or {}).get("authority_name"),
        "deadline": (tender or {}).get("deadline").isoformat()
        if isinstance((tender or {}).get("deadline"), datetime) else None,
        "estimated_value_eur": (tender or {}).get("estimated_value_eur"),
        "company_name": user.company_name,
        "cached": bool(out.get("cached")),
        "payload": payload,
        "disclaimer": (
            "ΠΡΟΣΧΕΔΙΟ ΠΡΟΣΦΟΡΑΣ — απαιτεί υποχρεωτικά ανθρώπινο έλεγχο, "
            "επικύρωση όλων των στοιχείων και προσαρμογή πριν την υποβολή. "
            "Κανένα πεδίο δεν υποκαθιστά τη διοικητική/νομική ευθύνη του "
            "προσφέροντος."
        ),
    }


@router.get("/proposal/{tender_id}/export-gate")
async def proposal_export_gate(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict:
    from backend.core.bid_compliance.gate import build_export_gate

    return await build_export_gate(user, tender_id)


@router.get("/proposal/{tender_id}/export")
async def export_proposal_document(
    tender_id: str,
    format: str = Query(default="docx", pattern="^(docx)$"),
    user: User = Depends(get_current_user),
) -> Response:
    """Εξαγωγή της πρότασης σε Word."""
    from backend.core.authority.exports import build_export
    from backend.core.bid_compliance.gate import build_export_gate

    gate = await build_export_gate(user, tender_id)
    if not gate.get("ready"):
        raise HTTPException(
            status_code=409,
            detail={"code": "export_blocked", **gate},
        )
    try:
        out = await get_or_create_proposal_draft(
            tender_id, user_id=user.id, force=False,
        )
    except (LookupError, ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    from backend.db.mongo import get_db

    db = get_db()
    tender = await db["tenders"].find_one({"_id": ObjectId(tender_id)})
    payload = out.get("payload") or {}
    data = {
        "authority": (tender or {}).get("authority_name") or "Φορέας",
        "company": user.company_name,
        "tender_title": (tender or {}).get("title") or "",
        "deadline": ((tender or {}).get("deadline").isoformat()
                     if isinstance((tender or {}).get("deadline"), datetime) else None),
        "sections": payload.get("sections") or [],
        "checklist": payload.get("checklist") or [],
        "gaps": payload.get("gaps") or [],
        "suggested_total_price_eur": payload.get("suggested_total_price_eur"),
        "suggested_discount_pct": payload.get("suggested_discount_pct"),
        "pricing_strategy": payload.get("pricing_strategy"),
        "summary_gr": payload.get("summary_gr"),
    }
    content, media_type, filename = await build_export(
        type="proposal", fmt="docx", data=data, authority=data["authority"])
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/bid-progress/{tender_id}")
async def bid_progress(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Ζωντανή πρόοδος αλυσίδας Bid/No-Bid (10→99%) — polling από το UI."""
    from backend.core.agents.progress import get_bid_progress

    return await get_bid_progress(tender_id, user.id) or {"percent": 0}


@router.get("/reports/{tender_id}")
async def list_reports(
    tender_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Cached agent reports για τον ΤΡΕΧΟΝΤΑ χρήστη (tenant isolation).

    Τα reports περιέχουν catalog-specific πληροφορίες (compliance, pricing,
    draft package) — ΠΟΤΕ δεν επιστρέφονται reports άλλου χρήστη.
    """
    try:
        items = await list_tender_reports(tender_id, user_id=user.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"total": len(items), "items": items}


@router.post("/compliance-matrix/{tender_id}")
async def run_compliance_matrix(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Auto Compliance Matrix + \U0001f9e0 B2G concepts."""
    try:
        from backend.core.investsense.ontology import \
            compliance_report_with_concepts

        return await compliance_report_with_concepts(
            tender_id,
            user_id=user.id,
            force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/draft-package/{tender_id}")
async def run_draft_package(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) evidence-backed Draft Package from Compliance Matrix."""
    try:
        return await get_or_create_draft_package(
            tender_id,
            user_id=user.id,
            force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/bid-decision/{tender_id}")
async def run_bid_no_bid_decision(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Bid/No-Bid decision from source agent reports."""
    try:
        return await get_or_create_bid_no_bid_decision(
            tender_id,
            user_id=user.id,
            force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/competitors/{tender_id}")
async def run_competitor_intel(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Competitor Intelligence agent (DeepSeek V4-Pro).

    Authority-scoped: αναλύει ποιοι ανάδοχοι κερδίζουν συστηματικά τον φορέα
    του διαγωνισμού, τι κατηγορίες κυριαρχούν, και πώς να τους ξεπεράσει
    ο πελάτης σε αυτόν τον συγκεκριμένο διαγωνισμό.
    """
    try:
        return await get_or_create_competitor_intel(
            tender_id, user_id=user.id, force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/deep-research/{tender_id}")
async def run_deep_competitor_research(
    tender_id: str,
    force: bool = Query(False, description="Bypass cache, re-run agent."),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Run (or fetch cached) Deep Competitor Research via Brave + local fetch + AI.

    Κάνει ζωντανή multi-hop έρευνα στο public web (αργό, ~60-180s) για να
    βρει πιθανούς ανταγωνιστές, market positioning, πρόσφατες αναθέσεις και
    στρατηγικές συστάσεις. Συμπληρωματικό στο authority-scoped competitor
    intelligence — εδώ κοιτάμε προς τα έξω, στην πραγματική αγορά.
    """
    user_company = (user.company_name or "").strip() or None
    try:
        return await get_or_create_deep_competitor_research(
            tender_id,
            user_id=user.id,
            user_company=user_company,
            force=force,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── 🤖 Κάλχας Proactive — ο Κάλχας έψαξε για σένα! ──────────────────────────

@router.get("/proactive")
async def kalchas_proactive_get(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Τα ευρήματα του προληπτικού scan (unread → badge «🔴» στο UI!)."""
    from backend.db.mongo import get_db

    d = await get_db()["kalchas_digests"].find_one(
        {"user_id": user.id, "seen": False},
        {"items": 1, "created_at": 1})
    if not d:
        return {"unread": False, "items": []}
    return {
        "unread": True,
        "items": d.get("items") or [],
        "created_at": (d.get("created_at").isoformat()
                       if d.get("created_at") else None),
    }


@router.post("/proactive/seen")
async def kalchas_proactive_seen(
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Σήμανε τα digests ως διαβασμένα (μετά το greeting στο chat!)."""
    from backend.db.mongo import get_db

    res = await get_db()["kalchas_digests"].update_many(
        {"user_id": user.id, "seen": False},
        {"$set": {"seen": True, "seen_at": datetime.now(timezone.utc)}})
    return {"marked": res.modified_count}
