"""Opportunity Twin — ο ψηφιακός δίδυμος μιας ευκαιρίας.

Σύνθεση των ΥΠΑΡΧΟΝΤΩΝ BI views + καταλόγου + matches σε ΕΝΑ αντικείμενο
απόφασης. Κάθε εκτίμηση φέρει πηγή + n — ποτέ γυμνό ποσοστό (ο κανόνας
«κάθε νούμερο έχει n» του προϊόντος).

Δομή αποτελέσματος:
{
  "tender": {…},
  "predicted_republication": {"expected_in_months": …, "cycle_years": …,
                               "n": …, "source": "bi_recurring_procurements"},
  "incumbent": {"holder": …, "streak": …, "competitors": …, "n": …},
  "payment_behavior": {"median_days": …, "n": …},
  "matched_products": [{"sku", "name", "match_score", "kb_completeness"}],
  "readiness": 0..1 (σύνθεση KB + compliance),
  "blockers": [{"kind", "detail"}],
  "estimated_value_range": {"min": …, "median": …, "max": …, "n": …},
  "sources": [{"metric", "value", "n", "view"}],
}
"""
from __future__ import annotations

from typing import Any

from bson import ObjectId
from loguru import logger

from backend.db.mongo import get_db

RECURRING = "bi_recurring_procurements"
INCUMBENCY = "bi_incumbency"
PAYMENTS = "bi_payment_behavior"


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def _find_recurring(cpv6: str | None, org_key: str | None) -> dict[str, Any] | None:
    """Περιοδικότητα: ίδιος φορέας + ίδια οικογένεια CPV → πρόβλεψη επόμενης.

    ΜΟΝΟ renewable/periodic μοτίβα — τα «stream» (συνεχής ροή υπογραφών)
    δεν είναι κύκλος επαναπροκήρυξης, οπότε δεν δίνουν «ξαναβγαίνει».
    """
    if not cpv6 and not org_key:
        return None
    db = get_db()
    q: dict[str, Any] = {"pattern_type": {"$ne": "stream"}}
    if cpv6:
        q["cpv6"] = cpv6
    if org_key:
        q["organization_key"] = org_key
    doc = await db[RECURRING].find_one(q, sort=[("appearances", -1)])
    return doc


async def _find_incumbent(cpv6: str | None, org_key: str | None) -> dict[str, Any] | None:
    if not cpv6 and not org_key:
        return None
    db = get_db()
    q: dict[str, Any] = {}
    if cpv6:
        q["cpv6"] = cpv6
    if org_key:
        q["organization_key"] = org_key
    return await db[INCUMBENCY].find_one(q, sort=[("score", -1)])


async def _find_payments(org_key: str | None) -> dict[str, Any] | None:
    if not org_key:
        return None
    db = get_db()
    return await db[PAYMENTS].find_one({"organization_key": org_key})


def _readiness(matched_products: list[dict[str, Any]], blockers: list[dict[str, Any]]) -> float:
    """0..1: πληρότητα τεκμηρίωσης ΜΟΝΟ για ΠΡΟΪΟΝΤΑ (KB), μείον blockers.

    Οι ΥΠΗΡΕΣΙΕΣ δεν έχουν datasheets — η δήλωσή τους στον κατάλογο/προφίλ
    ικανοτήτων ΕΙΝΑΙ το τεκμήριο (δεν τις μηδενίζουμε με KB=0).
    """
    if not matched_products:
        return 0.0
    kb_products = [p for p in matched_products if (p.get("kind") or "product") == "product"]
    if kb_products:
        base = sum(_safe_float(p.get("kb_completeness") or 0.0) for p in kb_products) / len(kb_products)
    else:
        base = 1.0  # μόνο υπηρεσίες — η δήλωση είναι το evidence
    penalty = min(0.3, 0.1 * len(blockers))
    return round(max(0.0, min(1.0, base - penalty)), 2)


async def _detect_blockers(
    user_id: ObjectId,
    tender_id: ObjectId,
    matched_products: list[dict[str, Any]],
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Απλοί, τίμιοι blockers από τα διαθέσιμα δεδομένα.

    Επιστρέφει (blockers, compliance_rows) — τα rows τα θέλει ο
    eligibility classifier.
    """
    blockers: list[dict[str, str]] = []
    compliance_rows: list[dict[str, Any]] = []
    db = get_db()
    if matched_products:
        # Knowledge Base blocker: ΜΟΝΟ για προϊόντα. Οι υπηρεσίες δεν έχουν
        # datasheets — η δήλωση στο /capabilities είναι το τεκμήριο.
        low_kb = [
            p for p in matched_products
            if (p.get("kind") or "product") == "product"
            and _safe_float(p.get("kb_completeness") or 0.0) < 0.5
        ]
        if low_kb:
            blockers.append({
                "kind": "kb_incomplete",
                "detail": f"Ελλιπές Knowledge Base για {len(low_kb)} σχετικό(ά) προϊόν(τα): "
                          + ", ".join(p["sku"] for p in low_kb[:3]),
            })
    compliance = await db.agent_reports.find_one(
        {"tender_id": tender_id, "kind": "compliance_matrix", "user_id": user_id},
        {"payload": 1},
    )
    if compliance:
        payload = compliance.get("payload") or {}
        compliance_rows = payload.get("rows") or []
        # Blocker = ΜΟΝΟ ρητά υποχρεωτική απαίτηση που ΔΕΝ τεκμηριώνεται
        # (status "missing" — νέο λεξιλόγιο). "needs_review"/legacy "gap"
        # σημαίνουν ατεκμηρίωτο, ΟΧΙ απόρριψη.
        gaps = [r for r in compliance_rows if str(r.get("status", "")).lower() == "missing"]
        if gaps:
            blockers.append({"kind": "compliance_gaps",
                             "detail": f"{len(gaps)} υποχρεωτική(ες) απαίτηση(εις) χωρίς τεκμηρίωση στη διακήρυξη"})
    elif matched_products:
        # Χωρίς compliance report: αν τα προϊόντα έχουν 0 πιστοποιητικά
        prods_with_certs = await db.catalogs.count_documents(
            {"user_id": user_id, "sku": {"$in": [p["sku"] for p in matched_products]},
             "knowledge_document_ids.0": {"$exists": True}},
        )
        if prods_with_certs == 0:
            blockers.append({"kind": "no_certifications", "detail": "Κανένα συνδεδεμένο πιστοποιητικό (CE/ISO) στα σχετικά προϊόντα"})
    return blockers, compliance_rows


async def build_opportunity_twin(user_id: ObjectId, tender_id: ObjectId) -> dict[str, Any]:
    """Χτίζει το Opportunity Twin για ένα tender του χρήστη."""
    db = get_db()
    tender_doc = await db.tenders.find_one({"_id": tender_id})
    if not tender_doc:
        return {"error": "Tender not found"}

    match_docs = await db.matches.find(
        {"user_id": user_id, "tender_id": tender_id, "product_deleted_at": None}
    ).to_list(None)

    matched_products: list[dict[str, Any]] = []
    for m in match_docs:
        sku = m.get("product_sku")
        if not sku:
            continue
        p = await db.catalogs.find_one({"user_id": user_id, "sku": sku})
        if not p:
            continue
        matched_products.append({
            "sku": sku,
            "name": p.get("name") or sku,
            "kind": p.get("kind") or "product",
            "match_score": round(_safe_float(m.get("score") or 0.0) or 0.0, 2),
            "kb_completeness": round(_safe_float(p.get("knowledge_completeness") or 0.0) or 0.0, 2),
        })
    matched_products.sort(key=lambda p: -p["match_score"])

    # CPV οικογένεια + οργανισμός για το join με τα views
    cpv6: str | None = None
    for code in tender_doc.get("cpv_codes") or []:
        digits = "".join(ch for ch in str(code) if ch.isdigit())
        if len(digits) >= 6:
            cpv6 = digits[:6]
            break
    org_key = tender_doc.get("organization_key") or None

    recurring = await _find_recurring(cpv6, org_key)
    incumbent = await _find_incumbent(cpv6, org_key)
    payments = await _find_payments(org_key)
    blockers, compliance_rows = await _detect_blockers(user_id, tender_id, matched_products)

    sources: list[dict[str, Any]] = []
    prediction: dict[str, Any] | None = None
    if recurring:
        appearances = int(recurring.get("appearances") or 0)
        cycle = _safe_float(recurring.get("cycle_years"))
        next_pred = recurring.get("next_prediction")
        from datetime import datetime, timezone

        months = None
        if next_pred:
            months = max(0, int((next_pred - datetime.now(timezone.utc)).days / 30.44))
        prediction = {
            "expected_in_months": months,
            "cycle_years": cycle,
            "appearances": appearances,
            "avg_cost_eur": _safe_float(recurring.get("avg_cost_eur")),
            "n": appearances,
        }
        sources.append({"metric": "predicted_republication", "n": appearances, "view": RECURRING})

    incumbent_info: dict[str, Any] | None = None
    if incumbent:
        incumbent_info = {
            "holder": incumbent.get("holder_name"),
            "streak": incumbent.get("current_streak"),
            "competitors_count": incumbent.get("competitors_count"),
            "years_observed": incumbent.get("years_observed"),
        }
        sources.append({"metric": "incumbent", "n": int(incumbent.get("years_observed") or 0), "view": INCUMBENCY})

    payment_info: dict[str, Any] | None = None
    if payments:
        payment_info = {
            "median_days": payments.get("median_days"),
            "within_60_pct": payments.get("within_60_pct"),
            "payments_count": payments.get("payments_count"),
        }
        sources.append({"metric": "payment_behavior", "n": int(payments.get("payments_count") or 0), "view": PAYMENTS})

    value_range: dict[str, Any] | None = None
    if prediction and prediction.get("avg_cost_eur"):
        avg = prediction["avg_cost_eur"]
        value_range = {
            "median": round(avg, 0),
            "low": round(avg * 0.85, 0),
            "high": round(avg * 1.15, 0),
            "n": prediction["n"],
            "basis": "historical_recurring",  # ΙΣΤΟΡΙΚΗ βάση — ΟΧΙ ο τρέχων!
        }
        # ⚠️ SCALE WARNING: αν ο τρέχων προϋπολογισμός διαφέρει >5× από τα
        # ιστορικά → οι «παρόμοιες» μπορεί να ΜΗΝ είναι συγκρίσιμες!
        _cur = _safe_float(tender_doc.get("estimated_value_eur")) or 0.0
        if _cur and avg and max(_cur / avg, avg / _cur) > 5:
            value_range["scale_warning"] = (
                f"⚠️ Ο τρέχων προϋπολογισμός ({_cur:,.0f}€) διαφέρει "
                f"{max(_cur / avg, avg / _cur):.0f}× από τα ιστορικά "
                f"({avg:,.0f}€) — οι «παρόμοιες» μπορεί να ΜΗΝ είναι "
                "συγκρίσιμες για τιμολόγηση!")
    elif tender_doc.get("estimated_value_eur"):
        v = _safe_float(tender_doc.get("estimated_value_eur")) or 0.0
        value_range = {"median": round(v, 0), "low": None, "high": None, "n": 1}

    readiness = _readiness(matched_products, blockers)
    _kb_products = [p for p in matched_products if (p.get("kind") or "product") == "product"]
    evidence_coverage = (
        round(sum(_safe_float(p.get("kb_completeness") or 0.0) for p in _kb_products) / len(_kb_products), 2)
        if _kb_products else None
    )

    indicative_value = await _indicative_opportunity_value(
        user_id=user_id, cpv6=cpv6, blockers=blockers,
        compliance_rows=compliance_rows,
        median_eur=(value_range or {}).get("median"),
        payment_days=_safe_float(payment_info.get("median_days")) if payment_info else None,
    )
    if indicative_value.get("p_win") and indicative_value["p_win"].get("n"):
        sources.append({"metric": "p_win", "n": indicative_value["p_win"]["n"], "view": "bid_outcomes"})

    from backend.core.agent.supplier_twin import build_supplier_twin
    from backend.core.agent.buyer_twin import build_buyer_twin

    supplier_twin = await build_supplier_twin(user_id)
    buyer_twin = await build_buyer_twin(
        org_key=org_key,
        organization_name=tender_doc.get("authority_name"),
    )

    return {
        "tender": {
            "id": str(tender_id),
            "title": tender_doc.get("title"),
            "authority_name": tender_doc.get("authority_name"),
            "source": tender_doc.get("source"),
            "source_id": tender_doc.get("source_id"),
            "deadline": tender_doc.get("deadline"),
            "estimated_value_eur": tender_doc.get("estimated_value_eur"),
        },
        "predicted_republication": prediction,
        "incumbent": incumbent_info,
        "payment_behavior": payment_info,
        "matched_products": matched_products,
        "readiness": readiness,
        "evidence_coverage": evidence_coverage,
        "blockers": blockers,
        "estimated_value_range": value_range,
        "indicative_opportunity_value": indicative_value,
        "supplier_twin": supplier_twin,
        "buyer_twin": buyer_twin,
        "sources": sources,
    }


async def _indicative_opportunity_value(
    *,
    user_id: ObjectId,
    cpv6: str | None,
    blockers: list[dict[str, str]],
    compliance_rows: list[dict[str, Any]],
    median_eur: float | None,
    payment_days: float | None,
) -> dict[str, Any]:
    """Το Indicative Opportunity Value — βλ. opportunity_value.py για τους κανόνες."""
    from backend.core.agent.opportunity_value import (
        classify_eligibility,
        compute_economics,
        compute_indicative_ev,
        posterior_win_probability,
    )
    from backend.db.repositories.bid_outcome_repo import benchmark_for_cpv
    from backend.db.repositories.supplier_economics_repo import get_economics

    eligibility = classify_eligibility(blockers, compliance_rows)

    # P(δημοσίευσης): η προκήρυξη ΥΠΑΡΧΕΙ — δεδομένο. (Future Opportunity
    # pre-tender έρχεται στη Φάση 2 με συχνότητα από recurrence.)
    p_publication = {
        "value": 1.0,
        "basis": "η προκήρυξη έχει ήδη δημοσιευτεί (δεδομένο, όχι εκτίμηση)",
        "n": None,
    }

    # P(νίκης): posterior Beta(1,1) + συχνότητες νικών οικογένειας CPV.
    p_win: dict[str, Any] = {
        "value": None,
        "ci95_low": None,
        "ci95_high": None,
        "basis": "ανεπαρκή δεδομένα — ξεκλειδώνει με ≥5 δηλωμένα αποτελέσματα (bid_outcomes) στην οικογένεια CPV",
        "n": 0,
    }
    posterior: dict[str, float] | None = None
    if cpv6:
        bench = await benchmark_for_cpv(cpv6, exclude_user=user_id)
        n = bench.get("n") or 0
        p_win["n"] = n
        if not bench.get("insufficient"):
            post = posterior_win_probability(int(round(bench["win_rate"] * n)), n)
            posterior = post
            p_win = {
                "value": post["mean"],
                "ci95_low": post["ci95_low"],
                "ci95_high": post["ci95_high"],
                "prior": post["prior"],
                "basis": (
                    f"Bayesian posterior: prior αγνωσίας Beta(1,1) + {n} αποτελέσματα "
                    f"στην CPV {cpv6} (bid_outcomes, aggregated — k-anonymity)"
                ),
                "n": n,
            }

    economics_input = await get_economics(user_id)
    economics = None
    if median_eur:
        economics = compute_economics(
            median_value_eur=median_eur,
            payment_days=payment_days,
            economics=economics_input,
        )

    ev = compute_indicative_ev(
        p_publication=p_publication["value"],
        eligibility_status=eligibility["status"],
        p_win_posterior=posterior,
        economics=economics or {},
        p_win_note=p_win.get("basis"),
    )

    return {
        "formula": "EV = P(publication) × E[P(win|eligible)] × gross_profit − bid_cost − financing_cost − execution_risk",
        "disclaimer": (
            "Indicative — βαθμονομούμενο μοντέλο με αβεβαιότητα, ΟΧΙ στατιστική βεβαιότητα. "
            "Τα οικονομικά μεγέθη χωρίς τιμή χρήστη φέρουν ρητή σήμανση DEFAULT."
        ),
        "p_publication": p_publication,
        "eligibility": eligibility,
        "p_win": p_win,
        "economics": economics,
        "expected_value_eur": ev,
    }
