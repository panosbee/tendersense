"""Backfill data-quality flags σε kimdis_contracts (idempotent).

Σηματοδοτεί ΔΙΕΦΘΑΡΜΕΝΑ ποσά (placeholder ΚΗΜΔΗΣ κ.λπ.) — καθαρίζει και
τυχόν stale flags. Τρέχει άφοβα πολλές φορές.

    python scripts/backfill_value_quality.py --dry-run
    python scripts/backfill_value_quality.py --apply
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.market_graph.quality import (  # noqa: E402
    EUR_SANE_MAX,
    assess_amount,
)


def _load_env() -> None:
    for env in (Path("/var/www/tendersense/.env"), REPO_ROOT / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    _load_env()
    from pymongo import MongoClient

    db = MongoClient(os.environ["MONGO_URI"])[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    col = db["kimdis_contracts"]

    q = {"$or": [
        {"total_cost_without_vat": {"$gt": EUR_SANE_MAX}},
        {"value_suspect": True},
    ]}
    flagged = cleared = 0
    for doc in col.find(q, {"adam": 1, "title": 1, "total_cost_without_vat": 1,
                            "contract_budget": 1, "value_suspect": 1}):
        a = assess_amount(doc.get("total_cost_without_vat"),
                          doc.get("contract_budget"))
        if a["suspect"]:
            if not doc.get("value_suspect"):
                print(f"  FLAG {doc.get('adam')}: "
                      f"{doc.get('total_cost_without_vat'):,.0f} → "
                      f"display={a['display_eur']}")
            flagged += 1
            if args.apply:
                col.update_one({"adam": doc.get("adam")},
                               {"$set": {"value_suspect": True,
                                         "value_note": a["note"]}})
        else:
            if doc.get("value_suspect"):
                print(f"  CLEAR {doc.get('adam')} (τώρα sane)")
            cleared += 1
            if args.apply:
                col.update_one({"adam": doc.get("adam")},
                               {"$unset": {"value_suspect": "",
                                           "value_note": ""}})

    mode = "APPLIED" if args.apply else "DRY-RUN"
    print(f"[{mode}] flagged={flagged} cleared={cleared}")
    if not args.apply:
        print("καμία εγγραφή (--apply για εφαρμογή)")


if __name__ == "__main__":
    main()
