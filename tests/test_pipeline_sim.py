"""Tests: 📈 pipeline_sim — invest-native (expected award, όχι bidder EV!)."""
from __future__ import annotations

import pytest

from backend.core.investsense.pipeline_sim import compute, pipeline_sim_for


def test_compute_basic_median_discount():
    r = compute(value_eur=100_000.0, players=4)
    assert r["p_award"] == 0.35  # 4 παίκτες, θέση 0% → base
    assert r["expected_eur"] == 35_000
    assert r["discount_basis"] == "market"
    assert r["impact_pct"] is None  # χωρίς decayed


def test_compute_discount_raises_p():
    cheap = compute(value_eur=100_000.0, players=4, discount_pct=20.0)
    assert cheap["p_award"] == 0.20  # -20% θέση → adj -0.15
    assert cheap["expected_eur"] == 20_000
    assert cheap["discount_basis"] == "input"


def test_compute_ml_basis_and_impact():
    r = compute(value_eur=200_000.0, players=2,
                decayed_eur=1_000_000.0, ml={"p50_pct": -10.0})
    assert r["discount_basis"] == "ml"
    assert r["discount_pct"] == 10.0  # θέση -10% → «10% κάτω»
    assert r["p_award"] == 0.525  # 0.60 + (-10/10)·0.075
    assert r["expected_eur"] == 105_000
    assert r["impact_pct"] == 10.5


def test_compute_scenarios_include_custom_players():
    r = compute(value_eur=100_000.0, players=5)
    pls = sorted(s["players"] for s in r["scenarios"])
    assert pls == [2, 4, 5, 6, 8]
    for s in r["scenarios"]:
        assert abs(s["expected_eur"] - s["p_award"] * 100_000) <= 60


def test_compute_guards():
    r = compute(value_eur=0.0)
    assert r["expected_eur"] == 0
    assert 0.03 <= r["p_award"] <= 0.95


class _Col:
    async def find_one(self, *a, **k):  # noqa: ANN002, ANN003
        raise RuntimeError("boom")


class _Db(dict):
    pass


@pytest.mark.asyncio
async def test_pipeline_sim_for_fail_safe():
    db = _Db({"intel_market": _Col()})
    r = await pipeline_sim_for(db, value_eur=100_000.0, cpv=None)
    assert r["p_award"] == 0.35  # defaults — ποτέ exception
