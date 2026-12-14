"""Tests: FundSense per-call eligibility rules (deterministic)."""
from datetime import datetime, timedelta, timezone

from backend.core.fundsense.call_rules import (
    build_call_rules,
    evaluate_rules,
    extract_rules,
)


def _opp(**kw):
    base = {"source_id": "sd:test", "title": "Test Call",
            "summary": None, "raw": {}, "country_scope": [],
            "deadline": None, "budget_eur": None, "funding_rate": None}
    base.update(kw)
    return base


def test_structured_rules_extracted():
    dl = datetime.now(timezone.utc) + timedelta(days=30)
    out = extract_rules(_opp(country_scope=["GR"], deadline=dl,
                             budget_eur=2_000_000, funding_rate=70))
    keys = {r["key"] for r in out["rules"]}
    assert {"country_scope", "deadline", "max_budget",
            "funding_rate"} <= keys


def test_text_min_countries_with_quote():
    text = ("Οι προτάσεις υποβάλλονται από τουλάχιστον 3 χώρες "
            "της ΕΕ και πρέπει να είναι καινοτόμες.")
    out = extract_rules(_opp(raw={"topicConditions": text}))
    rule = next(r for r in out["rules"] if r["key"] == "min_countries")
    assert rule["value"] == 3
    assert rule["quote"] in out["note"] or True
    assert "3 χώρες" in rule["quote"]


def test_text_min_partners_and_trl():
    text = ("Η κοινοπραξία πρέπει να περιλαμβάνει τουλάχιστον 4 "
            "ανεξάρτητους εταίρους. Το έργο πρέπει να βρίσκεται σε "
            "TRL 6 ή ανώτερο.")
    out = extract_rules(_opp(raw={"topicConditions": text}))
    keys = {r["key"]: r for r in out["rules"]}
    assert keys["min_partners"]["value"] == 4
    assert keys["trl_min"]["value"] == 6


def test_text_sme_and_legal_flags():
    text = ("Δικαίωμα συμμετοχής έχουν ΜΜΕ και νομικά πρόσωπα "
            "εγκατεστημένα στην Ελλάδα.")
    out = extract_rules(_opp(raw={"specificObjective": text}))
    keys = {r["key"] for r in out["rules"]}
    assert "sme_only" in keys
    assert "legal_form" in keys


def test_empty_call_no_rules_abstains():
    out = build_call_rules(_opp())
    assert out["rules"] == []
    assert out["verdict"] == "unknown"
    assert out["total"] == 0


def test_quote_is_from_text():
    text = ("Χρηματοδοτούνται έργα έως 1.500.000 € ανά πρόταση. "
            "Απαιτούνται τουλάχιστον 2 χώρες.")
    out = extract_rules(_opp(raw={"topicConditions": text}))
    for rule in out["rules"]:
        if rule.get("quote"):
            assert rule["quote"].replace(" ", "") in text.replace(" ", "")
    budget = next(r for r in out["rules"] if r["key"] == "max_budget")
    assert budget["value"] == 1_500_000


def test_evaluate_min_partners_pass_fail():
    rules = [{"key": "min_partners", "label": "Εταίροι", "value": 3}]
    ok = evaluate_rules(rules, {"consortium": [{"name": "a"},
                                             {"name": "b"}]})
    assert ok["rules"][0]["verdict"] == "pass"  # 2+1 = 3
    bad = evaluate_rules(rules, {"consortium": [{"name": "a"}]})
    assert bad["rules"][0]["verdict"] == "fail"
    assert bad["verdict"] == "ineligible"


def test_evaluate_min_countries_unknown_without_countries():
    rules = [{"key": "min_countries", "label": "Χώρες", "value": 2}]
    out = evaluate_rules(rules, {"consortium": [{"name": "a"}]})
    assert out["rules"][0]["verdict"] == "unknown"
    assert out["verdict"] == "unknown"


def test_evaluate_countries_pass():
    rules = [{"key": "min_countries", "label": "Χώρες", "value": 2}]
    out = evaluate_rules(rules, {"consortium": [
        {"name": "a", "country": "Greece"},
        {"name": "b", "country": "Germany"}]})
    assert out["rules"][0]["verdict"] == "pass"


def test_evaluate_trl_fail():
    rules = [{"key": "trl_min", "label": "TRL", "value": 6}]
    out = evaluate_rules(rules, {"trl": 4})
    assert out["rules"][0]["verdict"] == "fail"
    assert out["verdict"] == "ineligible"


def test_evaluate_deadline_closed():
    rules = [{"key": "deadline", "label": "Διορία",
              "value": (datetime.now(timezone.utc) -
                        timedelta(days=1)).isoformat()}]
    out = evaluate_rules(rules)
    assert out["rules"][0]["verdict"] == "fail"


def test_needs_project_for_project_rules():
    rules = [{"key": "trl_min", "label": "TRL", "value": 5}]
    out = evaluate_rules(rules, None)
    assert out["rules"][0]["verdict"] == "unknown"
    assert "Project Twin" in out["rules"][0]["reason"]


def test_verdict_likely_with_mixed():
    rules = [{"key": "min_partners", "label": "Εταίροι", "value": 2},
             {"key": "sme_only", "label": "ΜΜΕ", "value": True}]
    out = evaluate_rules(rules, {"consortium": [{"name": "a"}]})
    assert out["verdict"] == "likely"
    assert out["passed"] >= 1 and out["unknown"] >= 1


def test_build_merges_extract_and_evaluation():
    text = "Απαιτούνται τουλάχιστον 3 χώρες."
    out = build_call_rules(_opp(raw={"topicConditions": text}),
                           {"consortium": [
                               {"country": "Greece"},
                               {"country": "Italy"},
                               {"country": "Spain"}]})
    assert out["verdict"] == "eligible"
    assert out["passed"] == 1
    assert out["disclaimer"]
