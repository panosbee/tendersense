"""📈 Αναμενόμενο Pipeline — invest-native προσομοίωση νέας διεκδίκησης.

ΔΕΝ είναι το bid sim (P(win)/EV/margin του bidder!) — εδώ απαντάμε στην
ερώτηση του ΕΠΕΝΔΥΤΗ: «Αν η εταιρεία διεκδικήσει νέο έργο αξίας X, πόσο
αναμένεται να της ανατεθεί;» Expected award = P(award) × αξία → μελλοντικό
backlog + % επίπτωση στο ιστορικό pipeline. Ίδια formula με /api/simulate/bid
(_p_win — SINGLE SOURCE!) αλλά χωρίς κόστος/περιθώριο bidder.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_SCENARIO_PLAYERS = (2, 4, 6, 8)


def compute(
    *,
    value_eur: float,
    players: int = 4,
    discount_pct: float | None = None,
    p25_pct: float = -15.0,
    p75_pct: float = 10.0,
    median_pct: float = 0.0,
    decayed_eur: float = 0.0,
    n_ref: int | None = None,
    ml: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure: invest-native σεναριολόγιο (testable, χωρίς db!)."""
    from backend.api.simulate import _p_win  # single source (καμία διπλοποίηση!)

    value = float(value_eur or 0.0)
    players = max(1, int(players or 4))
    # ΠΡΟΣΟΧΗ στα semantics: το input discount_pct = «% κάτω από εκτίμηση» →
    # θέση = −discount. ΤΑ ml/market *_pct ΕΙΝΑΙ ΗΔΗ θέση τιμής (p25=−15!).
    if discount_pct is not None:
        price_pos = -float(discount_pct)
        basis = "input"
    elif ml and ml.get("p50_pct") is not None:
        price_pos = float(ml["p50_pct"])
        basis = "ml"
    else:
        price_pos = float(median_pct or 0.0)
        basis = "market"

    p, notes = _p_win(players, price_pos, float(p25_pct), float(p75_pct))
    expected = p * value
    impact = (100.0 * expected / float(decayed_eur)
              if decayed_eur else None)

    scen: list[dict[str, Any]] = []
    for pl in sorted(set(_SCENARIO_PLAYERS) | {players}):
        pp, _ = _p_win(pl, price_pos, float(p25_pct), float(p75_pct))
        scen.append({"players": pl, "p_award": round(pp, 3),
                     "expected_eur": round(pp * value)})

    return {
        "value_eur": round(value),
        "players": players,
        "discount_pct": round(-price_pos, 2),
        "discount_basis": basis,
        "p_award": round(p, 3),
        "expected_eur": round(expected),
        "impact_pct": round(impact, 2) if impact is not None else None,
        "scenarios": scen,
        "benchmarks": {"p25": p25_pct, "median": median_pct,
                       "p75": p75_pct, "n": n_ref},
        "notes": notes,
    }


async def pipeline_sim_for(
    db: Any,
    *,
    value_eur: float,
    cpv: str | None = None,
    players: int = 4,
    discount_pct: float | None = None,
    decayed_eur: float = 0.0,
) -> dict[str, Any]:
    """Φόρτωσε benchmarks (market + ML) και τρέξε compute — fail-safe."""
    base: dict[str, Any] = {"median_pct": 0.0, "p25_pct": -15.0,
                            "p75_pct": 10.0, "n": 0}
    try:
        disc = await db["intel_market"].find_one({"_id": "discounts:overall"})
        if disc:
            base.update({k: disc.get(k) for k in
                         ("median_pct", "p25_pct", "p75_pct", "n")
                         if disc.get(k) is not None})
    except Exception as exc:  # noqa: BLE001
        logger.warning("pipeline_sim base skipped: %s", exc)

    ml: dict[str, Any] | None = None
    if cpv:
        try:
            from backend.core.ml.discount import predict_discount

            ml = await predict_discount(db, cpv=cpv,
                                        budget_eur=value_eur)
        except Exception as exc:  # noqa: BLE001
            logger.warning("pipeline_sim ml skipped: %s", exc)

    return compute(
        value_eur=value_eur, players=players, discount_pct=discount_pct,
        p25_pct=float(base.get("p25_pct") or -15.0),
        p75_pct=float(base.get("p75_pct") or 10.0),
        median_pct=float(base.get("median_pct") or 0.0),
        decayed_eur=decayed_eur, n_ref=base.get("n"), ml=ml,
    )
