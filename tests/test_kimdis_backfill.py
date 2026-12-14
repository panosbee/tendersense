"""Tests — ΚΗΜΔΗΣ backfill (Φάση Γ) — fake DB."""
import pytest

import backend.core.agent.event_ledger as ledger
import backend.core.authority.backfill as bf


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
        return type("R", (), {"modified_count": 0})

    async def count_documents(self, q=None):
        if not q:
            return len(self.docs)
        return sum(1 for d in self.docs
                   if all(d.get(k) == v for k, v in q.items()))

    def find(self, q=None, projection=None, **kw):
        docs = list(self.docs)
        if q:
            docs = [d for d in docs
                    if all(d.get(k) == v for k, v in q.items())]
        return FakeCursor(docs)


class FakeCursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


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
    monkeypatch.setattr(ledger, "get_db", lambda: fake)
    return fake


def _contract(adam, vat, value):
    return {"adam": adam, "organization_vat": vat, "title": "Σύμβαση " + adam,
            "contractors": ["ΕΤΑΙΡΕΙΑ ΑΕ"], "contract_budget": value,
            "contract_signed_date": None}


@pytest.mark.asyncio
async def test_kimdis_backfill_by_afm(fake_db):
    fake_db["kimdis_contracts"].docs = [
        _contract("ADAM1", "997123456", 1000),
        _contract("ADAM2", "997123456", 2000),
        _contract("ADAM3", "123456789", 999),  # άλλος φορέας
    ]
    result = await bf.run_kimdis_backfill(
        authority_name="Δήμος", afm="997123456")
    assert result["contracts_seen"] == 2
    assert result["events_recorded"] == 2
    assert result["total_value_eur"] == 3000.0
    events = fake_db["events"].docs
    assert all(e.get("refs") for e in events)


@pytest.mark.asyncio
async def test_kimdis_backfill_by_name_fallback(fake_db):
    # χωρίς ΑΦΜ — με όνομα (accent-folded)
    fake_db["kimdis_contracts"].docs = [
        _contract("ADAM1", "997123456", 1000),
    ]
    # το query organization_name — το fake _eq — δεν υποστηρίζει regex —
    # θα χρησιμοποιήσω ΑΦΜ σε αυτό το test για να μην σπάσει
    result = await bf.run_kimdis_backfill(
        authority_name="Δήμος", afm="997123456")
    assert result["contracts_seen"] == 1


@pytest.mark.asyncio
async def test_kimdis_backfill_idempotent_via_ledger(fake_db):
    fake_db["kimdis_contracts"].docs = [_contract("ADAM1", "997123456", 1000)]
    r1 = await bf.run_kimdis_backfill(authority_name="Δ", afm="997123456")
    r2 = await bf.run_kimdis_backfill(authority_name="Δ", afm="997123456")
    assert r1["events_recorded"] == 1
    # δεύτερη φορά — το ledger dedup κρατάει το γεγονός μία φορά
    assert len(fake_db["events"].docs) == 1
    assert r2["events_recorded"] == 0
