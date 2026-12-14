"""Lineage — «Why do we believe this?» (Palantir DNA #3!).

Η πλήρης αλυσίδα κάθε συμπεράσματος:
  ANSWER → DECISION → MODEL → INPUTS → REPORTS → EVIDENCE → DOCUMENTS!

v1: (α) decision lineage (code → model → scores → reports → citations!),
(β) company lineage (πού στηρίζονται τα νούμερα: ΑΔΑ/ΓΕΜΗ/URL!).

ΜΟΝΟ ADDITIVE — νέο module + endpoint. Καμία αλλαγή σε υπάρχοντα!
"""
from __future__ import annotations

from datetime import datetime
from typing import Any


def _iso(v: Any) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else (
        str(v) if v is not None else None)


def summarize_chain(chain: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: σύνοψη αλυσίδας (testable!) — πόσα βήματα/sources!"""
    sources = [c for c in chain if c.get("step") in ("SOURCE", "EVIDENCE")]
    return {
        "steps": len(chain),
        "source_records": (sum(len(s.get("items") or []) for s in sources)
                           + sum(1 for c in chain
                                 if c.get("step") == "EVIDENCE")),
        "complete": bool(chain) and any(
            c.get("step") in ("SOURCE", "EVIDENCE") for c in chain),
        "has_documents": any(
            it.get("url") for s in sources for it in (s.get("items") or [])),
    }


async def decision_lineage(db: Any, org_id: Any, code: str,
                           user_id: Any = None)         -> dict[str, Any] | None:
    """Η αλυσίδα μιας απόφασης: DECISION → MODEL → INPUTS → REPORTS → EVIDENCE!"""
    from bson import ObjectId

    d = await db["decisions"].find_one({"org_id": org_id, "code": code})
    if d is None:
        return None
    chain: list[dict[str, Any]] = [{
        "step": "DECISION",
        "ref": code,
        "detail": {
            "type": d.get("type"),
            "subject": d.get("subject"),
            "human": {k: _iso(v) if k == "decided_at" else v
                      for k, v in (d.get("human") or {}).items()},
            "outcome": {k: _iso(v) if k == "resolved_at" else v
                        for k, v in (d.get("outcome") or {}).items()},
            "at": _iso(d.get("created_at")),
        },
    }, {
        "step": "MODEL",
        "ref": (d.get("ai") or {}).get("model_version"),
        "detail": {
            "recommended": (d.get("ai") or {}).get("recommended"),
            "confidence": (d.get("ai") or {}).get("confidence"),
            "score": (d.get("ai") or {}).get("score"),
            "summary": (d.get("ai") or {}).get("summary"),
        },
    }, {
        "step": "INPUTS",
        "detail": d.get("inputs") or {},
    }]

    # REPORTS + EVIDENCE (από τα source reports του tender!)
    tender_id = str((d.get("subject") or {}).get("id") or "")
    if ObjectId.is_valid(tender_id):
        reports = []
        async for r in db["agent_reports"].find(
                {"tender_id": ObjectId(tender_id),
                 "status": "completed",
                 "user_id": {"$in": [user_id, None]}}).limit(8):
            reports.append({
                "kind": r.get("kind"),
                "status": r.get("status"),
                "at": _iso(r.get("updated_at")),
            })
        if reports:
            chain.append({"step": "REPORTS", "items": reports})

    # SOURCE (τα citations/evidence από τα reports!)
    source_items: list[dict[str, Any]] = []
    if ObjectId.is_valid(tender_id):
        async for r in db["agent_reports"].find(
                {"tender_id": ObjectId(tender_id),
                 "status": "completed",
                 "user_id": {"$in": [user_id, None]}},
                {"payload": 1}).limit(8):
            p = r.get("payload") or {}
            for row in (p.get("rows") or [])[:5]:
                for cit in (row.get("citations") or [])[:2]:
                    if isinstance(cit, dict) and (cit.get("url")
                                                  or cit.get("ada")):
                        source_items.append({
                            "ref": cit.get("ada") or cit.get("title"),
                            "url": cit.get("url"),
                            "from": f"compliance:{row.get('requirement', '')[:60]}",
                        })
    # + το ίδιο το tender (ΑΔΑ/URL!)
    if ObjectId.is_valid(tender_id):
        t = await db["tenders"].find_one(
            {"_id": ObjectId(tender_id)},
            {"title": 1, "url": 1, "ada": 1, "source_url": 1})
        if t:
            source_items.append({
                "ref": t.get("ada") or str(t.get("title"))[:80],
                "url": t.get("source_url") or t.get("url"),
                "from": "tender",
            })
    chain.append({"step": "SOURCE", "items": source_items[:12]})

    return {
        "question": "Why do we believe this?",
        "chain": chain,
        "summary": summarize_chain(chain),
        "note": ("Η πλήρης διαδρομή: απόφαση → μοντέλο → inputs → reports → "
                 "πηγές. Κάθε βήμα ελέγξιμο!"),
    }


async def company_lineage(db: Any, key: str) -> dict[str, Any] | None:
    """Πού στηρίζονται τα νούμερα μιας εταιρείας (ΑΔΑ/ΓΕΜΗ/URL!)."""
    from backend.core.investsense.companies import get_company

    doc = await get_company(db, key)
    if doc is None:
        return None
    sources: list[dict[str, Any]] = []
    afm = str(doc.get("contractor_afm") or doc.get("afm") or "").strip()
    # Awards (ΔΙΑΥΓΕΙΑ — ΑΔΑ + document!)
    q = {"contractor_afm": afm} if len(afm) == 9 else {
        "contractor_name": {"$regex": str(doc.get("name") or "")[:40],
                            "$options": "i"}}
    async for a in db["awards"].find(
            q, {"ada": 1, "document_url": 1, "amount_eur": 1,
                "subject": 1}).limit(8):
        sources.append({
            "ref": a.get("ada") or str(a.get("subject"))[:60],
            "url": a.get("document_url"),
            "from": "ΔΙΑΥΓΕΙΑ award", "value": a.get("amount_eur"),
        })
    # Financials (ΓΕΜΗ!)
    if len(afm) == 9:
        fin = await db["invest_financials"].find_one({"afm": afm})
        if fin:
            sources.append({
                "ref": f"Ισολογισμός ΓΕΜΗ {fin.get('year')}",
                "url": None, "from": "ΓΕΜΗ",
                "value": ((fin.get("statements") or {}).get("income")
                          or {}).get("revenue"),
            })
    # Signals
    async for s in db["invest_signals"].find(
            {"contractors.key": key} if False else
            {"contractors": {"$elemMatch": {"key": key}}},
            {"title": 1, "source_url": 1, "source": 1}).limit(5):
        sources.append({
            "ref": str(s.get("title"))[:80],
            "url": s.get("source_url"),
            "from": f"signal:{s.get('source')}",
        })
    chain = [
        {"step": "OBJECT", "ref": f"Company:{key}",
         "detail": {"name": doc.get("name"), "afm": afm or None}},
        {"step": "SOURCE", "items": sources[:15]},
    ]
    return {
        "question": "Why do we believe this?",
        "chain": chain,
        "summary": summarize_chain(chain),
        "note": "Κάθε νούμερο της εταιρείας → η πηγή του (ΑΔΑ/ΓΕΜΗ/URL)!",
    }


async def tender_lineage(db: Any, tender_id: str) -> dict[str, Any] | None:
    """Το «Why» ενός διαγωνισμού: reports + τα citations τους (ΑΔΑ/URLs!)."""
    from bson import ObjectId

    if not ObjectId.is_valid(tender_id):
        return None
    t = await db["tenders"].find_one({"_id": ObjectId(tender_id)},
                                     {"title": 1, "ada": 1, "source_url": 1})
    if t is None:
        return None
    _page = f"/tenders/{tender_id}"
    chain: list[dict[str, Any]] = [{
        "step": "OBJECT",
        "ref": f"Tender:{tender_id}",
        "url": t.get("source_url") or _page,
        "detail": {"title": str(t.get("title") or "")[:150]},
    }]
    reports = []
    seen_kinds: set[str] = set()
    async for r in db["agent_reports"].find(
            {"tender_id": ObjectId(tender_id), "status": "completed"},
            {"kind": 1, "updated_at": 1, "payload": 1}).limit(20):
        kind = str(r.get("kind"))
        if kind in seen_kinds:  # dedup (τα reruns = 2 φορές!)
            continue
        seen_kinds.add(kind)
        reports.append({"ref": f"{kind} — {str(_iso(r.get('updated_at')))[:16]}",
                        "kind": kind, "url": _page})
        p = r.get("payload") or {}
        for row in (p.get("rows") or [])[:4]:
            page = row.get("tender_page")
            clause = str(row.get("tender_clause") or "")[:100]
            req = str(row.get("requirement") or "")[:80]
            if page or clause:
                chain.append({
                    "step": "EVIDENCE",
                    "ref": (f"σελ. {page}" if page else "") +
                           (f" — «{clause}»" if clause else ""),
                    "url": t.get("source_url") or _page,
                    "from": f"compliance: {req}",
                })
            for cit in (row.get("citations") or [])[:2]:
                if isinstance(cit, dict) and (cit.get("url") or cit.get("ada")):
                    chain.append({
                        "step": "EVIDENCE",
                        "ref": cit.get("ada") or str(cit.get("title"))[:60],
                        "url": cit.get("url"),
                        "from": f"compliance: {req}",
                    })
    if reports:
        chain.insert(1, {"step": "REPORTS", "items": reports})
    if t.get("source_url") or t.get("ada"):
        chain.append({"step": "SOURCE", "items": [{
            "ref": t.get("ada") or "tender record",
            "url": t.get("source_url"), "from": "tender"}]})
    return {
        "question": "Why do we believe this?",
        "chain": chain,
        "summary": summarize_chain(chain),
        "note": "Η διαδρομή του διαγωνισμού: reports → citations → πηγή!",
    }
