"""Tests for temporal contract-award labels and baseline features."""
from __future__ import annotations

import pandas as pd

from backend.core.graph.labels import (
    add_features,
    build_candidates,
    build_dataset,
    events_frame,
    label_key,
    to_docs,
)


def _events():
    rows = []
    for year, company, authority, value, cpv in [
        (2023, "company:111111111", "authority:A", 10, ["30100000"]),
        (2023, "company:222222222", "authority:A", 20, ["30100000"]),
        (2024, "company:111111111", "authority:A", 30, ["30100000"]),
        (2024, "company:333333333", "authority:B", 40, ["45200000"]),
        (2025, "company:111111111", "authority:A", 50, ["30100000"]),
        (2025, "company:222222222", "authority:B", 60, ["45200000"]),
    ]:
        rows.append({
            "src": company, "dst": authority,
            "valid_from": f"{year}-06-01T00:00:00+00:00",
            "properties": {"value_eur": value, "cpvs": cpv},
        })
    return events_frame(rows)


def test_events_frame_parses_dates_cpv_and_values():
    events = _events()
    assert len(events) == 6
    row = events.iloc[0]
    assert row["year"] == 2023
    assert row["cpv2"] == ("30",)
    assert row["value"] == 10


def test_candidates_are_unique_and_positives_win():
    events = _events()
    candidates = build_candidates(events, 2025, max_neg_per_authority=5)
    assert not candidates.duplicated(["company", "authority"]).any()
    positives = candidates[candidates["label"] == 1]
    assert set(zip(positives["company"], positives["authority"])) == {
        ("111111111", "A"), ("222222222", "B")}
    assert (candidates["label"] == 0).any()


def test_features_use_only_prior_years():
    events = _events()
    candidates = pd.DataFrame([{
        "company": "111111111", "authority": "A",
        "label": 1, "candidate_type": "positive", "as_of_year": 2025,
    }])
    out = add_features(candidates, events, 2025)
    row = out.iloc[0]
    assert row["company_prior_contracts"] == 2
    assert row["pair_prior_contracts"] == 2
    assert row["company_prior_value"] == 40
    assert row["pair_recency_years"] == 1
    assert row["cpv_overlap_count"] == 1


def test_dataset_has_temporal_splits_and_docs():
    events = _events()
    dataset = build_dataset(events, years=(2024, 2025))
    assert set(dataset["as_of_year"]) == {2024, 2025}
    docs = to_docs(dataset)
    assert docs
    assert all(d["label"] in (0, 1) for d in docs)
    assert all(d["label_key"] == label_key(d) for d in docs)
    assert {d["split"] for d in docs} == {"train", "test"}
