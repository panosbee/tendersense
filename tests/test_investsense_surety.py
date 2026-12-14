"""Tests: Surety Bridge — deterministic 5% (ν.4412/2016) + build."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from backend.core.investsense import surety as S


def test_estimate_guarantee_five_percent() -> None:
    assert S.estimate_guarantee(1_000_000) == 50_000.0
    assert S.estimate_guarantee(58_200_000) == 2_910_000.0
    assert S.estimate_guarantee(None) is None
    assert S.estimate_guarantee(0) is None
    assert S.estimate_guarantee(-5) is None
    assert S.estimate_guarantee(123.45, rate=0.10) == 12.35


class _Cursor:
    def __init__(self, items):
        self._it = iter(items)

    def sort(self, *a, **k):
        return self

    def limit(self, n):
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


class _Awards:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None, *a, **k):
        return _Cursor(self.docs)


class _Surety:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.deletes: list = []

    async def update_one(self, query, update, upsert=False):
        self.docs[query["key"]] = update["$set"]

    async def delete_many(self, query):
        self.deletes.append(query)

        class _R:
            deleted_count = 0

        return _R()


class _Db:
    def __init__(self, awards):
        self._a = _Awards(awards)
        self._s = _Surety()

    def __getitem__(self, name):
        return self._a if name == "awards" else self._s


def _award(name, amount, afm="123", day=1):
    return {
        "ada": f"ADA{day}", "subject": f"Ανάθεση στο {name}",
        "amount_eur": amount, "contractor_name": name,
        "contractor_afm": afm, "organization_label": "ΔΗΜΟΣ Χ",
        "issue_date": datetime(2026, 9, day, tzinfo=timezone.utc),
        "decision_type": "ΑΝΑΘΕΣΗ ΕΡΓΩΝ / ΠΡΟΜΗΘΕΙΩΝ / ΥΠΗΡΕΣΙΩΝ / ΜΕΛΕΤΩΝ",
    }


def test_build_groups_by_contractor() -> None:
    awards = [
        _award("ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ Α.Ε.", 58_200_000, afm="094316565", day=1),
        _award("ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ Α.Ε.", 1_000_000, afm="094316565", day=2),
        _award("ΑΞΙΟΝ ΤΕΧΝΙΚΗ Α.Ε.", 5_200_000, afm="999832289", day=3),
    ]
    db = _Db(awards)
    stats = asyncio.run(S.build_surety_opportunities(db))
    assert stats["scanned"] == 3
    assert stats["opportunities"] == 2
    ethn = db._s.docs["εθνικη ληζινγκ"]
    assert ethn["contracts_count"] == 2
    assert ethn["total_eur"] == 59_200_000.0
    assert ethn["guarantee_eur"] == round(59_200_000 * 0.05, 2)
    assert ethn["contractor_afm"] == "094316565"
    assert ethn["disclaimer"] == S.DISCLAIMER
    assert db._s.deletes and db._s.deletes[0].get("key")


def test_build_skips_missing_amount_or_name() -> None:
    awards = [
        _award("ΧΩΡΙΣ ΠΟΣΟ", None),
        {"contractor_name": "", "amount_eur": 500_000,
         "decision_type": "ΚΑΤΑΚΥΡΩΣΗ"},
    ]
    db = _Db(awards)
    stats = asyncio.run(S.build_surety_opportunities(db))
    assert stats["opportunities"] == 0


def test_build_afm_fallback_key() -> None:
    awards = [{"contractor_name": "Α.Ε.",  # πολύ σύντομο → key None
               "amount_eur": 400_000, "contractor_afm": "123456789",
               "decision_type": "ΚΑΤΑΚΥΡΩΣΗ",
               "issue_date": datetime(2026, 9, 1, tzinfo=timezone.utc)}]
    db = _Db(awards)
    stats = asyncio.run(S.build_surety_opportunities(db))
    assert stats["opportunities"] == 1
    assert "afm:123456789" in db._s.docs
