"""Build a bootstrap sector benchmark from public procurement data.

This does not call an LLM and does not pretend the labels are human ground
truth. Use it to create a first sector-balanced set, then review a sample and
add real customer/feedback labels.

    cd /var/www/tendersense
    .venv/bin/python scripts/build_match_benchmark.py --per-sector 50 --out /tmp/bench.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.core.evaluation.benchmark import bootstrap_cases  # noqa: E402
from backend.db.mongo import get_db  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-sector", type=int, default=50)
    parser.add_argument("--out", default="match_benchmark_bootstrap.json")
    args = parser.parse_args()
    cases = await bootstrap_cases(get_db(), per_sector=max(1, args.per_sector))
    payload = {
        "label_source": "cpv_rule_bootstrap",
        "needs_review": True,
        "count": len(cases),
        "cases": [asdict(c) for c in cases],
    }
    Path(args.out).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    by = {}
    for c in cases:
        by[c.sector] = by.get(c.sector, 0) + 1
    print("benchmark cases:", len(cases), by)
    print("written:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
