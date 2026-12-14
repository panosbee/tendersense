"""Win Simulator — τι-εάν σενάρια πάνω στο Indicative μοντέλο.

ΚΑΝΟΝΕΣ (production):
1. Οι επιδράσεις που ποσοτικοποιούμε είναι ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΕΣ:
   - έκπτωση τιμής → μειώνει το περιθώριο (οικονομικά)
   - πιστοποίηση → αφαιρεί blocker / ανεβάζει readiness → μπορεί να
     ξεκλειδώσει το EV (eligibility)
   - κοινοπραξία → μοιράζει το περιθώριο
2. Ό,τι ΔΕΝ μπορούμε να ποσοτικοποιήσουμε (επίδραση τιμής στο P(νίκης),
   τεχνική βαθμολογία, χρόνος παράδοσης) δηλώνεται ΡΗΤΑ ως «χρειάζεται
   δεδομένα» — ΔΕΝ εφευρίσκουμε συντελεστές.
3. Το P(νίκης) μένει ίδιο σε κάθε σενάριο μέχρι να βαθμονομηθεί με
   πραγματικά αποτελέσματα — το λέμε.
"""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.agent.opportunity_twin import build_opportunity_twin
from backend.core.agent.opportunity_value import compute_indicative_ev


def _posterior_from_p_win(p_win: dict[str, Any] | None) -> dict[str, float] | None:
    if not p_win or p_win.get("value") is None:
        return None
    return {
        "mean": float(p_win["value"]),
        "ci95_low": float(p_win.get("ci95_low") or 0.0),
        "ci95_high": float(p_win.get("ci95_high") or 1.0),
    }


async def simulate_win_scenarios(
    user_id: ObjectId,
    tender_id: ObjectId,
    *,
    price_discount_pct: float = 0.0,
    add_certification: bool = False,
    partner: bool = False,
    delivery_days: int | None = None,
) -> dict[str, Any]:
    twin = await build_opportunity_twin(user_id, tender_id)
    if "error" in twin:
        return twin

    from backend.db.mongo import get_db

    compliance = await get_db().agent_reports.find_one(
        {"tender_id": tender_id, "kind": "compliance_matrix", "user_id": user_id},
        {"payload": 1},
    )
    compliance_rows = ((compliance.get("payload") or {}).get("rows") or []) if compliance else []

    iv = twin.get("indicative_opportunity_value") or {}
    economics = iv.get("economics")
    baseline_ev = iv.get("expected_value_eur") or {}
    median = (twin.get("estimated_value_range") or {}).get("median")
    if not economics or not median:
        return {"error": "Δεν υπάρχουν αρκετά δεδομένα για προσομοίωση"}

    # ── Baseline ──
    scenarios: list[dict[str, Any]] = [{
        "name": "Βάση (τωρινό σενάριο)",
        "params": {},
        "economics": economics,
        "eligibility": iv.get("eligibility"),
        "ev": baseline_ev,
    }]

    margin_pct = economics["margin_pct"]

    # ── 1. Έκπτωση τιμής ──
    if price_discount_pct > 0:
        d = max(0.0, min(float(price_discount_pct), margin_pct))
        new_margin = max(0.0, margin_pct - d)
        new_econ = _recompute_economics(median, economics, new_margin)
        new_ev = compute_indicative_ev(
            p_publication=1.0,
            eligibility_status=iv["eligibility"]["status"],
            p_win_posterior=_posterior_from_p_win(iv.get("p_win")),
            economics=new_econ,
        )
        scenarios.append({
            "name": f"Έκπτωση τιμής {d:g}%",
            "params": {"price_discount_pct": d},
            "economics": new_econ,
            "eligibility": iv.get("eligibility"),
            "ev": new_ev,
            "note": (
                "Η έκπτωση μειώνει το περιθώριο (μετρήσιμο). Η πιθανή ΑΥΞΗΣΗ της "
                "P(νίκης) από χαμηλότερη τιμή ΔΕΝ ποσοτικοποιείται ακόμα — "
                "χρειάζεται δεδομένα ανταγωνισμού από τον σφόνδυλο (τιμές "
                "νικητών ανά οικογένεια CPV)."
            ),
        })

    # ── 2. Πιστοποίηση ──
    if add_certification:
        new_blockers = [b for b in twin.get("blockers") or [] if b.get("kind") != "no_certifications"]
        new_eligibility = _eligibility_without_cert_blocker(compliance_rows, new_blockers)
        new_ev = compute_indicative_ev(
            p_publication=1.0,
            eligibility_status=new_eligibility["status"],
            p_win_posterior=_posterior_from_p_win(iv.get("p_win")),
            economics=economics,
        )
        scenarios.append({
            "name": "Απόκτηση πιστοποίησης",
            "params": {"add_certification": True},
            "economics": economics,
            "eligibility": new_eligibility,
            "ev": new_ev,
            "note": (
                "Η πιστοποίηση αφαιρεί τον blocker 'no_certifications' και "
                "ανεβάζει το readiness +10% (ντετερμινιστικό). Αν ξεκλείδωσε "
                "την επιλεξιμότητα, το EV αρχίζει να υπολογίζεται."
            ),
        })

    # ── 3. Κοινοπραξία ──
    if partner:
        new_margin = margin_pct * 0.6
        new_econ = _recompute_economics(median, economics, new_margin)
        new_ev = compute_indicative_ev(
            p_publication=1.0,
            eligibility_status=iv["eligibility"]["status"],
            p_win_posterior=_posterior_from_p_win(iv.get("p_win")),
            economics=new_econ,
        )
        scenarios.append({
            "name": "Κοινοπραξία (60/40)",
            "params": {"partner": True},
            "economics": new_econ,
            "eligibility": iv.get("eligibility"),
            "ev": new_ev,
            "note": (
                "Η κοινοπραξία μοιράζει το περιθώριο (μετρήσιμο: 60% για σένα). "
                "Η πιθανή ΑΥΞΗΣΗ της P(νίκης) από καλύτερη τεχνική κάλυψη ΔΕΝ "
                "ποσοτικοποιείται ακόμα — χρειάζεται δεδομένα από τον σφόνδυλο."
            ),
        })

    # ── 4. Χρόνος παράδοσης ──
    if delivery_days is not None:
        scenarios.append({
            "name": f"Παράδοση σε {delivery_days} μέρες",
            "params": {"delivery_days": delivery_days},
            "economics": economics,
            "eligibility": iv.get("eligibility"),
            "ev": baseline_ev,
            "note": (
                "Ο χρόνος παράδοσης επηρεάζει την αξιολόγηση όταν υπάρχει σχετικό "
                "κριτήριο στη διακήρυξη (έλεγξε το compliance matrix). Δεν έχουμε "
                "ακόμα μετρημένη σχέση 'χρόνος → βαθμολογία' — δηλώνεται ρητά."
            ),
        })

    commentary = await _llm_scenario_commentary(scenarios)

    return {
        "tender_id": str(tender_id),
        "baseline": baseline_ev,
        "scenarios": scenarios,
        "commentary": commentary,
        "p_win_unchanged_note": (
            "Το P(νίκης) κρατιέται ΣΤΑΘΕΡΟ σε όλα τα σενάρια: η βαθμονόμηση της "
            "επίδρασης τιμής/τεχνικής στο P(νίκης) έρχεται με πραγματικά "
            "αποτελέσματα από τον σφόνδυλο. Μέχρι τότε: μόνο τα οικονομικά και "
            "η επιλεξιμότητα αλλάζουν μετρήσιμα."
        ),
    }


async def _llm_scenario_commentary(scenarios: list[dict[str, Any]]) -> str:
    """LLM ερμηνεία των ΝΤΕΤΕΡΜΙΝΙΣΤΙΚΩΝ σεναρίων — 3-5 γραμμές + σύσταση.

    Ο κανόνας: το LLM σχολιάζει ΜΟΝΟ τους μετρήσιμους αριθμούς που του
    δίνουμε — απαγορεύεται να εφεύρει επιδράσεις στο P(νίκης). Αν δεν
    απαντήσει: σιωπή (η ερμηνεία είναι bonus, όχι προϋπόθεση).
    """
    import json as _json

    from backend.config import get_settings
    from backend.core.ai.llm_client import NO_THINKING, get_llm_client

    compact = []
    for s in scenarios:
        ev = s.get("ev") or {}
        compact.append({
            "name": s["name"],
            "margin_pct": (s.get("economics") or {}).get("margin_pct"),
            "eligibility": (s.get("eligibility") or {}).get("status"),
            "ev_eur": ev.get("value_eur"),
            "note": (s.get("note") or ev.get("note") or "")[:160],
        })
    payload = _json.dumps(compact, ensure_ascii=False, default=str)

    prompt = (
        "Είσαι ο αναλυτής προσφορών του TenderSense. Τα παρακάτω είναι τα "
        "ντετερμινιστικά σενάρια ενός χρήστη (τι-εάν):\n"
        f"{payload}\n\n"
        "Γράψε 3-5 γραμμές ΣΤΑ ΕΛΛΗΝΙΚΑ: (1) τι αλλάζει μετρήσιμα μεταξύ των "
        "σεναρίων, (2) ποιο σενάριο είναι το πιο συνετό και ΓΙΑΤΙ, (3) μία "
        "πρακτική επόμενη κίνηση. ΚΡΙΣΙΜΟΣ ΚΑΝΟΝΑΣ: ΜΗΝ αναφέρεις αλλαγές "
        "στην πιθανότητα νίκης — μένει σταθερή σε όλα τα σενάρια (βαθμονομείται "
        "με δεδομένα αργότερα). Αν κάτι δεν ξέρεις, μην το πεις. Απάντησε ΜΟΝΟ "
        "με το κείμενο — χωρίς τίτλους, χωρίς markdown."
    )
    try:
        client = get_llm_client()
        resp = await client.chat.completions.create(
            model=get_settings().llm_model_reasoner,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.4,
            max_tokens=450,
            extra_body=NO_THINKING,
        )
        text = (resp.choices[0].message.content or "").strip()
        return text[:800]
    except Exception as exc:  # noqa: BLE001
        logger.warning("simulator commentary failed: {}", exc)
        return ""


def _recompute_economics(median: float, base: dict[str, Any], new_margin: float) -> dict[str, Any]:
    margin_set = base.get("margin_user_set", False)
    out = {
        "margin_pct": round(new_margin, 2),
        "margin_user_set": margin_set,
        "gross_profit_eur": round(median * new_margin / 100.0, 2),
        "bid_cost": base.get("bid_cost"),
        "execution_risk": base.get("execution_risk"),
        "financing_cost": base.get("financing_cost"),
        "scenario_adjusted": True,
    }
    return out


def _eligibility_without_cert_blocker(
    compliance_rows: list[dict[str, Any]],
    blockers_after: list[dict[str, str]],
) -> dict[str, Any]:
    from backend.core.agent.opportunity_value import classify_eligibility

    # Διατηρούμε μόνο τα non-cert blockers
    remaining = [b for b in blockers_after if b.get("kind") != "no_certifications"]
    if not remaining and not any(
        str(r.get("status", "")).lower() in ("gap", "fail", "missing") for r in compliance_rows
    ):
        return {"status": "eligible", "reasons": [], "basis": "scenario: πιστοποίηση αποκτήθηκε"}
    return classify_eligibility(remaining, compliance_rows)
