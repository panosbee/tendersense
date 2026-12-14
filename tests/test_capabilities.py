"""Tests για Φ2.1 — Company Capabilities API (fakes, χωρίς Mongo)."""
from __future__ import annotations

import asyncio

import backend.api.capabilities as cap


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda d: d.get(key) or 0, reverse=(direction < 0))
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, n=None):
        return self._docs[:n] if n is not None else self._docs

    def __aiter__(self):
        self._i = 0
        return self

    async def __anext__(self):
        if self._i >= len(self._docs):
            raise StopAsyncIteration
        d = self._docs[self._i]
        self._i += 1
        return d


class FakeColl:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, q=None, proj=None):
        return FakeCursor([d for d in self.docs if self._match(d, q or {})])

    async def find_one(self, q, proj=None):
        for d in self.docs:
            if self._match(d, q):
                return d
        return None

    async def update_one(self, q, upd, upsert=False):
        for d in self.docs:
            if self._match(d, q):
                d.update(upd.get("$set") or {})
                return
        if upsert:
            new = dict(q)
            new.update(upd.get("$setOnInsert") or {})
            new.update(upd.get("$set") or {})
            self.docs.append(new)

    @staticmethod
    def _match(d, q):
        for k, v in q.items():
            dv = d.get(k)
            if isinstance(v, dict) and "$in" in v:
                if isinstance(dv, list):
                    if not set(dv) & set(v["$in"]):
                        return False
                elif dv not in v["$in"]:
                    return False
                continue
            if dv != v:
                return False
        return True


class FakeDB:
    def __init__(self, colls=None):
        self.colls = colls or {}

    def __getitem__(self, name):
        if name not in self.colls:
            self.colls[name] = FakeColl()
        return self.colls[name]


class FakeUser:
    id = "u1"
    email = "supplier@test.gr"


def test_digits_prefixes():
    assert cap._digits_prefixes(["72000000", "50312000", "bad"]) == {"720000", "503120"}
    # 4-5 ψήφια κρατούνται ως έχουν (min_len=4)
    assert cap._digits_prefixes(["7200"]) == {"7200"}


def test_put_get_roundtrip(monkeypatch):
    db = FakeDB({"company_capabilities": FakeColl()})
    monkeypatch.setattr(cap, "get_db", lambda: db)
    payload = cap.CapabilitiesPayload(
        services=[cap.CapabilityService(
            title="Υπηρεσίες IT", description="Υποστήριξη χρηστών",
            cpv_codes=["72000000"], keywords=["helpdesk"],
        )],
        certifications=[cap.Certification(name="ISO 27001", issuer="TÜV", expires="2027-01")],
        references=[cap.ReferenceProject(
            title="Ψηφιοποίηση αρχείου", authority="ΥΠΕΣ",
            value_eur=1_000_000, year=2025, summary="",
        )],
        partners=[cap.Partner(name="Partner A", vat="123", capabilities="72000000")],
    )
    out = asyncio.run(cap.put_capabilities(payload, FakeUser()))
    assert out["services"][0]["title"] == "Υπηρεσίες IT"
    assert out["certifications"][0]["name"] == "ISO 27001"

    got = asyncio.run(cap.get_capabilities(FakeUser()))
    assert got["references"][0]["title"] == "Ψηφιοποίηση αρχείου"
    assert got["partners"][0]["name"] == "Partner A"


def test_partner_suggestions_by_cpv(monkeypatch):
    db = FakeDB({
        "competitors": FakeColl([
            {"name": "ALPHA IT", "vat_number": "111", "contract_count": 42,
             "total_cost_eur": 5_000_000, "top_cpvs": ["720000", "503120"]},
            {"name": "BETA", "vat_number": "222", "contract_count": 7,
             "total_cost_eur": 100_000, "top_cpvs": ["720000"]},
            {"name": "OTHER", "vat_number": "333", "contract_count": 99,
             "total_cost_eur": 1, "top_cpvs": ["999999"]},
        ]),
        "supplier_profile": FakeColl(),
    })
    monkeypatch.setattr(cap, "get_db", lambda: db)
    out = asyncio.run(cap.partner_suggestions(cpv="72000000", user=FakeUser()))
    names = [i["name"] for i in out["items"]]
    assert "ALPHA IT" in names and "BETA" in names and "OTHER" not in names
    assert out["items"][0]["name"] == "ALPHA IT"  # sort by contract_count desc
