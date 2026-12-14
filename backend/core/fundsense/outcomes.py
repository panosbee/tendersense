"""FundSense — Outcome tracking (ο βρόχος μάθησης του moat).

Καταγράφει τι έγινε **πραγματικά**: αποθήκευση, αίτηση, χρηματοδότηση,
απόρριψη — και thumbs up/down στις απαντήσεις του Βοηθού Αποδείξεων.

Χωρίς αυτό δεν υπάρχει μέτρηση αξίας, ούτε feedback loop για τα matches
και τις προβλέψεις. Οι καταγραφές είναι **ανά χρήστη** και δεν διασταυρώνονται
μεταξύ λογαριασμών (ίδια αρχή απομόνωσης με το υπόλοιπο FundSense).
"""
from __future__ import annotations

import hashlib
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field

OUTCOMES = "fs_outcomes"

STATE_ACTIONS = ("saved", "applied", "won", "lost")
FEEDBACK_ACTIONS = ("thumbs_up", "thumbs_down")
# Σειρά προτεραιότητας για την τελική κατάσταση ενός source_id.
_STATE_PRIORITY = ("won", "lost", "applied", "saved")


class OutcomeIn(BaseModel):
    action: Literal["saved", "applied", "won", "lost",
                    "thumbs_up", "thumbs_down"]
    source_id: str | None = Field(default=None, max_length=120)
    question: str | None = Field(default=None, max_length=500)
    amount_eur: float | None = Field(default=None, ge=0)


def evaluate_forecast(forecast: dict[str, Any],
                      amount: float) -> str:
    """Καθαρή αξιολόγηση: in_range / above / below (testable)."""
    try:
        p25 = float(forecast.get("p25"))
        p75 = float(forecast.get("p75"))
        value = float(amount)
    except (TypeError, ValueError):
        return "unknown"
    if value < p25:
        return "below"
    if value > p75:
        return "above"
    return "in_range"


def hash_question(question: str) -> str:
    """Σταθερό, accent/case-insensitive hash ερώτησης (για feedback stats)."""
    text = unicodedata.normalize("NFD", str(question or ""))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = " ".join(text.casefold().split())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def state_from_actions(actions: Iterable[str]) -> str | None:
    """Τελική κατάσταση από σύνολο actions — deterministic προτεραιότητα."""
    present = {str(a) for a in actions}
    for candidate in _STATE_PRIORITY:
        if candidate in present:
            return candidate
    return None


def validate_payload(payload: OutcomeIn) -> str | None:
    """Επιστρέφει μήνυμα σφάλματος ή None — καθαρή, testable."""
    if payload.action in STATE_ACTIONS and not payload.source_id:
        return "source_id required for state actions"
    if payload.action in FEEDBACK_ACTIONS and not (
            (payload.question or "").strip()):
        return "question required for feedback actions"
    return None


async def record(db: Any, user_id: Any, payload: OutcomeIn) -> dict[str, Any]:
    error = validate_payload(payload)
    if error:
        raise ValueError(error)
    now = datetime.now(timezone.utc)
    if payload.action in FEEDBACK_ACTIONS:
        await db[OUTCOMES].insert_one({
            "kind": "feedback",
            "user_id": user_id,
            "action": payload.action,
            "question_hash": hash_question(payload.question or ""),
            "question_preview": (payload.question or "")[:120],
            "created_at": now,
        })
        return {"ok": True, "kind": "feedback", "action": payload.action}

    source_id = str(payload.source_id)
    set_doc: dict[str, Any] = {"state": payload.action, "updated_at": now}
    if payload.action == "won" and payload.amount_eur is not None:
        set_doc["awarded_eur"] = float(payload.amount_eur)
    await db[OUTCOMES].update_one(
        {"kind": "state", "user_id": user_id, "source_id": source_id},
        {"$set": set_doc,
         "$setOnInsert": {"created_at": now}},
        upsert=True)
    evaluation = None
    if payload.action == "won" and payload.amount_eur is not None:
        forecast = await db["fs_forecasts"].find_one(
            {"source_id": source_id})
        if forecast:
            evaluation = {
                "source_id": source_id,
                "amount_eur": float(payload.amount_eur),
                "p25": forecast.get("p25"), "p75": forecast.get("p75"),
                "median": forecast.get("median"), "n": forecast.get("n"),
                "verdict": evaluate_forecast(forecast, payload.amount_eur),
                "created_at": now,
                "user_id": user_id,
            }
            await db["fs_forecast_outcomes"].insert_one(dict(evaluation))
    return {"ok": True, "kind": "state", "action": payload.action,
            "source_id": source_id,
            **({"evaluation": evaluation["verdict"]} if evaluation else {})}


async def states_for(
    db: Any, user_id: Any, *, source_id: str | None = None,
    limit: int = 500,
) -> dict[str, str]:
    query: dict[str, Any] = {"kind": "state", "user_id": user_id}
    if source_id:
        query["source_id"] = str(source_id)
    out: dict[str, str] = {}
    async for doc in db[OUTCOMES].find(query).limit(limit):
        out[str(doc.get("source_id"))] = str(doc.get("state"))
    return out


async def summary(db: Any, *, days: int = 30) -> dict[str, Any]:
    """Σύνοψη για admin: states + feedback + ποσοστό επιτυχίας."""
    since = datetime.now(timezone.utc) - timedelta(days=days)

    def _name(key: str) -> str:
        return key if isinstance(key, str) else str(key)

    state_rows = [r async for r in db[OUTCOMES].aggregate([
        {"$match": {"kind": "state", "updated_at": {"$gte": since}}},
        {"$group": {"_id": "$state", "n": {"$sum": 1}}},
    ])]
    feedback_rows = [r async for r in db[OUTCOMES].aggregate([
        {"$match": {"kind": "feedback", "created_at": {"$gte": since}}},
        {"$group": {"_id": "$action", "n": {"$sum": 1}}},
    ])]
    states = {_name(r["_id"]): int(r["n"]) for r in state_rows}
    feedback = {_name(r["_id"]): int(r["n"]) for r in feedback_rows}
    applied = states.get("applied", 0)
    won = states.get("won", 0)
    lost = states.get("lost", 0)
    decided = won + lost
    accuracy_rows = [r async for r in db["fs_forecast_outcomes"].aggregate([
        {"$match": {"created_at": {"$gte": since}}},
        {"$group": {"_id": "$verdict", "n": {"$sum": 1}}},
    ])]
    accuracy = {_name(r["_id"]): int(r["n"]) for r in accuracy_rows}
    accuracy_total = sum(accuracy.values())
    return {
        "since": since.isoformat(),
        "days": days,
        "states": states,
        "feedback": feedback,
        "won_rate": round(won / decided, 3) if decided else None,
        "decided": decided,
        "forecast_accuracy": {
            "evaluated": accuracy_total,
            "verdicts": accuracy,
            "in_range_rate": (round(accuracy.get("in_range", 0) / accuracy_total, 3)
                              if accuracy_total else None),
            "note": ("Ακρίβεια forecast μόνο σε όσα won έχουν ποσό — "
                     "αλλιώς None."),
        },
        "note": ("Ποσοστό επιτυχίας μόνο όταν υπάρχουν αποφάσεις (won/lost) — "
                 "αλλιώς None (καμία ψευδής βεβαιότητα)."),
        "applied_open": applied,
    }
