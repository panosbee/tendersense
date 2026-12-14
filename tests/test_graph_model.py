"""Tests for graph link model artifact prediction."""
from __future__ import annotations

import numpy as np

from backend.core.graph.model import predict, predict_many


class _Base:
    def predict_proba(self, rows):
        p = np.clip(rows["a"].to_numpy() / 10.0, 0.0, 1.0)
        return np.column_stack([1 - p, p])


class _Calibrator:
    def predict_proba(self, rows):
        p = np.clip(rows[:, 0] * 0.5, 0.0, 1.0)
        return np.column_stack([1 - p, p])


def _bundle():
    return {"base": _Base(), "calibrator": _Calibrator(),
            "feature_names": ["a", "b"]}


def test_predict_single_and_many():
    bundle = _bundle()
    score = predict(bundle, {"a": 10, "b": 2})
    assert 0.0 <= score <= 1.0
    scores = predict_many(bundle, [{"a": 10}, {"a": 0}])
    assert len(scores) == 2
    assert scores[0] > scores[1]
