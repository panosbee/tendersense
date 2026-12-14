"""Tests για την ΕΝΙΑΙΑ απόφαση ευκαιρίας (opportunity_verdict)."""
from __future__ import annotations

from backend.api.opportunities import (
    filter_expired,
    opportunity_verdict,
)


def _v(**kw) -> dict:
    base = dict(
        decision=None, decision_estimate=0.5, missing_decision=True,
        blockers_count=0, compliance_status=None, urgency_bucket="normal",
        days=30, ai_confidence=None,
    )
    base.update(kw)
    return opportunity_verdict(**base)


def test_expired_is_no_go() -> None:
    assert _v(urgency_bucket="expired", days=-3)["code"] == "no_go"
    assert _v(days=-1)["code"] == "no_go"


def test_explicit_no_bid_is_no_go() -> None:
    verdict = _v(decision="no_bid", missing_decision=False)
    assert verdict["code"] == "no_go"
    assert "Bid/No-Bid" in verdict["sentence"]


def test_blockers_review_mentions_count() -> None:
    verdict = _v(blockers_count=2)
    assert verdict["code"] == "review"
    assert "2" in verdict["sentence"]


def test_signal_disagreement_becomes_one_sentence() -> None:
    # Το «θέατρο»: AI 95 vs εκτίμηση 39 → ΜΙΑ απόφαση με τον πραγματικό λόγο.
    verdict = _v(ai_confidence=0.95, decision_estimate=0.39)
    assert verdict["code"] == "review"
    assert "95" in verdict["sentence"]
    assert "39" in verdict["sentence"]
    assert "διαφωνούν" in verdict["sentence"]
    assert "Bid/No-Bid" in verdict["sentence"]


def test_clear_bid_is_go() -> None:
    verdict = _v(decision="bid", missing_decision=False)
    assert verdict["code"] == "go"
    assert verdict["label"] == "ΚΑΤΕΒΑ"
    urgent = _v(decision="bid", missing_decision=False,
                urgency_bucket="soon", days=5)
    assert "σύντομα" in urgent["sentence"]


def test_missing_decision_band_wording() -> None:
    weak = _v(decision_estimate=0.39)
    assert weak["code"] == "review"
    assert "αδύναμη" in weak["sentence"]
    strong = _v(decision_estimate=0.7)
    assert "θετική" in strong["sentence"]


def test_verdict_is_always_single_sentence() -> None:
    for case in (
        _v(),
        _v(decision="bid", missing_decision=False),
        _v(decision="no_bid", missing_decision=False),
        _v(blockers_count=1),
        _v(ai_confidence=0.9, decision_estimate=0.3),
    ):
        assert case["sentence"].strip()
        assert case["sentence"].count(".") <= 2
        assert case["label"] in ("ΚΑΤΕΒΑ", "ΜΗΝ ΚΑΤΕΒΕΙΣ", "ΕΛΕΞΕ ΤΟ")


def test_filter_expired_hides_expired_and_undated_by_default() -> None:
    items = [
        {"source_id": "live", "days_until_deadline": 5},
        {"source_id": "today", "days_until_deadline": 0},
        {"source_id": "expired", "days_until_deadline": -3481},
        {"source_id": "no_date", "days_until_deadline": None},
    ]
    visible = filter_expired(items)
    assert [i["source_id"] for i in visible] == ["live", "today"]
    with_expired = filter_expired(items, include_expired=True)
    assert len(with_expired) == 4
