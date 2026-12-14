"""FundSense — Semantic layer (local e5 embeddings + Qdrant).

Σκοπός: **semantic recall** για ευκαιρίες χρηματοδότησης και χρηματοδοτημένα
έργα — «βρες μου προσκλήσεις σαν αυτή», αναζήτηση με νόημα αντί για λέξεις.

Αρχές (ίδιες με το υπόλοιπο FundSense):
- **Καμία εξωτερική κλήση / μηδέν κόστος**: τοπικό μοντέλο e5 (multilingual),
  ίδια υποδομή με τα tenders (Qdrant).
- **Deterministic φίλτρα παραμένουν** — το semantic είναι layer ανάκλησης,
  όχι «αλήθεια»· τα rows περνούν από τους ίδιους deterministic builders του
  catalog και κάθε αποτέλεσμα κουβαλά το score του.
- **Incremental**: indexάρουμε μόνο ό,τι άλλαξε (checksum → semantic_checksum).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.embeddings.embedder import embed_single, embed_texts

FS_SEMANTIC_COLLECTION = "fs_semantic"
BATCH_SIZE = 32

KIND_OPPORTUNITY = "opportunity"
KIND_FUNDED = "funded"


def _as_text(*parts: Any) -> str:
    return " | ".join(str(p).strip() for p in parts if p and str(p).strip())


def opportunity_text(doc: dict[str, Any]) -> str:
    return _as_text(
        doc.get("title"), doc.get("program"), doc.get("topic"),
        doc.get("summary"), " ".join(doc.get("keywords") or []),
    )[:4000]


def funded_text(doc: dict[str, Any]) -> str:
    return _as_text(
        doc.get("title"), doc.get("acronym"), doc.get("summary"),
        " ".join(doc.get("keywords") or []),
    )[:4000]


def point_id(kind: str, source_id: str) -> str:
    return f"{kind}:{source_id}"


def _deadline_iso(doc: dict[str, Any]) -> str | None:
    value = doc.get("deadline") or doc.get("end_date")
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value) if value else None


def _meta(kind: str, doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": kind,
        "source_id": str(doc.get("source_id") or doc.get("_id")),
        "source": doc.get("source"),
        "status": doc.get("call_status") or doc.get("status"),
        "deadline": _deadline_iso(doc),
    }


def _text_for(kind: str, doc: dict[str, Any]) -> str:
    return opportunity_text(doc) if kind == KIND_OPPORTUNITY else funded_text(doc)


def _is_pending(doc: dict[str, Any], *, force: bool) -> bool:
    if force:
        return True
    checksum = doc.get("checksum")
    if not checksum:
        return True
    return doc.get("semantic_checksum") != checksum


async def index_documents(
    db: Any, kind: str, docs: list[dict[str, Any]], *, force: bool = False,
) -> dict[str, int]:
    """Indexάρει (incremental) τη λίστα εγγράφων στη Qdrant collection."""
    from backend.db.chroma import get_collection

    pending = [d for d in docs if _is_pending(d, force=force)]
    stats = {"pending": len(pending), "indexed": 0, "failed": 0}
    if not pending:
        return stats

    coll = get_collection(FS_SEMANTIC_COLLECTION)
    collection = ("fs_opportunities" if kind == KIND_OPPORTUNITY
                  else "fs_funded_projects")
    now = datetime.now(timezone.utc)
    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start:start + BATCH_SIZE]
        texts = [_text_for(kind, d) for d in batch]
        try:
            vectors = embed_texts(texts)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fundsense semantic: embed failed: {}", exc)
            stats["failed"] += len(batch)
            continue
        ids = [point_id(kind, str(d.get("source_id") or d.get("_id")))
               for d in batch]
        metas = [_meta(kind, d) for d in batch]
        try:
            coll.upsert(ids=ids, embeddings=vectors, metadatas=metas,
                        documents=texts)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fundsense semantic: upsert failed: {}", exc)
            stats["failed"] += len(batch)
            continue
        for doc in batch:
            try:
                await db[collection].update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"semantic_checksum": doc.get("checksum"),
                              "semantic_indexed_at": now}})
            except Exception:  # noqa: BLE001
                pass
        stats["indexed"] += len(batch)
    return stats


async def reindex(
    db: Any, *, max_docs: int = 2500, force: bool = False,
) -> dict[str, Any]:
    """Πλήρες (αλλά incremental) index για opportunities + funded."""
    out: dict[str, Any] = {}
    for kind, collection in ((KIND_OPPORTUNITY, "fs_opportunities"),
                             (KIND_FUNDED, "fs_funded_projects")):
        docs = [d async for d in db[collection].find({}).limit(max_docs)]
        out[kind] = await index_documents(db, kind, docs, force=force)
    return out


def result_rows(
    metas: list[dict[str, Any]], distances: list[float],
    docs_by_id: dict[str, dict[str, Any]], *,
    row_fn: Any, limit: int,
) -> list[dict[str, Any]]:
    """Καθαρή συνάρτηση: metas/distances + docs → rows με score (testable)."""
    rows: list[dict[str, Any]] = []
    for meta, dist in zip(metas, distances):
        source_id = str(meta.get("source_id") or "")
        doc = docs_by_id.get(source_id)
        if not doc:
            continue
        row = row_fn(doc)
        try:
            row["score"] = round(1.0 - float(dist), 3)
        except (TypeError, ValueError):
            row["score"] = None
        row["source_id"] = source_id
        rows.append(row)
        if len(rows) >= limit:
            break
    return rows


async def _rows_for_query(
    db: Any, *, kind: str, query_text: str, limit: int,
    exclude_source_id: str | None = None,
) -> list[dict[str, Any]]:
    from backend.core.fundsense.catalog import funded_row, opportunity_row
    from backend.db.chroma import get_collection

    if kind not in (KIND_OPPORTUNITY, KIND_FUNDED):
        raise ValueError(f"unknown semantic kind: {kind}")
    try:
        vector = embed_single(query_text, query=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fundsense semantic: query embed failed: {}", exc)
        return []

    coll = get_collection(FS_SEMANTIC_COLLECTION)
    fetch = min(100, limit * 3 + 1)
    try:
        res = coll.query(query_embeddings=[vector], n_results=fetch,
                         where={"kind": kind},
                         include=["metadatas"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("fundsense semantic: query failed: {}", exc)
        return []

    ids = (res.get("ids") or [[]])[0]
    distances = (res.get("distances") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    if exclude_source_id:
        kept = [(m, d) for m, d in zip(metas, distances)
                if str(m.get("source_id")) != str(exclude_source_id)]
        metas = [m for m, _ in kept]
        distances = [d for _, d in kept]

    collection = ("fs_opportunities" if kind == KIND_OPPORTUNITY
                  else "fs_funded_projects")
    source_ids = [str(m.get("source_id")) for m in metas if m.get("source_id")]
    rows_by_id: dict[str, dict[str, Any]] = {}
    if source_ids:
        async for doc in db[collection].find(
                {"source_id": {"$in": source_ids}}):
            rows_by_id[str(doc.get("source_id"))] = doc

    now = datetime.now(timezone.utc)
    if kind == KIND_OPPORTUNITY:
        row_fn = lambda d: opportunity_row(d, now)  # noqa: E731
    else:
        row_fn = funded_row
    return result_rows(metas, distances, rows_by_id, row_fn=row_fn,
                       limit=limit)


async def semantic_search(
    db: Any, *, kind: str, query: str, limit: int = 20,
) -> list[dict[str, Any]]:
    """Semantic αναζήτηση με φυσική γλώσσα."""
    query = (query or "").strip()
    if len(query) < 2:
        return []
    return await _rows_for_query(db, kind=kind, query_text=query, limit=limit)


async def similar_to(
    db: Any, *, kind: str, source_id: str, limit: int = 10,
) -> list[dict[str, Any]]:
    """«Σαν αυτή» — με βάση το κείμενο της ίδιας της εγγραφής."""
    collection = ("fs_opportunities" if kind == KIND_OPPORTUNITY
                  else "fs_funded_projects")
    doc = await db[collection].find_one({"source_id": str(source_id)})
    if not doc:
        return []
    text = _text_for(kind, doc)
    if not text:
        return []
    return await _rows_for_query(db, kind=kind, query_text=text, limit=limit,
                                 exclude_source_id=str(source_id))


def _pct(sorted_values: list[float], q: float) -> float:
    """Linear-interpolated percentile (q in 0..1) — καθαρή, testable."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = q * (len(sorted_values) - 1)
    low = int(pos)
    high = min(low + 1, len(sorted_values) - 1)
    frac = pos - low
    return float(sorted_values[low] * (1 - frac) + sorted_values[high] * frac)


def summarize_budget(values: list[float]) -> dict[str, Any]:
    """Στατιστική σύνοψη ποσών — deterministic, καμία εικασία."""
    clean = sorted(float(v) for v in values if v and float(v) > 0)
    n = len(clean)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "min": round(clean[0], 2),
        "p25": round(_pct(clean, 0.25), 2),
        "median": round(_pct(clean, 0.50), 2),
        "p75": round(_pct(clean, 0.75), 2),
        "max": round(clean[-1], 2),
    }


MIN_FORECAST_SAMPLE = 5


async def budget_forecast(
    db: Any, *, source_id: str, k: int = 12,
) -> dict[str, Any]:
    """Εκτίμηση εύρους προϋπολογισμού από **παρόμοια χρηματοδοτημένα έργα**.

    Deterministic στατιστική πάνω σε πραγματικές συνεισφορές ΕΕ. Αν το δείγμα
    είναι μικρό (<5) → **abstention** (ποτέ ψευδής βεβαιότητα).
    """
    opportunity = await db["fs_opportunities"].find_one(
        {"source_id": str(source_id)})
    if not opportunity:
        return {"abstained": True, "reason": "no_document"}
    text = opportunity_text(opportunity)
    if not text:
        return {"abstained": True, "reason": "no_text"}

    rows = await _rows_for_query(db, kind=KIND_FUNDED, query_text=text,
                                 limit=k)
    values = [float(r.get("ec_contribution_eur") or 0) for r in rows
              if r.get("ec_contribution_eur")]
    summary = summarize_budget(values)
    if summary.get("n", 0) < MIN_FORECAST_SAMPLE:
        return {"abstained": True, "reason": "small_sample",
                "n": summary.get("n", 0)}
    result = {
        "abstained": False,
        "n": summary["n"],
        "p25": summary["p25"],
        "median": summary["median"],
        "p75": summary["p75"],
        "min": summary["min"],
        "max": summary["max"],
        "sample": [{
            "source_id": r.get("source_id"),
            "acronym": r.get("acronym"),
            "ec_contribution_eur": r.get("ec_contribution_eur"),
        } for r in rows[:8]],
        "method": "similar_funded_ec_contribution",
        "note": ("Εκτίμηση από πραγματικές συνεισφορές ΕΕ παρόμοιων "
                 "χρηματοδοτημένων έργων (CORDIS). Είναι εύρος, όχι "
                 "δέσμευση ή πρόβλεψη έγκρισης."),
    }
    try:
        await db["fs_forecasts"].update_one(
            {"source_id": str(source_id)},
            {"$set": {"source_id": str(source_id), "p25": result["p25"],
                      "median": result["median"], "p75": result["p75"],
                      "n": result["n"],
                      "generated_at": datetime.now(timezone.utc)}},
            upsert=True)
    except Exception:  # noqa: BLE001 — το forecast δεν σπάει ποτέ
        pass
    return result
