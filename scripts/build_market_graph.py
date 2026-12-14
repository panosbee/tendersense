"""CLI: χτίζει τον ντετερμινιστικό εταιρικό γράφο (βλ. build.py).

    python scripts/build_market_graph.py --dry-run
    python scripts/build_market_graph.py --apply

Ο orchestration ζει στο backend/core/market_graph/build.py (ίδιο και για
το εβδομαδιαίο scheduler job — ΜΙΑ πηγή αλήθειας).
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
    parser.add_argument("--limit", type=int, default=0, help="debug όριο rows")
    args = parser.parse_args()

    _load_env()
    from backend.core.market_graph.build import refresh_market_graph

    stats = await refresh_market_graph(
        dry_run=not args.apply, limit=args.limit)
    for k, v in stats.items():
        print(f"[graph] {k}: {v}")
    if not args.apply:
        print("[dry-run] καμία εγγραφή (--apply για εφαρμογή).")


if __name__ == "__main__":
    asyncio.run(_main())
