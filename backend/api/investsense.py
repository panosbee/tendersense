"""InvestSense API (Phase 0) — org-scoped clients & mandates.

ΚΑΘΕ endpoint περνάει από ``require_investsense`` (org context + edition +
membership). Η απομόνωση είναι στο service layer (org_id σε κάθε query).
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import (APIRouter, Depends, File, HTTPException, UploadFile,
                     status)
from pydantic import BaseModel, Field

from backend.core.investsense import service
from backend.deps import InvestContext, require_investsense
from backend.models.investment import (
    CreateClientRequest,
    CreateMandateRequest,
    UpdateClientRequest,
    UpdateMandateRequest,
)

router = APIRouter(prefix="/api/investsense", tags=["investsense"])


def _serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = dict(doc)
    if out.get("_id") is not None:
        out["id"] = str(out.pop("_id"))
    for key in ("org_id", "client_id"):
        if out.get(key) is not None:
            out[key] = str(out[key])
    for key in ("created_at", "updated_at"):
        if out.get(key) is not None:
            out[key] = out[key].isoformat()
    return out


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                         detail=f"{what} δεν βρέθηκε.")


# ── Clients ────────────────────────────────────────────────────────────────
@router.get("/clients")
async def list_clients(include_archived: bool = False,
                       ctx: InvestContext = Depends(require_investsense)):
    docs = await service.list_clients(ctx.org_id,
                                      include_archived=include_archived)
    return {"clients": [_serialize(d) for d in docs]}


@router.post("/clients", status_code=status.HTTP_201_CREATED)
async def create_client(payload: CreateClientRequest,
                        ctx: InvestContext = Depends(require_investsense)):
    doc = await service.create_client(
        ctx.org_id, name=payload.name, vat=payload.vat,
        contact_name=payload.contact_name,
        contact_email=payload.contact_email, notes=payload.notes)
    return _serialize(doc)


@router.get("/clients/{client_id}")
async def get_client(client_id: str,
                     ctx: InvestContext = Depends(require_investsense)):
    doc = await service.get_client(ctx.org_id, client_id)
    if doc is None:
        raise _not_found("Ο πελάτης")
    return _serialize(doc)


@router.patch("/clients/{client_id}")
async def update_client(client_id: str, payload: UpdateClientRequest,
                        ctx: InvestContext = Depends(require_investsense)):
    fields = payload.model_dump(exclude_unset=True)
    ok = await service.update_client(ctx.org_id, client_id, **fields)
    if not ok:
        raise _not_found("Ο πελάτης")
    return {"ok": True}


@router.delete("/clients/{client_id}")
async def archive_client(client_id: str,
                         ctx: InvestContext = Depends(require_investsense)):
    # Hard delete (όχι archive): ο χρήστης ζήτησε πραγματική διαγραφή.
    # Το archive γίνεται πλέον με PATCH {status: archived}.
    ok = await service.delete_client(ctx.org_id, client_id)
    if not ok:
        raise _not_found("Ο πελάτης")
    return {"ok": True}


# ── Mandates ───────────────────────────────────────────────────────────────
@router.get("/mandates")
async def list_mandates(client_id: str | None = None,
                        ctx: InvestContext = Depends(require_investsense)):
    docs = await service.list_mandates(ctx.org_id, client_id=client_id)
    return {"mandates": [_serialize(d) for d in docs]}


@router.post("/mandates", status_code=status.HTTP_201_CREATED)
async def create_mandate(payload: CreateMandateRequest,
                         ctx: InvestContext = Depends(require_investsense)):
    try:
        doc = await service.create_mandate(
            ctx.org_id, client_id=payload.client_id, title=payload.title,
            sectors=payload.sectors, ticket_min_eur=payload.ticket_min_eur,
            ticket_max_eur=payload.ticket_max_eur,
            geographies=payload.geographies, notes=payload.notes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=str(exc)) from None
    return _serialize(doc)


@router.get("/mandates/{mandate_id}")
async def get_mandate(mandate_id: str,
                      ctx: InvestContext = Depends(require_investsense)):
    doc = await service.get_mandate(ctx.org_id, mandate_id)
    if doc is None:
        raise _not_found("Το mandate")
    return _serialize(doc)


@router.patch("/mandates/{mandate_id}")
async def update_mandate(mandate_id: str, payload: UpdateMandateRequest,
                         ctx: InvestContext = Depends(require_investsense)):
    fields = payload.model_dump(exclude_unset=True)
    ok = await service.update_mandate(ctx.org_id, mandate_id, **fields)
    if not ok:
        raise _not_found("Το mandate")
    return {"ok": True}


@router.delete("/mandates/{mandate_id}")
async def archive_mandate_api(mandate_id: str,
                              ctx: InvestContext = Depends(require_investsense)):
    ok = await service.archive_mandate(ctx.org_id, mandate_id)
    if not ok:
        raise _not_found("Το mandate")
    return {"ok": True}


@router.get("/mandates/{mandate_id}/matches")
async def mandate_matches(mandate_id: str, limit: int = 20,
                          ctx: InvestContext = Depends(require_investsense)):
    """Signals ταιριασμένα με το Mandate Fingerprint (deterministic)."""
    from backend.core.investsense.early import HOT_STAGES
    from backend.core.investsense.matching import match_mandate
    from backend.db.mongo import get_db

    mandate = await service.get_mandate(ctx.org_id, mandate_id)
    if mandate is None:
        raise _not_found("Το mandate")
    cursor = get_db().invest_signals.find(
        {"stage": {"$in": list(HOT_STAGES)}},
        {"title": 1, "authority": 1, "signal_type": 1, "stage": 1,
         "budget_eur": 1, "source": 1, "source_url": 1, "contractors": 1,
         "mis": 1, "observed_at": 1, "first_seen": 1,
         "pub_date": 1, "end_date": 1}).sort(
        [("observed_at", -1), ("first_seen", -1)]).limit(10000)
    signals = [s async for s in cursor]
    matches = match_mandate(mandate, signals, limit=min(max(1, limit), 50))
    return {"mandate_id": mandate_id, "mandate_title": mandate.get("title"),
            "matches": matches}


class FdiCheckRequest(BaseModel):
    mode: str = "screening"
    target_sector: str | None = None
    stake_pct: float | None = None
    investor_country: str | None = None
    investor_controlled_by_third_country: bool = False
    amount_eur: float | None = None
    equity_pct: float | None = None


@router.post("/fdi-check")
async def fdi_check(payload: FdiCheckRequest,
                    ctx: InvestContext = Depends(require_investsense)):
    """FDI screening / Κίνητρα ΑΞΕ — deterministic pre-check (ν.5202/2025)."""
    from backend.core.investsense import fdi

    if payload.mode == "incentives":
        return fdi.check_axe_incentives(
            sector_text=payload.target_sector, amount_eur=payload.amount_eur,
            equity_pct=payload.equity_pct)
    return fdi.classify_fdi(
        target_sector=payload.target_sector, stake_pct=payload.stake_pct,
        investor_country=payload.investor_country,
        investor_controlled_by_third_country=(
            payload.investor_controlled_by_third_country))


@router.post("/mandates/{mandate_id}/brief")
async def mandate_brief(mandate_id: str, limit: int = 10,
                        ctx: InvestContext = Depends(require_investsense)):
    """AI draft Deal Brief από τα matches (evidence-first, human review)."""
    from backend.core.investsense.briefs import generate_brief
    from backend.core.investsense.early import HOT_STAGES
    from backend.core.investsense.matching import match_mandate
    from backend.db.mongo import get_db

    mandate = await service.get_mandate(ctx.org_id, mandate_id)
    if mandate is None:
        raise _not_found("Το mandate")
    cursor = get_db().invest_signals.find(
        {"stage": {"$in": list(HOT_STAGES)}},
        {"title": 1, "authority": 1, "signal_type": 1, "stage": 1,
         "budget_eur": 1, "source": 1, "source_url": 1, "contractors": 1,
         "mis": 1, "observed_at": 1, "first_seen": 1,
         "pub_date": 1, "end_date": 1}).sort(
        [("observed_at", -1), ("first_seen", -1)]).limit(10000)
    signals = [s async for s in cursor]
    matches = match_mandate(mandate, signals, limit=min(max(1, limit), 20))
    return await generate_brief(mandate, matches)


@router.post("/mandates/extract")
async def extract_mandate_pdf(file: UploadFile = File(...),
                              ctx: InvestContext = Depends(require_investsense)):
    """PDF memo/IM → AI draft πεδία mandate (human review πριν τη δημιουργία)."""
    data = await file.read()
    if len(data) > 12 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            "Το αρχείο υπερβαίνει τα 12MB.")
    fname = (file.filename or "").lower()
    if not fname.endswith(".pdf"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Υποστηρίζονται μόνο PDF (προς το παρόν).")
    if not data[:5].startswith(b"%PDF"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Το αρχείο δεν είναι έγκυρο PDF.")
    from backend.core.investsense.extraction import (
        MandateExtractionError,
        extract_mandate_from_pdf,
    )
    try:
        return await extract_mandate_from_pdf(data)
    except MandateExtractionError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            str(exc)) from None


@router.get("/signals/{signal_id}/timeline")
async def signal_timeline(signal_id: str,
                          ctx: InvestContext = Depends(require_investsense)):
    """Timeline ωρίμανσης: signal + αδέλφια + ΚΗΜΔΗΣ στάδια (Project Graph)."""
    from bson import ObjectId

    from backend.core.investsense.timeline import build_timeline
    from backend.db.mongo import get_db

    try:
        oid = ObjectId(signal_id)
    except Exception:  # noqa: BLE001
        raise _not_found("Το σήμα") from None
    signal = await get_db().invest_signals.find_one({"_id": oid})
    if signal is None:
        raise _not_found("Το σήμα")
    return await build_timeline(get_db(), signal)


@router.get("/map")
async def map_overview(stage: str | None = None, source: str | None = None,
                       ctx: InvestContext = Depends(require_investsense)):
    """Geographic intelligence: επενδυτικά σήματα ανά τοποθεσία (χάρτης)."""
    from backend.core.investsense.early import HOT_STAGES
    from backend.core.investsense.geo import aggregate_map
    from backend.core.ttl_cache import ttl_get, ttl_set
    from backend.db.mongo import get_db

    cache_key = f"imap:{stage or ''}:{source or ''}"
    cached = ttl_get(cache_key)
    if cached is not None:
        return cached
    query: dict = {"stage": {"$in": list(HOT_STAGES)}}
    if stage:
        query["stage"] = stage
    if source:
        query["source"] = source
    cursor = get_db().invest_signals.find(query, {
        "title": 1, "authority": 1, "stage": 1, "budget_eur": 1,
        "source": 1, "source_url": 1}).limit(8000)
    signals = [s async for s in cursor]
    out = aggregate_map(signals)
    ttl_set(cache_key, out, 300.0)
    return out


@router.get("/companies")
async def list_companies_api(q: str = "", limit: int = 50,
                             sort: str = "signals_count",
                             ctx: InvestContext = Depends(require_investsense)):
    """Target Radar — εταιρείες από structured δεδομένα (universal, deterministic)."""
    from backend.core.investsense.companies import list_companies
    from backend.db.mongo import get_db

    docs = await list_companies(get_db(), q=q, limit=limit, sort=sort)
    items = []
    for d in docs:
        items.append({
            "id": str(d.pop("_id", "")),
            "key": d.get("key"), "name": d.get("name"),
            "roles": d.get("roles") or {},
            "signals_count": d.get("signals_count") or 0,
            "ma_count": d.get("ma_count") or 0,
            "budget_eur": d.get("budget_eur"),
            "sources": d.get("sources") or [],
            "first_seen": d.get("first_seen"),
            "last_seen": d.get("last_seen"),
        })
    return {"companies": items, "query": q}


@router.get("/companies/{key}")
async def get_company_api(key: str,
                          ctx: InvestContext = Depends(require_investsense)):
    """Company 360 — πλήρες προφίλ (signals με ρόλους, ποσά, πηγές) + Surety."""
    from backend.core.investsense.companies import get_company
    from backend.db.mongo import get_db

    doc = await get_company(get_db(), key)
    if doc is None:
        raise _not_found("Η εταιρεία")
    doc["id"] = str(doc.pop("_id", ""))
    doc.pop("built_at", None)
    # Surety σύνδεση (γρήγορο — Mongo, ίδιο key format!)
    try:
        s = await get_db()["invest_surety_opportunities"].find_one(
            {"key": key},
            {"guarantee_eur": 1, "contracts_count": 1, "contractor_afm": 1})
        if s:
            doc["surety"] = {
                "guarantee_eur": s.get("guarantee_eur"),
                "contracts_count": s.get("contracts_count"),
                "contractor_afm": s.get("contractor_afm"),
            }
    except Exception:  # noqa: BLE001
        pass
    return doc


@router.get("/companies/{key}/public-exposure")
async def company_public_exposure_api(
    key: str,
    ctx: InvestContext = Depends(require_investsense),
) -> dict[str, Any]:
    """Public-contract exposure for a portfolio/company key (evidence-only)."""
    from backend.core.investsense.public_exposure import build_public_exposure
    from backend.db.mongo import get_db

    return await build_public_exposure(get_db(), key)


@router.get("/companies/{key}/gemi-match")
async def company_gemi_match(key: str,
                             ctx: InvestContext = Depends(require_investsense)):
    """Lazy ΓΕΜΗ matching κατά όνομα (throttled — μόνο όταν ζητηθεί)."""
    from backend.core.investsense import gemi
    from backend.core.investsense.companies import get_company
    from backend.db.mongo import get_db

    doc = await get_company(get_db(), key)
    if doc is None:
        raise _not_found("Η εταιρεία")
    from backend.core.investsense.intel import (gemi_match_score,
                                                gemi_pick_llm)

    matches: list[dict] = []
    afm = str(doc.get("contractor_afm") or "").strip()
    verified = False
    # 1) ΑΦΜ = ΤΑΥΤΟΤΗΤΑ (deterministic — το ισχυρότερο «match»!)
    if len(afm) == 9:
        comp = await gemi.get_company_by_afm(afm)
        if comp:
            verified = True
            matches.append({
                "name": comp.get("coNameEl"),
                "afm": afm,
                "ar_gemi": comp.get("arGemi"),
                "legal_type": (comp.get("legalType") or {}).get("descr"),
                "status": (comp.get("status") or {}).get("descr"),
                "city": (comp.get("municipality") or {}).get("descr"),
                "score": 1.0,
                "active": bool((comp.get("status") or {}).get("isActive")),
                "verified_afm": True,
                "matched_by": "afm",
            })

    method = "afm" if verified else "none"
    if not verified and str(doc.get("name") or "").strip():
        # 2) Έως 50 υποψήφιοι — τους δίνουμε στο LLM (V4: «ξέρει»!)
        results = await gemi.search_companies(
            name=str(doc.get("name") or ""), limit=50)
        cands: list[dict] = []
        seen = {afm} if afm else set()
        for r in results:
            a = str(r.get("afm") or "").strip()
            if a and a in seen:
                continue
            seen.add(a)
            cands.append({
                "name": str(r.get("coNameEl") or ""),
                "afm": a or None,
                "ar_gemi": r.get("arGemi"),
                "legal_type": (r.get("legalType") or {}).get("descr"),
                "status": (r.get("status") or {}).get("descr"),
                "city": (r.get("municipality") or {}).get("descr"),
                "active": bool((r.get("status") or {}).get("isActive")),
            })
        # 3) 🤖 LLM pick — 1 κλήση: «ποιος είναι ο ΣΩΣΤΟΣ;» (100% ή NONE)
        if cands:
            res = await gemi_pick_llm(str(doc.get("name") or ""), cands)
            if res is not None:
                method = "llm"
                if res.get("pick_index") is not None:
                    pick = dict(cands[res["pick_index"]])
                    pick["matched_by"] = "llm"
                    pick["reason"] = res.get("reason")
                    pick["score"] = gemi_match_score(
                        str(doc.get("name") or ""), pick["name"])
                    pick["verified_afm"] = False
                    matches.insert(0, pick)
            # 4) Εναλλακτικά deterministic (taύτιση tokens) — διαφάνεια
            for c in cands:
                if any(m.get("afm") and m.get("afm") == c.get("afm")
                       for m in matches):
                    continue
                score = gemi_match_score(str(doc.get("name") or ""), c["name"])
                if score >= 0.34:
                    matches.append({**c, "score": score,
                                    "matched_by": "tokens",
                                    "verified_afm": False})
            if method == "none":
                method = "tokens"
            if method != "llm":
                matches.sort(key=lambda m: (not m.get("verified_afm"),
                                            -m.get("score", 0)))
    return {"matches": matches[:3], "query": doc.get("name"),
            "afm": afm or None, "method": method,
            "llm_used": method == "llm"}


@router.post("/companies/{key}/snapshot")
async def company_snapshot_api(key: str,
                               ctx: InvestContext = Depends(require_investsense)):
    """🤖 AI Snapshot εταιρείας — evidence-only, cached 6h, abstention."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.intel import company_snapshot_llm
    from backend.db.mongo import get_db

    doc = await get_company(get_db(), key)
    if doc is None:
        raise _not_found("Η εταιρεία")
    doc.pop("_id", None)
    return await company_snapshot_llm(doc)


@router.get("/companies/{key}/macro")
async def company_macro_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """Sector mapping + Eurostat macro context + assumption scenarios."""
    from backend.core.macro.sector import company_sector_snapshot
    from backend.db.mongo import get_db

    return await company_sector_snapshot(get_db(), key)


@router.get("/companies/{key}/risk-direction")
async def company_risk_direction_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c9 Risk Direction (V2 §58) — κατεύθυνση κινδύνου με εξηγήσεις."""
    from backend.core.investsense.risk_direction import \
        company_risk_direction
    from backend.db.mongo import get_db

    out = await company_risk_direction(get_db(), key)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.post("/companies/rebuild")
async def rebuild_companies(ctx: InvestContext = Depends(require_investsense)):
    """(Re)χτίζει το materialized company index — idempotent, ασφαλές."""
    from backend.core.investsense.companies import build_company_index
    from backend.db.mongo import get_db

    return await build_company_index(get_db())


@router.post("/companies/backfill-parties")
async def backfill_parties(ctx: InvestContext = Depends(require_investsense)):
    """LLM extraction buyer/target για epant τίτλους (dogma: LLM=κείμενο)
    + rebuild του index. Fallback: deterministic parser."""
    from backend.core.investsense.companies import build_company_index
    from backend.core.investsense.epant_llm import backfill_epant_parties
    from backend.db.mongo import get_db

    db = get_db()
    extraction = await backfill_epant_parties(db)
    rebuild = await build_company_index(db)
    return {"extraction": extraction, "rebuild": rebuild}


@router.get("/surety")
async def list_surety_api(q: str = "", limit: int = 50,
                          ctx: InvestContext = Depends(require_investsense)):
    """Surety Bridge — ευκαιρίες εγγυήσεων από αναθέσεις ΔΙΑΥΓΕΙΑΣ (5%)."""
    from backend.core.investsense.surety import list_surety
    from backend.db.mongo import get_db

    docs = await list_surety(get_db(), q=q, limit=limit)
    items = []
    for d in docs:
        items.append({
            "id": str(d.pop("_id", "")),
            "key": d.get("key"), "contractor": d.get("contractor"),
            "contractor_afm": d.get("contractor_afm"),
            "contracts_count": d.get("contracts_count") or 0,
            "total_eur": d.get("total_eur"),
            "guarantee_eur": d.get("guarantee_eur"),
            "authorities": d.get("authorities") or [],
            "first_seen": d.get("first_seen"),
            "last_seen": d.get("last_seen"),
        })
    return {"opportunities": items, "query": q}


@router.get("/surety/{key}")
async def get_surety_api(key: str,
                         ctx: InvestContext = Depends(require_investsense)):
    """Surety 360 — συμβάσεις + εκτιμώμενες εγγυήσεις ανά σύμβαση."""
    from backend.core.investsense.surety import get_surety
    from backend.db.mongo import get_db

    doc = await get_surety(get_db(), key)
    if doc is None:
        raise _not_found("Η ευκαιρία")
    doc["id"] = str(doc.pop("_id", ""))
    doc.pop("built_at", None)
    return doc


@router.post("/surety/rebuild")
async def rebuild_surety(ctx: InvestContext = Depends(require_investsense)):
    """(Re)χτίζει τις surety ευκαιρίες από τις αναθέσεις — idempotent."""
    from backend.core.investsense.surety import build_surety_opportunities
    from backend.db.mongo import get_db

    return await build_surety_opportunities(get_db())


@router.get("/client-intel")
async def client_intel_api(vat: str = "", name: str = "",
                           ctx: InvestContext = Depends(require_investsense)):
    """Τι ξέρουμε για τον πελάτη — deterministic aggregates (αξία Client 360)."""
    from backend.core.investsense.intel import client_intel
    from backend.db.mongo import get_db

    return await client_intel(get_db(), vat=vat or None, name=name or None,
                              use_llm=True)


@router.get("/financials")
async def company_financials(afm: str = "", force: bool = False,
                             ctx: InvestContext = Depends(require_investsense)):
    """Οικονομικές καταστάσεις ΓΕΜΗ → extraction + deterministic ratios (V2)."""
    from backend.core.investsense.financials import analyze_company_financials
    from backend.db.mongo import get_db

    if not afm or len(afm.strip()) != 9:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Δώσε 9ψήφιο ΑΦΜ.")
    return await analyze_company_financials(get_db(), afm.strip(), force=force)


@router.get("/financials/history")
async def company_financials_history(
        vat: str = "", force: bool = False,
        ctx: InvestContext = Depends(require_investsense)):
    """4ετής σειρά εισηγμένης (yfinance, cache 7d) — margins/growth/CAGR."""
    from backend.core.investsense.financials_history import get_history
    from backend.db.mongo import get_db

    if not vat or len(vat.strip()) != 9:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Απαιτείται 9ψήφιο ΑΦΜ.")
    return await get_history(get_db(), vat.strip(), force=force)


@router.post("/links/backfill")
async def links_backfill(limit: int = 200, use_llm: bool = True,
                         recheck: bool = False,
                         ctx: InvestContext = Depends(require_investsense)):
    """🤖 Canonical links backfill — LLM tier με budget (ops/manual)."""
    from backend.core.investsense.linking import backfill_links
    from backend.db.mongo import get_db

    return await backfill_links(get_db(), limit=min(max(1, limit), 500),
                                use_llm=use_llm, recheck=recheck)


@router.post("/client-brief")
async def client_brief_api(vat: str = "", name: str = "",
                           ctx: InvestContext = Depends(require_investsense)):
    """🤖 AI Brief πελάτη — intel + cached financials, facts-only."""
    from backend.core.investsense.intel import client_brief_llm, client_intel
    from backend.db.mongo import get_db

    db = get_db()
    intel = await client_intel(db, vat=vat or None, name=name or None,
                               use_llm=True)
    fin = None
    if vat and len(vat.strip()) == 9:
        fin = await db["invest_financials"].find_one(
            {"afm": vat.strip()}, sort=[("year", -1)])
        if fin:
            fin.pop("_id", None)
    return await client_brief_llm(intel, fin)


@router.get("/weekly")
async def weekly_api(ctx: InvestContext = Depends(require_investsense)):
    """📅 Weekly Radar — τι άλλαξε τις τελευταίες 7 ημέρες."""
    from backend.core.investsense.weekly import weekly_radar
    from backend.db.mongo import get_db

    return await weekly_radar(get_db())


@router.get("/macro")
async def macro_series_api(
        dataset: str | None = None, limit: int = 100,
        ctx: InvestContext = Depends(require_investsense)):
    """Eurostat macro series — deterministic, source-dated, no LLM."""
    from backend.core.macro.eurostat import latest
    from backend.db.mongo import get_db

    return await latest(get_db(), dataset=dataset, limit=limit)


@router.get("/macro/sectors")
async def macro_sectors_api(
        ctx: InvestContext = Depends(require_investsense)):
    """NACE/KAD/CPV catalog + assumption_v1 sensitivities."""
    from backend.core.macro.sector import sector_overview
    from backend.db.mongo import get_db

    return await sector_overview(get_db())


@router.get("/macro/sensitivity")
async def macro_sensitivity_api(
        ctx: InvestContext = Depends(require_investsense)):
    """NACE × factor assumption_v1 sensitivity matrix."""
    from backend.core.macro.sector import sensitivity_matrix

    return sensitivity_matrix()


@router.get("/links")
async def canonical_links_api(
        kind: str, id: str, limit: int = 20,
        ctx: InvestContext = Depends(require_investsense)):
    """Read-only cross-module links: company/project/tender/funding/award/contract."""
    from backend.core.links.canonical import resolve_links
    from backend.db.mongo import get_db

    return await resolve_links(get_db(), kind, id, limit=limit)


@router.post("/macro/sync")
async def macro_sync_api(
        dataset: str | None = None,
        ctx: InvestContext = Depends(require_investsense)):
    """Manual Eurostat refresh for ops/seeding."""
    from backend.core.macro.eurostat import sync_all, sync_dataset
    from backend.db.mongo import get_db

    db = get_db()
    if dataset:
        return await sync_dataset(db, dataset)
    return await sync_all(db)


@router.post("/weekly/brief")
async def weekly_brief_api(ctx: InvestContext = Depends(require_investsense)):
    """🤖 AI σύνοψη εβδομάδας — 1 κλήση, cached/ημέρα, abstention."""
    from backend.core.investsense.weekly import weekly_brief_llm, weekly_radar
    from backend.db.mongo import get_db

    data = await weekly_radar(get_db())
    return await weekly_brief_llm(data)


@router.get("/meaning/chains")
async def meaning_chains(kind: str = "", limit: int = 25,
                         ctx: InvestContext = Depends(require_investsense)):
    """👁️ Φ1 — deterministic αλυσίδες (project | company)."""
    from backend.core.investsense.meaning import (chain_to_mermaid,
                                                 company_chains,
                                                 project_chains,
                                                 score_chains)
    from backend.core.investsense.relevance import (attach_relevance,
                                                    org_profile)
    from backend.db.mongo import get_db

    db = get_db()
    lim = min(max(1, limit), 100)
    chains = []
    if kind in ("", "project"):
        chains += await project_chains(db, limit=lim)
    if kind in ("", "company"):
        chains += await company_chains(db, limit=min(lim, 50))
    attach_relevance(chains, await org_profile(db, ctx.org_id))
    scored = score_chains(chains)
    for ch in scored:
        ch["flow"] = chain_to_mermaid(ch)
    return {"chains": scored, "count": len(scored)}


@router.get("/meaning/top")
async def meaning_top(ctx: InvestContext = Depends(require_investsense)):
    """👁️ Φ2 — ΤΟ 1-in-a-billion της στιγμής (deterministic)."""
    from backend.core.investsense.meaning import chain_to_mermaid, top_meaning
    from backend.core.investsense.relevance import org_profile
    from backend.db.mongo import get_db

    db = get_db()
    profile = await org_profile(db, ctx.org_id)
    out = await top_meaning(db, profile=profile)
    if out.get("meaning") and not out["meaning"].get("flow"):
        out["meaning"]["flow"] = chain_to_mermaid(out["meaning"])
    return out


@router.post("/meaning/push")
async def meaning_push(ctx: InvestContext = Depends(require_investsense)):
    """👁️ Φ3 — στείλε το σημερινό νόημα στο Telegram (manual)."""
    from backend.core.investsense.meaning import push_top_meaning
    from backend.db.mongo import get_db

    return await push_top_meaning(get_db())


class MeaningNarrateRequest(BaseModel):
    chain_id: str = Field(min_length=3, max_length=200)


@router.post("/meaning/narrate")
async def meaning_narrate(payload: MeaningNarrateRequest,
                          ctx: InvestContext = Depends(require_investsense)):
    """👁️ Κάλχας narrator — 1 αλυσίδα → αφήγηση + flowchart."""
    from backend.core.investsense.meaning import (company_chains,
                                                  narrate_chain_llm,
                                                  project_chains,
                                                  score_chains)
    from backend.core.investsense.relevance import (attach_relevance,
                                                    org_profile)
    from backend.db.mongo import get_db

    db = get_db()
    chains = await project_chains(db) + await company_chains(db)
    attach_relevance(chains, await org_profile(db, ctx.org_id))
    scored = score_chains(chains)
    chain = next((c for c in scored if c.get("id") == payload.chain_id),
                 None)
    if chain is None:
        raise _not_found("Η αλυσίδα")
    return await narrate_chain_llm(chain)


@router.get("/companies/{key}/backlog")
async def company_backlog_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4e6 Contract Backlog (V2 §26) — ανεκτέλεστο vs έσοδα (proxy)."""
    from backend.core.investsense.backlog import company_backlog
    from backend.db.mongo import get_db

    out = await company_backlog(get_db(), key)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.get("/companies/{key}/ownership")
async def company_ownership_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f30d GLEIF — νομική ταυτότητα + όμιλος (parents)."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.gleif import company_identity
    from backend.db.mongo import get_db

    doc = await get_company(get_db(), key)
    if doc is None:
        raise _not_found("Η εταιρεία")
    return await company_identity(str(doc.get("name") or ""))


class CovenantRequest(BaseModel):
    company_key: str | None = Field(default=None, max_length=200)
    company_name: str | None = Field(default=None, max_length=200)
    afm: str | None = Field(default=None, max_length=20)
    lender: str | None = Field(default=None, max_length=120)
    type: str = Field(default="net_debt_ebitda", max_length=40)
    label: str | None = Field(default=None, max_length=160)
    direction: str | None = Field(default=None, max_length=10)
    limit_value: float | None = None
    actual_override: float | None = None
    testing_note: str | None = Field(default=None, max_length=500)


@router.get("/companies/{key}/covenants")
async def company_covenants_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4ca Χρέος & Covenants — auto-valuation από financials + stress."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.covenants import company_covenants
    from backend.db.mongo import get_db

    doc = await get_company(get_db(), key)
    if doc is None:
        raise _not_found("Η εταιρεία")
    afm = str(doc.get("contractor_afm") or "").strip()
    return await company_covenants(get_db(), ctx.org_id, company_key=key,
                                   afm=afm or None)


@router.get("/covenants")
async def covenants_by_afm(afm: str = "",
                           ctx: InvestContext = Depends(require_investsense)):
    """📊 Covenants ανά ΑΦΜ (εταιρείες εκτός index) — auto-valuation."""
    from backend.core.investsense.covenants import company_covenants
    from backend.db.mongo import get_db

    return await company_covenants(get_db(), ctx.org_id,
                                   afm=afm.strip() or None)


@router.get("/portfolio/alerts")
async def portfolio_alerts_api(
        limit: int = 30,
        ctx: InvestContext = Depends(require_investsense)):
    """🔔 Αλλαγές στο χαρτοφυλάκιο (κυρώσεις/συμβάσεις/κίνηση τιμής)."""
    from backend.core.investsense.portfolio_alerts import list_alerts
    from backend.db.mongo import get_db

    return await list_alerts(get_db(), ctx.org_id, limit=limit)


@router.post("/portfolio/alerts/seen")
async def portfolio_alerts_seen(
        payload: dict | None = None,
        ctx: InvestContext = Depends(require_investsense)):
    """Σημείωση alerts ως αναγνωσμένα (όλα ή συγκεκριμένα dedup_keys)."""
    from backend.core.investsense.portfolio_alerts import mark_seen
    from backend.db.mongo import get_db

    ids = (payload or {}).get("ids") if isinstance(payload, dict) else None
    n = await mark_seen(get_db(), ctx.org_id,
                        ids if isinstance(ids, list) else None)
    return {"ok": True, "marked": n}


@router.get("/portfolio/export")
async def portfolio_export(
        fmt: str = "csv",
        ctx: InvestContext = Depends(require_investsense)):
    """📤 Export χαρτοφυλακίου (CSV με BOM ή XLSX)."""
    from fastapi.responses import Response

    from backend.core.investsense.portfolio_companies import get_portfolio
    from backend.core.investsense.portfolio_export import (
        rows,
        to_csv_bytes,
        to_xlsx_bytes,
    )
    from backend.db.mongo import get_db

    data = await get_portfolio(get_db(), ctx.org_id)
    table = rows(data.get("items") or [])
    if str(fmt).lower() in ("xlsx", "excel"):
        body = to_xlsx_bytes(table)
        return Response(
            content=body,
            media_type=("application/vnd.openxmlformats-officedocument"
                        ".spreadsheetml.sheet"),
            headers={"Content-Disposition":
                     'attachment; filename="tendersense-portfolio.xlsx"'})
    body = to_csv_bytes(table)
    return Response(
        content=body, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition":
                 'attachment; filename="tendersense-portfolio.csv"'})


@router.get("/comparables")
async def comparables_api(
        vat: str = "",
        ctx: InvestContext = Depends(require_investsense)):
    """📊 Comparables — ομοειδείς + benchmarks/multiples (fail-honest)."""
    from backend.core.investsense.comparables import find_comparables
    from backend.db.mongo import get_db

    return await find_comparables(get_db(), vat)


@router.get("/exit-readiness")
async def exit_readiness_api(
        vat: str = "", weights: str = "",
        ctx: InvestContext = Depends(require_investsense)):
    """🎯 Exit Readiness — 0-100 με configurable βάρη + «τι λείπει»."""
    import json

    from backend.core.investsense.exit_readiness import exit_readiness
    from backend.db.mongo import get_db

    w = None
    if weights:
        try:
            parsed = json.loads(weights)
            if isinstance(parsed, dict):
                w = parsed
        except Exception:  # noqa: BLE001
            w = None
    return await exit_readiness(get_db(), vat, w)


@router.get("/model-governance")
async def model_governance_api(
        ctx: InvestContext = Depends(require_investsense)):
    """🧪 Model Governance — spec, usage, Brier/calibration, last backtest."""
    from datetime import datetime, timezone

    from backend.core.investsense import model_governance as mg
    from backend.db.mongo import get_db

    db = get_db()
    preds = [p async for p in db["invest_risk_predictions"].find({})]
    report = mg.evaluate_predictions(preds, model_spec=mg.model_spec())
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    last = await db["model_governance_runs"].find_one(
        {}, sort=[("generated_at_dt", -1)])
    if last:
        last.pop("_id", None)
        dt = last.get("generated_at_dt")
        last["generated_at_dt"] = dt.isoformat() if dt else None
    report["last_run"] = last
    report["challenger_model"] = await db["model_registry"].find_one(
        {"model": "logistic-challenger-v1", "active": True}, {"_id": 0})
    return report


@router.get("/merton")
async def merton_api(
        vat: str = "",
        ctx: InvestContext = Depends(require_investsense)):
    """📐 Merton Distance-to-Default (εισηγμένες με shares+debt, fail-honest)."""
    from backend.core.investsense.merton import merton_for_company
    from backend.db.mongo import get_db

    return await merton_for_company(get_db(), vat)


@router.get("/explained-move")
async def explained_move_api(
        vat: str = "", force: bool = False,
        ctx: InvestContext = Depends(require_investsense)):
    """📉 «Γιατί κινήθηκε;» — evidence + narrator με citations (cached!)."""
    from backend.core.market.explained import explain_move
    from backend.db.mongo import get_db

    return await explain_move(get_db(), vat.strip(), force=force)


@router.get("/early-warnings")
async def early_warnings_api(
        ctx: InvestContext = Depends(require_investsense)):
    """📌 Πριν την κίνηση — warnings ημέρας + Brier stats."""
    from datetime import datetime, timezone

    from backend.core.market.early_warning import prediction_stats
    from backend.db.mongo import get_db

    db = get_db()
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    doc = await db["market_early_warnings"].find_one(
        {"date": day}, {"_id": 0}) or {}
    return {"date": day, "items": doc.get("items") or [],
            "stats": await prediction_stats(db)}


@router.get("/xaa-brief")
async def xaa_brief_api(
        force: bool = False,
        ctx: InvestContext = Depends(require_investsense)):
    """🧠 Σημερινή εικόνα ΧΑΑ — LLM σύνοψη πάνω στα explained moves."""
    from backend.core.market.explained import market_brief
    from backend.db.mongo import get_db

    return await market_brief(get_db(), force=force)


@router.get("/xaa-quotes")
async def xaa_quotes_api(
        ctx: InvestContext = Depends(require_investsense)):
    """📈 ΧΑΑ — ΟΛΕΣ οι verified εισηγμένες (και εκτός γράφου!)."""
    from backend.db.mongo import get_db

    db = get_db()
    quotes = await db["market_quotes"].find(
        {},
        {"_id": 0, "ticker": 1, "afm": 1, "name": 1, "matched_name": 1,
         "last_close": 1, "last_date": 1, "pct_1d": 1, "pct_5d": 1,
         "pct_20d": 1, "z20": 1, "n_bars": 1},
    ).to_list(500)
    vats = [str(q.get("afm")) for q in quotes if q.get("afm")]
    in_graph: set[str] = set()
    if vats:
        async for d in db["market_companies"].find(
                {"vat": {"$in": vats}}, {"vat": 1}):
            in_graph.add(str(d.get("vat")))
    for q in quotes:
        q["in_graph"] = str(q.get("afm")) in in_graph
    quotes.sort(key=lambda q: -abs(float(q.get("z20") or 0.0)))
    return {"items": quotes, "n": len(quotes),
            "with_graph": len(in_graph)}


# ── 💼 Χαρτοφυλάκιο (org-scoped) ────────────────────────────────────────────
class PortfolioAddRequest(BaseModel):
    vat: str = Field(default="", max_length=20)


@router.get("/portfolio")
async def portfolio_get(
        ctx: InvestContext = Depends(require_investsense)):
    """💼 Χαρτοφυλάκιο — οι εταιρείες του οργανισμού σε μία οθόνη."""
    from backend.core.investsense.portfolio_companies import get_portfolio
    from backend.db.mongo import get_db

    return await get_portfolio(get_db(), ctx.org_id)


@router.post("/portfolio/add")
async def portfolio_add(
        payload: PortfolioAddRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """➕ Προσθήκη εταιρείας (γράφος ΚΗΜΔΗΣ / εισηγμένες / μητρώο ΓΕΜΗ)."""
    from backend.core.investsense.portfolio_companies import add_item
    from backend.db.mongo import get_db

    out = await add_item(get_db(), ctx.org_id, vat=payload.vat)
    if not out.get("ok"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            out.get("reason") or "Αποτυχία προσθήκης.")
    return out


class GroupEntityRequest(BaseModel):
    key: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=2, max_length=200)
    country: str = Field(default="GR", max_length=2)
    vat: str | None = Field(default=None, max_length=30)
    registration: str | None = Field(default=None, max_length=40)
    entity_type: Literal["parent", "subsidiary", "participation", "merged"] = "subsidiary"
    consolidation: Literal["full", "equity", "none", "merged"] | None = None
    ownership_pct: float | None = Field(default=None, ge=0, le=100)
    ownership_direct_pct: float | None = Field(default=None, ge=0, le=100)
    ownership_indirect_pct: float | None = Field(default=None, ge=0, le=100)
    parent_key: str | None = Field(default=None, max_length=80)
    via_key: str | None = Field(default=None, max_length=80)
    role: str | None = Field(default=None, max_length=250)
    active: bool = True
    source: str | None = Field(default=None, max_length=300)
    verification_status: Literal["declared", "unverified", "verified",
                                 "rejected"] = "declared"
    evidence_url: str | None = Field(default=None, max_length=500)
    evidence_note: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=1000)


@router.get("/group")
async def group_overview(
        ctx: InvestContext = Depends(require_investsense)):
    """🏢 Όμιλος — parent/subsidiaries/participations/merged + coverage."""
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    return await group.overview(get_db(), ctx.org_id)


@router.get("/group/entities")
async def group_entities(
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    return {"items": await group.list_entities(get_db(), ctx.org_id)}


@router.post("/group/bootstrap")
async def group_bootstrap(
        ctx: InvestContext = Depends(require_investsense)):
    """Create the current organization/company as the group parent once."""
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    name = (getattr(ctx.user, "company_name", None)
            or (ctx.org or {}).get("name") or "").strip()
    if len(name) < 2:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Δεν υπάρχει όνομα εταιρείας για τη μητρική.")
    await group.ensure_parent(
        get_db(), ctx.org_id, name=name,
        vat=getattr(ctx.user, "vat_number", None),
        source="organization bootstrap",
    )
    return await group.overview(get_db(), ctx.org_id)


@router.post("/group/sync-portfolio")
async def group_sync_portfolio(
        ctx: InvestContext = Depends(require_investsense)):
    """Link Portfolio companies as unverified group participations."""
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    try:
        return await group.sync_portfolio(get_db(), ctx.org_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


@router.post("/group/entities")
async def group_entity_upsert(
        payload: GroupEntityRequest,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    try:
        out = await group.upsert_entity(
            get_db(), ctx.org_id, payload.model_dump())
        if payload.vat:
            from backend.core.company_bi.discovery import schedule_company_discovery

            schedule_company_discovery(ctx.user.id, payload.vat)
        return out
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


class GroupVerifyRequest(BaseModel):
    status: Literal["declared", "unverified", "verified", "rejected"]
    evidence_url: str | None = Field(default=None, max_length=500)
    evidence_note: str | None = Field(default=None, max_length=1000)


class GroupClassifyRequest(BaseModel):
    entity_type: Literal["parent", "subsidiary", "participation", "merged"]
    ownership_pct: float | None = Field(default=None, ge=0, le=100)
    consolidation: Literal["full", "equity", "none", "merged"] | None = None
    evidence_url: str | None = Field(default=None, max_length=500)
    evidence_note: str | None = Field(default=None, max_length=1000)


@router.post("/group/entities/{key}/verify")
async def group_entity_verify(
        key: str, payload: GroupVerifyRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """Human verification of a group entity with evidence — audit-friendly."""
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    try:
        item = await group.verify_entity(
            get_db(), ctx.org_id, key, status=payload.status,
            evidence_url=payload.evidence_url,
            evidence_note=payload.evidence_note, reviewer_id=ctx.user.id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "entity not found")
    return item


@router.post("/group/entities/{key}/classify")
async def group_entity_classify(
        key: str, payload: GroupClassifyRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """Human classification: type/ownership + evidence, marks verified."""
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    try:
        item = await group.classify_entity(
            get_db(), ctx.org_id, key, entity_type=payload.entity_type,
            ownership_pct=payload.ownership_pct,
            consolidation=payload.consolidation,
            evidence_url=payload.evidence_url,
            evidence_note=payload.evidence_note, reviewer_id=ctx.user.id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "entity not found")
    return item


@router.delete("/group/entities/{key}")
async def group_entity_delete(
        key: str,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense import group
    from backend.db.mongo import get_db

    ok = await group.delete_entity(get_db(), ctx.org_id, key)
    if not ok:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "entity not found")
    return {"ok": True}


class ExposureRequest(BaseModel):
    counterparty_vat: str | None = Field(default=None, max_length=20)
    counterparty_name: str | None = Field(default=None, max_length=180)
    exposure_type: Literal["public_contract", "trade_receivable", "surety",
                           "loan", "credit_line", "other"] = "public_contract"
    amount_eur: float = Field(ge=0)
    mitigation_eur: float = Field(default=0, ge=0)
    currency: str = Field(default="EUR", max_length=3)
    as_of: str | None = Field(default=None, max_length=10)
    source: str | None = Field(default=None, max_length=80)
    reference: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=1000)


class LimitRequest(BaseModel):
    scope_type: Literal["company", "group", "sector"] = "company"
    scope_key: str = Field(min_length=1, max_length=180)
    scope_label: str | None = Field(default=None, max_length=180)
    limit_eur: float = Field(gt=0)
    warning_pct: float = Field(default=80, ge=1, le=100)
    notes: str | None = Field(default=None, max_length=1000)


@router.get("/risk/overview")
async def risk_overview(
        as_of: str | None = None,
        ctx: InvestContext = Depends(require_investsense)):
    """Exposure/limits ledger with deterministic company/group/sector totals."""
    from backend.core.investsense.risk_ledger import overview
    from backend.db.mongo import get_db

    return await overview(get_db(), ctx.org_id, as_of=as_of)


@router.get("/risk/monitor")
async def risk_monitor(
        ctx: InvestContext = Depends(require_investsense)):
    """Entity risk for companies followed via Portfolio/Group/Watchlist."""
    from backend.core.investsense.risk_monitor import overview
    from backend.db.mongo import get_db

    return await overview(get_db(), ctx.org_id, ctx.user.id)


class RiskOutcomeRequest(BaseModel):
    company_key: str | None = Field(default=None, max_length=180)
    counterparty_vat: str | None = Field(default=None, max_length=20)
    company_name: str | None = Field(default=None, max_length=180)
    outcome: Literal["distress", "stable", "deteriorating", "recovered"]
    observed_at: str | None = Field(default=None, max_length=10)
    source: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/risk/outcomes", status_code=201)
async def risk_outcome_add(
        payload: RiskOutcomeRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """Record a human-observed outcome for future calibration."""
    from backend.core.investsense.risk_outcomes import add_outcome
    from backend.db.mongo import get_db

    try:
        return await add_outcome(
            get_db(), ctx.org_id, payload.model_dump(),
            user_id=ctx.user.id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


@router.get("/risk/outcomes")
async def risk_outcomes(
        limit: int = 200,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_outcomes import list_outcomes
    from backend.db.mongo import get_db

    return {"items": await list_outcomes(get_db(), ctx.org_id, limit=limit)}


@router.get("/risk/model-readiness")
async def risk_model_readiness(
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_outcomes import readiness
    from backend.db.mongo import get_db

    return await readiness(get_db(), ctx.org_id)


@router.get("/risk/exposures")
async def risk_exposures(
        limit: int = 500,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_ledger import list_exposures
    from backend.db.mongo import get_db

    return {"items": await list_exposures(get_db(), ctx.org_id, limit=limit)}


@router.post("/risk/exposures", status_code=201)
async def risk_exposure_add(
        payload: ExposureRequest,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_ledger import add_exposure
    from backend.db.mongo import get_db

    try:
        return await add_exposure(get_db(), ctx.org_id, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


@router.delete("/risk/exposures/{item_id}")
async def risk_exposure_delete(
        item_id: str,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_ledger import delete_exposure
    from backend.db.mongo import get_db

    if not await delete_exposure(get_db(), ctx.org_id, item_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "exposure not found")
    return {"ok": True}


@router.get("/risk/limits")
async def risk_limits(
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_ledger import list_limits
    from backend.db.mongo import get_db

    return {"items": await list_limits(get_db(), ctx.org_id)}


@router.post("/risk/limits", status_code=201)
async def risk_limit_add(
        payload: LimitRequest,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_ledger import add_limit
    from backend.db.mongo import get_db

    try:
        return await add_limit(get_db(), ctx.org_id, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


@router.delete("/risk/limits/{item_id}")
async def risk_limit_delete(
        item_id: str,
        ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.risk_ledger import delete_limit
    from backend.db.mongo import get_db

    if not await delete_limit(get_db(), ctx.org_id, item_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "limit not found")
    return {"ok": True}


@router.post("/risk/exposures/import-public")
async def risk_import_public_exposures(
        ctx: InvestContext = Depends(require_investsense)):
    """Import real public-contract exposures for the current org (idempotent)."""
    from backend.core.investsense.public_exposure_import import (
        seed_public_contract_exposures,
    )
    from backend.db.mongo import get_db

    return await seed_public_contract_exposures(get_db(), ctx.org_id)


@router.post("/risk/exposures/import")
async def risk_exposure_import(
        file: UploadFile = File(...),
        ctx: InvestContext = Depends(require_investsense)):
    """CSV/XLSX import for exposures (ΑΦΜ/επωνυμία + ποσό)."""
    from backend.core.investsense.risk_ledger import (
        import_exposures,
        parse_exposure_file,
    )
    from backend.db.mongo import get_db

    data = await file.read()
    if len(data) > 5_000_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Αρχείο πολύ μεγάλο (max 5MB).")
    try:
        rows = parse_exposure_file(data, file.filename or "")
        return await import_exposures(get_db(), ctx.org_id, rows)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            str(exc)) from None


@router.post("/risk/limits/import")
async def risk_limit_import(
        file: UploadFile = File(...),
        ctx: InvestContext = Depends(require_investsense)):
    """CSV/XLSX import for limits (scope_key + limit_eur)."""
    from backend.core.investsense.risk_ledger import (
        import_limits,
        parse_limit_file,
    )
    from backend.db.mongo import get_db

    data = await file.read()
    if len(data) > 5_000_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Αρχείο πολύ μεγάλο (max 5MB).")
    try:
        rows = parse_limit_file(data, file.filename or "")
        return await import_limits(get_db(), ctx.org_id, rows)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            str(exc)) from None


@router.post("/trade/portfolios/{pid}/to-risk")
async def trade_to_risk(
        pid: str,
        ctx: InvestContext = Depends(require_investsense)):
    """Create/update trade-receivable exposures from a trade portfolio."""
    from backend.core.investsense.risk_ledger import import_trade_portfolio
    from backend.db.mongo import get_db

    try:
        return await import_trade_portfolio(get_db(), ctx.org_id, pid)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


@router.post("/portfolio/remove")
async def portfolio_remove(
        payload: PortfolioAddRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """➖ Αφαίρεση εταιρείας από το χαρτοφυλάκιο."""
    from backend.core.investsense.portfolio_companies import remove_item
    from backend.db.mongo import get_db

    ok = await remove_item(get_db(), ctx.org_id, payload.vat)
    if not ok:
        raise _not_found("Η εταιρεία")
    return {"ok": True}


# ── 🔑 Public API keys & credits (για AI agents!) ───────────────────────────
class ApiKeyRequest(BaseModel):
    name: str = "default"


class CreditsRequest(BaseModel):
    amount: int = 1000


def _can_manage_api_keys(ctx: InvestContext) -> bool:
    return bool(ctx.user.is_admin or str(
        ctx.org.get("owner_user_id") or "") == str(ctx.user.id))


@router.post("/api-keys", status_code=201)
async def create_api_key(
        payload: ApiKeyRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """🔑 Νέο API key — owner/admin only."""
    if not _can_manage_api_keys(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Χρειάζεται owner ή admin για API keys.")
    from backend.core.investsense.api_keys import create_key
    from backend.db.mongo import get_db

    return await create_key(get_db(), ctx.org_id, name=payload.name)


@router.get("/api-keys")
async def list_api_keys(
        ctx: InvestContext = Depends(require_investsense)):
    """Λίστα keys (μόνο prefixes — ποτέ το raw!) + υπόλοιπο credits."""
    from backend.core.investsense.api_keys import (
        CREDITS_COLLECTION,
        list_keys,
    )
    from backend.db.mongo import get_db

    db = get_db()
    cr = await db[CREDITS_COLLECTION].find_one(
        {"org_id": ctx.org_id}) or {}
    return {"keys": await list_keys(db, ctx.org_id),
            "credits": int(cr.get("balance") or 0)}


@router.delete("/api-keys/{prefix}")
async def revoke_api_key(
        prefix: str,
        ctx: InvestContext = Depends(require_investsense)):
    if not _can_manage_api_keys(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Χρειάζεται owner ή admin για API keys.")
    from backend.core.investsense.api_keys import revoke_key
    from backend.db.mongo import get_db

    ok = await revoke_key(get_db(), ctx.org_id, prefix)
    if not ok:
        raise _not_found("Το API key")
    return {"ok": True}


@router.post("/api-keys/credits")
async def add_api_credits(
        payload: CreditsRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """Top-up credits — owner/admin only."""
    if not _can_manage_api_keys(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Χρειάζεται owner ή admin για credits.")
    from backend.core.investsense.api_keys import top_up
    from backend.db.mongo import get_db

    return {"balance": await top_up(get_db(), ctx.org_id, payload.amount)}


@router.get("/companies/{key}/scenarios")
async def company_scenarios_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f52e Σεναρια «τι θα γινει αν» — deterministic projections + Bayes."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.scenarios import company_scenarios
    from backend.db.mongo import get_db

    db = get_db()
    if await get_company(db, key) is None:
        raise _not_found("Η εταιρεία")
    out = await company_scenarios(db, key)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.get("/cyber")
async def cyber_intel(gr: int = 0,
                      _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f6e1\ufe0f Cyber Watchtower — τελευταιο threat intel (OTX)."""
    from backend.core.investsense.cyber import recent_cyber_signals
    from backend.db.mongo import get_db

    items = await recent_cyber_signals(get_db(), limit=15, gr_only=bool(gr))
    return {"count": len(items), "gr_only": bool(gr), "signals": items}


@router.post("/cyber/refresh")
async def cyber_refresh(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f6e1\ufe0f Manual fetch OTX pulses \u2192 signals."""
    from backend.core.investsense.cyber import ingest_cyber
    from backend.db.mongo import get_db

    return await ingest_cyber(get_db())


@router.get("/telegram")
async def telegram_signals(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4f1 Telegram Sense — τελευταία σήματα από δημόσια κανάλια."""
    from backend.core.investsense.telegram_sense import \
        recent_telegram_signals
    from backend.db.mongo import get_db

    items = await recent_telegram_signals(get_db(), limit=15)
    return {"count": len(items), "signals": items}


@router.post("/telegram/refresh")
async def telegram_refresh(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4f1 Manual fetch όλων των καναλιών (t.me/s) → signals."""
    from backend.core.investsense.telegram_sense import ingest_telegram_sense
    from backend.db.mongo import get_db

    return await ingest_telegram_sense(get_db())


@router.get("/memory")
async def memory_list(q: str = "", limit: int = 50,
                      ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Οργανωσιακή μνήμη — λίστα/αναζήτηση."""
    from backend.core.investsense.memory import list_memories
    from backend.db.mongo import get_db

    items = await list_memories(get_db(), ctx.org_id, q=q, limit=limit)
    return {"count": len(items), "memories": items}


@router.post("/memory", status_code=status.HTTP_201_CREATED)
async def memory_add(payload: dict, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Αποθήκευση σημείωσης/πληροφορίας/απόφασης."""
    from backend.core.investsense.memory import add_memory
    from backend.db.mongo import get_db

    doc = await add_memory(get_db(), ctx.org_id, payload.get("text") or "",
                           kind=payload.get("kind"),
                           user_id=ctx.user.id,
                           company_key=payload.get("company_key") or "",
                           company_name=payload.get("company_name") or "")
    if doc is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Κείμενο τουλάχιστον 3 χαρακτήρων.")
    return doc


@router.delete("/memory/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def memory_delete(memory_id: str,
                        ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Διαγραφή σημείωσης."""
    from backend.core.investsense.memory import delete_memory
    from backend.db.mongo import get_db

    ok = await delete_memory(get_db(), ctx.org_id, memory_id)
    if not ok:
        raise _not_found("Η σημείωση")
    return None


@router.get("/companies/{key}/factors")
async def company_factors_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9ea Factor exposures (energy/cyber/government/...)."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.factors import company_factor_profile
    from backend.db.mongo import get_db

    db = get_db()
    if await get_company(db, key) is None:
        raise _not_found("Η εταιρεία")
    out = await company_factor_profile(db, key)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.get("/companies/{key}/stress")
async def company_stress_api(
        key: str, energy: float | None = None,
        government: float | None = None, rates: float | None = None,
        cyber: float | None = None,
        ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9ea Stress test: ?energy=0.4&rates=150 — deterministic impacts!"""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.factors import company_stress
    from backend.db.mongo import get_db

    shocks: dict[str, float] = {}
    for k, v in (("energy", energy), ("government", government),
                 ("rates", rates), ("cyber", cyber)):
        if v is not None:
            shocks[k] = float(v)
    if not shocks:
        shocks = {"energy": 0.4, "government": -0.2, "rates": 150}
    db = get_db()
    if await get_company(db, key) is None:
        raise _not_found("Η εταιρεία")
    out = await company_stress(db, key, shocks)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.get("/propagation/concentration")
async def propagation_concentration(
        _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9ea Hidden concentration — «ΠΛΑΙΣΙΟ = 28 φορεις!» — deterministic."""
    from backend.core.investsense.propagation import hidden_concentration
    from backend.db.mongo import get_db

    return await hidden_concentration(get_db())


@router.get("/propagation/shock")
async def propagation_shock(
        entity: str, _ctx: InvestContext = Depends(require_investsense)):
    """🧪 Shock σε ανάδοχο → επηρεασμένοι φορείς + € at risk.

    ΚΗΜΔΗΣ GRAPH-FIRST (πλήρες μητρώο!) — το awards-based μόνο ως
    fallback αν η οντότητα δεν υπάρχει στον γράφο.
    """
    import re as _re

    from backend.core.investsense.propagation import (
        propagate_shock,
        propagate_shock_graph,
    )
    from backend.db.mongo import get_db

    db = get_db()
    nm = str(entity or "").strip()
    if len(nm) >= 4:
        co = await db["market_companies"].find_one(
            {"name": {"$regex": _re.escape(nm[:50]), "$options": "i"}},
            {"vat": 1}).sort("decayed_eur", -1)
        if co:
            out = await propagate_shock_graph(db, str(co.get("vat")))
            if out:
                return out
    out = await propagate_shock(db, nm)
    if out is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "Ο ανάδοχος (ή δεν έχει συμβάσεις!)")
    return out


@router.get("/companies/{key}/entity")
async def company_entity_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 ENTITY 360 — ενα object: risk+factors+propagation+financials!"""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.entity import build_entity_cached
    from backend.db.mongo import get_db

    db = get_db()
    if await get_company(db, key) is None:
        raise _not_found("Η εταιρεία")
    out = await build_entity_cached(db, key)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.get("/portfolio/pursuits")
async def portfolio_api(ctx: InvestContext = Depends(require_investsense)):
    """Risk-adjusted pursuits + presales allocation."""
    from backend.core.investsense.portfolio import portfolio_view
    from backend.db.mongo import get_db

    return await portfolio_view(get_db(), ctx.user.id)


@router.get("/case")
async def case_api(concept: str,
                   _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c1 CASE — η ενιαια εικονα (concept -> projects -> φορεις -> σταδια!)."""
    from backend.core.investsense.case import build_case
    from backend.db.mongo import get_db

    return await build_case(get_db(), concept=concept)


@router.get("/decisions")
async def decisions_list(status: str = "", limit: int = 50,
                         ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Decision Objects — καθε αποφαση με AI+human+outcome!"""
    from backend.core.investsense.decisions import list_decisions
    from backend.db.mongo import get_db

    items = await list_decisions(get_db(), ctx.org_id, status=status,
                                 limit=limit)
    return {"count": len(items), "decisions": items}


@router.get("/decisions/analytics")
async def decisions_analytics(ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Decision Analytics — agreement rate, outcomes, ROI!"""
    from backend.core.investsense.decisions import decision_analytics
    from backend.db.mongo import get_db

    return await decision_analytics(get_db(), ctx.org_id)


@router.post("/decisions/{code}/decide")
async def decisions_decide(code: str, payload: dict,
                           ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Human decision σε Decision Object!"""
    from backend.core.investsense.decisions import decide
    from backend.db.mongo import get_db

    ok = await decide(get_db(), ctx.org_id, code,
                      decision=str(payload.get("decision") or ""),
                      reason=str(payload.get("reason") or ""),
                      actor_id=ctx.user.id, user_id=ctx.user.id)
    if not ok:
        raise _not_found("Η απόφαση")
    return {"ok": True, "code": code}


@router.post("/decisions/{code}/outcome")
async def decisions_outcome(code: str, payload: dict,
                            ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Τελικο outcome (won/lost!) → Decision Analytics!"""
    from backend.core.investsense.decisions import resolve_outcome
    from backend.db.mongo import get_db

    val = payload.get("value_eur")
    ok = await resolve_outcome(
        get_db(), ctx.org_id, code,
        status=str(payload.get("status") or ""),
        value_eur=(float(val) if val is not None else None),
        notes=str(payload.get("notes") or ""),
        user_id=ctx.user.id)
    if not ok:
        raise _not_found("Η απόφαση")
    return {"ok": True, "code": code}


@router.get("/ontology/objects")
async def ontology_objects(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Ontology Starter — τα canonical Objects (registry!)."""
    from backend.core.investsense.registry import (ensure_registry,
                                                   registry_catalog)
    from backend.db.mongo import get_db

    db = get_db()
    await ensure_registry(db)
    return {"count": len(registry_catalog()), "objects": registry_catalog()}


@router.get("/ontology/objects/{type_name}/{object_id}")
async def ontology_object(type_name: str, object_id: str,
                          as_of: str = "",
                          _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Object + οι σχεσεις του (Company:key → Awards!)."""
    from backend.core.investsense.registry import (object_links,
                                                   resolve_object)
    from backend.db.mongo import get_db

    db = get_db()
    obj = await resolve_object(db, type_name, object_id,
                               org_id=_ctx.org_id)
    if obj is None:
        raise _not_found("Το object (ή η σχέση του!)")
    links = await object_links(db, type_name, object_id)
    obj["relations"] = (links or {}).get("relations") or []
    return obj


@router.get("/ontology/temporal")
async def ontology_temporal(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Temporal descriptors — valid/observed fields ανα Object!"""
    from backend.core.investsense.registry import OBJECT_TYPES
    from backend.core.investsense.temporal import temporal_descriptor

    return {"objects": [temporal_descriptor(o["type"])
                        for o in OBJECT_TYPES]}


@router.get("/ontology/timeline/{type_name}/{object_id}")
async def ontology_timeline(type_name: str, object_id: str,
                            _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Timeline object (valid/observed/revision!)."""
    from backend.core.investsense.temporal import timeline
    from backend.db.mongo import get_db

    out = await timeline(get_db(), type_name, object_id)
    if out is None:
        raise _not_found("Το object")
    return out


@router.get("/lineage")
async def lineage(kind: str, ref: str,
                  ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 WHY DO WE BELIEVE THIS — πληρης αλυσιδα (decision/company!)."""
    from backend.core.investsense.lineage import (company_lineage,
                                                  decision_lineage)
    from backend.db.mongo import get_db

    db = get_db()
    if kind == "decision":
        out = await decision_lineage(db, ctx.org_id, ref, ctx.user.id)
    elif kind == "company":
        out = await company_lineage(db, ref)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="kind: decision | company")
    if out is None:
        raise _not_found("Το στοιχείο")
    return out


@router.get("/functions")
async def functions_catalog(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Ontology Functions — το catalog (engines ως functions!)."""
    from backend.core.investsense.runtime import function_catalog

    return {"count": len(function_catalog()), "functions": function_catalog()}


@router.post("/functions/{name}/run")
async def functions_run(name: str, payload: dict,
                        ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Εκτελεση function (ενιαια εισοδος — UI/API/Καλχας/automation!)."""
    from backend.core.investsense.runtime import run_function
    from backend.db.mongo import get_db

    params = dict(payload or {})
    params["user_id"] = ctx.user.id
    return await run_function(get_db(), ctx.org_id, name, params)


@router.get("/actions")
async def actions_catalog(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Ontology Actions — first-class ενεργειες + preconditions!"""
    from backend.core.investsense.runtime import action_catalog

    return {"count": len(action_catalog()), "actions": action_catalog()}


@router.post("/actions/{name}")
async def actions_execute(name: str, payload: dict,
                          ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Εκτελεση action (preconditions -> effects -> AUDIT!)."""
    from backend.core.investsense.runtime import execute_action
    from backend.db.mongo import get_db

    return await execute_action(get_db(), ctx.org_id, ctx.user.id, name,
                                payload or {})


@router.get("/actions/runs")
async def actions_runs(limit: int = 30,
                       ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Action audit trail — ποιος/τι/ποτε (λογιστικο ιχνος!)."""
    from datetime import datetime

    from backend.db.mongo import get_db

    out = []
    async for r in get_db()["action_runs"].find({"org_id": ctx.org_id}) \
            .sort("at", -1).limit(max(1, min(int(limit or 30), 200))):
        for k in ("_id", "org_id", "actor"):
            if r.get(k) is not None:
                r[k] = str(r[k])
        if isinstance(r.get("at"), datetime):
            r["at"] = r["at"].isoformat()
        out.append(r)
    return {"count": len(out), "runs": out}


@router.get("/ontology")
async def ontology_list(q: str = "", sector: str = "",
                        _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 B2G Ontology — αναζήτηση concepts (ορολογια δημοσιου!)."""
    from backend.core.investsense.ontology import (SECTORS,
                                                   search_concepts)
    from backend.db.mongo import get_db

    items = await search_concepts(get_db(), q=q, sector=sector)
    return {"count": len(items), "sectors": SECTORS, "concepts": items}


@router.get("/ontology/resolve")
async def ontology_resolve(text: str,
                           _ctx: InvestContext = Depends(require_investsense)):
    """\U0001f9e0 Κειμενο -> εννοιες B2G («Managed SIEM» -> SOC!)."""
    from backend.core.investsense.ontology import resolve_text
    from backend.db.mongo import get_db

    items = await resolve_text(get_db(), text)
    return {"count": len(items), "concepts": items}


@router.get("/spikes")
async def signals_spikes(_ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c8 Signals: deterministic spikes + \U0001f916 semantic ΘΕΜΑΤΑ ανα κατηγορια."""
    from backend.core.investsense.spikes import (detect_spikes,
                                                 spikes_themes_llm)
    from backend.db.mongo import get_db

    out = await detect_spikes(get_db())
    themes = await spikes_themes_llm(out)  # \U0001f916 1 call · cached · fail-safe
    out["themes"] = themes or []
    out["themes_method"] = "llm" if themes else "deterministic_only"
    return out


@router.get("/companies/{key}/risk-probability")
async def company_risk_probability_api(
        key: str, ctx: InvestContext = Depends(require_investsense)):
    """\U0001f3b2 Bayesian projection — P(δυσχέρεια 12μ) + drivers + Brier store."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.risk_bayes import company_risk_probability
    from backend.db.mongo import get_db

    db = get_db()
    doc = await get_company(db, key)
    if doc is None:
        raise _not_found("Η εταιρεία")
    out = await company_risk_probability(db, key)
    if out is None:
        raise _not_found("Η εταιρεία")
    return out


@router.get("/risk/predictions")
async def risk_predictions_api(_admin=Depends(require_investsense)):
    """\U0001f3b2 Brier accountability — προβλέψεις + calibration stats."""
    from backend.core.investsense.risk_bayes import predictions_stats
    from backend.db.mongo import get_db

    return await predictions_stats(get_db())


@router.post("/covenants", status_code=status.HTTP_201_CREATED)
async def covenant_add(payload: CovenantRequest,
                       ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4ca Καταχώρηση covenant (lender/τύπος/όριο)."""
    from backend.core.investsense.covenants import (COVENANT_TYPES,
                                                    add_covenant)
    from backend.db.mongo import get_db

    if payload.type not in COVENANT_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Μη έγκυρος τύπος covenant.")
    return await add_covenant(get_db(), ctx.org_id,
                              payload=payload.model_dump())


@router.delete("/covenants/{cid}")
async def covenant_delete(cid: str,
                          ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.covenants import COVENANTS_COLLECTION
    from backend.db.mongo import get_db

    oid = _trade_oid(cid)
    if oid is None:
        raise _not_found("Το covenant")
    res = await get_db()[COVENANTS_COLLECTION].delete_one(
        {"_id": oid, "org_id": ctx.org_id})
    if not res.deleted_count:
        raise _not_found("Το covenant")
    return {"ok": True}


def _trade_oid(s: str):
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        return ObjectId(s)
    except (InvalidId, TypeError):
        return None


@router.post("/trade/upload", status_code=status.HTTP_201_CREATED)
async def trade_upload(file: UploadFile = File(...), label: str = "",
                       client_id: str = "", kind: str = "receivables",
                       ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4b3 Aged receivables (CSV/XLSX) → resolution + enrichment + analytics."""
    from backend.core.investsense.trade import (enrich_buyers,
                                                parse_aged_receivables,
                                                portfolio_analytics,
                                                resolve_buyer)
    from backend.db.mongo import get_db
    from backend.models.base import utcnow

    data = await file.read()
    if len(data) > 5_000_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Αρχείο πολύ μεγάλο (max 5MB).")
    try:
        rows = parse_aged_receivables(data, file.filename or "")
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            str(exc)) from None
    db = get_db()
    # LLM resolution μόνο για τους top-10 (bounded cost!)
    order = sorted(range(len(rows)),
                   key=lambda i: -(float(rows[i].get("balance_eur") or 0)))
    llm_ids = set(order[:10])
    for i, b in enumerate(rows):
        r = await resolve_buyer(db, b["name"], b.get("afm"),
                                use_llm=(i in llm_ids))
        b.update(r)
    enrich = await enrich_buyers(db, rows)
    analytics = portfolio_analytics(rows)
    doc = {
        "org_id": ctx.org_id,
        "label": (label or file.filename or "Χαρτοφυλάκιο")[:200],
        "kind": (kind or "receivables").strip().lower()[:30],
        "client_id": _trade_oid(client_id) if client_id else None,
        "buyers": rows,
        "analytics": analytics,
        "enrichment": enrich,
        "source_filename": file.filename,
        "created_at": utcnow(),
    }
    res = await db["invest_trade_portfolios"].insert_one(doc)
    out = _serialize(doc)
    out["id"] = str(res.inserted_id)
    return out


@router.get("/trade/portfolios")
async def trade_list(ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4b3 Λίστα χαρτοφυλακίων απαιτήσεων (χωρίς buyers)."""
    from backend.db.mongo import get_db

    db = get_db()
    docs = [d async for d in db["invest_trade_portfolios"].find(
        {"org_id": ctx.org_id}, {"buyers": 0}).sort("created_at", -1).limit(50)]
    return {"portfolios": [_serialize(d) for d in docs]}


@router.get("/trade/portfolios/{pid}")
async def trade_get(pid: str,
                    ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4b3 Πλήρες χαρτοφυλάκιο με enrichment + analytics."""
    from backend.db.mongo import get_db

    oid = _trade_oid(pid)
    if oid is None:
        raise _not_found("Το χαρτοφυλάκιο")
    doc = await get_db()["invest_trade_portfolios"].find_one(
        {"_id": oid, "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το χαρτοφυλάκιο")
    from backend.core.investsense.trade_limits import (
        enrich_buyers,
        list_limits,
    )

    limits = await list_limits(get_db(), ctx.org_id, pid)
    enrich_buyers(doc.get("buyers") or [], limits)
    return _serialize(doc)


class TradeLimitRequest(BaseModel):
    buyer_key: str = Field(min_length=1, max_length=160)
    buyer_name: str = Field(default="", max_length=180)
    limit_eur: float = Field(gt=0)
    warning_pct: float = Field(default=80, ge=1, le=100)


@router.post("/trade/portfolios/{pid}/limits")
async def trade_set_limit(
        pid: str, payload: TradeLimitRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """Set/replace a buyer-level trade-credit limit."""
    from backend.core.investsense.trade_limits import set_limit
    from backend.db.mongo import get_db

    try:
        return await set_limit(
            get_db(), ctx.org_id, pid, key=payload.buyer_key,
            buyer_name=payload.buyer_name, limit_eur=payload.limit_eur,
            warning_pct=payload.warning_pct)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None


@router.post("/trade/portfolios/{pid}/export")
async def trade_export(pid: str,
                       ctx: InvestContext = Depends(require_investsense)):
    """\u2b07\ufe0f Word report χαρτοφυλακίου (deterministic markdown → docx)."""
    from datetime import datetime, timezone

    from fastapi.responses import Response

    from backend.core.investsense.export import brief_to_docx
    from backend.core.investsense.trade import portfolio_to_markdown
    from backend.db.mongo import get_db

    oid = _trade_oid(pid)
    if oid is None:
        raise _not_found("Το χαρτοφυλάκιο")
    doc = await get_db()["invest_trade_portfolios"].find_one(
        {"_id": oid, "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το χαρτοφυλάκιο")
    md = portfolio_to_markdown(doc)
    data = brief_to_docx(
        f"Trade Credit Report — {doc.get('label') or ''}"[:180], md,
        subtitle="InvestSense — Trade Credit / Receivables")
    fname = ("InvestSense_Trade_" +
             datetime.now(timezone.utc).strftime("%Y%m%d") + ".docx")
    return Response(
        content=data,
        media_type=("application/vnd.openxmlformats-officedocument."
                    "wordprocessingml.document"),
        headers={"Content-Disposition": f'attachment; filename="{fname}"'})


class RoomCreateRequest(BaseModel):
    from_surety_key: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=300)
    company_name: str | None = Field(default=None, max_length=200)
    type: str = Field(default="surety", max_length=30)


class RoomPatchRequest(BaseModel):
    status: str | None = Field(default=None, max_length=30)
    markets: list[str] | None = None
    need: dict | None = None
    exposure: dict | None = None
    renewal_date: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=1000)
    binding_approval: bool = False


class AppetiteRequest(BaseModel):
    status: Literal["unknown", "interested", "refer", "declined"]
    capacity_eur: float | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=1000)


class QuoteRequest(BaseModel):
    market_id: str = Field(min_length=1, max_length=40)
    limit_eur: float | None = None
    premium_eur: float | None = None
    rate_pct: float | None = None
    conditions: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=1000)


@router.post("/placement/rooms", status_code=status.HTTP_201_CREATED)
async def placement_create(payload: RoomCreateRequest,
                           ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c1 Νέο Deal Room — από surety opportunity ή χειροκίνητα."""
    from backend.core.investsense.placement import (ROOM_COLLECTION,
                                                    create_room_from_surety)
    from backend.db.mongo import get_db
    from backend.models.base import utcnow

    db = get_db()
    if payload.from_surety_key:
        room = await create_room_from_surety(db, ctx.org_id,
                                             payload.from_surety_key)
        if room is None:
            raise _not_found("Η surety ευκαιρία")
        return _serialize(room)
    doc = {
        "org_id": ctx.org_id, "type": payload.type,
        "title": (payload.title or "Deal Room")[:300],
        "status": "draft", "client_id": None, "company_key": None,
        "company_name": payload.company_name, "company_afm": None,
        "surety_key": None,
        "need": {"summary": None, "guarantee_eur": None},
        "exposure": {"total_eur": None, "notes": None},
        "risk_summary": {"risk_direction": None, "flags": []},
        "markets": [], "quotes": [],
        "activities": [{"ts": utcnow().isoformat(), "kind": "system",
                        "text": "Χειροκίνητη δημιουργία"}],
        "renewal_date": None, "evidence": [],
        "created_at": utcnow(), "updated_at": utcnow(),
    }
    res = await db[ROOM_COLLECTION].insert_one(doc)
    out = _serialize(doc)
    out["id"] = str(res.inserted_id)
    return out


@router.get("/placement/rooms")
async def placement_list(ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c1 Deal Rooms + registry αγορών."""
    from backend.core.investsense.placement import MARKETS, ROOM_COLLECTION
    from backend.db.mongo import get_db

    db = get_db()
    docs = [d async for d in db[ROOM_COLLECTION].find(
        {"org_id": ctx.org_id}).sort("updated_at", -1).limit(50)]
    return {"rooms": [_serialize(d) for d in docs], "markets": MARKETS}


@router.get("/placement/rooms/{rid}")
async def placement_get(rid: str,
                        ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c1 Πλήρες Deal Room + submission draft (deterministic §43)."""
    from backend.core.investsense.placement import (ROOM_COLLECTION,
                                                    submission_markdown)
    from backend.db.mongo import get_db

    oid = _trade_oid(rid)
    if oid is None:
        raise _not_found("Το Deal Room")
    doc = await get_db()[ROOM_COLLECTION].find_one(
        {"_id": oid, "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το Deal Room")
    out = _serialize(doc)
    out["submission_md"] = submission_markdown(doc)
    from backend.core.investsense.placement import (
        market_appetite_summary,
        renewal_readiness,
    )

    out["renewal"] = renewal_readiness(doc)
    out["appetite"] = market_appetite_summary(doc)
    return out


@router.post("/placement/rooms/from-portfolio", status_code=201)
async def placement_from_portfolio(
        portfolio_id: str = "", buyer_index: int = 0,
        ctx: InvestContext = Depends(require_investsense)):
    """\U0001f3af Target Risk Transfer (§37-40) — από έκθεση → Deal Room."""
    from backend.core.investsense.placement import \
        create_room_from_portfolio
    from backend.db.mongo import get_db

    room = await create_room_from_portfolio(
        get_db(), ctx.org_id, portfolio_id=portfolio_id,
        buyer_index=int(buyer_index))
    if room is None:
        raise _not_found("Το χαρτοφυλάκιο/η έκθεση")
    return room


@router.patch("/placement/rooms/{rid}")
async def placement_patch(rid: str, payload: RoomPatchRequest,
                          ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4c1 Status/πεδία/αγορές/σημειώσεις του Deal Room."""
    from backend.core.investsense.placement import (ROOM_COLLECTION,
                                                    STATUS_LABELS,
                                                    validate_status)
    from backend.db.mongo import get_db
    from backend.models.base import utcnow

    oid = _trade_oid(rid)
    if oid is None:
        raise _not_found("Το Deal Room")
    db = get_db()
    doc = await db[ROOM_COLLECTION].find_one({"_id": oid,
                                              "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το Deal Room")
    upd: dict = {"updated_at": utcnow()}
    acts: list[dict] = []
    fields = payload.model_dump(exclude_unset=True)
    if fields.get("status"):
        if not validate_status(str(fields["status"])):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "Μη έγκυρο status.")
        if fields["status"] == "bound" and not payload.binding_approval:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Το binding απαιτεί ρητή ανθρώπινη έγκριση "
                "(binding_approval=true).")
        upd["status"] = fields["status"]
        if fields["status"] == "bound":
            upd["binding_approval"] = {
                "by": ctx.user.id,
                "at": utcnow().isoformat(),
                "source": "human",
            }
        acts.append({"ts": utcnow().isoformat(), "kind": "status",
                     "text": "Status → "
                             + STATUS_LABELS.get(fields["status"], "")})
    if "markets" in fields and payload.markets is not None:
        upd["markets"] = [str(m)[:40] for m in payload.markets[:20]]
    if "need" in fields and isinstance(payload.need, dict):
        upd["need"] = payload.need
    if "exposure" in fields and isinstance(payload.exposure, dict):
        upd["exposure"] = payload.exposure
    if "renewal_date" in fields:
        upd["renewal_date"] = payload.renewal_date
    if payload.note:
        acts.append({"ts": utcnow().isoformat(), "kind": "note",
                     "text": payload.note[:1000]})
    update: dict = {"$set": upd}
    if acts:
        update["$push"] = {"activities": {"$each": acts}}
    await db[ROOM_COLLECTION].update_one({"_id": oid}, update)
    return {"ok": True}


@router.post("/placement/rooms/{rid}/markets/{market_id}/appetite")
async def placement_market_appetite(
        rid: str, market_id: str, payload: AppetiteRequest,
        ctx: InvestContext = Depends(require_investsense)):
    """Record human/advisor market appetite — never inferred from a quote."""
    from backend.core.investsense.placement import MARKETS, ROOM_COLLECTION
    from backend.db.mongo import get_db
    from backend.models.base import utcnow

    if not any(m.get("id") == market_id for m in MARKETS):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown market")
    oid = _trade_oid(rid)
    if oid is None:
        raise _not_found("Το Deal Room")
    db = get_db()
    doc = await db[ROOM_COLLECTION].find_one(
        {"_id": oid, "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το Deal Room")
    value = {
        "status": payload.status,
        "capacity_eur": payload.capacity_eur,
        "notes": payload.notes,
        "updated_at": utcnow().isoformat(),
    }
    await db[ROOM_COLLECTION].update_one(
        {"_id": oid, "org_id": ctx.org_id},
        {"$set": {f"market_appetite.{market_id}": value,
                  "updated_at": utcnow()},
         "$push": {"activities": {
             "ts": utcnow().isoformat(), "kind": "appetite",
             "text": f"Appetite {market_id}: {payload.status}"}}})
    return {"ok": True, "market_id": market_id, **value}


@router.post("/placement/rooms/{rid}/quotes", status_code=201)
async def placement_add_quote(rid: str, payload: QuoteRequest,
                              ctx: InvestContext = Depends(require_investsense)):
    """\U0001f4b0 Προσθήκη προσφοράς αγοράς (normalized §48)."""
    from backend.core.investsense.placement import MARKETS, ROOM_COLLECTION
    from backend.db.mongo import get_db
    from backend.models.base import utcnow

    oid = _trade_oid(rid)
    if oid is None:
        raise _not_found("Το Deal Room")
    db = get_db()
    doc = await db[ROOM_COLLECTION].find_one({"_id": oid,
                                              "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το Deal Room")
    market = next((m for m in MARKETS if m["id"] == payload.market_id), None)
    quote = {
        "market_id": payload.market_id,
        "market_name": (market or {}).get("name") or payload.market_id,
        "limit_eur": payload.limit_eur,
        "premium_eur": payload.premium_eur,
        "rate_pct": payload.rate_pct,
        "conditions": payload.conditions,
        "notes": payload.notes,
        "received_at": utcnow().isoformat(),
    }
    await db[ROOM_COLLECTION].update_one(
        {"_id": oid},
        {"$push": {"quotes": quote,
                   "activities": {"ts": utcnow().isoformat(),
                                  "kind": "quote",
                                  "text": "Προσφορά: "
                                          + quote["market_name"]}},
         "$set": {"updated_at": utcnow(),
                  "status": "quoted" if doc.get("status") not in
                  ("bound", "lost") else doc.get("status")}})
    return {"ok": True, "quote": quote}


@router.delete("/placement/rooms/{rid}/quotes/{index}")
async def placement_del_quote(rid: str, index: int,
                              ctx: InvestContext = Depends(require_investsense)):
    from backend.core.investsense.placement import ROOM_COLLECTION
    from backend.db.mongo import get_db
    from backend.models.base import utcnow

    oid = _trade_oid(rid)
    if oid is None:
        raise _not_found("Το Deal Room")
    db = get_db()
    doc = await db[ROOM_COLLECTION].find_one({"_id": oid,
                                              "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το Deal Room")
    quotes = list(doc.get("quotes") or [])
    if index < 0 or index >= len(quotes):
        raise _not_found("Η προσφορά")
    quotes.pop(index)
    await db[ROOM_COLLECTION].update_one(
        {"_id": oid}, {"$set": {"quotes": quotes, "updated_at": utcnow()}})
    return {"ok": True}


@router.post("/placement/rooms/{rid}/export")
async def placement_export(rid: str,
                           ctx: InvestContext = Depends(require_investsense)):
    """\u2b07\ufe0f Submission draft σε Word (§43)."""
    from datetime import datetime, timezone

    from fastapi.responses import Response

    from backend.core.investsense.export import brief_to_docx
    from backend.core.investsense.placement import (ROOM_COLLECTION,
                                                    submission_markdown)
    from backend.db.mongo import get_db

    oid = _trade_oid(rid)
    if oid is None:
        raise _not_found("Το Deal Room")
    doc = await get_db()[ROOM_COLLECTION].find_one(
        {"_id": oid, "org_id": ctx.org_id})
    if doc is None:
        raise _not_found("Το Deal Room")
    md = submission_markdown(doc)
    data = brief_to_docx(
        f"Market Submission — {doc.get('title') or ''}"[:180], md,
        subtitle="InvestSense — Deal Room / Placement (draft)")
    fname = ("InvestSense_Submission_" +
             datetime.now(timezone.utc).strftime("%Y%m%d") + ".docx")
    return Response(
        content=data,
        media_type=("application/vnd.openxmlformats-officedocument."
                    "wordprocessingml.document"),
        headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/watchtower")
async def watchtower_list(days: int = 7, limit: int = 50,
                          ctx: InvestContext = Depends(require_investsense)):
    """\U0001f30d Watchtower — εξωτερικά γεγονότα + εκθέσεις (Perception §62)."""
    from backend.core.investsense.perception import list_events
    from backend.db.mongo import get_db

    return await list_events(get_db(), days=days, limit=limit)


@router.post("/watchtower/refresh")
async def watchtower_refresh(ctx: InvestContext = Depends(require_investsense)):
    """\U0001f30d Fetch USGS/EONET/GDACS/FIRMS + exposure matching (manual)."""
    from backend.core.investsense.perception import refresh
    from backend.db.mongo import get_db

    return await refresh(get_db())


class BriefExportPayload(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=1, max_length=20000)
    subtitle: str | None = Field(default=None, max_length=300)


@router.post("/export/brief")
async def export_brief(payload: BriefExportPayload,
                       ctx: InvestContext = Depends(require_investsense)):
    """⬇️ Export AI brief σε Word (.docx) — branded, με disclaimer."""
    from datetime import datetime, timezone

    from fastapi.responses import Response

    from backend.core.investsense.export import brief_to_docx

    data = brief_to_docx(payload.title, payload.markdown,
                         subtitle=payload.subtitle)
    fname = ("InvestSense_Brief_"
             + datetime.now(timezone.utc).strftime("%Y%m%d") + ".docx")
    return Response(
        content=data,
        media_type=("application/vnd.openxmlformats-officedocument."
                    "wordprocessingml.document"),
        headers={"Content-Disposition": f'attachment; filename="{fname}"'})
