"""Tests: Company Resolution — universal normalization + index build."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from backend.core.investsense import companies as C


def test_company_key_strips_legal_forms() -> None:
    assert C.company_key("ΑΤΤΙΚΗ ΟΔΟΣ Α.Ε.") == "αττικη οδος"
    assert C.company_key("Μυτιληναίος Α.Ε.") == "μυτιληναιος"
    assert C.company_key("Εταιρεία Ωμέγα Ι.Κ.Ε.") == "ωμεγα"
    assert C.company_key("ALPHA BANK S.A.") == "alpha bank"


def test_company_key_digit_only_is_rejected() -> None:
    # Σκέτο ψηφία = επικίνδυνο merge («2026» κ.λπ.) — συντηρητικά None.
    assert C.company_key("1904 Α.Ε.") is None


def test_company_key_noise_and_punct() -> None:
    assert C.company_key("  Όμιλος   FOO - BAR ΑΕ  ") == "foo bar"
    assert C.company_key("Πρώην Εταιρεία Δέλτα") == "δελτα"


def test_company_key_rejects_weak() -> None:
    assert C.company_key("Α.Ε.") is None
    assert C.company_key("12345") is None
    assert C.company_key("") is None
    assert C.company_key(None) is None


def test_legal_token_not_substring() -> None:
    # «ΑΕ» ως substring ΔΕΝ κόβεται: ΑΕΡΟΠΟΡΙΑ ≠ αεροπορια
    assert C.company_key("ΑΕΡΟΠΟΡΙΑ ΑΙΓΑΙΟΥ Α.Ε.") == "αεροπορια αιγαιου"


def test_extract_mentions_roles() -> None:
    signal = {
        "buyer": "ΜΥΤΙΛΗΝΑΙΟΣ Α.Ε.",
        "target": "VOLTERRA Α.Ε.",
        "contractors": ["ΔΕΛΤΑ ΤΕΧΝΙΚΗ", "ΔΕΛΤΑ ΤΕΧΝΙΚΗ"],  # dedup
    }
    mentions = C.extract_company_mentions(signal)
    by_key = {m["key"]: m["role"] for m in mentions}
    assert by_key["μυτιληναιος"] == "buyer"
    assert by_key["volterra"] == "target"
    assert by_key["δελτα τεχνικη"] == "contractor"
    assert len(mentions) == 3


def test_extract_mentions_empty() -> None:
    assert C.extract_company_mentions({"title": "x"}) == []


class _Cursor:
    def __init__(self, items):
        self._it = iter(items)

    def limit(self, n):
        return self

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None


class _Signals:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None, *a, **k):
        return _Cursor(self.docs)


class _Companies:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.deleted_queries: list = []

    async def update_one(self, query, update, upsert=False):
        self.docs[query["key"]] = update["$set"]

    async def delete_many(self, query):
        self.deleted_queries.append(query)

        class _R:
            deleted_count = 0

        return _R()


class _Db:
    def __init__(self, signals, awards=None):
        self._s = _Signals(signals)
        self._a = _Signals(awards or [])
        self._c = _Companies()

    def __getitem__(self, name):
        if name == "invest_signals":
            return self._s
        if name == "awards":
            return self._a
        return self._c


def test_build_includes_awards_contractors() -> None:
    awards = [{
        "contractor_name": "ΕΘΝΙΚΗ ΛΗΖΙΝΓΚ Α.Ε.", "contractor_afm": "094316565",
        "amount_eur": 58_200_000, "subject": "Σύμβαση leasing",
        "decision_type": "ΚΑΤΑΚΥΡΩΣΗ",
        "issue_date": datetime(2026, 9, 1, tzinfo=timezone.utc),
        "document_url": "https://diavgeia.gr/x"}]
    db = _Db([], awards=awards)
    stats = asyncio.run(C.build_company_index(db))
    assert stats["awards_scanned"] == 1
    doc = db._c.docs["εθνικη ληζινγκ"]
    assert doc["roles"] == {"contractor": 1}
    assert doc["budget_eur"] == 58_200_000.0
    assert doc["signals"][0]["source"] == "diavgeia"
    assert doc["signals"][0]["signal_type"] == "public_award"


def test_build_company_index() -> None:
    d1 = datetime(2026, 9, 1, tzinfo=timezone.utc)
    d2 = datetime(2026, 10, 1, tzinfo=timezone.utc)
    signals = [
        {"_id": "s1", "title": "A", "source": "epant", "stage": "announced",
         "buyer": "ΜΥΤΙΛΗΝΑΙΟΣ Α.Ε.", "target": "VOLTERRA", "observed_at": d1},
        {"_id": "s2", "title": "B", "source": "espa", "stage": "planning",
         "contractors": ["ΜΥΤΙΛΗΝΑΙΟΣ Α.Ε.", "ΔΕΛΤΑ"], "observed_at": d2,
         "budget_eur": 1000},
    ]
    db = _Db(signals)
    stats = asyncio.run(C.build_company_index(db))
    assert stats["signals_scanned"] == 2
    assert stats["companies"] == 3
    myt = db._c.docs["μυτιληναιος"]
    assert myt["roles"] == {"buyer": 1, "contractor": 1}
    assert myt["signals_count"] == 2
    assert myt["ma_count"] == 1
    assert myt["first_seen"].startswith("2026-09")
    assert myt["last_seen"].startswith("2026-10")
    delta = db._c.docs["δελτα"]
    assert delta["budget_eur"] == 1000
    # cleanup πάντα με filter (ποτέ κενό query)
    assert db._c.deleted_queries and db._c.deleted_queries[0].get("key")
