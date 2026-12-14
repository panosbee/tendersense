"""Tests: ⏱ Authority benchmarks (pure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.authority import benchmarks as bm

NOW = datetime(2026, 10, 18, tzinfo=timezone.utc)


def _proj(key, authority, stages):
    return {"key": key, "title": key, "authorities": [authority],
            "stage_history": [
                {"stage": s, "date": (NOW - timedelta(days=d)).isoformat()}
                for s, d in stages]}


def _projects():
    rows = []
    # 6 projects national: included→tendered 10 μέρες
    for i in range(6):
        rows.append(_proj(f"n{i}", "ΔΗΜΟΣ Α", [
            ("included", 100 + i), ("tendered", 90 + i)]))
    # 4 projects authority: included→tendered 40 μέρες (πιο αργός)
    for i in range(4):
        rows.append(_proj(f"a{i}", "ΔΗΜΟΣ Β", [
            ("included", 120 + i), ("tendered", 80 + i)]))
    return rows


def test_compute_transitions():
    rows = bm.compute_transitions(_projects())
    assert len(rows) == 10
    assert all(r["to_stage"] == "tendered" for r in rows)


def test_benchmarks_slower_authority():
    out = bm.build_benchmarks(_projects(), "Δήμος Β")
    stage = next(s for s in out["stages"]
                 if s["from_stage"] == "included")
    assert stage["authority"]["n"] == 4
    assert stage["national"]["n"] == 10
    assert stage["delta_days"] > 0
    assert stage["status"] == "slower"
    assert "40" in out["summary"] or "ταχύτερος" in out["summary"]


def test_insufficient_sample():
    projects = [_proj("x1", "ΔΗΜΟΣ Γ", [("included", 100),
                                         ("tendered", 90)])]
    out = bm.build_benchmarks(projects, "Δήμος Γ")
    stage = next(s for s in out["stages"]
                 if s["from_stage"] == "included")
    assert stage["status"] == "insufficient"
    assert "Ανεπαρκές" in out["summary"]


def test_stuck_projects():
    # έργο του φορέα κολλημένο στο included εδώ και 200 μέρες
    projects = _projects() + [_proj("stuck1", "ΔΗΜΟΣ Β", [("included", 200)])]
    out = bm.build_benchmarks(projects, "Δήμος Β")
    assert any(s["project_key"] == "stuck1"
               for s in out["stuck_projects"])


def test_authority_matching_fold():
    assert bm._matches_authority("ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "Δήμος Αθηναίων")
    assert bm._matches_authority("ΚΕΝΤΡΟ ΚΟΙΝΩΝΙΚΗΣ ΠΡΟΝΟΙΑΣ",
                                 "Κέντρο Κοινωνικής Πρόνοιας")
    assert not bm._matches_authority("ΔΗΜΟΣ ΠΕΝΤΕΛΗΣ", "Δήμος Αθηναίων")

def test_awarded_cycle_from_tenders():
    tenders = [
        {"published_at": (NOW - timedelta(days=60)).isoformat(),
         "awarded_at": (NOW - timedelta(days=20)).isoformat(),
         "authority_name": "ΔΗΜΟΣ Α"} for _ in range(6)
    ] + [
        {"published_at": (NOW - timedelta(days=120)).isoformat(),
         "awarded_at": (NOW - timedelta(days=20)).isoformat(),
         "authority_name": "ΔΗΜΟΣ Β"} for _ in range(3)
    ]
    out = bm.awarded_cycle(tenders, "Δήμος Β")
    assert out["authority"]["n"] == 3
    assert out["national"]["n"] == 9
    assert out["authority"]["median"] > out["national"]["median"]
    assert out["status"] == "slower"


def test_awarded_cycle_insufficient():
    tenders = [{"published_at": (NOW - timedelta(days=10)).isoformat(),
                "awarded_at": NOW.isoformat(),
                "authority_name": "ΔΗΜΟΣ Γ"}]
    out = bm.awarded_cycle(tenders, "Δήμος Γ")
    assert out["status"] == "insufficient"