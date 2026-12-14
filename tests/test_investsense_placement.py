"""Tests: Placement / Deal Rooms (pure)."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.investsense.placement import (
    MARKETS,
    STATUSES,
    market_appetite_summary,
    quote_sort_key,
    renewal_readiness,
    submission_markdown,
    validate_status,
)


def test_validate_status() -> None:
    assert validate_status("draft") is True
    assert validate_status("bound") is True
    assert validate_status("garbage") is False
    assert "negotiation" in STATUSES


def test_quote_sort_key_premium_then_limit() -> None:
    a = {"premium_eur": 5000, "limit_eur": 100_000}
    b = {"premium_eur": 3000, "limit_eur": 80_000}
    c = {"premium_eur": 3000, "limit_eur": 120_000}
    out = sorted([a, b, c], key=quote_sort_key)
    assert out[0] is c  # ίδιο premium → μεγαλύτερο limit πρώτο
    assert out[1] is b
    assert out[2] is a


def test_submission_markdown_structure() -> None:
    room = {
        "title": "Surety — ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ",
        "company_name": "ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ ΑΕ", "company_afm": "094316565",
        "need": {"summary": "Εγγύηση 5%", "guarantee_eur": 2_912_433},
        "exposure": {"total_eur": 2_912_433, "notes": "top contracts"},
        "risk_summary": {"risk_direction": {"level": "stable",
                                            "label": "Σταθερή"}},
        "markets": ["nbg", "piraeus"],
        "evidence": [{"type": "diavgeia", "label": "Σύμβαση leasing",
                      "ada": "ΨΔ5ΩΟΡ05-7Ο4", "url": "https://x.gr"}],
    }
    md = submission_markdown(room)
    assert "## Executive Summary" in md
    assert "## Requested Structure" in md
    assert "Εθνική Τράπεζα" in md and "Τράπεζα Πειραιώς" in md
    assert "ΨΔ5ΩΟΡ05-7Ο4" in md
    assert "## Open Questions" in md
    assert "human-in-the-loop" in md


def test_markets_registry_has_surety_and_trade() -> None:
    types = set()
    for m in MARKETS:
        types.update(m.get("types") or [])
    assert "surety" in types and "trade_credit" in types
    assert len(MARKETS) >= 10


def test_renewal_readiness_checklist() -> None:
    now = datetime(2026, 10, 27, tzinfo=timezone.utc)
    room = {
        "need": {"summary": "Surety"},
        "exposure": {"total_eur": 1000},
        "company_afm": "094316565",
        "markets": ["nbg"],
        "quotes": [{"limit_eur": 1000}],
        "risk_summary": {"risk_direction": {"label": "stable"}},
        "evidence": [{"label": "ada"}],
        "renewal_date": "2026-11-10",
    }
    out = renewal_readiness(room, now)
    assert out["score_pct"] == 100
    assert out["status"] == "ready"
    assert out["days_to_renewal"] == 14
    assert out["missing"] == []


def test_market_appetite_summary() -> None:
    room = {
        "markets": ["nbg", "piraeus", "coface"],
        "market_appetite": {
            "nbg": {"status": "interested"},
            "piraeus": {"status": "declined"},
        },
    }
    out = market_appetite_summary(room)
    assert out["selected"] == 3
    assert out["counts"]["interested"] == 1
    assert out["counts"]["declined"] == 1
    assert out["counts"]["unknown"] == 1
