"""Tests για FundSense funder RSS adapter (pure)."""
from __future__ import annotations

from backend.core.fundsense.sources.funders import (
    FUNDER_ADAPTERS,
    clean_html,
    parse_feed,
    parse_grants_html,
)

RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
<item>
  <title>Πρόσκληση υποβολής προτάσεων 2026</title>
  <link>https://x/1</link>
  <description>&lt;p&gt;Πρόγραμμα υποτροφιών&lt;/p&gt;</description>
  <pubDate>Tue, 30 Sep 2026 10:00:00 +0300</pubDate>
</item>
<item>
  <title>Δελτίο τύπου</title>
  <link>https://x/2</link>
  <description>Νέα του ιδρύματος</description>
</item>
</channel></rss>"""


def test_parse_feed_rss_items() -> None:
    items = parse_feed(RSS)
    assert len(items) == 2
    assert items[0]["title"].startswith("Πρόσκληση")
    assert items[0]["link"] == "https://x/1"
    assert "υποτροφιών" in items[0]["description"]


def test_parse_feed_malformed_returns_empty() -> None:
    assert parse_feed("<not-xml") == []


def test_normalize_keeps_only_call_like_items() -> None:
    adapter = FUNDER_ADAPTERS[0]
    items = parse_feed(RSS)
    doc = adapter.normalize(items[0])
    assert doc is not None
    assert doc["source"] == adapter.SOURCE
    assert doc["call_status"] == "forecast"
    assert doc["deadline"] is None
    assert len(doc["source_id"]) == 20
    assert doc["program"] == adapter.label
    assert adapter.normalize(items[1]) is None


def test_clean_html() -> None:
    assert clean_html("<p>Hello <b>world</b>&nbsp;</p>") == "Hello world"
    assert clean_html(None) == ""


GRANTS_HTML = """
<a href="/ell/grants/programma-ypotrofiwn-2026">
  Πρόγραμμα Μεταπτυχιακών Υποτροφιών 2026-2027</a>
<a href="/ell/grants/programma-ypotrofiwn-2026?catID=1">
  Πρόγραμμα Μεταπτυχιακών Υποτροφιών 2026-2027</a>
<a href="/ell/news/deltio-typou">Δελτίο τύπου για κάτι άσχετο</a>
<a href="/ell/grants/short">Μικρό</a>
"""


def test_parse_grants_html_dedupes_and_filters() -> None:
    rows = parse_grants_html(GRANTS_HTML,
                             "https://www.latsis-foundation.org/")
    assert len(rows) == 1
    assert rows[0]["link"].endswith("/ell/grants/programma-ypotrofiwn-2026")
    assert rows[0]["link"].startswith("https://www.latsis-foundation.org/")
    assert "Υποτροφιών" in rows[0]["title"]
