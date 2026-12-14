from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from bson import ObjectId

from backend.core.bid_requirements.service import (
    extract_requirements,
    list_requirements,
)


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        if isinstance(key, list):
            return self
        self._docs.sort(key=lambda d: d.get(key) or 0, reverse=(direction < 0))
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, n=None):
        return self._docs[:n] if n is not None else self._docs


class FakeColl:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    @staticmethod
    def _match(doc, query):
        for key, expected in query.items():
            value = doc.get(key)
            if key == "$or":
                if not any(FakeColl._match(doc, part) for part in expected):
                    return False
            elif isinstance(expected, dict) and "$in" in expected:
                if value not in expected["$in"]:
                    return False
            elif value != expected:
                return False
        return True

    def find(self, query=None, projection=None):
        return FakeCursor([dict(d) for d in self.docs if self._match(d, query or {})])

    async def find_one(self, query, projection=None, sort=None):
        for doc in self.docs:
            if self._match(doc, query):
                return dict(doc)
        return None

    async def insert_one(self, doc):
        row = dict(doc)
        row.setdefault("_id", ObjectId())
        self.docs.append(row)
        return type("Inserted", (), {"inserted_id": row["_id"]})()

    async def update_one(self, query, update, upsert=False):
        for doc in self.docs:
            if self._match(doc, query):
                doc.update(update.get("$set") or {})
                return


class FakeDB:
    def __init__(self, collections=None):
        self.collections = collections or {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, FakeColl())


class FakeUser:
    id = ObjectId()
    vat_number = "094265075"
    company_name = "BYTE COMPUTER"


PAYLOAD = {
    "required_documents": [
        {"name": "????????????? ISO 27001", "mandatory": True},
        {"name": "???????? ??????", "mandatory": True},
    ],
    "guarantees": [{"kind": "participation", "percentage": 2.0}],
    "killer_clauses": [{"severity": "blocker", "description": "?????????? ?????? 1.000.000"}],
    "extracted_items": [{"description": "??????? data center", "technical_specs": "SLA 24/7"}],
    "delivery_terms": "???????? ?? 30 ??????",
    "payment_terms": "??????? 60 ??????",
}


def _db(payload=None):
    user = FakeUser()
    tender_id = ObjectId("507f1f77bcf86cd799439011")
    db = FakeDB({
        "bid_rooms": FakeColl([{
            "_id": ObjectId(),
            "user_id": user.id,
            "tender_id": str(tender_id),
            "title": "Bid",
        }]),
        "agent_reports": FakeColl([{
            "_id": ObjectId(),
            "tender_id": tender_id,
            "user_id": user.id,
            "kind": "tender_analyzer",
            "status": "completed",
            "payload": payload or PAYLOAD,
            "updated_at": datetime.now(timezone.utc),
        }]),
    })
    return user, db


def test_extract_requirements():
    user, db = _db()
    room_id = str(db["bid_rooms"].docs[0]["_id"])
    out = asyncio.run(extract_requirements(user, room_id, db=db))
    assert out["total"] >= 6
    assert out["mandatory"] >= 5
    assert out["by_category"]["participation_document"] == 2
    assert out["by_category"]["guarantee"] == 1
    assert out["by_category"]["technical_specification"] == 1
    assert out["by_category"]["deliverable"] == 1
    assert out["by_category"]["contract_term"] >= 1


def test_extract_is_idempotent_and_versions_changes():
    user, db = _db()
    room_id = str(db["bid_rooms"].docs[0]["_id"])
    first = asyncio.run(extract_requirements(user, room_id, db=db))
    second = asyncio.run(extract_requirements(user, room_id, db=db))
    assert first["total"] == second["total"]
    assert len(db["tender_requirement_versions"].docs) == 0

    report = db["agent_reports"].docs[0]
    report["payload"] = dict(report["payload"])
    report["payload"]["required_documents"] = [
        {"name": "????????????? ISO 27001:2022", "mandatory": True},
        {"name": "???????? ??????", "mandatory": True},
    ]
    third = asyncio.run(extract_requirements(user, room_id, db=db))
    assert third["total"] == first["total"]
    changed = next(r for r in db["tender_requirements"].docs
                   if r["source_key"] == "analyzer:required_documents:0")
    assert changed["version"] == 2
    assert "ISO 27001:2022" in changed["text"]
    assert len(db["tender_requirement_versions"].docs) == 1


def test_removed_source_is_superseded():
    user, db = _db()
    room_id = str(db["bid_rooms"].docs[0]["_id"])
    asyncio.run(extract_requirements(user, room_id, db=db))
    report = db["agent_reports"].docs[0]
    report["payload"] = dict(report["payload"])
    report["payload"]["required_documents"] = [{"name": "???? ISO", "mandatory": True}]
    asyncio.run(extract_requirements(user, room_id, db=db))
    old = next(r for r in db["tender_requirements"].docs
               if r["source_key"] == "analyzer:required_documents:1")
    assert old["status"] == "superseded"
    listed = asyncio.run(list_requirements(user, room_id, db=db))
    assert listed["total"] >= 1
