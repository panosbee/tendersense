"""Customer-facing, rank-only Win Intelligence for one tender."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

from backend.core.company_bi.participation_facts import participant_facts
from backend.core.graph.schema import authority_node, company_node


async def build_win_intelligence(db: Any, tender_id: str | ObjectId,
                                 user_id: Any = None) -> dict[str, Any] | None:
    oid = tender_id if isinstance(tender_id, ObjectId) else ObjectId(str(tender_id))
    tender = await db["tenders"].find_one(
        {"_id": oid},
        {"title": 1, "authority_name": 1, "estimated_value_eur": 1,
         "deadline": 1, "published_at": 1, "cpv_codes": 1, "source": 1,
         "source_id": 1})
    if not tender:
        return None
    authority = str(tender.get("authority_name") or "").strip()
    dst = authority_node(authority) if authority else None
    facts = await participant_facts(
        db, source=str(tender.get("source") or ""),
        source_id=str(tender.get("source_id") or ""),
        tender_id=str(oid))
    edges = []
    if dst:
        edges = await db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO", "dst": dst},
            {"src": 1, "valid_from": 1, "properties": 1},
        ).sort("valid_from", -1).limit(2500).to_list(2500)
    by_company: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"contracts": 0, "value_eur": 0.0, "last": None, "cpvs": set()})
    for edge in edges:
        row = by_company[str(edge.get("src"))]
        row["contracts"] += 1
        props = edge.get("properties") or {}
        row["value_eur"] += float(props.get("value_eur") or 0)
        cpvs = props.get("cpvs") or []
        if cpvs:
            row["cpvs"].add(str(cpvs[0])[:2])
        when = edge.get("valid_from")
        if when and (row["last"] is None or when > row["last"]):
            row["last"] = when
    ranked = sorted(by_company.items(),
                    key=lambda x: (-x[1]["contracts"], -x[1]["value_eur"]))[:8]
    likely = []
    for src, row in ranked:
        vat = src.split(":", 1)[-1]
        company = await db["market_companies"].find_one(
            {"vat": vat}, {"name": 1})
        likely.append({
            "company": src,
            "company_name": (company or {}).get("name") or src,
            "contracts": row["contracts"],
        "value_eur": round(row["value_eur"], 2),
        "last_contract": row["last"].isoformat() if row["last"] else None,
            "cpv_families": sorted(row["cpvs"])[:4],
        })
    cpv_counts = Counter()
    for edge in edges[:1000]:
        for cpv in ((edge.get("properties") or {}).get("cpvs") or []):
            cpv_counts[str(cpv)[:2]] += 1
    personal = None
    if user_id is not None:
        match = await db["matches"].find_one(
            {"user_id": user_id, "tender_id": oid},
            {"score": 1, "user_status": 1, "product_name": 1})
        if match:
            personal = {
                "match_score": match.get("score"),
                "user_status": match.get("user_status"),
                "product": match.get("product_name"),
            }
    return {
        "available": True,
        "tender": {
            "id": str(oid), "title": tender.get("title"),
            "authority": authority, "value_eur": tender.get("estimated_value_eur"),
            "deadline": tender.get("deadline"), "cpv_codes": tender.get("cpv_codes") or [],
            "source": tender.get("source"), "source_id": tender.get("source_id"),
        },
        "competition": facts,
        "likely_winners": likely,
        "authority_profile": {
            "historical_contracts": len(edges),
            "unique_companies": len(by_company),
            "top_cpv_families": [
                {"cpv": cpv, "contracts": n} for cpv, n in cpv_counts.most_common(5)],
        },
        "personal": personal,
        "basis": ("Δημόσιες συμβάσεις/πρακτικά. Είναι ranking πιθανών νικητών, "
                  "όχι personal P(win), εγγύηση ή αυτόματη απόφαση."),
        "disclaimer": ("Rank-only Win Intelligence. Δεν είναι πρόβλεψη "
                       "αποτελέσματος, δεν εγγυάται νίκη και δεν αντικαθιστά "
                       "ανθρώπινη αξιολόγηση."),
        "generated_at": datetime.now(timezone.utc),
    }


__all__ = ["build_win_intelligence"]
