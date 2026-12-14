"""Portfolio View — risk-adjusted pursuits + presales allocation (InvestSense).

Ο advisor βλέπει ΟΛΕΣ τις ευκαιρίες σε ΕΝΑ ranking με:
  score = value × timing × (1 − concentration_penalty!)
+ concentration clusters (ίδιος φορέας!) + presales allocation advice!
Deterministic, εξηγήσιμο (reasons παντού!) — ΠΟΤΕ μαύρο κουτί.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

DISCLAIMER = ("Deterministic ταξινόμηση από ιστορική περιοδικότητα/λήξεις — "
              "απόφαση προτεραιοποίησης, όχι εγγύηση!")


def score_item(value: float | None, months: float | None,
               dup_count: int) -> dict[str, Any]:
    """Pure: value × timing × (1 − concentration penalty!) — testable!"""
    v = float(value or 0.0)
    m = float(months) if months is not None else 12.0
    timing = max(0.0, 1.0 - (m / 12.0))  # πιο κοντά = πιο ψηλά!
    conc = min(0.3, max(0, dup_count - 1) * 0.1)  # 10% ανά επιπλέον εμφάνιση!
    score = v * (0.25 + 0.75 * timing) * (1.0 - conc)
    reasons = [
        f"αξία €{v:,.0f}" if v else "χωρίς αξία (άγνωστο!)",
        (f"~{round(m, 1)} μήνες (timing {round(timing, 2)})"
         if months is not None else "χωρίς timing"),
    ]
    if conc > 0:
        reasons.append(f"concentration penalty -{round(conc * 100)}% "
                       f"({dup_count} στον ίδιο φορέα!)")
    return {"score": round(score, 2), "timing": round(timing, 3),
            "concentration_penalty": round(conc, 2), "reasons": reasons}


async def portfolio_view(db: Any, user_id: Any, *, months: int = 12,
                         limit: int = 20) -> dict[str, Any]:
    """Ο πίνακας αποφάσεων: ranked pursuits + clusters + presales advice!"""
    from backend.core.agent.future_opportunities import \
        list_future_opportunities

    fo = await list_future_opportunities(user_id, months=months, limit=limit)
    raw_items = fo.get("items") or []
    if not raw_items:
        # ADVISOR fallback: χωρίς catalog profile → ό,τι κινείται στην αγορά!
        raw_items = await _market_recurrence(db, months=months,
                                             limit=limit)
    if not raw_items:
        return {"items": [], "clusters": {}, "advice": [],
                "note": fo.get("note"), "disclaimer": DISCLAIMER}

    auth_counts = Counter(str(i.get("authority") or "?") for i in raw_items)
    ranked: list[dict[str, Any]] = []
    for i in raw_items:
        value = i.get("avg_value_eur") or i.get("contract_budget_eur")
        months_left = (i.get("expected_in_months")
                       or i.get("expires_in_months"))
        auth = str(i.get("authority") or "?")
        s = score_item(value, months_left, auth_counts[auth])
        ranked.append({
            "kind": i.get("kind"), "authority": auth,
            "title": i.get("title"), "cpv6": i.get("cpv6"),
            "expected_in_months": months_left,
            "value_eur": value, "n": i.get("n"),
            "p_publication_basis": i.get("p_publication_basis"),
            **s,
        })
    ranked.sort(key=lambda x: -x["score"])

    clusters = {a: n for a, n in auth_counts.items() if n >= 2}
    advice: list[str] = []
    if ranked:
        top = ranked[0]
        advice.append(
            f"#1 προτεραιότητα: «{str(top.get('title') or top.get('cpv6'))[:60]}» "
            f"(score {top['score']} — {', '.join(top['reasons'])})")
    if clusters:
        worst = max(clusters.items(), key=lambda kv: kv[1])
        advice.append(
            f"⚠️ Concentration: {worst[1]} ευκαιρίες για «{worst[0][:50]}» — "
            f"εξέτασε diversification πριν δεσμεύσεις presales!")
    if len(ranked) >= 2:
        advice.append(
            f"#2: «{str(ranked[1].get('title') or ranked[1].get('cpv6'))[:60]}» "
            f"(score {ranked[1]['score']})")
    return {
        "items": ranked,
        "clusters": clusters,
        "advice": advice,
        "summary": (f"{len(ranked)} pursuits · clusters: {len(clusters)} · "
                    f"top score: {ranked[0]['score'] if ranked else 0}"),
        "note": fo.get("note"),
        "disclaimer": DISCLAIMER,
    }


async def _market_recurrence(db: Any, *, months: int = 12,
                             limit: int = 20) -> list[dict[str, Any]]:
    """Fallback για advisors: top recurrence ΟΛΗΣ της αγοράς (χρονικός!)."""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=int(months * 30.44))
    out: list[dict[str, Any]] = []
    async for d in db["bi_recurring_procurements"].find(
            {"pattern_type": {"$ne": "stream"},
             "next_prediction": {"$gte": now, "$lte": horizon}}).sort(
            "next_prediction", 1).limit(limit):
        next_pred = d.get("next_prediction")
        out.append({
            "kind": "recurrence",
            "authority": d.get("organization_name"),
            "cpv6": d.get("cpv6"),
            "expected_in_months": round(
                (next_pred - now).days / 30.44, 1),
            "avg_value_eur": d.get("avg_cost_eur"),
            "n": d.get("appearances"),
            "p_publication_basis": (
                f"ιστορική περιοδικότητα: {d.get('appearances')} εμφανίσεις"),
        })
    return out
