"""NACE/KAD/CPV mapping and assumption-based sector scenarios."""
from __future__ import annotations

import asyncio

from backend.core.macro import nace
from backend.core.macro import sector


def test_kad_and_cpv_mapping() -> None:
    assert nace.section_for_division("62092000") == "J"
    assert nace.section_for_division("46501000") == "G"
    assert nace.section_for_division("41100000") == "F"
    assert nace.section_for_division("") is None
    assert nace.section_for_cpv("72") == "J"
    assert nace.section_for_cpv("45") == "F"
    assert nace.section_for_cpv("85") == "Q"


def test_company_sector_uses_cpv_for_public_procurement() -> None:
    company = {"cpv2": "45", "gemi": {"kad": ["62092000"]}}
    out = nace.company_sector(company)
    assert out["section"] == "F"
    assert out["source"] == "cpv2"
    assert out["gemi_section"] == "J"


def test_company_sector_falls_back_to_gemi_kad() -> None:
    company = {"gemi": {"kad": ["62092000", "62090000"]}}
    out = nace.company_sector(company)
    assert out["section"] == "J"
    assert out["source"] == "gemi_kad"


def test_company_sector_identical_cpv_and_kad_are_strong() -> None:
    company = {"cpv2": "72", "gemi": {"kad": ["62092000"]}}
    out = nace.company_sector(company)
    assert out["section"] == "J"
    assert out["source"] == "cpv2+gemi_kad"
    assert out["confidence"] == 1.0


def test_sensitivity_profile_is_assumption_not_beta() -> None:
    profile = nace.sensitivity_profile("F")
    assert profile["available"] is True
    assert profile["method"] == "assumption_v1"
    assert profile["coefficients"]["construction_cycle"] > 0.5
    assert "fitted beta" in profile["note"]


def test_previous_year_month_and_semester() -> None:
    assert sector._previous_year("2026-08") == "2025-08"
    assert sector._previous_year("2026-S1") == "2025-S1"
    assert sector._previous_year("bad") is None


def test_scenario_impacts_are_deterministic() -> None:
    out = sector._scenario_impacts(
        {"energy_cost": 0.10, "construction_cycle": 0.50},
        1_000_000, "revenue")
    assert len(out) == 2
    assert out[0]["impact_eur"] == 20_000
    assert out[1]["impact_eur"] == -50_000
    assert all(x["method"] == "assumption_v1" for x in out)


def test_sensitivity_matrix_shape_and_method() -> None:
    out = sector.sensitivity_matrix()
    assert out["method"] == "assumption_v1"
    assert len(out["columns"]) == 4
    assert len(out["rows"]) >= 15
    assert all(len(row["values"]) == 4 for row in out["rows"])
    assert all(0 <= value <= 1 for row in out["rows"] for value in row["values"])


def test_macro_snapshot_computes_yoy() -> None:
    class Cur:
        def __init__(self, docs):
            self.docs = docs

        def sort(self, *args, **kwargs):
            return self

        async def to_list(self, n=None):
            return self.docs[:n] if n else self.docs

    class Series:
        def find(self, *args, **kwargs):
            return Cur([{
                "series_id": "s1", "dataset": "sts_inpr_m",
                "dimensions": {"unit": "I21", "s_adj": "SCA"},
                "unit": "I21", "source_url": "u",
            }])

    class Obs:
        def find(self, *args, **kwargs):
            return Cur([
                {"period": "2025-08", "value": 100.0},
                {"period": "2026-08", "value": 110.0},
            ])

    class DB(dict):
        pass

    out = asyncio.run(sector.macro_snapshot(
        DB({"macro_series": Series(), "macro_observations": Obs()}),
        "sts_inpr_m"))
    assert out["available"] is True
    assert out["yoy_pct"] == 10.0
    assert out["n"] == 2
