"""Tests για FundSense F1 Bridge (pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.fundsense.bridge import (
    build_bridge_rows,
    is_amendment_noise,
    transition_days,
)

D0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _proj(key: str, stages: list[tuple[str, int]]) -> dict:
    return {
        "key": key,
        "canonical_title": f"Έργο {key}",
        "stage_history": [
            {"stage": s, "date": D0 + timedelta(days=d),
             "source": "funding_calls" if s in ("funding_call", "included") else "diavgeia",
             "source_id": f"ADA-{key}-{s}"}
            for s, d in stages
        ],
        "authorities": [{"name": "Δήμος Τεστ"}],
    }


def _history(n: int = 12) -> list[dict]:
    return [_proj(f"H{i}", [("funding_call", 0), ("tendered", 100 + i * 10)])
            for i in range(n)]


def test_transition_days_ordered_only() -> None:
    projects = [
        _proj("A", [("funding_call", 0), ("tendered", 100)]),
        _proj("B", [("tendered", 0), ("funding_call", 50)]),  # λάθος σειρά
    ]
    assert transition_days(projects, "funding_call", "tendered") == [100.0]


def test_rows_with_window_from_stats() -> None:
    projects = _history() + [_proj("UP1", [("included", 300)])]
    funds = {"ADA-UP1-included": {"ada": "ADA-UP1-included",
                                  "amount_eur": 500000, "subject": "Πρόσκληση Χ"}}
    out = build_bridge_rows(projects, funds)
    assert out["total"] == 1
    row = out["rows"][0]
    assert row["project_key"] == "UP1"
    assert row["amount_eur"] == 500000
    assert row["authority"] == "Δήμος Τεστ"
    assert row["window"] is not None
    expected_start = (D0 + timedelta(days=300 + 127.5)).date().isoformat()
    assert row["window"]["start"] == expected_start
    assert out["basis"]["n"] == 12
    assert out["basis"]["median_days"] == 155.0
    assert out["basis"]["p25_days"] == 127.5


def test_abstention_when_small_sample() -> None:
    projects = [_proj(f"H{i}", [("funding_call", 0), ("tendered", 100 + i)])
                for i in range(3)]
    projects.append(_proj("UP", [("funding_call", 10)]))
    out = build_bridge_rows(projects, min_n=10)
    assert out["rows"][0]["window"] is None
    assert out["basis"]["method"] == "ανεπαρκές δείγμα"


def test_tendered_excluded_and_min_amount_filter() -> None:
    projects = _history() + [
        _proj("UP1", [("included", 300)]),
        _proj("UP2", [("included", 320)]),
    ]
    funds = {
        "ADA-UP1-included": {"ada": "ADA-UP1-included", "amount_eur": 100000},
        "ADA-UP2-included": {"ada": "ADA-UP2-included", "amount_eur": 900000},
    }
    out = build_bridge_rows(projects, funds, min_amount=500000)
    assert [r["project_key"] for r in out["rows"]] == ["UP2"]


def test_project_without_pretender_stage_skipped() -> None:
    projects = _history() + [{"key": "X", "canonical_title": "Χωρίς στάδιο",
                              "stage_history": [], "authorities": []}]
    out = build_bridge_rows(projects)
    assert out["total"] == 0


def test_is_amendment_noise() -> None:
    assert is_amendment_noise("ΑΠΟΦΑΣΗ ΓΙΑ ΤΗΝ 2η ΤΡΟΠΟΠΟΙΗΣΗ ΤΗΣ ΠΡΟΣΚΛΗΣΗΣ") is True
    assert is_amendment_noise("1η τροποποίηση της πρόσκλησης υποβολής") is True
    assert is_amendment_noise("5η Τροποποίηση της Πράξης «Επιχορήγηση»") is True
    assert is_amendment_noise("Απόφαση ανάκλησης της ένταξης") is True
    assert is_amendment_noise("Ένταξη της Πράξης «ΑΝΑΒΑΘΜΙΣΗ ΔΙΚΤΥΟΥ»") is False
    assert is_amendment_noise(None) is False


def test_amendment_only_project_excluded() -> None:
    projects = _history() + [
        {"key": "AM1", "canonical_title": "Μόνο τροποποιήσεις",
         "stage_history": [
             {"stage": "funding_call", "date": D0 + timedelta(days=10),
              "source": "funding_calls",
              "title": "ΑΠΟΦΑΣΗ 1ης ΤΡΟΠΟΠΟΙΗΣΗΣ ΤΗΣ ΠΡΟΣΚΛΗΣΗΣ",
              "source_id": "SID-AM1"},
         ],
         "authorities": []},
    ]
    out = build_bridge_rows(projects)
    assert out["total"] == 0
    assert out["excluded_amendment_only"] == 1


def test_milestone_priority_prefers_included() -> None:
    projects = _history() + [
        {"key": "MI1", "canonical_title": "Έργο με ένταξη",
         "stage_history": [
             {"stage": "funding_call", "date": D0 + timedelta(days=100),
              "source": "funding_calls", "title": "Πρόσκληση Χ",
              "source_id": "SID-CALL"},
             {"stage": "included", "date": D0 + timedelta(days=150),
              "source": "funding_calls", "title": "Ένταξη της Πράξης Χ",
              "source_id": "SID-INCL"},
         ],
         "authorities": [{"name": "Δήμος"}]},
    ]
    funds = {"SID-INCL": {"amount_eur": 250000, "subject": "Ένταξη Χ"}}
    out = build_bridge_rows(projects, funds)
    assert out["total"] == 1
    row = out["rows"][0]
    assert row["stage"] == "included"
    assert row["stage_label"] == "Ένταξη σε χρηματοδότηση"
    assert row["funded_at"] == (D0 + timedelta(days=150)).date().isoformat()
    assert row["amount_eur"] == 250000
    assert row["amount_source"] == "doc"
    assert row["amount_scope"] == "project"
    assert row["title"] == "Ένταξη της Πράξης Χ"


def test_amount_scope_call_for_funding_call() -> None:
    projects = _history() + [_proj("UPX", [("funding_call", 10)])]
    funds = {"ADA-UPX-funding_call": {"amount_eur": 1000000}}
    out = build_bridge_rows(projects, funds)
    assert out["rows"][0]["amount_scope"] == "call"


def test_scope_filter() -> None:
    projects = _history() + [_proj("UPX", [("funding_call", 10)])]
    funds = {"ADA-UPX-funding_call": {"amount_eur": 1000000}}
    assert build_bridge_rows(projects, funds, scope="project")["total"] == 0
    assert build_bridge_rows(projects, funds, scope="call")["total"] == 1


def test_extract_amount_from_text() -> None:
    from backend.core.fundsense.bridge import extract_amount_from_text
    assert extract_amount_from_text(
        "Η δαπάνη ανέρχεται σε 5.716.100,00 € για την πράξη") == 5716100.0
    assert extract_amount_from_text(
        "συνολικός προϋπολογισμός: 1.500.000 €") == 1500000.0
    assert extract_amount_from_text("αναφέρονται 10.000 € και 250.000 €") == 250000.0
    assert extract_amount_from_text("χωρίς ποσό") is None
    assert extract_amount_from_text(None) is None


def test_amount_falls_back_to_enriched_text() -> None:
    projects = _history() + [
        {"key": "TX1", "canonical_title": "Έργο κειμένου",
         "stage_history": [
             {"stage": "included", "date": D0 + timedelta(days=20),
              "source": "funding_calls", "title": "Ένταξη της Πράξης Υ",
              "source_id": "SID-TXT"},
         ],
         "authorities": []},
    ]
    funds = {"SID-TXT": {
        "amount_eur": None,
        "enriched_text": "Η δημόσια δαπάνη ανέρχεται σε 2.000.000,00 € για το έργο",
    }}
    out = build_bridge_rows(projects, funds)
    row = out["rows"][0]
    assert row["amount_eur"] == 2000000.0
    assert row["amount_source"] == "text"
