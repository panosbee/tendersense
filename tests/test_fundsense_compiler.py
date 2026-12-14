"""Tests για FundSense F5 Proposal Compiler (pure, deterministic)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.fundsense.compiler import (
    _DISCLAIMER,
    CompileRequest,
    build_ai_prompt,
    build_evidence_map,
    compose_proposal,
    consistency_checks,
    derive_acronym,
    similar_funded,
)

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)

PROJECT = {
    "_id": "p1",
    "title": "AI platform for cybersecurity in public sector",
    "summary": "Cloud threat intelligence με machine learning.",
    "sectors": [],
    "trl": 6,
    "budget_eur": 2_000_000,
    "consortium": [
        {"name": "Alpha", "country": "GR", "role": "coordinator"},
        {"name": "Beta", "country": "DE"}, {"name": "Gamma", "country": "FR"}],
    "keywords": ["threat intelligence", "cloud"],
}

OPP = {
    "source": "eu_ft", "source_id": "HORIZON-CL3-2026-01",
    "title": "AI for threat detection", "program": "Horizon Europe",
    "source_url": "https://x", "deadline": NOW + timedelta(days=30),
    "budget_eur": 3_000_000,
}

TWIN = {
    "vat_number": "123456783",
    "sectors": ["ai", "cybersecurity"],
    "declared": {"services_count": 5, "cpv_divisions": ["72"],
                 "regions": ["Κρήτη"]},
    "verified": {"awards_count": 3, "total_amount_eur": 150000.0},
}

FUNDED = [{
    "source_id": "101285692", "acronym": "QLAIM",
    "title": "AI threat detection project",
    "keywords": ["threat intelligence"],
    "ec_contribution_eur": 200400.0,
    "start_date": datetime(2027, 12, 1, tzinfo=timezone.utc),
    "end_date": datetime(2029, 11, 30, tzinfo=timezone.utc),
    "source_url": "https://cordis.europa.eu/project/id/101285692",
}]


def test_derive_acronym() -> None:
    assert derive_acronym("AI platform for cybersecurity") == "AIPC"
    assert derive_acronym("") == "PROJECT"
    assert len(derive_acronym("ένα δύο τρία τέσσερα πέντε έξι επτά")) <= 7


def test_similar_funded_scoring() -> None:
    matches = similar_funded(PROJECT, FUNDED)
    assert matches and matches[0]["source_id"] == "101285692"
    assert similar_funded(PROJECT, [{"title": "Ασχετο", "keywords": []}]) == []


def test_evidence_map_claims_have_evidence() -> None:
    evidence = build_evidence_map(PROJECT, TWIN, OPP, similar_funded(
        PROJECT, FUNDED))
    claims = [e["claim"] for e in evidence]
    assert any("track record" in c for c in claims)
    assert any("Κοινοπραξία" in c for c in claims)
    assert any("QLAIM" in c for c in claims)
    assert all(e.get("evidence") and e.get("source") for e in evidence)


def test_consistency_checks() -> None:
    passed = {**OPP, "deadline": NOW - timedelta(days=3)}
    assert any(c["severity"] == "blocker"
               for c in consistency_checks(PROJECT, passed, TWIN, now=NOW))

    expiring = {**OPP, "deadline": NOW + timedelta(days=5)}
    assert any(c["severity"] == "warning" and "5 ημέρες" in c["message"]
               for c in consistency_checks(PROJECT, expiring, TWIN, now=NOW))

    big_budget = {**OPP, "budget_eur": 1_000_000}
    assert any("υπερβαίνει" in c["message"]
               for c in consistency_checks(PROJECT, big_budget, TWIN, now=NOW))

    small_consortium = {**PROJECT, "consortium": [
        {"name": "A", "country": "GR"}]}
    assert any("3" in c["message"] and c["severity"] == "warning"
               for c in consistency_checks(small_consortium, OPP, TWIN,
                                           now=NOW))

    no_awards = {**TWIN, "verified": {"awards_count": 0}}
    assert any("αναθέσεις ΚΗΜΔΗΣ" in c["message"]
               for c in consistency_checks(PROJECT, OPP, no_awards, now=NOW))


def test_compose_proposal_structure_and_language() -> None:
    package = compose_proposal(PROJECT, OPP, TWIN, FUNDED, now=NOW)
    assert package["version"].startswith("f5")
    assert _DISCLAIMER["el"] == package["disclaimer"]
    assert len(package["sections"]) == 5
    assert any(s["key"] == "ethics" for s in package["sections"])
    assert package["meta"]["template"] == "horizon"
    assert package["totals"]["placeholders"] > 0
    assert package["totals"]["evidence_items"] >= 3
    assert package["meta"]["project"]["acronym"]

    text = str(package).lower()
    for forbidden in ("submission-ready", "έτοιμο για υποβολή",
                      "εγγυημένη χρηματοδότηση"):
        assert forbidden.lower() not in text
    assert "προχειρο" in text or "πρόχειρο" in str(package)


def test_compose_gaps_from_readiness() -> None:
    thin = {**PROJECT, "trl": None, "consortium": [], "keywords": []}
    package = compose_proposal(thin, OPP, TWIN, [], now=NOW)
    assert package["gaps"]
    assert package["totals"]["placeholders"] > 0


def test_horizon_ethics_check() -> None:
    checks = consistency_checks(PROJECT, OPP, TWIN, now=NOW)
    assert any("Horizon" in c["message"] for c in checks)
    en = consistency_checks(PROJECT, OPP, TWIN, now=NOW, lang="en")
    assert any("Horizon programme" in c["message"] for c in en)


def test_compose_proposal_english() -> None:
    package = compose_proposal(PROJECT, OPP, TWIN, FUNDED, now=NOW, lang="en")
    assert package["lang"] == "en"
    assert "DRAFT FOR HUMAN EDITING" in package["disclaimer"]
    assert package["sections"][0]["title"] == "1. Proposal details"
    text = str(package)
    assert "TO FILL IN" in text
    assert "ΣΥΜΠΛΗΡΩΣΤΕ" not in text
    assert any("track record" in e["claim"] for e in package["evidence_map"])
    assert package["limitations"].startswith("Compiler v1 without")


def test_compile_request_ai_defaults_off() -> None:
    request = CompileRequest(source_id="HORIZON-1")
    assert request.ai is False


def test_build_ai_prompt_contains_evidence_gaps_and_json_keys() -> None:
    package = {
        "meta": {
            "project": {"title": "Project P"},
            "opportunity": {"title": "Call C", "source": "eu_ft",
                            "source_id": "1", "deadline": "2026-12-01",
                            "budget_eur": 100},
        },
        "evidence_map": [{"claim": "C1", "evidence": "E1", "source": "S1"}],
        "gaps": ["TRL"],
        "sections": [
            {"key": "covering", "title": "1. Cover", "content_md": "cover"},
            {"key": "excellence", "title": "2. Excellence",
             "content_md": "excellence"},
        ],
    }
    prompt_el = build_ai_prompt(package, "el")
    assert "[E1] C1" in prompt_el
    assert "TRL" in prompt_el
    assert "excellence" in prompt_el
    assert '"ethics"' in prompt_el
    assert "cover" not in prompt_el.split("SKELET")[0].split("ΣΚΕΛΕΤΟΣ")[-1]

    prompt_en = build_ai_prompt(package, "en")
    assert "EVIDENCE:" in prompt_en
    assert '"excellence"' in prompt_en
