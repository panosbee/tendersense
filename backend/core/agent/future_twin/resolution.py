"""Resolution & Learning v1 (Phase 6) — twin ↔ πραγματικός διαγωνισμός.

Όταν ένα project του γράφου φτάσει «tendered», το twin του κλείνει
(RESOLVED) και το resolution συγκρίνει το τελευταίο immutable snapshot
με τα πραγματικά πεδία της διακήρυξης: παράθυρο, budget, CPV.

Μόνο μετρημένη σύγκριση — ποτέ retroactive τροποποίηση προβλέψεων.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

RESOLUTIONS = "forecast_resolutions"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _score_window(pred: dict[str, Any], actual_dt: datetime | None) -> float | None:
    if not actual_dt or pred.get("abstained"):
        return None
    frm = _as_dt((pred.get("value") or {}).get("from"))
    to = _as_dt((pred.get("value") or {}).get("to"))
    if not frm or not to:
        return None
    if frm <= actual_dt <= to:
        return 1.0
    span = max((to - frm).total_seconds(), 86400)
    off = min(abs((actual_dt - frm).total_seconds()),
              abs((actual_dt - to).total_seconds()))
    return max(0.0, 1.0 - off / span)


def _score_budget(pred: dict[str, Any], actual_eur: float | None) -> float | None:
    if not actual_eur or pred.get("abstained"):
        return None
    v = pred.get("value") or {}
    lo, hi = v.get("min"), v.get("max")
    if lo is None or hi is None:
        return None
    if lo <= actual_eur <= hi:
        return 1.0
    return max(0.0, 1.0 - abs(actual_eur - ((lo + hi) / 2)) / max((hi - lo), 1.0))


def _score_cpv(pred: dict[str, Any], actual_cpvs: list[str]) -> float | None:
    if pred.get("abstained") or not actual_cpvs:
        return None
    predicted = set(pred.get("value") or [])
    actual = {(c or "")[:2] for c in actual_cpvs}
    if not predicted:
        return None
    return len(predicted & actual) / len(predicted | actual)


async def resolve_matured_twins() -> dict[str, Any]:
    """Για κάθε RESOLVED twin χωρίς resolution → σύγκρινε με τον πραγματικό tender."""
    db = get_db()
    resolved = await db["future_twins"].find({"status": "RESOLVED"}).to_list(1000)
    done = 0
    skipped = 0
    for twin in resolved:
        key = twin["key"]
        existing = await db[RESOLUTIONS].find_one({"twin_key": key})
        if existing:
            skipped += 1
            continue
        project = await db["projects"].find_one({"key": key})
        if not project:
            continue
        tender = None
        for s in project.get("stage_history") or []:
            if s.get("stage") == "tendered" and s.get("source") == "tenders":
                try:
                    tender = await db["tenders"].find_one({"_id": _oid(s.get("source_id"))})
                except Exception:  # noqa: BLE001
                    tender = None
                if tender:
                    break
        if not tender:
            continue
        snapshot = await db["forecast_snapshots"].find_one(
            {"twin_key": key}, sort=[("twin_version", -1)])
        if not snapshot:
            continue
        fields = (snapshot.get("payload") or {}).get("fields") or {}
        actual_dt = _as_dt(tender.get("published_at"))
        actual_eur = tender.get("estimated_value_eur")
        actual_cpvs = tender.get("cpv_codes") or []
        scores = {
            "publication_window": _score_window(fields.get("publication_window") or {}, actual_dt),
            "budget": _score_budget(fields.get("budget") or {}, actual_eur),
            "cpv_families": _score_cpv(fields.get("cpv_families") or {}, actual_cpvs),
        }
        measured = [v for v in scores.values() if v is not None]
        overall = round(sum(measured) / len(measured), 3) if measured else None
        doc = {
            "twin_key": key,
            "snapshot_version": snapshot.get("twin_version"),
            "actual_tender_id": str(tender.get("_id")),
            "actual_title": (tender.get("title") or "")[:300],
            "actual_published_at": actual_dt.isoformat() if actual_dt else None,
            "actual_budget_eur": actual_eur,
            "actual_cpvs": actual_cpvs,
            "field_scores": scores,
            "overall_score": overall,
            "resolved_at": _now(),
            "human_reviewed": False,
        }
        await db[RESOLUTIONS].update_one({"twin_key": key}, {"$set": doc}, upsert=True)
        done += 1
    logger.info("twin resolution: done={} skipped={}", done, skipped)
    return {"done": done, "skipped": skipped,
            "total": await db[RESOLUTIONS].count_documents({})}


def _oid(v: Any) -> Any:
    try:
        from bson import ObjectId

        return ObjectId(v)
    except Exception:
        return v
