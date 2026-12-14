"""Χειροκίνητος κύκλος Scout (idempotent) — για έλεγχο/demo.

Χρήση:
    python -m scripts.run_scout                          # όλοι οι ενεργοί χρήστες
    python -m scripts.run_scout --email demo@spacehellas.gr
    python -m scripts.run_scout --corpus signal --corpus ted
    python -m scripts.run_scout --dry-run --no-twins
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.db.mongo import close_client  # noqa: E402
from backend.core.scout.service import run_scout  # noqa: E402


async def main(args: argparse.Namespace) -> None:
    try:
        stats = await run_scout(
            user_email=args.email,
            corpora=args.corpus or None,
            dry_run=args.dry_run,
            include_twins=not args.no_twins,
        )
        print(json.dumps(stats, ensure_ascii=False, indent=2, default=str))
    finally:
        await close_client()


def cli() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", default=None)
    parser.add_argument("--corpus", action="append", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-twins", action="store_true")
    asyncio.run(main(parser.parse_args()))


if __name__ == "__main__":
    cli()
