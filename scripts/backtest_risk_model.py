"""Model governance backtest — champion vs challenger, calibration, usage.

Τρέχει Offline/χειροκίνητα ή από cron. Αποθηκεύει το report στο
`model_governance_runs` (ιστορικό αποφάσεων/ελέγχων) και τυπώνει σύνοψη.

Fail-honest: με λίγες εκβάσεις το λέει — δεν παράγει ψεύτικη calibration.
"""
import asyncio
from datetime import datetime, timezone

from backend.core.investsense import model_governance as mg
from backend.core.investsense.challenger import save_challenger, train_challenger
from backend.core.investsense.risk_bayes import INDICATORS
from backend.db.mongo import get_db

RUNS = "model_governance_runs"


async def main() -> None:
    db = get_db()
    preds = [p async for p in db["invest_risk_predictions"].find({})]
    resolved = [p for p in preds if p.get("outcome") is not None]
    report = mg.evaluate_predictions(preds, model_spec=mg.model_spec())
    now = datetime.now(timezone.utc)
    report["generated_at"] = now.isoformat()
    report["trigger"] = "manual"

    codes = list(INDICATORS.keys())
    challenger = train_challenger(resolved, codes)
    if challenger:
        await save_challenger(db, challenger)
        champ = report.get("brier") or {}
        report["challenger"] = {
            "trained": True,
            "model": challenger["model"],
            "n": challenger["n"],
            "in_sample_brier": challenger["in_sample_brier"],
            "in_sample_auc": challenger["in_sample_auc"],
        }
        report["comparison"] = {
            "champion_brier": champ.get("mean_brier"),
            "challenger_brier": challenger["in_sample_brier"],
            "champion_auc": report.get("auc"),
            "challenger_auc": challenger["in_sample_auc"],
            "note": ("Challenger in-sample — η σύγκριση γίνεται ουσιαστική "
                     "με out-of-sample περίοδο."),
        }
    else:
        report["challenger"] = {
            "trained": False,
            "reason": (f"n_resolved={len(resolved)} < "
                       f"{mg.MIN_RESOLVED_FOR_CHALLENGER}"),
        }

    await db[RUNS].insert_one({**report, "generated_at_dt": now})
    print("MODEL:", report["model_version"])
    print("PREDICTIONS:", report["n_predictions"],
          "| resolved:", report["n_resolved"],
          "| active:", report["n_active"])
    print("CALIBRATION READY:", report["calibration_ready"],
          "| needed:", report["needed_for_calibration"])
    print("BRIER:", report["brier"], "| AUC:", report["auc"])
    print("USAGE:", report["usage"])
    print("CHALLENGER:", report["challenger"])
    print("SAVED →", RUNS)


asyncio.run(main())
