"""Public-contract exposure for an InvestSense company (evidence-only)."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from backend.core.graph.schema import company_node


def _dt(value):
    if isinstance(value, datetime):
        return value
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


async def build_public_exposure(db: Any, key: str) -> dict[str, Any]:
    vat = "".join(ch for ch in str(key or "") if ch.isdigit())
    if len(vat) != 9:
        company = await db["market_companies"].find_one(
            {"$or": [{"_id": key}, {"name_key": str(key).casefold()}]},
            {"vat": 1})
        vat = str((company or {}).get("vat") or "")
    src = company_node(vat)
    if not src:
        return {"available": False, "reason": "invalid_company_key"}
    edges = await db["graph_edges"].find(
        {"relation": "AWARDED_CONTRACT_TO", "src": src},
        {"dst": 1, "valid_from": 1, "properties": 1},
    ).sort("valid_from", -1).limit(20000).to_list(20000)
    if not edges:
        return {"available": False, "reason": "no_public_contracts",
                "company": src}
    total = 0.0
    by_authority: dict[str, dict] = defaultdict(
        lambda: {"contracts": 0, "value_eur": 0.0, "last": None})
    by_cpv: Counter = Counter()
    by_year: Counter = Counter()
    by_year_value: dict[str, float] = defaultdict(float)
    latest = None
    first = None
    for edge in edges:
        props = edge.get("properties") or {}
        value = float(props.get("value_eur") or 0)
        total += value
        authority = str(edge.get("dst") or "")
        row = by_authority[authority]
        row["contracts"] += 1
        row["value_eur"] += value
        when = _dt(edge.get("valid_from"))
        if when:
            row["last"] = max(row["last"], when) if row["last"] else when
            if latest is None or when > latest:
                latest = when
            if first is None or when < first:
                first = when
            year = str(when.year)
            by_year[year] += 1
            by_year_value[year] += value
        for cpv in (props.get("cpvs") or []):
            by_cpv[str(cpv)[:2]] += 1
    authorities = []
    for authority, row in sorted(
            by_authority.items(), key=lambda x: -x[1]["value_eur"]):
        authorities.append({
            "authority": authority.split(":", 1)[-1],
            "contracts": row["contracts"],
            "value_eur": round(row["value_eur"], 2),
            "share": round(row["value_eur"] / total, 4) if total else 0,
            "last_contract": row["last"].isoformat() if row["last"] else None,
        })
    concentration = authorities[0]["share"] if authorities else 0
    flags = []
    if concentration >= 0.50:
        flags.append("single_authority_concentration")
    if len(authorities) <= 2 and len(edges) >= 5:
        flags.append("thin_authority_base")
    if len(by_year) >= 2:
        years = sorted(by_year)
        if by_year_value[years[-1]] < by_year_value[years[-2]] * 0.75:
            flags.append("public_value_declining")
    return {
        "available": True,
        "company": src,
        "scope": "public_contracts_only",
        "value_basis": "contract_value_without_vat",
        "contracts": len(edges),
        "value_eur": round(total, 2),
        "authorities": len(authorities),
        "top_authorities": authorities[:6],
        "top_cpv_families": [
            {"cpv": cpv, "contracts": n} for cpv, n in by_cpv.most_common(6)],
        "years": [
            {"year": y, "contracts": by_year[y],
             "value_eur": round(by_year_value[y], 2)}
            for y in sorted(by_year)],
        "period": {
            "from": first.isoformat() if first else None,
            "to": latest.isoformat() if latest else None,
        },
        "concentration": {
            "top_authority": authorities[0]["authority"] if authorities else None,
            "share": round(concentration, 4),
            "risk": concentration >= 0.50,
        },
        "flags": flags,
        "disclaimer": ("Δημόσιο συμβατικό αποτύπωμα, όχι συνολικός τζίρος ή "
                       "ιδιωτικές δραστηριότητες. Δεν είναι πρόβλεψη/επενδυτική συμβουλή."),
        "generated_at": datetime.now(timezone.utc),
    }


__all__ = ["build_public_exposure"]
