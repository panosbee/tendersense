from __future__ import annotations

import asyncio
from bson import ObjectId

from backend.core.company_knowledge.canonical import ensure_canonical_for_legacy


class C:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q, projection=None, sort=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                return d
        return None

    async def insert_one(self, doc):
        row = dict(doc)
        row.setdefault("_id", ObjectId())
        self.docs.append(row)
        return type("R", (), {"inserted_id": row["_id"]})()

    async def update_one(self, q, update, upsert=False):
        for d in self.docs:
            if all(d.get(k) == v for k, v in q.items()):
                d.update(update.get("$set") or {})
                return


class DB:
    def __init__(self):
        self.colls = {}

    def __getitem__(self, name):
        return self.colls.setdefault(name, C())


def test_canonical_documents_are_tenant_scoped():
    db = DB()
    user = ObjectId()
    tenant_a = ObjectId()
    tenant_b = ObjectId()
    doc_a = ObjectId()
    doc_b = ObjectId()
    db["product_knowledge_documents"].docs.extend([
        {"_id": doc_a, "user_id": user, "tenant_id": tenant_a,
         "filename": "a.pdf", "sha256": "a", "storage_path": "/a.pdf"},
        {"_id": doc_b, "user_id": user, "tenant_id": tenant_b,
         "filename": "b.pdf", "sha256": "b", "storage_path": "/b.pdf"},
    ])
    asyncio.run(ensure_canonical_for_legacy(db, db["product_knowledge_documents"].docs[0]))
    asyncio.run(ensure_canonical_for_legacy(db, db["product_knowledge_documents"].docs[1]))
    canonical = db["company_documents"].docs
    assert len(canonical) == 2
    assert {row["tenant_id"] for row in canonical} == {tenant_a, tenant_b}
