"""Risk Direction Engine (V2 §58) — κατεύθυνση κινδύνου με ΕΞΗΓΗΣΕΙΣ.

Φιλοσοφία V2: ΠΟΤΕ opaque score — κάθε επίπεδο συνοδεύεται από τα flags που
το προκάλεσαν, με τιμές. Deterministic rules πάνω σε υπάρχοντα δεδομένα
(financials ΓΕΜΗ, συμβάσεις ΔΙΑΥΓΕΙΑ, surety, sanctions FISMA).

Επίπεδα: material_deterioration | deteriorating | stable | improving |
insufficient (abstention — όταν δεν υπάρχει καθόλου βάση).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

LEVEL_LABELS = {
    "material_deterioration": "Σοβαρή επιδείνωση",
    "deteriorating": "Επιδεινούμενη",
    "stable": "Σταθερή",
    "improving": "Βελτιούμενη",
    "insufficient": "Ανεπαρκή δεδομένα",
}

DISCLAIMER = ("Εκτίμηση κατεύθυνσης βάσει διαθέσιμων δημόσιων δεδομένων — "
              "ΔΕΝ αποτελεί πιστοληπτική αξιολόγηση ή επενδυτική σύσταση.")


def _eur(v: Any) -> str:
    try:
        return f"{float(v):,.0f}€"
    except (TypeError, ValueError):
        return str(v)


def direction_from_evidence(ev: dict[str, Any]) -> dict[str, Any]:
    """Καθαρή συνάρτηση: evidence → {level, flags, score} (χωρίς IO, testable)."""
    flags: list[dict[str, Any]] = []

    def f(code: str, label: str, severity: int,
          display: str | None = None) -> None:
        flags.append({"code": code, "label": label,
                      "severity": severity, "display": display})

    inc = ev.get("income") or {}
    bal = ev.get("balance") or {}
    ratios = ev.get("ratio_values") or {}
    revenue = inc.get("revenue")
    net_income = inc.get("net_income")
    equity = bal.get("equity")
    ebitda = inc.get("ebitda")

    if ev.get("has_financials"):
        if equity is not None and float(equity) < 0:
            f("negative_equity", "Αρνητικά ίδια κεφάλαια", -3, _eur(equity))
        if (net_income is not None and revenue and float(revenue) > 0
                and float(net_income) < 0
                and abs(float(net_income)) > 0.5 * float(revenue)):
            f("deep_loss", "Ζημιά > 50% του κύκλου εργασιών", -3,
              _eur(net_income))
        nd_eb = ratios.get("net_debt_ebitda")
        if nd_eb is not None:
            if float(nd_eb) > 4:
                f("high_leverage", "Net debt/EBITDA > 4x", -2,
                  f"{float(nd_eb):.2f}x")
            elif float(nd_eb) < 2:
                f("low_leverage", "Net debt/EBITDA < 2x", +1,
                  f"{float(nd_eb):.2f}x")
        elif (bal.get("total_debt") or 0) and (ebitda is None
                                               or float(ebitda) <= 0):
            f("debt_without_ebitda", "Χρέος χωρίς κάλυψη EBITDA", -2,
              _eur(bal.get("total_debt")))
        cr = ratios.get("current_ratio")
        if cr is not None:
            if float(cr) < 1:
                f("liquidity_gap", "Current ratio < 1", -2,
                  f"{float(cr):.2f}")
            elif float(cr) > 1.5:
                f("strong_liquidity", "Current ratio > 1.5", +1,
                  f"{float(cr):.2f}")
        nm = ratios.get("net_margin")
        if nm is not None:
            if float(nm) < -0.10:
                f("negative_margins", "Καθαρό περιθώριο < -10%", -1,
                  f"{float(nm) * 100:.1f}%")
            elif float(nm) > 0.05:
                f("positive_profit", "Καθαρό περιθώριο > 5%", +1,
                  f"{float(nm) * 100:.1f}%")
        if (net_income is not None and float(net_income) < 0
                and not any(x["code"] == "deep_loss" for x in flags)):
            f("losses", "Ζημιογόνος χρήση", -1, _eur(net_income))

    aw12 = int(ev.get("awards_12m") or 0)
    aw_prev = int(ev.get("awards_prev_12m") or 0)
    if aw_prev >= 4:
        if aw12 <= aw_prev * 0.5:
            f("awards_decline",
              f"Δημόσιες συμβάσεις μειώθηκαν ({aw_prev}→{aw12} σε 12μ)", -2)
        elif aw12 >= aw_prev * 1.5:
            f("awards_growth",
              f"Δημόσιες συμβάσεις αυξήθηκαν ({aw_prev}→{aw12} σε 12μ)", +1)
    if (ev.get("contractor_role") and (ev.get("awards_total") or 0) > 0
            and aw12 == 0
            and int(ev.get("months_since_last_award") or 0) >= 18):
        f("no_recent_activity", "Καμία νέα ανάθεση 18+ μήνες", -1)

    g = ev.get("guarantee_eur")
    if g and revenue and float(revenue) > 0 and float(g) > 2 * float(revenue):
        f("guarantee_overhang", "Εγγυήσεις > 2× κύκλος εργασιών", -1, _eur(g))

    sanctions = ev.get("sanctions") or []
    if sanctions:
        top = sanctions[0]
        f("sanctions_hit",
          f"Πιθανό ταίριασμα κυρώσεων: {str(top.get('name') or '')[:60]}",
          -3, f"{top.get('score')}%")

    score = sum(x["severity"] for x in flags)
    # Αποχή με λεπτά δεδομένα: 2 συμβάσεις + 1 σήμα ΔΕΝ είναι «κατεύθυνση»!
    has_any = bool(ev.get("has_financials") or sanctions
                   or int(ev.get("awards_total") or 0) >= 3
                   or int(ev.get("signals_count") or 0) >= 3)
    if not has_any:
        level = "insufficient"
    elif any(x["severity"] <= -3 for x in flags) or score <= -5:
        level = "material_deterioration"
    elif score <= -2:
        level = "deteriorating"
    elif score >= 2:
        level = "improving"
    else:
        level = "stable"
    return {"level": level, "level_label": LEVEL_LABELS[level],
            "score": score, "flags": sorted(flags, key=lambda x: x["severity"]),
            "disclaimer": DISCLAIMER}


async def company_risk_direction(db: Any, key: str) -> dict[str, Any] | None:
    """Evidence από ΟΛΕΣ τις πηγές → κατεύθυνση + flags. None αν δεν υπάρχει."""
    from backend.core.investsense.companies import get_company

    doc = await get_company(db, key)
    if doc is None and len(str(key)) == 9:
        doc = await db["invest_companies"].find_one(
            {"contractor_afm": str(key)})
    if doc is None and len(str(key)) == 9:
        market = await db["market_companies"].find_one(
            {"vat": str(key)},
            {"vat": 1, "name": 1, "gemi": 1, "cpv2": 1,
             "n_contracts": 1, "decayed_eur": 1})
        if market:
            doc = {
                **market,
                "key": str(key),
                "contractor_afm": str(key),
                "roles": {"contractor": 1} if market.get("n_contracts") else {},
            }
    if doc is None:
        return None
    afm = str(doc.get("contractor_afm") or "").strip()
    roles = doc.get("roles") or {}
    ev: dict[str, Any] = {
        "contractor_role": bool(roles.get("contractor")),
        "signals_count": int(doc.get("signals_count") or 0),
    }
    fin = None
    if len(afm) == 9:
        fin = await db["invest_financials"].find_one(
            {"afm": afm}, sort=[("year", -1)])
    if fin:
        st = fin.get("statements") or {}
        ev["has_financials"] = True
        ev["income"] = st.get("income") or {}
        ev["balance"] = st.get("balance") or {}
        ev["ratio_values"] = {
            k: (v or {}).get("value")
            for k, v in (fin.get("ratios") or {}).items() if isinstance(v, dict)}
    now = datetime.now(timezone.utc)
    if len(afm) == 9:
        t12 = now - timedelta(days=365)
        t24 = now - timedelta(days=730)
        base_q = {"contractor_afm": afm}
        ev["awards_total"] = int(await db["awards"].count_documents(base_q))
        ev["awards_12m"] = int(await db["awards"].count_documents(
            {**base_q, "issue_date": {"$gte": t12}}))
        ev["awards_prev_12m"] = int(await db["awards"].count_documents(
            {**base_q, "issue_date": {"$gte": t24, "$lt": t12}}))
        last = await db["awards"].find_one(
            base_q, {"issue_date": 1}, sort=[("issue_date", -1)])
        if last and last.get("issue_date"):
            d = last["issue_date"]
            if getattr(d, "tzinfo", None) is None:
                d = d.replace(tzinfo=timezone.utc)
            ev["months_since_last_award"] = int((now - d).days / 30)
        g = await db["invest_surety_opportunities"].find_one(
            {"contractor_afm": afm}, {"guarantee_eur": 1})
        if g:
            ev["guarantee_eur"] = g.get("guarantee_eur")
    try:
        from backend.core.investsense.sanctions import screen_name

        hits = await screen_name(db, str(doc.get("name") or ""), limit=3)
        strong = [h for h in (hits or [])
                  if float(h.get("score") or 0) >= 90]
        if strong:
            ev["sanctions"] = strong
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει
        pass

    out = direction_from_evidence(ev)
    out["company"] = {"key": doc.get("key"), "name": doc.get("name"),
                      "afm": afm or None}
    out["inputs"] = {
        "has_financials": bool(ev.get("has_financials")),
        "financials_year": (fin or {}).get("year"),
        "awards_total": ev.get("awards_total"),
        "awards_12m": ev.get("awards_12m"),
        "signals_count": ev.get("signals_count"),
    }
    return out
