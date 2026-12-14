"""📊 Comparables Engine — «πόσο αξίζει η Χ σε σχέση με τις Υ, Ζ;»

Deterministic, evidence-first:
- Ομοιότητα: ίδιος CPV2 κλάδος + μέγεθος (decayed_eur) + ρυθμός ανάπτυξης.
- Λειτουργικά benchmarks: revenue, EBITDA margin, net margin, growth.
- EV multiples (EV/EBITDA, EV/Revenue, P/E) ΜΟΝΟ όπου υπάρχει market cap
  (εισηγμένες με shares+τιμή) — ΠΟΤΕ εφευρημένο EV για μη εισηγμένες.
- Fail-honest: coverage (πόσα έχουν financials) + «δεν έχουμε αρκετά».

Καμία επενδυτική σύσταση — benchmarks για ανάλυση.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from statistics import median
from typing import Any

MIN_COMPS = 3
MAX_COMPS = 8
SIZE_BAND = 4.0  # decayed_eur εντός 1/4x–4x


def size_similarity(a: float, b: float) -> float:
    """0..1 — όσο πιο κοντά τα μεγέθη, τόσο πιο όμοια (log scale)."""
    if not a or not b or a <= 0 or b <= 0:
        return 0.0
    ratio = max(a, b) / min(a, b)
    if ratio >= SIZE_BAND:
        return 0.0
    return round(1.0 - math.log(ratio) / math.log(SIZE_BAND), 4)


def similarity_score(base: dict[str, Any], cand: dict[str, Any]) -> float:
    """CPV2 (0.5) + μέγεθος (0.3) + ανάπτυξη (0.2)."""
    score = 0.0
    if base.get("cpv2") and base.get("cpv2") == cand.get("cpv2"):
        score += 0.5
    score += 0.3 * size_similarity(
        float(base.get("decayed_eur") or 0),
        float(cand.get("decayed_eur") or 0))
    bg = base.get("growth_pct")
    cg = cand.get("growth_pct")
    if bg is not None and cg is not None:
        score += 0.2 * max(0.0, 1.0 - abs(float(bg) - float(cg)) / 100.0)
    return round(score, 4)


def _percentile(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 4)
    return round(s[f] + (s[c] - s[f]) * (k - f), 4)


def multiples_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Median/P25/P75 των διαθέσιμων multiples + coverage."""
    ev_ebitda = [r["ev_ebitda"] for r in rows
                 if r.get("ev_ebitda") is not None and r["ev_ebitda"] > 0]
    ev_rev = [r["ev_revenue"] for r in rows
              if r.get("ev_revenue") is not None and r["ev_revenue"] > 0]
    pe = [r["pe"] for r in rows
          if r.get("pe") is not None and r["pe"] > 0]

    def _stats(vals: list[float]) -> dict[str, Any]:
        if not vals:
            return {"n": 0, "median": None, "p25": None, "p75": None}
        return {"n": len(vals), "median": round(median(vals), 2),
                "p25": _percentile(vals, 0.25),
                "p75": _percentile(vals, 0.75)}

    return {
        "ev_ebitda": _stats(ev_ebitda),
        "ev_revenue": _stats(ev_rev),
        "pe": _stats(pe),
        "note": ("EV multiples μόνο από εισηγμένες με market cap· οι "
                 "υπόλοιπες συγκρίνονται σε λειτουργικά μεγέθη "
                 "(margin/growth)."),
    }


def operating_benchmarks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Λειτουργικά benchmarks (margins/growth) για ό,τι έχουμε."""
    def _vals(key: str) -> list[float]:
        return [float(r[key]) for r in rows
                if r.get(key) is not None and math.isfinite(float(r[key]))]

    out: dict[str, Any] = {}
    for key, label in (
        ("revenue", "revenue"),
        ("ebitda_margin_pct", "EBITDA margin %"),
        ("net_margin_pct", "Net margin %"),
        ("growth_pct", "growth % (δημόσιες συμβάσεις)"),
        ("n_contracts", "συμβάσεις"),
    ):
        vals = _vals(key)
        if vals:
            out[key] = {"n": len(vals), "median": round(median(vals), 2),
                        "p25": _percentile(vals, 0.25),
                        "p75": _percentile(vals, 0.75), "label": label}
    return out


def _margins(fin: dict[str, Any] | None) -> dict[str, Any]:
    if not fin:
        return {}
    inc = (fin.get("statements") or {}).get("income") or {}
    rev = inc.get("revenue")
    ebitda = inc.get("ebitda")
    ni = inc.get("net_income")
    out: dict[str, Any] = {"revenue": rev}
    if rev and ebitda is not None:
        out["ebitda_margin_pct"] = round(100.0 * ebitda / rev, 2)
    if rev and ni is not None:
        out["net_margin_pct"] = round(100.0 * ni / rev, 2)
    return out


def company_metrics(row: dict[str, Any],
                    fin: dict[str, Any] | None,
                    *, market_cap: float | None = None) -> dict[str, Any]:
    """Ένα comparable: λειτουργικά + (αν εισηγμένη) EV multiples."""
    out = {
        "vat": row.get("vat"),
        "name": row.get("name"),
        "cpv2_name": row.get("cpv2_name"),
        "decayed_eur": row.get("decayed_eur"),
        "n_contracts": row.get("n_contracts"),
        "n_orgs": row.get("n_orgs"),
        "growth_pct": row.get("growth_pct"),
        "pagerank": row.get("pagerank"),
        "financial_year": (fin or {}).get("year"),
    }
    out.update(_margins(fin))
    bal = ((fin or {}).get("statements") or {}).get("balance") or {}
    inc = ((fin or {}).get("statements") or {}).get("income") or {}
    debt = bal.get("total_debt")
    cash = bal.get("cash")
    ebitda = inc.get("ebitda")
    ni = inc.get("net_income")
    if market_cap and market_cap > 0:
        out["market_cap"] = round(market_cap, 2)
        net_debt = (float(debt) - float(cash)) if (
            debt is not None and cash is not None) else None
        ev = market_cap + (net_debt if net_debt is not None else 0)
        out["enterprise_value"] = round(ev, 2)
        if ebitda and ebitda > 0:
            out["ev_ebitda"] = round(ev / ebitda, 2)
        if out.get("revenue"):
            out["ev_revenue"] = round(ev / float(out["revenue"]), 2)
        if ni and ni > 0:
            out["pe"] = round(market_cap / ni, 2)
    return out


async def find_comparables(db: Any, vat: str, *,
                           limit: int = MAX_COMPS) -> dict[str, Any]:
    """ΑΦΜ → παρόμοιες εταιρείες + benchmarks (fail-honest coverage)."""
    from backend.core.investsense.merton import merton_for_company
    from backend.core.market.prices import load_listing

    base = await db["market_companies"].find_one(
        {"vat": str(vat)}, {"_id": 0})
    if not base:
        return {"available": False, "reason": "Η εταιρεία δεν είναι στον γράφο",
                "vat": vat}
    cpv2 = base.get("cpv2")
    size = float(base.get("decayed_eur") or 0)
    q: dict[str, Any] = {"vat": {"$ne": str(vat)}}
    if cpv2:
        q["cpv2"] = cpv2
    if size > 0:
        q["decayed_eur"] = {"$gte": size / SIZE_BAND,
                            "$lte": size * SIZE_BAND}
    cands = [c async for c in db["market_companies"].find(
        q, {"_id": 0}).sort("decayed_eur", -1).limit(80)]
    scored = [(similarity_score(base, c), c) for c in cands]
    scored = [s for s in scored if s[0] > 0]
    scored.sort(key=lambda t: -t[0])
    picked = scored[:limit]

    listing = {r.get("afm"): r for r in load_listing()}
    vats = [str(vat)] + [str(c.get("vat")) for _, c in picked]
    fins = {f.get("afm"): f async for f in db["invest_financials"].find(
        {"afm": {"$in": vats}}, {"_id": 0})}

    def _mcap(c: dict[str, Any]) -> float | None:
        row = listing.get(str(c.get("vat"))) or {}
        shares = row.get("shares")
        quote = None
        return None

    # Quotes για εισηγμένες
    quotes = {q.get("afm"): q async for q in db["market_quotes"].find(
        {"afm": {"$in": vats}}, {"_id": 0})}

    def _market_cap(c: dict[str, Any]) -> float | None:
        row = listing.get(str(c.get("vat"))) or {}
        shares = row.get("shares")
        quote = quotes.get(str(c.get("vat"))) or {}
        price = quote.get("last_close")
        if shares and price:
            return float(shares) * float(price)
        return None

    base_out = company_metrics(base, fins.get(str(vat)),
                               market_cap=_market_cap(base))
    comp_rows: list[dict[str, Any]] = []
    for score, c in picked:
        m = company_metrics(c, fins.get(str(c.get("vat"))),
                            market_cap=_market_cap(c))
        m["similarity"] = score
        comp_rows.append(m)

    have_fin = sum(1 for r in comp_rows if r.get("revenue") is not None)
    return {
        "available": True,
        "vat": str(vat),
        "base": base_out,
        "comparables": comp_rows,
        "n": len(comp_rows),
        "financials_coverage": {
            "with_revenue": have_fin, "of": len(comp_rows),
            "note": ("«Δεν έχουμε αρκετά financials» όπου coverage < 50% — "
                     "τα λειτουργικά benchmarks είναι τότε ενδεικτικά."),
        },
        "multiples": multiples_summary(comp_rows),
        "benchmarks": operating_benchmarks(comp_rows),
        "reliable": have_fin >= MIN_COMPS,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": ("Comparables από δημόσια δεδομένα — όχι αποτίμηση "
                       "ή επενδυτική σύσταση."),
    }
