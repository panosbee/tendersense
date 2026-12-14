"""Tests — gemi_owners (ΓΕΜΗ ownership: pure + enrich_batch fake DB)."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.core.market_graph import gemi_owners as g

NOW = datetime(2026, 10, 15, tzinfo=UTC)


# ── person_key / _parse_pct ──────────────────────────────────────────────


def test_person_key_folds():
    assert g.person_key("ΝΕΜΠΗΣ ΚΩΝΣΤΑΝΤΙΝΟΣ") == "person:νεμπησ κωνσταντινοσ"
    assert g.person_key("  Νεμπής   Κωνσταντίνος  ") == (
        "person:νεμπησ κωνσταντινοσ")
    assert g.person_key("") == ""
    assert g.person_key(None) == ""


def test_person_key_parenthetical_variants_merge():
    # ΓΕΜΗ: balanced ΚΑΙ unbalanced variants → ΙΔΙΟ κλειδί (Slice 5 dedup!)
    a = g.person_key("STATERIA HOLDINGS LIMITED (ΣΤΑΤΕΡΙΑ ΧΟΛΝΤΙΝΓΚ")
    b = g.person_key("STATERIA HOLDINGS LIMITED")
    c = g.person_key("STATERIA HOLDINGS LIMITED (ΣΤΑΤΕΡΙΑ ΧΟΛΝΤΙΝΓΚ)")
    assert a == b == c == "person:stateria holdings limited"


@pytest.mark.parametrize("raw,expected", [
    ("-", None), ("", None), (None, None), (0, None), (101, None),
    (50, 50.0), (50.0, 50.0), ("50", 50.0), ("25,5", 25.5),
    ("100%", 100.0), (True, None),
])
def test_parse_pct(raw, expected):
    assert g._parse_pct(raw) == expected


# ── extract_owners ───────────────────────────────────────────────────────


def test_extract_owners_mixed():
    company = {"persons": [
        {"personName": "ΝΕΜΠΗΣ ΚΩΝΣΤΑΝΤΙΝΟΣ", "businessName": None,
         "role": "Πρόεδρος", "percentage": "-",
         "category": "Διοικητικό συμβούλιο"},
        {"personName": "", "businessName": "ΟΤΕ Α.Ε.",
         "role": "Μέτοχος", "percentage": "100",
         "vatNumber": "094019245"},
        {"personName": "ΠΑΠΑΔΟΠΟΥΛΟΣ ΓΙΩΡΓΟΣ", "businessName": "None",
         "role": "Μέτοχος", "percentage": "25,5"},
        {"personName": "ΑΒ", "businessName": None},  # πολύ μικρό όνομα
    ]}
    owners = g.extract_owners(company)
    assert len(owners) == 3
    o1, o2, o3 = owners
    # Board χωρίς ποσοστό → governance
    assert o1["kind"] == "person" and o1["pct"] is None
    assert o1["key"] == "person:νεμπησ κωνσταντινοσ"
    # Νομικό με ΑΦΜ → company node με vat key
    assert o2["kind"] == "company" and o2["key"] == "094019245"
    assert o2["pct"] == 100.0 and o2["legal"] is True
    # businessName 'None' string → φυσικό πρόσωπο
    assert o3["kind"] == "person" and o3["pct"] == 25.5


# ── build_owner_edges ────────────────────────────────────────────────────


def test_build_owner_edges_pct_and_subsidiary_rule():
    owners = [
        {"name": "ΟΤΕ Α.Ε.", "key": "094019245", "kind": "company",
         "pct": 100.0, "role": "Μέτοχος"},
        {"name": "ΠΑΠΑΔΟΠΟΥΛΟΣ", "key": "person:παπαδοπουλοσ",
         "kind": "person", "pct": 25.5, "role": "Μέτοχος"},
        {"name": "ΝΕΜΠΗΣ", "key": "person:νεμπησ", "kind": "person",
         "pct": None, "role": "Πρόεδρος"},
    ]
    edges = g.build_owner_edges(vat="111111111", company_name="TEST AE",
                                owners=owners, now=NOW)
    rels = [(e["relation"], e["src_key"], e["dst_key"]) for e in edges]
    assert ("SHAREHOLDER_OF", "094019245", "111111111") in rels
    assert ("SHAREHOLDER_OF", "person:παπαδοπουλοσ", "111111111") in rels
    # pct≥50 → και SUBSIDIARY_OF (ανεστραμμένο)
    assert ("SUBSIDIARY_OF", "111111111", "094019245") in rels
    # 25.5% → ΚΑΝΕΝΑ subsidiary
    assert ("SUBSIDIARY_OF", "111111111", "person:παπαδοπουλοσ") not in rels
    # Χωρίς ποσοστό → ΚΑΝΕΝΑ edge (governance ≠ ownership)
    assert all("νεμπησ" not in (e["src_key"] + e["dst_key"]) for e in edges)
    assert len(edges) == 3


# ── enrich_batch (fake DB + fake GEMI) ───────────────────────────────────


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    def __aiter__(self):
        self._it = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.updates = []
        self.bulk_ops = []

    def find(self, query=None, projection=None, **kw):
        return _Cur(self.docs)

    async def update_one(self, query, update, upsert=False, **kw):
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=1)

    async def bulk_write(self, ops, ordered=False):
        self.bulk_ops.append(list(ops))
        return SimpleNamespace(upserted_count=len(ops), modified_count=0)


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


@pytest.mark.asyncio
async def test_enrich_batch_end_to_end_fake(monkeypatch):
    companies = _Col([{"vat": "094019245", "name": "ΟΤΕ ΑΕ",
                       "pagerank": 0.01}])
    edges = _Col()
    db = _Db({"market_companies": companies, "market_graph_edges": edges})
    monkeypatch.setattr(g, "get_db", lambda: db)

    fake_company = {"arGemi": "1037501000", "persons": [
        {"personName": "", "businessName": "STATE HOLDINGS",
         "role": "Μέτοχος", "percentage": "100", "vatNumber": "999888777"},
    ]}

    from backend.core.investsense import gemi as real_gemi

    async def fake_get(afm):
        return fake_company

    monkeypatch.setattr(real_gemi, "get_company_by_afm", fake_get)
    monkeypatch.setattr(real_gemi, "normalize_company",
                        lambda d: {"ar_gemi": d.get("arGemi"),
                                   "status": "Ενεργή", "legal_type": "ΑΕ"})

    stats = await g.enrich_batch(limit=5)
    assert stats["enriched"] == 1
    assert stats["owner_edges"] == 2  # 100% → SHAREHOLDER_OF + SUBSIDIARY_OF

    q, upd = companies.updates[0]
    assert q == {"vat": "094019245"}
    gel = upd["$set"]["gemi"]
    assert gel["found"] is True and gel["ar_gemi"] == "1037501000"
    assert gel["persons"][0]["pct"] == 100.0

    ops = edges.bulk_ops[0]
    rels = sorted(op._doc["$set"]["relation"] for op in ops)
    assert rels == ["SHAREHOLDER_OF", "SUBSIDIARY_OF"]


@pytest.mark.asyncio
async def test_enrich_batch_not_found_marks_checked(monkeypatch):
    companies = _Col([{"vat": "111111111", "name": "X", "pagerank": 0.0}])
    db = _Db({"market_companies": companies, "market_graph_edges": _Col()})
    monkeypatch.setattr(g, "get_db", lambda: db)

    from backend.core.investsense import gemi as real_gemi

    async def none_get(afm):
        return None

    monkeypatch.setattr(real_gemi, "get_company_by_afm", none_get)
    stats = await g.enrich_batch(limit=5)
    assert stats["not_found"] == 1 and stats["enriched"] == 0
    _, upd = companies.updates[0]
    assert upd["$set"]["gemi"]["found"] is False
