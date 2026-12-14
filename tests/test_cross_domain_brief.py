from __future__ import annotations

from datetime import datetime, timezone

from backend.core.investsense.cross_domain_brief import (
    _evidence_strength,
    _exposure_match,
    _matching_spike,
)


def test_matching_spike_uses_the_matching_sample() -> None:
    spikes = [{
        "term": "τερνα",
        "count_7d": 33,
        "sources": 10,
        "sample_titles": [
            "ΓΕΚ Τέρνα και Aktor στους 100 μεγαλύτερους κατασκευαστικούς ομίλους",
            "ΤΕΡΝΑ Ενεργειακή: Διπλό άνοιγμα με εξαγορά φ/β και νέο data center",
        ],
    }]
    matched = _matching_spike(spikes, ["data center"])
    assert matched is not None
    assert matched["_matched_keyword"] == "data center"
    assert "data center" in matched["_matched_sample"]


def test_matching_spike_does_not_match_energy_for_water() -> None:
    spikes = [{
        "term": "τερνα",
        "count_7d": 33,
        "sources": 10,
        "sample_titles": ["ΤΕΡΝΑ Ενεργειακή: νέο data center"],
    }]
    assert _matching_spike(
        spikes, ["νερο", "νερου", "water", "τροφιμ", "stockpil"]
    ) is None


def test_matching_spike_matches_poland_sample() -> None:
    spikes = [{
        "term": "κεντρο",
        "count_7d": 25,
        "sources": 7,
        "sample_titles": [
            "Ευρωπαϊκό κέντρο συντήρησης Patriot δημιουργείται στην Πολωνία",
        ],
    }]
    matched = _matching_spike(spikes, ["πολων"])
    assert matched is not None
    assert "Πολωνία" in matched["_matched_sample"]


def test_exposure_query_excludes_expired_and_cancelled() -> None:
    now = datetime(2026, 10, 31, tzinfo=timezone.utc)
    query = _exposure_match({"123"}, ["30"], now)
    clauses = query["$and"]
    assert {"cancelled": {"$ne": True}} in clauses
    assert {"status": {"$nin": ["cancelled", "canceled"]}} in clauses
    expiry = next(c for c in clauses if "$or" in c and any(
        "computed_expiry" in option for option in c["$or"]))
    assert {"computed_expiry": {"$gte": now}} in expiry["$or"]


def test_evidence_strength_is_explainable_not_probability() -> None:
    now = datetime(2026, 10, 31, tzinfo=timezone.utc)
    score, basis = _evidence_strength(
        {"count_7d": 20, "surge": 5, "sources": 8},
        [{"link_confidence": 1.0, "link_method": "exact_alias"}],
        {"contracts": 10, "value_eur": 100000},
        now,
    )
    assert 0.0 <= score <= 0.95
    assert basis["not_probability"] is True
    assert basis["method"] == "deterministic-evidence-v1"
    assert basis["signal"] == 1.0
    assert basis["contract_exposure"] > 0
