"""Exposure & limits ledger — deterministic aggregation."""
from __future__ import annotations

from backend.core.investsense.risk_ledger import aggregate


def _exposure(vat, name, amount, group, sector="J"):
    return {
        "id": f"e-{vat}-{amount}",
        "counterparty_vat": vat,
        "counterparty_name": name,
        "amount_eur": amount,
        "exposure_type": "public_contract",
        "sector_key": sector,
    }


def test_aggregate_exposures_groups_limits_and_hhi() -> None:
    exposures = [
        _exposure("111", "A", 100.0, "g1"),
        _exposure("222", "B", 300.0, "g1"),
        _exposure("333", "C", 600.0, "g2"),
    ]
    groups = {
        "111": {"group_key": "g1", "group_name": "Group 1"},
        "222": {"group_key": "g1", "group_name": "Group 1"},
        "333": {"group_key": "g2", "group_name": "Group 2"},
    }
    sectors = {
        "111": {"sector_key": "F", "sector_label": "Construction"},
        "222": {"sector_key": "J", "sector_label": "Information"},
        "333": {"sector_key": "J", "sector_label": "Information"},
    }
    limits = [
        {"id": "l1", "scope_type": "company", "scope_key": "111",
         "scope_label": "A", "limit_eur": 150, "warning_pct": 80},
        {"id": "l2", "scope_type": "group", "scope_key": "g1",
         "scope_label": "Group 1", "limit_eur": 300, "warning_pct": 80},
        {"id": "l3", "scope_type": "sector", "scope_key": "J",
         "scope_label": "Information", "limit_eur": 1000, "warning_pct": 80},
    ]
    out = aggregate(exposures, limits, groups, sectors)
    assert out["summary"]["total_eur"] == 1000.0
    assert out["summary"]["companies"] == 3
    assert out["summary"]["groups"] == 2
    assert out["summary"]["breaches"] == 1
    assert out["summary"]["warnings"] == 1
    g1 = next(row for row in out["by_group"] if row["key"] == "g1")
    assert g1["total_eur"] == 400.0
    assert g1["companies"] == 2
    assert out["by_sector"][0]["key"] == "J"
    assert out["by_sector"][0]["total_eur"] == 900.0
    assert out["summary"]["hhi"] > 0


def test_net_exposure_uses_mitigation_for_limits() -> None:
    exposure = _exposure("111", "A", 100.0, "g1")
    exposure["mitigation_eur"] = 30.0
    out = aggregate(
        [exposure],
        [{"id": "l1", "scope_type": "company", "scope_key": "111",
          "scope_label": "A", "limit_eur": 100, "warning_pct": 80}],
        {"111": {"group_key": "g1", "group_name": "G"}},
        {"111": {"sector_key": "J", "sector_label": "J"}},
    )
    assert out["summary"]["gross_eur"] == 100.0
    assert out["summary"]["mitigation_eur"] == 30.0
    assert out["summary"]["net_eur"] == 70.0
    assert out["limits"][0]["actual_eur"] == 70.0
    assert out["limits"][0]["utilization_pct"] == 70.0


def test_limit_status_and_headroom() -> None:
    exposures = [_exposure("111", "A", 95.0, "g1")]
    limits = [{
        "id": "l1", "scope_type": "company", "scope_key": "111",
        "scope_label": "A", "limit_eur": 100, "warning_pct": 80,
    }]
    out = aggregate(
        exposures, limits,
        {"111": {"group_key": "g1", "group_name": "G"}},
        {"111": {"sector_key": "J", "sector_label": "J"}},
    )
    limit = out["limits"][0]
    assert limit["utilization_pct"] == 95.0
    assert limit["status"] == "warning"
    assert limit["headroom_eur"] == 5.0
