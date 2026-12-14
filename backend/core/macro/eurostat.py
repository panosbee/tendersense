"""Eurostat REST adapter — deterministic macro series, no LLM.

The public dissemination API returns JSON with a linear observation index.
We decode it into one series document and one observation per period. This is
the macro layer for sector sensitivity, stress scenarios and early warning.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

BASE = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
SERIES = "macro_series"
OBSERVATIONS = "macro_observations"

DATASETS: dict[str, dict[str, str]] = {
    "sts_inpr_m": {
        "label": "Βιομηχανική παραγωγή (μηνιαία)",
        "freq": "M", "nace_r2": "C", "geo": "EL",
        "lastTimePeriod": "24",
    },
    "sts_copr_m": {
        "label": "Παραγωγή κατασκευών/βιομηχανίας (B-D_F proxy)",
        "freq": "M", "nace_r2": "B-D_F", "s_adj": "SCA", "unit": "I21",
        "geo": "EL", "lastTimePeriod": "24",
    },
    "sts_intvnd_m": {
        "label": "Κύκλος εργασιών υπηρεσιών (μηνιαία)",
        "freq": "M", "indic_bt": "NETTUR_NDOM", "geo": "EL",
        "lastTimePeriod": "24",
    },
    "nrg_pc_205": {
        "label": "Τιμές ηλεκτρισμού μη οικιακών καταναλωτών",
        "freq": "S", "siec": "E7000", "nrg_cons": "MWH500-1999",
        "tax": "X_TAX", "currency": "EUR", "geo": "EL",
        "lastTimePeriod": "8",
    },
}


def _inverse(index: dict[str, int] | None) -> dict[int, str]:
    return {int(v): str(k) for k, v in (index or {}).items()}


def decode_payload(
    payload: dict[str, Any], *, dataset: str, source_url: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Decode Eurostat JSON into series metadata + observations."""
    ids = list(payload.get("id") or [])
    sizes = list(payload.get("size") or [])
    if not ids or len(ids) != len(sizes) or any(int(s) <= 0 for s in sizes):
        return [], []
    dims = payload.get("dimension") or {}
    values = payload.get("value") or {}
    statuses = payload.get("status") or {}
    inverse = {
        dim: _inverse((dims.get(dim) or {}).get("category", {}).get("index"))
        for dim in ids
    }
    updated = str((payload.get("extension") or {}).get("updated")
                  or payload.get("updated") or "")
    dataset_label = str(payload.get("label") or DATASETS.get(dataset, {}).get(
        "label") or dataset)

    series: dict[str, dict[str, Any]] = {}
    observations: list[dict[str, Any]] = []
    for raw_pos, raw_value in values.items():
        if raw_value is None:
            continue
        try:
            position = int(raw_pos)
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        coords: dict[str, str] = {}
        remainder = position
        for dim, size in reversed(list(zip(ids, sizes))):
            size_i = int(size)
            coords[dim] = inverse[dim].get(remainder % size_i, "")
            remainder //= size_i
        period = coords.get("time") or ""
        if not period:
            continue
        series_dims = {k: coords[k] for k in ids if k != "time"}
        identity = json.dumps(series_dims, sort_keys=True, ensure_ascii=False)
        series_id = (f"eurostat:{dataset}:"
                     + hashlib.sha1(identity.encode("utf-8")).hexdigest()[:16])
        meta = series.setdefault(series_id, {
            "series_id": series_id,
            "dataset": dataset,
            "dataset_label": dataset_label,
            "dimensions": series_dims,
            "geo": coords.get("geo") or "",
            "unit": coords.get("unit") or "",
            "source": "eurostat",
            "source_url": source_url,
            "updated": updated,
        })
        if period >= str(meta.get("last_period") or ""):
            meta["last_period"] = period
            meta["last_value"] = value
            meta["last_status"] = statuses.get(str(raw_pos))
        observations.append({
            "series_id": series_id,
            "dataset": dataset,
            "period": period,
            "value": value,
            "status": statuses.get(str(raw_pos)),
            "dimensions": series_dims,
            "source": "eurostat",
            "source_url": source_url,
        })
    return list(series.values()), observations


async def fetch_dataset(
    dataset: str, *, client: httpx.AsyncClient | None = None,
    params: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    spec = dict(DATASETS.get(dataset) or {})
    spec.pop("label", None)
    spec.update(params or {})
    spec.setdefault("format", "JSON")
    spec.setdefault("lang", "EN")
    own = client is None
    client = client or httpx.AsyncClient(timeout=30.0)
    try:
        response = await client.get(f"{BASE}/{dataset}", params=spec)
        response.raise_for_status()
        payload = response.json()
    finally:
        if own:
            await client.aclose()
    return decode_payload(
        payload, dataset=dataset, source_url=str(response.request.url))


async def sync_dataset(
    db: Any, dataset: str, *, client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    if dataset not in DATASETS:
        raise ValueError(f"unknown Eurostat dataset: {dataset}")
    series, observations = await fetch_dataset(dataset, client=client)
    now = datetime.now(timezone.utc)
    for item in series:
        item["fetched_at"] = now
        await db[SERIES].update_one(
            {"series_id": item["series_id"]},
            {"$set": item},
            upsert=True,
        )
    for item in observations:
        item["fetched_at"] = now
        await db[OBSERVATIONS].update_one(
            {"series_id": item["series_id"], "period": item["period"]},
            {"$set": item},
            upsert=True,
        )
    stats = {"dataset": dataset, "series": len(series),
             "observations": len(observations)}
    logger.info("eurostat sync: {}", stats)
    return stats


async def sync_all(
    db: Any, *, datasets: list[str] | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    names = datasets or list(DATASETS)
    results = []
    for dataset in names:
        try:
            results.append(await sync_dataset(db, dataset, client=client))
        except Exception as exc:  # noqa: BLE001
            logger.warning("eurostat {} failed: {}", dataset, exc)
            results.append({"dataset": dataset, "error": str(exc)})
    return {"datasets": len(results), "results": results}


async def latest(
    db: Any, *, dataset: str | None = None, limit: int = 100,
) -> dict[str, Any]:
    query = {"dataset": dataset} if dataset else {}
    rows = await db[SERIES].find(
        query, {"_id": 0, "fetched_at": 0},
    ).sort([("dataset", 1), ("last_period", -1)]).limit(
        max(1, min(int(limit), 300))).to_list(300)
    return {"items": rows, "count": len(rows),
            "datasets": list(DATASETS)}


__all__ = [
    "DATASETS", "OBSERVATIONS", "SERIES", "decode_payload", "fetch_dataset",
    "latest", "sync_all", "sync_dataset",
]
