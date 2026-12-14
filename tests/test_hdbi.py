"""Tests: HDBI adapter — multi-endpoint + normalize."""
from __future__ import annotations

from backend.core.investsense.sources.hdbi import HdbiAdapter


def test_normalize_cfeoi():
    adapter = HdbiAdapter()
    sig = adapter.normalize({
        "id": 1, "date": "2026-09-18T12:12:23",
        "link": "https://hdbi.gr/ekdhlwsh-endiaferontos/"
                "call-for-proposals-coinvestment-fund",
        "title": {"rendered": "Call for Proposals — Coinvestment Fund"},
        "excerpt": {"rendered": "Πρόσκληση εκδήλωσης ενδιαφέροντος"},
        "_endpoint": "cfeoi",
    })
    assert sig is not None
    assert sig["signal_type"] == "funding_program"
    assert sig["authority"].startswith("HDBI")
    assert sig["observed_at"] is not None and sig["observed_at"].year == 2026
    assert "cfeoi" in (sig["raw"] or {}).get("page", "")


def test_normalize_fund_kept():
    adapter = HdbiAdapter()
    sig = adapter.normalize({
        "id": 2, "date": "2026-01-01T00:00:00",
        "link": "https://hdbi.gr/chartofylakio-telikh/polaris",
        "title": {"rendered": "Polaris"},
        "excerpt": {"rendered": ""},
        "_endpoint": "portfolio_fund",
    })
    assert sig is not None
    assert sig["title"] == "Polaris"


def test_rejects_empty():
    adapter = HdbiAdapter()
    assert adapter.normalize({"title": {"rendered": ""}, "link": "x"}) is None
    assert adapter.normalize({"title": {"rendered": "X"}, "link": ""}) is None


def test_hdbi_registered():
    from backend.core.investsense.sources import ADAPTERS

    assert "hdbi" in ADAPTERS
    assert len(ADAPTERS) == 10
