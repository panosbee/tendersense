"""Tests for bounded GEMI assembly-document ownership extraction."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.investsense import gemi_ownership as g


def test_ownership_document_candidates_filters_and_sorts():
    docs = {"decision": [
        {"summary": "Annual financial statements 2025",
         "assemblyDecisionUrl": "a", "dateAnnounced": "2026-01-01"},
        {"summary": "Transfer of shares and shareholder percentages",
         "assemblyDecisionUrl": "b", "dateAnnounced": "2026-02-01"},
        {"summary": "Board election", "assemblyDecisionUrl": "c",
         "dateAnnounced": "2026-03-01"},
    ]}
    out = g.ownership_document_candidates(docs)
    assert [r["url"] for r in out] == ["b"]


def test_clean_owners_requires_explicit_numeric_pct_and_evidence():
    out = g._clean_owners({"owners": [
        {"name": "TEST HOLDINGS", "kind": "company", "pct": "60",
         "vat": "094019245", "evidence": "TEST HOLDINGS holds 60%."},
        {"name": "BOARD MEMBER", "kind": "person", "pct": None,
         "evidence": "Board member."},
        {"name": "SECOND OWNER", "kind": "person", "pct": 20,
         "evidence": "SECOND OWNER holds 20%."},
    ]}, "TARGET COMPANY")
    assert [o["name"] for o in out] == ["TEST HOLDINGS", "SECOND OWNER"]
    assert out[0]["key"] == "094019245"
    assert out[1]["key"].startswith("person:")


def test_owner_node_company_prefix_is_not_doubled():
    node = g._owner_node({
        "name": "NO VAT HOLDINGS", "key": "company:no-vat-holdings",
        "kind": "company", "pct": 60,
    })
    assert node["id"] == "company:no-vat-holdings"


@pytest.mark.asyncio
async def test_extract_owners_from_pdf_mocked(monkeypatch):
    from backend.core.ingestion import pdf_extractor
    from backend.core.investsense import intel_watch

    monkeypatch.setattr(
        pdf_extractor, "extract_pdf_text",
        lambda data, max_pages=80: SimpleNamespace(pages=[
            SimpleNamespace(page_number=1,
                            text="Shareholder transfer and percentages " * 20)]))

    async def fake_llm(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"owners":[{"name":"TEST HOLDER","kind":"person",'
                    '"pct":25,"evidence":"TEST HOLDER 25%."}]}'))])

    monkeypatch.setattr(intel_watch, "_llm_json", fake_llm)
    owners = await g.extract_owners_from_pdf(
        b"%PDF-1.4 test", company_name="TARGET", source_url="https://x")
    assert len(owners) == 1
    assert owners[0]["pct"] == 25
    assert owners[0]["kind"] == "person"

class _Col:
    def __init__(self):
        self.docs = {}
        self.updates = []

    async def find_one(self, query, projection=None):
        return self.docs.get(query.get("_id"))

    async def update_one(self, query, update, upsert=False, **kw):
        key = query.get("_id")
        inserted = key not in self.docs
        if inserted:
            self.docs[key] = {}
        if "$set" in update:
            self.docs[key].update(update["$set"])
        if "$setOnInsert" in update and inserted:
            self.docs[key].update(update["$setOnInsert"])
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=0 if inserted else 1,
                               upserted_id=key if inserted else None)


class _Db(dict):
    def __getattr__(self, name):
        return self[name]


@pytest.mark.asyncio
async def test_enrich_company_documents_queues_review_only(monkeypatch):
    from backend.core.investsense import gemi

    async def fake_docs(ar_gemi):
        return {"decision": [{
            "summary": "Transfer of shares and shareholder percentages",
            "assemblyDecisionUrl": "https://gemi/doc/1",
            "dateAnnounced": "2026-01-01",
        }]}

    async def fake_download(url):
        return b"%PDF fake"

    async def fake_extract(pdf, *, company_name, source_url):
        return [{
            "name": "TEST HOLDER", "key": "person:test-holder",
            "kind": "person", "pct": 25.0, "role": None,
            "evidence": "TEST HOLDER holds 25%.",
        }]

    monkeypatch.setattr(gemi, "get_documents", fake_docs)
    monkeypatch.setattr(gemi, "download_document", fake_download)
    monkeypatch.setattr(g, "extract_owners_from_pdf", fake_extract)

    review = _Col()
    companies = _Col()
    audit = _Col()
    db = _Db({"graph_review_queue": review,
              "market_companies": companies,
              g.COLLECTION: audit})

    out = await g.enrich_company_documents(
        db, vat="094123456", name="TEST COMPANY",
        ar_gemi="1234567890", document_limit=1)
    assert out["ok"] is True
    assert out["queued"] == 1
    assert out["owners"] == 1
    queued = list(review.docs.values())[0]
    assert queued["status"] == "pending"
    assert queued["relation"] == "SHAREHOLDER_OF"
    assert queued["source"] == "gemi_documents"
    assert queued["src"]["id"] == "person:test-holder"
    assert queued["dst"]["id"] == "company:094123456"
    assert companies.updates
