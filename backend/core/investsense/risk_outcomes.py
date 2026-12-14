"""Human-recorded risk outcomes — the dataset required for calibration."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from bson import ObjectId

COLLECTION = "invest_risk_outcomes"
OUTCOME_TYPES = ("distress", "stable", "deteriorating", "recovered")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _public(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k not in ("_id", "org_id")}
    out["id"] = str(doc.get("_id") or "")
    if isinstance(out.get("created_at"), datetime):
        out["created_at"] = out["created_at"].isoformat()
    return out


async def add_outcome(db: Any, org_id: ObjectId, data: dict[str, Any],
                      *, user_id: Any = None) -> dict[str, Any]:
    outcome = str(data.get("outcome") or "").strip().lower()
    if outcome not in OUTCOME_TYPES:
        raise ValueError(f"invalid outcome: {outcome}")
    company_key = str(data.get("company_key") or "").strip()[:180] or None
    vat = str(data.get("counterparty_vat") or data.get("vat") or "").strip()
    if vat and len(vat) != 9:
        vat = None
    name = str(data.get("company_name") or data.get("name") or "").strip()[:180]
    if not company_key and not vat and not name:
        raise ValueError("company_key, VAT or company_name required")
    observed = str(data.get("observed_at") or date.today().isoformat())[:10]
    try:
        date.fromisoformat(observed)
    except ValueError:
        raise ValueError("observed_at must be YYYY-MM-DD") from None
    doc = {
        "org_id": org_id,
        "company_key": company_key,
        "counterparty_vat": vat or None,
        "company_name": name or None,
        "outcome": outcome,
        "observed_at": observed,
        "source": str(data.get("source") or "manual").strip()[:80],
        "notes": str(data.get("notes") or "").strip()[:1000] or None,
        "created_by": user_id,
        "created_at": _now(),
    }
    existing = await db[COLLECTION].find_one({
        "org_id": org_id,
        "company_key": company_key,
        "counterparty_vat": doc["counterparty_vat"],
        "observed_at": observed,
        "outcome": outcome,
    })
    if existing:
        return _public(existing)
    result = await db[COLLECTION].insert_one(doc)
    doc["_id"] = result.inserted_id
    return _public(doc)


async def list_outcomes(db: Any, org_id: ObjectId,
                        *, limit: int = 200) -> list[dict[str, Any]]:
    rows = await db[COLLECTION].find(
        {"org_id": org_id}).sort(
        [("observed_at", -1), ("created_at", -1)]).limit(
        max(1, min(int(limit), 500))).to_list(500)
    return [_public(r) for r in rows]


async def readiness(db: Any, org_id: ObjectId) -> dict[str, Any]:
    manual = await db[COLLECTION].count_documents({"org_id": org_id})
    resolved = await db["invest_risk_predictions"].count_documents(
        {"outcome": {"$in": [0, 1]}})
    return {
        "manual_outcomes": manual,
        "resolved_predictions": resolved,
        "needed_for_calibration": 50,
        "manual_ready": manual >= 50,
        "resolved_ready": resolved >= 50,
        "calibration_ready": (manual >= 50 or resolved >= 50),
        "note": ("Τα manual outcomes είναι org-scoped labels· τα resolved "
                 "predictions είναι global Brier outcomes. Δεν γίνεται "
                 "calibration πριν συμπληρωθεί επαρκές n."),
    }


__all__ = ["COLLECTION", "OUTCOME_TYPES", "add_outcome", "list_outcomes",
           "readiness"]
