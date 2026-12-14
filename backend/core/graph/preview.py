"""Research-preview company/authority ranking from the unified graph."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.core.graph.model import load_active_model, predict_many
from backend.core.graph.schema import company_node
from backend.core.market_graph.companies import normalize_vat

DISCLAIMER = (
    "Research Preview — experimental ranking, όχι production probability, "
    "όχι επενδυτική/νομική συμβουλή και όχι automated decision. "
    "Το ranking μπορεί να είναι λάθος· απαιτείται ανθρώπινη κρίση."
)
PREVIEW_RELATION = "AWARDED_CONTRACT_TO"
CUTOFF_MONTHS = 24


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


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _cpvs(value: Any) -> set[str]:
    return {str(c) for c in (value or []) if c}


def _band(rank: int, total: int) -> str:
    if total <= 0:
        return "low"
    pct = rank / total
    if pct <= 0.10:
        return "high"
    if pct <= 0.35:
        return "medium"
    return "low"


def preview_allowed(settings: Any, org: dict | None,
                    user: Any) -> bool:
    if not getattr(settings, "graph_preview_enabled", False):
        return False
    if getattr(user, "is_admin", False):
        return True
    if not org:
        return False
    slug = str(org.get("slug") or "").strip().lower()
    allowed = {
        s.strip().lower()
        for s in str(getattr(settings, "graph_preview_orgs", "")).split(",")
        if s.strip()
    }
    return slug in allowed


async def build_preview(db: Any, vat: str, *,
                        limit: int = 10) -> dict[str, Any]:
    vat = normalize_vat(vat)
    company = company_node(vat)
    if not company:
        return {"available": False, "reason": "invalid_vat"}
    artifact = await load_active_model(db)
    if not artifact:
        return {"available": False, "reason": "model_unavailable"}
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=CUTOFF_MONTHS * 30)
    company_edges = await db["graph_edges"].find(
        {"relation": PREVIEW_RELATION, "src": company},
        {"dst": 1, "valid_from": 1, "properties": 1},
    ).to_list(5000)
    if not company_edges:
        return {"available": False, "reason": "no_company_history",
                "company": company}
    company_cpvs: set[str] = set()
    years: list[int] = []
    pair_count: dict[str, int] = defaultdict(int)
    pair_value: dict[str, float] = defaultdict(float)
    pair_last: dict[str, int] = {}
    for edge in company_edges:
        when = _dt(edge.get("valid_from"))
        props = edge.get("properties") or {}
        company_cpvs.update(_cpvs(props.get("cpvs")))
        if when:
            years.append(when.year)
            pair_last[edge["dst"]] = max(pair_last.get(edge["dst"], 0), when.year)
        pair_count[edge["dst"]] += 1
        pair_value[edge["dst"]] += _num(props.get("value_eur"))
    if not company_cpvs:
        return {"available": False, "reason": "no_cpv_history",
                "company": company}
    candidate_edges = await db["graph_edges"].find(
        {"relation": PREVIEW_RELATION,
         "properties.cpvs": {"$in": sorted(company_cpvs)},
         "valid_from": {"$gte": cutoff}},
        {"dst": 1, "src": 1, "valid_from": 1, "properties": 1},
    ).limit(20000).to_list(20000)
    auth: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"contracts": 0, "value": 0.0, "companies": set(),
                 "cpvs": set(), "last": None})
    for edge in candidate_edges:
        dst = str(edge.get("dst") or "")
        if not dst or dst == company:
            continue
        when = _dt(edge.get("valid_from"))
        props = edge.get("properties") or {}
        row = auth[dst]
        row["contracts"] += 1
        row["value"] += _num(props.get("value_eur"))
        row["companies"].add(edge.get("src"))
        row["cpvs"].update(_cpvs(props.get("cpvs")))
        if when and (row["last"] is None or when > row["last"]):
            row["last"] = when
    if not auth:
        return {"available": False, "reason": "no_candidates",
                "company": company}
    ranked_ids = sorted(auth, key=lambda x: (-auth[x]["contracts"],
                                             -auth[x]["value"]))[:max(1, limit * 4)]
    rows = []
    current_year = now.year
    company_last = max(years) if years else None
    company_authorities = len({e["dst"] for e in company_edges})
    company_value = sum(_num((e.get("properties") or {}).get("value_eur"))
                        for e in company_edges)
    for dst in ranked_ids:
        row = auth[dst]
        c_cpvs = company_cpvs
        a_cpvs = row["cpvs"]
        overlap = len(c_cpvs & a_cpvs)
        union = len(c_cpvs | a_cpvs)
        pair_n = pair_count.get(dst, 0)
        last = pair_last.get(dst)
        rows.append({
            "company_prior_contracts": len(company_edges),
            "company_prior_value": company_value,
            "company_prior_authorities": company_authorities,
            "company_cpv_count": len(c_cpvs),
            "company_recency_years": current_year - company_last if company_last else 99,
            "authority_prior_contracts": row["contracts"],
            "authority_prior_value": row["value"],
            "authority_prior_companies": len(row["companies"]),
            "authority_cpv_count": len(a_cpvs),
            "pair_prior_contracts": pair_n,
            "pair_prior_value": pair_value.get(dst, 0.0),
            "pair_recency_years": current_year - last if last else 99,
            "pair_share": pair_n / row["contracts"] if row["contracts"] else 0.0,
            "cpv_overlap_count": overlap,
            "cpv_jaccard": overlap / union if union else 0.0,
            "is_new_pair": 1 if pair_n == 0 else 0,
            "_dst": dst,
        })
    scores = predict_many(artifact["bundle"], rows)
    merged = sorted(zip(rows, scores), key=lambda x: -x[1])[:max(1, limit)]
    company_name = ""
    mc = await db["market_companies"].find_one(
        {"vat": vat}, {"name": 1})
    if mc:
        company_name = mc.get("name") or ""
    out = []
    for i, (row, _score) in enumerate(merged, start=1):
        why = []
        if row["pair_prior_contracts"]:
            why.append(f"{row['pair_prior_contracts']} προηγούμενες συμβάσεις")
        if row["cpv_overlap_count"]:
            why.append(f"{row['cpv_overlap_count']} κοινές CPV κατηγορίες")
        if row["authority_prior_companies"]:
            why.append(f"{row['authority_prior_companies']} προμηθευτές στον φορέα")
        out.append({
            "rank": i,
            "authority": row["_dst"],
            "authority_label": row["_dst"].split(":", 1)[-1],
            "band": _band(i, len(merged)),
            "why": why[:4],
            "prior_pair": bool(row["pair_prior_contracts"]),
            "cpv_overlap": row["cpv_overlap_count"],
        })
    return {
        "available": True,
        "preview": True,
        "experimental": True,
        "no_probability": True,
        "disclaimer": DISCLAIMER,
        "company": company,
        "company_name": company_name,
        "model_version": artifact.get("version"),
        "model_status": artifact.get("status"),
        "candidates": out,
    }
