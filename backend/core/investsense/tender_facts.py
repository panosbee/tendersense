"""Compact, source-backed tender intelligence for drawers and match detail."""

from __future__ import annotations

from typing import Any

from bson import ObjectId


def _iso(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _fin_compact(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doc:
        return None
    statements = doc.get("statements") or {}
    income = statements.get("income") or {}
    source = str(doc.get("source") or "")
    return {
        "year": doc.get("year") or statements.get("year"),
        "revenue": income.get("revenue"),
        "net_income": income.get("net_income"),
        "equity": (statements.get("balance") or {}).get("equity"),
        "source": source,
        "source_label": (
            "FinancialFilings.eu" if source == "financialreports"
            else ("ΓΕΜΗ" if source else "")),
        "as_of": _iso(doc.get("as_of")),
    }


async def build_tender_context(
    db: Any, tender_id: str | ObjectId,
) -> dict[str, Any] | None:
    try:
        oid = tender_id if isinstance(tender_id, ObjectId) else ObjectId(
            str(tender_id))
    except Exception:  # noqa: BLE001
        return None
    tender = await db["tenders"].find_one(
        {"_id": oid},
        {"title": 1, "authority_name": 1, "estimated_value_eur": 1,
         "deadline": 1, "published_at": 1, "cpv_codes": 1,
         "procedure_type": 1, "procedure": 1, "source": 1,
         "source_id": 1, "url": 1},
    )
    if not tender:
        return None
    source = str(tender.get("source") or "")
    source_id = str(tender.get("source_id") or "")
    from backend.core.company_bi.participation_facts import participant_facts

    pfacts = await participant_facts(
        db, source=source, source_id=source_id, tender_id=(source_id or str(oid)))
    participants_n = int(pfacts.get("count") or 0)
    award_or = [{"tender_id": str(oid)}]
    if source_id:
        award_or.append({"tender_source_id": source_id})
    award_query = {"$or": award_or}
    awards_count = await db["tender_awards"].count_documents(award_query)
    total_rows = await db["tender_awards"].aggregate([
        {"$match": award_query},
        {"$group": {"_id": None, "total": {"$sum": "$award_amount_eur"}}},
    ]).to_list(1)
    total = float((total_rows[0].get("total") if total_rows else 0) or 0)
    totals = await db["tender_awards"].aggregate([
        {"$match": award_query},
        {"$match": {"award_afm": {"$nin": [None, ""]}}},
        {"$group": {
            "_id": "$award_afm",
            "name": {"$first": "$award_contractor"},
            "awarded_eur": {"$sum": "$award_amount_eur"},
            "awards": {"$sum": 1},
            "adas": {"$push": "$award_ada"},
        }},
        {"$sort": {"awarded_eur": -1}},
        {"$limit": 20},
    ]).to_list(20)
    awards = await db["tender_awards"].find(
        award_query,
        {"award_ada": 1, "award_contractor": 1, "award_afm": 1,
         "award_amount_eur": 1, "award_date": 1, "link": 1},
    ).limit(8).to_list(8)
    by_vat: dict[str, dict[str, Any]] = {}
    for row in totals:
        vat = str(row.get("_id") or "").strip()
        if not vat:
            continue
        by_vat[vat] = {
            "vat": vat,
            "name": str(row.get("name") or ""),
            "awarded_eur": float(row.get("awarded_eur") or 0),
            "awards": int(row.get("awards") or 0),
            "adas": [str(a) for a in (row.get("adas") or []) if a],
        }
    companies = []
    for vat, row in sorted(
            by_vat.items(), key=lambda x: -x[1]["awarded_eur"])[:6]:
        company = await db["market_companies"].find_one(
            {"vat": vat}, {"name": 1, "gemi": 1, "n_contracts": 1,
                           "total_eur": 1})
        gemi = (company or {}).get("gemi") or {}
        persons = [p for p in (gemi.get("persons") or [])
                   if isinstance(p, dict)]
        fin = await db["invest_financials"].find_one(
            {"afm": vat}, sort=[("extracted_at", -1)])
        companies.append({
            **row,
            "name": (company or {}).get("name") or row["name"],
            "n_contracts": (company or {}).get("n_contracts"),
            "total_eur": (company or {}).get("total_eur"),
            "board": [p for p in persons if p.get("pct") is None][:8],
            "persons": persons[:12],
            "gemi": {
                "found": gemi.get("found"),
                "status": gemi.get("status"),
                "legal_type": gemi.get("legal_type"),
                "city": gemi.get("city"),
                "incorporation_date": gemi.get("incorporation_date"),
            } if gemi else None,
            "financials": _fin_compact(fin),
        })
    quality = []
    if not tender.get("authority_name"):
        quality.append("missing_authority")
    if tender.get("estimated_value_eur") in (None, 0):
        quality.append("missing_value")
    if not tender.get("deadline"):
        quality.append("missing_deadline")
    if not tender.get("cpv_codes"):
        quality.append("missing_cpv")
    if not (tender.get("procedure_type") or tender.get("procedure")):
        quality.append("missing_procedure")
    if not participants_n:
        quality.append("no_participants")
    if not awards:
        quality.append("no_awards")
    top_share = None
    if total > 0 and by_vat:
        top_share = round(
            100 * max(row["awarded_eur"] for row in by_vat.values()) / total,
            1)
    return {
        "tender_id": str(oid),
        "title": tender.get("title"),
        "authority": tender.get("authority_name"),
        "value_eur": tender.get("estimated_value_eur"),
        "deadline": _iso(tender.get("deadline")),
        "published_at": _iso(tender.get("published_at")),
        "cpv_codes": tender.get("cpv_codes") or [],
        "procedure": tender.get("procedure_type") or tender.get("procedure"),
        "source": source,
        "source_id": source_id,
        "url": tender.get("url"),
        "participants_count": participants_n,
        "participants_summary": pfacts,
        "awards_count": awards_count,
        "awards_total_eur": total,
        "top_award_share_pct": top_share,
        "awards": [{
            "ada": a.get("award_ada"),
            "contractor": a.get("award_contractor"),
            "afm": a.get("award_afm"),
            "amount_eur": a.get("award_amount_eur"),
            "date": _iso(a.get("award_date")),
            "url": a.get("link"),
        } for a in awards[:8]],
        "awarded_companies": companies,
        "quality_flags": quality,
    }


__all__ = ["build_tender_context"]
