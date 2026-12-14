"""Tests για τον Ωνάση adapter (render parser, pure)."""
from __future__ import annotations

from backend.core.fundsense.sources.onassis import (
    normalize,
    parse_scholarships_html,
)

HTML = """
<a href="https://www.facebook.com/sharer/sharer.php?u=x">Share</a>
<a href="/initiatives/scholarships/greek-scholars">Scholarship Program for Hellenes</a>
<a href="/initiatives/scholarships/international-scholars">Fellowship Program for international scholars</a>
<a href="/initiatives/scholarships/one-kind-scholarship">One of a Kind Scholarship</a>
<a href="/initiatives/scholarships/past-calls-for-onassis-foundation-scholarships">Past Calls</a>
<a href="/open-calls-past/onassis-foundation-scholarships-call/">Scholarships call</a>
<a href="/news/onassis-foundation-scholarship-results-2026">Results news</a>
<a href="/initiatives/onassis-communities/onassis-scholars-association/support-program">Support</a>
<a href="/initiatives/scholarships/greek-scholars?x=1">Duplicate</a>
"""


def test_parse_keeps_programs_only_and_dedupes() -> None:
    rows = parse_scholarships_html(HTML)
    slugs = sorted(r["slug"] for r in rows)
    assert slugs == ["greek-scholars", "international-scholars",
                     "onassis-foundation-scholarships-call",
                     "one-kind-scholarship"]
    assert all(r["via"] == "onassis_render" for r in rows)
    assert all("past-calls" not in r["link"] for r in rows)
    assert all("/news/" not in r["link"] for r in rows)
    greek = next(r for r in rows if r["slug"] == "greek-scholars")
    assert greek["link"] == ("https://www.onassis.org/initiatives/"
                             "scholarships/greek-scholars")


def test_normalize_onassis_provenance() -> None:
    raw = {"title": "Scholarship Program for Hellenes",
           "link": "https://www.onassis.org/initiatives/scholarships/"
                   "greek-scholars",
           "slug": "greek-scholars"}
    doc = normalize(raw)
    assert doc is not None
    assert doc["source"] == "funder_onassis"
    assert doc["source_id"] == "greek-scholars"
    assert doc["call_status"] == "forecast"
    assert doc["raw"]["via"] == "onassis_render"
    assert "Ωνάση" in doc["summary"]
    assert normalize({"title": "", "link": "", "slug": ""}) is None
