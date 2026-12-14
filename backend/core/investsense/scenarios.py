"""Σενάρια & Stress Projections — «τι θα γίνει αν» (adapted από imagination/
quantum μηχανές του Αίολου: η ΛΟΓΙΚΗ των εναλλακτικών μονοπατιών — με αριθμούς!).

Deterministic projections από τα ΔΙΚΑ ΜΑΣ δεδομένα (awards/financials/bayes):
  A) απώλεια μεγαλύτερης ανάθεσης 24μήνου
  B) μόχλευση +1.5x → νέο P(δυσχέρεια) (reuse risk_bayes!)
  C) 12 μήνες χωρίς νέα ανάθεση → νέο P(δυσχέρεια)
  D) διπλασιασμός δραστηριότητας (growth → ανάγκη κεφαλαίου!)
+ 1 LLM narration («τι σημαίνει για σένα», cached 6h, fail-safe!).
Καμία μαύρη μαγεία — κάθε νούμερο ελέγξιμο!
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

# LLM glitch guard: ίδιος χαρακτήρας 15+ συνεχόμενες φορές = degenerate
# output (live: «취취취취…» σε narration σενaρίων!) — ΠΟΤΕ στον χρήστη.
_DEGEN_RX = re.compile(r"(.)\1{15,}")


def _degenerate(text: str | None) -> bool:
    """True αν το κείμενο είναι LLM glitch (pure)."""
    return bool(text and _DEGEN_RX.search(text))

WINDOW_MONTHS = 24

DISCLAIMER = ("Σενάρια = deterministic προβολές πάνω στα διαθέσιμα δεδομένα — "
              "όχι προβλέψεις. Κάθε αριθμός υπολογίζεται, όχι εκτιμάται από LLM.")

_SEVERITY = {"info": "info", "warning": "warning", "stress": "stress"}


def loss_math(backlog_total: float, top_amount: float,
              revenue: float | None) -> dict[str, Any]:
    """Pure: απώλεια top ανάθεσης → νέο backlog + impact %. testable!"""
    after = max(0.0, float(backlog_total or 0) - float(top_amount or 0))
    impact_pct = (float(top_amount or 0) / revenue * 100
                  if revenue and revenue > 0 else None)
    return {"backlog_after_eur": round(after, 2),
            "impact_on_revenue_pct": (round(impact_pct, 1)
                                      if impact_pct is not None else None)}


def growth_math(backlog_total: float, revenue: float | None) -> dict[str, Any]:
    """Pure: διπλασιασμός → νέο ratio + κλάση κεφαλαίου κίνησης."""
    doubled = float(backlog_total or 0) * 2
    ratio = (doubled / revenue) if revenue and revenue > 0 else None
    need = None
    if ratio is not None:
        need = ("υψηλή ανάγκη εγγυητικών/κεφαλαίου κίνησης" if ratio >= 4
                else "αυξημένη ανάγκη χρηματοδότησης" if ratio >= 2
                else "διαχειρίσιμη αύξηση")
    return {"backlog_doubled_eur": round(doubled, 2),
            "ratio_doubled": round(ratio, 2) if ratio is not None else None,
            "capital_label": need}


def probability_delta(base_prob: float, new_prob: float) -> dict[str, Any]:
    """Pure: απόλυτη διαφορά σε ποσοστιαίες μονάδες (pp)."""
    return {"base_pct": round(base_prob * 100, 1),
            "stressed_pct": round(new_prob * 100, 1),
            "delta_pp": round((new_prob - base_prob) * 100, 1)}


def _active_map(rd: dict[str, Any]) -> tuple[dict[str, bool], set[str]]:
    """Από risk_direction → active flags + missing (όπως το risk_bayes!)."""
    from backend.core.investsense.risk_bayes import INDICATORS

    flags = {f.get("code") for f in (rd.get("flags") or [])}
    inputs = rd.get("inputs") or {}
    active = {code: (code in flags) for code in INDICATORS}
    missing: set[str] = set()
    if not inputs.get("has_financials"):
        missing.update({"negative_equity", "deep_loss", "high_leverage",
                        "debt_without_ebitda", "liquidity_gap",
                        "negative_margins"})
    if not inputs.get("awards_total"):
        missing.update({"awards_decline", "no_recent_activity"})
    return active, missing


async def company_scenarios(db: Any, key: str) -> dict[str, Any] | None:
    """4 deterministic σενάρια + νέα P(δυσχέρεια) + narration."""
    from backend.core.investsense.backlog import WINDOW_MONTHS as BL_MONTHS
    from backend.core.investsense.backlog import (backlog_level,
                                                  company_backlog)
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.risk_bayes import compute_probability
    from backend.core.investsense.risk_direction import \
        company_risk_direction

    doc = await get_company(db, key)
    if doc is None:
        return None
    rd = await company_risk_direction(db, key)
    if rd is None:
        return None
    active, missing = _active_map(rd)
    base = compute_probability(active, missing)

    bl = await company_backlog(db, key) or {}
    bl_total = float((bl.get("awards_24m") or {}).get("total_eur") or 0)
    revenue = bl.get("revenue_eur")

    afm = str(doc.get("contractor_afm") or "").strip()
    top_award: dict[str, Any] | None = None
    if len(afm) == 9:
        since = datetime.now(timezone.utc) - timedelta(days=30 * BL_MONTHS)
        top_award = await db["awards"].find_one(
            {"contractor_afm": afm, "issue_date": {"$gte": since}},
            {"subject": 1, "amount_eur": 1, "organization_label": 1},
            sort=[("amount_eur", -1)])

    scenarios: list[dict[str, Any]] = []

    if top_award and top_award.get("amount_eur"):
        top_amt = float(top_award["amount_eur"])
        m = loss_math(bl_total, top_amt, revenue)
        lvl = backlog_level(m["backlog_after_eur"], revenue)
        scenarios.append({
            "id": "loss_top_award",
            "title": "Αν χαθεί η μεγαλύτερη ανάθεση 24μήνου",
            "what": (top_award.get("subject") or "")[:140],
            "numbers": {
                "top_award_eur": round(top_amt, 2),
                "backlog_before_eur": round(bl_total, 2),
                **m,
                "backlog_level_after": lvl["level"],
                "backlog_label_after": lvl["label"],
            },
            "severity": _SEVERITY["warning"],
        })

    stressed = dict(active)
    stressed["high_leverage"] = True
    p_stress = compute_probability(stressed, missing)
    d_stress = probability_delta(base["probability"], p_stress["probability"])
    scenarios.append({
        "id": "leverage_up",
        "title": "Αν η μόχλευση ανέβει στην κρίσιμη ζώνη (ND/EBITDA > 4x)",
        "what": "Stress test ρευστότητας — πώς μεταβάλλεται το ρίσκο.",
        "numbers": d_stress,
        "severity": (_SEVERITY["stress"]
                     if d_stress["delta_pp"] >= 10 else _SEVERITY["warning"]),
        "stressed_probability": p_stress["probability"],
    })

    frozen = dict(active)
    frozen["no_recent_activity"] = True
    frozen["awards_decline"] = True
    p_freeze = compute_probability(frozen, missing)
    d_freeze = probability_delta(base["probability"],
                                 p_freeze["probability"])
    scenarios.append({
        "id": "no_new_awards",
        "title": "Αν περάσουν 12+ μήνες χωρίς νέα ανάθεση",
        "what": "Σενάριο «παγώματος» δραστηριότητας.",
        "numbers": d_freeze,
        "severity": (_SEVERITY["stress"]
                     if d_freeze["delta_pp"] >= 10 else _SEVERITY["warning"]),
        "stressed_probability": p_freeze["probability"],
    })

    g = growth_math(bl_total, revenue)
    scenarios.append({
        "id": "double_up",
        "title": "Αν διπλασιαστεί η δραστηριότητα (αναθέσεις ×2)",
        "what": "Growth σενάριο — τι κεφάλαιο/εγγυητικές θα χρειαστεί.",
        "numbers": g,
        "severity": _SEVERITY["info"],
    })

    narration = await scenarios_narration_llm(
        str(doc.get("name") or ""), scenarios, base["probability"])
    return {
        "company": {"key": doc.get("key"), "name": doc.get("name"),
                    "afm": afm or None},
        "base_probability": base["probability"],
        "base_drivers": [d["code"] for d in (base.get("drivers") or [])],
        "scenarios": scenarios,
        "narration": narration,
        "method": ("deterministic προβολές + risk_bayes· narration: "
                   + ("llm" if narration else "—")),
        "disclaimer": DISCLAIMER,
    }


_SCENARIO_SYSTEM = """Είσαι αναλυτής επενδυτικού κινδύνου στην Ελλάδα.
Σου δίνονται deterministic σενάρια (πραγματικά νούμερα) για μια εταιρεία.
Γράψε 2-3 προτάσεις στα ελληνικά: τι ΣΗΜΑΙΝΕΙ αυτό για όποιον την παρακολουθεί
(π.χ. εντολέας, τράπεζα, ασφαλιστής, επενδυτής) — actionable, χωρίς να
αναλύσεις τα νούμερα ένα-ένα. Μην εφεύρεις δεδομένα. Αν τα σενάρια είναι
αδύναμα (ελλιπή δεδομένα), πες το ρητά."""


async def scenarios_narration_llm(name: str, scenarios: list[dict[str, Any]],
                                  base_prob: float) -> str | None:
    """1 LLM call — «τι σημαίνει», cached 6h, ΠΟΤΕ δεν σπάει."""
    from backend.core.ttl_cache import ttl_get, ttl_set

    ck = f"scenario_narr:{name}:{round(base_prob * 100)}"
    cached = ttl_get(ck)
    if cached is not None and not _degenerate(cached):
        return cached
    lines = [f"ΕΤΑΙΡΕΙΑ: {name}",
             f"Βάση P(δυσχέρεια 12μ): {round(base_prob * 100, 1)}%"]
    for s in scenarios:
        nums = " · ".join(f"{k}={v}" for k, v in (s.get("numbers") or {}).items())
        lines.append(f"- {s['title']}" + (f" [{nums}]" if nums else ""))
    try:
        import asyncio as _asyncio

        from backend.config import get_settings
        from backend.core.ai.llm_client import NO_THINKING, get_llm_client

        client = get_llm_client()
        resp = await _asyncio.wait_for(
            client.chat.completions.create(
                model=get_settings().llm_model_flash,
                messages=[{"role": "system", "content": _SCENARIO_SYSTEM},
                          {"role": "user", "content": "\n".join(lines)}],
                temperature=0.0, max_tokens=400, extra_body=NO_THINKING),
            timeout=30.0)
        text = (resp.choices[0].message.content or "").strip()
        if len(text) < 20 or _degenerate(text):
            return None
        ttl_set(ck, text, 6 * 3600.0)
        return text
    except Exception:  # noqa: BLE001 — ΠΟΤΕ δεν σπάει
        return None
