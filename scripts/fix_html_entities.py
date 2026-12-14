"""One-off/repair: HTML entities στο αποθηκευμένο κείμενο → πραγματικοί χαρακτήρες.

Ιστορικό bug: μέρος του corpus (κυρίως iSupplies enriched) αποθηκεύτηκε
entity-encoded («&Gamma;&epsilon;&nu;&iota;&kappa;ό»). Εδώ:
1. unescape σε title/description/enriched_text/subject ανά collection
2. unset ner_extracted_at/relations_extracted_at για ό,τι άλλαξε, ώστε οι
   workers να ξανα-εξάγουν ΚΑΘΑΡΑ (entities αντικαθίστανται per doc).

    /opt/ts-ner-bench/venv/bin/python scripts/fix_html_entities.py --limit 200000
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.semantic.rules import unescape_text  # noqa: E402
from scripts.ner_extract_worker import ENV_FILE, _load_env  # noqa: E402

COLLECTIONS: dict[str, tuple[str, ...]] = {
    "tenders": ("title", "description", "enriched_text"),
    "deliberations": ("title", "description"),
    "pre_tender_signals": ("subject", "enriched_text"),
    "funding_calls": ("subject", "enriched_text"),
    "ted_notices": ("title", "description", "description_el"),
}

ENTITY_RE = {"$regex": "&[a-zA-Z][a-zA-Z0-9]+;"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=300000)
    args = parser.parse_args()

    _load_env(ENV_FILE)
    from pymongo import MongoClient

    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    grand = 0
    for coll_name, fields in COLLECTIONS.items():
        coll = db[coll_name]
        query = {"$or": [{f: ENTITY_RE} for f in fields]}
        cursor = coll.find(query, {f: 1 for f in fields}).limit(args.limit)
        fixed = 0
        for doc in cursor:
            set_doc = {}
            for field in fields:
                value = doc.get(field)
                if isinstance(value, str) and "&" in value:
                    cleaned = unescape_text(value)
                    if cleaned != value:
                        set_doc[field] = cleaned
            if not set_doc:
                continue
            set_doc["ner_extracted_at"] = None
            set_doc["relations_extracted_at"] = None
            set_doc["ner_claimed_at"] = None
            set_doc["relations_claimed_at"] = None
            coll.update_one({"_id": doc["_id"]}, {"$set": set_doc})
            fixed += 1
        grand += fixed
        print(f"[fix] {coll_name}: {fixed} έγγραφα καθαρίστηκαν", flush=True)
    print(f"[fix] ΣΥΝΟΛΟ: {grand}")


if __name__ == "__main__":
    main()
