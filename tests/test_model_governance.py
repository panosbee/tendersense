"""Tests: 🧪 Model Governance — calibration/Brier/AUC/usage + challenger."""
from __future__ import annotations

from backend.core.investsense import model_governance as mg
from backend.core.investsense.challenger import (
    challenger_probability,
    train_challenger,
)


def _pred(p: float, outcome: int | None) -> dict:
    return {"probability": p, "outcome": outcome,
            "brier": None if outcome is None else round((p - outcome) ** 2, 4),
            "drivers": ["negative_equity"] if p >= 0.5 else []}


def test_brier_and_skill():
    rows = [_pred(0.8, 1), _pred(0.1, 0), _pred(0.2, 0), _pred(0.9, 1)]
    b = mg.brier_summary(rows)
    assert b["n"] == 4
    assert b["mean_brier"] is not None and b["mean_brier"] < 0.25
    assert b["baseline_brier"] is not None
    assert b["skill_score"] is not None and b["skill_score"] > 0


def test_brier_empty():
    assert mg.brier_summary([])["n"] == 0
    assert mg.brier_summary([])["mean_brier"] is None


def test_calibration_table():
    rows = [_pred(0.05, 0), _pred(0.05, 0), _pred(0.95, 1), _pred(0.95, 1)]
    table = mg.calibration_table(rows)
    assert len(table) == 2
    first = [t for t in table if t["bin"].startswith("0-")][0]
    assert first["n"] == 2 and first["observed_rate"] == 0.0
    last = table[-1]
    assert last["observed_rate"] == 1.0


def test_auc():
    rows = [_pred(0.9, 1), _pred(0.8, 1), _pred(0.2, 0), _pred(0.1, 0)]
    assert mg.auc_score(rows) == 1.0
    assert mg.auc_score([_pred(0.5, None)]) is None


def test_usage():
    rows = [_pred(0.05, None), _pred(0.15, None), _pred(0.6, None)]
    u = mg.model_usage(rows)
    assert u["n"] == 3
    assert u["prob_bands"]["<10%"] == 1
    assert u["top_drivers"][0]["code"] == "negative_equity"


def test_evaluate_not_ready():
    rows = [_pred(0.1, None), _pred(0.2, None)]
    rep = mg.evaluate_predictions(rows, model_spec=mg.model_spec())
    assert rep["calibration_ready"] is False
    assert rep["calibration"] == []
    assert rep["needed_for_calibration"] > 0
    assert rep["spec"]["version"] == mg.MODEL_VERSION
    assert len(rep["spec"]["indicators"]) == 9


def test_challenger_needs_data():
    rows = [_pred(0.3, 0)] * 10
    assert train_challenger(rows, ["negative_equity"]) is None


def test_challenger_trains_with_synthetic():
    rows = []
    for i in range(60):
        hit = i % 2 == 0
        rows.append({"drivers": ["negative_equity", "deep_loss"] if hit
                     else [], "outcome": 1 if hit else 0})
    model = train_challenger(rows, ["negative_equity", "deep_loss"])
    if model is None:  # sklearn missing → graceful
        return
    assert model["n"] == 60
    assert set(model["coefficients"]) == {"negative_equity", "deep_loss"}
    p_hit = challenger_probability(["negative_equity", "deep_loss"], model,
                                   ["negative_equity", "deep_loss"])
    p_miss = challenger_probability([], model,
                                    ["negative_equity", "deep_loss"])
    assert p_hit > p_miss
