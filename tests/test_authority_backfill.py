"""Tests — Authority backfill (Φάση Γ) — fake search, fake DB."""
from datetime import datetime, timezone

import pytest

import backend.core.authority.backfill as bf


def test_matches_authority_folding():
    d = {"organization_label": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"}
    assert bf._matches_authority(d, "Δήμος Αθηναίων") is True
    assert bf._matches_authority(d, "Δήμος Αθηναίων - Δ/νση Τεχνικών") is True
    d2 = {"organization_label": "ΔΗΜΟΣ ΠΕΙΡΑΙΑ"}
    assert bf._matches_authority(d2, "Δήμος Αθηναίων") is False
    assert bf._matches_authority({}, "Δήμος Αθηναίων") is False
    assert bf._matches_authority({"organization_label": "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ"}, "Δημ") is False


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()):
                return d
        return None

    async def insert_one(self, doc):
        from bson import ObjectId

        doc = dict(doc)
        doc.setdefault("_id", ObjectId())
        self.docs.append(doc)
        return type("R", (), {"inserted_id": doc["_id"]})

    async def update_one(self, q, upd):
        for d in self.docs:
            if str(d.get("_id")) == str(q.get("_id")):
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                return type("R", (), {"modified_count": 1})
        return type("R", (), {"modified_count": 0})

    async def count_documents(self, q=None):
        return len(self.docs)

    def find(self, q=None, **kw):
        return [d for d in self.docs]


class FakeDB:
    def __init__(self):
        self.cols: dict[str, FakeCol] = {}

    def __getitem__(self, name):
        if name not in self.cols:
            self.cols[name] = FakeCol()
        return self.cols[name]


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(bf, "get_db", lambda: fake)
    return fake


def _decision(ada, org, amount=None):
    return {
        "ada": ada, "organization_label": org,
        "subject": "Απόφαση " + ada,
        "amount_eur": amount, "issue_date": "2026-01-01T00:00:00+00:00",
        "url": "https://diavgeia.gov.gr/doc/" + ada,
    }


@pytest.mark.asyncio
async def test_backfill_filters_and_inserts(fake_db, monkeypatch):
    calls: list = []

    async def fake_search(query, **kw):
        calls.append(query)
        page = kw.get("page", 0)
        if page >= 1:
            return {"decisions": []}
        return {"decisions": [
            _decision("ADA1", "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", 1000),
            _decision("ADA2", "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", 2000),
            _decision("ADA3", "ΔΗΜΟΣ ΠΕΙΡΑΙΑ", 500),  # άσχετος — φιλτράρεται
        ]}

    import backend.core.diavgeia.client as diavgeia_client

    monkeypatch.setattr(diavgeia_client, "search_awards", fake_search)
    # πάρε τον handler του store_document_identifiers — no-op
    monkeypatch.setattr(
        "backend.core.crawler.identifiers.store_document_identifiers",
        lambda *a, **kw: None)

    result = await bf.run_diavgeia_backfill(
        authority_name="Δήμος Αθηναίων", years=2, max_pages=2)
    assert result["decisions_found"] == 2
    assert result["inserted"] == 2
    assert calls == ["Δήμος Αθηναίων", "Δήμος Αθηναίων"]  # 2 σελίδες
    adas = [d["ada"] for d in fake_db.cols["funding_calls"].docs]
    assert set(adas) == {"ADA1", "ADA2"}


@pytest.mark.asyncio
async def test_backfill_dedup_existing(fake_db, monkeypatch):
    async def fake_search(query, **kw):
        return {"decisions": [_decision("ADA1", "ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", 100)]}

    import backend.core.diavgeia.client as diavgeia_client

    monkeypatch.setattr(diavgeia_client, "search_awards", fake_search)
    monkeypatch.setattr(
        "backend.core.crawler.identifiers.store_document_identifiers",
        lambda *a, **kw: None)
    fake_db["funding_calls"].docs.append({"ada": "ADA1"})

    result = await bf.run_diavgeia_backfill(authority_name="Δήμος Αθηναίων")
    assert result["inserted"] == 0
    assert result["skipped_existing"] == 1


@pytest.mark.asyncio
async def test_backfill_short_name_rejected(fake_db):
    with pytest.raises(ValueError):
        await bf.run_diavgeia_backfill(authority_name="ΑΒ")


@pytest.mark.asyncio
async def test_backfill_search_failure_graceful(fake_db, monkeypatch):
    async def fake_search(query, **kw):
        raise RuntimeError("network down")

    import backend.core.diavgeia.client as diavgeia_client

    monkeypatch.setattr(diavgeia_client, "search_awards", fake_search)
    result = await bf.run_diavgeia_backfill(authority_name="Δήμος Αθηναίων")
    assert result["decisions_found"] == 0
    assert result["inserted"] == 0
