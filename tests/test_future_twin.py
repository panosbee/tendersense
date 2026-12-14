"""Future Tender Twin — tests: envelope, abstention, generator, snapshots."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from backend.core.agent.future_twin import (
    PredictedField,
    abstained_field,
    deterministic_field,
    statistical_field,
)
from backend.core.agent.future_twin.service import generate_twin


def _dt(s):
    return datetime.fromisoformat(s)


class FakeCursor:
    def __init__(self, docs, sort_key=None, limit=None):
        self._docs = docs

    async def to_list(self, n=None):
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
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, q=None, sort=None, limit=None):
        docs = [d for d in self.docs if _match(d, q or {})]
        if sort:
            key, direction = sort[0]
            docs = sorted(docs, key=lambda d: d.get(key, ""), reverse=(direction < 0))
        return FakeCursor(docs)

    async def find_one(self, q, sort=None):
        docs = [d for d in self.docs if _match(d, q or {})]
        if sort:
            key, direction = sort[0]
            docs = sorted(docs, key=lambda d: d.get(key, ""), reverse=(direction < 0))
        return docs[0] if docs else None

    async def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if _match(d, q):
                d.update(upd.get("$set") or {})
                return
        if upsert:
            new = dict(q)
            new.update(upd.get("$set") or {})
            self.docs.append(new)

    async def insert_one(self, doc):
        self.docs.append(doc)

    async def count_documents(self, q=None):
        return len(self.docs) if q is None else len([d for d in self.docs if _match(d, q)])


class FakeDB:
    def __init__(self, colls):
        self.colls = colls

    def __getitem__(self, name):
        if name not in self.colls:
            self.colls[name] = FakeColl()
        return self.colls[name]


def _match(d, q):
    if "$or" in q:
        return any(_match(d, sub) for sub in q["$or"])
    for k, v in q.items():
        if k in ("$or",):
            continue
        if d.get(k) != v:
            return False
    return True


def test_amount_extractor():
    from backend.core.agent.future_twin.service import extract_amount_from_text

    assert extract_amount_from_text("προϋπολογισμού 4.200.000,00 €") == 4_200_000.0
    assert extract_amount_from_text("συνολικής δαπάνης ύψους € 850.000") == 850_000.0
    assert extract_amount_from_text("το έργο εντάσσεται με ποσό 1.234.567,89 ευρώ") == 1_234_567.89
    # χωρίς λέξη-κλειδί → τίποτα (τηλέφωνα, αριθμοί δε μετράνε)
    assert extract_amount_from_text("Τηλ. 2813404529") is None
    assert extract_amount_from_text("") is None
    # μέγιστο από πολλά
    t = "προϋπολογισμός 100.000 € · επιλέξιμη δαπάνη 500.000 €"
    assert extract_amount_from_text(t) == 500_000.0


def test_envelope_confidence_never_1():
    f = deterministic_field(value="x", confidence=1.0)
    assert f.confidence <= 0.98
    assert f.to_dict()["confidence"] <= 0.98


def test_abstained_field_clears_value():
    f = abstained_field("δεν έχουμε δείγμα")
    assert f.abstained is True
    assert f.value is None
    assert f.abstention_reason == "δεν έχουμε δείγμα"


def test_statistical_field_abstains_below_10():
    f = statistical_field(value="window", lower="a", upper="b", n=3)
    assert f.abstained is True
    f2 = statistical_field(value="window", lower="a", upper="b", n=11)
    assert f2.abstained is False
    assert f2.confidence <= 0.9


def _fixture() -> FakeDB:
    projects = [{
        "key": "ops:111",
        "canonical_title": "Ψηφιακός μετασχηματισμός δήμου",
        "authorities": ["Δήμος Χ"],
        "mis_codes": ["111"],
        "stage_history": [
            {"stage": "included", "date": _dt("2026-01-10T00:00:00+00:00"),
             "source": "funding_calls", "source_id": "f1"},
        ],
    }]
    funding = [{"_id": "f1", "subject": "Ένταξη ΟΠΣ 111", "amount_eur": 420_000,
                "organization": "Δήμος Χ", "call_type": "απόφαση ένταξης"}]
    transitions = [  # n=2 → αποχή (κάτω από MIN_N)
        {"from_stage": "included", "to_stage": "tendered", "days_elapsed": 300},
        {"from_stage": "included", "to_stage": "tendered", "days_elapsed": 400},
    ]
    return FakeDB({
        "projects": FakeColl(projects),
        "funding_calls": FakeColl(funding),
        "pre_tender_signals": FakeColl(),
        "tenders": FakeColl(),
        "project_transitions": FakeColl(transitions),
        "future_twins": FakeColl(),
        "forecast_snapshots": FakeColl(),
    })


def test_generate_twin_ground_truth(monkeypatch):
    db = _fixture()

    import backend.core.agent.future_twin.service as svc

    monkeypatch.setattr(svc, "get_db", lambda: db)
    twin = asyncio.run(svc.generate_twin("ops:111"))
    assert twin["status"] == "ACTIVE"
    assert twin["version"] == 1
    fields = twin["fields"]
    # n=2 <10 → publication window ΑΠΟΧΗ (τίμια, όχι ψεύτικο παράθυρο)
    assert fields["publication_window"]["abstained"] is True
    # budget: deterministic από το funding doc
    assert fields["budget"]["abstained"] is False
    assert fields["budget"]["value"]["last"] == 420_000
    # lots/eligibility/incumbents: v1 αποχή
    assert fields["lots"]["abstained"] is True
    assert fields["eligibility"]["abstained"] is True
    # snapshot immutable δημιουργήθηκε
    snaps = [s for s in db["forecast_snapshots"].docs]
    assert len(snaps) == 1


def test_generate_twin_versions(monkeypatch):
    db = _fixture()

    import backend.core.agent.future_twin.service as svc

    monkeypatch.setattr(svc, "get_db", lambda: db)
    asyncio.run(svc.generate_twin("ops:111"))
    asyncio.run(svc.generate_twin("ops:111"))
    twin = db["future_twins"].docs[0]
    assert twin["version"] == 2
    snaps = db["forecast_snapshots"].docs
    assert len(snaps) == 2  # ιστορικό διατηρείται — ποτέ overwrite


def test_generate_twin_resolves_when_tendered(monkeypatch):
    db = _fixture()
    db["projects"].docs[0]["stage_history"].append(
        {"stage": "tendered", "date": _dt("2026-08-01T00:00:00+00:00"),
         "source": "tenders", "source_id": "t1"})

    import backend.core.agent.future_twin.service as svc

    monkeypatch.setattr(svc, "get_db", lambda: db)
    twin = asyncio.run(svc.generate_twin("ops:111"))
    assert twin["status"] == "RESOLVED"
