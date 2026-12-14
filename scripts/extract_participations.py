"""A2b — εξαγωγή συμμετεχόντων από αποφάσεις κατακύρωσης (Διαύγεια).

Αλυσίδα: contract.refs.decision_ada → Διαύγεια detail → documentUrl →
κείμενο (PDF/HTML, OCR-aware infra) → evidence-locked εξαγωγή →
`tender_participants` (ανά tender_source/source_id).

    python scripts/extract_participations.py --dry-run --limit 20
    python scripts/extract_participations.py --apply --limit 5
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))


def _load_env() -> None:
    for env in (Path("/var/www/tendersense/.env"), REPO_ROOT / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


async def resolve_items(db, limit: int) -> list[dict]:
    from backend.core.company_bi.participation_job import resolve_items as _resolve

    return await _resolve(db, limit)


async def process_item(db, item: dict) -> dict:
    from backend.core.company_bi.participation_job import process_item as _process

    return await _process(db, item)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    db = AsyncIOMotorClient(os.environ["MONGO_URI"])[
        os.environ.get("MONGO_DB_NAME", "tendersense")]

    items = await resolve_items(db, args.limit)
    print(f"[resolve] {len(items)} items με decision_ada + tender")
    for it in items[:5]:
        print(f"  - {it['decision_ada']} → {it['tender_source']}:{it['tender_source_id']}"
              f" · {it['contract_title'][:50]}")
    if args.dry_run or not args.apply:
        print("[dry-run] καμία κλήση δικτύου/LLM")
        return
    for it in items:
        try:
            out = await process_item(db, it)
        except Exception as exc:  # noqa: BLE001
            out = {"ada": it["decision_ada"], "status": f"error: {exc}"}
        print("[extract]", out)


if __name__ == "__main__":
    asyncio.run(main())
