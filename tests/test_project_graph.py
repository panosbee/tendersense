"""Γ1 — δοκιμές resolver γράφου έργου με ground-truth-by-construction.

Χτίζουμε τεχνητές αλυσίδες εγγράφων με ΓΝΩΣΤΕΣ συνδέσεις και μετράμε αν ο
resolver τις βρίσκει σωστά (precision/recall = 1). Ποτέ συνθετικά στα
νούμερα του πελάτη — εδώ δοκιμάζουμε μόνο τον μηχανισμό.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from backend.core.agent.project_graph import (
    _rank,
    _stage_for_source,
    build_projects_from_identifiers,
)


class FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]):
        self._docs = docs

    async def to_list(self, n: int | None = None) -> list[dict[str, Any]]:
        return self._docs[:n] if n is not None else self._docs

    def __aiter__(self):
        self._i = 0
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        d = self._docs[self._i]
        self._i += 1
        return d


class FakeColl:
    def __init__(self, docs: list[dict[str, Any]] | None = None):
        self.docs = list(docs or [])
        self.updated: list[dict[str, Any]] = []

    def find(self, q: dict[str, Any]) -> FakeCursor:
        return FakeCursor([d for d in self.docs if _match(d, q)])

    async def find_one(self, q: dict[str, Any], proj: Any = None) -> dict[str, Any] | None:
        for d in self.docs:
            if _match(d, q):
                return d
        return None

    async def update_one(self, q: dict[str, Any], upd: dict[str, Any], upsert: bool = False) -> None:
        for d in self.docs:
            if _match(d, q):
                d.update(upd.get("$set") or {})
                self.updated.append(d)
                return
        if upsert:
            new = dict(q)
            new.update(upd.get("$set") or {})
            self.docs.append(new)
            self.updated.append(new)

    async def count_documents(self, q: dict[str, Any] | None = None) -> int:
        return len(self.docs) if q is None else len([d for d in self.docs if _match(d, q)])


class FakeDB:
    def __init__(self, colls: dict[str, FakeColl]):
        self.colls = colls

    def __getitem__(self, name: str) -> FakeColl:
        if name not in self.colls:
            self.colls[name] = FakeColl()
        return self.colls[name]


def _match(d: dict[str, Any], q: dict[str, Any]) -> bool:
    for k, v in q.items():
        if k == "_id":
            if d.get("_id") != v:
                return False
        elif d.get(k) != v:
            return False
    return True


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _make_fixture() -> tuple[FakeDB, list[dict[str, Any]]]:
    """Συνθετική αλυσίδα με ΓΝΩΣΤΟ ground truth:

    Έργο Α (ΟΠΣ 6001234): απόφαση ένταξης → ανάληψη → διακήρυξη (3 docs)
    Έργο Β (ΟΠΣ 9999999): μόνο απόφαση ένταξης (1 doc)
    Αναφορά ΑΔΑ μόνη (χωρίς κωδικό): ΔΕΝ είναι έργο
    """
    funding = [
        {"_id": "f1", "subject": "Απόφαση ένταξης της πράξης «Ψηφιακός Δήμος» με ΟΠΣ 6001234",
         "organization": "Δήμος Χ", "call_type": "απόφαση ένταξης",
         "issue_date": _dt("2025-03-01T10:00:00+00:00"), "url": "https://diavgeia.gov.gr/doc/AAA"},
        {"_id": "f2", "subject": "Απόφαση ένταξης πράξης «Υγεία Παντού» με ΟΠΣ 9999999",
         "organization": "Δήμος Ψ", "call_type": "απόφαση ένταξης",
         "issue_date": _dt("2025-06-01T10:00:00+00:00"), "url": "https://diavgeia.gov.gr/doc/BBB"},
    ]
    signals = [
        {"_id": "s1", "subject": "Ανάληψη υποχρέωσης έργου ΟΠΣ 6001234",
         "organization": "Δήμος Χ", "signal_type": "ανάληψη υποχρέωσης",
         "issue_date": _dt("2026-01-15T10:00:00+00:00"), "url": "https://diavgeia.gov.gr/doc/CCC"},
        {"_id": "s2", "subject": "Εγκρίνεται η σκοπιμότητα προμήθειας αναλώσιμων",
         "organization": "Νοσοκομείο Θ", "signal_type": "έγκριση σκοπιμότητας",
         "issue_date": _dt("2026-02-01T10:00:00+00:00"), "url": "https://diavgeia.gov.gr/doc/DDD"},
    ]
    tenders = [
        {"_id": "t1", "title": "Διακήρυξη 12/2026 — πράξη ΟΠΣ 6001234",
         "authority_name": "Δήμος Χ",
         "published_at": _dt("2026-08-01T10:00:00+00:00"), "url": "https://x"},
    ]
    identifiers = [
        {"source": "funding_calls", "source_id": "f1", "identifier_type": "ops", "value": "6001234"},
        {"source": "pre_tender_signals", "source_id": "s1", "identifier_type": "ops", "value": "6001234"},
        {"source": "tenders", "source_id": "t1", "identifier_type": "ops", "value": "6001234"},
        {"source": "tenders", "source_id": "t1", "identifier_type": "proclamation", "value": "12/2026"},
        {"source": "funding_calls", "source_id": "f2", "identifier_type": "ops", "value": "9999999"},
        # αναφορά ΑΔΑ σε 2 docs χωρίς κωδικό — θα έπρεπε να συνδεθεί ΑΝ είχε κωδικό
        {"source": "pre_tender_signals", "source_id": "s2", "identifier_type": "ada", "value": "ΨΞ4Ρ46ΜΤΛΡ-Α7Χ"},
    ]
    db = FakeDB({
        "document_identifiers": FakeColl(identifiers),
        "funding_calls": FakeColl(funding),
        "pre_tender_signals": FakeColl(signals),
        "tenders": FakeColl(tenders),
        "projects": FakeColl(),
    })
    return db, identifiers


def test_stage_rank():
    assert _rank("funding_call") < _rank("included") < _rank("tendered")


def test_stage_for_source():
    assert _stage_for_source("funding_calls", {"call_type": "απόφαση ένταξης"}) == "included"
    assert _stage_for_source("funding_calls", {"call_type": "πρόσκληση χρηματοδότησης"}) == "funding_call"
    assert _stage_for_source("pre_tender_signals", {"signal_type": "ανάληψη υποχρέωσης"}) == "commitment"
    assert _stage_for_source("tenders", {}) == "tendered"


def test_build_projects_ground_truth(monkeypatch):
    db, _ = _make_fixture()

    import backend.core.agent.project_graph as pg

    monkeypatch.setattr(pg, "get_db", lambda: db)

    stats = asyncio.run(build_projects_from_identifiers())
    assert stats["projects"] == 2

    projects = {p["key"]: p for p in db["projects"].docs}
    pa = projects["ops:6001234"]
    assert pa["current_stage"] == "tendered"
    assert pa["outcome"] == "tendered"
    assert pa["documents_count"] == 3
    assert pa["proclamations"] == ["12/2026"]
    stages = [s["stage"] for s in pa["stage_history"]]
    assert "included" in stages and "commitment" in stages and "tendered" in stages

    pb = projects["ops:9999999"]
    assert pb["current_stage"] == "included"
    assert pb["outcome"] == "pending"
    assert pb["documents_count"] == 1

    # η μονή ΑΔΑ αναφορά χωρίς κωδικό ΔΕΝ δημιούργησε project
    assert len(projects) == 2


def test_build_projects_idempotent(monkeypatch):
    db, _ = _make_fixture()

    import backend.core.agent.project_graph as pg

    monkeypatch.setattr(pg, "get_db", lambda: db)
    asyncio.run(build_projects_from_identifiers())
    first = len(db["projects"].docs)
    asyncio.run(build_projects_from_identifiers())
    assert len(db["projects"].docs) == first


def test_catalogue_doc_does_not_merge(monkeypatch):
    """Πρόσκληση-κατάλογος με ΛΙΣΤΑ ΟΠΣ δεν ενώνει έργα (υπερ-συγχώνευση)."""
    funding = [
        {"_id": "f1", "subject": "Απόφαση ένταξης έργου ΟΠΣ 11111",
         "organization": "Δήμος Α", "call_type": "απόφαση ένταξης",
         "issue_date": _dt("2025-01-01T10:00:00+00:00"), "url": "https://x/1"},
        {"_id": "f2", "subject": "Απόφαση ένταξης έργου ΟΠΣ 22222",
         "organization": "Δήμος Β", "call_type": "απόφαση ένταξης",
         "issue_date": _dt("2025-01-02T10:00:00+00:00"), "url": "https://x/2"},
        {"_id": "fcat", "subject": "Πρόσκληση ΠΠΑ — κατάλογος έργων",
         "organization": "Περιφέρεια", "call_type": "πρόσκληση χρηματοδότησης",
         "issue_date": _dt("2024-12-01T10:00:00+00:00"), "url": "https://x/cat"},
    ]
    identifiers = [
        {"source": "funding_calls", "source_id": "f1", "identifier_type": "ops", "value": "11111"},
        {"source": "funding_calls", "source_id": "f2", "identifier_type": "ops", "value": "22222"},
    ]
    # κατάλογος: 6+ κωδικοί σε ΕΝΑ έγγραφο → ΔΕΝ δημιουργεί ακμές
    for code in ("11111", "22222", "33333", "44444", "55555", "66666"):
        identifiers.append(
            {"source": "funding_calls", "source_id": "fcat",
             "identifier_type": "ops", "value": code})

    db = FakeDB({
        "document_identifiers": FakeColl(identifiers),
        "funding_calls": FakeColl(funding),
        "pre_tender_signals": FakeColl(),
        "tenders": FakeColl(),
        "projects": FakeColl(),
    })

    import backend.core.agent.project_graph as pg

    monkeypatch.setattr(pg, "get_db", lambda: db)
    stats = asyncio.run(build_projects_from_identifiers())

    # 2 ξεχωριστά έργα — ΟΧΙ ένα γιγάντιο μέσω του καταλόγου
    assert stats["projects"] == 2
    keys = {p["key"] for p in db["projects"].docs}
    assert keys == {"ops:11111", "ops:22222"}
