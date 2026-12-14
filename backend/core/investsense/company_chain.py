"""Company-centered graph chain (step 3).

The company is the subject: its people/owners, awards, contracts, payments and
tenders. Read-only; exact VAT/ADA/ADAM links only. Materialized ``chain_edges``
remain the long-term store; this resolver provides the same view from the
source until company-chain coverage is backfilled.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from loguru import logger

from backend.core.market_graph.companies import normalize_vat
from backend.core.investsense.ownership import load_ownership


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value not in (None, "") else None


def _key(prefix: str, value: Any) -> str:
    raw = str(value or "").strip()
    if len(raw) > 80:
        raw = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:20]
    return f"{prefix}:{raw}"


def _compact(value: Any, n: int = 400) -> str:
    return str(value or "").strip().replace("\n", " ")[:n]


async def build_company_chain(
    db: Any, vat: str, *, limit_contracts: int = 15,
) -> dict[str, Any]:
    vat = normalize_vat(vat)
    if not vat or len(vat) != 9 or not vat.isdigit():
        raise LookupError("invalid VAT")

    company = await db["market_companies"].find_one(
        {"vat": vat}, {"_id": 0, "vat": 1, "name": 1, "aliases": 1,
                       "n_contracts": 1, "total_eur": 1, "decayed_eur": 1,
                       "pagerank": 1, "cpv2": 1, "cpv2_name": 1})
    profile = await db["company_profiles"].find_one(
        {"afm": vat}, {"_id": 0, "name_el": 1, "legal_type": 1, "status": 1,
                       "city": 1, "url": 1, "ar_gemi": 1})
    if not company and not profile:
        # Exact Diavgeia fallback is still a valid company clue.
        award = await db["tender_awards"].find_one({"award_afm": vat})
        if not award:
            raise LookupError("company not found")
        company = {"vat": vat,
                   "name": award.get("award_contractor") or f"Company {vat}"}

    name = (company or {}).get("name") or (profile or {}).get("name_el") or vat
    cid = _key("company", vat)
    nodes: dict[str, dict[str, Any]] = {
        cid: {"id": cid, "type": "company", "label": _compact(name, 240),
              "vat": vat, "n_contracts": (company or {}).get("n_contracts"),
              "total_eur": (company or {}).get("total_eur"),
              "decayed_eur": (company or {}).get("decayed_eur")}
    }
    edges: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = [{
        "type": "company", "label": name, "relation": "",
        "status": "present",
        "meta": {"vat": vat,
                 "contracts": (company or {}).get("n_contracts"),
                 "total_eur": (company or {}).get("total_eur")},
    }]
    missing: list[dict[str, str]] = []

    def node(nid: str, ntype: str, label: str, **meta: Any) -> None:
        if not nid or nid in nodes:
            return
        nodes[nid] = {"id": nid, "type": ntype, "label": _compact(label, 240),
                      **{k: v for k, v in meta.items() if v is not None}}

    def edge(src: str, dst: str, rel: str, *, source: str = "",
             confidence: float = 1.0, evidence: str = "") -> None:
        if not src or not dst or src == dst:
            return
        edges.append({"from": src, "to": dst, "relation": rel,
                      "source": source, "confidence": confidence,
                      "evidence": _compact(evidence, 400)})

    try:
        onodes, oedges = await load_ownership(db, vat, str(name))
        for n in onodes:
            if n.get("id"):
                nodes.setdefault(n["id"], n)
        for oe in oedges[:40]:
            s = (oe.get("src") or {}).get("id")
            d = (oe.get("dst") or {}).get("id")
            if not s or not d:
                continue
            edge(s, d, str(oe.get("relation") or ""),
                 source=str(oe.get("source") or "ownership"),
                 confidence=float(oe.get("confidence") or 0.8),
                 evidence=str(oe.get("evidence") or ""))
            steps.append({
                "type": "person" if s.startswith("person:") else "company",
                "label": str((oe.get("src") or {}).get("label") or s),
                "relation": str(oe.get("relation") or ""),
                "status": "present",
                "meta": {"pct": oe.get("pct"), "role": oe.get("role")},
                "url": None,
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CompanyChain] ownership {}: {}", vat, exc)

    awards: list[dict[str, Any]] = []
    try:
        awards = await db["tender_awards"].find(
            {"award_afm": vat},
            {"award_ada": 1, "award_amount_eur": 1, "award_date": 1,
             "tender_title": 1, "tender_authority": 1, "tender_id": 1,
             "tender_source_id": 1, "award_contractor": 1},
        ).sort("award_date", -1).limit(20).to_list(20)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CompanyChain] awards {}: {}", vat, exc)
    for a in awards:
        ada = str(a.get("award_ada") or "").strip()
        aid = _key("award", ada or a.get("_id"))
        node(aid, "award", ada or "Award", award_ada=ada or None,
             amount_eur=a.get("award_amount_eur"), date=_iso(a.get("award_date")),
             authority=a.get("tender_authority"))
        edge(aid, cid, "AWARDED_TO", source="tender_awards",
             evidence=ada)
        steps.append({"type": "award", "label": ada or "Award",
                      "relation": "AWARDED_TO", "status": "present",
                      "meta": {"amount_eur": a.get("award_amount_eur"),
                               "date": _iso(a.get("award_date")),
                               "authority": a.get("tender_authority")},
                      "url": None})
    if not awards:
        missing.append({"type": "award", "reason": "no exact award AFM link"})

    contracts: list[dict[str, Any]] = []
    try:
        contracts = await db["kimdis_contracts"].find(
            {"contractors.vat_number": vat},
            {"adam": 1, "title": 1, "total_cost_without_vat": 1,
             "contract_budget": 1, "contract_signed_date": 1,
             "organization_name": 1, "objects.cpvs": 1},
        ).sort("contract_signed_date", -1).limit(limit_contracts).to_list(
            limit_contracts)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CompanyChain] contracts {}: {}", vat, exc)
    adams = [str(c.get("adam") or "") for c in contracts if c.get("adam")]
    pay_by_adam: dict[str, dict[str, Any]] = {}
    if adams:
        try:
            async for p in db["kimdis_payments"].aggregate([
                {"$match": {"contract_adam": {"$in": adams},
                            "cancelled": {"$ne": True}}},
                {"$group": {"_id": "$contract_adam",
                            "count": {"$sum": 1},
                            "total": {"$sum": {"$ifNull": [
                                "$total_cost_without_vat", 0]}},
                            "last": {"$max": "$signed_date"}}},
            ]):
                pay_by_adam[str(p.get("_id"))] = p
        except Exception as exc:  # noqa: BLE001
            logger.warning("[CompanyChain] payments {}: {}", vat, exc)
    for c in contracts:
        adam = str(c.get("adam") or "").strip()
        kid = _key("contract", adam or c.get("_id"))
        node(kid, "contract", c.get("title") or adam or "Contract",
             adam=adam or None,
             value_eur=(c.get("total_cost_without_vat")
                        or c.get("contract_budget")),
             signed_at=_iso(c.get("contract_signed_date")),
             organization=c.get("organization_name"))
        edge(kid, cid, "SUPPLIED_BY", source="kimdis_contracts", evidence=adam)
        steps.append({"type": "contract", "label": c.get("title") or adam,
                      "relation": "SUPPLIED_BY", "status": "present",
                      "meta": {"adam": adam or None,
                               "value_eur": (c.get("total_cost_without_vat")
                                             or c.get("contract_budget")),
                               "signed_at": _iso(c.get("contract_signed_date"))},
                      "url": None})
        pay = pay_by_adam.get(adam)
        if pay and pay.get("count"):
            pid = _key("payments", adam)
            node(pid, "payments", f"{int(pay['count'])} payments",
                 count=int(pay["count"]),
                 total_eur=round(float(pay.get("total") or 0), 2),
                 last_at=_iso(pay.get("last")))
            edge(kid, pid, "PAID_BY", source="kimdis_payments")
            steps.append({"type": "payments",
                          "label": f"{int(pay['count'])} payments",
                          "relation": "PAID_BY", "status": "present",
                          "meta": {"count": int(pay["count"]),
                                   "total_eur": round(float(pay.get("total") or 0), 2),
                                   "last_at": _iso(pay.get("last"))},
                          "url": None})
    if not contracts:
        missing.append({"type": "contract", "reason": "no exact contractor VAT link"})

    tenders: list[dict[str, Any]] = []
    try:
        tenders = await db["tenders"].find(
            {"awarded_afm": vat},
            {"title": 1, "authority_name": 1, "deadline": 1,
             "estimated_value_eur": 1, "cpv_codes": 1, "updated_at": 1},
        ).sort("updated_at", -1).limit(10).to_list(10)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CompanyChain] tenders {}: {}", vat, exc)
    for t in tenders:
        tid = _key("tender", t.get("_id"))
        node(tid, "tender", t.get("title") or "Tender",
             value_eur=t.get("estimated_value_eur"),
             deadline=_iso(t.get("deadline")),
             authority=t.get("authority_name"))
        edge(tid, cid, "AWARDED_TO", source="tenders")
        steps.append({"type": "tender", "label": t.get("title") or "Tender",
                      "relation": "AWARDED_TO", "status": "present",
                      "meta": {"value_eur": t.get("estimated_value_eur"),
                               "deadline": _iso(t.get("deadline")),
                               "authority": t.get("authority_name")},
                      "url": None})
    if not tenders:
        missing.append({"type": "tender", "reason": "no tender awarded_afm link"})

    return {
        "available": True,
        "vat": vat,
        "company": {"name": name, "vat": vat,
                    "profile": profile or {},
                    "market": company or {}},
        "nodes": list(nodes.values()),
        "edges": edges,
        "steps": steps,
        "missing": missing,
        "summary": {"nodes": len(nodes), "edges": len(edges),
                    "steps": len(steps),
                    "awards": len(awards), "contracts": len(contracts),
                    "tenders": len(tenders),
                    "payments": len(pay_by_adam),
                    "ownership_edges": sum(
                        1 for s in steps if s.get("type") == "person")},
        "note": ("Company-centered chain: μόνο exact VAT/ADA/ADAM links. "
                 "Board roles δεν είναι ownership/UBO. Τα κενά δηλώνονται ως missing."),
    }
