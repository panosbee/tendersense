"""Seed invest_exposures from real public contracts (idempotent, sourced)."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from backend.core.graph.schema import company_node
from backend.core.investsense.risk_ledger import add_exposure


async def seed_public_contract_exposures(db: Any, org_id: Any) -> dict[str, int]:
    rows = []
    seen = set()
    for coll in ("invest_portfolio_items", "group_entities"):
        async for item in db[coll].find(
                {"org_id": org_id}, {"vat": 1, "name": 1}).limit(200):
            vat = "".join(ch for ch in str(item.get("vat") or "") if ch.isdigit())
            if len(vat) != 9 or vat in seen:
                continue
            seen.add(vat)
            company = await db["market_companies"].find_one(
                {"vat": vat}, {"name": 1})
            name = (company or {}).get("name") or item.get("name") or vat
            edges = await db["graph_edges"].find(
                {"relation": "AWARDED_CONTRACT_TO", "src": company_node(vat)},
                {"dst": 1, "valid_from": 1, "properties": 1}).to_list(20000)
            by_auth: dict[str, dict[str, Any]] = defaultdict(
                lambda: {"contracts": 0, "value": 0.0, "last": None})
            for edge in edges:
                row = by_auth[str(edge.get("dst") or "")]
                row["contracts"] += 1
                row["value"] += float((edge.get("properties") or {}).get("value_eur") or 0)
                when = edge.get("valid_from")
                if when and (row["last"] is None or when > row["last"]):
                    row["last"] = when
            for authority, agg in by_auth.items():
                if not agg["contracts"] or agg["value"] <= 0 or not agg["last"]:
                    continue
                rows.append({
                    "counterparty_vat": vat,
                    "counterparty_name": name,
                    "exposure_type": "public_contract",
                    "amount_eur": round(agg["value"], 2),
                    "mitigation_eur": 0,
                    "as_of": agg["last"].date().isoformat(),
                    "source": "public_contract_graph",
                    "reference": f"public_contract:{vat}:{authority}",
                    "notes": ("Public contract value from unified graph; "
                              "not private book exposure."),
                })
    written = 0
    for row in rows:
        try:
            await add_exposure(db, org_id, row, upsert=True)
            written += 1
        except Exception:  # noqa: BLE001
            continue
    return {"candidates": len(rows), "written": written}


__all__ = ["seed_public_contract_exposures"]
