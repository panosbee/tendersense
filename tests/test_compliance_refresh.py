"""Tests για το νυχτερινό Compliance Refresh (καθαρή επιλογή, χωρίς DB)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.agents.compliance_refresh import _pick_candidates


def _now() -> datetime:
    return datetime.now(timezone.utc)


def test_pick_candidates_missing_first_then_stale() -> None:
    cutoff = _now() - timedelta(hours=20)
    active = ["t1", "t2", "t3", "t4"]
    scores = {"t1": 0.9, "t2": 0.8, "t3": 0.5, "t4": 0.7}
    ages = {
        "t1": _now(),                       # φρέσκο → skip
        "t2": None,                         # missing + δυνατό → create
        "t3": None,                         # missing + αδύναμο → skip
        "t4": _now() - timedelta(hours=30),  # stale → refresh
    }
    analyzers = set(active)
    out = _pick_candidates(
        active_tender_ids=active,
        score_by_tender=scores,
        report_age_by_tender=ages,
        analyzer_tender_ids=analyzers,
        cutoff=cutoff,
        create_min_score=0.55,
        cap=10,
    )
    assert out == ["t2", "t4"]


def test_pick_candidates_requires_completed_analyzer() -> None:
    cutoff = _now() - timedelta(hours=20)
    out = _pick_candidates(
        active_tender_ids=["t1", "t2"],
        score_by_tender={"t1": 0.9, "t2": 0.9},
        report_age_by_tender={"t1": None, "t2": None},
        analyzer_tender_ids={"t1"},  # μόνο για το t1 υπάρχει analyzer
        cutoff=cutoff,
        create_min_score=0.5,
        cap=10,
    )
    assert out == ["t1"]


def test_pick_candidates_respects_cap() -> None:
    cutoff = _now() - timedelta(hours=20)
    active = [f"t{i}" for i in range(10)]
    scores = {t: 0.9 - i * 0.01 for i, t in enumerate(active)}
    ages = {t: None for t in active}
    out = _pick_candidates(
        active_tender_ids=active,
        score_by_tender=scores,
        report_age_by_tender=ages,
        analyzer_tender_ids=set(active),
        cutoff=cutoff,
        create_min_score=0.5,
        cap=3,
    )
    assert len(out) == 3
    assert out[0] == "t0"  # υψηλότερο score πρώτο
