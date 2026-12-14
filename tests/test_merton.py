"""Tests: 📐 Merton Distance-to-Default (pure, χωρίς DB/δίκτυο)."""
from __future__ import annotations

import math

from backend.core.investsense import merton as m


def test_volatility_needs_min_bars():
    assert m.annualized_volatility([10.0] * 10) is None
    closes = [10 + (i % 3) * 0.1 for i in range(60)]
    vol = m.annualized_volatility(closes)
    assert vol is not None and vol > 0


def test_volatility_flat_is_none():
    assert m.annualized_volatility([10.0] * 60) is None


def test_merton_known_shape():
    out = m.merton_dd(equity_value=100.0, equity_vol=0.4, debt=80.0,
                      risk_free=0.03, horizon=1.0)
    assert out is not None
    assert out["asset_value"] > out["equity_value"]
    assert out["distance_to_default"] > 0
    assert 0 <= out["probability_of_default"] < 0.5
    assert math.isfinite(out["asset_vol"])


def test_merton_more_debt_means_lower_dd():
    low = m.merton_dd(100.0, 0.4, 40.0)
    high = m.merton_dd(100.0, 0.4, 95.0)
    assert low and high
    assert high["distance_to_default"] < low["distance_to_default"]
    assert high["probability_of_default"] > low["probability_of_default"]


def test_merton_invalid_inputs():
    assert m.merton_dd(0, 0.4, 80) is None
    assert m.merton_dd(100, 0, 80) is None
    assert m.merton_dd(100, 0.4, 0) is None


def test_wrapper_reasons():
    varied_pre = [10 + (i % 7) * 0.15 for i in range(60)]
    r = m.merton_from_market(None, 1000, [10.0] * 60, 50.0)
    assert not r["available"] and "τιμή" in r["reason"]
    r = m.merton_from_market(10.0, None, [10.0] * 60, 50.0)
    assert not r["available"] and "shares" in r["reason"]
    r = m.merton_from_market(10.0, 1000, [], 50.0)
    assert not r["available"] and "bars" in r["reason"]
    r = m.merton_from_market(10.0, 1000, varied_pre, None)
    assert not r["available"] and "debt" in r["reason"]
    varied = [10 + (i % 7) * 0.15 for i in range(60)]
    r = m.merton_from_market(10.0, 1000, varied, 5000.0)
    assert r["available"] is True
    assert r["note"].startswith("Risk-neutral")
