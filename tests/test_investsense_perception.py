"""Tests: Perception / Watchtower — pure helpers."""
from __future__ import annotations

from backend.core.investsense.perception import (articles_to_events,
                                                 cluster_firms_rows,
                                                 gdelt_severity,
                                                 haversine_km,
                                                 parse_gdelt_articles,
                                                 severity_from_frp,
                                                 severity_from_magnitude)


def test_haversine_known_distance() -> None:
    # Αθήνα → Θεσσαλονίκη ≈ 300km
    d = haversine_km(37.98, 23.73, 40.64, 22.94)
    assert 290 < d < 320
    assert haversine_km(38.0, 23.0, 38.0, 23.0) == 0.0


def test_severity_mapping() -> None:
    assert severity_from_magnitude(6.2) == "critical"
    assert severity_from_magnitude(5.1) == "high"
    assert severity_from_magnitude(4.5) == "medium"
    assert severity_from_magnitude(None) == "medium"
    assert severity_from_frp(200) == "critical"
    assert severity_from_frp(60) == "high"
    assert severity_from_frp(10) == "medium"


def test_cluster_firms_rows() -> None:
    rows = [
        {"latitude": "38.10", "longitude": "23.70", "confidence": "h",
         "frp": "120", "acq_date": "2026-10-06"},
        {"latitude": "38.12", "longitude": "23.72", "confidence": "n",
         "frp": "40", "acq_date": "2026-10-06"},
        {"latitude": "38.11", "longitude": "23.71", "confidence": "l",
         "frp": "900", "acq_date": "2026-10-06"},  # low → skip!
        {"latitude": "40.50", "longitude": "22.20", "confidence": "h",
         "frp": "30", "acq_date": "2026-10-06"},
    ]
    out = cluster_firms_rows(rows)
    assert len(out) == 2  # 2 clusters (η low αγνοήθηκε — παρόλο που ήταν στο ίδιο)
    top = out[0]
    assert top["count"] == 2 and top["max_frp"] == 120
    assert abs(top["lat"] - 38.11) < 0.05


def test_parse_gdelt_articles() -> None:
    payload = {"articles": [
        {"url": "https://x.gr/a", "title": "Φωτιά στην Αττική",
         "seendate": "20261010T064500Z", "domain": "x.gr", "language": "Greek"},
        {"url": "", "title": "χωρίς url → skip"},
        "junk-string",
    ]}
    arts = parse_gdelt_articles(payload)
    assert len(arts) == 1
    assert arts[0]["domain"] == "x.gr"
    assert arts[0]["seendate"] == "20261010T064500Z"
    # Ανθεκτικότητα: throttle text / None / σκουπίδια → []
    assert parse_gdelt_articles(None) == []
    assert parse_gdelt_articles({"articles": None}) == []
    assert parse_gdelt_articles("Please limit requests to one every 5s") == []


def test_gdelt_severity() -> None:
    assert gdelt_severity("Φωτιά σε δασική έκταση") == "high"
    assert gdelt_severity("Wildfire near Athens") == "high"
    assert gdelt_severity("Πλημμύρες στο Βόλο") == "high"
    assert gdelt_severity("Απεργία στα λιμάνια") == "medium"
    assert gdelt_severity("") == "medium"


def test_articles_to_events_geocodes_and_drops_unlocated() -> None:
    arts = [
        {"url": "https://x.gr/1", "title": "Πυρκαγιά στην Αττική — εκκενώσεις",
         "seendate": "20261010T064500Z", "domain": "x.gr", "language": "Greek"},
        {"url": "https://x.gr/2", "title": "Διεθνείς εξελίξεις",
         "seendate": "κακή-ημερομηνία", "domain": "x.gr", "language": "Greek"},
    ]
    evs = articles_to_events(arts)
    assert len(evs) == 1  # το ένα δεν έχει τοποθεσία → έξω
    ev = evs[0]
    assert ev["source"] == "gdelt" and ev["type"] == "news"
    assert ev["id"].startswith("gdelt:")
    assert ev["severity"] == "high"
    assert ev["place"] == "Αττική"
    assert ev["url"] == "https://x.gr/1"
    assert ev["date"] and ev["date"].startswith("2026-10-10")
    assert ev["lat"] and ev["lng"]


def test_articles_to_events_dedup_and_limit() -> None:
    same = {"url": "https://x.gr/same", "title": "Σεισμός στην Κρήτη",
            "seendate": "20261010T064500Z", "domain": "x.gr", "language": "Greek"}
    arts = [same, dict(same), {**same, "url": "https://x.gr/other"}]
    evs = articles_to_events(arts)
    assert len(evs) == 2  # το ίδιο url μία φορά
    evs_limited = articles_to_events(arts, limit=1)
    assert len(evs_limited) == 1
