"""Tests για το κοινό site-index layer (merge, pure)."""
from __future__ import annotations

from backend.core.fundsense.sources.searx_index import merge_site_results


def test_merge_dedupes_by_url_and_caps() -> None:
    searx = [
        {"title": "A", "url": "https://x/a", "content": "c1"},
        {"title": "B", "url": "https://x/b", "content": ""},
    ]
    ddgs = [
        {"title": "A duplicate", "url": "https://X/A", "content": "c2"},
        {"title": "C", "url": "https://x/c", "content": "c3"},
    ]
    rows = merge_site_results(searx, ddgs)
    assert [r["url"] for r in rows] == [
        "https://x/a", "https://x/b", "https://x/c"]
    assert rows[0]["title"] == "A"

    capped = merge_site_results(searx, ddgs, limit=2)
    assert len(capped) == 2


def test_merge_skips_incomplete_rows() -> None:
    rows = merge_site_results(
        [{"title": "", "url": "https://x/a"},
         {"title": "T", "url": ""},
         {"title": "T2", "url": "https://x/b"}])
    assert [r["url"] for r in rows] == ["https://x/b"]
