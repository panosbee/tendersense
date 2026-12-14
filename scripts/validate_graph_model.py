"""Validate the active graph model on the next period without refitting."""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from backend.core.graph.labels import FEATURES, TARGET
from backend.core.graph.model import load_active_model, predict_many
from backend.core.graph.rolling import is_complete, production_gate
from backend.db.mongo import get_db


def _dt(value):
    if isinstance(value, datetime):
        return value
    if value:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _metrics(y, score):
    y = np.asarray(y)
    score = np.asarray(score)
    prevalence = float(y.mean()) if len(y) else 0.0
    order = np.argsort(-score)
    k = max(1, int(len(y) * 0.10))
    top = y[order[:k]]
    return {
        "n": int(len(y)),
        "prevalence": round(prevalence, 6),
        "pr_auc": round(float(average_precision_score(y, score)), 6),
        "roc_auc": round(float(roc_auc_score(y, score)), 6),
        "brier": round(float(brier_score_loss(y, np.clip(score, 0, 1))), 6),
        "precision_at_10pct": round(float(top.mean()), 6),
        "lift_at_10pct": round(float(top.mean() / prevalence), 3) if prevalence else None,
    }


async def main() -> None:
    db = get_db()
    active = await load_active_model(db)
    if not active:
        raise SystemExit("no active graph model")
    bundle = active["bundle"]
    labels = [d async for d in db["graph_labels"].find(
        {"target": TARGET, "as_of_year": 2026},
        {"label": 1, "src": 1, "dst": 1, "features": 1})]
    if not labels:
        raise SystemExit("no 2026 labels")
    pair_dates: dict[tuple[str, str], list[datetime]] = defaultdict(list)
    async for e in db["graph_edges"].find(
            {"relation": "AWARDED_CONTRACT_TO",
             "valid_from": {"$gte": datetime(2026, 1, 1, tzinfo=timezone.utc),
                            "$lt": datetime(2027, 1, 1, tzinfo=timezone.utc)}},
            {"src": 1, "dst": 1, "valid_from": 1}):
        when = _dt(e.get("valid_from"))
        if when:
            pair_dates[(e.get("src"), e.get("dst"))].append(when)
    rows = []
    h1 = []
    h2 = []
    max_contract_date = None
    for d in labels:
        dates = pair_dates.get((d.get("src"), d.get("dst")), [])
        when = min(dates) if dates else None
        if when and (max_contract_date is None or when > max_contract_date):
            max_contract_date = when
        h1.append(1 if when and when.month <= 6 else 0)
        h2.append(1 if when and when.month >= 7 else 0)
        rows.append(d.get("features") or {})
    frame = pd.DataFrame(
        [[float(r.get(f, 0.0)) for f in FEATURES] for r in rows],
        columns=list(FEATURES))
    raw = bundle["base"].predict_proba(frame)[:, 1]
    calibrated = np.asarray(predict_many(bundle, rows))
    result = {
        "target": TARGET,
        "model_version": active.get("version"),
        "validation_period": "2026H1",
        "h1": {
            "raw": _metrics(h1, raw),
            "calibrated": _metrics(h1, calibrated),
            "constant": _metrics(
                h1, np.full(len(h1), float(np.mean(h1)))),
        },
        "h2": {
            "raw": _metrics(h2, raw),
            "calibrated": _metrics(h2, calibrated),
            "constant": _metrics(
                h2, np.full(len(h2), float(np.mean(h2)))),
        },
    }
    h1m = result["h1"]["calibrated"]
    gate = {
        "passed": bool(
            h1m["brier"] < result["h1"]["raw"]["brier"]
            and h1m["brier"] < result["h1"]["constant"]["brier"]
            and h1m["pr_auc"] > h1m["prevalence"]
            and (h1m["lift_at_10pct"] or 0) >= 1.5),
        "brier": h1m["brier"],
        "raw_brier": result["h1"]["raw"]["brier"],
        "constant_brier": result["h1"]["constant"]["brier"],
        "pr_auc": h1m["pr_auc"],
        "prevalence": h1m["prevalence"],
        "lift_at_10pct": h1m["lift_at_10pct"],
    }
    h2m = result["h2"]["calibrated"]
    h2_gate = {
        "passed": bool(
            h2m["brier"] < result["h2"]["raw"]["brier"]
            and h2m["brier"] < result["h2"]["constant"]["brier"]
            and h2m["pr_auc"] > h2m["prevalence"]
            and (h2m["lift_at_10pct"] or 0) >= 1.5),
        "brier": h2m["brier"],
        "raw_brier": result["h2"]["raw"]["brier"],
        "constant_brier": result["h2"]["constant"]["brier"],
        "pr_auc": h2m["pr_auc"],
        "prevalence": h2m["prevalence"],
        "lift_at_10pct": h2m["lift_at_10pct"],
    }
    h2_complete = is_complete("2026H2", max_contract_date)
    history = list(active.get("validation_history") or [])
    if not any(h.get("period") == "2026H1" for h in history):
        history.append({"period": "2026H1", "passed": gate["passed"],
                        "brier": gate["brier"], "n": h1m["n"]})
    if h2_complete and h2_gate["passed"]:
        history.append({"period": "2026H2", "passed": True,
                        "brier": h2_gate["brier"], "n": h2m["n"]})
    promotion = production_gate(
        history, current_period="2026H2",
        current_complete=h2_complete, current_passed=h2_gate["passed"])
    result["h2_complete"] = h2_complete
    result["h2_gate"] = h2_gate
    result["validation_history"] = history
    result["production_gate"] = promotion
    result["validation_gate"] = gate
    result["production_ready"] = False
    result["note"] = ("Validation only; 2026H2 is partial. production_ready "
                      "stays false until a full subsequent period passes.")
    await db["ml_models"].update_one(
        {"kind": "graph_contract_link", "version": active.get("version")},
        {"$set": {"validation": result,
                  "validation_history": history,
                  "status": "validated_experimental" if gate["passed"]
                  else "experimental_validation_failed"}})
    await db["graph_label_runs"].insert_one({
        **result, "created_at": datetime.now(timezone.utc),
        "dataset_version": "contract-labels-v1"})
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
