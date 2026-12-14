"""Retro-apply type quarantine — blocklists + patterns + type rules σε ΟΛΟ το corpus.

Τρέξε ΜΕΤΑ από αλλαγές σε TYPE_BLOCKLIST/TYPE_EXCLUDE_PATTERNS/is_meaningful
για να εφαρμοστούν ΚΑΙ στα ήδη εξαγμένα entities (χωρίς re-extraction).

    /opt/ts-ner-bench/venv/bin/python scripts/apply_type_quarantine.py --dry-run
    /opt/ts-ner-bench/venv/bin/python scripts/apply_type_quarantine.py
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.semantic.canonical import is_meaningful  # noqa: E402
from backend.core.semantic.rules import is_blocked, normalize_entity  # noqa: E402
from scripts.ner_extract_worker import ENV_FILE, _load_env  # noqa: E402

_TYPES = ("technology", "product", "service", "funding program", "regulation",
          "certification", "standard")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    _load_env(ENV_FILE)
    from pymongo import MongoClient

    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    total_q = total_edges = 0
    for etype in _TYPES:
        normals = db["market_entities"].distinct("normalized", {"entity_type": etype})
        blocked: list[str] = []
        for normalized in normals:
            if not normalized:
                continue
            if not is_meaningful(etype, normalized) or is_blocked(etype, normalized):
                blocked.append(normalized)
        if args.dry_run:
            print(f"[quarantine] {etype}: {len(blocked)}/{len(normals)} προς quarantine")
            for n in blocked[:5]:
                print("   -", n[:60])
            continue
        if not blocked:
            continue
        res = db["market_entities"].update_many(
            {"entity_type": etype, "normalized": {"$in": blocked},
             "generic": {"$ne": True}},
            {"$set": {"generic": True}})
        total_q += res.modified_count
        db["entity_canonical"].update_many(
            {"entity_type": etype, "normalized": {"$in": blocked}},
            {"$set": {"generic": True, "method": "blocklisted"}})
        for type_f, norm_f in (("src_type", "src_normalized"),
                               ("dst_type", "dst_normalized")):
            eres = db["market_edges"].update_many(
                {type_f: etype, norm_f: {"$in": blocked}},
                {"$set": {"has_generic_endpoint": True}})
            total_edges += eres.modified_count
        print(f"[quarantine] {etype}: {res.modified_count} entities "
              f"(blocked variants={len(blocked)})")
    print(f"[quarantine] ΣΥΝΟΛΟ entities={total_q} edge flags={total_edges}")


if __name__ == "__main__":
    main()
