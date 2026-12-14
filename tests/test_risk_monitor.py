"""Entity Risk Monitor — source dedupe."""
from __future__ import annotations

from backend.core.investsense.risk_monitor import _add


def test_add_dedupes_company_and_merges_sources() -> None:
    rows = {}
    _add(rows, name="BYTE", vat="094265075", source="portfolio")
    _add(rows, name="BYTE COMPUTER", vat="094265075", source="group")
    _add(rows, name="BYTE", vat="094265075", source="portfolio")
    assert len(rows) == 1
    row = next(iter(rows.values()))
    assert row["sources"] == ["portfolio", "group"]
    assert row["vat"] == "094265075"
