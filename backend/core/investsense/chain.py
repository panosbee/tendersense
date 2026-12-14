"""Tender-centered graph chain v1.

Read-only resolver: tender -> authority -> CPV -> award -> contract -> payments
-> company -> AI assessments. Only exact identifiers (ADA/ADAM/VAT) create
edges; missing links are reported as missing, never inferred silently.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.investsense.darkweb_linking import is_generic_entity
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


def _compact(value: Any, n: int = 500) -> str:
    return str(value or "").strip().replace("\n", " ")[:n]


async def build_tender_chain(
    db: Any, tender_id: str, *, include_assessments: bool = True,
    include_ownership: bool = True,
) -> dict[str, Any]:
    if not ObjectId.is_valid(str(tender_id or "")):
        raise LookupError("invalid tender id")
    tender = await db["tenders"].find_one(
        {"_id": ObjectId(str(tender_id))},
        {"title": 1, "source": 1, "source_id": 1, "authority_name": 1,
         "cpv_codes": 1, "estimated_value_eur": 1, "deadline": 1,
         "published_at": 1, "created_at": 1,
         "awarded_ada": 1, "awarded_afm": 1, "awarded_contractor": 1,
         "awarded_amount_eur": 1, "awarded_at": 1, "extra_metadata": 1,
         "dedup_keys": 1, "url": 1},
    )
    if not tender:
        raise LookupError("tender not found")

    tid = str(tender["_id"])
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []

    def node(nid: str, ntype: str, label: str, **meta: Any) -> None:
        if not nid or nid in nodes:
            return
        nodes[nid] = {"id": nid, "type": ntype, "label": _compact(label, 240),
                      **{k: v for k, v in meta.items() if v is not None}}

    def edge(src: str, dst: str, relation: str, *, confidence: float = 1.0,
             source: str = "", evidence: str = "",
             pct: float | None = None, role: str | None = None) -> None:
        if not src or not dst or src == dst:
            return
        edges.append({"from": src, "to": dst, "relation": relation,
                      "confidence": confidence, "source": source,
                      "pct": pct, "role": role,
                      "evidence": _compact(evidence, 400)})

    def step(ntype: str, label: str, relation: str = "", *,
             status: str = "present", meta: dict[str, Any] | None = None,
             url: str | None = None) -> None:
        steps.append({"type": ntype, "label": label, "relation": relation,
                      "status": status, "meta": meta or {}, "url": url})

    t_node = _key("tender", tid)
    node(t_node, "tender", tender.get("title") or "Tender",
         value_eur=tender.get("estimated_value_eur"),
         deadline=_iso(tender.get("deadline")),
         published_at=_iso(tender.get("published_at")),
         created_at=_iso(tender.get("created_at")),
         source=tender.get("source"),
         source_id=tender.get("source_id"), url=tender.get("url"))
    step("tender", tender.get("title") or "Tender", meta={
        "value_eur": tender.get("estimated_value_eur"),
        "deadline": _iso(tender.get("deadline")),
        "source_id": tender.get("source_id"),
    }, url=tender.get("url"))

    authority = str(tender.get("authority_name") or "").strip()
    if authority:
        a_node = _key("authority", authority)
        node(a_node, "authority", authority)
        edge(t_node, a_node, "PUBLISHED_BY", source="tenders")
        step("authority", authority, "PUBLISHED_BY")
    else:
        missing.append({"type": "authority", "reason": "authority_name missing"})

    cpvs = [str(c) for c in (tender.get("cpv_codes") or [])]
    for cpv in cpvs[:12]:
        c_node = _key("cpv", cpv)
        node(c_node, "cpv", cpv)
        edge(t_node, c_node, "HAS_CPV", source="tenders")
    if cpvs:
        step("cpv", ", ".join(cpvs[:8]), "HAS_CPV", meta={"codes": cpvs})

    awards: list[dict[str, Any]] = []
    try:
        cursor = db["tender_awards"].find(
            {"$or": [{"tender_id": tid},
                     {"tender_source_id": str(tender.get("source_id") or "")}]},
        ).limit(5)
        awards = [a async for a in cursor]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Chain] tender_awards {}: {}", tid, exc)

    award_nodes: list[str] = []
    for aw in awards:
        ada = str(aw.get("award_ada") or aw.get("ada") or "").strip()
        aid = _key("award", ada or aw.get("_id"))
        node(aid, "award", ada or "Award",
             award_ada=ada or None,
             contractor=aw.get("award_contractor") or None,
             afm=aw.get("award_afm") or None,
             amount_eur=aw.get("award_amount_eur"),
             date=_iso(aw.get("award_date")),
             link=aw.get("link"))
        edge(t_node, aid, "AWARDED_AS", confidence=float(aw.get("score") or 1.0),
             source="tender_awards", evidence=aw.get("award_ada") or "")
        award_nodes.append(aid)
        step("award", ada or "Award", "AWARDED_AS", meta={
            "award_ada": ada or None,
            "contractor": aw.get("award_contractor") or None,
            "amount_eur": aw.get("award_amount_eur"),
            "date": _iso(aw.get("award_date")),
            "confidence": aw.get("score"),
        })

    if not awards:
        ada = str(tender.get("awarded_ada") or "").strip()
        if ada or tender.get("awarded_amount_eur") or tender.get("awarded_contractor"):
            aid = _key("award", ada or tid)
            node(aid, "award", ada or "Award",
                 award_ada=ada or None,
                 contractor=tender.get("awarded_contractor") or None,
                 afm=tender.get("awarded_afm") or None,
                 amount_eur=tender.get("awarded_amount_eur"),
                 date=_iso(tender.get("awarded_at")))
            edge(t_node, aid, "AWARDED_AS", source="tenders")
            award_nodes.append(aid)
            step("award", ada or "Award", "AWARDED_AS", meta={
                "award_ada": ada or None,
                "contractor": tender.get("awarded_contractor") or None,
                "amount_eur": tender.get("awarded_amount_eur"),
                "date": _iso(tender.get("awarded_at")),
            })
        else:
            missing.append({"type": "award", "reason": "no award record"})

    def company_from(label: Any, afm: Any = None) -> str | None:
        name = str(label or "").strip()
        vat = str(afm or "").strip()
        if is_generic_entity(name):
            name = ""
        if not vat and not name:
            return None
        cid = _key("company", vat or name)
        existed = cid in nodes
        node(cid, "company", name or f"Company {vat}",
             vat=vat or None, name=name or None)
        if not existed:
            step("company", name or f"Company {vat}", "AWARDED_TO",
                 meta={"vat": vat or None})
        return cid

    company_ids: dict[str, str] = {}
    for aw in awards:
        cid = company_from(aw.get("award_contractor"), aw.get("award_afm"))
        if cid:
            company_ids[cid] = cid
            for aid in award_nodes:
                edge(aid, cid, "AWARDED_TO", source="tender_awards")
    cid = company_from(tender.get("awarded_contractor"),
                       tender.get("awarded_afm"))
    if cid:
        company_ids[cid] = cid
        for aid in award_nodes:
            edge(aid, cid, "AWARDED_TO", source="tenders")

    ids: list[str] = []
    for d in (tender.get("dedup_keys") or []):
        s = str(d or "")
        if s.startswith("ADAM:"):
            ids.append(s.split(":", 1)[1])
    ids.append(str(tender.get("source_id") or ""))
    meta = tender.get("extra_metadata") or {}
    if meta.get("kimdis_adam"):
        ids.append(str(meta["kimdis_adam"]))
    award_adas = [str(a.get("award_ada") or "") for a in awards
                  if a.get("award_ada")]
    if tender.get("awarded_ada"):
        award_adas.append(str(tender["awarded_ada"]))
    queries = []
    for v in dict.fromkeys(x for x in ids if x):
        queries += [{"refs.notice_adam": v}, {"refs.request_adam": v},
                    {"refs.auction_adam": v}]
    for v in dict.fromkeys(x for x in award_adas if x):
        queries += [{"refs.diavgeia_ada": v}, {"refs.decision_ada": v}]
    contract = None
    if queries:
        try:
            contract = await db["kimdis_contracts"].find_one({"$or": queries})
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Chain] contracts {}: {}", tid, exc)

    contract_id = None
    if contract:
        adam = str(contract.get("adam") or "").strip()
        contract_id = _key("contract", adam or contract.get("_id"))
        node(contract_id, "contract", contract.get("title") or adam or "Contract",
             adam=adam or None,
             value_eur=(contract.get("total_cost_without_vat")
                        or contract.get("contract_budget")),
             signed_at=_iso(contract.get("contract_signed_date")),
             organization=contract.get("organization_name"),
             url=None)
        srcs = award_nodes or [t_node]
        for aid in srcs:
            edge(aid, contract_id, "FORMALIZED_BY", source="kimdis_contracts")
        step("contract", contract.get("title") or adam or "Contract",
             "FORMALIZED_BY", meta={
                 "adam": adam or None,
                 "value_eur": (contract.get("total_cost_without_vat")
                               or contract.get("contract_budget")),
                 "signed_at": _iso(contract.get("contract_signed_date")),
             })
        for c in (contract.get("contractors") or [])[:8]:
            cid = company_from(c.get("name"), c.get("vat_number"))
            if cid:
                company_ids[cid] = cid
                edge(contract_id, cid, "SUPPLIED_BY",
                     source="kimdis_contracts")
        if adam:
            try:
                agg = await db["kimdis_payments"].aggregate([
                    {"$match": {"contract_adam": adam,
                                "cancelled": {"$ne": True}}},
                    {"$group": {"_id": None, "count": {"$sum": 1},
                                "total": {"$sum": {"$ifNull": [
                                    "$total_cost_without_vat", 0]}},
                                "last": {"$max": "$signed_date"}}},
                ]).to_list(1)
                pay = agg[0] if agg else None
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Chain] payments {}: {}", tid, exc)
                pay = None
            if pay and pay.get("count"):
                pid = _key("payments", adam)
                node(pid, "payments", f"{int(pay['count'])} payments",
                     count=int(pay["count"]),
                     total_eur=round(float(pay.get("total") or 0), 2),
                     last_at=_iso(pay.get("last")))
                edge(contract_id, pid, "PAID_BY", source="kimdis_payments")
                step("payments", f"{int(pay['count'])} payments", "PAID_BY",
                     meta={"count": int(pay["count"]),
                           "total_eur": round(float(pay.get("total") or 0), 2),
                           "last_at": _iso(pay.get("last"))})
            else:
                missing.append({"type": "payments",
                                "reason": "no payments linked to contract"})
    elif award_nodes:
        missing.append({"type": "contract",
                        "reason": "no exact ADAM/ADA contract link"})

    # Company profiles: enrich only by exact VAT.
    for cid in list(company_ids):
        cnode = nodes.get(cid) or {}
        vat = str(cnode.get("vat") or "")
        if not vat:
            continue
        try:
            profile = await db["company_profiles"].find_one(
                {"afm": vat},
                {"name_el": 1, "legal_type": 1, "status": 1,
                 "city": 1, "url": 1})
            if profile:
                nodes[cid].update({
                    "profile_name": profile.get("name_el"),
                    "legal_type": (profile.get("legal_type") or {}).get("descr"),
                    "status": (profile.get("status") or {}).get("descr"),
                    "city": profile.get("city"),
                    "url": profile.get("url"),
                })
        except Exception:  # noqa: BLE001
            pass

    ownership_n = 0
    if include_ownership:
        for cid in list(company_ids)[:8]:
            cnode = nodes.get(cid) or {}
            vat = str(cnode.get("vat") or "")
            if not vat:
                continue
            try:
                onodes, oedges = await load_ownership(
                    db, vat, str(cnode.get("label") or ""))
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Chain] ownership {}: {}", vat, exc)
                continue
            for n in onodes:
                if n.get("id"):
                    nodes.setdefault(n["id"], n)
            for oe in oedges[:30]:
                sid = (oe.get("src") or {}).get("id")
                did = (oe.get("dst") or {}).get("id")
                if not sid or not did:
                    continue
                rel = str(oe.get("relation") or "")
                edge(sid, did, rel, source=str(oe.get("source") or "ownership"),
                     confidence=float(oe.get("confidence") or 0.8),
                     evidence=str(oe.get("evidence") or ""),
                     pct=oe.get("pct"), role=oe.get("role"))
                step("person" if sid.startswith("person:") else "company",
                     str((oe.get("src") or {}).get("label") or sid), rel,
                     meta={"pct": oe.get("pct"), "role": oe.get("role")})
                ownership_n += 1

    if include_assessments:
        try:
            cursor = db["intel_assessments"].find(
                {"tender_id": tid, "relevant": True},
                {"title": 1, "url": 1, "source": 1, "relevance_score": 1,
                 "confidence": 1, "why_it_matters": 1, "created_at": 1},
            ).sort("created_at", -1).limit(5)
            async for a in cursor:
                aid = _key("assessment", a.get("_id"))
                node(aid, "assessment", a.get("title") or "AI assessment",
                     url=a.get("url"), source=a.get("source"),
                     relevance=a.get("relevance_score"),
                     confidence=a.get("confidence"),
                     created_at=_iso(a.get("created_at")),
                     why=_compact(a.get("why_it_matters"), 700))
                edge(t_node, aid, "ASSESSED_IN", source="intel_assessments")
                step("assessment", a.get("title") or "AI assessment",
                     "ASSESSED_IN", meta={
                         "source": a.get("source"),
                         "relevance": a.get("relevance_score"),
                         "confidence": a.get("confidence"),
                     }, url=a.get("url"))
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Chain] assessments {}: {}", tid, exc)

    if not company_ids:
        missing.append({"type": "company", "reason": "no contractor VAT/record"})

    return {
        "available": True,
        "tender_id": tid,
        "tender": {"title": tender.get("title"),
                   "authority_name": tender.get("authority_name"),
                   "value_eur": tender.get("estimated_value_eur"),
                   "deadline": _iso(tender.get("deadline")),
                   "source": tender.get("source"),
                   "source_id": tender.get("source_id")},
        "nodes": list(nodes.values()),
        "edges": edges,
        "steps": steps,
        "missing": missing,
        "summary": {"nodes": len(nodes), "edges": len(edges),
                    "steps": len(steps),
                    "has_award": bool(award_nodes),
                    "has_contract": bool(contract),
                    "has_payments": any(s["type"] == "payments" for s in steps),
                    "has_company": bool(company_ids),
                    "ownership_edges": ownership_n,
                    "assessments": sum(1 for s in steps
                                       if s["type"] == "assessment")},
        "note": ("Read-only chain: μόνο exact ADA/ADAM/VAT links. "
                 "Τα κενά δηλώνονται ως missing — δεν συμπληρώνονται με εικασίες."),
    }
