"""Tests: 💼 Portfolio — org-scoped add/remove, dedupe, limits."""
from __future__ import annotations

import pytest

from backend.core.investsense import portfolio_companies as pf


class _Result:
    def __init__(self, n: int = 0):
        self.deleted_count = n


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q, proj=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                return dict(d)
        return None

    async def count_documents(self, q):
        return sum(1 for d in self.docs
                   if all(d.get(k) == v for k, v in q.items()))

    async def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                d.update(upd.get("$setOnInsert") or {})
                return _Result(0)
        if upsert:
            self.docs.append({**q, **(upd.get("$setOnInsert") or {})})
        return _Result(0)

    async def delete_one(self, q):
        for i, d in enumerate(self.docs):
            if all(d.get(k) == v for k, v in q.items()):
                self.docs.pop(i)
                return _Result(1)
        return _Result(0)


class _Db(dict):
    pass


@pytest.fixture(autouse=True)
def _no_gemi(monkeypatch):
    async def _none(_v):
        return None

    monkeypatch.setattr(
        "backend.core.investsense.gemi.get_company_by_afm", _none)


def _db(mc_docs=None, items=None, quotes=None):
    return _Db({
        "market_companies": _Col(mc_docs or []),
        "market_quotes": _Col(quotes or []),
        "invest_portfolio_items": _Col(items or []),
    })


@pytest.mark.asyncio
async def test_add_graph_company_and_dedupe():
    db = _db(mc_docs=[{"vat": "094265075", "name": "BYTE COMPUTER"}])
    out = await pf.add_item(db, "org1", vat="094265075")
    assert out["ok"] is True
    assert out["item"]["source"] == "graph"
    out2 = await pf.add_item(db, "org1", vat="094 265 075")
    assert out2["ok"] is True  # dedupe — δεν διπλασιάζεται
    assert len(db["invest_portfolio_items"].docs) == 1


@pytest.mark.asyncio
async def test_add_listed_company():
    db = _db(quotes=[{"afm": "094468339", "name": "Aegean",
                      "ticker": "AEGN"}])
    out = await pf.add_item(db, "org1", vat="094468339")
    assert out["ok"] is True
    assert out["item"]["source"] == "listed"


@pytest.mark.asyncio
async def test_add_unknown_fails_honestly():
    db = _db()
    out = await pf.add_item(db, "org1", vat="123456789")
    assert out["ok"] is False
    assert "Δεν βρέθηκε" in out["reason"]


@pytest.mark.asyncio
async def test_limit_enforced():
    items = [{"org_id": "org1", "vat": f"{i:09d}"}
             for i in range(pf.MAX_ITEMS)]
    db = _db(mc_docs=[{"vat": "999400954", "name": "ΑΤΤΙΚΑ ΠΟΛΥΚΑΤΑΣΤΗΜΑΤΑ"}],
             items=items)
    out = await pf.add_item(db, "org1", vat="999400954")
    assert out["ok"] is False
    assert "όριο" in out["reason"]


@pytest.mark.asyncio
async def test_remove_scoped_to_org():
    db = _db(items=[{"org_id": "org1", "vat": "094265075"}])
    assert await pf.remove_item(db, "org2", "094265075") is False
    assert await pf.remove_item(db, "org1", "094265075") is True
    assert db["invest_portfolio_items"].docs == []
