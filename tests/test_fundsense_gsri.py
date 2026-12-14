"""Tests για τον ΓΓΕΚ adapter (SearXNG index + Wayback, pure)."""
from __future__ import annotations

from backend.core.fundsense.sources.gsri import (
    is_funding_item,
    normalize,
    parse_searx_results,
    parse_wayback_feed,
    parse_wayback_posts,
)

SNAPSHOT_HTML = """
<html><body>
<a href="/web/20260907202246/https://gsri.gov.gr/prokiryxi-erevnitikon-programmaton-2026/">
  Προκήρυξη Ερευνητικών Προγραμμάτων 2026 — νέος κύκλος</a>
<a href="https://web.archive.org/web/20260907202246id_/https://gsri.gov.gr/prokiryxi-erevnitikon-programmaton-2026/">
  Προκήρυξη Ερευνητικών Προγραμμάτων 2026 — νέος κύκλος</a>
<a href="/web/20260907202246/https://gsri.gov.gr/category/nea-anakoinoseis/">
  Νέα Ανακοινώσεις</a>
<a href="/web/20260907202246/https://gsri.gov.gr/dealtio-typou-x/">
  Δελτίο τύπου για εκδήλωση</a>
<a href="/web/20260907202246/https://gsri.gov.gr/short/">Πρόσκληση</a>
<a href="/web/20260907202246/https://gsri.gov.gr/wp-content/uploads/a.pdf">
  Πρόσκληση χρηματοδότησης αρχείο</a>
</body></html>
"""

SEARX_PAYLOAD = {
    "results": [
        {"title": "3η Προκήρυξη Υποτροφιών ΕΛ.ΙΔ.Ε.Κ. για Υποψήφιους/ες "
                  "Διδάκτορες",
         "url": "https://gsri.gov.gr/3i-prokiryxi-ypotrofion-el-id-e-k/",
         "content": "Ανακοίνωση για υποτροφίες διδακτόρων."},
        {"title": "Προσκλήσεις – ΓΓΕΚ",
         "url": "https://gsri.gov.gr/proskliseis/", "content": "index"},
        {"title": "Ίδιο post με άλλο query",
         "url": "https://gsri.gov.gr/3i-prokiryxi-ypotrofion-el-id-e-k/?x=1",
         "content": ""},
        {"title": "Άσχετο", "url": "https://example.com/post-slug-long/",
         "content": ""},
    ]
}


def test_parse_searx_filters_index_and_dedupes() -> None:
    rows = parse_searx_results(SEARX_PAYLOAD)
    assert len(rows) == 1
    assert rows[0]["link"] == ("https://gsri.gov.gr/"
                               "3i-prokiryxi-ypotrofion-el-id-e-k")
    assert rows[0]["via"] == "searxng"


def test_parse_wayback_feed_sanitizes_ampersand() -> None:
    xml = """<?xml version="1.0"?><rss><channel>
    <item><title>Πρόσκληση χρηματοδότησης &amp; ανάπτυξης</title>
    <link>https://gsri.gov.gr/prosklisi-xrimatodotisis-anaptyxis/</link>
    <pubDate>Tue, 07 Oct 2026 09:00:00 +0300</pubDate></item>
    </channel></rss>"""
    rows = parse_wayback_feed(xml, snapshot_ts="20261007090000")
    assert len(rows) == 1
    assert rows[0]["via"] == "wayback"
    doc = normalize(rows[0])
    assert doc is not None
    assert doc["opens_at"] is not None and doc["opens_at"].year == 2026


def test_parse_wayback_posts_dedupes_and_unwraps() -> None:
    rows = parse_wayback_posts(SNAPSHOT_HTML, snapshot_ts="20260907202246")
    urls = [r["link"] for r in rows]
    assert "https://gsri.gov.gr/prokiryxi-erevnitikon-programmaton-2026" \
        in urls
    assert len(urls) == len(set(urls))
    assert all("/category/" not in u for u in urls)
    assert all("wp-content" not in u for u in urls)
    assert all("short" not in u for u in urls)


def test_is_funding_item_filters_news() -> None:
    assert is_funding_item("Προκήρυξη Ερευνητικών Προγραμμάτων 2026")
    assert is_funding_item("Πρόσκληση χρηματοδότησης έργων")
    assert not is_funding_item("Δελτίο τύπου για εκδήλωση")
    assert not is_funding_item("Απόσπαση υπαλλήλου στο γραφείο")


def test_normalize_marks_provenance() -> None:
    base = {"title": "Προκήρυξη Υποτροφιών 2026",
            "link": "https://gsri.gov.gr/prokiryxi-ypotrofion-2026/",
            "snapshot_ts": "20260907202246"}
    doc = normalize({**base, "via": "wayback"})
    assert doc is not None
    assert doc["source"] == "funder_gsri"
    assert doc["source_id"] == "prokiryxi-ypotrofion-2026"
    assert doc["call_status"] == "forecast"
    assert doc["raw"]["via"] == "wayback"
    assert "Wayback" in doc["summary"]

    doc2 = normalize({**base, "via": "searxng", "snippet": "απόσπασμα"})
    assert doc2 is not None
    assert doc2["raw"]["via"] == "searxng"
    assert "site:gsri.gov.gr" in doc2["summary"]
    assert "απόσπασμα" in doc2["summary"]
