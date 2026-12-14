"""Tests για Proposal QA (deterministic έλεγχος Draft Package)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from backend.core.investsense import playbook


class _Coll:
    def __init__(self, doc):
        self.doc = doc

    async def find_one(self, query):
        return self.doc


class FakeDB:
    def __init__(self, tender):
        self.tender = tender

    def __getitem__(self, name):
        return _Coll(self.tender)


TID = str(ObjectId())


def _run(package, compliance=None, analyzer=None, pricing=None,
         deadline_days=30):
    tender = {
        "_id": ObjectId(TID),
        "title": "Δοκιμαστικός διαγωνισμός",
        "authority_name": "Δοκιμαστικός φορέας",
        "deadline": datetime.now(timezone.utc) + timedelta(days=deadline_days),
    }
    reports = {
        "draft_package": package,
        "compliance_matrix": compliance,
        "tender_analyzer": analyzer,
        "price_intelligence": pricing,
    }

    async def fake_report(tid, kind, user_id):
        return reports.get(kind)

    original = playbook._report
    playbook._report = fake_report
    try:
        return asyncio.run(playbook.build_proposal_qa(FakeDB(tender), TID, "u1"))
    finally:
        playbook._report = original


def _ready_package():
    return {
        "status": "completed",
        "updated_at": datetime.now(timezone.utc),
        "payload": {
            "package_status": "ready",
            "coverage_score": 0.9,
            "checklist": [
                {"label": "Υπεύθυνη δήλωση", "required": True, "have_it": True},
            ],
            "evidence_refs": [{"sku": "SKU1"}],
            "sections": [
                {"key": "executive_brief"},
                {"key": "product_proposal"},
                {"key": "compliance_sheet"},
                {"key": "evidence_annex"},
                {"key": "gaps_actions"},
                {"key": "pricing_note"},
            ],
            "gaps": [],
        },
    }


def _ready_compliance():
    return {
        "status": "completed",
        "payload": {
            "rows": [{"requirement": "CE", "status": "met",
                      "evidence": [{"fact_key": "ce"}]}],
            "requirements_missing": 0,
            "requirements_needing_review": 0,
            "coverage_score": 0.9,
            "product_coverage": [{"sku": "SKU1", "knowledge_completeness": 0.8}],
        },
    }


def test_qa_unavailable_without_package():
    out = _run(None)
    assert out["available"] is False
    assert out["status"] == "unavailable"
    assert "Draft Package" in out["summary_gr"]
    assert out["next_step"]


def test_qa_ready():
    out = _run(
        _ready_package(),
        compliance=_ready_compliance(),
        analyzer={"payload": {"required_documents": [{"name": "Υ/Δ"}]}},
        pricing={"status": "completed",
                 "payload": {"suggested_total_bid_eur": 100000}},
    )
    assert out["available"] is True
    assert out["status"] == "ready"
    assert out["score"] == 100
    assert out["blockers"] == []
    assert out["warnings"] == []
    assert all(c["status"] == "pass" for c in out["checks"])


def test_qa_blocked_with_blockers_and_warnings():
    pkg = _ready_package()
    p = pkg["payload"]
    p["package_status"] = "blocked"
    p["coverage_score"] = 0.2
    p["evidence_refs"] = []
    p["checklist"] = [
        {"label": "Πιστοποιητικό ISO", "required": True, "have_it": False},
        {"label": "Υπεύθυνη δήλωση", "required": True, "have_it": None},
    ]
    p["sections"] = [{"key": "executive_brief"}]
    p["gaps"] = [{"severity": "critical", "description": "Λείπει ISO",
                  "mitigation": "Απόκτηση πιστοποιητικού"}]

    comp = _ready_compliance()["payload"]
    comp["rows"] = [
        {"requirement": "ISO 27001", "status": "missing",
         "gap": "χωρίς πιστοποιητικό"},
        {"requirement": "CE", "status": "needs_review",
         "gap": "εκκρεμεί evidence"},
    ]
    comp["requirements_missing"] = 1
    comp["requirements_needing_review"] = 1
    comp["product_coverage"] = [{"sku": "SKU1", "knowledge_completeness": 0.3}]

    out = _run(pkg, compliance={"status": "completed", "payload": comp},
               deadline_days=-1)
    assert out["status"] == "blocked"
    assert out["score"] < 50
    ids = {c["id"] for c in out["blockers"]}
    assert {"package_status", "required_docs", "compliance_missing",
            "coverage", "sections", "gaps", "deadline"} <= ids
    warn_ids = {c["id"] for c in out["warnings"]}
    assert {"compliance_review", "evidence", "pricing",
            "product_kb"} <= warn_ids
