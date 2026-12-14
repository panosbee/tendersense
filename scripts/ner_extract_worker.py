"""NER extractor worker — semantic layer Phase 1 (GLiNER multi + deterministic).

Τρέχει ΜΕ ΤΟ ISOLATED VENV (/opt/ts-ner-bench) — καμία εξάρτηση στο prod venv:
    /opt/ts-ner-bench/venv/bin/python scripts/ner_extract_worker.py --workers 6

Τι κάνει ανά έγγραφο:
1. deterministic extraction (ποσά/ημερομηνίες/CPV — ισχύει για ΚΑΘΕ τομέα)
2. GLiNER multi-v2.1 (zero-shot labels πλήρους B2G κάλυψης, βλ. semantic/rules)
3. sector inference από CPV divisions (και οι 45, όχι μόνο ICT)
4. γράφει στο `market_entities` (idempotent ανά doc) + σημαίνει `ner_extracted_at`

Parallelism: CLAIM-based (find_one_and_update με lease) — N workers χωρίς
διπλο-δουλειά, ασφαλές σε restarts. Κάθε worker φορτώνει το μοντέλο μία φορά.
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

from backend.core.semantic.rules import (  # noqa: E402
    DEFAULT_LABELS,
    dedupe_entities,
    extract_deterministic,
    infer_sector_from_cpv,
    normalize_entity,
    sanity_filter,
    unescape_text,
)

DEFAULT_MODEL = "urchade/gliner_multi-v2.1"
# Το GLiNER multi v2.1 έχει όριο 384 subword tokens (~800-900 ελληνικά chars).
# 800 chars/chunk + overlap 100 => καμία σιωπηλή περικοπή.
CHUNK_CHARS = 800
CHUNK_OVERLAP = 100
MAX_CHUNKS_PER_DOC = 8
DEFAULT_THRESHOLD = 0.4
CLAIM_LEASE_SEC = 1800
ENV_FILE = Path(os.environ.get("TS_ENV_FILE", "/var/www/tendersense/.env"))

CORPUS_SPECS: dict[str, dict] = {
    "tender": {"mongo": "tenders", "id_field": "source_id",
               "text_fields": ("title", "description", "enriched_text"),
               "cpv_field": "cpv_codes"},
    "deliberation": {"mongo": "deliberations", "id_field": "guid",
                     "text_fields": ("title", "description"), "cpv_field": None},
    "signal": {"mongo": "pre_tender_signals", "id_field": "ada",
               "text_fields": ("subject", "enriched_text"), "cpv_field": None},
    "funding": {"mongo": "funding_calls", "id_field": "ada",
                "text_fields": ("subject", "enriched_text"), "cpv_field": "cpv_codes"},
    "ted": {"mongo": "ted_notices", "id_field": "publication_number",
            "text_fields": ("title", "description", "description_el"),
            "cpv_field": "cpv_codes"},
}


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _compact(value, limit: int) -> str:
    text = " ".join(unescape_text(value).split())
    return text if len(text) <= limit else text[:limit]


def _format_eur(value: float) -> str:
    return f"{value:,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")


def _to_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _to_iso(value) -> str | None:
    if value is None:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()[:10]
    return text or None


# Structured πεδία → entities με score 1.0: είναι αξιόπιστες «δομές» της πηγής
# (π.χ. estimated_value_eur), όχι μαντεψιά από το κείμενο — άρα δεν χάνονται
# όταν το κείμενο είναι φτωχό/boilerplate (συχνό στα ΚΗΜΔΗΣ announcements).
STRUCTURED_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "tender": (("estimated_value_eur", "amount"), ("deadline", "date")),
    "funding": (("amount_eur", "amount"), ("issue_date", "date")),
    "ted": (("amount_eur", "amount"), ("publication_date", "date")),
}


def _structured_entities(kind: str, doc: dict) -> list[dict]:
    out: list[dict] = []
    for field, label in STRUCTURED_FIELDS.get(kind, ()):
        raw = doc.get(field)
        if label == "amount":
            number = _to_float(raw)
            if number is None:
                continue
            out.append({"label": "amount", "text": _format_eur(number),
                        "value": number, "score": 1.0, "source": "structured"})
        else:
            iso = _to_iso(raw)
            if not iso:
                continue
            out.append({"label": "date", "text": iso, "value": iso,
                        "score": 1.0, "source": "structured"})
    return out


def _doc_text(spec: dict, doc: dict) -> str:
    parts: list[str] = []
    for field in spec["text_fields"]:
        chunk = _compact(doc.get(field), 4000)
        if chunk and chunk not in parts:
            parts.append(chunk)
    if spec.get("cpv_field"):
        cpvs = [str(c) for c in (doc.get(spec["cpv_field"]) or []) if c]
        if cpvs:
            parts.append("CPV: " + " ".join(cpvs))
    return "\n".join(parts)[:CHUNK_CHARS * MAX_CHUNKS_PER_DOC]


def _windows(text: str) -> list[tuple[int, str]]:
    if len(text) <= CHUNK_CHARS:
        return [(0, text)]
    step = max(1, CHUNK_CHARS - CHUNK_OVERLAP)
    out: list[tuple[int, str]] = []
    for start in range(0, len(text), step):
        out.append((start, text[start:start + CHUNK_CHARS]))
        if len(out) >= MAX_CHUNKS_PER_DOC:
            break
    return out


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Extractor:
    def __init__(self, model_name: str, threshold: float, threads: int = 4) -> None:
        try:
            import torch

            torch.set_num_threads(max(1, threads))
        except Exception:  # noqa: BLE001
            pass
        from gliner import GLiNER  # lazy — φορτώνει μόνο όταν τρέξει

        t0 = time.perf_counter()
        self.model = GLiNER.from_pretrained(model_name)
        self.labels = [label.lower() for label in DEFAULT_LABELS]
        self.threshold = threshold
        print(f"[ner] model {model_name} loaded in {time.perf_counter() - t0:.1f}s",
              flush=True)

    def extract(self, text: str) -> list[dict]:
        entities: list[dict] = []
        for offset, window in _windows(text):
            try:
                found = self.model.predict_entities(
                    window, self.labels, threshold=self.threshold)
            except Exception as exc:  # noqa: BLE001 — ποτέ crash για ένα chunk
                print(f"[ner] chunk failed: {exc}", file=sys.stderr, flush=True)
                continue
            for ent in found:
                entity = dict(ent)
                entity["label"] = str(entity.get("label") or "").lower()
                entity["start"] = (entity.get("start") or 0) + offset
                entity["end"] = (entity.get("end") or 0) + offset
                entity["source"] = "gliner"
                entities.append(entity)
        entities.extend(extract_deterministic(text))
        return dedupe_entities(sanity_filter(entities))


def _sector_entities(spec: dict, doc: dict, entities: list[dict]) -> list[dict]:
    codes: list[str] = []
    if spec.get("cpv_field"):
        codes.extend(str(c) for c in (doc.get(spec["cpv_field"]) or []) if c)
    codes.extend(str(e.get("value") or "") for e in entities if e.get("label") == "cpv")
    sectors: list[dict] = []
    seen: set[str] = set()
    for code in codes:
        sector = infer_sector_from_cpv(code)
        if sector and sector not in seen:
            seen.add(sector)
            sectors.append({"label": "sector", "text": sector, "value": sector,
                            "score": 0.9, "source": "cpv_map"})
    return sectors


def _entity_docs(doc_kind: str, source_id: str, doc_id, entities: list[dict],
                 model_name: str) -> list[dict]:
    now = _now()
    out: list[dict] = []
    for ent in entities:
        text = _compact(ent.get("text"), 500)
        normalized = normalize_entity(text)
        if not text or not normalized:
            continue
        out.append({
            "doc_kind": doc_kind, "source_id": source_id, "doc_id": doc_id,
            "entity_type": str(ent.get("label") or "other"),
            "text": text, "normalized": normalized, "value": ent.get("value"),
            "score": float(ent.get("score") or 0.0),
            "start": ent.get("start"), "end": ent.get("end"),
            "extractor": ent.get("source") or "gliner", "model": model_name,
            "extracted_at": now,
        })
    return out


def _process_doc(db, spec: dict, kind: str, doc: dict, extractor, model_name: str) -> int:
    text = _doc_text(spec, doc)
    source_id = str(doc.get(spec["id_field"]) or doc["_id"])
    entities = extractor.extract(text) if extractor else extract_deterministic(text)
    entities.extend(_sector_entities(spec, doc, entities))
    entities.extend(_structured_entities(kind, doc))
    db["market_entities"].delete_many({"doc_kind": kind, "source_id": source_id})
    payload = _entity_docs(kind, source_id, doc["_id"], entities, model_name)
    if payload:
        db["market_entities"].insert_many(payload, ordered=False)
    db[spec["mongo"]].update_one(
        {"_id": doc["_id"]},
        {"$set": {"ner_extracted_at": _now()}, "$unset": {"ner_claimed_at": ""}},
    )
    return len(entities)


def _claim_next(db, spec: dict, lease_sec: int, order: str = "desc"):
    stale = _now() - timedelta(seconds=lease_sec)
    sort_dir = -1 if order == "desc" else 1
    return db[spec["mongo"]].find_one_and_update(
        {"$and": [
            {"$or": [{"ner_extracted_at": None}, {"ner_extracted_at": {"$exists": False}}]},
            {"$or": [{"ner_claimed_at": {"$exists": False}}, {"ner_claimed_at": {"$lt": stale}}]},
        ]},
        {"$set": {"ner_claimed_at": _now()}},
        sort=[("_id", sort_dir)],
        return_document=True,
    )


def _worker_loop(worker_id: int, args_dict: dict) -> None:
    from pymongo import MongoClient

    _load_env(ENV_FILE)
    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]
    extractor = None if args_dict["no_gliner"] else Extractor(
        args_dict["model"], args_dict["threshold"], args_dict["threads"])
    model_name = args_dict["model"] if extractor else "deterministic"
    corpora = args_dict["corpora"] or list(CORPUS_SPECS)

    done = 0
    entities_total = 0
    t0 = time.perf_counter()
    idle_rounds = 0
    while True:
        progressed = False
        for kind in corpora:
            spec = CORPUS_SPECS[kind]
            doc = _claim_next(db, spec, CLAIM_LEASE_SEC, args_dict.get("order", "desc"))
            if doc is None:
                continue
            progressed = True
            try:
                entities_total += _process_doc(db, spec, kind, doc, extractor, model_name)
                done += 1
            except Exception as exc:  # noqa: BLE001
                print(f"[ner] doc failed kind={kind} id={doc.get('_id')}: {exc}",
                      file=sys.stderr, flush=True)
                db[spec["mongo"]].update_one(
                    {"_id": doc["_id"]}, {"$unset": {"ner_claimed_at": ""}})
            if done % 25 == 0:
                elapsed = max(0.001, time.perf_counter() - t0)
                print(f"[ner] w{worker_id}: docs={done} entities={entities_total} "
                      f"rate={done / elapsed * 60:.1f}/min", flush=True)
        if not progressed:
            if not args_dict["continuous"]:
                break
            idle_rounds += 1
            if idle_rounds % 12 == 1:
                print(f"[ner] w{worker_id}: idle — αναμονή για νέα έγγραφα", flush=True)
            time.sleep(max(10, args_dict["idle_sleep"]))
    elapsed = max(0.001, time.perf_counter() - t0)
    print(f"[ner] w{worker_id} DONE: docs={done} entities={entities_total} "
          f"elapsed={elapsed:.0f}s rate={done / elapsed * 60:.1f}/min", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--corpus", action="append", default=None)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--threads", type=int, default=4, help="torch threads/worker")
    parser.add_argument("--continuous", action="store_true",
                        help="συνεχής λειτουργία (systemd) — αλλιώς τρέχει μέχρι να τελειώσει")
    parser.add_argument("--idle-sleep", type=int, default=60)
    parser.add_argument("--order", choices=("desc", "asc"), default="desc",
                        help="desc = νεότερα πρώτα (προεπιλογή για BI/pre-tender)")
    parser.add_argument("--no-gliner", action="store_true", help="μόνο deterministic")
    args = parser.parse_args()

    args_dict = {
        "model": args.model, "threshold": args.threshold, "threads": args.threads,
        "corpora": args.corpus, "no_gliner": args.no_gliner,
        "continuous": args.continuous, "idle_sleep": args.idle_sleep,
        "order": args.order,
    }
    workers = max(1, args.workers)
    if workers == 1:
        _worker_loop(1, args_dict)
        return
    procs = [mp.Process(target=_worker_loop, args=(i + 1, args_dict), daemon=False)
             for i in range(workers)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()


if __name__ == "__main__":
    main()
