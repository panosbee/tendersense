"""FundSense — backfill βαθιάς ανάλυσης εγγράφων (PDF/OCR → δομημένα πεδία).

    python scripts/fundsense_deep_briefs.py --limit 10
    python scripts/fundsense_deep_briefs.py --limit 5 --force
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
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
                    os.environ.setdefault(key.strip(),
                                          value.strip().strip('"').strip("'"))
            return


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--lang", default="el", choices=("el", "en"))
    args = parser.parse_args()

    _load_env()
    from motor.motor_asyncio import AsyncIOMotorClient

    from backend.core.fundsense.documents import deep_extract_brief

    client = AsyncIOMotorClient(os.environ["MONGO_URI"])
    db = client[os.environ.get("MONGO_DB_NAME", "tendersense")]

    done_ids = {str(d.get("source_id")) async for d in db["fs_call_briefs"].find(
        {"deep.extracts": {"$exists": True}}, {"source_id": 1})}
    candidates = [d async for d in db["fs_opportunities"].find(
        {"raw.esST_URL": {"$exists": True, "$ne": None}},
        {"source_id": 1}).limit(500)]
    stats = {"checked": 0, "ok": 0, "abstained": 0, "failed": 0,
             "skipped": 0}
    for doc in candidates:
        sid = str(doc.get("source_id"))
        if not args.force and sid in done_ids:
            stats["skipped"] += 1
            continue
        if stats["checked"] >= args.limit:
            break
        stats["checked"] += 1
        try:
            brief = await deep_extract_brief(db, sid, lang=args.lang,
                                             force=args.force)
            deep = (brief or {}).get("deep") or {}
            total = sum(len(v) for v in (deep.get("extracts") or {}).values())
            if total:
                stats["ok"] += 1
                print(f"  {sid}: {total} πεδία ({deep.get('method')})")
            else:
                stats["abstained"] += 1
                print(f"  {sid}: abstained ({deep.get('reason') or 'no_fields'})")
        except Exception as exc:  # noqa: BLE001
            stats["failed"] += 1
            print(f"  {sid}: FAILED {type(exc).__name__}: {str(exc)[:120]}")
    print(stats)
    client.close()


if __name__ == "__main__":
    asyncio.run(main())
