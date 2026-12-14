"""Unified graph evidence for a persisted match (read-only)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.core.graph.schema import authority_node, cpv_node

RELATION = "AWARDED_CONTRACT_TO"
WINDOW_DAYS = 730


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _cpvs(value: Any) -> list[str]:
    return sorted({str(c) for c in (value or []) if c})


async def build_match_graph_evidence(db: Any, match: dict[str, Any]) -> dict[str, Any]:
    authority_name = str(match.get("tender_authority_name") or "").strip()
    authority = authority_node(authority_name) if authority_name else None
    cpvs = _cpvs(match.get("tender_cpv_codes"))
    if not authority or not cpvs:
        return {"available": False, "reason": "missing_authority_or_cpv"}
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=WINDOW_DAYS)
    prior = await db["graph_edges"].find(
        {"relation": RELATION, "dst": authority,
         "valid_from": {"$gte": cutoff}},
        {"src": 1, "dst": 1, "valid_from": 1, "properties": 1,
         "source": 1, "source_tier": 1, "observed_at": 1},
    ).limit(5000).to_list(5000)
    cpv_set = set(cpvs)
    same_cpv = []
    exact_prefixes = {_digits(x)[:8] for x in cpv_set}
    for edge in prior:
        props = edge.get("properties") or {}
        edge_cpvs = set(_cpvs(props.get("cpvs")))
        if any(_digits(c)[:8] in exact_prefixes for c in edge_cpvs):
            same_cpv.append(edge)
    cpv_scope = "exact_cpv"
    if not same_cpv:
        division_prefixes = {p[:2] for p in exact_prefixes if len(p) >= 2}
        same_cpv = [
            edge for edge in prior
            if any(_digits(c)[:2] in division_prefixes
                   for c in _cpvs((edge.get("properties") or {}).get("cpvs")))
        ]
        cpv_scope = "cpv_division" if same_cpv else "none"
    incumbents: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"contracts": 0, "value": 0.0, "last": None})
    for edge in same_cpv:
        src = str(edge.get("src") or "")
        if not src:
            continue
        row = incumbents[src]
        row["contracts"] += 1
        row["value"] += float((edge.get("properties") or {}).get("value_eur") or 0)
        when = _dt(edge.get("valid_from"))
        if when and (row["last"] is None or when > row["last"]):
            row["last"] = when
    top = sorted(incumbents.items(), key=lambda x: (-x[1]["contracts"],
                                                    -x[1]["value"]))[:8]
    paths = []
    for src, row in top[:5]:
        paths.append({
            "src": src,
            "dst": authority,
            "relation": RELATION,
            "source": "kimdis_contracts",
            "contracts": row["contracts"],
            "value_eur": round(row["value"], 2),
            "last_contract": row["last"].isoformat() if row["last"] else None,
        })
    return {
        "available": True,
        "authority": authority,
        "authority_name": authority_name,
        "cpv_codes": cpvs,
        "window_days": WINDOW_DAYS,
        "prior_contracts": len(prior),
        "prior_value_eur": round(sum(
            float((e.get("properties") or {}).get("value_eur") or 0)
            for e in prior), 2),
        "same_cpv_scope": cpv_scope,
        "same_cpv_contracts": len(same_cpv),
        "same_cpv_value_eur": round(sum(
            float((e.get("properties") or {}).get("value_eur") or 0)
            for e in same_cpv), 2),
        "incumbents": [
            {"company": src, "contracts": row["contracts"],
             "value_eur": round(row["value"], 2),
             "last_contract": row["last"].isoformat() if row["last"] else None}
            for src, row in top
        ],
        "paths": paths,
        "note": ("Exact public-contract evidence από το unified graph. "
                 "Δεν είναι πρόβλεψη· δείχνει προηγούμενη δραστηριότητα φορέα/CPV."),
    }
