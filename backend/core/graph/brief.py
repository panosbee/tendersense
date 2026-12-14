"""Customer-facing group brief from exact public-contract evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from backend.core.graph.schema import company_node

RELATION = "AWARDED_CONTRACT_TO"
DISCLAIMER = (
    "Το brief βασίζεται μόνο σε δημόσιες συμβάσεις του unified graph "
    "(ΚΗΜΔΗΣ/Διαύγεια). Δεν περιλαμβάνει ιδιωτικές δραστηριότητες. "
    "Δεν είναι πρόβλεψη, αξιολόγηση πιστοληπτικής ικανότητας ή επενδυτική συμβουλή."
)
SCOPE_NOTE = (
    "Δημόσιο αποτύπωμα, όχι συνολικός τζίρος ή ιδιωτικές δραστηριότητες."
)
COMPARISON_NOTE = (
    "Οι όμιλοι δεν είναι άμεσα συγκρίσιμοι όταν έχουν διαφορετικό μείγμα "
    "δημόσιων και ιδιωτικών δραστηριοτήτων."
)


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


def _cpv(codes: Any) -> list[str]:
    return sorted({str(c) for c in (codes or []) if c})


async def build_org_brief(db: Any, org_id: Any) -> dict[str, Any]:
    portfolio = await db["invest_portfolio_items"].find(
        {"org_id": org_id}, {"vat": 1, "name": 1}).to_list(100)
    group = await db["group_entities"].find(
        {"org_id": org_id}, {"vat": 1, "name": 1}).to_list(100)
    companies: dict[str, str] = {}
    for row in portfolio + group:
        vat = str(row.get("vat") or "").strip()
        node = company_node(vat)
        if node:
            companies[node] = row.get("name") or node
    if not companies:
        return {"available": False, "reason": "no_portfolio_or_group_companies"}
    edges = await db["graph_edges"].find(
        {"relation": RELATION, "src": {"$in": list(companies)}},
        {"src": 1, "dst": 1, "valid_from": 1, "properties": 1},
    ).limit(20000).to_list(20000)
    if not edges:
        return {"available": False, "reason": "no_public_contracts",
                "companies": len(companies)}
    total_value = 0.0
    authority_value: dict[str, float] = defaultdict(float)
    authority_count: Counter = Counter()
    cpv_company: dict[str, set[str]] = defaultdict(set)
    company_value: dict[str, float] = defaultdict(float)
    company_count: Counter = Counter()
    recent = []
    timeline: list[tuple[datetime, float]] = []
    year_contracts: Counter = Counter()
    year_value: dict[str, float] = defaultdict(float)
    first_dt: datetime | None = None
    last_dt: datetime | None = None
    for edge in edges:
        props = edge.get("properties") or {}
        value = float(props.get("value_eur") or 0)
        total_value += value
        dst = str(edge.get("dst") or "")
        src = str(edge.get("src") or "")
        authority_value[dst] += value
        authority_count[dst] += 1
        company_value[src] += value
        company_count[src] += 1
        for code in _cpv(props.get("cpvs")):
            cpv_company[code[:2]].add(src)
        when = _dt(edge.get("valid_from"))
        if when:
            timeline.append((when, value))
            year_contracts[str(when.year)] += 1
            year_value[str(when.year)] += value
            first_dt = when if first_dt is None or when < first_dt else first_dt
            last_dt = when if last_dt is None or when > last_dt else last_dt
            recent.append((when, src, dst, value))
    recent.sort(key=lambda x: x[0], reverse=True)
    top_authority = max(authority_value, key=authority_value.get)
    concentration = (authority_value[top_authority] / total_value
                     if total_value else 0.0)
    top_authority_name = top_authority.split(":", 1)[-1]
    top_authority_display = top_authority_name.upper()
    period_label = (
        f"{first_dt.date().isoformat()} – {last_dt.date().isoformat()}"
        if first_dt and last_dt else "χωρίς επαρκή ημερομηνία"
    )
    years = [
        {
            "year": year,
            "contracts": year_contracts[year],
            "value_eur": round(year_value[year], 2),
        }
        for year in sorted(year_contracts)
    ]
    recent_window = None
    if last_dt and timeline:
        cutoff = datetime(last_dt.year - 2, 1, 1, tzinfo=timezone.utc)
        recent_rows = [(when, value) for when, value in timeline if when >= cutoff]
        if recent_rows:
            recent_window = {
                "from": cutoff.date().isoformat(),
                "to": last_dt.date().isoformat(),
                "contracts": len(recent_rows),
                "value_eur": round(sum(value for _, value in recent_rows), 2),
            }
    shared = sorted(
        ((cpv, len(companies_set)) for cpv, companies_set in cpv_company.items()
         if len(companies_set) >= 2),
        key=lambda x: -x[1])[:3]
    insights = [{
        "kind": "footprint",
        "title": "Δημόσιο αποτύπωμα group",
        "detail": (f"{len(companies)} εταιρείες, {len(edges)} δημόσιες συμβάσεις, "
                   f"συνολική αξία €{total_value:,.0f}, περίοδος {period_label}. "
                   f"Δεν περιλαμβάνονται ιδιωτικές δραστηριότητες."),
    }, {
        "kind": "concentration",
        "title": "Ρίσκο συγκέντρωσης",
        "detail": (f"{top_authority_display}: {authority_count[top_authority]} συμβάσεις "
                   f"και {concentration:.0%} της δημόσιας αξίας. Είναι εξάρτηση από "
                   f"έναν φορέα — ένδειξη κινδύνου, όχι δύναμη."),
    }]
    if shared:
        cpv, n = shared[0]
        insights.append({
            "kind": "shared_cpv",
            "title": "Κοινό CPV στο group",
            "detail": (f"{n} εταιρείες του group δραστηριοποιούνται στην "
                       f"κατηγορία CPV {cpv}."),
        })
    if recent:
        when, src, dst, value = recent[0]
        insights.append({
            "kind": "recent",
            "title": "Πρόσφατη δημόσια σύμβαση",
            "detail": (f"{companies.get(src, src)} → "
                       f"{dst.split(':', 1)[-1]} · €{value:,.0f} · "
                       f"{when.date().isoformat()}."),
        })
    return {
        "available": True,
        "companies": len(companies),
        "contracts": len(edges),
        "value_eur": round(total_value, 2),
        "top_authority": top_authority,
        "top_authority_name": top_authority_name,
        "top_authority_display": top_authority_display,
        "top_authority_share": round(concentration, 4),
        "concentration": {
            "top_authority": top_authority,
            "top_authority_name": top_authority_name,
            "top_authority_display": top_authority_display,
            "share": round(concentration, 4),
            "risk": True,
            "label": "Ένδειξη ρίσκου συγκέντρωσης",
        },
        "period": {
            "from": first_dt.date().isoformat() if first_dt else None,
            "to": last_dt.date().isoformat() if last_dt else None,
            "label": period_label,
        },
        "years": years,
        "recent_window": recent_window,
        "scope": "public_contracts_only",
        "sources": ["ΚΗΜΔΗΣ", "Διαύγεια"],
        "scope_note": SCOPE_NOTE,
        "comparison_note": COMPARISON_NOTE,
        "insights": insights[:4],
        "disclaimer": DISCLAIMER,
    }
