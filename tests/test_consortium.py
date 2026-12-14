"""Tests: FundSense consortium builder (deterministic scoring)."""
from datetime import datetime, timedelta, timezone

from backend.core.fundsense.consortium import (
    infer_divisions,
    rank_partners,
    suggest_partners,
)

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


def _opp(**kw):
    base = {"source_id": "sd:x", "title": "Test", "summary": None,
            "raw": {}, "cpv_codes": []}
    base.update(kw)
    return base


def test_infer_from_structured_cpv():
    out = infer_divisions(_opp(cpv_codes=["72000000", "48000000"]))
    assert out["method"] == "cpv_codes"
    assert out["divisions"] == ["48", "72"]


def test_infer_from_greek_keywords():
    out = infer_divisions(_opp(
        title="Πλατφόρμα κυβερνοασφάλειας και cloud",
        summary="Υπηρεσίες πληροφορικής για δημόσιους φορείς"))
    assert "72" in out["divisions"]
    assert "48" in out["divisions"]
    assert out["method"] == "keywords"


def test_infer_empty_abstains():
    out = infer_divisions(_opp(title="Καλλιτεχνική έκθεση"))
    assert out["divisions"] == []
    assert out["method"] == "none"


def test_rank_scoring_and_order():
    rows = [
        {"vat": "111", "name": "Alpha", "n": 300, "value": 9_000_000,
         "last": NOW - timedelta(days=30), "divisions": ["72", "48"]},
        {"vat": "222", "name": "Beta", "n": 20, "value": 100_000,
         "last": NOW - timedelta(days=800), "divisions": ["72"]},
    ]
    out = rank_partners(rows, ["72", "48"], now=NOW)
    assert out[0]["vat"] == "111"
    assert out[0]["score"] > out[1]["score"]
    assert set(out[0]["overlap_divisions"]) == {"72", "48"}


def test_rank_requires_overlap():
    rows = [{"vat": "1", "name": "X", "n": 5, "value": 1, "divisions": ["45"]}]
    assert rank_partners(rows, ["72"], now=NOW) == []


def test_rank_limit():
    rows = [{"vat": str(i), "name": f"C{i}", "n": 10, "value": 1000,
             "last": NOW, "divisions": ["72"]} for i in range(20)]
    out = rank_partners(rows, ["72"], limit=5, now=NOW)
    assert len(out) == 5


def test_rank_reasons_present():
    rows = [{"vat": "1", "name": "X", "n": 5, "value": 2_000_000,
             "last": NOW - timedelta(days=10), "divisions": ["72"]}]
    out = rank_partners(rows, ["72"], now=NOW)
    assert any("Κοινές κατηγορίες" in r for r in out[0]["reasons"])
    assert any("συμβάσεις" in r for r in out[0]["reasons"])


class _FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, _limit):
        return self.rows


class _FakeDb:
    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, name):
        return self

    def aggregate(self, pipe):
        return _FakeCursor(self.rows)


def _run(coro):
    import asyncio
    return asyncio.run(coro)


def test_suggest_empty_insufficient():
    out = _run(suggest_partners(_FakeDb([]), _opp(title="Έκθεση")))
    assert out["status"] == "insufficient"
    assert out["candidates"] == []
    assert out["gaps"]


def test_suggest_ok_with_rows():
    rows = [{"_id": "094029552", "name": "Uni Systems", "n": 844,
             "value": 3_000_000_000, "last": NOW - timedelta(days=20),
             "divisions": ["72"]}]
    out = _run(suggest_partners(
        _FakeDb(rows), _opp(title="Πληροφορική cloud πλατφόρμα")))
    assert out["status"] == "ok"
    assert out["candidates"][0]["vat"] == "094029552"
    assert out["disclaimer"]


def test_suggest_own_vat_not_excluded_in_pure_rank():
    rows = [{"vat": "999", "name": "Me", "n": 10, "value": 1000,
             "last": NOW, "divisions": ["72"]}]
    out = rank_partners(rows, ["72"], now=NOW)
    assert out and out[0]["vat"] == "999"
