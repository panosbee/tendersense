"""Tests: FDI screening + Κίνητρα ΑΞΕ engine (τεκμηριωμένα από ΦΕΚ Α΄84)."""
from __future__ import annotations

from backend.core.investsense import fdi


def test_critical_defence_10pct_likely():
    out = fdi.classify_fdi(target_sector="αμυντικά συστήματα",
                           stake_pct=10, investor_country="Κίνα")
    assert out["classification"] == "LIKELY REVIEW"
    assert out["threshold_pct"] == 10


def test_critical_ai_escalation_next_step():
    out = fdi.classify_fdi(target_sector="τεχνητή νοημοσύνη",
                           stake_pct=15, investor_country="ΗΠΑ")
    assert out["classification"] == "LIKELY REVIEW"
    assert any("20%" in r for r in out["reasons"])


def test_sensitive_energy_25pct_possible():
    out = fdi.classify_fdi(target_sector="ενεργειακές υποδομές",
                           stake_pct=25, investor_country="Τουρκία")
    assert out["classification"] == "POSSIBLE REVIEW"
    assert out["threshold_pct"] == 25


def test_sensitive_below_threshold_clear():
    out = fdi.classify_fdi(target_sector="νοσοκομείο",
                           stake_pct=20, investor_country="ΗΠΑ")
    assert out["classification"].startswith("NOT IN SCOPE")


def test_eu_investor_clear():
    out = fdi.classify_fdi(target_sector="άμυνα", stake_pct=50,
                           investor_country="Γερμανία")
    assert out["classification"].startswith("NOT IN SCOPE")


def test_eu_investor_controlled_by_third_country_checked():
    out = fdi.classify_fdi(target_sector="άμυνα", stake_pct=50,
                           investor_country="Γερμανία",
                           investor_controlled_by_third_country=True)
    assert out["classification"] == "LIKELY REVIEW"


def test_insufficient_data_paths():
    assert fdi.classify_fdi(target_sector=None, stake_pct=10,
                            investor_country="Κίνα")["classification"] == "INSUFFICIENT DATA"
    assert fdi.classify_fdi(target_sector="άμυνα", stake_pct=None,
                            investor_country="Κίνα")["classification"] == "INSUFFICIENT DATA"
    assert fdi.classify_fdi(target_sector="άμυνα", stake_pct=10,
                            investor_country=None)["classification"] == "INSUFFICIENT DATA"


def test_unknown_sector_not_in_scope():
    out = fdi.classify_fdi(target_sector="πλυντήρια ρούχων",
                           stake_pct=60, investor_country="Κίνα")
    assert out["classification"].startswith("NOT IN SCOPE")


def test_disclaimer_always_present():
    out = fdi.classify_fdi(target_sector="άμυνα", stake_pct=10,
                           investor_country="Κίνα")
    assert "ΔΕΝ αποτελεί νομική συμβουλή" in out["disclaimer"]


def test_axe_eligible():
    out = fdi.check_axe_incentives(sector_text="έρευνα και τεχνητή νοημοσύνη",
                                   amount_eur=20_000_000, equity_pct=50)
    assert out["classification"] == "ELIGIBLE"


def test_axe_below_min_possible():
    out = fdi.check_axe_incentives(sector_text="βιοτεχνολογία",
                                   amount_eur=5_000_000)
    assert out["classification"] == "POSSIBLE"


def test_axe_above_max_possible():
    out = fdi.check_axe_incentives(sector_text="logistics",
                                   amount_eur=80_000_000)
    assert out["classification"] == "POSSIBLE"


def test_axe_low_equity_possible():
    out = fdi.check_axe_incentives(sector_text="μεταποίηση",
                                   amount_eur=15_000_000, equity_pct=30)
    assert out["classification"] == "POSSIBLE"
    assert any("40%" in r for r in out["reasons"])


def test_axe_wrong_sector_not_eligible():
    out = fdi.check_axe_incentives(sector_text="εστιατόρια",
                                   amount_eur=20_000_000)
    assert out["classification"] == "NOT ELIGIBLE"


def test_axe_insufficient():
    assert fdi.check_axe_incentives(sector_text=None,
                                    amount_eur=1)[("classification")] == "INSUFFICIENT DATA"
    assert fdi.check_axe_incentives(sector_text="AI",
                                    amount_eur=None)["classification"] == "INSUFFICIENT DATA"
