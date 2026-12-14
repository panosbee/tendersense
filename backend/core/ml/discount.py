"""Discount ML v1 — quantile GBM (budget → τελική τιμή, ΚΗΜΔΗΣ).

**Τι προβλέπει**: P25/P50/P75 της έκπτωσης που ΚΛΕΙΝΕΙ ο νικητής, για
ΣΥΓΚΕΚΡΙΜΕΝΟ διαγωνισμό (cpv/budget/εποχή) — όχι ο global μέσος όρος.

**Γιατί GBM (sklearn HistGradientBoosting, quantile loss)**:
- tabular δεδομένα, CPU-only (36 threads διαθέσιμα), χωρίς GPU
- **quantile coverage** = μετρήσιμη αξιοπιστία («πόσο συχνά έπεσε μέσα το
  πραγματικό;» — πρέπει ≈50% για p25–p75!)
- **εξηγήσιμο** (feature importances) — evidence-first, ΟΧΙ black box!

**Artifact**: Mongo ``ml_models`` (versioned, joblib bytes) — το API
επιστρέφει ΠΑΝΤΑ version + n_train + coverage («το AI μας είχε δίκιο;»).

Roadmap: weekly retrain στο scheduler · SHAP-style drivers · org features
(target-encoding με out-of-fold, όχι leakage!).
"""
from __future__ import annotations

import io
import math
from datetime import datetime, timezone
from typing import Any

from loguru import logger

MODELS = "ml_models"
MODEL_KIND = "discount"
# ΠΡΟΣΟΧΗ: το year/month ΔΕΝ είναι features! Το training είναι σχεδόν όλο
# 2025 (104k/113k) ΚΑΙ το predict γίνεται για ΤΡΕΧΟΝ/ΜΕΛΛΟΝ έτος → raw year
# = extrapolation artifact (το «16.8% median» στο ΚΣΗΔΕ ήταν ΨΕΥΤΙΚΟ —
# μόνο το year=2026 το προκαλούσε!). Καθαρά subject features:
FEATURES = ("cpv2", "cpv4", "budget_log")
QUANTILES = (0.25, 0.50, 0.75)
MIN_TRAIN_ROWS = 500
# ΠΡΑΓΜΑΤΙΚΟΙ διαγωνισμοί: οι αποκλίσεις είναι ±30%+ (p10 -30.7%! min -197%!)
# — όχι το «0-10%» του ΚΗΜΔΗΣ. Ευρύτερο clip.
_MIN_DISCOUNT_PCT = -60.0
_MAX_DISCOUNT_PCT = 80.0


# ── Pure helpers (testable, χωρίς DB) ──────────────────────────────────────

def build_row(cpv: str | None, budget: Any, signed: Any,
              cost: Any) -> dict[str, Any] | None:
    """Μία σύμβαση → training row — None αν ελλιπής ή outlier έκπτωσης."""
    try:
        b = float(budget)
        c = float(cost)
    except (TypeError, ValueError):
        return None
    if b <= 0 or c <= 0:
        return None
    disc = 100.0 * (1.0 - c / b)
    if disc < _MIN_DISCOUNT_PCT or disc > _MAX_DISCOUNT_PCT:
        return None
    digits = "".join(ch for ch in str(cpv or "") if ch.isdigit())
    year = month = 0
    try:
        if hasattr(signed, "year"):
            year, month = int(signed.year), int(signed.month)
    except Exception:  # noqa: BLE001
        pass
    return {
        "cpv2": int(digits[:2] or 0),
        "cpv4": int(digits[:4] or 0),
        "budget_log": round(math.log10(max(b, 1.0)), 4),
        "year": year,
        "month": month,
        "discount": round(disc, 2),
    }


def row_to_features(row: dict[str, Any]) -> list[float]:
    return [float(row.get(k) or 0) for k in FEATURES]


def features_for(cpv: str | None, budget_eur: Any,
                 when: Any = None) -> list[float] | None:
    """Features για PREDICTION — ΜΟΝΟ subject (χωρίς year: extrapolation!).
    Το ``when`` διατηρείται για συμβατότητα κλήσης (αγνοείται)."""
    try:
        b = float(budget_eur)
    except (TypeError, ValueError):
        return None
    if b <= 0:
        return None
    digits = "".join(ch for ch in str(cpv or "") if ch.isdigit())
    return [float(digits[:2] or 0), float(digits[:4] or 0),
            round(math.log10(max(b, 1.0)), 4)]


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    i = min(len(sorted_vals) - 1, int(len(sorted_vals) * p))
    return sorted_vals[i]


def train(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """3× quantile HGBR + honest metrics. Τα rows ΠΡΕΠΕΙ να είναι χρονολογικά
    ταξινομημένα (το split είναι χρονολογικό — ποτέ random σε time series!)."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    rows = [r for r in rows if r]
    n = len(rows)
    if n < MIN_TRAIN_ROWS:
        return {"ok": False, "error": f"λίγα δείγματα ({n} < {MIN_TRAIN_ROWS})"}

    cut = int(n * 0.8)
    train_rows, test_rows = rows[:cut], rows[cut:]
    X_tr = [row_to_features(r) for r in train_rows]
    y_tr = [float(r["discount"]) for r in train_rows]
    X_te = [row_to_features(r) for r in test_rows]
    y_te = [float(r["discount"]) for r in test_rows]

    models: dict[float, Any] = {}
    for q in QUANTILES:
        m = HistGradientBoostingRegressor(
            loss="quantile", quantile=q, max_iter=250, learning_rate=0.06,
            min_samples_leaf=30, random_state=42)
        m.fit(X_tr, y_tr)
        models[q] = m

    preds = {q: models[q].predict(X_te) for q in QUANTILES}
    p25, p50, p75 = preds[0.25], preds[0.50], preds[0.75]
    mae = sum(abs(a - b) for a, b in zip(p50, y_te)) / max(1, len(y_te))
    inside = sum(1 for a, lo, hi in zip(y_te, p25, p75)
                 if lo <= a <= hi)
    coverage = 100.0 * inside / max(1, len(y_te))
    within_range = int(sum(1 for a, lo, hi in zip(y_te, p25, p75)
                           if lo <= hi))

    metrics = {
        "n_train": len(train_rows),
        "n_test": len(test_rows),
        "mae_p50": round(mae, 2),
        "coverage_p25_p75_pct": round(coverage, 1),
        "quantile_order_ok": within_range == len(y_te),
    }
    logger.info("discount ML: {}", metrics)
    return {"ok": True, "models": models, "metrics": metrics,
            "features": list(FEATURES)}


# ── Persistence: Mongo artifact (joblib bytes) ─────────────────────────────

def _dump(models: dict[float, Any]) -> bytes:
    import joblib

    buf = io.BytesIO()
    joblib.dump(models, buf)
    return buf.getvalue()


def _load(blob: bytes) -> dict[float, Any]:
    import joblib

    return joblib.load(io.BytesIO(blob))


async def load_training_rows(db: Any, *, limit: int = 50_000) -> list[dict]:
    """Ζεύγη από **ΠΡΑΓΜΑΤΙΚΟΥΣ ΔΙΑΓΩΝΙΣΜΟΥΣ**: tender (προϋπολογισμός
    διακήρυξης!) ↔ award (τιμή κατακύρωσης Διαύγειας Δ.1) — το temporal join.

    ΓΙΑΤΙ ΟΧΙ ΚΗΜΔΗΣ budget→cost: εκεί το contract_budget ≈ τελικό ποσό
    (82.6% «0%» — σχεδόν ταυτολογία!) και το μοντέλο ΑΠΟΤΥΓΧΑΝΕ στους
    πραγματικούς (validation: MAE 16.8πμ / coverage 5.7%!). Τα tender_awards
    = το σωστό target («πόσο κλείνει ένας διαγωνισμός vs της διακήρυξης»).
    """
    pipeline = [
        {"$match": {"discount_pct": {"$exists": True},
                    "tender_id": {"$ne": None}}},
        {"$lookup": {"from": "tenders", "localField": "tender_id",
                     "foreignField": "_id", "as": "t"}},
        {"$unwind": "$t"},
        {"$project": {"cpv": {"$arrayElemAt": ["$t.cpv_codes", 0]},
                      "value": "$t.estimated_value_eur",
                      "award": "$award_amount_eur",
                      "date": "$t.published_at"}},
        {"$limit": limit},
    ]
    rows: list[dict[str, Any]] = []
    async for d in db["tender_awards"].aggregate(pipeline):
        row = build_row(d.get("cpv"), d.get("value"),
                        d.get("date"), d.get("award"))
        if row:
            rows.append(row)
    rows.sort(key=lambda r: (r["year"], r["month"]))  # χρονολογικό!
    return rows


async def train_and_store(db: Any) -> dict[str, Any]:
    """Train + αποθήκευση versioned artifact. Επιστρέφει metrics."""
    rows = await load_training_rows(db)
    result = train(rows)
    if not result.get("ok"):
        return result
    version = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    await db[MODELS].update_one(
        {"kind": MODEL_KIND, "active": True},
        {"$set": {"active": False}}, upsert=False)
    await db[MODELS].insert_one({
        "kind": MODEL_KIND,
        "version": version,
        "active": True,
        "blob": _dump(result["models"]),
        "metrics": result["metrics"],
        "features": result["features"],
        "trained_at": datetime.now(timezone.utc),
    })
    logger.info("discount ML: stored v{} ({})", version,
                result["metrics"])
    return {"ok": True, "version": version, **result["metrics"]}


# ── Prediction (cached artifact) ───────────────────────────────────────────

_cache: dict[str, Any] = {"version": None, "models": None, "metrics": None}


async def predict_discount(db: Any, *, cpv: str | None, budget_eur: Any,
                           when: Any = None) -> dict[str, Any] | None:
    """P25/P50/P75 έκπτωσης για ΣΥΓΚΕΚΡΙΜΕΝΟ διαγωνισμό — None αν λείπει
    μοντέλο/δεδομένα (ΟΧΙ εικασίες, τίμια αποχή!)."""
    x = features_for(cpv, budget_eur, when or datetime.now(timezone.utc))
    if x is None:
        return None
    try:
        doc = await db[MODELS].find_one(
            {"kind": MODEL_KIND, "active": True},
            {"version": 1, "blob": 1, "metrics": 1})
        if not doc:
            return None
        if _cache["version"] != doc.get("version"):
            _cache["models"] = _load(doc["blob"])
            _cache["version"] = doc.get("version")
            _cache["metrics"] = doc.get("metrics") or {}
        out = {q: float(_cache["models"][q].predict([x])[0])
               for q in QUANTILES}
        # εγγύηση διάταξης (quantile crossing — σπάνιο, αλλά το διορθώνουμε)
        lo, mid, hi = sorted((out[0.25], out[0.50], out[0.75]))
        return {
            "p25_pct": round(lo, 1),
            "p50_pct": round(mid, 1),
            "p75_pct": round(hi, 1),
            "version": _cache["version"],
            "n_train": (_cache["metrics"] or {}).get("n_train"),
            "coverage_pct": (_cache["metrics"] or {}).get(
                "coverage_p25_p75_pct"),
            "method": "quantile GBM (ΚΗΜΔΗΣ budget→cost)",
        }
    except Exception as exc:  # noqa: BLE001 — ποτέ δεν σπάει το simulate
        logger.warning("discount ML predict failed: {}", exc)
        return None
