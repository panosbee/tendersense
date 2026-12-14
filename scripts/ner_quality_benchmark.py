"""NER quality benchmark — μετράει ΑΛΗΘΙΝΑ την ποιότητα του semantic layer.

1. DETERMINISTIC RECALL (amount/date): σε tenders που έχουν ΔΟΜΗΜΕΝΑ πεδία
   (estimated_value_eur / deadline), πόσο συχνά το NER βρήκε το ίδιο ποσό/έτος.
2. CUSTOM-LABEL PRECISION (LLM judge): δείγμα K entities (technology/product/
   service/funding program/regulation) κρίνονται από DeepSeek ως σωστά/λάθος
   με βάση τίτλο+περιγραφή εγγράφου. Wilson CI.

    /opt/ts-ner-bench/venv/bin/python scripts/ner_quality_benchmark.py --sample 300
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.core.semantic.rules import strip_accents  # noqa: E402
from scripts.ner_extract_worker import ENV_FILE, _load_env  # noqa: E402

JUDGE_TYPES = ("technology", "product", "service", "funding program", "regulation")
NO_THINKING = {"thinking": {"type": "disabled"}}
# Ο judge μερικές φορές λέει ok=false με reason «...είναι πρόγραμμα χρηματοδότησης».
# Τότε ξαναρωτάμε ΜΙΑ φορά ζητώντας συνέπεια ok↔reason.
_CONTRADICTION_RE = re.compile(
    r"(είναι .{0,25}(πρόγραμμα|ταμεί|ρύθμιση|υπηρεσία|προϊόν|τεχνολογ)|"
    r"σωστά|ορθά|αποτελεί)",
    re.IGNORECASE,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def deterministic_recall(db, sample: int) -> dict:
    docs = list(db["tenders"].find(
        {"ner_extracted_at": {"$exists": True, "$ne": None},
         "estimated_value_eur": {"$gt": 0},
         "deadline": {"$ne": None}},
        {"source_id": 1, "estimated_value_eur": 1, "deadline": 1, "_id": 0},
    ).sort("_id", -1).limit(sample))
    amount_hit = amount_total = 0
    date_hit = date_total = 0
    for doc in docs:
        ents = list(db["market_entities"].find(
            {"doc_kind": "tender", "source_id": str(doc["source_id"])},
            {"entity_type": 1, "value": 1, "normalized": 1, "_id": 0}))
        target_value = float(doc["estimated_value_eur"])
        amount_total += 1
        if any(e["entity_type"] == "amount" and e.get("value")
               and abs(float(e["value"]) - target_value) / target_value < 0.01
               for e in ents):
            amount_hit += 1
        deadline = doc.get("deadline")
        if deadline is not None:
            try:
                iso = deadline.strftime("%Y-%m-%d")
            except Exception:  # noqa: BLE001
                iso = str(deadline)[:10]
            date_total += 1
            if any(e["entity_type"] == "date" and str(e.get("value")) == iso
                   for e in ents):
                date_hit += 1
    lo_a, hi_a = _wilson(amount_hit, amount_total)
    lo_d, hi_d = _wilson(date_hit, date_total)
    return {
        "docs": len(docs),
        "amount_recall": round(amount_hit / amount_total, 3) if amount_total else None,
        "amount_n": amount_total,
        "amount_ci95": [round(lo_a, 3), round(hi_a, 3)],
        "date_recall": round(date_hit / date_total, 3) if date_total else None,
        "date_n": date_total,
        "date_ci95": [round(lo_d, 3), round(hi_d, 3)],
    }


def _doc_context(db, doc_kind: str, source_id: str, *, chars: int = 2000) -> str:
    coll = {"tender": "tenders", "deliberation": "deliberations",
            "signal": "pre_tender_signals", "funding": "funding_calls",
            "ted": "ted_notices"}.get(doc_kind)
    if not coll:
        return ""
    doc = db[coll].find_one({"source_id" if doc_kind == "tender" else
                             ("guid" if doc_kind == "deliberation" else
                              ("publication_number" if doc_kind == "ted" else "ada")): source_id})
    if not doc:
        return ""
    parts = [str(doc.get("title") or doc.get("subject") or "")]
    for field in ("description", "description_el", "enriched_text"):
        value = doc.get(field)
        if value:
            parts.append(str(value))
    return " | ".join(p for p in parts if p)[:chars]


def judge_precision(db, model: str, sample: int, workers: int) -> dict:
    from openai import OpenAI

    client = OpenAI(api_key=os.environ.get("LLM_API_KEY", ""),
                    base_url=os.environ.get("LLM_BASE_URL", "https://api.deepseek.com"),
                    timeout=60, max_retries=2)
    entities = []
    per_type = max(1, sample // len(JUDGE_TYPES))
    for etype in JUDGE_TYPES:
        entities.extend(list(db["market_entities"].aggregate([
            {"$match": {"entity_type": etype, "generic": {"$ne": True}}},
            {"$sample": {"size": per_type}},
        ])))

    def judge(ent: dict) -> dict | None:
        context = _doc_context(db, ent.get("doc_kind"), str(ent.get("source_id")))
        # Fairness: αν η οντότητα δεν εμφανίζεται ΚΑΝ στο context, δεν κρίνεται.
        if not context or strip_accents(str(ent.get("text") or "")).lower() not in \
                strip_accents(context).lower():
            return None
        prompt = (
            f"Έγγραφο (απόσπασμα): {context}\n\n"
            f"Οντότητα: «{ent.get('text')}» με τύπο «{ent.get('entity_type')}».\n"
            "ΟΡΙΣΜΟΙ ΤΥΠΩΝ (κρίνε ΜΕ ΑΥΤΟΥΣ):\n"
            "- funding program: ΚΑΘΕ επώνυμό πρόγραμμα/ταμείο/πλαίσιο χρηματοδότησης "
            "(π.χ. «ΕΣΠΑ», «Ταμείο Συνοχής», «Ταμείο Ανάκαμψης», «Κεντρική Μακεδονία 2021-2027»).\n"
            "- regulation: νόμοι, ΠΔ, ΚΥΑ, ΟΔΗΓΙΕΣ ΕΕ, ΚΑΝΟΝΙΣΜΟΙ, κανονιστικές αποφάσεις "
            "(π.χ. «ν. 4412/2016», «Οδηγία 2011/85/ΕΕ»).\n"
            "- service: κατηγορίες υπηρεσιών ακόμη και γενικές («καθαρισμός», «φύλαξη», "
            "«συντήρηση», «τεχνική υποστήριξη»). Μη δεκτά: κωδικοί, προϊόντα, φορείς.\n"
            "- technology: μόνο ονομαστικές/αναγνωρίσιμες τεχνολογίες (SIEM, TETRA, "
            "JavaScript, LED, GPS, τηλεϊατρική).\n"
            "- product: προϊόντα/υλικά/εξοπλισμός, δεκτές και κατηγορίες («ιατροτεχνολογικά "
            "προϊόντα», «πόρτες»).\n"
            "Απάντησε ΜΟΝΟ JSON: {\"ok\": true|false, \"reason\": \"έως 8 λέξεις\"}"
        )
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": "Είσαι αυστηρός ελεγκτής NER."},
                          {"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.0, max_tokens=80, extra_body=NO_THINKING)
            data = json.loads(response.choices[0].message.content or "{}")
            ok = 1 if data.get("ok") is True else 0
            reason = str(data.get("reason") or "")[:80]
            if ok == 0 and _CONTRADICTION_RE.search(reason):
                retry_prompt = (
                    prompt
                    + f"\nΗ προηγούμενη απάντησή σου ήταν ok=false με reason «{reason}», "
                    "που ΔΕΙΧΝΕΙ ότι η οντότητα είναι σωστή. Το ok ΠΡΕΠΕΙ να συμφωνεί "
                    "με το reason. Απάντησε ξανά ΜΟΝΟ JSON."
                )
                response = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": "Είσαι αυστηρός ελεγκτής NER."},
                              {"role": "user", "content": retry_prompt}],
                    response_format={"type": "json_object"},
                    temperature=0.0, max_tokens=80, extra_body=NO_THINKING)
                data = json.loads(response.choices[0].message.content or "{}")
                ok = 1 if data.get("ok") is True else 0
                reason = str(data.get("reason") or "")[:80]
            return {"ok": ok, "reason": reason}
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        verdicts = list(pool.map(judge, entities))
    judged = [v for v in verdicts if v is not None]
    ok = sum(v["ok"] for v in judged)
    lo, hi = _wilson(ok, len(judged))
    by_type: dict[str, dict] = {}
    by_score: dict[str, dict] = {}
    failures: list[dict] = []
    for ent, verdict in zip(entities, verdicts):
        if verdict is None:
            continue
        bucket = by_type.setdefault(ent["entity_type"], {"n": 0, "ok": 0})
        bucket["n"] += 1
        bucket["ok"] += verdict["ok"]
        score = float(ent.get("score") or 0.0)
        band = "lt50" if score < 0.5 else ("50_65" if score < 0.65 else "ge65")
        sb = by_score.setdefault(band, {"n": 0, "ok": 0})
        sb["n"] += 1
        sb["ok"] += verdict["ok"]
        if verdict["ok"] == 0 and len(failures) < 120:
            failures.append({"type": ent["entity_type"], "text": ent.get("text"),
                             "score": round(score, 2), "reason": verdict["reason"],
                             "doc_kind": ent.get("doc_kind")})
    return {
        "judged": len(judged),
        "unjudgeable": len(verdicts) - len(judged),
        "precision": round(ok / len(judged), 3) if judged else None,
        "precision_ci95": [round(lo, 3), round(hi, 3)],
        "by_type": {k: {"n": v["n"], "precision": round(v["ok"] / v["n"], 3)}
                    for k, v in by_type.items()},
        "by_score": {k: {"n": v["n"], "precision": round(v["ok"] / v["n"], 3)}
                     for k, v in sorted(by_score.items())},
        "failures_sample": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=300)
    parser.add_argument("--recall-sample", type=int, default=2000)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--skip-judge", action="store_true")
    args = parser.parse_args()

    _load_env(ENV_FILE)
    from pymongo import MongoClient

    db = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27019"))[
        os.environ.get("MONGO_DB_NAME", "tendersense")]

    t0 = time.perf_counter()
    report: dict = {"generated_at": _now(), "model": args.model}
    print("[bench] deterministic recall…", flush=True)
    report["deterministic"] = deterministic_recall(db, args.recall_sample)
    print(json.dumps(report["deterministic"], ensure_ascii=False, indent=1))
    if not args.skip_judge:
        print(f"[bench] LLM judge precision ({args.sample} entities, {args.workers} workers)…",
              flush=True)
        report["judge"] = judge_precision(db, args.model, args.sample, args.workers)
        print(json.dumps(report["judge"], ensure_ascii=False, indent=1))
    report["elapsed_sec"] = round(time.perf_counter() - t0, 1)
    db["ner_benchmark_reports"].insert_one(dict(report))
    print(f"[bench] DONE σε {report['elapsed_sec']}s (αποθηκεύτηκε στο ner_benchmark_reports)")


if __name__ == "__main__":
    main()
