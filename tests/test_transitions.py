"""Γ2/Γ3 — δοκιμές πιθανοτικού resolver και πίνακα μεταβάσεων (ground truth)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from backend.core.agent.project_graph import (
    _cpv_overlap,
    _fold_authority,
    _match_score,
    _title_sim,
    link_uncoded_documents,
)
from backend.core.agent.transitions import (
    build_transitions,
    forecast_publications,
    publication_probability,
    transition_stats,
)


class FakeCursor:
    def __init__(self, docs):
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

    def find(self, q):
        return FakeCursor([d for d in self.docs if _match(d, q)])

    async def find_one(self, q, proj=None):
        for d in self.docs:
            if _match(d, q):
                return d
        return None

    async def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if _match(d, q):
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                if "$push" in upd:
                    for k, v in upd["$push"].items():
                        d.setdefault(k, []).append(v)
                return
        if upsert:
            new = dict(q)
            new.update(upd.get("$set") or {})
            self.docs.append(new)

    async def insert_many(self, rows):
        self.docs.extend(rows)

    async def delete_many(self, q):
        self.docs = [d for d in self.docs if not _match(d, q)]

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
        if k in ("$or", "$and"):
            continue
        if k == "_id":
            if d.get("_id") != v:
                return False
        elif isinstance(v, dict) and "$ne" in v:
            if d.get(k) == v["$ne"] or d.get(k) is None:
                return False
        elif isinstance(v, dict) and "$exists" in v:
            has = k in d and d.get(k) is not None
            if v["$exists"] and not has:
                return False
            if not v["$exists"] and has:
                return False
        elif d.get(k) != v:
            return False
    return True


def _dt(s):
    return datetime.fromisoformat(s)


def test_fold_authority():
    assert _fold_authority("Δήμος Χανίων") == _fold_authority("ΔΗΜΟΣ ΧΑΝΙΩΝ")
    assert _fold_authority("Ν.Π.Δ.Δ. Δήμου Χ") == _fold_authority("Ν Π Δ Δ δήμου Χ")


def test_title_sim():
    assert _title_sim("Αναβάθμιση υποδομών του δήμου", "Αναβάθμιση υποδομών Δήμου") > 0.5
    assert _title_sim("προμήθεια γάλακτος", "ανάπτυξη λογισμικού") == 0.0


def test_cpv_overlap():
    assert _cpv_overlap(["72000000"], ["72260000"]) == 1.0  # ίδιο root 72
    assert _cpv_overlap(["72000000"], ["33000000"]) == 0.0


def test_match_score_weights():
    project = {
        "canonical_title": "Αναβάθμιση πληροφοριακών υποδομών δήμου",
        "authorities": ["Δήμος Χ"],
        "cpv_all": ["72000000"],
        "budget_current": 1_000_000,
        "first_seen": _dt("2025-01-01T00:00:00+00:00"),
        "stage_history": [],
    }
    perfect = _match_score(
        "Αναβάθμιση πληροφοριακών υποδομών δήμου",
        "Δήμος Χ", ["72260000"], 900_000, _dt("2025-06-01T00:00:00+00:00"), project)
    assert perfect >= 0.90, perfect

    wrong = _match_score(
        "Προμήθεια γάλακτος", "Νοσοκομείο Θ", ["15000000"], 50_000,
        _dt("2024-01-01T00:00:00+00:00"), project)
    assert wrong < 0.30, wrong


def test_link_uncoded_documents_zones(monkeypatch):
    projects = [{
        "key": "ops:111",
        "canonical_title": "Αναβάθμιση πληροφοριακών υποδομών δήμου",
        "authorities": ["Δήμος Χ"],
        "cpv_all": ["72000000"],
        "budget_current": 1_000_000,
        "first_seen": _dt("2025-01-01T00:00:00+00:00"),
        "stage_history": [],
        "mis_codes": ["111"],
    }]
    # tenders: ένας σχεδόν σίγουρος, ένας οριακός, ένας άσχετος
    tenders = [
        {"_id": "t1", "title": "Αναβάθμιση πληροφοριακών υποδομών δήμου",
         "authority_name": "Δήμος Χ", "cpv_codes": ["72260000"],
         "estimated_value_eur": 950_000,
         "published_at": _dt("2025-06-01T00:00:00+00:00")},
        {"_id": "t2", "title": "Συντήρηση συστημάτων πληροφορικής",
         "authority_name": "Δήμος Χ", "cpv_codes": ["72260000"],
         "estimated_value_eur": 1_400_000,
         "published_at": _dt("2025-08-01T00:00:00+00:00")},
        {"_id": "t3", "title": "Προμήθεια γάλακτος",
         "authority_name": "Νοσοκομείο Θ", "cpv_codes": ["15000000"],
         "estimated_value_eur": 30_000,
         "published_at": _dt("2025-09-01T00:00:00+00:00")},
    ]
    db = FakeDB({
        "projects": FakeColl(projects),
        "tenders": FakeColl(tenders),
        "pre_tender_signals": FakeColl(),
        "project_review_queue": FakeColl(),
    })

    import backend.core.agent.project_graph as pg

    monkeypatch.setattr(pg, "get_db", lambda: db)
    stats = asyncio.run(link_uncoded_documents())

    assert stats["linked"] >= 1  # t1 auto-linked
    assert stats["queued"] >= 1  # t2 στο review queue
    # t3 σιωπή (score < 0.60)
    # το linked tender πήρε στάδιο tendered
    stages = [s.get("stage") for s in (db["projects"].docs[0].get("stage_history") or [])]
    assert "tendered" in stages


def _transition_fixture() -> FakeDB:
    projects = [
        {"key": "ops:A", "canonical_title": "Έργο Α", "authorities": ["Δήμος Χ"],
         "stage_history": [
             {"stage": "included", "date": _dt("2024-01-01T00:00:00+00:00"), "source": "funding_calls"},
             {"stage": "tendered", "date": _dt("2025-02-01T00:00:00+00:00"), "source": "tenders"},
         ]},
        {"key": "ops:B", "canonical_title": "Έργο Β", "authorities": ["Δήμος Χ"],
         "stage_history": [
             {"stage": "included", "date": _dt("2024-03-01T00:00:00+00:00"), "source": "funding_calls"},
             {"stage": "tendered", "date": _dt("2025-05-01T00:00:00+00:00"), "source": "tenders"},
         ]},
        {"key": "ops:C", "canonical_title": "Έργο Γ — μισό", "authorities": ["Δήμος Ψ"],
         "stage_history": [
             {"stage": "included", "date": _dt("2024-06-01T00:00:00+00:00"), "source": "funding_calls"},
         ]},
    ]
    return FakeDB({
        "projects": FakeColl(projects),
        "project_transitions": FakeColl(),
    })


def test_build_transitions(monkeypatch):
    db = _transition_fixture()

    import backend.core.agent.transitions as tr

    monkeypatch.setattr(tr, "get_db", lambda: db)
    stats = asyncio.run(build_transitions())
    assert stats["transitions"] == 2  # μόνο κλειστές αλυσίδες
    assert all(t["from_stage"] == "included" and t["to_stage"] == "tendered"
               for t in db["project_transitions"].docs)


def test_transition_stats(monkeypatch):
    db = _transition_fixture()

    import backend.core.agent.transitions as tr

    monkeypatch.setattr(tr, "get_db", lambda: db)
    asyncio.run(build_transitions())
    stats = asyncio.run(transition_stats())
    row = next(r for r in stats["items"]
               if r["from_stage"] == "included" and r["to_stage"] == "tendered")
    assert row["n"] == 2
    # 396 και 426 μέρες → διάμεσος ~411
    assert 380 <= row["median_days"] <= 450


def test_publication_probability_with_negatives(monkeypatch):
    db = _transition_fixture()

    import backend.core.agent.transitions as tr

    monkeypatch.setattr(tr, "get_db", lambda: db)
    asyncio.run(build_transitions())
    r = asyncio.run(publication_probability())
    # n=2 κλειστές < 10 → τίμια αποχή, ΟΧΙ ψεύτικο ποσοστό
    assert r["p"] is None
    assert "τίμια αποχή" in r["note"]


def test_forecast_publications(monkeypatch):
    db = _transition_fixture()

    import backend.core.agent.transitions as tr

    monkeypatch.setattr(tr, "get_db", lambda: db)
    asyncio.run(build_transitions())
    r = asyncio.run(forecast_publications())
    # n<10 → καμία «πρόβλεψη» με ψεύτικη βεβαιότητα
    assert r["items"] == []
    assert r["n"] == 2
    assert "τίμια αποχή" in r["note"]


def _rich_fixture() -> FakeDB:
    """12 κλειστές αλυσίδες (n≥10) — ο πίνακας ΜΠΟΡΕΙ να μιλήσει."""
    projects = []
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    for i in range(12):
        projects.append({
            "key": f"ops:{i}",
            "canonical_title": f"Έργο {i}",
            "authorities": ["Δήμος Χ"],
            "stage_history": [
                {"stage": "included", "date": base,
                 "source": "funding_calls"},
                {"stage": "tendered",
                 "date": base + __import__("datetime").timedelta(days=200 + i * 20),
                 "source": "tenders"},
            ],
        })
    # ένα μισό έργο για forecast
    projects.append({
        "key": "ops:half",
        "canonical_title": "Μισό έργο",
        "authorities": ["Δήμος Ψ"],
        "stage_history": [
            {"stage": "included",
             "date": datetime(2025, 6, 1, tzinfo=timezone.utc),
             "source": "funding_calls"},
        ],
    })
    return FakeDB({"projects": FakeColl(projects),
                   "project_transitions": FakeColl()})


def test_probability_and_forecast_with_rich_data(monkeypatch):
    import datetime as _dtmod

    db = _rich_fixture()

    import backend.core.agent.transitions as tr

    monkeypatch.setattr(tr, "get_db", lambda: db)
    asyncio.run(build_transitions())
    r = asyncio.run(publication_probability())
    assert r["n"] >= 10
    assert r["p"] is not None
    assert 0.5 <= r["p"] <= 1.0  # 12 κλειστές, το μισό δεν μέτρησε αρνητικό ακόμα
    f = asyncio.run(forecast_publications())
    assert any(i["project_key"] == "ops:half" for i in f["items"])
    assert f["n"] == 12
    assert f["median_days"] is not None
