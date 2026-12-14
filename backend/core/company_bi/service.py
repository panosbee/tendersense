"""Company BI — pure aggregations πάνω στα matches του ΙΔΙΟΥ του χρήστη.

Καμία DB εδώ: καθαρές συναρτήσεις για testability. Το API φέρνει τα docs.

Ορισμοί ( documented γιατί οι αριθμοί πρέπει να είναι ειλικρινείς):
- engaged: όποιος ασχολήθηκε (interested/drafted/submitted/won/lost)
- submitted: έφτασε σε υποβολή (submitted/won/lost)
- win rate: won / (won + lost) — ΜΟΝΟ αποφασισμένα
- submit rate: submitted / engaged
- basis: πλήθος αποφασισμένων που στηρίζουν τα ποσοστά· κάτω από MIN_BASIS
  χρησιμοποιούνται priors και το λέμε καθαρά στο UI.
"""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import median
from typing import Any

POSITIVE = {"interested", "drafted", "submitted", "won"}
NEGATIVE = {"dismissed", "lost"}
SUBMITTED = {"submitted", "won", "lost"}
ENGAGED = POSITIVE | {"lost"}
OPEN_ENGAGED = {"interested", "drafted"}

DEFAULT_SUBMIT_PRIOR = 0.5
DEFAULT_WIN_PRIOR = 0.3
MIN_BASIS = 10


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def funnel(matches: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(matches)
    engaged = sum(1 for m in matches if m.get("user_status") in ENGAGED)
    submitted = sum(1 for m in matches if m.get("user_status") in SUBMITTED)
    won = sum(1 for m in matches if m.get("user_status") == "won")
    lost = sum(1 for m in matches if m.get("user_status") == "lost")
    decided = won + lost
    return {
        "total": total,
        "engaged": engaged,
        "submitted": submitted,
        "won": won,
        "lost": lost,
        "decided": decided,
        "interest_rate": _rate(engaged, total),
        "submit_rate": _rate(submitted, engaged),
        "win_rate": _rate(won, decided),
    }


def matcher_fit(matches: list[dict[str, Any]]) -> dict[str, Any]:
    """Πόσο καλά πετυχαίνει το AI τις προτιμήσεις ΤΟΥ χρήστη."""
    pos_scores = [float(m["score"]) for m in matches
                  if m.get("user_status") in POSITIVE and m.get("score") is not None]
    neg_scores = [float(m["score"]) for m in matches
                  if m.get("user_status") in NEGATIVE and m.get("score") is not None]
    agree = disagree = 0
    for m in matches:
        decision = m.get("ai_gate_decision")
        if decision not in ("compatible", "possible_equivalent", "incompatible"):
            continue
        if m.get("user_status") not in POSITIVE and m.get("user_status") not in NEGATIVE:
            continue
        ai_pos = decision in ("compatible", "possible_equivalent")
        user_pos = m.get("user_status") in POSITIVE
        if ai_pos == user_pos:
            agree += 1
        else:
            disagree += 1
    basis = agree + disagree
    return {
        "avg_score_engaged": round(sum(pos_scores) / len(pos_scores), 3) if pos_scores else None,
        "avg_score_dismissed": round(sum(neg_scores) / len(neg_scores), 3) if neg_scores else None,
        "gate_agreement": _rate(agree, basis),
        "basis": basis,
    }


def median_response_days(matches: list[dict[str, Any]]) -> float | None:
    deltas: list[float] = []
    for m in matches:
        created, feedback = m.get("created_at"), m.get("user_feedback_at")
        if not isinstance(created, datetime) or not isinstance(feedback, datetime):
            continue
        deltas.append((feedback - created).total_seconds() / 86400)
    if not deltas:
        return None
    return round(median(deltas), 1)


def monthly_trend(matches: list[dict[str, Any]], months: int = 6,
                  now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    keys: list[str] = []
    year, month = now.year, now.month
    for _ in range(months):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    keys.reverse()
    buckets = {k: {"month": k, "total": 0, "engaged": 0, "submitted": 0, "won": 0}
               for k in keys}
    for m in matches:
        created = m.get("created_at")
        if not isinstance(created, datetime):
            continue
        key = f"{created.year:04d}-{created.month:02d}"
        if key not in buckets:
            continue
        buckets[key]["total"] += 1
        if m.get("user_status") in ENGAGED:
            buckets[key]["engaged"] += 1
        if m.get("user_status") in SUBMITTED:
            buckets[key]["submitted"] += 1
        if m.get("user_status") == "won":
            buckets[key]["won"] += 1
    return [buckets[k] for k in keys]


def pipeline(
    matches: list[dict[str, Any]],
    value_by_tender: dict[str, float],
) -> dict[str, Any]:
    """Forward view: αξία ανοιχτών (interested/drafted) × πιθανότητες.

    Οι πιθανότητες μαθαίνονται από το ΙΣΤΟΡΙΚΟ ΤΟΥ ΧΡΗΣΤΗ· με μικρό
    δείγμα (<{MIN_BASIS} αποφάσεις) χρησιμοποιούνται priors και το
    δηλώνουμε με ``basis="prior"``.
    """
    f = funnel(matches)
    if f["engaged"] >= MIN_BASIS and f["submit_rate"] is not None:
        submit_p = f["submit_rate"]
        basis = "history"
    else:
        submit_p = DEFAULT_SUBMIT_PRIOR
        basis = "prior"
    win_p = f["win_rate"] if f["decided"] >= MIN_BASIS and f["win_rate"] is not None \
        else DEFAULT_WIN_PRIOR

    items: list[dict[str, Any]] = []
    expected_total = 0.0
    for m in matches:
        if m.get("user_status") not in OPEN_ENGAGED:
            continue
        tid = str(m.get("tender_id") or "")
        value = value_by_tender.get(tid)
        exp = round(float(value) * submit_p * win_p) if value else None
        if exp:
            expected_total += exp
        items.append({
            "tender_id": tid,
            "title": m.get("tender_title"),
            "authority": m.get("tender_authority_name"),
            "deadline": m.get("tender_deadline").isoformat()
            if isinstance(m.get("tender_deadline"), datetime) else None,
            "status": m.get("user_status"),
            "value_eur": float(value) if value else None,
            "expected_eur": exp,
            "score": m.get("score"),
        })
    items.sort(key=lambda i: (i["deadline"] or "9999", -(i["expected_eur"] or 0)))
    return {
        "open_count": len(items),
        "expected_value_eur": round(expected_total),
        "submit_probability": submit_p,
        "win_probability": win_p,
        "basis": basis,
        "items": items[:50],
    }
