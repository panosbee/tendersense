"""Index catalog products into Chroma for semantic search."""
from __future__ import annotations

import asyncio

from bson import ObjectId
from loguru import logger

from backend.core.embeddings.embedder import embed_texts
from backend.db.chroma import CATALOG_COLLECTION, get_collection
from backend.db.mongo import get_db
from backend.models.catalog import CatalogProduct


def _doc_text(p: CatalogProduct) -> str:
    knowledge_attributes = "\n".join(
        f"{key}: {value}" for key, value in p.knowledge_attributes.items()
    )
    parts = [
        p.name,
        "Υπηρεσία" if p.kind == "service" else "",
        p.category or "",
        p.manufacturer or "",
        p.description,
        " ".join(p.effective_synonyms),
        p.technical_specs,
        p.knowledge_summary,
        knowledge_attributes,
    ]
    return "\n".join(s for s in parts if s).strip()


def _embedding_id(user_id: str, sku: str) -> str:
    return f"product_{user_id}_{sku}"


_INDEX_BATCH_SIZE = 8  # small batches to avoid ONNX OOM


async def index_products(user_id: str, products: list[CatalogProduct]) -> int:
    if not products:
        return 0
    coll = get_collection(CATALOG_COLLECTION)
    total = 0
    for i in range(0, len(products), _INDEX_BATCH_SIZE):
        batch = products[i:i + _INDEX_BATCH_SIZE]
        ids = [_embedding_id(user_id, p.sku) for p in batch]
        docs = [_doc_text(p) for p in batch]
        embeds = await asyncio.to_thread(embed_texts, docs)
        metadatas = [
            {
                "user_id": user_id,
                "sku": p.sku,
                "name": p.name,
                "category": p.category or "",
                "manufacturer": p.manufacturer or "",
                "cpv_codes": ",".join(p.ai_generated_cpv),
            }
            for p in batch
        ]
        # upsert (avoids "Delete of nonexisting embedding ID" warnings)
        coll.upsert(ids=ids, embeddings=embeds, documents=docs, metadatas=metadatas)
        db = get_db()
        uid = ObjectId(user_id) if ObjectId.is_valid(user_id) else user_id
        for p, eid in zip(batch, ids, strict=True):
            p.embedding_id = eid
            query = ({"_id": p.id} if p.id is not None
                     else {"user_id": uid, "sku": p.sku})
            await db.catalogs.update_one(query, {"$set": {"embedding_id": eid}})
        total += len(batch)
    return total


def remove_products(user_id: str, skus: list[str]) -> int:
    if not skus:
        return 0
    coll = get_collection(CATALOG_COLLECTION)
    ids = [_embedding_id(user_id, sku) for sku in skus]
    try:
        coll.delete(ids=ids)
        return len(ids)
    except Exception as e:
        logger.warning("Chroma delete failed: {}", e)
        return 0
