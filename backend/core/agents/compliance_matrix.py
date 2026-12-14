"""Auto Compliance Matrix agent.

Builds a tender-level compliance sheet from three real inputs:

1. Tender Analyzer output for tender requirements/items.
2. The user's persisted tender↔catalog matches.
3. Linked Product Knowledge documents with page-level evidence quotes.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from bson import ObjectId
from loguru import logger
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.db.mongo import get_db
from backend.db.repositories import agent_report_repo
from backend.models.agent_report import (
    AgentReport,
    ComplianceMatrixPayload,
    TokenUsage,
)
from backend.models.catalog import CatalogProduct
from backend.models.product_knowledge import ProductKnowledgeDocument
from backend.models.tender import Tender

_MAX_MATCHES = 12
_MAX_FACTS_PER_DOC = 28
_MAX_QUOTES_PER_FACT = 2
_MAX_JUDGE_ROWS = 48
_MAX_CANDIDATE_EVIDENCE_PER_ROW = 8
_JUDGE_BATCH_SIZE = 2


class _JudgeRow(BaseModel):
    requirement_id: str
    status: str
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_ids: list[str] = Field(default_factory=list)
    gap: str | None = None
    action: str | None = None
    risk_level: str = "medium"


class _JudgePayload(BaseModel):
    summary_gr: str = ""
    overall_status: str = "needs_review"
    rows: list[_JudgeRow] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)


def _truncate(value: str, limit: int) -> str:
    value = " ".join((value or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def _parse_json_object(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("LLM judge returned non-object JSON")
    return parsed


def _normalize_status(value: str) -> str:
    status = (value or "").strip().lower()
    allowed = {"met", "partial", "missing", "needs_review", "not_applicable"}
    if status not in allowed:
        raise ValueError(f"Invalid judge row status: {value!r}")
    return status


def _normalize_risk(value: str) -> str:
    risk = (value or "medium").strip().lower()
    if risk not in {"low", "medium", "high"}:
        raise ValueError(f"Invalid judge risk level: {value!r}")
    return risk


def _coerce_judge_payload(parsed: dict[str, Any]) -> _JudgePayload:
    rows: list[dict[str, Any]] = []
    for row in parsed.get("rows") or []:
        if not isinstance(row, dict):
            continue
        rows.append({
            "requirement_id": row.get("requirement_id") or row.get("id"),
            "status": row.get("status") or row.get("s"),
            "confidence": row.get("confidence") if row.get("confidence") is not None else row.get("c"),
            "evidence_ids": row.get("evidence_ids") or row.get("e") or [],
            "gap": row.get("gap") if "gap" in row else row.get("g"),
            "action": row.get("action") if "action" in row else row.get("a"),
            "risk_level": row.get("risk_level") or row.get("r") or "medium",
        })
    return _JudgePayload.model_validate({
        "summary_gr": parsed.get("summary_gr") or "",
        "overall_status": parsed.get("overall_status") or "needs_review",
        "rows": rows,
        "recommended_actions": parsed.get("recommended_actions") or parsed.get("actions") or [],
    })


async def _load_matches_with_products(
    tender_id: ObjectId,
    user_id: ObjectId,
) -> tuple[list[dict[str, Any]], dict[str, CatalogProduct]]:
    db = get_db()
    cursor = (
        db.matches.find({"tender_id": tender_id, "user_id": user_id})
        .sort("score", -1)
        .limit(_MAX_MATCHES)
    )
    matches = [doc async for doc in cursor]
    product_ids = [m.get("product_id") for m in matches if isinstance(m.get("product_id"), ObjectId)]
    if not product_ids:
        return matches, {}
    product_cursor = db.catalogs.find({"_id": {"$in": product_ids}, "user_id": user_id, "deleted_at": None})
    products = [CatalogProduct.model_validate(doc) async for doc in product_cursor]
    return matches, {str(p.id): p for p in products if p.id is not None}


async def _load_knowledge_documents(
    user_id: ObjectId,
    product_ids: list[ObjectId],
) -> list[ProductKnowledgeDocument]:
    if not product_ids:
        return []
    cursor = (
        get_db().product_knowledge_documents.find({
            "user_id": user_id,
            "$or": [
                {"matched_product_id": {"$in": product_ids}, "status": "linked"},
                {"multi_product": True, "status": "linked"},
                # Εταιρικά έγγραφα (ISO/ασφαλιστήρια/εγγυητικές/πολιτικές):
                # ισχύουν για ΟΛΑ τα SKU — evidence και για τις απαιτήσεις.
                {"company_wide": True, "status": "linked"},
            ],
        })
        .sort("updated_at", -1)
        .limit(80)
    )
    return [ProductKnowledgeDocument.model_validate(doc) async for doc in cursor]


async def invalidate_user_compliance_reports(user_id: Any) -> int:
    """Διαγράφει cached Compliance Matrix του χρήστη — ώστε το επόμενο
    άνοιγμα να ξανατρέξει ΜΕ τα νέα έγγραφα (auto-link απαιτήσεων↔εγγράφων)."""
    res = await get_db().agent_reports.delete_many(
        {"user_id": user_id, "kind": "compliance_matrix"})
    return int(res.deleted_count)


async def _load_chunks_for_products(
    user_id: ObjectId,
    product_skus: list[str],
) -> dict[str, dict[str, list[dict]]]:
    """(document_id → {sku → [chunks]}) για φιλτράρισμα evidence ανά SKU."""
    if not product_skus:
        return {}
    chunks_map: dict[str, dict[str, list[dict]]] = {}
    cursor = get_db().document_chunks.find({
        "user_id": user_id,
        "sku": {"$in": product_skus},
    })
    async for chunk in cursor:
        doc_id = str(chunk.get("document_id") or "")
        sku = chunk.get("sku")
        if not doc_id or not sku:
            continue
        chunks_map.setdefault(doc_id, {}).setdefault(sku, []).append(chunk)
    return chunks_map


def _fact_to_evidence(
    *,
    doc: ProductKnowledgeDocument,
    product: CatalogProduct,
    fact: Any,
) -> dict[str, Any]:
    evidence_refs: list[dict[str, Any]] = []
    for ev in getattr(fact, "evidence", [])[:_MAX_QUOTES_PER_FACT]:
        evidence_refs.append({
            "document_id": str(doc.id) if doc.id else None,
            "filename": doc.filename,
            "page_number": ev.page_number,
            "quote": _truncate(ev.quote, 700),
            "confidence": ev.confidence,
        })
    return {
        "sku": product.sku,
        "product_name": product.name,
        "document_id": str(doc.id) if doc.id else None,
        "filename": doc.filename,
        "document_type": doc.document_type,
        "fact_key": fact.key,
        "fact_value": _truncate(fact.value, 600),
        "category": fact.category,
        "confidence": fact.confidence,
        "evidence": evidence_refs,
    }


def _build_product_evidence(
    products_by_id: dict[str, CatalogProduct],
    docs: list[ProductKnowledgeDocument],
    chunks_by_doc: dict[str, dict[str, list[dict]]] | None = None,
) -> list[dict[str, Any]]:
    chunks_by_doc = chunks_by_doc or {}
    docs_by_product: dict[str, list[ProductKnowledgeDocument]] = {}
    for doc in docs:
        if doc.multi_product:
            # Πολυπροϊοντικό: μπαίνει σε ΟΛΑ τα SKU που δηλώνει —
            # το φιλτράρισμα των facts γίνεται ανά chunk παρακάτω.
            for sku in doc.linked_skus:
                for product_id, product in products_by_id.items():
                    if product.sku == sku:
                        docs_by_product.setdefault(product_id, []).append(doc)
            continue
        if doc.company_wide:
            # Εταιρικό (ISO/πολιτικές): ισχύει για ΟΛΑ τα προϊόντα.
            for product_id in products_by_id:
                docs_by_product.setdefault(product_id, []).append(doc)
            continue
        if doc.matched_product_id is None:
            continue
        docs_by_product.setdefault(str(doc.matched_product_id), []).append(doc)

    bundles: list[dict[str, Any]] = []
    for product_id, product in products_by_id.items():
        product_docs = docs_by_product.get(product_id, [])
        facts: list[dict[str, Any]] = []
        documents: list[dict[str, Any]] = []
        seen_doc_ids: set[str] = set()
        for doc in product_docs:
            doc_key = str(doc.id) if doc.id else None
            if doc_key and doc_key in seen_doc_ids:
                continue
            if doc_key:
                seen_doc_ids.add(doc_key)
            documents.append({
                "document_id": doc_key,
                "filename": doc.filename,
                "document_type": doc.document_type,
                "summary_gr": doc.summary_gr,
                "page_count": doc.page_count,
                "facts_count": len(doc.facts),
                "certifications_count": len(doc.certifications),
            })
            if doc.multi_product and doc_key:
                # Evidence ΜΟΝΟ από τα chunks του ΣΥΓΚΕΚΡΙΜΕΝΟΥ SKU —
                # απαγορεύεται διαρροή facts άλλων προϊόντων.
                doc_chunks = chunks_by_doc.get(doc_key, {})
                for chunk in doc_chunks.get(product.sku, []):
                    for raw in chunk.get("facts") or []:
                        facts.append(_fact_to_evidence(doc=doc, product=product, fact=_fact_from_raw(raw)))
                    for raw in chunk.get("certifications") or []:
                        facts.append(_fact_to_evidence(doc=doc, product=product, fact=_fact_from_raw(raw)))
                continue
            for fact in [*doc.facts, *doc.certifications][:_MAX_FACTS_PER_DOC]:
                facts.append(_fact_to_evidence(doc=doc, product=product, fact=fact))
        bundles.append({
            "product_id": product_id,
            "sku": product.sku,
            "product_name": product.name,
            "manufacturer": product.manufacturer,
            "category": product.category,
            "knowledge_summary": product.knowledge_summary,
            "knowledge_completeness": product.knowledge_completeness,
            "knowledge_evidence_count": product.knowledge_evidence_count,
            "knowledge_attributes": product.knowledge_attributes,
            "linked_documents": documents,
            "evidence_facts": facts[:70],
        })
    return bundles


def _fact_from_raw(raw: dict) -> Any:
    """Κατασκευάζει αντικείμενο fact από raw chunk dict (για _fact_to_evidence)."""
    from types import SimpleNamespace

    return SimpleNamespace(
        key=raw.get("key") or "",
        value=raw.get("value") or "",
        category=raw.get("category") or "technical",
        confidence=raw.get("confidence") or 0.0,
        evidence=[
            SimpleNamespace(
                page_number=(ev or {}).get("page_number"),
                quote=(ev or {}).get("quote") or "",
                confidence=(ev or {}).get("confidence") or 0.0,
            )
            for ev in (raw.get("evidence") or [])
        ] if isinstance(raw.get("evidence"), list) else [],
    )


def _coverage_without_llm(
    products_by_id: dict[str, CatalogProduct],
    docs: list[ProductKnowledgeDocument],
) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    company_wide_docs = 0
    for doc in docs:
        if doc.company_wide:
            company_wide_docs += 1
            continue
        if doc.multi_product:
            for sku in doc.linked_skus:
                counts[sku] = counts.get(sku, 0) + 1
            continue
        if doc.matched_product_id is not None:
            counts[str(doc.matched_product_id)] = counts.get(str(doc.matched_product_id), 0) + 1
    coverage: list[dict[str, Any]] = []
    for product_id, product in products_by_id.items():
        linked_documents = counts.get(product.sku, 0) + counts.get(product_id, 0) + company_wide_docs
        if product.knowledge_completeness >= 0.8 and linked_documents > 0:
            status = "covered"
        elif linked_documents > 0 or product.knowledge_evidence_count > 0:
            status = "thin"
        else:
            status = "missing"
        coverage.append({
            "sku": product.sku,
            "product_name": product.name,
            "knowledge_completeness": product.knowledge_completeness,
            "evidence_count": product.knowledge_evidence_count,
            "linked_documents": linked_documents,
            "company_wide_documents": company_wide_docs,
            "status": status,
        })
    return coverage


def _user_cert_labels(capabilities: dict[str, Any] | None) -> set[str]:
    from backend.core.qualification import certs_in_text

    labels: set[str] = set()
    for cert in (capabilities or {}).get("certifications") or []:
        labels |= certs_in_text(cert.get("name") or "")
    return labels


# ── Τύποι εγγράφων που ζητούν οι ΜΕΓΑΛΕΣ διακηρύξεις/φάκελοι υπηρεσιών ──
# Το «ατεκμηρίωτο» πρέπει να λέει ΤΙ λείπει και πού ανεβαίνει (/knowledge).
_DOC_TYPE_LABELS_GR = {
    "insurance": "ασφαλιστήριο",
    "guarantee": "εγγυητική επιστολή",
    "financial": "οικονομικό/φορολογικό έγγραφο",
    "reference": "βεβαίωση εμπειρίας/έργου",
    "methodology": "μεθοδολογία/τεχνική προσέγγιση",
    "legal": "νομιμοποιητικό/καταστατικό",
    "policy": "πολιτική (π.χ. GDPR/ασφάλειας)",
    "sla": "συμφωνητικό επιπέδου υπηρεσίας (SLA)",
    "datasheet": "τεχνικό φυλλάδιο (datasheet)",
    "manual": "εγχειρίδιο",
    "declaration": "υπεύθυνη δήλωση/δήλωση",
}
_DOC_TYPE_REQUIREMENT_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("insurance", ("ασφαλιστ", "insurance")),
    ("guarantee", ("εγγυητικ", "εγγύηση", "guarantee", "bond")),
    ("financial", ("ισολογισμ", "φορολογικ", "οικονομικ", "τζίρ", "τζιρο", "financial")),
    ("reference", ("εμπειρ", "έργα αναφοράς", "συστάσεις", "reference")),
    ("methodology", ("μεθοδολογ", "methodology")),
    ("legal", ("καταστατικ", "νομιμοποιητ", "legal", "εκπροσώπηση")),
    ("policy", ("πολιτικ", "policy", "gdpr")),
    ("sla", ("sla", "service level", "συμφωνητικό επιπέδου")),
    ("datasheet", ("datasheet", "τεχνικό φυλλάδιο", "τεχνικά χαρακτηριστικά")),
    ("manual", ("manual", "εγχειρίδι")),
    ("declaration", ("υπεύθυνη δήλωση", "δήλωση", "declaration")),
)
_REQ_STOPWORDS = {
    "προσφοράς", "προσφορά", "έγγραφο", "εγγραφο", "έγγραφα", "δικαιολογητικό",
    "δικαιολογητικά", "απαιτείται", "απαιτούνται", "υποβολή", "υποβάλλεται",
    "πρέπει", "σύμφωνα", "σχετικά", "οποίο", "οποία", "ήτοι", "καθώς", "όπως",
    "αυτό", "αυτά", "τμήμα", "μέρος", "όρος", "όροι", "τεύχος",
}


def _required_doc_type_hint(requirement: str) -> str | None:
    low = (requirement or "").lower()
    for doc_type, needles in _DOC_TYPE_REQUIREMENT_HINTS:
        if any(n in low for n in needles):
            return doc_type
    return None


def _doc_haystack(doc: Any) -> str:
    parts = [str(getattr(doc, "filename", "") or ""),
             str(getattr(doc, "summary_gr", "") or "")]
    for f in getattr(doc, "facts", None) or []:
        parts.append(f"{getattr(f, 'key', '')} {getattr(f, 'value', '')}")
    for c in getattr(doc, "certifications", None) or []:
        parts.append(f"{getattr(c, 'key', '')} {getattr(c, 'value', '')}")
    return " ".join(parts).lower()


def _req_tokens(requirement: str) -> list[str]:
    import re as _re

    found = _re.findall(r"[α-ωά-ώa-z]{5,}", (requirement or "").lower())
    out: list[str] = []
    for tok in found:
        if tok not in _REQ_STOPWORDS and tok not in out:
            out.append(tok)
        if len(out) >= 15:
            break
    return out


# Headers/noise που το extraction περνά ως «απαίτηση» (π.χ. «[PAGE 1]
# ΑΝΑΡΤΗΤΕΑ ΣΤΟ ΚΗΜΔΗΣ Λάρισα…») — δεν είναι απαιτήσεις, δεν γεμίζουν κάρτες.
_JUNK_REQUIREMENT_MARKERS = (
    "[page", "αναρτητέα", "αναρτητεα", "κημοησ", "κημοης",
    "προς ανάρτηση", "λάρισα ", "αναρτηθεί στο",
)


def _is_junk_requirement(text: str) -> bool:
    low = " ".join(str(text or "").split()).lower()
    if len(low) < 6 or low.startswith("[page"):
        return True
    return any(marker in low for marker in _JUNK_REQUIREMENT_MARKERS)


def _knowledge_doc_matches(
    requirement: str, docs: list[Any] | None, hint: str | None,
) -> Any | None:
    """Deterministic match απαίτησης ↔ ανεβασμένου εγγράφου Knowledge.

    Κριτήρια: ίδιος τύπος εγγράφου (hint) + 1+ λέξεις-κλειδιά, ή 2+ λέξεις
    χωρίς type hint. Συντηρητικό — μόνο τεκμηριωμένη αντιστοίχιση.
    """
    if not docs:
        return None
    tokens = _req_tokens(requirement)
    if not tokens:
        return None
    best: Any | None = None
    best_hits = 0
    for doc in docs:
        hay = _doc_haystack(doc)
        hits = sum(1 for t in tokens if t in hay)
        doc_type = getattr(doc, "document_type", None)
        type_ok = hint is not None and doc_type == hint
        if (type_ok and hits >= 1) or hits >= 2:
            if hits > best_hits:
                best, best_hits = doc, hits
    return best


def _document_row_from_capabilities(
    requirement: str, capabilities: dict[str, Any] | None, *,
    mandatory: bool = True, has_service: bool = False,
    knowledge_docs: list[Any] | None = None, base_url: str = "",
) -> dict[str, Any] | None:
    """Deterministic έλεγχος document-requirement vs δηλωμένων πιστοποιητικών
    ΚΑΙ ανεβασμένων εγγράφων Knowledge (ασφαλιστήρια, εγγυητικές, ισολογισμοί,
    βεβαιώσεις, μεθοδολογίες…).

    Για ΥΠΗΡΕΣΙΕΣ (has_service): μη δηλωμένο = ΑΤΕΚΜΗΡΙΩΤΟ (needs_review),
    ΟΧΙ missing — με ρητό «τι λείπει» + link /knowledge.
    """
    from backend.core.qualification import certs_in_text

    wanted = certs_in_text(requirement)
    if not wanted:
        # Μη-πιστοποιητικές απαιτήσεις: deterministic match με Knowledge docs
        # (π.χ. «ασφαλιστήριο αστικής ευθύνης» ↔ uploaded insurance doc).
        hint = _required_doc_type_hint(requirement)
        matched_doc = _knowledge_doc_matches(requirement, knowledge_docs, hint)
        if matched_doc is not None:
            fname = getattr(matched_doc, "filename", "") or "έγγραφο"
            summary = (getattr(matched_doc, "summary_gr", "") or "")[:220]
            return {
                "status": "met",
                "confidence": 0.75,
                "evidence": [{
                    "sku": "COMPANY",
                    "product_name": "Knowledge Base",
                    "quote": f"{fname}: {summary}".strip(": "),
                    "fact_key": "knowledge_document",
                    "fact_value": fname,
                    "confidence": 0.75,
                }],
                "gap": None,
                "action": None,
                "risk_level": "low",
            }
        if hint is None:
            return None  # δεν είναι doc-type απαίτηση που ξέρουμε να κρίνουμε
        label = _DOC_TYPE_LABELS_GR.get(hint, "δικαιολογητικό/έγγραφο φακέλου")
        req_name = requirement.split(":")[0].strip()[:90]
        link = f"{base_url.rstrip('/')}/knowledge" if base_url else "/knowledge"
        return {
            "status": "needs_review",
            "confidence": 0.4,
            "evidence": [],
            "gap": f"ΑΤΕΚΜΗΡΙΩΤΟ: λείπει «{req_name}» ({label}) — δεν βρέθηκε στα έγγραφά σου.",
            "action": (
                f"Ανέβασε «{req_name}» ({label}) στο Knowledge Base → {link} "
                "— μόλις ανέβει, το Compliance Matrix το συνδέει αυτόματα."
            ),
            "risk_level": "medium",
        }

    covered = wanted & _user_cert_labels(capabilities)
    labels = " · ".join(sorted(wanted))
    if covered:
        cert_names = " · ".join(sorted(covered))
        return {
            "status": "met",
            "confidence": 0.85,
            "evidence": [{
                "sku": "COMPANY",
                "product_name": "Εταιρικό προφίλ ικανοτήτων",
                "quote": f"Δηλωμένο πιστοποιητικό: {cert_names} (/capabilities)",
                "fact_key": "certification",
                "fact_value": cert_names,
                "confidence": 0.85,
            }],
            "gap": None,
            "action": None,
            "risk_level": "low",
        }
    # Μη καλυμμένο πιστοποιητικό: πρώτα ψάξε ανέβασμένο έγγραφο (ISO κ.λπ.)
    matched_doc = _knowledge_doc_matches(requirement, knowledge_docs, "certificate")
    if matched_doc is not None:
        fname = getattr(matched_doc, "filename", "") or "έγγραφο"
        summary = (getattr(matched_doc, "summary_gr", "") or "")[:220]
        return {
            "status": "met",
            "confidence": 0.7,
            "evidence": [{
                "sku": "COMPANY",
                "product_name": "Knowledge Base",
                "quote": f"{fname}: {summary}".strip(": "),
                "fact_key": "certification_document",
                "fact_value": fname,
                "confidence": 0.7,
            }],
            "gap": None,
            "action": None,
            "risk_level": "low",
        }
    link = f"{base_url.rstrip('/')}/knowledge" if base_url else "/knowledge"
    if not mandatory or has_service:
        reason = (
            "Το τεύχος αναφέρει «{0}» χωρίς να είναι ρητά υποχρεωτικό.".format(labels)
            if not mandatory else
            "Η διακήρυξη ζητά «{0}» — δεν έχει δηλωθεί στο /capabilities ούτε "
            "ανέβει σχετικό έγγραφο, άρα παραμένει ΑΤΕΚΜΗΡΙΩΤΟ, όχι απόρριψη.".format(labels)
        )
        return {
            "status": "needs_review",
            "confidence": 0.5,
            "evidence": [],
            "gap": reason,
            "action": (
                f"Δήλωσε «{labels}» στο /capabilities ή ανέβασε το σχετικό "
                f"πιστοποιητικό/έγγραφο στο Knowledge Base → {link}."
            ),
            "risk_level": "medium",
        }
    return {
        "status": "missing",
        "confidence": 0.8,
        "evidence": [],
        "gap": f"Η διακήρυξη ζητά «{labels}» και δεν είναι δηλωμένο στο προφίλ ικανοτήτων.",
        "action": (
            f"Ανέβασε το πιστοποιητικό «{labels}» στο Knowledge Base → {link} "
            "(ή δήλωσέ το στο /capabilities)."
        ),
        "risk_level": "high",
    }


def _build_no_evidence_payload(
    tender: Tender,
    products_by_id: dict[str, CatalogProduct],
    docs: list[ProductKnowledgeDocument],
    analyzer_payload: dict[str, Any],
    capabilities: dict[str, Any] | None = None,
) -> ComplianceMatrixPayload:
    rows: list[dict[str, Any]] = []
    has_service = any(getattr(p, "kind", "product") == "service" for p in products_by_id.values())
    extracted_items = analyzer_payload.get("extracted_items") or tender.items or []
    for item in extracted_items[:20]:
        if isinstance(item, dict):
            description = item.get("description") or item.get("tender_item_description") or tender.title
            requirement = item.get("technical_specs") or description
        else:
            description = item.description
            requirement = item.description
        if _is_junk_requirement(requirement):
            continue
        if has_service:
            gap = "Δεν υπάρχει αυτόματο evidence για την υπηρεσία — χρειάζεται τεκμηρίωση προσφοράς."
            action = "Συμπλήρωσε το προφίλ ικανοτήτων (/capabilities) με έργα αναφοράς/μεθοδολογία."
        else:
            gap = "Δεν υπάρχει συνδεδεμένο Product Knowledge evidence για απόδειξη συμμόρφωσης."
            action = "Ανέβασε datasheet/πιστοποιητικό προϊόντος στο Knowledge Base και σύνδεσέ το με το σωστό SKU."
        rows.append({
            "tender_item_description": description,
            "requirement": requirement,
            "requirement_type": "technical",
            "sku": None,
            "product_name": None,
            # Ατεκμηρίωτο ≠ missing: δεν τιμωρούμε το score για έλλειψη
            # evidence — παραμένει προς ανθρώπινο έλεγχο.
            "status": "needs_review",
            "confidence": 0.3,
            "evidence": [],
            "gap": gap,
            "action": action,
            "risk_level": "medium",
        })
    # Document requirements: deterministic έλεγχος ΜΟΝΟ για ό,τι ζητά ρητά
    # η διακήρυξη (πιστοποιητικά ISO/GDPR/CE…) — βλ. _document_row_from_capabilities.
    for doc in (analyzer_payload.get("required_documents") or [])[:10]:
        name = doc.get("name") or ""
        notes = doc.get("notes") or ""
        requirement = f"{name}: {notes}" if notes else name
        if not requirement:
            continue
        row: dict[str, Any] = {
            "tender_item_description": tender.title,
            "requirement": requirement,
            "requirement_type": "document",
            "sku": None,
            "product_name": None,
        }
        cap_row = _document_row_from_capabilities(
            requirement, capabilities, mandatory=bool(doc.get("mandatory", True)),
            has_service=has_service,
            knowledge_docs=docs, base_url=get_settings().public_base_url,
        )
        if cap_row is not None:
            rows.append({**row, **cap_row})
            continue
        link = f"{get_settings().public_base_url.rstrip('/')}/knowledge"
        rows.append({
            **row,
            "status": "needs_review",
            "confidence": 0.4,
            "evidence": [],
            "gap": f"ΑΤΕΚΜΗΡΙΩΤΟ: το δικαιολογητικό «{requirement[:70]}» ως φάκελος προσφοράς.",
            "action": (
                f"Ανέβασε «{requirement[:70]}» στο Knowledge Base → {link} "
                "— μόλις ανέβει, το Compliance Matrix το συνδέει αυτόματα."
            ),
            "risk_level": "medium",
        })
    # Εγγυητικές/εγγυήσεις: πραγματικές υποχρεώσεις του έργου (γνωστές από
    # την ανάλυση) — τις εμφανίζουμε με ποσό/ποσοστό, δεν ρίχνουν score.
    _guarantee_labels = {
        "participation": "Εγγυητική συμμετοχής",
        "performance": "Εγγυητική καλής εκτέλεσης",
        "advance_payment": "Εγγυητική προκαταβολής",
        "other": "Εγγύηση/εγγυητική",
    }
    for guarantee in (analyzer_payload.get("guarantees") or [])[:6]:
        label = _guarantee_labels.get(guarantee.get("kind") or "other", "Εγγύηση/εγγυητική")
        parts: list[str] = []
        if guarantee.get("percentage") is not None:
            parts.append(f"{guarantee['percentage']}%")
        if guarantee.get("amount_eur") is not None:
            parts.append(f"{guarantee['amount_eur']:,.0f} €".replace(",", "."))
        if guarantee.get("duration_months"):
            parts.append(f"{guarantee['duration_months']} μήνες")
        detail = " · ".join(parts)
        rows.append({
            "tender_item_description": tender.title,
            "requirement": f"{label} ({detail})" if detail else label,
            "requirement_type": "document",
            "sku": None,
            "product_name": None,
            "status": "needs_review",
            "confidence": 0.5,
            "evidence": [],
            "gap": "Υποχρέωση του έργου — δεν αξιολογείται αυτόματα.",
            "action": "Έκδοση/προσκόμιση εγγυητικής σύμφωνα με τους όρους του έργου.",
            "risk_level": "medium",
        })
    total = len(rows)
    met = sum(1 for r in rows if r["status"] == "met")
    missing = sum(1 for r in rows if r["status"] == "missing")
    needs_review = sum(1 for r in rows if r["status"] == "needs_review")
    _attach_tender_citations(rows, tender.id)
    coverage = round((met + 0.2 * needs_review) / total, 3) if total else 0.0
    actions: list[str] = []
    if has_service:
        actions.append("Συμπλήρωσε το /capabilities (έργα αναφοράς/μεθοδολογία) — δεν απαιτούνται πιστοποιητικά αν δεν τα ζητά το έργο.")
    else:
        actions.extend([
            "Ανέβασε datasheets/πιστοποιητικά στο Knowledge Base.",
            "Έλεγξε manual linking για όσα PDFs δεν συνδέθηκαν αυτόματα σε SKU.",
        ])
    if any("Εγγυητική" in r["requirement"] for r in rows):
        actions.append("Προετοίμασε τις εγγυητικές που ζητά το έργο.")
    return ComplianceMatrixPayload.model_validate({
        "summary_gr": (
            "Ο έλεγχος βασίζεται ΜΟΝΟ στις απαιτήσεις του έργου: ό,τι ζητά ρητά η "
            "διακήρυξη ελέγχεται, ό,τι δεν τεκμηριώνεται αυτόματα παραμένει προς "
            "έλεγχο — ατεκμηρίωτο ≠ απόρριψη."
            if has_service else
            "Δεν υπάρχει αρκετό συνδεδεμένο evidence από product PDFs για αυτόματη τεκμηρίωση συμμόρφωσης — η συμμόρφωση παραμένει ατεκμηρίωτη, όχι απορριπτέα."
        ),
        "overall_status": "blocked" if missing >= 2 else "needs_review",
        "coverage_score": coverage,
        "requirements_total": total,
        "requirements_met": met,
        "requirements_partial": 0,
        "requirements_missing": missing,
        "requirements_needing_review": needs_review,
        "evidence_documents_analyzed": len(docs),
        "product_coverage": _coverage_without_llm(products_by_id, docs),
        "rows": rows,
        "gaps": [{
            "severity": "warning",
            "description": (
                "Evidence gap: δεν υπάρχει αυτόματο evidence για τις υπηρεσίες — η συμμόρφωση παραμένει προς έλεγχο, όχι αρνητική."
                if has_service else
                "Evidence gap: λείπει τεκμηρίωση Product Knowledge για τα matched SKUs — η συμμόρφωση είναι ατεκμηρίωτη, όχι αρνητική."
            ),
            "mitigation": (
                "Συμπλήρωσε το /capabilities με έργα αναφοράς/μεθοδολογία και ξανατρέξε το Compliance Matrix."
                if has_service else
                "Ανέβασε product datasheets/certificates και τρέξε ξανά το Compliance Matrix."
            ),
        }],
        "recommended_actions": [
            *actions,
            "Ξανατρέξε το Auto Compliance Matrix μετά το enrichment.",
        ],
    })


def _standard_tokens(text: str) -> list[str]:
    patterns = [
        r"\bBS\s*EN\s*\d+(?::\d+)?\b",
        r"\bEN\s*\d+(?:[-:]\d+)?\b",
        r"\bASTM\s*[A-Z]\s*\d+\b",
        r"\bISO\s*\d+(?:[-:]\d+)?\b",
        r"\bCE\b",
    ]
    found: list[str] = []
    for pattern in patterns:
        found.extend(re.findall(pattern, text, flags=re.I))
    normalized: list[str] = []
    seen: set[str] = set()
    for token in found:
        key = re.sub(r"\s+", " ", token.upper()).strip()
        if key not in seen:
            seen.add(key)
            normalized.append(key)
    return normalized


def _flatten_evidence(product_evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    for bundle in product_evidence:
        for fact in bundle.get("evidence_facts") or []:
            quotes = fact.get("evidence") or []
            quote_text = " ".join(str(ev.get("quote") or "") for ev in quotes)
            haystack = " ".join([
                str(fact.get("fact_key") or ""),
                str(fact.get("fact_value") or ""),
                quote_text,
            ]).casefold()
            flat.append({**fact, "_haystack": haystack})
    return flat


def _evidence_ref(fact: dict[str, Any]) -> dict[str, Any]:
    refs = fact.get("evidence") or []
    ref = refs[0] if refs else {}
    quote = ref.get("quote") or f"{fact.get('fact_key')}: {fact.get('fact_value')}"
    return {
        "sku": fact.get("sku") or "",
        "product_name": fact.get("product_name") or "",
        "document_id": fact.get("document_id") or ref.get("document_id"),
        "filename": fact.get("filename") or ref.get("filename"),
        "page_number": ref.get("page_number"),
        "fact_key": fact.get("fact_key"),
        "fact_value": fact.get("fact_value"),
        "quote": quote,
        "confidence": fact.get("confidence") or ref.get("confidence") or 0.0,
    }


def _find_fact(flat: list[dict[str, Any]], *needles: str) -> dict[str, Any] | None:
    lowered = [needle.casefold() for needle in needles if needle]
    for fact in flat:
        haystack = fact.get("_haystack") or ""
        if all(needle in haystack for needle in lowered):
            return fact
    return None


def _score_requirement(
    requirement: str,
    flat: list[dict[str, Any]],
) -> tuple[str, float, list[dict[str, Any]], str | None, str | None, str]:
    text = requirement.casefold()
    standards = _standard_tokens(requirement)
    evidence: list[dict[str, Any]] = []

    if standards:
        exact_matches: list[dict[str, Any]] = []
        for standard in standards:
            standard_key = standard.casefold()
            if standard == "CE":
                fact = next(
                    (f for f in flat if re.search(r"\bce\b", f.get("_haystack") or "", flags=re.I)),
                    None,
                )
            else:
                fact = next((f for f in flat if standard_key in (f.get("_haystack") or "")), None)
            if fact:
                exact_matches.append(fact)
        if exact_matches:
            evidence = [_evidence_ref(fact) for fact in exact_matches[:3]]
            has_or = " ή " in text or " or " in text
            exact_count = len({(ev.get("fact_key"), ev.get("fact_value")) for ev in evidence})
            if has_or or exact_count >= len(standards):
                return "met", 0.9, evidence, None, None, "low"
            return (
                "partial",
                0.65,
                evidence,
                "Καλύπτονται ορισμένα, αλλά όχι όλα τα αναφερόμενα πρότυπα.",
                "Έλεγξε αν τα υπόλοιπα πρότυπα υπάρχουν σε άλλο certificate ή declaration.",
                "medium",
            )
        if any(word in text for word in ("χημ", "chemical", "διαπερα")):
            chemical_fact = _find_fact(flat, "astm f739") or _find_fact(flat, "en 16523") or _find_fact(flat, "astm d6978")
            if chemical_fact:
                return (
                    "partial",
                    0.58,
                    [_evidence_ref(chemical_fact)],
                    "Υπάρχει σχετική χημική δοκιμή, αλλά όχι ακριβής αναφορά στο ζητούμενο πρότυπο.",
                    "Ζήτησε EN 374 declaration/certificate ή πλήρη chemical resistance table.",
                    "medium",
                )
        return (
            "missing",
            0.2,
            [],
            "Δεν βρέθηκε explicit evidence για το ζητούμενο πρότυπο/σήμανση.",
            "Ανέβασε certificate/declaration που αναφέρει ρητά: " + ", ".join(standards),
            "high",
        )

    if "πούδρα" in text or "powder" in text:
        fact = _find_fact(flat, "powder-free") or _find_fact(flat, "powder content")
        if fact:
            return "met", 0.9, [_evidence_ref(fact)], None, None, "low"

    if "υλικό" in text or "material" in text:
        fact = _find_fact(flat, "material")
        if fact:
            return "met", 0.86, [_evidence_ref(fact)], None, None, "low"

    if "συσκευ" in text or "pack" in text:
        fact = _find_fact(flat, "packaging")
        if fact:
            evidence_facts = [fact]
            material_requested = "υλικ" in text or "material" in text
            material_fact = _find_fact(flat, "material") if material_requested else None
            if material_fact:
                evidence_facts.append(material_fact)
            packaging_matches = "50 pairs" in (fact.get("_haystack") or "") and "100" in text
            status = "met" if packaging_matches and (not material_requested or material_fact) else "partial"
            gap = None if status == "met" else "Υπάρχει packaging evidence, αλλά χρειάζεται έλεγχος αντιστοίχισης με τη ζητούμενη συσκευασία."
            action = None if status == "met" else "Επιβεβαίωσε αριθμό τεμαχίων ανά κουτί στην τεχνική προσφορά."
            return status, 0.84, [_evidence_ref(ev_fact) for ev_fact in evidence_facts], gap, action, "low" if status == "met" else "medium"

    if "λήξ" in text or "expiry" in text or "shelf" in text or "παραγωγ" in text:
        fact = _find_fact(flat, "shelf life")
        if fact:
            return (
                "partial",
                0.55,
                [_evidence_ref(fact)],
                "Υπάρχει shelf-life evidence, αλλά όχι ρητή απόδειξη ότι η συσκευασία αναγράφει ημερομηνία παραγωγής/λήξης.",
                "Χρειάζεται φωτογραφία/label ή IFU που δείχνει τα υποχρεωτικά markings.",
                "medium",
            )

    if "διαπερα" in text or "υγρά" in text or "holes" in text:
        fact = _find_fact(flat, "freedom from holes") or _find_fact(flat, "aql")
        if fact:
            return (
                "partial",
                0.62,
                [_evidence_ref(fact)],
                "Το evidence αφορά freedom from holes/AQL, όχι πλήρη τεκμηρίωση αδιαπερατότητας από υγρά.",
                "Συμπλήρωσε με chemical/liquid permeation certificate αν ζητηθεί.",
                "medium",
            )

    return (
        "needs_review",
        0.35,
        [],
        "Δεν βρέθηκε μηχανική αντιστοίχιση σε υπάρχον evidence.",
        "Έλεγξε τη συγκεκριμένη απαίτηση χειροκίνητα ή εμπλούτισε το Knowledge Base με σχετικό PDF.",
        "medium",
    )


def _requirement_rows_from_analyzer(
    analyzer_payload: dict[str, Any],
    tender: Tender,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    items = analyzer_payload.get("extracted_items") or [item.model_dump(mode="json") for item in tender.items]
    for item in items[:12]:
        description = item.get("description") or item.get("tender_item_description") or tender.title
        specs = item.get("technical_specs") or description
        clauses = [part.strip(" .") for part in re.split(r",|;|\n", specs) if len(part.strip()) > 8]
        if not clauses:
            clauses = [specs]
        for clause in clauses[:14]:
            if _is_junk_requirement(clause):
                continue
            rows.append({
                "tender_item_description": description,
                "requirement": clause,
                "requirement_type": "technical",
            })
    for doc in (analyzer_payload.get("required_documents") or [])[:10]:
        name = doc.get("name") or "Απαιτούμενο δικαιολογητικό"
        notes = doc.get("notes") or ""
        rows.append({
            "tender_item_description": tender.title,
            "requirement": f"{name}: {notes}" if notes else name,
            "requirement_type": "document",
            "mandatory": bool(doc.get("mandatory", True)),
        })
    return rows


def _build_deterministic_matrix_payload(
    tender: Tender,
    analyzer_payload: dict[str, Any],
    products_by_id: dict[str, CatalogProduct],
    docs: list[ProductKnowledgeDocument],
    product_evidence: list[dict[str, Any]],
    capabilities: dict[str, Any] | None = None,
) -> ComplianceMatrixPayload:
    flat = _flatten_evidence(product_evidence)
    primary_product = next(iter(products_by_id.values()), None)
    has_service = any(getattr(p, "kind", "product") == "service" for p in products_by_id.values())
    rows: list[dict[str, Any]] = []
    for req in _requirement_rows_from_analyzer(analyzer_payload, tender):
        if req["requirement_type"] == "document":
            cap_row = _document_row_from_capabilities(
                req["requirement"], capabilities, mandatory=bool(req.get("mandatory", True)),
                has_service=has_service,
                knowledge_docs=docs, base_url=get_settings().public_base_url,
            )
            if cap_row is not None:
                rows.append({
                    **req,
                    "sku": None,
                    "product_name": None,
                    **cap_row,
                })
                continue
            link = f"{get_settings().public_base_url.rstrip('/')}/knowledge"
            rows.append({
                **req,
                "sku": None,
                "product_name": None,
                "status": "needs_review",
                "confidence": 0.4,
                "evidence": [],
                "gap": f"ΑΤΕΚΜΗΡΙΩΤΟ: «{req['requirement'][:70]}» ως φάκελος προσφοράς.",
                "action": (
                    f"Ανέβασε «{req['requirement'][:70]}» στο Knowledge Base → {link} "
                    "— μόλις ανέβει, το Compliance Matrix το συνδέει αυτόματα."
                ),
                "risk_level": "medium",
            })
            continue
        status, confidence, evidence, gap, action, risk = _score_requirement(req["requirement"], flat)
        sku = evidence[0].get("sku") if evidence else (primary_product.sku if primary_product else None)
        product_name = evidence[0].get("product_name") if evidence else (primary_product.name if primary_product else None)
        rows.append({
            **req,
            "sku": sku,
            "product_name": product_name,
            "status": status,
            "confidence": confidence,
            "evidence": evidence,
            "gap": gap,
            "action": action,
            "risk_level": risk,
        })

    counts = {status: sum(1 for row in rows if row["status"] == status) for status in (
        "met", "partial", "missing", "needs_review", "not_applicable"
    )}
    total = len(rows)
    coverage_score = 0.0 if total == 0 else round(
        (counts["met"] + 0.5 * counts["partial"] + 0.2 * counts["needs_review"]) / total,
        3,
    )
    killer_clauses = analyzer_payload.get("killer_clauses") or []
    has_blocker = any(clause.get("severity") == "blocker" for clause in killer_clauses)
    if has_blocker or counts["missing"] > 0:
        overall_status = "blocked" if has_blocker or counts["missing"] >= 2 else "needs_review"
    elif counts["partial"] or counts["needs_review"]:
        overall_status = "needs_review"
    else:
        overall_status = "ready"

    gaps: list[dict[str, Any]] = []
    for clause in killer_clauses:
        gaps.append({
            "severity": clause.get("severity") or "warning",
            "description": clause.get("description") or "Όρος διακήρυξης που χρειάζεται έλεγχο.",
            "mitigation": clause.get("recommendation"),
        })
    for row in rows:
        if row["status"] in {"missing", "partial"} and row.get("gap"):
            gaps.append({
                "severity": "blocker" if row["status"] == "missing" else "warning",
                "description": row["gap"],
                "mitigation": row.get("action"),
            })

    actions = []
    for row in rows:
        action = row.get("action")
        if action and action not in actions:
            actions.append(action)
    if has_blocker:
        actions.insert(0, "Επιβεβαίωσε πρώτα αν η εταιρεία είχε συμμετάσχει στην προηγούμενη έρευνα αγοράς, γιατί ο analyzer βρήκε blocker όρο συμμετοχής.")

    payload = {
        "summary_gr": (
            f"Αναλύθηκαν {total} απαιτήσεις με {len(docs)} συνδεδεμένο/α product PDF. "
            f"Καλύπτονται πλήρως {counts['met']}, μερικώς {counts['partial']}, "
            f"λείπουν {counts['missing']} και χρειάζονται έλεγχο {counts['needs_review']}."
        ),
        "overall_status": overall_status,
        "coverage_score": coverage_score,
        "requirements_total": total,
        "requirements_met": counts["met"],
        "requirements_partial": counts["partial"],
        "requirements_missing": counts["missing"],
        "requirements_needing_review": counts["needs_review"],
        "evidence_documents_analyzed": len(docs),
        "product_coverage": _coverage_without_llm(products_by_id, docs),
        "rows": rows,
        "gaps": gaps[:30],
        "recommended_actions": actions[:12],
    }
    return ComplianceMatrixPayload.model_validate(payload)


def _build_evidence_catalog(product_evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    counter = 1
    for fact in _flatten_evidence(product_evidence):
        ref = _evidence_ref(fact)
        quote = ref.get("quote") or ""
        key = (
            ref.get("sku") or "",
            ref.get("filename") or "",
            str(ref.get("page_number") or ""),
            quote,
        )
        if not quote or key in seen:
            continue
        seen.add(key)
        haystack = " ".join([
            str(ref.get("fact_key") or ""),
            str(ref.get("fact_value") or ""),
            quote,
        ]).casefold()
        catalog.append({
            "evidence_id": f"E{counter:04d}",
            "ref": ref,
            "haystack": haystack,
            "fact_key": ref.get("fact_key"),
            "fact_value": ref.get("fact_value"),
            "sku": ref.get("sku"),
            "product_name": ref.get("product_name"),
            "filename": ref.get("filename"),
            "page_number": ref.get("page_number"),
            "quote": quote,
            "confidence": ref.get("confidence") or 0.0,
        })
        counter += 1
    return catalog


def _term_hits(requirement: str, haystack: str) -> int:
    text = requirement.casefold()
    hits = 0
    standards = _standard_tokens(requirement)
    for standard in standards:
        if standard == "CE":
            if re.search(r"\bce\b", haystack, flags=re.I):
                hits += 4
        elif standard.casefold() in haystack:
            hits += 4
    buckets = [
        (("πούδρα", "powder"), ("powder", "powder-free")),
        (("συσκευ", "pack"), ("packaging", "pairs per box", "carton")),
        (("υλικ", "material"), ("material", "neoprene", "latex")),
        (("λήξ", "expiry", "shelf", "παραγωγ"), ("shelf life", "expiry", "date")),
        (("διαπερα", "υγρά", "holes", "χημ", "chemical"), ("holes", "aql", "chemical", "astm d6978", "astm f739", "en 16523")),
        (("στείρ", "sterile"), ("sterile",)),
    ]
    for req_terms, ev_terms in buckets:
        if any(term in text for term in req_terms) and any(term in haystack for term in ev_terms):
            hits += 3
    for word in re.findall(r"[A-Za-zΑ-Ωα-ω0-9]+", text):
        if len(word) >= 5 and word in haystack:
            hits += 1
    return hits


def _select_candidate_evidence(
    requirement: str,
    evidence_catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in evidence_catalog:
        score = _term_hits(requirement, item["haystack"])
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: (pair[0], pair[1].get("confidence") or 0.0), reverse=True)
    selected = [item for _, item in scored[:_MAX_CANDIDATE_EVIDENCE_PER_ROW]]
    if len(selected) < min(4, len(evidence_catalog)):
        selected_ids = {item["evidence_id"] for item in selected}
        for item in evidence_catalog:
            if item["evidence_id"] not in selected_ids:
                selected.append(item)
            if len(selected) >= min(4, len(evidence_catalog)):
                break
    return selected[:_MAX_CANDIDATE_EVIDENCE_PER_ROW]


def _render_judge_input(
    tender: Tender,
    analyzer_payload: dict[str, Any],
    candidate_matrix: ComplianceMatrixPayload,
    evidence_catalog: list[dict[str, Any]],
    indexed_rows: list[tuple[int, Any]] | None = None,
) -> tuple[str, dict[str, set[str]]]:
    allowed_by_requirement: dict[str, set[str]] = {}
    requirements: list[dict[str, Any]] = []
    rows_to_render = indexed_rows or list(enumerate(candidate_matrix.rows[:_MAX_JUDGE_ROWS], 1))
    for index, row in rows_to_render:
        requirement_id = f"R{index:03d}"
        candidates = _select_candidate_evidence(row.requirement, evidence_catalog)
        allowed_by_requirement[requirement_id] = {item["evidence_id"] for item in candidates}
        requirements.append({
            "requirement_id": requirement_id,
            "tender_item_description": row.tender_item_description,
            "requirement": row.requirement,
            "requirement_type": row.requirement_type,
            "candidate_sku": row.sku,
            "candidate_product_name": row.product_name,
            "deterministic_hint": {
                "status": row.status,
                "confidence": row.confidence,
                "gap": row.gap,
                "action": row.action,
            },
            "candidate_evidence": [
                {
                    "evidence_id": item["evidence_id"],
                    "sku": item["sku"],
                    "product_name": item["product_name"],
                    "fact_key": item["fact_key"],
                    "fact_value": item["fact_value"],
                    "filename": item["filename"],
                    "page_number": item["page_number"],
                    "quote": item["quote"],
                }
                for item in candidates
            ],
        })
    payload = {
        "tender": {
            "authority_name": tender.authority_name,
            "title": tender.title,
            "cpv_codes": tender.cpv_codes,
            "estimated_value_eur": tender.estimated_value_eur,
        },
        "tender_analyzer": {
            "summary_gr": analyzer_payload.get("summary_gr"),
            "killer_clauses": analyzer_payload.get("killer_clauses") or [],
            "required_documents": analyzer_payload.get("required_documents") or [],
            "sample_required": analyzer_payload.get("sample_required"),
            "sample_notes": analyzer_payload.get("sample_notes"),
        },
        "requirements": requirements,
    }
    return json.dumps(payload, ensure_ascii=False, indent=1, default=str), allowed_by_requirement


_JUDGE_SYSTEM_PROMPT = """Είσαι senior compliance judge για ελληνικούς δημόσιους διαγωνισμούς.
Κρίνεις απαιτήσεις διακήρυξης ΜΟΝΟ με βάση τα candidate_evidence quotes που παρέχονται.

ΚΑΝΟΝΕΣ ΠΑΡΑΓΩΓΗΣ:
1. Επιστρέφεις ΜΟΝΟ valid JSON object.
2. ΠΟΤΕ μη χρησιμοποιείς quote, σελίδα, πιστοποίηση ή χαρακτηριστικό που δεν υπάρχει στα candidate_evidence.
3. Για κάθε requirement του παρόντος batch πρέπει να επιστρέψεις ακριβώς ένα row με το ίδιο requirement_id.
4. status="met" επιτρέπεται μόνο αν υπάρχει evidence_id που αποδεικνύει ρητά την απαίτηση.
5. status="partial" επιτρέπεται μόνο με evidence_id που σχετίζεται αλλά δεν καλύπτει πλήρως τη διατύπωση.
6. status="missing" όταν λείπει explicit evidence.
7. status="needs_review" για εταιρικά/νομικά/διαδικαστικά δικαιολογητικά ή όταν απαιτείται ανθρώπινη επιβεβαίωση.
8. evidence_ids πρέπει να είναι μόνο IDs από candidate_evidence του ίδιου requirement.
9. Μην είσαι αισιόδοξος. Για δημόσια προσφορά, αν δεν αποδεικνύεται ρητά, δεν είναι met.
10. Για missing και not_applicable το evidence_ids πρέπει να είναι [].
11. gap και action έως 90 χαρακτήρες το καθένα. Μη γράφεις ανάλυση.
12. gap, action και actions ΠΑΝΤΑ στα Ελληνικά.

Χρησιμοποίησε αυτό το compact JSON schema, χωρίς άλλο κείμενο:
{
  "rows": [{
        "id": "R001",
        "s": "met|partial|missing|needs_review|not_applicable",
        "c": 0.0,
        "e": ["E0001"],
        "g": "string|null",
        "a": "string|null",
        "r": "low|medium|high"
  }],
    "actions": ["string"]
}
"""


def _overall_from_rows(rows: list[dict[str, Any]], analyzer_payload: dict[str, Any]) -> str:
    has_blocker = any(
        clause.get("severity") == "blocker"
        for clause in (analyzer_payload.get("killer_clauses") or [])
    )
    missing = sum(1 for row in rows if row["status"] == "missing")
    needs_review = sum(1 for row in rows if row["status"] == "needs_review")
    partial = sum(1 for row in rows if row["status"] == "partial")
    if has_blocker or missing:
        return "blocked"
    if needs_review or partial:
        return "needs_review"
    return "ready"


def _coverage_from_rows(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    weights = {"met": 1.0, "partial": 0.5, "needs_review": 0.2, "not_applicable": 1.0, "missing": 0.0}
    return round(sum(weights.get(row["status"], 0.0) for row in rows) / len(rows), 3)


def _build_gaps_and_actions(
    rows: list[dict[str, Any]],
    analyzer_payload: dict[str, Any],
    recommended_actions: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    gaps: list[dict[str, Any]] = []
    actions: list[str] = []
    for clause in analyzer_payload.get("killer_clauses") or []:
        gaps.append({
            "severity": clause.get("severity") or "warning",
            "description": clause.get("description") or "Όρος διακήρυξης που χρειάζεται έλεγχο.",
            "mitigation": clause.get("recommendation"),
        })
        if clause.get("recommendation"):
            actions.append(clause["recommendation"])
    for row in rows:
        if row["status"] in {"missing", "partial", "needs_review"} and row.get("gap"):
            gaps.append({
                "severity": "blocker" if row["status"] == "missing" else "warning",
                "description": row["gap"],
                "mitigation": row.get("action"),
            })
        if row.get("action"):
            actions.append(row["action"])
    actions.extend(recommended_actions)
    deduped: list[str] = []
    seen: set[str] = set()
    for action in actions:
        key = " ".join((action or "").split()).casefold()
        if key and key not in seen:
            seen.add(key)
            deduped.append(action)
    return gaps[:40], deduped[:16]


def _attach_tender_citations(rows: list[dict[str, Any]], tender_id: Any) -> None:
    """RAG grounding: σελίδα + απόσπασμα τεύχους ανά απαίτηση (best effort)."""
    if not rows or tender_id is None:
        return
    try:
        from backend.core.documents.tender_fulltext import cite_requirements

        citations = cite_requirements(
            str(tender_id), [str(r.get("requirement") or "") for r in rows]
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("compliance: tender citation grounding failed: {}", exc)
        return
    attached = 0
    for row, citation in zip(rows, citations, strict=False):
        if citation and citation.get("snippet"):
            row["tender_page"] = citation.get("page")
            row["tender_clause"] = citation.get("snippet")
            attached += 1
    if attached:
        logger.info(
            "compliance: tender citations attached to {}/{} rows", attached, len(rows)
        )


def _matrix_from_judge(
    *,
    judge: _JudgePayload,
    candidate_matrix: ComplianceMatrixPayload,
    analyzer_payload: dict[str, Any],
    evidence_by_id: dict[str, dict[str, Any]],
    allowed_by_requirement: dict[str, set[str]],
    model_name: str,
    tender_id: Any = None,
) -> ComplianceMatrixPayload:
    judge_rows = {row.requirement_id: row for row in judge.rows}
    if len(judge_rows) != len(judge.rows):
        raise ValueError("LLM judge returned duplicate requirement_id rows")
    final_rows: list[dict[str, Any]] = []
    for index, base_row in enumerate(candidate_matrix.rows[:_MAX_JUDGE_ROWS], 1):
        requirement_id = f"R{index:03d}"
        judge_row = judge_rows.get(requirement_id)
        if not judge_row:
            raise ValueError(f"LLM judge omitted {requirement_id}")
        status = _normalize_status(judge_row.status)
        risk = _normalize_risk(judge_row.risk_level)
        allowed = allowed_by_requirement.get(requirement_id, set())
        refs = []
        for evidence_id in judge_row.evidence_ids:
            if evidence_id not in allowed:
                raise ValueError(f"LLM judge cited invalid evidence_id {evidence_id} for {requirement_id}")
            item = evidence_by_id.get(evidence_id)
            if not item:
                raise ValueError(f"LLM judge cited unknown evidence_id {evidence_id}")
            refs.append(item["ref"])
        if status in {"met", "partial"} and not refs:
            raise ValueError(f"LLM judge marked {requirement_id} as {status} without evidence")
        if status in {"missing", "not_applicable"} and refs:
            raise ValueError(f"LLM judge attached evidence to {status} row {requirement_id}")
        sku = refs[0].get("sku") if refs else base_row.sku
        product_name = refs[0].get("product_name") if refs else base_row.product_name
        final_rows.append({
            "tender_item_description": base_row.tender_item_description,
            "requirement": base_row.requirement,
            "requirement_type": base_row.requirement_type,
            "sku": sku,
            "product_name": product_name,
            "status": status,
            "confidence": judge_row.confidence,
            "evidence": refs,
            "gap": judge_row.gap,
            "action": judge_row.action,
            "risk_level": risk,
        })
    _attach_tender_citations(final_rows, tender_id)
    counts = {status: sum(1 for row in final_rows if row["status"] == status) for status in (
        "met", "partial", "missing", "needs_review", "not_applicable"
    )}
    gaps, actions = _build_gaps_and_actions(final_rows, analyzer_payload, judge.recommended_actions)
    summary_gr = judge.summary_gr or (
        f"Ο evidence-locked LLM judge ανέλυσε {len(final_rows)} απαιτήσεις με "
        f"{candidate_matrix.evidence_documents_analyzed} συνδεδεμένο/α product PDF: "
        f"{counts['met']} καλύπτονται πλήρως, {counts['partial']} μερικώς, "
        f"{counts['missing']} δεν τεκμηριώνονται και {counts['needs_review']} χρειάζονται έλεγχο."
    )
    payload = {
        "summary_gr": summary_gr,
        "overall_status": _overall_from_rows(final_rows, analyzer_payload),
        "coverage_score": _coverage_from_rows(final_rows),
        "requirements_total": len(final_rows),
        "requirements_met": counts["met"],
        "requirements_partial": counts["partial"],
        "requirements_missing": counts["missing"],
        "requirements_needing_review": counts["needs_review"],
        "evidence_documents_analyzed": candidate_matrix.evidence_documents_analyzed,
        "product_coverage": [item.model_dump(mode="json") for item in candidate_matrix.product_coverage],
        "rows": final_rows,
        "gaps": gaps,
        "recommended_actions": actions,
        "judge_model": model_name,
        "evidence_lock_passed": True,
        "validation_notes": [
            "LLM judge citations validated against backend evidence_id allowlist.",
            "All quotes are mapped from Product Knowledge evidence, not generated by the model.",
            "Procedural document requirements are marked needs_review because product datasheets cannot prove file readiness.",
        ],
    }
    return ComplianceMatrixPayload.model_validate(payload)


async def _judge_matrix_with_llm(
    *,
    tender: Tender,
    analyzer_payload: dict[str, Any],
    candidate_matrix: ComplianceMatrixPayload,
    evidence_catalog: list[dict[str, Any]],
    capabilities: dict[str, Any] | None = None,
    has_service: bool = False,
) -> tuple[ComplianceMatrixPayload, TokenUsage]:
    settings = get_settings()
    model_name = settings.llm_model_reasoner
    evidence_by_id = {item["evidence_id"]: item for item in evidence_catalog}
    all_indexed_rows = list(enumerate(candidate_matrix.rows[:_MAX_JUDGE_ROWS], 1))
    llm_indexed_rows: list[tuple[int, Any]] = []
    allowed_by_requirement: dict[str, set[str]] = {}
    judge_rows: list[_JudgeRow] = []
    recommended_actions: list[str] = []
    for index, row in all_indexed_rows:
        if row.requirement_type == "document":
            cap_row = _document_row_from_capabilities(
                row.requirement, capabilities, has_service=has_service,
                base_url=get_settings().public_base_url)
            if cap_row is not None:
                judge_rows.append(_JudgeRow(
                    requirement_id=f"R{index:03d}",
                    status=cap_row["status"],
                    confidence=cap_row["confidence"],
                    evidence_ids=[],
                    gap=cap_row.get("gap"),
                    action=cap_row.get("action"),
                    risk_level=cap_row.get("risk_level") or "medium",
                ))
                if cap_row.get("action"):
                    recommended_actions.append(cap_row["action"])
                continue
            judge_rows.append(_JudgeRow(
                requirement_id=f"R{index:03d}",
                status="needs_review",
                confidence=0.4,
                evidence_ids=[],
                gap=f"ΑΤΕΚΜΗΡΙΩΤΟ: «{row.requirement[:70]}» δεν αποδεικνύεται από τα διαθέσιμα έγγραφα.",
                action=(
                    f"Ανέβασε «{row.requirement[:70]}» στο Knowledge Base → "
                    f"{get_settings().public_base_url.rstrip('/')}/knowledge "
                    "— μόλις ανέβει, συνδέεται αυτόματα."
                ),
                risk_level="medium",
            ))
        else:
            llm_indexed_rows.append((index, row))
    total_input_tokens = 0
    total_output_tokens = 0
    client = get_llm_client()
    t0 = time.perf_counter()
    for offset in range(0, len(llm_indexed_rows), _JUDGE_BATCH_SIZE):
        batch_rows = llm_indexed_rows[offset: offset + _JUDGE_BATCH_SIZE]
        rendered_input, batch_allowed = _render_judge_input(
            tender,
            analyzer_payload,
            candidate_matrix,
            evidence_catalog,
            indexed_rows=batch_rows,
        )
        expected_ids = {f"R{index:03d}" for index, _ in batch_rows}
        batch_payload: _JudgePayload | None = None
        last_error: Exception | None = None
        for attempt in range(2):
            raw = ""
            try:
                user_content = rendered_input
                if attempt:
                    user_content = (
                        "Η προηγούμενη απάντηση δεν ήταν valid JSON ή δεν πέρασε validation. "
                        "Επέστρεψε μόνο πλήρες JSON object για ακριβώς αυτά τα requirement_id.\n\n"
                        + rendered_input
                    )
                resp = await client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
                        {"role": "user", "content": user_content},
                    ],
                    temperature=0.0,
                    max_tokens=4096,
                    response_format={"type": "json_object"},
                    # NO_THINKING: το reasoning έτρωγε το budget και το JSON
                    # κοβόταν (finish_reason=length → batch failure).
                    extra_body=NO_THINKING,
                )
                finish_reason = getattr(resp.choices[0], "finish_reason", None)
                usage = resp.usage
                total_input_tokens += getattr(usage, "prompt_tokens", 0) if usage else 0
                total_output_tokens += getattr(usage, "completion_tokens", 0) if usage else 0
                raw = resp.choices[0].message.content or ""
                if finish_reason and finish_reason != "stop":
                    raise ValueError(f"LLM judge finish_reason={finish_reason}")
                parsed = _parse_json_object(raw)
                payload = _coerce_judge_payload(parsed)
                returned_ids = {row.requirement_id for row in payload.rows}
                if returned_ids != expected_ids:
                    raise ValueError(
                        f"LLM judge batch ids mismatch: expected={sorted(expected_ids)} returned={sorted(returned_ids)}"
                    )
                batch_payload = payload
                break
            except Exception as exc:
                raw_hint = ""
                if raw:
                    raw_hint = f" raw_start={raw[:240]!r} raw_end={raw[-240:]!r}"
                last_error = ValueError(f"{exc}{raw_hint}")
                logger.warning(
                    "Compliance LLM judge batch failed [{}] batch={} attempt={}: {}",
                    tender.source_id,
                    offset // _JUDGE_BATCH_SIZE + 1,
                    attempt + 1,
                    last_error,
                )
        if batch_payload is None:
            raise ValueError(f"LLM compliance judge failed validation for batch {offset // _JUDGE_BATCH_SIZE + 1}: {last_error}")
        allowed_by_requirement.update(batch_allowed)
        judge_rows.extend(batch_payload.rows)
        recommended_actions.extend(batch_payload.recommended_actions)
    elapsed = time.perf_counter() - t0
    judge = _JudgePayload(
        rows=judge_rows,
        recommended_actions=recommended_actions,
    )
    matrix = _matrix_from_judge(
        judge=judge,
        candidate_matrix=candidate_matrix,
        analyzer_payload=analyzer_payload,
        evidence_by_id=evidence_by_id,
        allowed_by_requirement=allowed_by_requirement,
        model_name=model_name,
        tender_id=tender.id,
    )
    token_usage = TokenUsage(
        input_tokens=total_input_tokens,
        output_tokens=total_output_tokens,
        cost_eur=estimate_cost_eur(model_name, total_input_tokens, total_output_tokens),
        model=model_name,
    )
    logger.info(
        "Compliance LLM judge [{}] OK: rows={} coverage={:.2f} tokens={}/{} cost=€{:.5f} {:.1f}s",
        tender.source_id,
        len(matrix.rows),
        matrix.coverage_score,
        total_input_tokens,
        total_output_tokens,
        token_usage.cost_eur,
        elapsed,
    )
    return matrix, token_usage


def _fingerprint(
    tender: Tender,
    analyzer_payload: dict[str, Any],
    matches: list[dict[str, Any]],
    products_by_id: dict[str, CatalogProduct],
    docs: list[ProductKnowledgeDocument],
) -> str:
    h = hashlib.sha256()
    h.update(tender.source_id.encode())
    h.update((analyzer_payload.get("summary_gr") or "")[:300].encode())
    for match in matches:
        h.update(str(match.get("_id")).encode())
        h.update(str(match.get("score", "")).encode())
    for product in products_by_id.values():
        h.update(product.sku.encode())
        h.update(str(product.knowledge_updated_at or "").encode())
    for doc in docs:
        h.update(doc.sha256.encode())
        h.update(str(doc.updated_at).encode())
    return h.hexdigest()[:24]


async def build_compliance_matrix(
    tender: Tender,
    *,
    user_id: ObjectId | None,
    persist: bool = True,
) -> AgentReport:
    if tender.id is None:
        raise ValueError("Tender must be persisted before building compliance matrix.")
    if user_id is None:
        raise ValueError("Compliance Matrix requires a user catalog.")

    report = AgentReport(
        tender_id=tender.id,
        user_id=user_id,
        kind="compliance_matrix",
        status="pending",
    )
    report.mark_started()

    try:
        analyzer = await agent_report_repo.get_report(tender.id, "tender_analyzer", user_id)
        if not analyzer or analyzer.get("status") != "completed":
            analyzer = await agent_report_repo.get_report(tender.id, "tender_analyzer", None)
        if not analyzer or analyzer.get("status") != "completed":
            raise ValueError("Tender Analyzer report is required before Compliance Matrix.")
        analyzer_payload = analyzer.get("payload") or {}

        raw_matches, products_by_id = await _load_matches_with_products(tender.id, user_id)
        if not raw_matches:
            raise ValueError("No persisted matches found for this tender/user.")
        product_ids = [p.id for p in products_by_id.values() if p.id is not None]
        docs = await _load_knowledge_documents(user_id, product_ids)
        # Φ2.3+ — εταιρικά πιστοποιητικά/ικανότητες ως evidence για document
        # requirements (κρίσιμο για ΥΠΗΡΕΣΙΕΣ που δεν έχουν datasheets).
        capabilities = await get_db()["company_capabilities"].find_one({"user_id": user_id}) or {}
        report.inputs_fingerprint = _fingerprint(
            tender, analyzer_payload, raw_matches, products_by_id, docs
        )

        if not docs or not any(p.knowledge_evidence_count for p in products_by_id.values()):
            matrix = _build_no_evidence_payload(
                tender, products_by_id, docs, analyzer_payload, capabilities
            )
            report.payload = matrix.model_dump(mode="json")
            report.usage = TokenUsage(model="deterministic_no_evidence_compliance_matrix")
            report.mark_completed()
        else:
            product_skus = [p.sku for p in products_by_id.values() if p.sku]
            chunks_by_doc = await _load_chunks_for_products(user_id, product_skus)
            product_evidence = _build_product_evidence(products_by_id, docs, chunks_by_doc)
            candidate_matrix = _build_deterministic_matrix_payload(
                tender, analyzer_payload, products_by_id, docs, product_evidence, capabilities
            )
            evidence_catalog = _build_evidence_catalog(product_evidence)
            if not evidence_catalog:
                raise ValueError("Product Knowledge documents are linked but contain no usable evidence quotes.")
            try:
                matrix, token_usage = await _judge_matrix_with_llm(
                    tender=tender,
                    analyzer_payload=analyzer_payload,
                    candidate_matrix=candidate_matrix,
                    evidence_catalog=evidence_catalog,
                    capabilities=capabilities,
                    has_service=any(getattr(p, "kind", "product") == "service"
                                    for p in products_by_id.values()),
                )
                report.payload = matrix.model_dump(mode="json")
                report.usage = token_usage
                report.mark_completed()
                logger.info(
                    "Compliance matrix [{}] OK: rows={} coverage={:.2f} docs={} model={} evidence_lock={}",
                    tender.source_id,
                    len(matrix.rows),
                    matrix.coverage_score,
                    len(docs),
                    token_usage.model,
                    matrix.evidence_lock_passed,
                )
            except Exception as judge_exc:  # noqa: BLE001
                # FALLBACK: ο deterministic candidate matrix ΔΕΝ πετιέται.
                # Ένα λάθος του LLM judge (parse/citation/402) δεν πρέπει να
                # ακυρώνει ολόκληρο το report — κρατάμε ό,τι τεκμηριώνεται
                # ντετερμινιστικά, με ρητή σήμανση judge_fallback.
                fallback = candidate_matrix.model_copy(update={"judge_fallback": True})
                report.payload = fallback.model_dump(mode="json")
                report.usage = TokenUsage(model="deterministic_fallback_compliance_matrix")
                report.mark_completed()
                logger.warning(
                    "Compliance judge απέτυχε [{}] — persisted deterministic fallback: {}",
                    tender.source_id, judge_exc,
                )
    except Exception as exc:
        if "No persisted matches" in str(exc):
            # Ο χρήστης δεν έχει (πια) match για αυτό το tender — π.χ. μετά
            # από wipe ή νέο κατάλογο. Δεν είναι σφάλμα: skip χωρίς crash.
            report.status = "skipped"
            report.error = str(exc)
            logger.info("Compliance matrix skipped [{}]: {}", tender.source_id, exc)
        else:
            report.mark_failed(str(exc))
            logger.exception("Compliance matrix failed for {}: {}", tender.source_id, exc)

    if persist:
        await agent_report_repo.ensure_indexes()
        await agent_report_repo.upsert_report(report)
    return report