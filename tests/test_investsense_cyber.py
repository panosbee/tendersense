"""Tests: Cyber Watchtower (pure — mapping + GR relevance)."""
from __future__ import annotations

from backend.core.investsense.cyber import (is_gr_relevant, pulse_to_signal)

PULSE = {
    "id": "abc123", "name": "APT42 targets energy utilities",
    "description": "Campaign against energy sector in Greece and Cyprus",
    "modified": "2026-10-05T10:00:00.000000",
    "tlp": "white",
    "tags": ["apt42", "energy"],
    "targeted_countries": ["Greece"],
    "industries": ["Energy"],
    "malware_families": ["Mimikatz"],
}


def test_gr_relevant_by_country() -> None:
    assert is_gr_relevant({"targeted_countries": ["GR"]})
    assert is_gr_relevant({"targeted_countries": ["Greece"]})
    assert not is_gr_relevant({"targeted_countries": ["Italy"]})


def test_gr_relevant_by_text() -> None:
    assert is_gr_relevant({"name": "Campaign against Greek banks"})
    assert is_gr_relevant({"description": "targets ελλαδα υποδομες"})
    assert not is_gr_relevant({"name": "Crypto scam in Nigeria"})


def test_pulse_to_signal_schema() -> None:
    sig = pulse_to_signal(PULSE)
    assert sig["source_id"] == "abc123"
    assert sig["source_url"] == "https://otx.alienvault.com/pulse/abc123"
    assert sig["authority"] == "OTX (AlienVault)"
    assert sig["raw"]["gr_relevant"] is True
    assert "κλάδοι: Energy" in (sig["summary"] or "")
    assert sig["observed_at"].year == 2026


def test_pulse_to_signal_rejects_incomplete() -> None:
    assert pulse_to_signal({"name": "x"}) is None
    assert pulse_to_signal({"id": "1"}) is None
