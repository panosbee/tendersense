"""CLI: φόρτωση λιστών κυρώσεων + matching (βλ. sanctions/engine.py).

    python scripts/load_sanctions.py --dry-run
    python scripts/load_sanctions.py --apply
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
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


async def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sources", default="",
                        help="π.χ. un ή ofac,un (default: όλες)")
    args = parser.parse_args()

    _load_env()
    from backend.core.sanctions.engine import refresh_sanctions

    srcs = [s.strip() for s in args.sources.split(",") if s.strip()] or None
    stats = await refresh_sanctions(dry_run=not args.apply, sources=srcs)
    for k, v in stats.items():
        if k == "sample_hits":
            print("[sanctions] sample hits:")
            for h in v:
                print("   ", h)
        else:
            print(f"[sanctions] {k}: {v}")
    if not args.apply:
        print("[dry-run] καμία εγγραφή (--apply για εφαρμογή).")


if __name__ == "__main__":
    asyncio.run(_main())
