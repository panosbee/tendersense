#!/usr/bin/env python3
"""Train του discount ML (quantile GBM) — offline στον server.

Χρήση: .venv/bin/python scripts/ml_train_discount.py
Αποθηκεύει versioned artifact στο Mongo (ml_models) + τυπώνει τα metrics.
Weekly retrain στο scheduler = roadmap (πρώτα να δούμε σταθερότητα).
"""
from __future__ import annotations

import asyncio
import sys


async def main() -> int:
    from backend.core.ml.discount import train_and_store
    from backend.db.mongo import get_db

    result = await train_and_store(get_db())
    if result.get("ok"):
        print(f"OK v{result['version']} | n_train={result['n_train']} "
              f"n_test={result['n_test']} | MAE(p50)={result['mae_p50']}% | "
              f"coverage(p25-p75)={result['coverage_p25_p75_pct']}% | "
              f"order_ok={result['quantile_order_ok']}")
        return 0
    print("FAIL:", result.get("error"))
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
