"""Tests — Slice 5: canonical types + orphan backfill + person dedup."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.semantic.canonical import (
    CANONICAL_TYPES,
    canonical_key,
    is_meaningful,
)


# ── CANONICAL_TYPES: οι 4 «λησμονημένοι» τύποι ───────────────────────────


def test_canonical_types_include_previously_ignored():
    for t in ("project", "facility", "sector", "date"):
        assert t in CANONICAL_TYPES


@pytest.mark.parametrize("etype,text", [
    ("project", "ΕΡΓΟ ΑΝΑΠΛΑΣΗΣ ΠΛΑΤΕΙΑΣ"),
    ("facility", "Εκτροφείο Θηραμάτων Καλουσίου"),
    ("sector", "Υγεία"),
    ("date", "07/10/2026"),
])
def test_canonical_key_works_for_new_types(etype, text):
    key = canonical_key(etype, text)
    assert key and len(key) >= 2


def test_is_meaningful_default_true_for_new_types():
    assert is_meaningful("project", "εργο αναπλασησ") is True
    assert is_meaningful("sector", "υγεια") is True


# ── _backfill_orphan_edges ───────────────────────────────────────────────


class _EdgesCol:
    def __init__(self, src_rows=None, dst_rows=None):
        self.src_rows = src_rows or []
        self.dst_rows = dst_rows or []
        self.updates = []

    def aggregate(self, pipeline, **kw):
        m = pipeline[0]["$match"]
        return self.src_rows if "src_canonical" in m else self.dst_rows

    def update_many(self, query, update):
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=2)


class _EccCol:
    def __init__(self, mapping):
        self.mapping = mapping

    def find_one(self, query, projection=None):
        return self.mapping.get((query.get("entity_type"),
                                 query.get("normalized")))


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


def test_reset_unsets_all_types():
    """Regression: το reset ΠΡΕΠΕΙ να ξε-μαρκάρει ΟΛΟΥΣ τους τύπους —
    πριν ξε-μαρκάρει μόνο org/location και τα άλλα έμεναν μόνιμα αδύνατο
    να ξανα-κανονικοποιηθούν (χωρίς entity_canonical εγγραφή!)."""
    from scripts.canonicalize_worker import _reset_canonicalization

    class _Col:
        def __init__(self):
            self.calls = []

        def delete_many(self, q):
            self.calls.append(("del", q))
            return SimpleNamespace(modified_count=0)

        def update_many(self, q, u):
            self.calls.append(("upd", q, u))
            return SimpleNamespace(modified_count=0)

    db = {"entity_canonical": _Col(), "market_entities": _Col(),
          "market_edges": _Col()}
    _reset_canonicalization(db)
    ent_upd = [c for c in db["market_entities"].calls if c[0] == "upd"]
    assert ent_upd and ent_upd[0][1] == {}  # ΟΛΟΙ οι τύποι, όχι $in!
    assert "canonicalized_at" in ent_upd[0][2]["$unset"]


def test_backfill_orphan_edges():
    from scripts.canonicalize_worker import _backfill_orphan_edges

    edges = _EdgesCol(
        src_rows=[{"_id": {"t": "organization", "n": "γονατησ"}, "c": 5}],
        dst_rows=[{"_id": {"t": "date", "n": "07/10/2026"}, "c": 3},
                  {"_id": {"t": "unknown", "n": "x"}, "c": 1}],
    )
    ecc = _EccCol({
        ("organization", "γονατησ"): {
            "canonical_key": "γονατησ", "canonical_name": "ΓΟΝΑΤΗΣ",
            "generic": False},
        ("date", "07/10/2026"): {
            "canonical_key": "07/10/2026", "canonical_name": "07/10/2026",
            "generic": True},
    })
    db = _Db({"market_edges": edges, "entity_canonical": ecc})

    updated = _backfill_orphan_edges(db)
    # 2 update_many (organization + date) × modified=2 — το unknown λείπει
    assert updated == 4
    assert len(edges.updates) == 2
    q0, u0 = edges.updates[0]
    assert q0 == {"src_type": "organization", "src_normalized": "γονατησ",
                  "src_canonical": None}
    assert u0["$set"]["src_canonical"] == "γονατησ"
    q1, u1 = edges.updates[1]
    assert u1["$set"]["dst_canonical"] == "07/10/2026"
    assert u1["$set"]["has_generic_endpoint"] is True
