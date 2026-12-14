"""Tests: CPV-aware tender graph (pure)."""
from datetime import datetime, timezone

from backend.core.market_graph.tender_graph import (
    assemble_edges,
    build_similar_pairs,
    cpv_divisions,
)

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


def _tender(sid, codes, title="Test tender", source="kimdis"):
    return {"source": source, "source_id": sid, "title": title,
            "cpv_codes": codes}


def test_cpv_divisions():
    assert cpv_divisions(["72230000-6", "79411000-8"]) == {"72", "79"}


def test_similar_pairs_same_division():
    tender = [_tender("a", ["72230000-6"]), _tender("b", ["72240000-9"]),
              _tender("c", ["79411000-8"])]
    edges = build_similar_pairs(tender, now=NOW)
    pairs = {(e["src_key"], e["dst_key"]) for e in edges}
    assert ("kimdis:a", "kimdis:b") in pairs
    assert ("kimdis:b", "kimdis:a") in pairs
    assert not any("kimdis:c" in p for p in pairs)


def test_similar_pairs_scores_by_depth():
    tender = [_tender("a", ["72230000"]), _tender("b", ["72230000"]),
              _tender("c", ["72240000"])]
    edges = build_similar_pairs(tender, now=NOW)
    scores = {(e["src_key"], e["dst_key"]): e["score"] for e in edges}
    assert scores[("kimdis:a", "kimdis:b")] == 1.0
    assert scores[("kimdis:a", "kimdis:c")] == 0.5  # κοινό «722» (3ψήφιο group)


def test_similar_pairs_cap():
    tender = [_tender(str(i), ["72230000"]) for i in range(20)]
    edges = build_similar_pairs(tender, max_per_tender=3, now=NOW)
    from collections import Counter

    counts = Counter(e["src_key"] for e in edges)
    assert max(counts.values()) <= 3


def test_assemble_edges_tender_cpv():
    out = assemble_edges([_tender("a", ["72230000"])], [], now=NOW)
    rel = [e["relation"] for e in out["edges"]]
    assert "TENDER_CPV" in rel


def test_assemble_edges_company_cpv():
    rows = [{"_id": {"v": "094029552", "d": "72"}, "name": "Uni",
             "n": 10, "eur": 1000}]
    out = assemble_edges([], rows, now=NOW)
    edge = out["edges"][0]
    assert edge["relation"] == "COMPANY_CPV"
    assert edge["src_key"] == "094029552"
    assert edge["n_contracts"] == 10


def test_assemble_skips_bad_company_rows():
    rows = [{"_id": {"v": "", "d": "72"}, "n": 1, "eur": 1},
            {"_id": {"v": "123", "d": "7"}, "n": 1, "eur": 1}]
    out = assemble_edges([], rows, now=NOW)
    assert out["company_rows"] == 2
    assert all(e["relation"] != "COMPANY_CPV" for e in out["edges"])


def test_assemble_counts_similar():
    t = [_tender("a", ["72230000"]), _tender("b", ["72230000"])]
    out = assemble_edges(t, [], now=NOW)
    assert out["similar_edges"] == 2
