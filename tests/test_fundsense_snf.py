"""Tests για τον SNF adapter (SearXNG parser, pure)."""
from __future__ import annotations

from backend.core.fundsense.sources.snf import (
    normalize,
    parse_searx_programs,
)

PAYLOAD = {
    "results": [
        {"title": "Stavros Niarchos Foundation Cultural Center A.E.-"
                  "Program-2026 - Stavros Niarchos Foundation (SNF)",
         "url": "https://www.snf.org/en/work/grants/grants-database/"
                "stavros-niarchos-foundation-cultural-center-ae-program",
         "content": "Πρόγραμμα 2026."},
        {"title": "ARC ATHENS INC-Program-2026 - Stavros Niarchos "
                  "Foundation",
         "url": "https://www.snf.org/en/work/grants/grants-database/"
                "arc-athens-inc-program-2026/",
         "content": ""},
        {"title": "Grants - Stavros Niarchos Foundation (SNF)",
         "url": "https://www.snf.org/en/work/grants/", "content": ""},
        {"title": "Grant Application - SNF",
         "url": "https://www.snf.org/en/apply-now/", "content": ""},
        {"title": "Ίδιο πρόγραμμα με query param",
         "url": "https://www.snf.org/en/work/grants/grants-database/"
                "arc-athens-inc-program-2026/?x=1", "content": ""},
    ]
}


def test_parse_keeps_only_programs_and_dedupes() -> None:
    rows = parse_searx_programs(PAYLOAD)
    slugs = sorted(r["slug"] for r in rows)
    assert slugs == ["arc-athens-inc-program-2026",
                     "stavros-niarchos-foundation-cultural-center-ae-program"]
    first = rows[0]
    assert "Stavros Niarchos Foundation (SNF)" not in first["title"]
    assert first["via"] == "searxng"


def test_normalize_snf_provenance() -> None:
    raw = {"title": "ARC ATHENS INC-Program-2026",
           "link": "https://www.snf.org/en/work/grants/grants-database/"
                   "arc-athens-inc-program-2026",
           "snippet": "Πρόγραμμα για το 2026"}
    doc = normalize(raw)
    assert doc is not None
    assert doc["source"] == "funder_snf"
    assert doc["source_id"] == "arc-athens-inc-program-2026"
    assert doc["call_status"] == "forecast"
    assert doc["raw"]["via"] == "searxng"
    assert "site:snf.org" in doc["summary"]
    assert normalize({"title": "Grants", "link":
                      "https://www.snf.org/en/work/grants/"}) is None
