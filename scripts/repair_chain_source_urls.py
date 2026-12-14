"""Repair source_url on existing chain_edges by superseding affected rows.

The original edge is closed and a corrected version is inserted, so history and
content-addressed keys remain consistent. No source collection is modified.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.core.investsense.chain_edges import (  # noqa: E402
    CHAIN_EDGES,
    _content_hash,
    _identity,
)
from backend.db.mongo import close_client, get_db  # noqa: E402

RELATIONS = {"PUBLISHED_BY", "HAS_CPV", "AWARDED_AS", "AWARDED_TO"}


def _award_key(node: dict) -> str:
    raw = str(node.get("id") or "")
    return raw.split(":", 1)[1] if raw.startswith("award:") else ""


async def _fallback_url(db, row, tender_urls: dict[str, str]) -> str | None:
    source = str(row.get("source") or "")
    relation = str(row.get("relation") or "")
    if relation not in RELATIONS:
        return None
    tid = str(row.get("tender_id") or "")
    if source == "tenders":
        return tender_urls.get(tid)
    if source != "tender_awards":
        return None
    key = _award_key(row.get("src") or {}) or _award_key(row.get("dst") or {})
    if not key:
        return None
    award = await db["tender_awards"].find_one(
        {"$or": [{"award_ada": key}, {"ada": key}]},
        {"link": 1},
    )
    return str((award or {}).get("link") or "") or None


async def repair(db, *, limit: int, dry_run: bool) -> dict:
    rows = await db[CHAIN_EDGES].find(
        {"valid_to": None, "source_url": {"$in": [None, ""]}},
        {"src": 1, "dst": 1, "relation": 1, "source": 1, "source_id": 1,
         "source_url": 1, "tender_id": 1, "valid_from": 1, "created_at": 1,
         "observed_at": 1, "evidence_quote": 1, "confidence": 1, "pct": 1,
         "role": 1, "method": 1, "model": 1, "prompt_version": 1,
         "tenant_scope": 1, "status": 1, "supersedes": 1,
         "superseded_by": 1, "content_hash": 1, "identity_key": 1,
         "edge_key": 1},
    ).limit(limit).to_list(limit)
    tids = list({str(r.get("tender_id")) for r in rows if r.get("tender_id")})
    tender_urls: dict[str, str] = {}
    async for doc in db["tenders"].find(
            {"_id": {"$in": [ObjectId(x) for x in tids if ObjectId.is_valid(x)]}},
            {"url": 1}):
        url = str(doc.get("url") or "").strip()
        if url:
            tender_urls[str(doc["_id"])] = url

    stats = {"candidates": len(rows), "updatable": 0, "updated": 0,
             "skipped": 0, "errors": 0, "dry_run": dry_run}
    for row in rows:
        url = await _fallback_url(db, row, tender_urls)
        if not url:
            stats["skipped"] += 1
            continue
        stats["updatable"] += 1
        if dry_run:
            continue
        now = datetime.now(timezone.utc)
        old_key = row.get("edge_key")
        new_doc = {k: v for k, v in row.items() if k != "_id"}
        new_doc["source_url"] = url
        new_doc["content_hash"] = _content_hash(new_doc)
        new_doc["identity_key"] = _identity(new_doc)
        valid_from = new_doc.get("valid_from") or now
        new_doc["edge_key"] = hashlib.sha256(
            (new_doc["identity_key"] + new_doc["content_hash"]
             + valid_from.isoformat()).encode("utf-8")
        ).hexdigest()
        new_doc.update({"valid_to": None, "status": "current",
                        "supersedes": old_key, "superseded_by": None,
                        "observed_at": now, "created_at": now})
        try:
            await db[CHAIN_EDGES].update_one(
                {"edge_key": old_key, "valid_to": None},
                {"$set": {"valid_to": now, "status": "superseded",
                          "superseded_by": new_doc["edge_key"]}},
            )
            await db[CHAIN_EDGES].insert_one(new_doc)
            stats["updated"] += 1
        except DuplicateKeyError:
            stats["skipped"] += 1
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            print("ERR", old_key, str(exc)[:200])
    return stats


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=20000)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    db = get_db()
    try:
        print(json.dumps(await repair(
            db, limit=max(1, args.limit), dry_run=not args.apply),
            ensure_ascii=False, indent=2))
    finally:
        await close_client()


if __name__ == "__main__":
    asyncio.run(main())
