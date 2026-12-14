"""Catalog indexing must persist embedding_id for later matcher lookups."""
from __future__ import annotations

import pytest
from bson import ObjectId

from backend.core.embeddings import catalog_indexer
from backend.models.catalog import CatalogProduct


class FakeCatalogCollection:
    def __init__(self) -> None:
        self.upserts: list[dict] = []

    def upsert(self, ids, embeddings, documents, metadatas):
        self.upserts.append({"ids": ids, "documents": documents})
        return True


class FakeCatalogs:
    def __init__(self) -> None:
        self.updates: list[tuple[dict, dict]] = []

    async def update_one(self, query, update):
        self.updates.append((query, update))


class FakeDB:
    def __init__(self) -> None:
        self.catalogs = FakeCatalogs()


@pytest.mark.asyncio
async def test_index_products_persists_embedding_id(monkeypatch):
    uid = ObjectId()
    product = CatalogProduct(user_id=uid, sku="SVC-1", name="Υπηρεσία δικτύου", kind="service")
    collection = FakeCatalogCollection()
    db = FakeDB()
    monkeypatch.setattr(catalog_indexer, "get_collection", lambda _: collection)
    monkeypatch.setattr(catalog_indexer, "embed_texts", lambda docs: [[0.1, 0.2] for _ in docs])
    monkeypatch.setattr(catalog_indexer, "get_db", lambda: db)

    count = await catalog_indexer.index_products(str(uid), [product])

    expected = f"product_{uid}_SVC-1"
    assert count == 1
    assert product.embedding_id == expected
    assert collection.upserts[0]["ids"] == [expected]
    assert db.catalogs.updates == [
        ({"user_id": uid, "sku": "SVC-1"}, {"$set": {"embedding_id": expected}})
    ]
