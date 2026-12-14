"""Tests: discount ML — pure helpers + synthetic train (χωρίς DB/δίκτυο)."""
from __future__ import annotations

import random
from datetime import datetime

from backend.core.ml.discount import (
    MIN_TRAIN_ROWS,
    QUANTILES,
    build_row,
    row_to_features,
    train,
)


def test_build_row_valid() -> None:
    r = build_row("72267000-4", 100000, datetime(2024, 5, 1), 85000)
    assert r is not None
    assert r["cpv2"] == 72 and r["cpv4"] == 7226
    assert r["discount"] == 15.0
    assert r["year"] == 2024 and r["month"] == 5


def test_build_row_guards() -> None:
    assert build_row("72267000", 0, None, 100) is None       # budget 0
    assert build_row("72267000", -5, None, 100) is None      # αρνητικό
    assert build_row("72267000", 100, None, None) is None    # λείπει cost
    assert build_row("72267000", 100, None, "abc") is None   # σκουπίδι
    assert build_row("72267000", 100, None, 10) is None      # >75% outlier
    assert build_row("72267000", 100, None, 200) is None     # <-30% outlier


def test_row_to_features_order() -> None:
    r = build_row("72267000", 100000, datetime(2024, 5, 1), 90000)
    assert r is not None
    feats = row_to_features(r)
    assert len(feats) == 3         # SUBJECT μόνο — ΧΩΡΙΣ year (extrapolation!)
    assert feats[0] == 72.0        # cpv2
    assert feats[1] == 7226.0      # cpv4


def test_features_for_prediction() -> None:
    from backend.core.ml.discount import features_for

    f = features_for("72267000-4", 100000, datetime(2026, 3, 1))
    assert f is not None and len(f) == 3
    assert f[0] == 72.0 and f[1] == 7226.0
    assert f[2] == 5.0             # log10(100000)
    # το year ΔΕΝ επηρεάζει (ίδια features για διαφορετικά when):
    f2 = features_for("72267000-4", 100000, datetime(2030, 7, 1))
    assert f2 == f
    assert features_for("72267000", 0) is None
    assert features_for("72267000", None) is None
    assert features_for("72267000", "abc") is None


def test_train_synthetic_and_quantile_order() -> None:
    random.seed(42)
    rows = []
    base_by_cpv = {72: 10.0, 48: 20.0, 30: 5.0, 45: 0.0}
    for _ in range(900):
        b = 10 ** random.uniform(4, 6)
        cpv2 = random.choice(list(base_by_cpv))
        disc = base_by_cpv[cpv2] + random.uniform(-8, 8)
        cost = b * (1 - disc / 100)
        row = build_row(f"{cpv2}2670", b, None, cost)
        if row:
            rows.append(row)
    rows.sort(key=lambda r: (r["year"], r["month"]))
    out = train(rows)
    assert out["ok"] is True
    m = out["metrics"]
    assert m["n_train"] >= MIN_TRAIN_ROWS
    assert m["quantile_order_ok"] is True
    assert 20.0 <= m["coverage_p25_p75_pct"] <= 80.0
    assert set(out["models"]) == set(QUANTILES)


def test_train_too_few_rows() -> None:
    out = train([{"discount": 5.0, "cpv2": 72, "cpv4": 7226,
                  "budget_log": 5.0, "year": 2024, "month": 1}] * 10)
    assert out["ok"] is False
    assert "λίγα" in out["error"]
