"""Tests — participation volume: awards source + hard per-item timeout."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from backend.core.company_bi import participation_job as pj


def _match_q(doc, query):
    for k, v in query.items():
        dv = doc.get(k)
        if isinstance(v, dict):
            if "$nin" in v and dv in v["$nin"]:
                return False
            if "$in" in v and dv not in v["$in"]:
                return False
            if "$exists" in v and (dv is not None) != v["$exists"]:
                return False
        elif dv != v:
            return False
    return True


class _Cur:
    def __init__(self, docs):
        self._docs = list(docs)

    def __aiter__(self):
        self._it = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.updates = []

    def find(self, query=None, projection=None, **kw):
        return _Cur([d for d in self.docs if _match_q(d, query or {})])

    async def update_one(self, query, update, upsert=False, **kw):
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=1)


class _Db(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name)


def test_award_decision_types_high_value():
    assert "Β.2.1" in pj.AWARD_DECISION_TYPES
    assert "Δ.2.1" in pj.AWARD_DECISION_TYPES
    assert "Δ.1" not in pj.AWARD_DECISION_TYPES


@pytest.mark.asyncio
async def test_resolve_award_items_shape():
    awards = _Col([
        {"ada": "ΑΔΑ1", "subject": "ΠΡΑΚΤΙΚΟ ΑΞΙΟΛΟΓΗΣΗΣ",
         "document_url": "https://diavgeia.gov.gr/doc/ΑΔΑ1.pdf",
         "cpv": ["30200000-1"], "decision_type_uid": "Β.2.1"},
        {"ada": "ΑΔΑ2", "subject": "X", "document_url": "",
         "decision_type_uid": "Β.2.1"},
    ])
    db = _Db({"awards": awards})
    items = await pj.resolve_award_items(db, limit=10)
    assert len(items) == 1
    it = items[0]
    assert it["kind"] == "award"
    assert it["ada"] == "ΑΔΑ1"
    assert it["document_url"].startswith("https://")
    assert it["decision_type"] == "Β.2.1"


@pytest.mark.asyncio
async def test_extract_batch_timeout_marks_and_continues(monkeypatch):
    awards = _Col()
    contracts = _Col()
    db = _Db({"awards": awards, "kimdis_contracts": contracts})

    async def fake_awards(db_, limit):
        return [{"kind": "award", "ada": "ΑΔΑ1",
                 "document_url": "https://x/1.pdf"}]

    async def fake_contracts(db_, limit):
        return [{"kind": "contract", "contract_adam": "SYMV1",
                 "decision_ada": "ΑΔΑ2"}]

    async def hanging_item(db_, item):
        await asyncio.sleep(60)

    monkeypatch.setattr(pj, "resolve_award_items", fake_awards)
    monkeypatch.setattr(pj, "resolve_items", fake_contracts)
    monkeypatch.setattr(pj, "process_item", hanging_item)
    monkeypatch.setattr(pj, "ITEM_TIMEOUT_SEC", 0.05)

    stats = await pj.extract_batch(db, limit=4)
    assert stats["candidates"] == 2
    assert stats["timeouts"] == 2
    assert len(awards.updates) == 1
    assert awards.updates[0][0] == {"ada": "ΑΔΑ1"}
    assert awards.updates[0][1]["$set"]["participation_status"] == "timeout"
    assert len(contracts.updates) == 1
    assert contracts.updates[0][0] == {"adam": "SYMV1"}


@pytest.mark.asyncio
async def test_process_award_skips_detail_fetch(monkeypatch):
    awards = _Col()
    db = _Db({"awards": awards, "kimdis_contracts": _Col()})

    from backend.core import crawler as _c
    from backend.core.company_bi import participation as part
    from backend.core.crawler import diavgeia as dg
    from backend.core.web import local_fetch

    async def forbidden_detail(*a, **kw):
        raise AssertionError("δεν έπρεπε να γίνει detail fetch για award!")

    async def fake_text(url):
        return "κείμενο " * 40

    async def fake_extract(text, title):
        return {"participants": [
            {"name": "ΑΛΦΑ", "vat": "111111111", "status": "winner"},
            {"name": "ΒΗΤΑ", "vat": "222222222", "status": "participant"}],
            "note": None}

    async def fake_save(db_, source, source_id, participants, **kw):
        assert source == "diavgeia_award"
        assert source_id == "ΑΔΑ1"
        return len(participants)

    monkeypatch.setattr(dg, "fetch_decision_detail", forbidden_detail)
    monkeypatch.setattr(local_fetch, "fetch_web_text_async", fake_text)
    monkeypatch.setattr(part, "extract_participants", fake_extract)
    monkeypatch.setattr(part, "save_participants", fake_save)

    out = await pj.process_item(db, {
        "kind": "award", "ada": "ΑΔΑ1",
        "document_url": "https://x/1.pdf", "subject": "ΠΡΑΚΤΙΚΟ"})
    assert out["status"] == "ok" and out["participants"] == 2
    assert awards.updates[0][1]["$set"]["participation_status"] == "ok"
    assert awards.updates[0][1]["$set"]["participation_count"] == 2
