"""Evidence-backed draft package agent.

Creates a tender-level working package from the Compliance Matrix without
inventing product claims: technical proposal, compliance sheet, evidence annex,
gaps/actions and document checklist.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.core.agents.compliance_matrix import build_compliance_matrix
from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo
from backend.models.agent_report import (
    AgentReport,
    DraftPackagePayload,
    TokenUsage,
)
from backend.models.tender import Tender


def _format_date(value: datetime | None) -> str:
    if value is None:
        return "Δεν έχει καταχωριστεί"
    return value.strftime("%d/%m/%Y %H:%M")


def _status_gr(status: str) -> str:
    return {
        "met": "Καλύπτεται",
        "partial": "Μερικώς",
        "missing": "Δεν τεκμηριώνεται",
        "needs_review": "Χρειάζεται έλεγχο",
        "not_applicable": "Δεν εφαρμόζεται",
        "ready": "Έτοιμο",
        "needs_review": "Χρειάζεται έλεγχο",
        "blocked": "Μπλοκαρισμένο",
    }.get(status, status or "-")


def _escape_cell(value: Any) -> str:
    text = str(value or "-").replace("\n", " ").replace("|", "\\|")
    return " ".join(text.split())


def _section(key: str, title: str, body: str) -> dict[str, str]:
    return {"key": key, "title": title, "body_md": body.strip() + "\n"}


def _compliance_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| # | Απαίτηση | Status | SKU | Evidence | Gap / ενέργεια |",
        "|---:|---|---|---|---|---|",
    ]
    for idx, row in enumerate(rows, 1):
        evidence_bits: list[str] = []
        for ev in (row.get("evidence") or [])[:2]:
            label = ev.get("fact_key") or "Evidence"
            value = ev.get("fact_value") or ""
            where = ev.get("filename") or "PDF"
            if ev.get("page_number"):
                where += f" σελ. {ev['page_number']}"
            evidence_bits.append(f"{label}: {value} ({where})")
        evidence = "; ".join(evidence_bits) if evidence_bits else "-"
        gap = row.get("gap") or row.get("action") or "-"
        lines.append(
            "| "
            + " | ".join([
                str(idx),
                _escape_cell(row.get("requirement")),
                _escape_cell(_status_gr(row.get("status"))),
                _escape_cell(row.get("sku")),
                _escape_cell(evidence),
                _escape_cell(gap),
            ])
            + " |"
        )
    return "\n".join(lines)


def _evidence_annex(rows: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    lines: list[str] = []
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        requirement = row.get("requirement") or ""
        for ev in row.get("evidence") or []:
            key = (ev.get("filename") or "", str(ev.get("page_number") or ""), ev.get("quote") or "")
            if key in seen:
                continue
            seen.add(key)
            filename = ev.get("filename") or "PDF"
            page = f", σελ. {ev['page_number']}" if ev.get("page_number") else ""
            quote = ev.get("quote") or ""
            lines.append(f"- **{ev.get('sku') or '-'}** · {filename}{page}: “{quote}”")
            refs.append({
                "sku": ev.get("sku"),
                "product_name": ev.get("product_name"),
                "filename": ev.get("filename"),
                "page_number": ev.get("page_number"),
                "quote": quote,
                "requirement": requirement,
            })
    if not lines:
        return "Δεν υπάρχει ακόμη συνδεδεμένο evidence από Product Knowledge PDFs.", refs
    return "\n".join(lines), refs


def _product_section(product_coverage: list[dict[str, Any]]) -> str:
    if not product_coverage:
        return "Δεν υπάρχουν matched προϊόντα με Product Knowledge coverage."
    lines = ["| SKU | Προϊόν | KB coverage | Evidence | Κατάσταση |", "|---|---|---:|---:|---|"]
    for product in product_coverage:
        lines.append(
            "| "
            + " | ".join([
                _escape_cell(product.get("sku")),
                _escape_cell(product.get("product_name")),
                f"{float(product.get('knowledge_completeness') or 0) * 100:.0f}%",
                str(product.get("evidence_count") or 0),
                _escape_cell(product.get("status")),
            ])
            + " |"
        )
    return "\n".join(lines)


def _gaps_section(gaps: list[dict[str, Any]], actions: list[str]) -> str:
    lines: list[str] = []
    if gaps:
        lines.append("## Κενά / κίνδυνοι")
        for gap in gaps:
            severity = gap.get("severity") or "warning"
            lines.append(f"- **{severity.upper()}**: {gap.get('description') or '-'}")
            if gap.get("mitigation"):
                lines.append(f"  Προτεινόμενη ενέργεια: {gap['mitigation']}")
    if actions:
        lines.append("\n## Ενέργειες πριν την υποβολή")
        for idx, action in enumerate(actions, 1):
            lines.append(f"{idx}. {action}")
    if not lines:
        return "Δεν καταγράφηκαν κενά από το Compliance Matrix."
    return "\n".join(lines)


def _document_checklist(analyzer_payload: dict[str, Any], compliance_payload: dict[str, Any]) -> list[dict[str, Any]]:
    checklist: list[dict[str, Any]] = []
    for item in analyzer_payload.get("required_documents") or []:
        checklist.append({
            "label": item.get("name") or "Απαιτούμενο δικαιολογητικό",
            "required": bool(item.get("mandatory", True)),
            "have_it": None,
            "notes": item.get("notes"),
        })
    if any(row.get("evidence") for row in compliance_payload.get("rows") or []):
        checklist.append({
            "label": "Επισύναψη product datasheets/certificates που χρησιμοποιούνται στο Evidence Annex",
            "required": True,
            "have_it": True,
            "notes": "Τα quotes προέρχονται από linked Product Knowledge PDFs.",
        })
    if compliance_payload.get("requirements_missing"):
        checklist.append({
            "label": "Συμπλήρωση missing certificates/declarations πριν την τελική υποβολή",
            "required": True,
            "have_it": False,
            "notes": "Υπάρχουν απαιτήσεις χωρίς explicit evidence στο Compliance Matrix.",
        })
    return checklist


def _package_status(compliance_status: str, missing: int, review: int) -> str:
    if compliance_status == "blocked" or missing > 0:
        return "blocked"
    if compliance_status == "needs_review" or review > 0:
        return "needs_work"
    return "ready"


def _build_payload(
    tender: Tender,
    analyzer_report: dict[str, Any],
    pricing_report: dict[str, Any] | None,
    compliance_report: dict[str, Any],
) -> DraftPackagePayload:
    analyzer_payload = analyzer_report.get("payload") or {}
    pricing_payload = (pricing_report or {}).get("payload") or {}
    compliance_payload = compliance_report.get("payload") or {}
    rows = compliance_payload.get("rows") or []
    evidence_md, evidence_refs = _evidence_annex(rows)
    product_md = _product_section(compliance_payload.get("product_coverage") or [])

    package_status = _package_status(
        compliance_payload.get("overall_status") or "needs_review",
        int(compliance_payload.get("requirements_missing") or 0),
        int(compliance_payload.get("requirements_needing_review") or 0),
    )
    sections = [
        _section(
            "executive_brief",
            "Σύνοψη φακέλου",
            "\n".join([
                f"**Φορέας:** {tender.authority_name}",
                f"**Διαγωνισμός:** {tender.title}",
                f"**Προθεσμία:** {_format_date(tender.deadline)}",
                f"**Κατάσταση συμμόρφωσης:** {_status_gr(compliance_payload.get('overall_status'))}",
                f"**Coverage:** {float(compliance_payload.get('coverage_score') or 0) * 100:.0f}%",
                "",
                analyzer_payload.get("summary_gr") or "Δεν υπάρχει σύνοψη analyzer.",
            ]),
        ),
        _section("product_proposal", "Προτεινόμενα προϊόντα", product_md),
        _section("compliance_sheet", "Φύλλο συμμόρφωσης", _compliance_table(rows)),
        _section("evidence_annex", "Παράρτημα τεκμηρίωσης", evidence_md),
        _section(
            "gaps_actions",
            "Κενά και ενέργειες",
            _gaps_section(compliance_payload.get("gaps") or [], compliance_payload.get("recommended_actions") or []),
        ),
    ]
    if pricing_payload:
        pricing_lines = [pricing_payload.get("summary_gr") or "Δεν υπάρχει συνοπτικό pricing note."]
        if pricing_payload.get("suggested_total_bid_eur") is not None:
            pricing_lines.append(f"\n**Προτεινόμενη συνολική προσφορά:** {pricing_payload['suggested_total_bid_eur']:,.2f} EUR")
        if pricing_payload.get("suggested_discount_pct") is not None:
            pricing_lines.append(f"**Προτεινόμενη έκπτωση:** {pricing_payload['suggested_discount_pct']}%")
        sections.append(_section("pricing_note", "Σημείωμα οικονομικής προσφοράς", "\n".join(pricing_lines)))

    source_ids: dict[str, str] = {}
    if analyzer_report.get("_id"):
        source_ids["tender_analyzer"] = str(analyzer_report["_id"])
    if pricing_report and pricing_report.get("_id"):
        source_ids["price_intelligence"] = str(pricing_report["_id"])
    if compliance_report.get("_id"):
        source_ids["compliance_matrix"] = str(compliance_report["_id"])

    summary = (
        f"Πακέτο φακέλου για {tender.authority_name}: status {package_status}, "
        f"coverage {float(compliance_payload.get('coverage_score') or 0) * 100:.0f}%, "
        f"{len(rows)} απαιτήσεις, {len(evidence_refs)} evidence quotes."
    )
    return DraftPackagePayload.model_validate({
        "summary_gr": summary,
        "package_status": package_status,
        "compliance_status": compliance_payload.get("overall_status") or "needs_review",
        "coverage_score": compliance_payload.get("coverage_score") or 0.0,
        "tender_title": tender.title,
        "authority_name": tender.authority_name,
        "sections": sections,
        "checklist": _document_checklist(analyzer_payload, compliance_payload),
        "gaps": compliance_payload.get("gaps") or [],
        "evidence_refs": evidence_refs,
        "recommended_actions": compliance_payload.get("recommended_actions") or [],
        "source_report_ids": source_ids,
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


async def build_draft_package(
    tender: Tender,
    *,
    user_id: ObjectId | None,
    persist: bool = True,
) -> AgentReport:
    if tender.id is None:
        raise ValueError("Tender must be persisted before building a draft package.")
    if user_id is None:
        raise ValueError("Draft package requires a user catalog.")

    report = AgentReport(tender_id=tender.id, user_id=user_id, kind="draft_package")
    report.mark_started()
    try:
        analyzer = await agent_report_repo.get_report(tender.id, "tender_analyzer", user_id)
        if not analyzer or analyzer.get("status") != "completed":
            analyzer = await agent_report_repo.get_report(tender.id, "tender_analyzer", None)
        if not analyzer or analyzer.get("status") != "completed":
            raise ValueError("Tender Analyzer report is required before Draft Package.")

        compliance = await agent_report_repo.get_report(tender.id, "compliance_matrix", user_id)
        if not compliance or compliance.get("status") != "completed":
            compliance_report = await build_compliance_matrix(tender, user_id=user_id, persist=True)
            if compliance_report.status != "completed":
                raise RuntimeError(compliance_report.error or "compliance matrix failed")
            compliance = await agent_report_repo.get_report(tender.id, "compliance_matrix", user_id)

        pricing = await agent_report_repo.get_report(tender.id, "price_intelligence", user_id)
        if not pricing or pricing.get("status") != "completed":
            pricing = await agent_report_repo.get_report(tender.id, "price_intelligence", None)
        if pricing and pricing.get("status") != "completed":
            pricing = None

        if not compliance:
            raise RuntimeError("Compliance Matrix report was not persisted")

        payload = _build_payload(tender, analyzer, pricing, compliance)
        report.payload = payload.model_dump(mode="json")
        report.inputs_fingerprint = _fingerprint(tender, [analyzer, pricing, compliance])
        report.usage = TokenUsage(model="deterministic_evidence_draft_package")
        report.mark_completed()
        logger.info(
            "Draft package [{}] OK: status={} sections={} evidence_refs={}",
            tender.source_id,
            payload.package_status,
            len(payload.sections),
            len(payload.evidence_refs),
        )
    except Exception as exc:
        report.mark_failed(str(exc))
        logger.exception("Draft package failed for {}: {}", tender.source_id, exc)

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)
    return report