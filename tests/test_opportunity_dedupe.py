"""Tests για το dedup των opportunities ανά tender (ένα row ανά ευκαιρία)."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.api.opportunities import (
    _effective_deadline,
    _group_best_by_tender,
)


def _m(tid, score, sku="P"):  # noqa: ANN001
    return {"tender_id": tid, "score": score, "product_sku": sku}


def test_groups_by_tender_best_first() -> None:
    grouped = _group_best_by_tender(
        [_m("t1", 0.70, "A"), _m("t1", 0.95, "B"), _m("t2", 0.50, "C")])
    assert len(grouped) == 2
    groups = list(grouped.values())
    t1 = next(g for g in groups if len(g) == 2)
    assert t1[0]["product_sku"] == "B"  # best πρώτο
    assert [m["score"] for m in t1] == [0.95, 0.70]


def test_missing_tender_id_skipped() -> None:
    assert _group_best_by_tender([{"score": 0.9}]) == {}
    assert _group_best_by_tender([]) == {}


def test_none_score_safe() -> None:
    grouped = _group_best_by_tender([{"tender_id": "t", "score": None}])
    group = next(iter(grouped.values()))
    assert group[0]["score"] is None


def test_single_match_group() -> None:
    grouped = _group_best_by_tender([_m("t1", 0.8)])
    assert len(grouped) == 1
    assert len(next(iter(grouped.values()))) == 1


def test_same_work_different_tender_docs_merged() -> None:
    """Ίδιο έργο από 2 πηγές/διαδικασίες (διαφορετικά tender_id, ίδιος τίτλος
    + ποσό + φορέας) → ΕΝΑ group (canonical key)."""
    a = {"tender_id": "docA", "score": 0.9,
         "tender_title": "Προμήθεια εξοπλισμού e-ΚΠΓ",
         "tender_authority_name": "ΙΤΥΕ ΔΙΟΦΑΝΤΟΣ",
         "tender_estimated_value_eur": 1520160.0, "product_sku": "P1"}
    b = {"tender_id": "docB", "score": 0.98,
         "tender_title": "  προμήθεια   εξοπλισμού e-κπγ ",
         "tender_authority_name": "ιτυε διοφαντος",
         "tender_estimated_value_eur": 1520160.0, "product_sku": "P2"}
    grouped = _group_best_by_tender([a, b])
    assert len(grouped) == 1
    group = next(iter(grouped.values()))
    assert len(group) == 2
    assert group[0]["product_sku"] == "P2"  # best score πρώτο


def test_different_value_not_merged() -> None:
    a = {"tender_id": "a", "score": 0.9, "tender_title": "Έργο X",
         "tender_authority_name": "Φορέας", "tender_estimated_value_eur": 100.0}
    b = {"tender_id": "b", "score": 0.9, "tender_title": "Έργο X",
         "tender_authority_name": "Φορέας", "tender_estimated_value_eur": 200.0}
    assert len(_group_best_by_tender([a, b])) == 2


def test_missing_title_or_value_falls_back_to_id() -> None:
    a = {"tender_id": "a", "score": 0.9}
    b = {"tender_id": "b", "score": 0.8, "tender_title": "X"}
    grouped = _group_best_by_tender([a, b])
    assert len(grouped) == 2  # χωρίς τίτλο+ποσό → per tender_id


def test_effective_deadline_takes_max() -> None:
    d1 = datetime(2026, 10, 9, tzinfo=timezone.utc)
    d2 = datetime(2026, 10, 27, tzinfo=timezone.utc)
    assert _effective_deadline(
        [{"tender_deadline": d1}, {"tender_deadline": d2}]) == d2


def test_effective_deadline_ignores_none_docs() -> None:
    """Doc χωρίς ημερομηνία (τροποποίηση) δεν πρέπει να κρύβει την προθεσμία
    άλλου doc της ίδιας διαδικασίας."""
    d = datetime(2026, 10, 9, tzinfo=timezone.utc)
    assert _effective_deadline(
        [{"tender_deadline": None}, {"tender_deadline": d}]) == d


def test_effective_deadline_none_when_missing() -> None:
    assert _effective_deadline([{}, {"tender_deadline": None}]) is None
