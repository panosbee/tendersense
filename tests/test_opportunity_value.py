"""Tests — Indicative Opportunity Value (το τίμιο μοντέλο)."""
from backend.core.agent.opportunity_value import (
    classify_eligibility,
    compute_economics,
    compute_indicative_ev,
    posterior_win_probability,
    wilson_interval,
)


def test_wilson_symmetric_large_n():
    lo, hi = wilson_interval(0.5, 100)
    assert abs(lo - 0.402) < 0.01
    assert abs(hi - 0.598) < 0.01


def test_posterior_shrinks_toward_prior():
    # 0 νίκες σε 1 δοκιμή: posterior Beta(1,2) → mean 1/3 (shrinkage προς 0.5)
    post = posterior_win_probability(0, 1)
    assert abs(post["mean"] - 1 / 3) < 1e-3
    # 3 νίκες σε 7: posterior mean = 4/9
    post = posterior_win_probability(3, 7)
    assert abs(post["mean"] - 4 / 9) < 1e-3
    assert post["ci95_low"] > 0
    assert post["ci95_high"] < 1
    assert post["ci95_low"] < post["mean"] < post["ci95_high"]


def test_eligibility_mandatory_gap_ineligible():
    blockers = []
    rows = [{"status": "missing", "severity": "mandatory", "title": "τζίρος"}]
    r = classify_eligibility(blockers, rows)
    assert r["status"] == "ineligible"
    assert any("αποκλειστική" in reason for reason in r["reasons"])
    # Legacy «gap» (παλιά reports) = ατεκμηρίωτο, ΔΕΝ καθιστά ineligible.
    legacy = classify_eligibility(blockers, [{"status": "gap", "severity": "mandatory"}])
    assert legacy["status"] == "eligible"


def test_eligibility_no_certs_uncertain():
    blockers = [{"kind": "no_certifications", "detail": "x"}]
    r = classify_eligibility(blockers, [])
    assert r["status"] == "uncertain"


def test_eligibility_clean_eligible():
    r = classify_eligibility([], [])
    assert r["status"] == "eligible"


def test_economics_defaults_flagged():
    econ = compute_economics(median_value_eur=100_000, payment_days=None, economics=None)
    assert econ["bid_cost"]["user_set"] is False
    assert econ["bid_cost"]["note"] is not None
    assert econ["bid_cost"]["value_eur"] == 2000
    assert econ["gross_profit_eur"] == 10000
    # χωρίς δεδομένα πληρωμών: μηδενικό financing
    assert econ["financing_cost"]["value_eur"] == 0


def test_economics_user_set_and_financing():
    user = {
        "margin_pct": 15, "margin_pct_user_set": True,
        "bid_cost_pct": 1, "bid_cost_pct_user_set": True,
        "financing_rate_pct": 10, "financing_rate_pct_user_set": True,
        "execution_risk_pct": 3, "execution_risk_pct_user_set": True,
    }
    econ = compute_economics(median_value_eur=100_000, payment_days=120, economics=user)
    assert econ["bid_cost"]["user_set"] is True
    assert econ["bid_cost"]["note"] is None
    # financing: (120-60)=60 ημέρες × 10% × 100k / 365 ≈ 1643.8
    assert abs(econ["financing_cost"]["value_eur"] - 1643.84) < 0.1


def test_ev_blocked_when_ineligible():
    econ = compute_economics(median_value_eur=100_000, payment_days=None, economics=None)
    ev = compute_indicative_ev(
        p_publication=1.0, eligibility_status="ineligible",
        p_win_posterior={"mean": 0.4, "ci95_low": 0.2, "ci95_high": 0.6},
        economics=econ,
    )
    assert ev["value_eur"] is None
    assert "ineligible" in ev["note"]


def test_ev_computed_with_uncertainty_range():
    econ = compute_economics(median_value_eur=100_000, payment_days=None, economics=None)
    ev = compute_indicative_ev(
        p_publication=1.0, eligibility_status="eligible",
        p_win_posterior={"mean": 0.4, "ci95_low": 0.2, "ci95_high": 0.6},
        economics=econ,
    )
    # 1.0 × 0.4 × 10000 − (2000+0+2000) = 4000 − 4000 = 0
    assert ev["value_eur"] == 0
    assert ev["range_eur"]["low"] < ev["range_eur"]["high"]


def test_ev_blocked_without_pwin():
    econ = compute_economics(median_value_eur=100_000, payment_days=None, economics=None)
    ev = compute_indicative_ev(
        p_publication=1.0, eligibility_status="eligible",
        p_win_posterior=None, economics=econ,
    )
    assert ev["value_eur"] is None
    assert "P(νίκης)" in ev["note"]
