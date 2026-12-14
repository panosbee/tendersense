"""Tests — Project Twin (Γ5) — handler με fake DB + fake user."""
from datetime import datetime, timezone

import pytest

import backend.api.authority as auth_api


class FakeCol:
    def __init__(self):
        self.docs: list[dict] = []

    async def find_one(self, q=None, projection=None, sort=None, **kw):
        for d in self.docs:
            if all(d.get(k) == v for k, v in (q or {}).items()):
                return d
        return None

    def find(self, q=None, projection=None, **kw):
        return FakeCursor(list(self.docs))


class FakeCursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, key, direction=-1):
        return self

    def limit(self, n):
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


class FakeUser:
    role = "public_authority"
    authority_name = "ΔΗΜΟΣ ΤΕΣΤ"


@pytest.fixture(autouse=True)
def fake_db(monkeypatch):
    fake = FakeDB()
    import backend.core.agent.event_ledger as ledger_mod

    monkeypatch.setattr(auth_api, "get_db", lambda: fake)
    monkeypatch.setattr(ledger_mod, "get_db", lambda: fake)
    return fake


def _project():
    return {
        "key": "p:twin1",
        "canonical_title": "Έργο Twin",
        "authorities": ["ΔΗΜΟΣ ΤΕΣΤ"],
        "current_stage": "tendered",
        "documents_count": 3,
        "ada_refs": ["ΑΔΑ1"],
        "adam_refs": ["ΑΔΑΜ1"],
        "mis_codes": ["MIS1"],
        "proclamations": [{"no": "ΠΡΟΚ-1"}],
        "contracts": [{
            "adam": "ΑΔΑΜ1",
            "contractors": ["ΕΤΑΙΡΕΙΑ ΑΕ"],
            "value_eur": 50000,
            "signed_at": datetime(2026, 5, 1, tzinfo=timezone.utc),
            "computed_expiry": datetime(2026, 12, 1, tzinfo=timezone.utc),
        }],
        "payments": {
            "count": 3,
            "total_paid_eur": 15000,
            "last_paid_at": datetime(2026, 8, 1, tzinfo=timezone.utc),
        },
        "stage_history": [
            {"stage": "included", "source": "funding_calls",
             "source_id": "ΑΔΑ1", "date": datetime(2026, 1, 1, tzinfo=timezone.utc),
             "confidence": 1.0},
            {"stage": "tendered", "source": "tenders",
             "source_id": "PROC1", "date": datetime(2026, 4, 1, tzinfo=timezone.utc),
             "confidence": 1.0},
        ],
    }


@pytest.mark.asyncio
async def test_twin_aggregates(fake_db):
    fake_db["projects"].docs.append(_project())
    twin = await auth_api.authority_project_twin("p:twin1", FakeUser())
    assert twin["title"] == "Έργο Twin"
    assert len(twin["documents"]) == 4  # ΑΔΑ + ΑΔΑΜ + ΟΠΣ + προκήρυξη
    assert twin["contracts"][0]["contractors"] == ["ΕΤΑΙΡΕΙΑ ΑΕ"]
    assert twin["payments"]["count"] == 3
    assert twin["payments"]["total_paid_eur"] == 15000


@pytest.mark.asyncio
async def test_twin_not_found(fake_db):
    import fastapi

    with pytest.raises(fastapi.HTTPException):
        await auth_api.authority_project_twin("p:missing", FakeUser())


@pytest.mark.asyncio
async def test_twin_supplier_forbidden(fake_db):
    import fastapi

    supplier = FakeUser()
    supplier.role = "supplier"
    fake_db["projects"].docs.append(_project())
    with pytest.raises(fastapi.HTTPException):
        await auth_api.authority_project_twin("p:twin1", supplier)
