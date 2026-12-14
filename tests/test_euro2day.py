"""Tests: 📰 Euro2day RSS adapter (pure parsing + signal schema)."""
from __future__ import annotations

from backend.core.investsense.euro2day import (
    DEFAULT_FEEDS,
    item_to_signal,
    parse_rss,
)

SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>t</title>
<item>
  <title>Ο ΟΤΕ ανακοίνωσε νέο data center</title>
  <description>&lt;p&gt;Επένδυση &lt;b&gt;€50M&lt;/b&gt; στην Αθήνα.&lt;/p&gt;</description>
  <link>https://www.euro2day.gr/news/enterprises/article/1.html</link>
  <pubDate>Fri, 16 Oct 2026 08:30:00 GMT</pubDate>
</item>
<item>
  <title>Δεύτερο θέμα χωρίς ημερομηνία</title>
  <link>https://www.euro2day.gr/news/article/2.html</link>
</item>
<item><title></title></item>
</channel></rss>"""


def test_parse_rss_basic():
    items = parse_rss(SAMPLE)
    assert len(items) == 2
    assert items[0]["title"].startswith("Ο ΟΤΕ")
    assert "€50M" in items[0]["summary"]
    assert items[0]["pub_at"].year == 2026
    assert items[1]["pub_at"] is None


def test_parse_rss_garbage():
    assert parse_rss("not xml at all") == []
    assert parse_rss("") == []


def test_item_to_signal_schema():
    it = parse_rss(SAMPLE)[0]
    sig = item_to_signal("enterprises", it)
    assert sig["source_id"].startswith("euro2day:")
    assert sig["signal_type"] == "news"
    assert sig["stage"] == "news"
    assert sig["authority"] == "Euro2day · enterprises"
    assert str(sig["source_url"]).startswith("https://")
    sig2 = item_to_signal("enterprises", it)
    assert sig["source_id"] == sig2["source_id"]  # stable dedupe key!


def test_default_feeds_sane():
    assert len(DEFAULT_FEEDS) >= 10
    names = [n for n, _q in DEFAULT_FEEDS]
    assert "enterprises" in names and "tech_telecoms" in names
    assert all(q.startswith(("catid=", "chiid="))
               for _n, q in DEFAULT_FEEDS)
