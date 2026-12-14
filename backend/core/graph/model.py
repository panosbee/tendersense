"""Versioned graph link model + time-aware calibrator persistence."""
from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any

from loguru import logger

MODEL_KIND = "graph_contract_link"
MODEL_COLLECTION = "ml_models"
CACHE: dict[str, Any] = {"version": None, "bundle": None, "meta": None}


def _dump(bundle: dict[str, Any]) -> bytes:
    import joblib

    buf = io.BytesIO()
    joblib.dump(bundle, buf)
    return buf.getvalue()


def _load(blob: bytes) -> dict[str, Any]:
    import joblib

    return joblib.load(io.BytesIO(blob))


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def save_model(
    db: Any,
    *,
    base: Any,
    calibrator: Any,
    feature_names: list[str],
    metrics: dict[str, Any],
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    version = _now().strftime("graph-link-%Y%m%dT%H%M%SZ")
    bundle = {
        "base": base,
        "calibrator": calibrator,
        "feature_names": list(feature_names),
        "version": version,
    }
    meta = {
        "kind": MODEL_KIND,
        "version": version,
        "active": True,
        "blob": _dump(bundle),
        "feature_names": list(feature_names),
        "metrics": metrics,
        "status": "experimental",
        "production_ready": False,
        "requires_next_period": True,
        "saved_at": _now(),
        **(metadata or {}),
    }
    await db[MODEL_COLLECTION].update_many(
        {"kind": MODEL_KIND, "active": True},
        {"$set": {"active": False}})
    await db[MODEL_COLLECTION].insert_one(meta)
    meta.pop("blob", None)
    CACHE.update({"version": None, "bundle": None, "meta": None})
    logger.info("graph link model stored: {}", version)
    return meta


async def load_active_model(db: Any) -> dict[str, Any] | None:
    doc = await db[MODEL_COLLECTION].find_one(
        {"kind": MODEL_KIND, "active": True},
        {"blob": 1, "version": 1, "feature_names": 1, "metrics": 1,
         "production_ready": 1, "status": 1, "train_year": 1,
         "calibration_period": 1, "test_period": 1, "validation": 1})
    if not doc:
        return None
    version = doc.get("version")
    if CACHE["version"] != version:
        CACHE["bundle"] = _load(doc["blob"])
        CACHE["version"] = version
        meta = {k: v for k, v in doc.items() if k != "blob"}
        CACHE["meta"] = meta
    return {**CACHE["meta"], "bundle": CACHE["bundle"]}


def predict(bundle: dict[str, Any], features: dict[str, Any]) -> float:
    import numpy as np
    import pandas as pd

    names = bundle["feature_names"]
    row = pd.DataFrame(
        [[float(features.get(name, 0.0)) for name in names]], columns=names)
    raw = bundle["base"].predict_proba(row)[:, 1]
    calibrated = bundle["calibrator"].predict_proba(raw.reshape(-1, 1))[:, 1]
    return float(calibrated[0])


def predict_many(bundle: dict[str, Any],
                 rows: list[dict[str, Any]]) -> list[float]:
    import numpy as np
    import pandas as pd

    names = bundle["feature_names"]
    matrix = pd.DataFrame([
        [float(row.get(name, 0.0)) for name in names] for row in rows],
        columns=names)
    raw = bundle["base"].predict_proba(matrix)[:, 1]
    calibrated = bundle["calibrator"].predict_proba(raw.reshape(-1, 1))[:, 1]
    return [float(x) for x in calibrated]
