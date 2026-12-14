"""Tests for the org-scoped intel findings foundation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from bson import ObjectId

from backend.core.billing.plans import has_feature
from backend.core.investsense.findings.engines.cash_stress import (
    build_cash_stress_finding,
)
from backend.core.investsense.findings.models import (
    dedup_key,
    serialize_finding,
    validate_finding,
)


def _finding(**overrides):
    company = {
        "vat": "094149709",
        "name": "SPACE HELLAS A.E.",
        "total_eur": 1_000_000,
        "decayed_eur": 800_000,
        "n_suspect": 0,
    }
    edges = [
        {"dst_label": "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ", "total_eur": 600_000},
        {"dst_label": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "total_eur": 400_000},
    ]
    financial = {
        "year": 2025,
        "period_end": "2025-12-31",
        "statements": {
            "income": {"revenue": 1_000_000, "net_income": -600_000},
            "balance": {"equity": -100_000},
        },
        "ratios": {
            "net_debt_ebitda": {"value": 5.0},
            "current_ratio": {"value": 0.8},
        },
    }
    profile = {"name_el": "SPACE HELLAS A.E.", "status": "ΕΝΕΡΓΗ"}
    params = {
        "org_id": ObjectId(),
        "vat": "094149709",
        "company": company,
        "edges": edges,
        "financial": financial,
        "profile": profile,
        "incidents": [],
    }
    params.update(overrides)
    return build_cash_stress_finding(**params)


def test_cash_stress_builds_evidence_and_materiality():
    finding = _finding()
    assert finding is not None
    assert finding["type"] == "cash_stress"
    assert finding["severity"] == "critical"
    assert finding["materiality"]["dependency_pct"] == 60.0
    assert finding["materiality"]["exposure_eur"] == 600_000
    assert len(finding["evidence"]) >= 5
    assert any(e["source"] == "market_graph_edges" for e in finding["evidence"])
    assert any(a["owner_role"] == "procurement" for a in finding["actions"])
    assert any(a["owner_role"] == "analyst" for a in finding["actions"])


def test_cash_stress_abstains_with_medium_dependency_only():
    finding = _finding(
        edges=[
            {"dst_label": "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ", "total_eur": 1_000_000},
            {"dst_label": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "total_eur": 600_000},
            {"dst_label": "ΠΕΡΙΦΕΡΕΙΑ", "total_eur": 400_000},
        ],
        financial=None,
        profile=None,
        company={"vat": "094149709", "name": "X", "total_eur": 1_000_000},
    )
    assert finding is None


def test_cash_stress_material_dependency_is_a_concentration_finding():
    finding = _finding(
        edges=[
            {"dst_label": "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ", "total_eur": 500_000_000},
            {"dst_label": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "total_eur": 500_000_000},
        ],
        financial=None,
        profile=None,
        company={
            "vat": "094149709",
            "name": "MEGA A.E.",
            "total_eur": 1_000_000_000,
        },
    )
    assert finding is not None
    assert finding["severity"] == "medium"
    assert finding["title"].startswith("Συγκέντρωση εσόδων")


def test_cash_stress_high_dependency_is_a_finding_on_its_own():
    finding = _finding(
        financial=None,
        profile=None,
        company={"vat": "094149709", "name": "X", "total_eur": 1_000_000},
    )
    assert finding is not None
    assert finding["severity"] == "medium"
    assert finding["title"].startswith("Εξάρτηση")


def test_cash_stress_sanctions_hit_is_a_finding_on_its_own():
    finding = _finding(
        edges=[],
        financial=None,
        profile=None,
        company={
            "vat": "094149709",
            "name": "X",
            "total_eur": 0,
            "sanctions": {"hit": True, "entries": [{"name": "LISTED CO"}]},
        },
    )
    assert finding is not None
    assert finding["severity"] == "medium"
    assert finding["title"].startswith("Κυρώσεις")
    assert finding["actions"][0]["owner_role"] == "compliance"


def test_cash_stress_dependency_plus_incident_crosses_threshold():
    finding = _finding(
        financial=None,
        profile=None,
        company={"vat": "094149709", "name": "X", "total_eur": 1_000_000},
        incidents=[{
            "source_type": "ransomwatch",
            "channel_name": "lockbit",
            "source_url": "https://example.test/victim",
            "sanitized_summary": "Ransomware victim announcement: X",
            "collected_at": "2026-10-25T08:00:00+00:00",
        }],
    )
    assert finding is not None
    assert finding["severity"] == "high"
    assert finding["confidence"]["corroboration_n"] == 2


def test_dedup_key_is_stable_per_type_and_entity():
    assert dedup_key("cash_stress", "094149709") == "cash_stress:094149709"
    assert dedup_key("cash_stress", "094149709") != dedup_key(
        "conflict_of_interest", "094149709")


def test_validate_finding_rejects_missing_evidence():
    finding = _finding()
    finding["evidence"] = []
    try:
        validate_finding(finding)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_serialize_finding_converts_nested_datetimes():
    now = datetime.now(UTC)
    out = serialize_finding({
        "_id": ObjectId(),
        "created_at": now,
        "evidence": [{"observed_at": now}],
        "org_id": ObjectId(),
    })
    assert isinstance(out["id"], str)
    assert isinstance(out["created_at"], str)
    assert isinstance(out["evidence"][0]["observed_at"], str)


def test_intel_findings_is_enterprise_only():
    enterprise = SimpleNamespace(plan="enterprise", is_admin=False, role="supplier")
    business = SimpleNamespace(plan="business", is_admin=False, role="supplier")
    assert has_feature(enterprise, "intel_findings")
    assert not has_feature(business, "intel_findings")


class _Cursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def limit(self, _n):
        return self

    async def to_list(self, n):
        return self.docs[:n]


class _Collection:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, *_args, **_kwargs):
        return _Cursor(self.docs)

    async def find_one(self, *_args, **_kwargs):
        return None


class _Db(dict):
    def __getitem__(self, key):
        return self.get(key, _Collection())


async def test_subject_vats_dedupes_portfolio_and_members():
    from backend.core.investsense.findings.subjects import subject_vats

    db = _Db({
        "invest_portfolio_items": _Collection([
            {"vat": "094149709"},
            {"vat": "094149709"},
            {"vat": "EL-123"},
        ]),
        "org_members": _Collection([{"user_id": ObjectId()}]),
        "users": _Collection([{"vat_number": "094029552"}]),
    })
    out = await subject_vats(db, ObjectId())
    assert out == ["094149709", "094029552"]


async def test_run_cash_stress_abstains_when_company_missing():
    from backend.core.investsense.findings.service import run_cash_stress

    out = await run_cash_stress(_Db(), ObjectId(), "094149709")
    assert out["status"] == "not_found"


def test_conflict_builds_shared_person_and_authority():
    from backend.core.investsense.findings.engines.conflict_of_interest import (
        build_conflict_finding,
    )

    person = {"name": "ΓΙΑΝΝΗΣ ΠΑΠΑΔΟΠΟΥΛΟΣ", "role": "ΔΙΕΥΘΥΝΩΝ ΣΥΜΒΟΥΛΟΣ"}
    target = {
        "vat": "094149709",
        "name": "ALPHA A.E.",
        "total_eur": 1_000_000,
        "gemi": {"persons": [person]},
    }
    other = {
        "vat": "094029552",
        "name": "BETA A.E.",
        "total_eur": 2_000_000,
        "gemi": {"persons": [person]},
    }
    edges = [{
        "src_key": "094149709",
        "src_label": "ALPHA A.E.",
        "dst_key": "094029552",
        "dst_label": "BETA A.E.",
        "relation": "CO_BID_WITH",
        "n_contracts": 3,
        "total_eur": 500_000,
    }]
    finding = build_conflict_finding(
        org_id=ObjectId(),
        vat="094149709",
        company=target,
        related=[other],
        related_by_vat={"094029552": other},
        edges=edges,
        authorities={
            "094149709": {"ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ"},
            "094029552": {"ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ"},
        },
    )
    assert finding is not None
    assert finding["type"] == "conflict_of_interest"
    assert finding["severity"] in ("medium", "high")
    assert finding["evidence"]
    assert any(a["owner_role"] == "compliance" for a in finding["actions"])


def test_conflict_abstains_on_co_bid_without_person_or_ownership():
    from backend.core.investsense.findings.engines.conflict_of_interest import (
        build_conflict_finding,
    )

    target = {"vat": "094149709", "name": "ALPHA", "total_eur": 1}
    other = {"vat": "094029552", "name": "BETA", "total_eur": 2}
    finding = build_conflict_finding(
        org_id=ObjectId(),
        vat="094149709",
        company=target,
        related=[other],
        related_by_vat={"094029552": other},
        edges=[{
            "src_key": "094149709", "src_label": "ALPHA",
            "dst_key": "094029552", "dst_label": "BETA",
            "relation": "CO_BID_WITH", "n_contracts": 1,
            "total_eur": 100,
        }],
        authorities={},
    )
    assert finding is None


def test_pre_tender_applies_funding_source_budget_and_cpv():
    from backend.core.investsense.findings.engines.pre_tender import (
        _apply_source,
    )

    project = {"key": "p1", "authorities": [], "stage_history": []}
    out = _apply_source(project, {
        "amount_eur": 2_000_000,
        "cpv_codes": ["72000000-5"],
        "organization": "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ",
        "subject": "Χρηματοδότηση ψηφιακού έργου",
    })
    assert out["budget_current"] == 2_000_000
    assert out["cpv_all"] == ["72000000-5"]
    assert "ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ" in out["authorities"]


def test_pre_tender_uses_ted_early_warning_candidate():
    from backend.core.investsense.findings.engines.pre_tender import (
        _candidate,
        build_pre_tender_from_candidates,
    )

    company = {"vat": "094029552", "name": "Uni Systems", "cpv2": "72"}
    now = datetime.now(UTC)
    candidate = _candidate(
        source="ted",
        source_id="745123-2026",
        title="Υπηρεσίες συντήρησης πληροφοριακού συστήματος νοσοκομείου",
        authority="ΠΑΝΕΠΙΣΤΗΜΙΑΚΟ ΓΕΝΙΚΟ ΝΟΣΟΚΟΜΕΙΟ ΑΛΕΞΑΝΔΡΟΥΠΟΛΗΣ",
        cpv_codes=["72262000"],
        window_from=now,
        window_to=now + timedelta(days=8),
        published_at=now,
        url="https://ted.europa.eu/example",
        confidence=0.65,
        quote="TED notice",
    )
    finding = build_pre_tender_from_candidates(
        org_id=ObjectId(), vat="094029552", company=company,
        candidates=[candidate],
    )
    assert finding is not None
    assert finding["title"].startswith("TED early warning")
    assert finding["materiality"]["deadline_days"] == 8
    assert finding["evidence"][0]["url"] == "https://ted.europa.eu/example"


def test_pre_tender_uses_future_twin_candidate():
    from backend.core.investsense.findings.engines.pre_tender import (
        _candidate,
        build_pre_tender_from_candidates,
    )

    company = {"vat": "094029552", "name": "Uni Systems", "cpv2": "72"}
    now = datetime.now(UTC)
    candidate = _candidate(
        source="future_twin",
        source_id="ops:5227694",
        title="Έγκριση προδιαγραφών ψηφιακού έργου",
        authority="ΥΠΟΥΡΓΕΙΟ ΨΗΦΙΑΚΗΣ ΔΙΑΚΥΒΕΡΝΗΣΗΣ",
        cpv_codes=["72"],
        budget=72_212_783,
        window_from=now,
        window_to=now + timedelta(days=30),
        published_at=now,
        confidence=0.9,
        quote="Future Tender Twin",
    )
    finding = build_pre_tender_from_candidates(
        org_id=ObjectId(), vat="094029552", company=company,
        candidates=[candidate],
    )
    assert finding is not None
    assert finding["title"].startswith("Pre-tender")
    assert finding["materiality"]["contract_eur"] == 72_212_783
    assert finding["severity"] == "high"
    assert finding["project_ids"] == ["ops:5227694"]


def test_pre_tender_builds_window_for_matching_project():
    from backend.core.investsense.findings.engines.pre_tender import (
        build_pre_tender_finding,
    )

    company = {
        "vat": "094149709",
        "name": "ALPHA",
        "cpv2": "72",
        "top_authorities": ["ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ"],
    }
    project = {
        "key": "proj:1",
        "canonical_title": "Ψηφιακός μετασχηματισμός νοσοκομείων",
        "authorities": ["ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ"],
        "cpv_all": ["72000000"],
        "budget_current": 2_000_000,
        "current_stage": "technical_sheet",
        "stage_history": [{
            "stage": "technical_sheet",
            "date": "2026-09-01",
            "title": "Τεχνικό δελτίο έργου",
        }],
        "last_seen": "2026-10-20",
    }
    finding = build_pre_tender_finding(
        org_id=ObjectId(),
        vat="094149709",
        company=company,
        projects=[project],
    )
    assert finding is not None
    assert finding["type"] == "pre_tender"
    assert finding["materiality"]["contract_eur"] == 2_000_000
    assert finding["materiality"]["deadline_days"] == 60
    assert finding["project_ids"] == ["proj:1"]


def test_pre_tender_abstains_when_project_is_tendered_or_too_small():
    from backend.core.investsense.findings.engines.pre_tender import (
        build_pre_tender_finding,
    )

    company = {"vat": "094149709", "name": "ALPHA", "cpv2": "72"}
    base = {
        "key": "proj:1",
        "canonical_title": "X",
        "authorities": ["ΥΠΟΥΡΓΕΙΟ ΥΓΕΙΑΣ"],
        "cpv_all": ["72000000"],
        "budget_current": 2_000_000,
        "current_stage": "technical_sheet",
        "stage_history": [],
    }
    assert build_pre_tender_finding(
        org_id=ObjectId(), vat="094149709", company=company,
        projects=[{**base, "stage_history": [{"stage": "tendered"}]}],
    ) is None
    assert build_pre_tender_finding(
        org_id=ObjectId(), vat="094149709", company=company,
        projects=[{**base, "budget_current": 100_000}],
    ) is None
    assert build_pre_tender_finding(
        org_id=ObjectId(), vat="094149709", company=company,
        projects=[{**base, "cpv_all": ["45000000"],
                   "authorities": ["ΑΛΛΟΣ ΦΟΡΕΑΣ"]}],
    ) is None
