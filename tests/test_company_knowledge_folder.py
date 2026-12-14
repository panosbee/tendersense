from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from bson import ObjectId

from backend.core.company_knowledge.service import (
    create_project,
    folder_detail,
    folder_summary,
    link_evidence,
    sync_company_folder,
)


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda d: d.get(key) or datetime.min.replace(tzinfo=timezone.utc),
                        reverse=(direction < 0))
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
            if key == "$or":
                if not any(FakeColl._match(doc, part) for part in expected):
                    return False
                continue
            value = doc.get(key)
            if isinstance(expected, dict) and "$in" in expected:
                if value not in expected["$in"]:
                    return False
            elif value != expected:
                return False
        return True

    def find(self, query=None, projection=None):
        return FakeCursor([dict(d) for d in self.docs if self._match(d, query or {})])

    async def find_one(self, query, projection=None):
        for doc in self.docs:
            if self._match(doc, query):
                return dict(doc)
        return None

    async def count_documents(self, query):
        return sum(1 for doc in self.docs if self._match(doc, query))

    async def update_one(self, query, update, upsert=False):
        for doc in self.docs:
            if self._match(doc, query):
                doc.update(update.get("$set") or {})
                return
        if upsert:
            new = dict(query)
            new.update(update.get("$setOnInsert") or {})
            new.update(update.get("$set") or {})
            new.setdefault("_id", ObjectId())
            self.docs.append(new)

    async def insert_one(self, doc):
        row = dict(doc)
        row.setdefault("_id", ObjectId())
        self.docs.append(row)
        return type("Inserted", (), {"inserted_id": row["_id"]})()


class FakeDB:
    def __init__(self, collections=None):
        self.collections = collections or {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, FakeColl())


class FakeUser:
    def __init__(self, user_id, vat="094265075", name="BYTE COMPUTER"):
        self.id = user_id
        self.vat_number = vat
        self.company_name = name


def _user() -> FakeUser:
    return FakeUser(ObjectId())


def _db(user: FakeUser) -> FakeDB:
    return FakeDB({
        "company_capabilities": FakeColl([{
            "_id": ObjectId(),
            "user_id": user.id,
            "services": [{
                "title": "Υπηρεσίες υποστήριξης",
                "description": "SLA 24/7",
                "cpv_codes": ["72000000"],
                "keywords": ["support"],
            }],
            "certifications": [{
                "name": "ISO 27001",
                "issuer": "TUV",
                "expires": "2027-01",
            }],
            "references": [{
                "title": "Ψηφιοποίηση αρχείου",
                "authority": "ΥΠΕΣ",
                "value_eur": 1000000,
                "year": 2025,
                "summary": "έργο",
            }],
            "partners": [{
                "name": "Partner A",
                "vat": "123456789",
                "capabilities": "72000000",
            }],
        }]),
        "product_knowledge_documents": FakeColl([{
            "_id": ObjectId(),
            "user_id": user.id,
            "filename": "iso.pdf",
            "sha256": "abc",
            "size_bytes": 10,
            "storage_path": "/tmp/iso.pdf",
            "status": "linked",
            "page_count": 2,
            "used_ocr": False,
            "document_type": "certificate",
            "company_wide": True,
            "reviewed_by_user": True,
            "updated_at": datetime.now(timezone.utc),
        }]),
        "company_cards": FakeColl([{
            "afm": "094265075",
            "name": "BYTE COMPUTER",
            "gemi": {"ar_gemi": "83424302000", "legal_type": "ΑΕ"},
        }]),
        "supplier_profile": FakeColl([{
            "user_id": user.id,
            "company_name": "BYTE COMPUTER",
        }]),
    })


def test_sync_maps_legacy_capabilities_and_knowledge():
    user = _user()
    db = _db(user)
    summary = asyncio.run(sync_company_folder(user, db=db))
    assert summary["counts"]["entities"] == 1
    assert summary["counts"]["technical_capabilities"] == 1
    assert summary["counts"]["certifications"] == 2
    assert summary["counts"]["projects"] == 1
    assert summary["counts"]["partnerships"] == 1
    assert summary["counts"]["documents"] == 1
    assert summary["verified_documents"] == 1
    doc = db["company_documents"].docs[0]
    assert doc["scope"] == "company"
    assert doc["legacy_source"] == "product_knowledge_documents"
    assert doc["entity_id"] == db["company_entities"].docs[0]["_id"]
    assert doc["subject_refs"][0]["subject_type"] == "entity"


def test_sync_is_idempotent():
    user = _user()
    db = _db(user)
    first = asyncio.run(sync_company_folder(user, db=db))
    second = asyncio.run(sync_company_folder(user, db=db))
    assert first["counts"] == second["counts"]
    for name in (
        "company_entities", "company_documents", "company_certifications",
        "company_projects", "company_partnerships",
        "company_technical_capabilities",
    ):
        assert len(db[name].docs) == first["counts"].get(
            {
                "company_entities": "entities",
                "company_documents": "documents",
                "company_certifications": "certifications",
                "company_projects": "projects",
                "company_partnerships": "partnerships",
                "company_technical_capabilities": "technical_capabilities",
            }[name]
        )


def test_tenant_isolation():
    user_a = _user()
    user_b = _user()
    db = FakeDB()
    db.collections["company_capabilities"] = FakeColl([
        {"user_id": user_a.id, "services": [], "certifications": [],
         "references": [], "partners": []},
        {"user_id": user_b.id, "services": [], "certifications": [],
         "references": [], "partners": []},
    ])
    asyncio.run(sync_company_folder(user_a, db=db))
    asyncio.run(sync_company_folder(user_b, db=db))
    assert len(db["company_entities"].docs) == 2
    assert len({doc["tenant_id"] for doc in db["company_entities"].docs}) == 2


def test_folder_summary_returns_counts():
    user = _user()
    db = _db(user)
    asyncio.run(sync_company_folder(user, db=db))
    summary = asyncio.run(folder_summary(user, db=db))
    assert summary["entity"]["legal_name"] == "BYTE COMPUTER"
    assert summary["counts"]["documents"] == 1


def test_create_project_and_link_evidence():
    user = _user()
    db = _db(user)
    asyncio.run(sync_company_folder(user, db=db))
    entity_id = db["company_entities"].docs[0]["_id"]
    document_id = ObjectId()
    db["company_documents"].docs.append({
        "_id": document_id,
        "tenant_id": user.id,
        "filename": "completion.pdf",
        "document_type": "reference",
        "verification_status": "needs_review",
    })
    project = asyncio.run(create_project(user, {
        "title": "Data center project",
        "client_name": "Δημόσιος φορέας",
        "value_eur": 500000,
        "start_date": "2024-01-01",
    }, db=db))
    assert project["title"] == "Data center project"
    evidence = asyncio.run(link_evidence(user, {
        "subject_type": "project",
        "subject_id": str(project["_id"]),
        "document_id": str(document_id),
        "evidence_type": "completion_certificate",
        "page_number": 3,
        "quote": "Ολοκληρώθηκε επιτυχώς",
    }, db=db))
    assert evidence["project_id"] == project["_id"]
    updated = next(p for p in db["company_projects"].docs if str(p["_id"]) == project["_id"])
    assert updated["verification_status"] == "needs_review"
    detail = asyncio.run(folder_detail(user, db=db))
    assert len(detail["projects"]) == 2
    assert len(detail["project_evidence"]) == 1


def test_link_evidence_rejects_foreign_document():
    user = _user()
    other = _user()
    db = _db(user)
    asyncio.run(sync_company_folder(user, db=db))
    project = asyncio.run(create_project(user, {
        "title": "Project A", "client_name": "X",
    }, db=db))
    document_id = ObjectId()
    db["company_documents"].docs.append({
        "_id": document_id,
        "tenant_id": other.id,
        "filename": "foreign.pdf",
    })
    try:
        asyncio.run(link_evidence(user, {
            "subject_type": "project",
            "subject_id": str(project["_id"]),
            "document_id": str(document_id),
            "quote": "x",
        }, db=db))
        assert False, "expected LookupError"
    except LookupError:
        pass
