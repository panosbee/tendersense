"""Tests: Temporal (pure — as_of + descriptors!)."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.core.investsense.temporal import (as_of_query,
                                               temporal_descriptor)


def test_as_of_query_award() -> None:
    q = as_of_query("Award", datetime(2025, 5, 4, tzinfo=timezone.utc))
    assert q == {"created_at": {"$lte": datetime(2025, 5, 4,
                                                 tzinfo=timezone.utc)}}


def test_as_of_query_unknown_type() -> None:
    assert as_of_query("Unicorn", datetime.now(timezone.utc)) is None


def test_temporal_descriptor_signal() -> None:
    d = temporal_descriptor("Signal")
    assert d["valid_field"] == "observed_at"
    assert d["observed_field"] == "first_seen"
    assert "bitemporal" in d["meaning"]


def test_temporal_descriptor_company_empty_valid() -> None:
    d = temporal_descriptor("Company")
    assert d["observed_field"] == "built_at"
    assert d["valid_field"] is None
