"""Bid / No-Bid decision agent.

Builds an executive decision from stored production reports instead of
inventing claims: Tender Analyzer, Compliance Matrix, Pricing, Competitors,
Draft Package and persisted match signals.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo
from backend.models.agent_report import AgentReport, BidNoBidPayload, TokenUsage
from backend.models.tender import Tender


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, round(value, 3)))


def _report_id(report: dict[str, Any] | None) -> str | None:
    if not report or not report.get("_id"):
        return None
    return str(report["_id"])


def _status_label(decision: str) -> str:
    return {
        "bid": "Συμμετοχή",
        "bid_with_conditions": "Συμμετοχή υπό προϋποθέσεις",
        "defer": "Αναβολή απόφασης",
        "no_bid": "Μη συμμετοχή",
    }.get(decision, decision)


def _impact(score: float) -> str:
    if score >= 0.65:
        return "positive"
    if score <= 0.4:
        return "negative"
    return "neutral"


def _time_score(deadline: datetime | None) -> tuple[float, str]:
    if deadline is None:
        return 0.5, "Δεν έχει καταχωριστεί προθεσμία, άρα χρειάζεται manual επιβεβαίωση χρόνου."
    now = datetime.now(timezone.utc)
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    days = (deadline - now).total_seconds() / 86400
    if days < 0:
        return 0.0, "Η προθεσμία φαίνεται να έχει περάσει."
    if days < 3:
        return 0.2, "Υπάρχει πολύ μικρό χρονικό περιθώριο προετοιμασίας."
    if days < 7:
        return 0.4, "Η προθεσμία είναι στενή και αυξάνει τον λειτουργικό κίνδυνο."
    if days < 14:
        return 0.65, "Υπάρχει μέτριο χρονικό περιθώριο για φάκελο και δικαιολογητικά."
    return 0.85, "Υπάρχει επαρκές χρονικό περιθώριο προετοιμασίας."


def _pricing_score(pricing_payload: dict[str, Any], tender: Tender) -> tuple[float, str]:
    budget = pricing_payload.get("estimated_budget_eur") or tender.estimated_value_eur
    suggested = pricing_payload.get("suggested_total_bid_eur")
    if not isinstance(budget, (int, float)) or budget <= 0:
        return 0.45, "Δεν υπάρχει αξιόπιστος προϋπολογισμός για εμπορική βαθμολόγηση."
    if not isinstance(suggested, (int, float)) or suggested <= 0:
        return 0.5, "Δεν υπάρχει ακόμη προτεινόμενη συνολική προσφορά από pricing intelligence."
    ratio = suggested / budget
    discount = pricing_payload.get("suggested_discount_pct")
    if ratio <= 0.92:
        detail = f"Η προτεινόμενη προσφορά είναι κάτω από τον προϋπολογισμό ({ratio:.0%})."
        if isinstance(discount, (int, float)):
            detail += f" Έκπτωση περίπου {discount}%."
        return 0.8, detail
    if ratio <= 1.0:
        return 0.65, f"Η προτεινόμενη προσφορά χωρά στον προϋπολογισμό ({ratio:.0%})."
    return 0.2, f"Η προτεινόμενη προσφορά υπερβαίνει τον προϋπολογισμό ({ratio:.0%})."


def _competition_score(competitor_payload: dict[str, Any]) -> tuple[float, str]:
    concentration = competitor_payload.get("market_concentration")
    base = {
        "fragmented": 0.75,
        "competitive": 0.65,
        "oligopoly": 0.45,
        "monopoly": 0.2,
    }.get(concentration, 0.5)
    top = competitor_payload.get("top_competitors") or []
    high_threats = sum(1 for item in top if item.get("threat_level") == "high")
    score = _clamp(base - min(0.25, high_threats * 0.08))
    if concentration and concentration != "unknown":
        rationale = f"Η αγορά χαρακτηρίζεται ως {concentration}."
    else:
        rationale = "Δεν υπάρχουν αρκετά ονομαστικά στοιχεία αναδόχων για competitor intelligence· κρατείται ουδέτερη βαθμολογία."
    if high_threats:
        rationale += f" Υπάρχουν {high_threats} high-threat ανταγωνιστές."
    return score, rationale


async def _match_score(tender_id: ObjectId, user_id: ObjectId) -> tuple[float, str]:
    cursor = get_db().matches.find({"tender_id": tender_id, "user_id": user_id}).sort("score", -1).limit(5)
    matches = [doc async for doc in cursor]
    if not matches:
        return 0.0, "Δεν υπάρχουν persisted matches προϊόντων για αυτόν τον διαγωνισμό."
    best = float(matches[0].get("score") or 0.0)
    compatible = sum(1 for item in matches if item.get("ai_gate_decision") in {"compatible", "possible_equivalent"})
    return _clamp(best), f"Καλύτερο match {best:.0%} με {compatible} AI-compatible προϊόν/τα στα top matches."


def _add_unique(values: list[str], value: str | None) -> None:
    if not value:
        return
    key = " ".join(value.split()).casefold()
    if key and all(" ".join(item.split()).casefold() != key for item in values):
        values.append(value)


def _build_payload(
    *,
    tender: Tender,
    analyzer: dict[str, Any],
    compliance: dict[str, Any],
    pricing: dict[str, Any] | None,
    competitors: dict[str, Any] | None,
    draft_package: dict[str, Any] | None,
    match_score: float,
    match_rationale: str,
) -> BidNoBidPayload:
    analyzer_payload = analyzer.get("payload") or {}
    compliance_payload = compliance.get("payload") or {}
    pricing_payload = (pricing or {}).get("payload") or {}
    competitor_payload = (competitors or {}).get("payload") or {}
    package_payload = (draft_package or {}).get("payload") or {}

    participation_score = _clamp(float(analyzer_payload.get("participation_score") or 0.0))
    compliance_score = _clamp(float(compliance_payload.get("coverage_score") or 0.0))
    # Ατεκμηρίωτο ≠ απόρριψη: όταν το Compliance Matrix είναι needs_review
    # ΧΩΡΙΣ αποδεδειγμένες ελλείψεις (missing=0), η έλλειψη evidence δεν
    # πρέπει να ρίχνει το score σαν αποτυχία συμμόρφωσης — ο φάκελος απλώς
    # είναι ατεκμηρίωτος (ουδέτερη βάση 0.5, όχι μηδέν).
    compliance_status = compliance_payload.get("overall_status")
    compliance_missing = int(compliance_payload.get("requirements_missing") or 0)
    compliance_unverified = (
        compliance_status == "needs_review" and compliance_missing == 0 and compliance_score < 0.5
    )
    if compliance_unverified:
        compliance_score = 0.5
    commercial_score, commercial_rationale = _pricing_score(pricing_payload, tender)
    competition_score, competition_rationale = _competition_score(competitor_payload)
    time_pressure_score, time_rationale = _time_score(tender.deadline)
    readiness_score = {
        "ready": 0.9,
        "needs_work": 0.55,
        "blocked": 0.2,
    }.get(package_payload.get("package_status"), 0.45)
    readiness_rationale = (
        f"Draft Package status: {package_payload.get('package_status')}."
        if package_payload else
        "Δεν υπάρχει Draft Package, άρα ο φάκελος δεν έχει πλήρη readiness score."
    )

    factors = [
        {
            "key": "participation_fit",
            "label": "Καταλληλότητα διαγωνισμού",
            "score": participation_score,
            "weight": 0.18,
            "impact": _impact(participation_score),
            "rationale": analyzer_payload.get("participation_rationale") or "Βάση Tender Analyzer participation score.",
            "source_kind": "tender_analyzer",
        },
        {
            "key": "compliance",
            "label": "Τεχνική συμμόρφωση",
            "score": compliance_score,
            "weight": 0.26,
            "impact": _impact(compliance_score),
            "rationale": (
                "Ατεκμηρίωτο ≠ απόρριψη (καμία αποδεδειγμένη έλλειψη): "
                + (compliance_payload.get("summary_gr") or "Βάση Compliance Matrix.")
                if compliance_unverified else
                compliance_payload.get("summary_gr") or "Βάση Compliance Matrix."
            ),
            "source_kind": "compliance_matrix",
        },
        {
            "key": "product_match",
            "label": "Product match",
            "score": match_score,
            "weight": 0.14,
            "impact": _impact(match_score),
            "rationale": match_rationale,
            "source_kind": None,
        },
        {
            "key": "commercial",
            "label": "Εμπορική ελκυστικότητα",
            "score": commercial_score,
            "weight": 0.14,
            "impact": _impact(commercial_score),
            "rationale": commercial_rationale,
            "source_kind": "price_intelligence" if pricing else None,
        },
        {
            "key": "competition",
            "label": "Ανταγωνιστική θέση",
            "score": competition_score,
            "weight": 0.1,
            "impact": _impact(competition_score),
            "rationale": competition_rationale,
            "source_kind": "competitor_intelligence" if competitors else None,
        },
        {
            "key": "readiness",
            "label": "Ετοιμότητα φακέλου",
            "score": readiness_score,
            "weight": 0.1,
            "impact": _impact(readiness_score),
            "rationale": readiness_rationale,
            "source_kind": "draft_package" if draft_package else None,
        },
        {
            "key": "time_pressure",
            "label": "Χρονικό περιθώριο",
            "score": time_pressure_score,
            "weight": 0.08,
            "impact": _impact(time_pressure_score),
            "rationale": time_rationale,
            "source_kind": None,
        },
    ]
    weighted_score = sum(item["score"] * item["weight"] for item in factors)

    blockers: list[dict[str, Any]] = []
    actions: list[str] = []
    for clause in analyzer_payload.get("killer_clauses") or []:
        blockers.append({
            "severity": clause.get("severity") or "warning",
            "description": clause.get("description") or "Όρος διακήρυξης που χρειάζεται έλεγχο.",
            "mitigation": clause.get("recommendation"),
            "source_kind": "tender_analyzer",
        })
        _add_unique(actions, clause.get("recommendation"))
    for gap in compliance_payload.get("gaps") or []:
        severity = gap.get("severity") or "warning"
        if severity == "blocker":
            blockers.append({
                "severity": severity,
                "description": gap.get("description") or "Κενό συμμόρφωσης.",
                "mitigation": gap.get("mitigation"),
                "source_kind": "compliance_matrix",
            })
        _add_unique(actions, gap.get("mitigation"))
    for action in compliance_payload.get("recommended_actions") or []:
        _add_unique(actions, action)
    for action in package_payload.get("recommended_actions") or []:
        _add_unique(actions, action)

    hard_blocker = any(item.get("severity") == "blocker" for item in blockers)
    compliance_blocked = compliance_payload.get("overall_status") == "blocked"
    if hard_blocker:
        decision_score = min(weighted_score, 0.3)
        decision = "no_bid"
    elif compliance_blocked:
        decision_score = min(weighted_score, 0.45)
        decision = "bid_with_conditions" if decision_score >= 0.35 else "defer"
    else:
        decision_score = _clamp(weighted_score)
        if decision_score >= 0.72:
            decision = "bid"
        elif decision_score >= 0.48:
            decision = "bid_with_conditions"
        elif decision_score >= 0.32:
            decision = "defer"
        else:
            decision = "no_bid"

    completed_inputs = sum(1 for item in (analyzer, compliance, pricing, competitors, draft_package) if item)
    if completed_inputs >= 4 and compliance_payload.get("evidence_lock_passed"):
        confidence = "high"
    elif completed_inputs >= 3:
        confidence = "medium"
    else:
        confidence = "low"
    win_hint = analyzer_payload.get("win_probability_hint")
    if not isinstance(win_hint, (int, float)):
        win_hint = _clamp(0.55 * match_score + 0.25 * competition_score + 0.2 * compliance_score)

    source_report_ids = {
        key: value
        for key, value in {
            "tender_analyzer": _report_id(analyzer),
            "compliance_matrix": _report_id(compliance),
            "price_intelligence": _report_id(pricing),
            "competitor_intelligence": _report_id(competitors),
            "draft_package": _report_id(draft_package),
        }.items()
        if value
    }
    compliance_label = (
        "ατεκμηρίωτο (χωρίς αποδεδειγμένες ελλείψεις)"
        if compliance_unverified else f"{compliance_score:.0%}"
    )
    summary = (
        f"{_status_label(decision)} με score {decision_score:.0%}. "
        f"Compliance {compliance_label}, product match {match_score:.0%}, "
        f"commercial {commercial_score:.0%}, readiness {readiness_score:.0%}."
    )
    if hard_blocker:
        summary += " Υπάρχει blocker όρος που πρέπει να λυθεί πριν οποιαδήποτε υποβολή."
    elif compliance_blocked:
        summary += " Η τεχνική συμμόρφωση είναι blocked και απαιτεί διορθωτικές ενέργειες."

    if not actions:
        _add_unique(actions, "Επιβεβαίωσε τα source reports και κλείδωσε εμπορική απόφαση πριν την υποβολή.")

    return BidNoBidPayload.model_validate({
        "summary_gr": summary,
        "decision": decision,
        "confidence": confidence,
        "decision_score": _clamp(decision_score),
        "win_probability_hint": _clamp(float(win_hint)),
        "readiness_score": readiness_score,
        "compliance_score": compliance_score,
        "commercial_score": commercial_score,
        "competition_score": competition_score,
        "time_pressure_score": time_pressure_score,
        "factors": factors,
        "blockers": blockers[:24],
        "recommended_actions": actions[:16],
        "source_report_ids": source_report_ids,
    })


def _fingerprint(tender: Tender, reports: list[dict[str, Any] | None]) -> str:
    h = hashlib.sha256()
    h.update(tender.source_id.encode())
    for report in reports:
        if not report:
            continue
        h.update(str(report.get("_id") or "").encode())
        h.update(str(report.get("updated_at") or "").encode())
        h.update(str(report.get("inputs_fingerprint") or "").encode())
    return h.hexdigest()[:24]


async def build_bid_no_bid_decision(
    tender: Tender,
    *,
    user_id: ObjectId | None,
    persist: bool = True,
) -> AgentReport:
    if tender.id is None:
        raise ValueError("Tender must be persisted before building Bid/No-Bid decision.")
    if user_id is None:
        raise ValueError("Bid/No-Bid requires an authenticated user catalog.")

    report = AgentReport(tender_id=tender.id, user_id=user_id, kind="bid_no_bid")
    report.mark_started()
    try:
        analyzer = await agent_report_repo.get_report(tender.id, "tender_analyzer", user_id)
        if not analyzer or analyzer.get("status") != "completed":
            analyzer = await agent_report_repo.get_report(tender.id, "tender_analyzer", None)
        compliance = await agent_report_repo.get_report(tender.id, "compliance_matrix", user_id)
        if not analyzer or analyzer.get("status") != "completed":
            raise ValueError("Tender Analyzer report is required before Bid/No-Bid decision.")
        if not compliance or compliance.get("status") != "completed":
            raise ValueError("Compliance Matrix report is required before Bid/No-Bid decision.")

        pricing = await agent_report_repo.get_report(tender.id, "price_intelligence", user_id)
        if not pricing or pricing.get("status") != "completed":
            pricing = await agent_report_repo.get_report(tender.id, "price_intelligence", None)
        if pricing and pricing.get("status") != "completed":
            pricing = None
        competitors = await agent_report_repo.get_report(tender.id, "competitor_intelligence", user_id)
        if not competitors or competitors.get("status") != "completed":
            competitors = await agent_report_repo.get_report(tender.id, "competitor_intelligence", None)
        if competitors and competitors.get("status") != "completed":
            competitors = None
        draft_package = await agent_report_repo.get_report(tender.id, "draft_package", user_id)
        if draft_package and draft_package.get("status") != "completed":
            draft_package = None

        best_match, match_rationale = await _match_score(tender.id, user_id)
        payload = _build_payload(
            tender=tender,
            analyzer=analyzer,
            compliance=compliance,
            pricing=pricing,
            competitors=competitors,
            draft_package=draft_package,
            match_score=best_match,
            match_rationale=match_rationale,
        )
        report.payload = payload.model_dump(mode="json")
        report.inputs_fingerprint = _fingerprint(tender, [analyzer, compliance, pricing, competitors, draft_package])
        report.usage = TokenUsage(model="deterministic_bid_no_bid_decision_engine")
        report.mark_completed()
        logger.info(
            "Bid/No-Bid [{}] OK: decision={} score={:.2f} confidence={}",
            tender.source_id,
            payload.decision,
            payload.decision_score,
            payload.confidence,
        )
    except Exception as exc:
        report.mark_failed(str(exc))
        logger.exception("Bid/No-Bid decision failed for {}: {}", tender.source_id, exc)

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)
    return report