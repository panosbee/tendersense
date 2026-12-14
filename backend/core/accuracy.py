"""📏 Public Accuracy & Trust — μετρημένη ακρίβεια, χωρίς marketing.

Aggregate-only (καμία ταυτοποίηση πελατών): Brier στα μοντέλα, P(publication)
με Wilson CI, transition times, matching engagement, coverage. Fail-honest:
όπου το δείγμα δεν αντέχει, το λέμε.
"""
from __future__ import annotations

from datetime import UTC, datetime
from statistics import mean
from typing import Any


async def _risk_model(db: Any) -> dict[str, Any]:
    from backend.core.investsense import model_governance as mg

    preds = [p async for p in db["invest_risk_predictions"].find({})]
    rep = mg.evaluate_predictions(preds)
    b = rep.get("brier") or {}
    return {
        "model": rep.get("model_version"),
        "predictions": rep.get("n_predictions"),
        "resolved": rep.get("n_resolved"),
        "brier": b.get("mean_brier"),
        "baseline_brier": b.get("baseline_brier"),
        "skill_score": b.get("skill_score"),
        "calibration_ready": bool(rep.get("calibration_ready")),
        "needed_for_calibration": rep.get("needed_for_calibration"),
        "calibration": rep.get("calibration") or [],
    }


async def _market_moves(db: Any) -> dict[str, Any]:
    total = await db["market_move_predictions"].count_documents({})
    resolved = await db["market_move_predictions"].count_documents(
        {"outcome": {"$ne": None}})
    rows = await db["market_move_predictions"].find(
        {"outcome": {"$ne": None}}, {"_id": 0, "brier": 1}).to_list(500)
    vals = [float(r["brier"]) for r in rows
            if r.get("brier") is not None]
    return {
        "predictions": int(total),
        "resolved": int(resolved),
        "brier": round(mean(vals), 4) if vals else None,
        "note": ("Early-warning κινήσεων τιμής — επιλύονται αυτόματα με |z|≥2 "
                 "εντός 10 ημερών."),
    }


async def _transitions(db: Any) -> dict[str, Any]:
    from backend.core.agent.transitions import publication_probability

    try:
        pub = await publication_probability()
    except Exception:  # noqa: BLE001
        pub = {"n": 0, "p": None, "note": "Μη διαθέσιμο αυτή τη στιγμή."}
    return {"publication": pub}


async def _matching(db: Any) -> dict[str, Any]:
    counts: dict[str, int] = {}
    try:
        async for r in db["matches"].aggregate([
                {"$group": {"_id": "$user_status", "n": {"$sum": 1}}}]):
            counts[str(r.get("_id") or "new")] = int(r.get("n") or 0)
    except Exception:  # noqa: BLE001
        pass
    total = await db["matches"].count_documents({})
    positive = sum(counts.get(k, 0) for k in
                   ("interested", "drafted", "submitted", "won"))
    negative = sum(counts.get(k, 0) for k in ("dismissed", "lost"))
    engaged = positive + negative
    return {
        "decisions": engaged,
        "positive": positive,
        "negative": negative,
        "acceptance_pct": (round(100.0 * positive / engaged, 1)
                           if engaged else None),
        "note": ("Aggregate από τις αποφάσεις των χρηστών (ενδιαφέρον/draft/"
                 "υποβολή/νίκη vs απόρριψη/ήττα) — ανώνυμα."),
    }


async def _coverage() -> dict[str, Any]:
    from backend.api.public import get_coverage_stats

    try:
        cov = await get_coverage_stats()
        c = cov.get("counts") or {}
        return {
            "tenders": c.get("tenders"),
            "contracts": c.get("kimdis_contracts"),
            "companies": c.get("market_companies"),
            "edges": c.get("market_edges"),
        }
    except Exception:  # noqa: BLE001
        return {}


async def build_accuracy(db: Any) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "risk_model": await _risk_model(db),
        "market_moves": await _market_moves(db),
        "transitions": await _transitions(db),
        "matching": await _matching(db),
        "coverage": await _coverage(),
        "disclaimer": ("Όλα τα νούμερα είναι aggregate από τα δικά μας "
                       "δεδομένα και τις αποφάσεις χρηστών — καμία "
                       "ταυτοποίηση, καμία εικασία. Όπου το δείγμα δεν "
                       "αντέχει, δηλώνεται ρητά."),
    }
