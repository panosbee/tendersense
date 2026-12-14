"""Relations extraction worker — semantic layer Phase 2 (DeepSeek + evidence lock).

Τρέχει με το isolated venv (/opt/ts-ner-bench):
    /opt/ts-ner-bench/venv/bin/python scripts/relations_extract_worker.py --workers 6

Παίρνει έγγραφα που ΟΛΟΚΛΗΡΩΣΕ το NER (ner_extracted_at υπάρχει) και δεν έχουν
relations_extracted_at, φορτώνει τις οντότητες από `market_entities`, φτιάχνει
type-constrained candidate pairs, ένα LLM call/έγγραφο και γράφει `market_edges`
ΜΟΝΟ με τεκμηριωμένες σχέσεις (evidence-locked parsing). Claim-based parallelism.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.semantic.canonical import is_generic_org  # noqa: E402
from backend.core.semantic.relations import (  # noqa: E402
    build_prompt,
    candidate_pairs,
    parse_relations,
)
from scripts.ner_extract_worker import (  # noqa: E402
    CORPUS_SPECS,
    ENV_FILE,
    _doc_text,
    _load_env,
)

CLAIM_LEASE_SEC = 1800
MAX_ENTITIES_PER_DOC = 60
LLM_TIMEOUT_SEC = 90.0
MAX_RETRIES = 2
NO_THINKING = {"thinking": {"type": "disabled"}}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _claim_next(db, spec: dict, lease_sec: int, order: str = "desc"):
    stale = _now() - timedelta(seconds=lease_sec)
    sort_dir = -1 if order == "desc" else 1
    return db[spec["mongo"]].find_one_and_update(
        {"$and": [
            {"ner_extracted_at": {"$exists": True, "$ne": None}},
            {"$or": [{"relations_extracted_at": None},
                     {"relations_extracted_at": {"$exists": False}}]},
            {"$or": [{"relations_claimed_at": {"$exists": False}},
                     {"relations_claimed_at": {"$lt": stale}}]},
        ]},
        {"$set": {"relations_claimed_at": _now()}},
        sort=[("_id", sort_dir)],
        return_document=True,
    )


def _mark_done(db, spec: dict, doc_id) -> None:
    db[spec["mongo"]].update_one(
        {"_id": doc_id},
        {"$set": {"relations_extracted_at": _now()},
         "$unset": {"relations_claimed_at": ""}},
    )


class RelationLLM:
    def __init__(self, model: str) -> None:
        from openai import OpenAI  # lazy

        self.client = OpenAI(
            api_key=os.environ.get("LLM_API_KEY", ""),
            base_url=os.environ.get("LLM_BASE_URL", "https://api.deepseek.com"),
            timeout=LLM_TIMEOUT_SEC,
            max_retries=2,
        )
        self.model = model
        self.balance_exhausted_until = 0.0

    def extract(self, text: str, entities: list[dict]) -> list[dict]:
        if time.time() < self.balance_exhausted_until:
            return []
        system, user = build_prompt(text, entities)
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    max_tokens=1500,
                    extra_body=NO_THINKING,
                )
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
                if "402" in message or "insufficient" in message.lower():
                    self.balance_exhausted_until = time.time() + 1800
                    print("[rel] 402 insufficient balance — cooldown 30'",
                          file=sys.stderr, flush=True)
                    return []
                print(f"[rel] LLM failed (attempt {attempt}): {exc}",
                      file=sys.stderr, flush=True)
                if attempt < MAX_RETRIES:
                    time.sleep(1.5 * attempt)
                continue
            content = (response.choices[0].message.content or "").strip()
            return parse_relations(content, entities, text)
        return []


def _entity_docs(db, kind: str, source_id: str) -> list[dict]:
    docs = list(db["market_entities"].find(
        {"doc_kind": kind, "source_id": source_id},
        {"entity_type": 1, "text": 1, "normalized": 1, "generic": 1, "_id": 0},
    ).limit(MAX_ENTITIES_PER_DOC))
    out: list[dict] = []
    for d in docs:
        etype = d.get("entity_type")
        if etype in ("organization", "location"):
            # Generic/boilerplate («Νοσοκομείου», «ΕΛΛΗΝΙΚΗ ΔΗΜΟΚΡΑΤΙΑ») δεν
            # παράγουν σχέσεις — μολύνουν το γράφο.
            if d.get("generic") is True or is_generic_org(d.get("normalized") or ""):
                continue
        out.append(d)
    return out


def _process_doc(db, spec: dict, kind: str, doc: dict, llm: "RelationLLM | None",
                 dry_run: bool, model_name: str) -> int:
    text = _doc_text(spec, doc)
    source_id = str(doc.get(spec["id_field"]) or doc["_id"])
    entities = _entity_docs(db, kind, source_id)
    pairs = candidate_pairs(entities)
    if not pairs:
        if not dry_run:
            _mark_done(db, spec, doc["_id"])
        return 0
    relations = llm.extract(text, entities) if llm else []
    if dry_run:
        print(json.dumps({"source_id": source_id, "pairs": len(pairs),
                          "relations": relations[:5]}, ensure_ascii=False, default=str,
                         indent=1))
        return len(relations)
    db["market_edges"].delete_many({"doc_kind": kind, "source_id": source_id})
    now = _now()
    payload = [{
        "src_type": r["src"]["entity_type"], "src_normalized": r["src"]["normalized"],
        "src_text": r["src"]["text"][:300],
        "dst_type": r["dst"]["entity_type"], "dst_normalized": r["dst"]["normalized"],
        "dst_text": r["dst"]["text"][:300],
        "relation": r["rel"],
        "doc_kind": kind, "source_id": source_id, "doc_id": doc["_id"],
        "evidence_quote": r["quote"], "confidence": r["confidence"],
        "model": model_name, "extracted_at": now,
    } for r in relations]
    if payload:
        db["market_edges"].insert_many(payload, ordered=False)
    _mark_done(db, spec, doc["_id"])
    return len(payload)


def _worker_loop(worker_id: int, cfg: dict) -> None:
    from pymongo import MongoClient

    _load_env(ENV_FILE)
    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    llm = None if cfg["dry_run"] and not cfg["use_llm"] else RelationLLM(cfg["model"])
    model_name = cfg["model"] if llm else "no_llm"
    corpora = cfg["corpora"] or list(CORPUS_SPECS)

    done = 0
    edges_total = 0
    t0 = time.perf_counter()
    idle_rounds = 0
    while True:
        progressed = False
        for kind in corpora:
            spec = CORPUS_SPECS[kind]
            doc = _claim_next(db, spec, CLAIM_LEASE_SEC, cfg["order"])
            if doc is None:
                continue
            progressed = True
            try:
                edges_total += _process_doc(db, spec, kind, doc, llm,
                                            cfg["dry_run"], model_name)
                done += 1
            except Exception as exc:  # noqa: BLE001
                print(f"[rel] doc failed kind={kind} id={doc.get('_id')}: {exc}",
                      file=sys.stderr, flush=True)
                db[spec["mongo"]].update_one(
                    {"_id": doc["_id"]}, {"$unset": {"relations_claimed_at": ""}})
            if done % 10 == 0:
                elapsed = max(0.001, time.perf_counter() - t0)
                print(f"[rel] w{worker_id}: docs={done} edges={edges_total} "
                      f"rate={done / elapsed * 60:.1f}/min", flush=True)
            if cfg["limit"] and done >= cfg["limit"]:
                break
        if cfg["limit"] and done >= cfg["limit"]:
            break
        if not progressed:
            if not cfg["continuous"]:
                break
            idle_rounds += 1
            if idle_rounds % 12 == 1:
                print(f"[rel] w{worker_id}: idle", flush=True)
            time.sleep(max(10, cfg["idle_sleep"]))
    elapsed = max(0.001, time.perf_counter() - t0)
    print(f"[rel] w{worker_id} DONE: docs={done} edges={edges_total} "
          f"elapsed={elapsed:.0f}s rate={done / elapsed * 60:.1f}/min", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=os.environ.get("LLM_MODEL_CHAT", "deepseek-flash"))
    parser.add_argument("--corpus", action="append", default=None)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0, help="0 = χωρίς όριο")
    parser.add_argument("--continuous", action="store_true")
    parser.add_argument("--idle-sleep", type=int, default=120)
    parser.add_argument("--order", choices=("desc", "asc"), default="desc")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--use-llm", action="store_true",
                        help="με --dry-run: να καλέσει και το LLM")
    args = parser.parse_args()
    _load_env(ENV_FILE)

    cfg = {
        "model": args.model, "corpora": args.corpus, "limit": args.limit,
        "continuous": args.continuous, "idle_sleep": args.idle_sleep,
        "order": args.order, "dry_run": args.dry_run, "use_llm": args.use_llm,
    }
    workers = max(1, args.workers)
    if workers == 1:
        _worker_loop(1, cfg)
        return
    procs = [mp.Process(target=_worker_loop, args=(i + 1, cfg), daemon=False)
             for i in range(workers)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
