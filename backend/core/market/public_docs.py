"""📄 Public API payloads — company JSON + LLM markdown (για agents!).

Μία κλήση αντί για 5: ταυτότητα, οικονομικά, δείκτες, διοίκηση/μέτοχοι,
συνδεδεμένες, δημόσιες συμβάσεις, χρηματιστήριο, κυρώσεις. Ό,τι δεν
υπάρχει ΔΕΝ συμπληρώνεται — το λέμε ρητά (agents: μη μαντέψετε).
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _eur(v: Any) -> str:
    try:
        return f"€{float(v):,.0f}"
    except (TypeError, ValueError):
        return "—"


def _pct(v: Any) -> str:
    try:
        return f"{float(v):.1f}%"
    except (TypeError, ValueError):
        return "—"


async def build_company_payload(db: Any, afm: str) -> dict[str, Any] | None:
    """Πλήρες εταιρικό JSON από τον γράφο (None αν δεν υπάρχει)."""
    from backend.core.market_graph.companies import normalize_vat

    vat = normalize_vat(afm)
    if not (vat and vat.isdigit() and len(vat) == 9):
        return None
    mc = await db["market_companies"].find_one({"vat": vat})
    quote = await db["market_quotes"].find_one(
        {"afm": vat},
        {"_id": 0, "ticker": 1, "last_close": 1, "last_date": 1,
         "pct_1d": 1, "pct_5d": 1, "pct_20d": 1, "z20": 1})
    if not mc and not quote:
        return None
    mc = mc or {"vat": vat}

    fin = await db["invest_financials"].find_one(
        {"afm": vat}, sort=[("year", -1)])
    holders: list[dict[str, Any]] = []
    async for e in db["market_graph_edges"].find(
            {"relation": "SHAREHOLDER_OF", "dst_key": vat},
            {"src_kind": 1, "src_label": 1, "pct": 1, "role": 1,
             "_id": 0}).sort("pct", -1).limit(10):
        holders.append({"name": e.get("src_label"), "kind": e.get("src_kind"),
                        "pct": e.get("pct"), "role": e.get("role")})
    partners: list[dict[str, Any]] = []
    async for e in db["market_graph_edges"].find(
            {"relation": {"$in": ["PARTNERED_WITH", "CO_BID_WITH"]},
             "$or": [{"src_key": vat}, {"dst_key": vat}]},
            {"src_key": 1, "src_label": 1, "dst_label": 1,
             "relation": 1, "n_contracts": 1, "total_eur": 1,
             "_id": 0}).sort("n_contracts", -1).limit(8):
        other = (e.get("dst_label") if e.get("src_key") == vat
                 else e.get("src_label"))
        partners.append({"name": other, "relation": e.get("relation"),
                         "contracts": e.get("n_contracts"),
                         "total_eur": e.get("total_eur")})
    authorities: list[dict[str, Any]] = []
    async for e in db["market_graph_edges"].find(
            {"relation": "AWARDED_TO", "src_key": vat},
            {"dst_label": 1, "n_contracts": 1, "total_eur": 1,
             "decayed_eur": 1, "_id": 0}).sort("decayed_eur", -1).limit(8):
        authorities.append({"authority": e.get("dst_label"),
                            "contracts": e.get("n_contracts"),
                            "total_eur": e.get("total_eur")})
    gemi = mc.get("gemi") or {}
    persons = [p for p in (gemi.get("persons") or [])][:15]
    san = mc.get("sanctions") or {}
    return {
        "afm": vat,
        "name": mc.get("name"),
        "in_graph": bool(mc.get("n_contracts")),
        "n_contracts": mc.get("n_contracts") or 0,
        "total_eur": mc.get("total_eur") or 0,
        "decayed_eur": mc.get("decayed_eur") or 0,
        "n_orgs": mc.get("n_orgs") or 0,
        "sector": mc.get("cpv2_name"),
        "pagerank": mc.get("pagerank"),
        "listed": quote,
        "financials": ({
            "year": fin.get("year"),
            "statements": fin.get("statements"),
            "ratios": fin.get("ratios"),
            "computed": fin.get("computed"),
            "available": fin.get("available"),
            "source_url": fin.get("source_url"),
        } if fin else None),
        "gemi": {
            "found": gemi.get("found"),
            "status": gemi.get("status"),
            "legal_type": gemi.get("legal_type"),
            "ar_gemi": gemi.get("ar_gemi"),
            "persons": persons,
        } if gemi else None,
        "holders": holders,
        "partners": partners,
        "top_authorities": authorities,
        "sanctions": {
            "hit": bool(san.get("hit")),
            "entries": (san.get("entries") or [])[:3],
            "checked_at": san.get("checked_at"),
        },
        "note": ("Δημόσια δεδομένα (ΓΕΜΗ/ΚΗΜΔΗΣ/ΧΑΑ). Ό,τι λείπει είναι "
                 "«δεν υπάρχει στα δεδομένα» — όχι μηδέν. Όχι πρόβλεψη."),
    }


async def build_llm_markdown(db: Any, afm: str) -> str | None:
    """Markdown ~10-15KB για LLM: 1 κλήση αντί για 5/100-400KB JSON."""
    p = await build_company_payload(db, afm)
    if not p:
        return None
    lines: list[str] = [f"# {p.get('name') or p['afm']}", ""]
    lines.append(f"- **ΑΦΜ:** {p['afm']}")
    if p.get("sector"):
        lines.append(f"- **Τομέας:** {p['sector']}")
    if p.get("gemi", {}).get("legal_type"):
        lines.append(f"- **Νομική μορφή:** {p['gemi']['legal_type']}")
    if p.get("gemi", {}).get("status"):
        lines.append(f"- **Κατάσταση (ΓΕΜΗ):** {p['gemi']['status']}")
    if p.get("gemi", {}).get("ar_gemi"):
        lines.append(f"- **Αρ. ΓΕΜΗ:** {p['gemi']['ar_gemi']}")
    q = p.get("listed")
    if q:
        lines.append(
            f"- **ΧΑΑ:** {q.get('ticker')} · €{q.get('last_close')} "
            f"({q.get('last_date')}) · 5ημ {q.get('pct_5d')}% · "
            f"z20 {q.get('z20')}")
    lines.append("")

    lines.append("## Εικόνα γράφου")
    if p.get("in_graph"):
        lines.append(
            f"- {p['n_contracts']} δημόσιες συμβάσεις · "
            f"σύνολο {_eur(p['total_eur'])} · "
            f"σταθμισμένα (χρονικά) {_eur(p['decayed_eur'])} · "
            f"{p['n_orgs']} φορείς")
        if isinstance(p.get("pagerank"), (int, float)):
            lines.append(f"- pagerank: {p['pagerank']:.6f}")
    else:
        lines.append("- Εκτός γράφου ΚΗΜΔΗΣ (καμία δημόσια σύμβαση).")
    lines.append("")

    fin = p.get("financials")
    lines.append("## Οικονομικά (ΓΕΜΗ ισολογισμοί)")
    if fin:
        st = fin.get("statements") or {}
        inc = st.get("income") or {}
        bal = st.get("balance") or {}
        lines.append(f"Χρήση: **{fin.get('year')}**")
        lines.append("")
        lines.append("| Μέγεθος | Τιμή |")
        lines.append("| --- | --- |")
        for label, val in (
            ("Κύκλος εργασιών", inc.get("revenue")),
            ("EBITDA", inc.get("ebitda")),
            ("Κέρδη προ φόρων", inc.get("profit_before_tax")),
            ("Καθαρό κέρδος", inc.get("net_income")),
            ("Σύνολο ενεργητικού", bal.get("total_assets")),
            ("Ίδια κεφάλαια", bal.get("equity")),
            ("Σύνολο δανεισμού", bal.get("total_debt")),
            ("Ταμείο", bal.get("cash")),
        ):
            if val is not None:
                lines.append(f"| {label} | {_eur(val)} |")
        ratios = fin.get("ratios") or {}
        if ratios:
            lines.append("")
            lines.append("Δείκτες: " + " · ".join(
                f"{k}: {v.get('value') if isinstance(v, dict) else v}"
                for k, v in list(ratios.items())[:10]))
        if fin.get("source_url"):
            lines.append("")
            lines.append(f"Πηγή PDF: {fin['source_url']}")
    else:
        lines.append("- Δεν υπάρχουν εξαγμένοι ισολογισμοί στα δεδομένα.")
    lines.append("")

    g = p.get("gemi") or {}
    persons = g.get("persons") or []
    if persons or p.get("holders"):
        lines.append("## Διοίκηση & Μέτοχοι")
        for per in persons[:12]:
            role = per.get("role") or per.get("category") or ""
            pct = per.get("pct")
            lines.append(
                f"- {per.get('name')}" + (f" — {role}" if role else "")
                + (f" ({_pct(pct)})" if pct is not None else ""))
        for h in p.get("holders") or []:
            lines.append(
                f"- Μέτοχος: {h.get('name')}"
                + (f" — {_pct(h.get('pct'))}" if h.get("pct") else ""))
        lines.append("")

    if p.get("partners"):
        lines.append("## Συνεργασίες / κοινοπραξίες")
        for pt in p["partners"]:
            lines.append(
                f"- {pt.get('name')} ({pt.get('relation')}) — "
                f"{pt.get('contracts')} συμβ. · {_eur(pt.get('total_eur'))}")
        lines.append("")

    if p.get("top_authorities"):
        lines.append("## Δημόσιο χρήμα — κορυφαίοι φορείς")
        for a in p["top_authorities"]:
            lines.append(
                f"- {a.get('authority')} — {a.get('contracts')} συμβ. · "
                f"{_eur(a.get('total_eur'))}")
        lines.append("")

    # Πρόσφατες συμβάσεις (30 μέρες) — context για agents
    try:
        import re as _re
        from datetime import datetime, timedelta, timezone

        cut = datetime.now(timezone.utc) - timedelta(days=730)
        cur = db["kimdis_contracts"].find(
            {"contract_signed_date": {"$gte": cut},
             "contractors.vat_number": {"$regex": _re.escape(
                 p["afm"][-9:]) + "$"}},
            {"title": 1, "contract_budget": 1,
             "total_cost_without_vat": 1, "contract_signed_date": 1,
             "_id": 0},
        ).sort("contract_signed_date", -1).limit(6)
        recent: list[dict[str, Any]] = []
        async for c in cur:
            recent.append(c)
        if recent:
            lines.append("## Πρόσφατες συμβάσεις (24μ)")
            for c in recent:
                val = (c.get("contract_budget")
                       or c.get("total_cost_without_vat"))
                lines.append(
                    f"- {str(c.get('contract_signed_date'))[:10]}: "
                    f"{str(c.get('title') or '')[:110]} ({_eur(val)})")
            lines.append("")
    except Exception:  # noqa: BLE001
        pass

    san = p.get("sanctions") or {}
    lines.append("## Έλεγχοι")
    lines.append(
        "- Κυρώσεις (UN/OFAC): "
        + ("⚠️ βρέθηκαν αναφορές" if san.get("hit")
           else "δεν βρέθηκαν αναφορές")
        + (f" · έλεγχος {str(san.get('checked_at'))[:10]}"
           if san.get("checked_at") else ""))
    lines.append("")
    lines.append("> Δημόσια δεδομένα (ΓΕΜΗ/ΚΗΜΔΗΣ/ΧΑΑ). Ό,τι λείπει είναι "
                 "«δεν υπάρχει στα δεδομένα». Δεν αποτελεί επενδυτική "
                 "συμβουλή ή πρόβλεψη.")
    return "\n".join(lines)
