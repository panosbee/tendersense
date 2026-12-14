from __future__ import annotations

from backend.core.investsense.intel_brief import (
    _competition_item,
    _expiry_item,
    _finding_item,
    _gdelt_item,
    _rank,
)


def _item(kind: str, item_id: str, severity: str = "medium") -> dict:
    return {"id": item_id, "kind": kind, "severity": severity, "title": item_id}


def test_rank_keeps_one_of_each_kind_then_fills() -> None:
    items = [
        _item("contract_expiry", "e1", "high"),
        _item("contract_expiry", "e2", "high"),
        _item("finding", "f1", "medium"),
        _item("competition", "c1", "medium"),
        _item("competition", "c2", "low"),
    ]
    ranked = _rank(items, 3)
    assert [item["kind"] for item in ranked] == [
        "finding", "contract_expiry", "competition"
    ]
    assert [item["id"] for item in ranked] == ["f1", "e1", "c1"]


def test_rank_deduplicates_ids() -> None:
    ranked = _rank([_item("finding", "f1"), _item("finding", "f1")], 3)
    assert len(ranked) == 1


def test_expiry_item_rejects_zero_or_missing_adam() -> None:
    assert _expiry_item({"title": "x", "adam": "", "days_until_expiry": 2}, "") is None
    item = _expiry_item({
        "title": "Contract", "adam": "ADAM-1", "days_until_expiry": 2,
        "total_cost_with_vat": 1000, "organization_name": "Authority",
        "contractors": [{"vat_number": "123", "name": "Supplier"}],
    }, "123")
    assert item is not None
    assert item["kind"] == "contract_expiry"
    assert "1.000" in item["why_now"]


def test_competition_item_contains_target_and_winner() -> None:
    group = {"_id": {
        "source_id": "T-1", "tender_source": "diavgeia_award",
        "authority": "Authority", "event_at": "2026-01-01",
    }}
    rows = [
        {"name": "Winner Co", "status": "winner", "vat": "111", "authority": "Authority"},
        {"name": "Target Co", "status": "participant", "vat": "222", "authority": "Authority"},
    ]
    item = _competition_item(group, rows, "222")
    assert item is not None
    assert item["kind"] == "competition"
    assert "Target Co" not in item["why_now"]
    assert "Winner Co" in item["why_now"]
    assert "participant" in item["why_now"]


def test_gdelt_item_has_no_ascii_placeholders() -> None:
    item = _gdelt_item({
        "global_event_id": "123",
        "actor1_name": "Actor One",
        "actor2_name": "Actor Two",
        "action_geo_country": "GR",
        "event_date": "2026-10-31",
    })
    assert item is not None
    assert "?" not in item["title"]
    assert "?" not in item["why_now"]
    assert "?" not in item["summary"]
    assert "?" not in item["action"]["label"]


def test_finding_source_is_reconcilable() -> None:
    item = _finding_item({"id": "f1", "title": "Finding"})
    assert item is not None
    assert item["source"] == "finding"
