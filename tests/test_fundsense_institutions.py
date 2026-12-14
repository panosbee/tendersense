"""Tests για FundSense F9 — Institution Twin & Πίνακας ΕΛΚΕ (pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.fundsense.institutions import (
    MIN_HITS,
    build_dashboard,
    match_calls_for_institution,
)
from backend.core.fundsense.institutions import _fold

# Δυναμικό «σήμερα» στις 12:00 UTC — σταθερό σε σχέση με το `today` του
# match_calls_for_institution (date-level), χωρίς midnight flakiness.
NOW = datetime.now(timezone.utc).replace(
    hour=12, minute=0, second=0, microsecond=0)


def _inst() -> dict:
    return {
        "name": "Πανεπιστήμιο Κρήτης",
        "departments": [
            {"name": "CS", "keywords": ["machine learning", "cybersecurity"]},
            {"name": "Medicine", "keywords": ["public health"]},
        ],
    }


def _call(title: str, days: int = 30, **kw) -> dict:
    base = {
        "source_id": "X", "source": "eu_ft", "title": title,
        "program": None, "topic": None, "source_url": "https://x",
        "budget_eur": 1000, "call_status": "open",
        "deadline": NOW + timedelta(days=days),
    }
    base.update(kw)
    return base


def test_fold_greek() -> None:
    assert _fold("Κυβερνοασφάλεια") == "κυβερνοασφαλεια"
    assert _fold("  Machine   Learning ") == "machine learning"


def test_match_calls_threshold() -> None:
    calls = [
        _call("Machine learning and cybersecurity for Europe"),
        _call("Machine learning for health"),
        _call("Rail transport infrastructure"),
    ]
    out = match_calls_for_institution(_inst(), calls)
    assert len(out["calls"]) == 1
    assert out["calls"][0]["match_score"] >= MIN_HITS
    assert "machine learning" in out["calls"][0]["matched_keywords"]
    assert out["weak"] == 1


def test_match_sorted_by_deadline() -> None:
    calls = [
        _call("Machine learning cybersecurity late", days=60, source_id="L"),
        _call("Machine learning cybersecurity soon", days=5, source_id="S"),
    ]
    out = match_calls_for_institution(_inst(), calls)
    assert [c["source_id"] for c in out["calls"]] == ["S", "L"]
    assert out["calls"][0]["days_left"] == 5


def test_match_no_keywords_abstains() -> None:
    out = match_calls_for_institution({"departments": []}, [_call("X")])
    assert out["calls"] == []
    assert out["method"] == "no_keywords"


def test_short_keyword_word_boundary() -> None:
    inst = {"departments": [{"name": "CS", "keywords": ["ai", "cybersecurity"]}]}
    calls = [_call("Rail transport cybersecurity"),       # "ai" ΟΧΙ στο rail
             _call("AI cybersecurity for Europe")]        # "ai" ✓
    out = match_calls_for_institution(inst, calls)
    assert len(out["calls"]) == 1
    assert "AI" in out["calls"][0]["title"]


def test_dashboard_full() -> None:
    calls = [
        _call("Machine learning cybersecurity soon", days=5, source_id="A"),
        _call("Machine learning cybersecurity later", days=40, source_id="B"),
    ]
    projects = [
        {"_id": "p1", "title": "AI project", "owner_name": "Καθ. Χ",
         "status": "drafting", "updated_at": NOW},
        {"_id": "p2", "title": "Health study", "status": "submitted",
         "updated_at": NOW},
    ]
    d = build_dashboard(_inst(), calls, projects)
    assert d["has_institution"] is True
    assert d["stats"]["relevant_calls"] == 2
    assert d["stats"]["closing_soon"] == 1
    assert d["stats"]["submitted"] == 1
    assert d["pipeline"] == {"drafting": 1, "submitted": 1}
    assert d["projects"][0]["owner_name"] == "Καθ. Χ"
    assert "Πίνακας" in d["methodology"]

    en = build_dashboard(_inst(), calls, projects, lang="en")
    assert "board matches" in en["methodology"]


def test_dashboard_without_institution() -> None:
    d = build_dashboard(None, [], [])
    assert d["has_institution"] is False
    assert d["stats"]["relevant_calls"] == 0
