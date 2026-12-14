"""Migration: relevance_cache + twin_relevance → relevance_verdicts.

Idempotent (upsert ανά user/corpus/item). Τρέξε ΜΙΑ φορά μετά το deploy του
verdict store ώστε τα ζεστά caches να μη χαθούν (radar χωρίς cold LLM).

Χρήση: python -m scripts.migrate_verdict_store
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core.ai import verdict_store  # noqa: E402
from backend.db.mongo import close_client, get_db  # noqa: E402


async def run() -> None:
    db = get_db()
    await verdict_store.ensure_indexes()

    # relevance_cache: {user_id, namespace, item_key, fingerprint, relevant, score, reason, model}
    n_gate = 0
    async for d in db["relevance_cache"].find({}):
        await verdict_store.record_verdicts(
            d.get("user_id"), str(d.get("namespace") or ""),
            [{
                "item_key": d.get("item_key"),
                "fingerprint": d.get("fingerprint"),
                "relevant": d.get("relevant"),
                "score": d.get("score"),
                "reason": d.get("reason"),
                "model": d.get("model"),
            }],
            source="migrated",
        )
        n_gate += 1

    # twin_relevance: {user_id, twin_key, fingerprint, relevant, confidence, reason, model}
    n_twin = 0
    async for d in db["twin_relevance"].find({}):
        await verdict_store.record_verdicts(
            d.get("user_id"), "twin",
            [{
                "item_key": d.get("twin_key"),
                "fingerprint": d.get("fingerprint"),
                "relevant": d.get("relevant"),
                "score": d.get("confidence"),
                "reason": d.get("reason"),
                "model": d.get("model"),
            }],
            source="migrated",
        )
        n_twin += 1

    print(f"migrated: relevance_cache={n_gate} twin_relevance={n_twin}")
    await close_client()


if __name__ == "__main__":
    asyncio.run(run())
