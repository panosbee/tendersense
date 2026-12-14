"""Canonicalization worker v2 — Phase 3 production.

Entity resolution ΧΩΡΙΣ LLM:
1. REGISTRY από τα δεδομένα μας: `kimdis_contracts` (606k συμβάσεις →
   ~10k+ επίσημα ονόματα φορέων/αναδόχων) + `contracting_authorities`.
   Cached στο `entity_registry` (rebuild κάθε 7 μέρες).
2. CLUSTERING: union-find με blocking στο πρώτο στέλεχος — «Γ.Ν. Άρτας»,
   «Γενικό Νοσοκομείο Άρτας», «Νοσοκομείου Άρτας» → ένα cluster. Ό,τι αγγίζει
   registry παίρνει το ΕΠΙΣΗΜΟ όνομα.
3. BOILERPLATE QUARANTINE: «ΕΛΛΗΝΙΚΗ ΔΗΜΟΚΡΑΤΙΑ», «Τμήμα Προμηθειών»,
   μεμονωμένα τεμάχια («Νοσοκομείου») → generic=True, εκτός edges/API.
4. Γράφει: `entity_canonical`, `market_entities.canonical/generic`,
   `market_edges.*_canonical` (+ `has_generic_endpoint`).

Idempotent, incremental, μπορεί να τρέχει συνεχώς (systemd).
    /opt/ts-ner-bench/venv/bin/python scripts/canonicalize_worker.py --once
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.semantic.canonical import (  # noqa: E402
    CANONICAL_TYPES,
    canonical_key,
    canonicalize_rules_fingerprint,
    cluster_orgs,
    is_generic_org,
    is_meaningful,
)
from backend.core.semantic.rules import is_blocked  # noqa: E402
from scripts.ner_extract_worker import ENV_FILE, _load_env  # noqa: E402

BATCH_GROUPS = 2000
REGISTRY_MAX_AGE_DAYS = 7
EDGE_FIELDS = {
    "src": ("src_type", "src_normalized", "src_canonical"),
    "dst": ("dst_type", "dst_normalized", "dst_canonical"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _display(normalized: str) -> str:
    return " ".join(w.capitalize() for w in (normalized or "").split())


def _ensure_registry(db, *, force: bool = False) -> dict[str, str]:
    """Χτίζει/φορτώνει το registry επίσημων ονομάτων (cached 7 μέρες)."""
    meta = db["entity_registry"].find_one({"_id": "meta"})
    if not force and meta:
        built = meta.get("built_at")
        if isinstance(built, datetime):
            if built.tzinfo is None:  # η Mongo επιστρέφει naive UTC
                built = built.replace(tzinfo=timezone.utc)
            if _now() - built < timedelta(days=REGISTRY_MAX_AGE_DAYS):
                return {d["key"]: d["name"]
                        for d in db["entity_registry"].find({"_id": {"$ne": "meta"}},
                                                            {"key": 1, "name": 1, "_id": 0})}
    registry: dict[str, str] = {}
    counts: dict[str, int] = {}

    def _add(name: str | None, kind: str, n: int = 1,
             display: str | None = None) -> None:
        clean = " ".join(str(name or "").split())
        # Το ΚΗΜΔΗΣ καμιά φορά έχει suffixes τύπου « | Διαχείριση Διαγωνισμών».
        clean = clean.split("|")[0].strip(" -–·")
        if len(clean) < 4:
            return
        key = canonical_key("organization", clean)
        if not key or is_generic_org(key):
            return
        if counts.get(key, 0) >= n:
            return
        registry[key] = display or clean
        counts[key] = n

    try:
        for row in db["kimdis_contracts"].aggregate([
            {"$match": {"organization_name": {"$ne": None}}},
            {"$group": {"_id": "$organization_name", "n": {"$sum": 1}}},
            {"$sort": {"n": -1}}, {"$limit": 60000},
        ], allowDiskUse=True):
            _add(row["_id"], "authority", int(row.get("n") or 1))
    except Exception as exc:  # noqa: BLE001
        print(f"[canon] authorities registry failed: {exc}", file=sys.stderr, flush=True)
    try:
        for row in db["kimdis_contracts"].aggregate([
            {"$unwind": "$contractors"},
            {"$match": {"contractors.name": {"$ne": None}}},
            {"$group": {"_id": "$contractors.name", "n": {"$sum": 1}}},
            {"$sort": {"n": -1}}, {"$limit": 60000},
        ], allowDiskUse=True):
            _add(row["_id"], "contractor", int(row.get("n") or 1))
    except Exception as exc:  # noqa: BLE001
        print(f"[canon] contractors registry failed: {exc}", file=sys.stderr, flush=True)
    try:
        for doc in db["contracting_authorities"].find(
                {"official_name": {"$ne": None}}, {"official_name": 1, "_id": 0}):
            _add(doc.get("official_name"), "authority", 1)
    except Exception as exc:  # noqa: BLE001
        print(f"[canon] authorities collection failed: {exc}", file=sys.stderr, flush=True)
    # VAT-anchored aliases (έξυπνος γράφος): 79.5k εταιρείες με ίδιο ΑΦΜ =
    # ΙΔΙΑ οντότητα — τα variants οδηγούν στο best display name (όχι σε
    # όνομα-σκουπίδι του εκάστοτε variant).
    try:
        n_comp = 0
        for doc in db["market_companies"].find(
                {"name": {"$nin": [None, ""]}},
                {"name": 1, "aliases": 1, "_id": 0}):
            best = doc.get("name")
            _add(best, "company", 2)
            for alias in (doc.get("aliases") or [])[:6]:
                _add(alias, "company-alias", 1, display=best)
            n_comp += 1
        print(f"[canon] market_companies aliases: {n_comp} εταιρείες",
              flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[canon] company aliases failed: {exc}", file=sys.stderr,
              flush=True)

    db["entity_registry"].delete_many({"_id": {"$ne": "meta"}})
    if registry:
        db["entity_registry"].insert_many(
            [{"key": k, "name": v, "n": counts.get(k, 1)} for k, v in registry.items()],
            ordered=False)
    db["entity_registry"].update_one(
        {"_id": "meta"},
        {"$set": {"built_at": _now(), "size": len(registry)}},
        upsert=True)
    print(f"[canon] registry built: {len(registry)} επίσημα ονόματα", flush=True)
    return registry


def _pending_groups(db, etype: str, limit: int) -> list[tuple[str, str, int]]:
    rows = db["market_entities"].aggregate([
        {"$match": {"entity_type": etype, "canonicalized_at": None}},
        {"$group": {"_id": "$normalized", "n": {"$sum": 1}, "text": {"$first": "$text"}}},
        {"$sort": {"n": -1}}, {"$limit": limit},
    ], allowDiskUse=True)
    return [(r["_id"], r.get("text") or _display(r["_id"]), int(r.get("n") or 1))
            for r in rows if r.get("_id")]


def _write_group(db, etype: str, normalized: str, ckey: str, cname: str,
                 method: str, generic: bool, fingerprint: str, now: datetime) -> tuple[int, int]:
    db["entity_canonical"].update_one(
        {"entity_type": etype, "normalized": normalized},
        {"$set": {"entity_type": etype, "normalized": normalized,
                  "canonical_key": ckey, "canonical_name": cname,
                  "method": method, "generic": generic,
                  "rules_fp": fingerprint, "updated_at": now}},
        upsert=True)
    res = db["market_entities"].update_many(
        {"entity_type": etype, "normalized": normalized, "canonicalized_at": None},
        {"$set": {"canonical": ckey, "canonical_name": cname, "generic": generic,
                  "canonicalized_at": now}})
    entities_updated = res.modified_count
    edges_updated = 0
    for side, (type_f, norm_f, canon_f) in EDGE_FIELDS.items():
        set_doc = {canon_f: ckey, f"{side}_canonical_name": cname}
        if generic:
            set_doc["has_generic_endpoint"] = True
        eres = db["market_edges"].update_many(
            {type_f: etype, norm_f: normalized, f"{side}_canonical": None},
            {"$set": set_doc})
        edges_updated += eres.modified_count
    return entities_updated, edges_updated


def _backfill_orphan_edges(db, limit: int = 20000) -> int:
    """Γέφυρα για edges που μπήκαν ΜΕΤΑ την canonicalization της ομάδας τους.

    Ο κύριος loop ενημερώνει edges ΜΟΝΟ όταν γράφει μια ομάδα — τα νεότερα
    edges (νέες LLM εξαγωγές!) έμεναν για ΠΑΝΤΑ με canonical=None. Εδώ:
    lookup στο entity_canonical (ήδη υπολογισμένο) → γέμισμα πεδίων.
    """
    updated = 0
    for side, (type_f, norm_f, canon_f) in EDGE_FIELDS.items():
        rows = db["market_edges"].aggregate([
            {"$match": {canon_f: None, norm_f: {"$nin": [None, ""]}}},
            {"$group": {"_id": {"t": f"${type_f}", "n": f"${norm_f}"},
                        "c": {"$sum": 1}}},
            {"$sort": {"c": -1}}, {"$limit": limit},
        ], allowDiskUse=True)
        for r in rows:
            t = r["_id"].get("t")
            norm = r["_id"].get("n")
            if not t or not norm:
                continue
            ec = db["entity_canonical"].find_one(
                {"entity_type": t, "normalized": norm},
                {"canonical_key": 1, "canonical_name": 1, "generic": 1})
            if not ec or not ec.get("canonical_key"):
                continue
            set_doc = {canon_f: ec.get("canonical_key"),
                       f"{side}_canonical_name": ec.get("canonical_name")}
            if ec.get("generic"):
                set_doc["has_generic_endpoint"] = True
            res = db["market_edges"].update_many(
                {type_f: t, norm_f: norm, canon_f: None}, {"$set": set_doc})
            updated += res.modified_count
    return updated


def run_once(db, *, limit: int, dry_run: bool, rebuild_registry: bool = False) -> dict:
    t0 = time.perf_counter()
    registry = _ensure_registry(db, force=rebuild_registry)
    fingerprint = canonicalize_rules_fingerprint()
    now = _now()
    stats = {"registry": len(registry), "groups": 0, "entities_updated": 0,
             "edges_updated": 0, "generic": 0}
    for etype in ("organization", "location"):
        items = _pending_groups(db, etype, limit)
        mapping = cluster_orgs(items, registry if etype == "organization" else {})
        for normalized, display, _count in items:
            if etype == "organization" and is_generic_org(normalized):
                ckey, cname, method, generic = normalized, _display(normalized), "generic", True
                stats["generic"] += 1
            elif normalized in mapping:
                ckey, cname, method = mapping[normalized]
                generic = False
            else:
                ckey, cname, method, generic = normalized, display, "normalized", False
            if dry_run:
                print(f"[canon] {etype:13} {normalized[:38]:38} -> {str(cname)[:38]} "
                      f"({method}{' GENERIC' if generic else ''})", flush=True)
                stats["groups"] += 1
                continue
            e, d = _write_group(db, etype, normalized, ckey, cname, method,
                                generic, fingerprint, now)
            stats["entities_updated"] += e
            stats["edges_updated"] += d
            stats["groups"] += 1
    for etype in [t for t in CANONICAL_TYPES if t not in ("organization", "location")]:
        items = _pending_groups(db, etype, limit)
        for normalized, display, _count in items:
            ckey = canonical_key(etype, normalized) or normalized
            cname = display if display else _display(normalized)
            blocked = is_blocked(etype, normalized)
            meaningful = is_meaningful(etype, normalized) and not blocked
            method = "normalized" if meaningful else (
                "blocklisted" if blocked else "quarantined")
            if dry_run:
                flag = "" if meaningful else " QUARANTINE"
                print(f"[canon] {etype:13} {normalized[:38]:38} -> {ckey[:38]} ({method}){flag}",
                      flush=True)
                stats["groups"] += 1
                if not meaningful:
                    stats["generic"] += 1
                continue
            e, d = _write_group(db, etype, normalized, ckey, cname, method,
                                not meaningful, fingerprint, now)
            stats["entities_updated"] += e
            stats["edges_updated"] += d
            stats["groups"] += 1
            if not meaningful:
                stats["generic"] += 1
    stats["elapsed_sec"] = round(time.perf_counter() - t0, 1)
    if not dry_run:
        stats["orphan_edges_filled"] = _backfill_orphan_edges(db)
        db["canonical_state"].update_one(
            {"key": "progress"},
            {"$set": {"key": "progress", "updated_at": now, "last": stats}},
            upsert=True)
    return stats


def _reset_canonicalization(db) -> None:
    """Καθαρίζει canonicalization ΓΙΑ ΟΛΟΥΣ τους τύπους — re-run με νέους
    κανόνες/registry. (ΠΡΙΝ: ξε-μαρκάριζε μόνο org/location αλλά διέγραφε
    ΟΛΟ το entity_canonical → product/regulation έμεναν «canonicalized»
    χωρίς εγγραφή → αδύνατο backfill!)"""
    db["entity_canonical"].delete_many({})
    db["market_entities"].update_many(
        {},
        {"$unset": {"canonical": "", "canonical_name": "", "generic": "",
                    "canonicalized_at": ""}})
    db["market_edges"].update_many(
        {},
        {"$unset": {"src_canonical": "", "src_canonical_name": "",
                    "dst_canonical": "", "dst_canonical_name": "",
                    "has_generic_endpoint": ""}})
    print("[canon] reset ολοκληρώθηκε (ΟΛΟΙ οι τύποι + edges)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=BATCH_GROUPS)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--continuous", action="store_true")
    parser.add_argument("--sleep", type=int, default=120)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--rebuild-registry", action="store_true")
    parser.add_argument("--reset", action="store_true",
                        help="καθαρισμός canonicalization πριν το re-run")
    args = parser.parse_args()

    _load_env(ENV_FILE)
    from pymongo import MongoClient

    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    if args.reset:
        _reset_canonicalization(db)
        args.rebuild_registry = True
    while True:
        stats = run_once(db, limit=args.limit, dry_run=args.dry_run,
                         rebuild_registry=args.rebuild_registry)
        print(f"[canon] {json.dumps(stats, ensure_ascii=False)}", flush=True)
        args.rebuild_registry = False
        if args.once or not args.continuous:
            break
        if stats.get("groups", 0) == 0:
            time.sleep(max(30, args.sleep))


if __name__ == "__main__":
    main()
