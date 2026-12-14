"""Opportunity Command Center API.

Ranks the user's persisted matches using real cached intelligence reports:
Bid/No-Bid, Compliance Matrix, Pricing, Draft Package and Tender Analyzer.
This endpoint does not fabricate missing intelligence and does not auto-run
expensive agents; it exposes missing reports as actionable state.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, Query

from backend.core.opportunities.service import (
    cancel_opportunity_refresh,
    public_refresh_job,
    queue_opportunity_refresh,
)
from backend.db.mongo import get_db
from backend.db.repositories import match_repo
from backend.deps import require_active_license as get_current_user
from backend.deps import require_supplier
from backend.models.user import User

router = APIRouter(prefix="/api/opportunities", tags=["opportunities"])

OpportunityBucket = Literal[
    "all", "ready", "action_needed", "blocked", "deadline_risk", "high_value", "missing_decision"
]


def _serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _serialize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    return value


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, round(value, 3)))


def _days_until(deadline: datetime | None) -> float | None:
    if deadline is None:
        return None
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return round((deadline - datetime.now(timezone.utc)).total_seconds() / 86400, 2)


def _urgency(days: float | None) -> tuple[str, float]:
    if days is None:
        return "unknown", 0.35
    if days < 0:
        return "expired", 0.0
    if days < 3:
        return "critical", 1.0
    if days < 7:
        return "soon", 0.85
    if days < 14:
        return "normal", 0.55
    return "later", 0.25


def _budget_score(value: float | None) -> float:
    if not isinstance(value, (int, float)) or value <= 0:
        return 0.3
    return _clamp(min(value / 50_000, 1.0))


def _report_key(report: dict[str, Any]) -> tuple[str, str]:
    return str(report.get("tender_id")), str(report.get("kind"))


def _sort_ts(value: Any) -> float:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()
    return 0.0


def _pick_reports(reports: list[dict[str, Any]], user_id: ObjectId) -> dict[tuple[str, str], dict[str, Any]]:
    picked: dict[tuple[str, str], dict[str, Any]] = {}
    for report in sorted(reports, key=lambda item: _sort_ts(item.get("updated_at")), reverse=True):
        key = _report_key(report)
        existing = picked.get(key)
        if existing is None:
            picked[key] = report
            continue
        existing_user = existing.get("user_id")
        report_user = report.get("user_id")
        if existing_user is None and report_user == user_id:
            picked[key] = report
    return picked


def _source_id(report: dict[str, Any] | None) -> str | None:
    if not report or not report.get("_id"):
        return None
    return str(report["_id"])


def _first_action(*groups: list[str] | tuple[str, ...]) -> str | None:
    for group in groups:
        for item in group:
            if item:
                return item
    return None


def opportunity_verdict(
    *,
    decision: str | None,
    decision_estimate: float | None,
    missing_decision: bool,
    blockers_count: int,
    compliance_status: str | None,
    urgency_bucket: str,
    days: float | None,
    ai_confidence: float | None = None,
) -> dict[str, Any]:
    """ΜΙΑ απόφαση με μία πρόταση — όχι θέατρο σκορ.

    go:     Καθαρή θετική απόφαση Bid χωρίς εμπόδια.
    no_go:  Προθεσμία πέρασε ή ρητό no_bid.
    review: Ό,τι άλλο — με τον ΠΡΑΓΜΑΤΙΚΟ λόγο (blockers, διαφωνία σημάτων,
            ή εκκρεμής απόφαση Bid/No-Bid). Ποτέ «δες 3 νούμερα».
    """
    if urgency_bucket == "expired" or (days is not None and days < 0):
        return {"code": "no_go", "label": "ΜΗΝ ΚΑΤΕΒΕΙΣ",
                "sentence": "Η προθεσμία έχει περάσει."}
    if decision == "no_bid":
        return {"code": "no_go", "label": "ΜΗΝ ΚΑΤΕΒΕΙΣ",
                "sentence": "Η ανάλυση Bid/No-Bid λέει όχι — δες τους λόγους "
                            "πριν το αγνοήσεις."}
    if blockers_count > 0 or compliance_status == "blocked":
        n = blockers_count or "σοβαρά"
        return {"code": "review", "label": "ΕΛΕΞΕ ΤΟ",
                "sentence": f"Υπάρχουν {n} εμπόδια — δες τι λείπει πριν "
                            "δεσμευτείς."}
    ai_pct = (float(ai_confidence) * 100
              if isinstance(ai_confidence, (int, float)) else None)
    if (ai_pct is not None and ai_pct >= 80 and decision_estimate is not None
            and float(decision_estimate) < 0.55):
        est = float(decision_estimate) * 100
        tail = (" Τρέξε Bid/No-Bid για να κλειδώσει η απόφαση."
                if missing_decision else "")
        return {"code": "review", "label": "ΕΛΕΞΕ ΤΟ",
                "sentence": f"Τα σήματα διαφωνούν (AI {ai_pct:.0f} · "
                            f"εκτίμηση απόφασης {est:.0f}) — θέλει ανθρώπινη "
                            f"ματιά.{tail}"}
    if not missing_decision:
        if decision in ("bid", "bid_with_conditions"):
            extra = (" Λήγει σύντομα — κλείδωσε πόρους."
                     if urgency_bucket in ("critical", "soon") else "")
            return {"code": "go", "label": "ΚΑΤΕΒΑ",
                    "sentence": "Η ανάλυση υποστηρίζει συμμετοχή." + extra}
        return {"code": "review", "label": "ΕΛΕΞΕ ΤΟ",
                "sentence": "Απόφαση υπό προϋποθέσεις — δες τι εκκρεμεί."}
    band = ("θετική" if (decision_estimate or 0) >= 0.6
            else ("οριακή" if (decision_estimate or 0) >= 0.45 else "αδύναμη"))
    return {"code": "review", "label": "ΕΛΕΞΕ ΤΟ",
            "sentence": f"Πρώτα κλείδωσε την απόφαση: τρέξε Bid/No-Bid "
                        f"(προκαταρκτική εκτίμηση: {band})."}


def _status_bucket(
    *,
    decision: str | None,
    compliance_status: str | None,
    blockers_count: int,
    missing_decision: bool,
    urgency_bucket: str,
    budget: float | None,
) -> str:
    if missing_decision:
        return "missing_decision"
    if decision == "no_bid" or blockers_count > 0 and compliance_status == "blocked":
        return "blocked"
    if urgency_bucket in {"critical", "soon"} and decision in {"bid", "bid_with_conditions", "defer"}:
        return "deadline_risk"
    if isinstance(budget, (int, float)) and budget >= 20_000 and decision != "no_bid":
        return "high_value"
    if decision == "bid" and compliance_status == "ready":
        return "ready"
    return "action_needed"


def _next_action(
    *,
    bucket: str,
    bid_payload: dict[str, Any],
    compliance_payload: dict[str, Any],
    match: dict[str, Any],
) -> str:
    if bucket == "missing_decision":
        return "Τρέξε Bid/No-Bid για να κλειδώσει η επιχειρησιακή απόφαση."
    blockers = bid_payload.get("blockers") or []
    if blockers:
        mitigation = blockers[0].get("mitigation")
        if mitigation:
            return mitigation
        return blockers[0].get("description") or "Έλεγξε τον πρώτο blocker όρο πριν προχωρήσεις."
    # ΠΙΟ ΣΥΓΚΕΚΡΙΜΕΝΗ εκκρεμότητα: unmet απαίτηση με action (π.χ.
    # «Ανέβασε το Χ στο Knowledge Base → /knowledge»). Προηγείται των
    # generic recommended_actions — ο χρήστης βλέπει ΤΙ λείπει.
    specific = _specific_compliance_action(compliance_payload)
    if specific:
        return specific
    action = _first_action(
        bid_payload.get("recommended_actions") or [],
        compliance_payload.get("recommended_actions") or [],
        match.get("ai_gate_missing_requirements") or [],
    )
    if action:
        return action
    if bucket == "ready":
        return "Κλείδωσε εμπορική τιμή και ετοίμασε τελικό φάκελο υποβολής."
    if bucket == "deadline_risk":
        return "Έλεγξε άμεσα προθεσμία, διαθεσιμότητα προϊόντος και υποχρεωτικά δικαιολογητικά."
    return "Άνοιξε το tender detail και ολοκλήρωσε τα missing source reports."


def _specific_compliance_action(compliance_payload: dict[str, Any]) -> str | None:
    """Η πιο συγκεκριμένη εκκρεμότητα από τα rows του Compliance Matrix.

    Προτεραιότητα: αποδεδειγμένα missing → document-type εκκρεμότητες
    (πιστοποιητικά/δηλώσεις/εγγυητικές/ασφαλιστήρια…) → ό,τι δείχνει στο
    /knowledge → οποιοδήποτε needs_review action.
    """
    rows = compliance_payload.get("rows") or []
    seen_actions: set[str] = set()

    def _pick(pred) -> str | None:
        for row in rows:
            act = str(row.get("action") or "").strip()
            if not act or act in seen_actions:
                continue
            if pred(row):
                seen_actions.add(act)
                return act[:320]
        return None

    for pred in (
        lambda r: (str(r.get("status") or "").lower() == "missing" and r.get("action")),
        lambda r: (str(r.get("requirement_type") or "") == "document" and r.get("action")),
        lambda r: ("/knowledge" in str(r.get("action") or "")),
        lambda r: (str(r.get("status") or "").lower() == "needs_review" and r.get("action")),
    ):
        found = _pick(pred)
        if found:
            return found
    return None


def _next_lever(
    *,
    compliance_status: str | None,
    compliance_score: float,
    decision: str | None,
    blockers_count: int,
    bid_payload: dict[str, Any],
    urgency_bucket: str,
    days: float | None,
    compliance_payload: dict[str, Any] | None = None,
    product_kind: str | None = None,
) -> str | None:
    """Τι θα ανεβάσει περισσότερο το opportunity score — ντετερμινιστικό."""
    if compliance_score <= 0.0 or compliance_status in {None, "needs_review"}:
        # Πρώτα η ΣΥΓΚΕΚΡΙΜΕΝΗ εκκρεμότητα (π.χ. «Ανέβασε το ΕΕΕΣ/εγγυητική
        # στο /knowledge») — μόνο αν δεν υπάρχει, generic service-aware κείμενο.
        specific = _specific_compliance_action(compliance_payload or {})
        if specific:
            return specific
        if product_kind == "service":
            return ("Συμπλήρωσε το προφίλ ικανοτήτων (/capabilities) με έργα "
                    "αναφοράς/μεθοδολογία — οι υπηρεσίες δεν απαιτούν datasheets· "
                    "η συμμόρφωση (62% του score) ξεκλειδώνει από εκεί.")
        return ("Ανέβασε product datasheets/πιστοποιητικά στο Knowledge Base — "
                "η συμμόρφωση είναι 0% (το μεγαλύτερο κενό) και η απόφαση (62% του score) "
                "μένει σε Αναβολή μέχρι τότε.")
    if decision == "no_bid" and blockers_count > 0:
        mitigation = (bid_payload.get("blockers") or [{}])[0].get("mitigation")
        if mitigation:
            return f"Λύσε τον blocker όρο («{mitigation}») — μόνο αυτό αφήνει την απόφαση σε No-bid."
        return "Λύσε τον blocker όρο της διακήρυξης — μόνο αυτό αφήνει την απόφαση σε No-bid."
    if not bid_payload.get("recommended_actions"):
        if urgency_bucket in {"critical", "soon"} and days is not None and days < 3:
            return (f"Προθεσμία σε {days:.1f} ημέρες — ο χρόνος (10% του score) είναι ήδη μέγιστος· "
                    "η μόνη αύξηση έρχεται από ολοκληρωμένα reports.")
        return "Ολοκλήρωσε τα source reports (pricing/package) — η απόφαση θα ανέβει και μαζί το score."
    return None


def _build_opportunity(
    match: dict[str, Any],
    reports: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    tender_id = str(match["tender_id"])
    bid = reports.get((tender_id, "bid_no_bid"))
    compliance = reports.get((tender_id, "compliance_matrix"))
    pricing = reports.get((tender_id, "price_intelligence"))
    analyzer = reports.get((tender_id, "tender_analyzer"))
    package = reports.get((tender_id, "draft_package"))
    competitors = reports.get((tender_id, "competitor_intelligence"))

    bid_payload = bid.get("payload") if bid else {}
    compliance_payload = compliance.get("payload") if compliance else {}
    pricing_payload = pricing.get("payload") if pricing else {}
    analyzer_payload = analyzer.get("payload") if analyzer else {}
    package_payload = package.get("payload") if package else {}

    match_score = float(match.get("score") or 0.0)
    decision = bid_payload.get("decision")
    raw_decision_score = bid_payload.get("decision_score")
    missing_decision = bid is None or bid.get("status") != "completed" or not decision
    if isinstance(raw_decision_score, (int, float)):
        decision_score: float | None = _clamp(float(raw_decision_score))
        decision_estimate_score = decision_score
    else:
        decision_score = None
        decision_estimate_score = _clamp(
            0.45 * match_score
            + 0.35 * float(compliance_payload.get("coverage_score") or 0.0)
            + 0.2 * float(analyzer_payload.get("participation_score") or 0.0)
        )
    compliance_status = compliance_payload.get("overall_status")
    compliance_score = float(compliance_payload.get("coverage_score") or 0.0)
    blockers_count = len(bid_payload.get("blockers") or analyzer_payload.get("killer_clauses") or [])
    days = _days_until(match.get("tender_deadline"))
    urgency_bucket, urgency_score = _urgency(days)
    budget = match.get("tender_estimated_value_eur")
    bucket = _status_bucket(
        decision=decision,
        compliance_status=compliance_status,
        blockers_count=blockers_count,
        missing_decision=missing_decision,
        urgency_bucket=urgency_bucket,
        budget=budget,
    )
    penalty = 0.0
    if decision == "no_bid":
        penalty += 0.25
    if compliance_status == "blocked":
        penalty += 0.12
    if urgency_bucket == "expired":
        penalty += 0.35
    opportunity_score = _clamp(
        decision_estimate_score * 0.62
        + match_score * 0.12
        + _budget_score(budget) * 0.12
        + urgency_score * 0.1
        + compliance_score * 0.04
        - penalty
    )
    budget_score = _budget_score(budget)
    breakdown = {
        "match": {
            "value": _clamp(match_score),
            "weight": 0.12,
            "contribution": round(_clamp(match_score) * 0.12, 3),
        },
        "decision": {
            "value": _clamp(decision_estimate_score),
            "weight": 0.62,
            "contribution": round(_clamp(decision_estimate_score) * 0.62, 3),
        },
        "budget": {
            "value": budget_score,
            "weight": 0.12,
            "contribution": round(budget_score * 0.12, 3),
        },
        "urgency": {
            "value": urgency_score,
            "weight": 0.1,
            "contribution": round(urgency_score * 0.1, 3),
        },
        "compliance": {
            "value": _clamp(compliance_score),
            "weight": 0.04,
            "contribution": round(_clamp(compliance_score) * 0.04, 3),
        },
        "penalty": penalty,
    }
    next_lever = _next_lever(
        compliance_status=compliance_status,
        compliance_score=compliance_score,
        decision=decision,
        blockers_count=blockers_count,
        bid_payload=bid_payload,
        urgency_bucket=urgency_bucket,
        days=days,
        compliance_payload=compliance_payload,
        product_kind=match.get("product_kind") or "product",
    )
    missing_reports = [
        kind for kind, report in {
            "bid_no_bid": bid,
            "compliance_matrix": compliance,
            "tender_analyzer": analyzer,
            "price_intelligence": pricing,
            "draft_package": package,
        }.items()
        if not report or report.get("status") != "completed"
    ]

    source_report_ids = {
        key: value for key, value in {
            "bid_no_bid": _source_id(bid),
            "compliance_matrix": _source_id(compliance),
            "tender_analyzer": _source_id(analyzer),
            "price_intelligence": _source_id(pricing),
            "draft_package": _source_id(package),
            "competitor_intelligence": _source_id(competitors),
        }.items()
        if value
    }
    return {
        "match_id": str(match["_id"]),
        "tender_id": tender_id,
        "product_id": str(match.get("product_id")),
        "user_status": match.get("user_status"),
        "tender_title": match.get("tender_title"),
        "tender_authority_name": match.get("tender_authority_name"),
        "tender_cpv_codes": match.get("tender_cpv_codes") or [],
        "tender_deadline": _serialize_value(match.get("tender_deadline")),
        "tender_estimated_value_eur": budget,
        "tender_url": match.get("tender_url"),
        "product_name": match.get("product_name"),
        "product_sku": match.get("product_sku"),
        "product_kind": match.get("product_kind") or "product",
        "match_score": _clamp(match_score),
        "opportunity_score": opportunity_score,
        "score_breakdown": breakdown,
        "next_lever": next_lever,
        "bucket": bucket,
        "verdict": opportunity_verdict(
            decision=decision,
            decision_estimate=decision_estimate_score,
            missing_decision=missing_decision,
            blockers_count=blockers_count,
            compliance_status=compliance_status,
            urgency_bucket=urgency_bucket,
            days=days,
            ai_confidence=match.get("ai_gate_confidence"),
        ),
        "urgency_bucket": urgency_bucket,
        "days_until_deadline": days,
        "next_action": _next_action(
            bucket=bucket,
            bid_payload=bid_payload,
            compliance_payload=compliance_payload,
            match=match,
        ),
        "bid_report_status": bid.get("status") if bid else "missing",
        "has_bid_decision": not missing_decision,
        "bid_decision": decision,
        "bid_decision_score": decision_score,
        "decision_estimate_score": decision_estimate_score if missing_decision else None,
        "bid_confidence": bid_payload.get("confidence"),
        "bid_summary": bid_payload.get("summary_gr"),
        "win_probability_hint": bid_payload.get("win_probability_hint"),
        "compliance_status": compliance_status,
        "compliance_score": _clamp(compliance_score),
        "requirements_missing": compliance_payload.get("requirements_missing"),
        "requirements_needing_review": compliance_payload.get("requirements_needing_review"),
        "package_status": package_payload.get("package_status"),
        "suggested_total_bid_eur": pricing_payload.get("suggested_total_bid_eur"),
        "suggested_discount_pct": pricing_payload.get("suggested_discount_pct"),
        "blockers_count": blockers_count,
        "missing_reports": missing_reports,
        "source_report_ids": source_report_ids,
        "gate_reason": match.get("ai_gate_reason") or "",
        "gate_matched_concepts": match.get("ai_gate_matched_concepts") or [],
        "match_concepts": (match.get("score_breakdown") or {}).get("matched_concepts") or [],
        "gate_risk_level": match.get("ai_gate_risk_level"),
        "tender_source": match.get("tender_source"),
        "tender_region": match.get("tender_region"),
        "updated_at": _serialize_value(max(
            [value for value in [
                match.get("updated_at") or match.get("matched_at"),
                *[report.get("updated_at") for report in (bid, compliance, pricing, analyzer, package, competitors) if report],
            ] if isinstance(value, datetime)],
            key=_sort_ts,
            default=None,
        )),
    }


def _stats(items: list[dict[str, Any]]) -> dict[str, int]:
    stats = {
        "total": len(items),
        "ready": 0,
        "action_needed": 0,
        "blocked": 0,
        "deadline_risk": 0,
        "high_value": 0,
        "missing_decision": 0,
    }
    for item in items:
        bucket = item.get("bucket")
        if bucket in stats:
            stats[bucket] += 1
    return stats


@router.post("/refresh")
async def refresh_opportunities(
    status: str | None = Query(default="new"),
    min_score: float = Query(default=0.45, ge=0.0, le=1.0),
    max_items: int = Query(default=50, ge=1, le=100),
    force: bool = Query(default=False),
    min_ai_confidence: float = Query(default=0.85, ge=0.0, le=1.0),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    return queue_opportunity_refresh(
        user.id,
        user_status=status,
        min_score=min_score,
        max_items=max_items,
        force=force,
        min_ai_confidence=min_ai_confidence,
        reason="manual",
    )


@router.get("/refresh/status")
async def refresh_status(user: User = Depends(require_supplier)) -> dict[str, Any]:
    return public_refresh_job(user.id)


@router.post("/refresh/cancel")
async def cancel_refresh(user: User = Depends(require_supplier)) -> dict[str, Any]:
    return cancel_opportunity_refresh(user.id)


def filter_expired(
    items: list[dict[str, Any]], *, include_expired: bool = False,
) -> list[dict[str, Any]]:
    """Default: ΜΟΝΟ ευκαιρίες με μελλοντική ημερομηνία.

    Οι ευκαιρίες είναι προς δράση — ένα ληγμένο (2017!) ή ένα χωρίς
    ημερομηνία δεν έχει θέση στην προεπιλεγμένη λίστα. Εμφανίζονται όλα
    με include_expired=True (ιστορική ανάλυση).
    """
    if include_expired:
        return items
    return [item for item in items
            if item.get("days_until_deadline") is not None
            and item["days_until_deadline"] >= 0]


def _canonical_tender_key(match: dict[str, Any]) -> tuple:
    """Canonical key για το listing: το ΙΔΙΟ έργο μπορεί να υπάρχει σε πολλά
    tender docs (π.χ. 2 ΕΣΗΔΗΣ IDs / Διαύγεια+ΕΣΗΔΗΣ για την ίδια προκήρυξη)
    χωρίς κοινό ΑΔΑ/ΑΔΑΜ — το dedup pipeline δεν τα ενώνει. Για το listing τα
    ενοποιούμε με normalized (τίτλο, ποσό, φορέα)."""
    import re as _re

    title = _re.sub(r"\s+", " ", str(match.get("tender_title") or "")).strip().lower()
    authority = _re.sub(
        r"\s+", " ", str(match.get("tender_authority_name") or "")).strip().lower()
    value = match.get("tender_estimated_value_eur")
    value_key = round(float(value), 2) if isinstance(value, (int, float)) else None
    if title and value_key is not None:
        return ("tv", title, value_key, authority)
    return ("id", str(match.get("tender_id")))


def _group_best_by_tender(
    matches: list[dict[str, Any]],
) -> dict[Any, list[dict[str, Any]]]:
    """Group matches by canonical tender: [0] = best (max match score),
    [1:] = also_matched.

    Δύο επίπεδα ενοποίησης: (α) ίδιο tender_id, (β) ίδιο canonical key —
    ώστε το ίδιο έργο από διαφορετικές πηγές/διαδικασίες να δίνει ΕΝΑ row.
    """
    grouped: dict[Any, list[dict[str, Any]]] = {}
    for match in matches:
        if match.get("tender_id") is None and not match.get("tender_title"):
            continue
        key = _canonical_tender_key(match)
        grouped.setdefault(key, []).append(match)
    for group in grouped.values():
        group.sort(key=lambda m: float(m.get("score") or 0.0), reverse=True)
    return grouped


def _effective_deadline(group: list[dict[str, Any]]) -> Any:
    """Effective deadline ομάδας: το ΠΙΟ ΜΑΚΡΙΝΟ deadline των εγγραφών της.

    Η ίδια διαδικασία μπορεί να έχει docs χωρίς ημερομηνία (τροποποιήσεις/
    παρατάσεις) — αν ένα από αυτά γίνει primary, το filter_expired έκρυβε
    ολόκληρη την ευκαιρία ακόμα κι αν άλλο doc έχει έγκυρη προθεσμία.
    """
    deadlines = [m.get("tender_deadline") for m in group
                 if isinstance(m.get("tender_deadline"), datetime)]
    return max(deadlines) if deadlines else None


@router.get("")
async def list_opportunities(
    bucket: OpportunityBucket = Query(default="all"),
    status: str | None = Query(default=None),
    min_score: float = Query(default=0.0, ge=0.0, le=1.0),
    limit: int = Query(default=100, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    authority: str | None = Query(default=None, max_length=120),
    region: str | None = Query(default=None, max_length=80),
    source: str | None = Query(default=None, max_length=40),
    cpv_prefix: str | None = Query(default=None, max_length=8),
    value_min: float | None = Query(default=None, ge=0),
    value_max: float | None = Query(default=None, ge=0),
    deadline_days: int | None = Query(default=None, ge=1, le=730),
    q: str | None = Query(default=None, max_length=120),
    product_kind: str | None = Query(default=None, pattern="^(product|service)$"),
    sort: str = Query(default="opportunity", pattern="^(opportunity|score|value|deadline)$"),
    include_expired: bool = Query(default=False),
    user: User = Depends(require_supplier),
) -> dict[str, Any]:
    from backend.core.ttl_cache import ttl_get, ttl_set

    _ck = (f"opps:{user.id}:{bucket}:{status}:{min_score}:{limit}:{skip}:"
           f"{authority}:{region}:{source}:{cpv_prefix}:{value_min}:"
           f"{value_max}:{deadline_days}:{q}:{product_kind}:{sort}:"
           f"{include_expired}")
    _hit = ttl_get(_ck)
    if _hit is not None:
        return _hit
    floor = None
    if value_min is None and getattr(user, "min_contract_value_eur", None):
        floor = float(user.min_contract_value_eur)
    matches, _ = await match_repo.list_for_user(
        user.id,
        user_status=status,
        min_score=min_score,
        tender_id=None,
        limit=500,
        skip=0,
        authority=authority,
        region=region,
        source=source,
        cpv_prefix=cpv_prefix,
        value_min=value_min,
        value_max=value_max,
        floor_value_min=floor,
        deadline_days=deadline_days,
        q=q,
        product_kind=product_kind,
        future_only=not include_expired,
    )
    tender_ids = list({match["tender_id"] for match in matches})
    report_docs: list[dict[str, Any]] = []
    if tender_ids:
        cursor = (
            get_db().agent_reports.find({
                "tender_id": {"$in": tender_ids},
                "$or": [{"user_id": user.id}, {"user_id": None}],
            })
            .sort("updated_at", -1)
        )
        report_docs = [doc async for doc in cursor]
    reports = _pick_reports(report_docs, user.id)
    grouped = _group_best_by_tender(matches)
    items: list[dict[str, Any]] = []
    for group in grouped.values():
        primary = dict(group[0])
        effective_dl = _effective_deadline(group)
        if effective_dl is not None:
            primary["tender_deadline"] = effective_dl
        item = _build_opportunity(primary, reports)
        also = [
            {
                "product_name": m.get("product_name"),
                "product_sku": m.get("product_sku"),
                "product_kind": m.get("product_kind") or "product",
                "match_score": round(float(m.get("score") or 0.0), 4),
                "ai_gate_decision": m.get("ai_gate_decision"),
            }
            for m in group[1:]
        ]
        if also:
            item["also_matched"] = also[:8]
            item["also_matched_count"] = len(also)
        items.append(item)
    items = filter_expired(items, include_expired=include_expired)
    if sort == "score":
        items.sort(key=lambda item: (item["match_score"], item["opportunity_score"]), reverse=True)
    elif sort == "value":
        items.sort(key=lambda item: (item.get("tender_estimated_value_eur") or 0, item["opportunity_score"]), reverse=True)
    elif sort == "deadline":
        items.sort(key=lambda item: (item.get("days_until_deadline") is None, item.get("days_until_deadline") or 10**9, -item["opportunity_score"]))
    else:
        items.sort(key=lambda item: (item["opportunity_score"], item["match_score"]), reverse=True)
    all_stats = _stats(items)
    if bucket != "all":
        items = [item for item in items if item.get("bucket") == bucket]
    total = len(items)
    sliced = items[skip: skip + limit]
    try:
        from backend.core.graph.match_evidence import build_match_graph_evidence

        evidence_cache = {}
        async def _evidence(item):
            authority = item.get("tender_authority_name")
            cpvs = tuple(item.get("tender_cpv_codes") or [])
            if not authority or not cpvs:
                return None
            key = (authority, cpvs)
            if key not in evidence_cache:
                evidence_cache[key] = await build_match_graph_evidence(
                    get_db(), {"tender_authority_name": authority,
                               "tender_cpv_codes": list(cpvs)})
            return evidence_cache[key]

        evidence_items = sliced[:25]
        evidence = await asyncio.gather(*[_evidence(i) for i in evidence_items])
        for item, ev in zip(evidence_items, evidence):
            item["graph_evidence"] = ev
        for item in sliced[25:]:
            item["graph_evidence"] = None
    except Exception:  # noqa: BLE001
        for item in sliced:
            item["graph_evidence"] = None
    response = {
        "total": total,
        "limit": limit,
        "skip": skip,
        "bucket": bucket,
        "floor_value_min_eur": floor,
        "stats": all_stats,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "items": [_serialize_value(item) for item in sliced],
    }
    ttl_set(_ck, response, 60)
    return response