"""Tests: 📈 ΧΑΑ prices — pure metrics (z-score, μεταβολές) + listing seed."""
from __future__ import annotations

import pytest

from backend.core.market.prices import compute_metrics, load_listing


def test_compute_metrics_rising():
    m = compute_metrics([10.0, 10.1] * 10 + [12.0])
    assert m["last_close"] == 12.0
    assert m["pct_1d"] is not None and m["pct_1d"] > 0
    assert m["pct_20d"] is not None and m["pct_20d"] > 15
    assert m["z20"] is not None and m["z20"] > 0


def test_compute_metrics_flat_zero_sd():
    m = compute_metrics([5.0] * 25)
    assert m["pct_1d"] == 0.0
    assert m["z20"] is None  # sd=0 → τίμια αποχή


def test_compute_metrics_guards():
    assert compute_metrics([]) is None
    assert compute_metrics([0, 0, 0]) is None
    m = compute_metrics([3.0, 4.0])
    assert m["pct_1d"] == pytest.approx(33.33, abs=0.01)
    assert m["pct_5d"] is None
    assert m["z20"] is None  # <10 bars window


def test_compute_metrics_drop_z_negative():
    window = [10.0, 11.0] * 10  # μ.ο. 10.5, sd 0.5
    m = compute_metrics(window + [8.0])
    assert m["z20"] is not None and m["z20"] < -2
    assert m["pct_1d"] is not None and m["pct_1d"] < 0


def test_load_listing_verified():
    rows = load_listing()
    assert len(rows) >= 20
    by = {r["ticker"]: r for r in rows}
    assert by["HTO"]["afm"] == "094019245"   # ΟΤΕ
    assert by["SPACE"]["afm"] == "094149709"  # Space Hellas
    assert by["MTLN"]["afm"] == "094316669"   # Metlen
    assert by["EXAE"]["display_ticker"] == "EXCr"  # επίσημο ταμπλό!
    assert all(len(r.get("afm") or "") >= 9 for r in rows)
