"""Load a CPV taxonomy CSV/JSON into Mongo + Chroma.

Expected input formats (auto-detected by extension):
  - JSON:  [{"code": "33155000-1", "description_el": "...", "description_en": "...", "parent_code": "..."}]
  - CSV:   code,parent_code,level,description_el,description_en  (utf-8, comma-separated)

Usage:
    python -m scripts.load_cpv_taxonomy data/cpv.json
    python -m scripts.load_cpv_taxonomy data/cpv.csv

For the official EU SIMAP source (XML), pre-convert it to one of the above using
your tool of choice (not bundled to keep deps small).
"""
from __future__ import annotations

import asyncio
import csv
import json
import sys
from pathlib import Path

from loguru import logger

from backend.core.embeddings.embedder import embed_texts
from backend.db.chroma import CPV_COLLECTION, delete_collection, get_collection
from backend.db.mongo import close_client, get_db

CHUNK = 64


def _load(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    raise ValueError(f"Unsupported extension: {path.suffix}")


async def main(path: Path) -> None:
    items = _load(path)
    logger.info("Loaded {} CPV rows from {}", len(items), path)

    db = get_db()
    try:
        delete_collection(CPV_COLLECTION)
        logger.info("Dropped existing vector collection {} before rebuild", CPV_COLLECTION)
    except Exception as e:
        logger.info("No existing vector collection {} to drop: {}", CPV_COLLECTION, e)
    coll = get_collection(CPV_COLLECTION)

    # Mongo upserts
    for row in items:
        code = str(row.get("code") or "").strip()
        if not code:
            continue
        doc = {
            "code": code,
            "parent_code": (row.get("parent_code") or None),
            "level": int(row.get("level") or 0) if row.get("level") else None,
            "description_el": (row.get("description_el") or "").strip(),
            "description_en": (row.get("description_en") or "").strip(),
        }
        await db.cpv_codes.update_one({"code": code}, {"$set": doc}, upsert=True)

    # Chroma indexing — batch. Το κείμενο κάθε κωδικού περιλαμβάνει ΚΑΙ τους
    # ΓΟΝΕΙΣ του (έως 3 επίπεδα) ώστε το semantic search να τον βρίσκει ακόμα
    # κι όταν το query χρησιμοποιεί γενικότερους όρους (π.χ. «ηλεκτρόδια» →
    # 31711140 μέσω του 31710000 «Ηλεκτρονικός εξοπλισμός»).
    by_code = {str(r.get("code") or ""): r for r in items}

    def _index_text(row: dict) -> str:
        parts = [
            f"[{row['code']}] {(row.get('description_el') or '').strip()} | {(row.get('description_en') or '').strip()}"
        ]
        parent = str(row.get("parent_code") or "").strip()
        seen: set[str] = set()
        for _depth in range(3):
            if not parent or parent in seen:
                break
            parent_row = by_code.get(parent)
            if not parent_row:
                break
            seen.add(parent)
            parts.append(
                f" | {parent_row['code']} {(parent_row.get('description_el') or '').strip()}"
            )
            parent = str(parent_row.get("parent_code") or "").strip()
        return "".join(parts)

    valid = [r for r in items if (r.get("code") or "").strip()]
    for start in range(0, len(valid), CHUNK):
        batch = valid[start : start + CHUNK]
        ids = [f"cpv_{r['code']}" for r in batch]
        docs = [_index_text(r) for r in batch]
        metas = [{"code": r["code"], "level": int(r.get("level") or 0)} for r in batch]
        embeds = embed_texts(docs)
        coll.upsert(ids=ids, embeddings=embeds, documents=docs, metadatas=metas)
        logger.info("Indexed {}/{} CPV codes", min(start + CHUNK, len(valid)), len(valid))

    await close_client()
    logger.info("Done.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m scripts.load_cpv_taxonomy <path-to-cpv.json|csv>")
        sys.exit(1)
    asyncio.run(main(Path(sys.argv[1])))
