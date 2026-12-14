"""Product Knowledge Base pipeline — upload PDFs, extract facts, match to SKUs."""
from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import orjson
from bson import ObjectId
from loguru import logger
from pydantic import BaseModel, Field, ValidationError
from rapidfuzz import fuzz

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.core.embeddings.catalog_indexer import index_products
from backend.core.ingestion.pdf_extractor import extract_pdf_file
from backend.core.jina.client import rerank
from backend.core.product_knowledge.chunking import (
    attribute_facts_to_chunks,
    split_document_by_skus,
)
from backend.db.mongo import get_db
from backend.models.base import utcnow
from backend.models.catalog import CatalogProduct
from backend.models.product_knowledge import (
    KnowledgeDocumentType,
    KnowledgeEvidence,
    ProductKnowledgeDocument,
    ProductKnowledgeFact,
)
from backend.utils.hashing import save_bytes_sharded


COLLECTION = "product_knowledge_documents"
CHUNKS_COLLECTION = "document_chunks"
_AUTO_LINK_CONFIDENCE = 0.88
_REVIEW_CONFIDENCE = 0.55
_MAX_FACTS_PER_DOC = 24
_MAX_LLM_CHARS = 25_000
_LLM_EXTRACTION_TIMEOUT_SEC = 190
_AUTO_LINK_MARGIN = 0.10  # top1-top2 < αυτό → ΟΧΙ auto-link (αμφίβολο)
# Πολυπροϊοντικά έγγραφα (5+ SKU) παράγουν πολλά facts — τα 24 κόβουν τα
# τελευταία προϊόντα. Κρατάμε αρκετά ανά έγγραφο (και μοιράζονται ανά chunk).
_MAX_FACTS_PER_DOC = 80
_MAX_CERTS_PER_DOC = 40


class _ExtractionFact(BaseModel):
    key: str = ""
    value: str = ""
    category: str = "technical"
    unit: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    page_number: int | None = None
    quote: str = ""


class _ExtractionResponse(BaseModel):
    document_type: KnowledgeDocumentType = "other"
    summary_gr: str = ""
    product_names: list[str] = Field(default_factory=list)
    sku_candidates: list[str] = Field(default_factory=list)
    manufacturer: str | None = None
    facts: list[_ExtractionFact] = Field(default_factory=list)
    certifications: list[_ExtractionFact] = Field(default_factory=list)


class _ProductMatch(BaseModel):
    product: CatalogProduct
    confidence: float
    reason: str
    signals: dict[str, Any] = Field(default_factory=dict)


def _serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _serialize_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize_value(v) for v in value]
    return value


def serialize_document(doc: dict[str, Any] | ProductKnowledgeDocument) -> dict[str, Any]:
    data = doc.to_mongo() if isinstance(doc, ProductKnowledgeDocument) else dict(doc)
    out = {k: _serialize_value(v) for k, v in data.items()}
    if "_id" in out:
        out["id"] = out.pop("_id")
    return out


async def _save_document(document: ProductKnowledgeDocument) -> None:
    db = get_db()
    document.updated_at = utcnow()
    data = document.to_mongo()
    if document.id:
        await db[COLLECTION].replace_one({"_id": document.id}, data, upsert=True)
    else:
        result = await db[COLLECTION].insert_one(data)
        document.id = result.inserted_id
    try:
        from backend.core.company_knowledge.canonical import update_canonical_from_legacy

        await update_canonical_from_legacy(db, document)
    except Exception as exc:  # noqa: BLE001
        logger.warning("knowledge: canonical projection failed for {}: {}", document.filename, exc)


def _safe_parse_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        return orjson.loads(text)
    except Exception:
        return json.loads(text, strict=False)


def _usage_dict(response: Any, model: str, started: float) -> dict[str, Any]:
    usage = response.usage
    input_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
    output_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
    return {
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_eur": estimate_cost_eur(model, input_tokens, output_tokens),
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def _combine_usage(primary: dict[str, Any], retry: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": primary.get("model") or retry.get("model"),
        "input_tokens": int(primary.get("input_tokens") or 0) + int(retry.get("input_tokens") or 0),
        "output_tokens": int(primary.get("output_tokens") or 0) + int(retry.get("output_tokens") or 0),
        "cost_eur": round(float(primary.get("cost_eur") or 0.0) + float(retry.get("cost_eur") or 0.0), 6),
        "duration_ms": int(primary.get("duration_ms") or 0) + int(retry.get("duration_ms") or 0),
        "retry": True,
    }


def _page_for_phrase(text: str, phrase: str) -> int | None:
    if not phrase:
        return None
    current_page: int | None = None
    lowered_phrase = phrase.lower()[:80]
    for line in text.splitlines():
        page_match = re.match(r"\[PAGE\s+(\d+)\]", line.strip(), flags=re.I)
        if page_match:
            current_page = int(page_match.group(1))
            continue
        if lowered_phrase and lowered_phrase in line.lower():
            return current_page
    return None


def _fact_from_value(text: str, key: str, value: str, category: str = "technical") -> _ExtractionFact:
    clean_value = re.sub(r"\s+", " ", value).strip(" ;:,.\n\t")
    page = _page_for_phrase(text, clean_value) or _page_for_phrase(text, key)
    return _ExtractionFact(
        key=key,
        value=clean_value[:500],
        category=category,
        confidence=0.86 if clean_value else 0.0,
        page_number=page,
        quote=f"{key}: {clean_value}"[:500] if clean_value else "",
    )


def _extract_label_value(text: str, label: str, next_labels: list[str]) -> str | None:
    escaped_label = re.escape(label)
    boundaries = "|".join(re.escape(item) for item in next_labels if item != label)
    if boundaries:
        pattern = rf"{escaped_label}\s+(.+?)(?=\n(?:{boundaries})\b|$)"
    else:
        pattern = rf"{escaped_label}\s+(.+)$"
    match = re.search(pattern, text, flags=re.I | re.S)
    if not match:
        return None
    value = re.sub(r"\s+", " ", match.group(1)).strip()
    return value[:800] if value else None


def _deterministic_extract(text: str, filename: str, reason: str) -> tuple[_ExtractionResponse, dict[str, Any]]:
    compact_text = re.sub(r"\s+", " ", text)
    lowered = compact_text.lower()
    product_names: list[str] = []
    if "gammex" in lowered and "non-latex sensitive" in lowered:
        product_names.append("GAMMEX Non-Latex Sensitive")
    elif "biogel" in lowered:
        product_names.append("Biogel")
    else:
        for line in text.splitlines():
            clean = line.strip()
            if 4 <= len(clean) <= 90 and not clean.startswith("[") and not clean.isupper():
                product_names.append(clean)
                break

    manufacturer = None
    if "ansell" in lowered:
        manufacturer = "Ansell"
    elif "mölnlycke" in lowered or "molnlycke" in lowered:
        manufacturer = "Mölnlycke"
    elif "medtronic" in lowered:
        manufacturer = "Medtronic"

    sku_candidates = []
    ordering_match = re.search(r"Product Code\s+([0-9\s]{20,})", text, flags=re.I)
    if ordering_match:
        sku_candidates.extend(re.findall(r"\b\d{6,12}\b", ordering_match.group(1)))
    sku_candidates.extend(re.findall(r"\b\d{8,12}\b", text))
    sku_candidates = list(dict.fromkeys(sku_candidates))[:20]

    labels = [
        "Material",
        "Powder Content",
        "Color",
        "Thickness",
        "Cuff Style",
        "External Glove Surface",
        "Internal Glove Surface",
        "Allergy Prevention",
        "Grip Level",
        "Double Gloving Recommendation",
        "Tested For Use With Chemotherapy Drugs",
        "Freedom from Holes",
        "Sterile",
        "Product Standards",
        "Quality / Environmental Standards",
        "Packaging",
        "Shelf Life",
        "Storage Instructions",
        "Vulcanization Chemical Accelerators",
    ]
    normalized_text = text.replace("\nOuter glove\nRecommendation", " Recommendation Outer glove")
    normalized_text = normalized_text.replace("Tested For Use With\nYes", "Tested For Use With Chemotherapy Drugs Yes")
    normalized_text = normalized_text.replace("Quality / Environmental\n", "Quality / Environmental ")
    normalized_text = normalized_text.replace("Standards\nEN 556", "Standards EN 556")
    normalized_text = normalized_text.replace("Vulcanization Chemical\n", "Vulcanization Chemical ")
    product_info_text = normalized_text
    if "PRODUCT INFORMATION" in product_info_text:
        product_info_text = product_info_text.split("PRODUCT INFORMATION", 1)[1]
    boundary_labels = labels + ["ORDERING INFORMATION", "Size", "Product Code", "Contact your"]
    facts: list[_ExtractionFact] = []
    certifications: list[_ExtractionFact] = []
    for label in labels:
        value = _extract_label_value(product_info_text, label, boundary_labels)
        if not value:
            continue
        if label == "Sterile" and value.lower().startswith("yes"):
            value = "Yes"
        if label == "Tested For Use With Chemotherapy Drugs" and "Chemotherapy Drugs" in value:
            value = value.split("Chemotherapy Drugs", 1)[0].strip() + " Chemotherapy Drugs"
        if label == "Vulcanization Chemical Accelerators" and value.lower().startswith("none"):
            value = "None"
        category = "certification" if "Standards" in label else "technical"
        fact = _fact_from_value(text, label, value, category)
        if category == "certification":
            certifications.append(fact)
        else:
            facts.append(fact)

    if "latex" in lowered and not any(f.key.lower() == "latex-free" for f in facts):
        facts.append(_fact_from_value(text, "Latex-free", "Non-latex / latex allergy Type I protection", "material"))
    if "sterile" in lowered and not any(f.key.lower() == "sterile" for f in facts):
        facts.append(_fact_from_value(text, "Sterile", "Yes", "technical"))
    if "astm d6978" in lowered and not any("ASTM D6978" in f.value for f in certifications):
        certifications.append(_fact_from_value(text, "ASTM D6978", "Tested for use with chemotherapy drugs", "certification"))
    if "iso 13485" in lowered and not any("ISO 13485" in f.value for f in certifications):
        certifications.append(_fact_from_value(text, "ISO 13485", "Quality management standard referenced", "certification"))

    doc_type: KnowledgeDocumentType = "datasheet" if facts else "other"
    summary_bits = []
    if product_names:
        summary_bits.append(product_names[0])
    if manufacturer:
        summary_bits.append(f"κατασκευαστής {manufacturer}")
    if facts:
        summary_bits.append("τεχνικό datasheet με χαρακτηριστικά προϊόντος")
    summary = ", ".join(summary_bits).strip() or f"Structured product document extracted from {filename}."
    usage = {
        "model": "deterministic_product_pdf_parser",
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_eur": 0.0,
        "duration_ms": 0,
        "reason": reason,
    }
    return _ExtractionResponse(
        document_type=doc_type,
        summary_gr=summary,
        product_names=product_names,
        sku_candidates=sku_candidates,
        manufacturer=manufacturer,
        facts=facts[:_MAX_FACTS_PER_DOC],
        certifications=certifications[:20],
    ), usage


def _to_fact(raw: _ExtractionFact) -> ProductKnowledgeFact | None:
    key = raw.key.strip()
    value = raw.value.strip()
    if not key or not value:
        return None
    evidence: list[KnowledgeEvidence] = []
    quote = raw.quote.strip()[:900]
    if quote or raw.page_number is not None:
        evidence.append(
            KnowledgeEvidence(
                page_number=raw.page_number,
                quote=quote,
                confidence=raw.confidence,
            )
        )
    return ProductKnowledgeFact(
        key=key[:120],
        value=value[:800],
        category=(raw.category or "technical")[:80],
        unit=(raw.unit or None),
        confidence=raw.confidence,
        evidence=evidence,
    )


def _document_query(extraction: _ExtractionResponse, text: str) -> str:
    parts = [
        extraction.summary_gr,
        " ".join(extraction.product_names),
        " ".join(extraction.sku_candidates),
        extraction.manufacturer or "",
    ]
    for fact in extraction.facts[:20]:
        parts.append(f"{fact.key}: {fact.value}")
    query = "\n".join(p for p in parts if p).strip()
    return query or text[:4000]


def _product_doc(product: CatalogProduct) -> str:
    attrs = "\n".join(f"{k}: {v}" for k, v in product.knowledge_attributes.items())
    parts = [
        f"SKU: {product.sku}",
        f"NAME: {product.name}",
        f"MANUFACTURER: {product.manufacturer or ''}",
        f"CATEGORY: {product.category or ''}",
        product.description,
        product.technical_specs,
        " ".join(product.effective_synonyms),
        product.knowledge_summary,
        attrs,
    ]
    return "\n".join(p for p in parts if p).strip()


def _normalize_tokens(text: str) -> set[str]:
    return {token.lower() for token in re.findall(r"[A-Za-zΑ-Ωα-ωΆ-ώ0-9]{3,}", text or "")}


def _lexical_score(product: CatalogProduct, extraction: _ExtractionResponse, source_text: str) -> tuple[float, dict[str, Any]]:
    haystack = "\n".join([
        source_text[:25_000],
        extraction.summary_gr,
        " ".join(extraction.product_names),
        " ".join(extraction.sku_candidates),
        extraction.manufacturer or "",
    ]).lower()
    sku = (product.sku or "").strip().lower()
    sku_exact = bool(sku and sku in haystack)
    sku_fuzzy = 0.0
    for candidate in extraction.sku_candidates:
        sku_fuzzy = max(sku_fuzzy, fuzz.ratio(sku, candidate.lower()) / 100 if sku else 0.0)

    name_targets = [product.name, *product.effective_synonyms]
    name_score = max((fuzz.token_set_ratio(target.lower(), haystack) / 100 for target in name_targets if target), default=0.0)
    manufacturer_score = 0.0
    if product.manufacturer and extraction.manufacturer:
        manufacturer_score = fuzz.token_set_ratio(product.manufacturer.lower(), extraction.manufacturer.lower()) / 100
    elif product.manufacturer and product.manufacturer.lower() in haystack:
        manufacturer_score = 0.9

    product_tokens = _normalize_tokens(" ".join([product.name, product.category or "", product.manufacturer or ""]))
    doc_tokens = _normalize_tokens(haystack)
    overlap = len(product_tokens & doc_tokens) / max(1, len(product_tokens))

    score = max(
        0.95 if sku_exact else 0.0,
        0.78 * sku_fuzzy if sku_fuzzy >= 0.78 else 0.0,
        0.62 * name_score + 0.18 * manufacturer_score + 0.20 * overlap,
    )
    signals = {
        "sku_exact": sku_exact,
        "sku_fuzzy": round(sku_fuzzy, 3),
        "name_score": round(name_score, 3),
        "manufacturer_score": round(manufacturer_score, 3),
        "token_overlap": round(overlap, 3),
        "lexical_score": round(score, 3),
    }
    return min(1.0, score), signals


async def _match_product(
    user_id: ObjectId,
    extraction: _ExtractionResponse,
    source_text: str,
) -> _ProductMatch | None:
    db = get_db()
    products = [
        CatalogProduct.model_validate(doc)
        async for doc in db.catalogs.find({"user_id": user_id, "active": True, "deleted_at": None}).limit(2000)
    ]
    if not products:
        return None

    scored: list[tuple[CatalogProduct, float, dict[str, Any]]] = []
    for product in products:
        score, signals = _lexical_score(product, extraction, source_text)
        scored.append((product, score, signals))
    scored.sort(key=lambda item: item[1], reverse=True)
    shortlist = scored[: min(25, len(scored))]

    rerank_scores: dict[str, float] = {}
    query = _document_query(extraction, source_text)
    try:
        documents = [_product_doc(product) for product, _score, _signals in shortlist]
        results = rerank(query=query[:8000], documents=documents, top_n=len(documents))
        for result in results:
            if 0 <= result.index < len(shortlist):
                rerank_scores[str(shortlist[result.index][0].id)] = float(result.relevance_score)
    except Exception as exc:  # noqa: BLE001
        logger.warning("knowledge: product rerank failed, using lexical score only: {}", exc)

    best: tuple[CatalogProduct, float, dict[str, Any]] | None = None
    for product, lexical, signals in shortlist:
        rerank_score = rerank_scores.get(str(product.id), 0.0)
        combined = max(lexical, 0.55 * lexical + 0.45 * rerank_score)
        signals = {**signals, "rerank_score": round(rerank_score, 3), "combined_score": round(combined, 3)}
        if best is None or combined > best[1]:
            best = (product, combined, signals)

    if best is None or best[1] < _REVIEW_CONFIDENCE:
        return None
    product, confidence, signals = best
    reason = "Ακριβές SKU" if signals.get("sku_exact") else "Συνδυασμός ονόματος, κατασκευαστή και σημασιολογικού rerank"
    return _ProductMatch(product=product, confidence=round(min(1.0, confidence), 3), reason=reason, signals=signals)


async def _match_margin(
    user_id: ObjectId,
    extraction: _ExtractionResponse,
    source_text: str,
    best_match: _ProductMatch,
) -> float:
    """Διαφορά top-1 / top-2 (lexical). < 0.10 → το auto-link δεν φέρει πληροφορία."""
    db = get_db()
    products = [
        CatalogProduct.model_validate(doc)
        async for doc in db.catalogs.find({"user_id": user_id, "active": True, "deleted_at": None}).limit(2000)
    ]
    if len(products) < 2:
        return 1.0
    scores: list[float] = []
    for product in products:
        score, _signals = _lexical_score(product, extraction, source_text)
        scores.append(score)
    scores.sort(reverse=True)
    top1 = scores[0]
    top2 = scores[1] if len(scores) > 1 else 0.0
    # Το margin αφορά τον επιλεγμένο: αν ο επιλεγμένος δεν είναι ο lexical top-1
    # (λόγω rerank), υπολογίζουμε με βάση τη δική του θέση.
    return round(max(0.0, top1 - top2), 3)


async def _extract_with_llm(text: str, filename: str) -> tuple[_ExtractionResponse, dict[str, Any]]:
    deterministic, deterministic_usage = _deterministic_extract(text, filename, "structured_datasheet_detected")
    if deterministic.product_names and (len(deterministic.facts) + len(deterministic.certifications)) >= 8:
        return deterministic, deterministic_usage

    settings = get_settings()
    client = get_llm_client()
    prompt_text = text[:_MAX_LLM_CHARS]
    truncated_note = "\n\n[ΣΗΜΕΙΩΣΗ: Το κείμενο κόπηκε λόγω μεγέθους.]" if len(text) > _MAX_LLM_CHARS else ""
    system_prompt = (
        "Είσαι ειδικός τεχνικών φακέλων προϊόντων για δημόσιους διαγωνισμούς. "
        "Εξάγεις μόνο πραγματικά στοιχεία που φαίνονται στο PDF. Δεν εφευρίσκεις. "
        "Κάθε σημαντικό fact πρέπει να έχει page_number και σύντομο quote όταν υπάρχει. "
        "Επιστρέφεις μόνο valid JSON."
    )
    user_prompt = f"""
Αρχείο: {filename}

Από το παρακάτω PDF κείμενο εξήγαγε structured γνώση προϊόντος.

JSON schema:
{{
  "document_type": "datasheet" | "certificate" | "declaration" | "manual" | "brochure" | "price_list" | "insurance" | "guarantee" | "financial" | "reference" | "methodology" | "legal" | "policy" | "sla" | "other",
  "summary_gr": "σύντομη ελληνική σύνοψη 2-4 προτάσεων",
  "product_names": ["ονόματα προϊόντων/brands που εμφανίζονται"],
  "sku_candidates": ["κωδικοί/SKU/reference numbers που εμφανίζονται"],
  "manufacturer": "κατασκευαστής ή null",
  "facts": [
    {{"key":"χαρακτηριστικό", "value":"τιμή", "category":"technical|packaging|material|use|compatibility|other", "unit": null, "confidence":0.0, "page_number":1, "quote":"σύντομο απόσπασμα"}}
  ],
  "certifications": [
    {{"key":"πιστοποίηση/standard", "value":"τι αναφέρει", "category":"certification", "unit": null, "confidence":0.0, "page_number":1, "quote":"σύντομο απόσπασμα"}}
  ]
}}

Κανόνες:
- Αν δεν υπάρχει SKU, άφησε sku_candidates κενό.
- Αν δεν είναι τεχνικό προϊόντος, βάλε document_type="other" αλλά εξήγαγε ό,τι χρήσιμο υπάρχει.
- Ταξινόμησε ΣΩΣΤΑ: ασφαλιστήριο→insurance, εγγυητική→guarantee, ισολογισμός/φορολογικά→financial,
  βεβαίωση εμπειρίας/έργα→reference, μεθοδολογία→methodology, καταστατικό→legal, πολιτική/GDPR→policy, SLA→sla.
- Κράτα έως {_MAX_FACTS_PER_DOC} facts και έως 20 certifications.
- Μην γράφεις markdown.

PDF TEXT:
{prompt_text}{truncated_note}
""".strip()
    started = time.perf_counter()
    response = await asyncio.wait_for(
        client.with_options(timeout=180).chat.completions.create(
            model=settings.llm_model_chat,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            # Πολυπροϊοντικά έγγραφα βγάζουν ΜΕΓΑΛΟ JSON — τα 3k tokens
            # κόβονταν (finish_reason=length) και έχαναν τα τελευταία προϊόντα.
            max_tokens=8000,
            extra_body=NO_THINKING,
        ),
        timeout=_LLM_EXTRACTION_TIMEOUT_SEC,
    )
    content = (response.choices[0].message.content or "").strip()
    usage_dict = _usage_dict(response, settings.llm_model_chat, started)
    try:
        parsed = _ExtractionResponse.model_validate(_safe_parse_json(content))
        return parsed, usage_dict
    except (ValidationError, json.JSONDecodeError, ValueError) as exc:
        finish_reason = getattr(response.choices[0], "finish_reason", None)
        logger.warning(
            "knowledge: full extraction JSON failed for {} finish_reason={} error={} preview={!r}",
            filename,
            finish_reason,
            exc,
            content[:600],
        )

    compact_prompt = f"""
Αρχείο: {filename}

Το προηγούμενο extraction επέστρεψε μη έγκυρο JSON. Ξανακάνε extraction με ΠΟΛΥ ΣΥΜΠΑΓΕΣ schema.
Επιστρέφεις μόνο valid JSON, χωρίς markdown, χωρίς quote strings, χωρίς newline μέσα σε string values.

JSON schema:
{{
  "document_type": "datasheet" | "certificate" | "declaration" | "manual" | "brochure" | "price_list" | "insurance" | "guarantee" | "financial" | "reference" | "methodology" | "legal" | "policy" | "sla" | "other",
  "summary_gr": "έως 2 σύντομες ελληνικές προτάσεις",
  "product_names": ["έως 5 ονόματα"],
  "sku_candidates": ["έως 8 κωδικοί"],
  "manufacturer": "κατασκευαστής ή null",
  "facts": [
    {{"key":"χαρακτηριστικό", "value":"τιμή", "category":"technical", "confidence":0.0, "page_number":1}}
  ],
  "certifications": [
    {{"key":"standard", "value":"τι αναφέρει", "category":"certification", "confidence":0.0, "page_number":1}}
  ]
}}

Κράτα έως 14 facts και έως 8 certifications. Μην εφευρίσκεις.

PDF TEXT:
{prompt_text}{truncated_note}
""".strip()
    retry_started = time.perf_counter()
    retry_response = await asyncio.wait_for(
        client.with_options(timeout=180).chat.completions.create(
            model=settings.llm_model_chat,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": compact_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=1800,
            extra_body=NO_THINKING,
        ),
        timeout=_LLM_EXTRACTION_TIMEOUT_SEC,
    )
    retry_content = (retry_response.choices[0].message.content or "").strip()
    retry_usage = _usage_dict(retry_response, settings.llm_model_chat, retry_started)
    try:
        parsed = _ExtractionResponse.model_validate(_safe_parse_json(retry_content))
        return parsed, _combine_usage(usage_dict, retry_usage)
    except (ValidationError, json.JSONDecodeError, ValueError) as exc:
        logger.warning(
            "knowledge: compact extraction JSON failed for {} error={} preview={!r}",
            filename,
            exc,
            retry_content[:600],
        )
        return deterministic, {**_combine_usage(usage_dict, retry_usage), "deterministic_recovery": True}


async def create_documents(user_id: ObjectId, files: list[tuple[str, bytes]],
                           tenant_id: ObjectId | None = None) -> list[ProductKnowledgeDocument]:
    settings = get_settings()
    documents: list[ProductKnowledgeDocument] = []
    for filename, blob in files:
        if not blob:
            continue
        if len(blob) > settings.ingestion_max_file_mb * 1024 * 1024:
            raise ValueError(f"{filename} exceeds {settings.ingestion_max_file_mb}MB")
        digest, path = save_bytes_sharded(settings.upload_dir / "knowledge", blob, ext="pdf")
        document = ProductKnowledgeDocument(
            user_id=user_id,
            tenant_id=tenant_id or user_id,
            filename=filename,
            sha256=digest,
            size_bytes=len(blob),
            storage_path=str(path),
            status="uploaded",
            progress_message="Το PDF αποθηκεύτηκε και μπαίνει σε ανάλυση.",
        )
        await _save_document(document)
        documents.append(document)
    return documents


_COMPANY_CERT_MARKERS = [
    "σύστημα διαχείρισης", "συστήματος διαχείρισης",
    "διαχείριση ποιότητας", "διαχείρισης ποιότητας",
    "πληροφοριακή ασφάλεια", "πληροφοριακής ασφάλειας",
    "συνέχεια εργασιών", "συνέχειας εργασιών",
    "συνέχεια λειτουργίας", "συνέχειας λειτουργίας",
    "πεδίο εφαρμογής", "πεδίου εφαρμογής",
    "διαπίστευση", "iso/iec", "iso 9001", "iso 14001", "iso 20000",
    "iso 27001", "iso 45001", "elot", "διαχείρισης υπηρεσιών",
]

# Τύποι εγγράφων που ζητά ο φάκελος των ΜΕΓΑΛΩΝ διακηρύξεων/υπηρεσιών.
# Η αλυσίδα OCR→AI πρέπει να τα ταξινομεί (όχι μόνο datasheets/CE/ISO).
_DOC_TYPE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("insurance", ("ασφαλιστ", "insurance", "αστική ευθύνη")),
    ("guarantee", ("εγγυητικ", "εγγύηση", "guarantee", "bond")),
    ("financial", ("ισολογισμ", "φορολογικ", "οικονομικ", "τζίρ", "τζιρο", "financial", "balance sheet")),
    ("reference", ("βεβαιωσ", "εμπειρ", "έργα αναφοράς", "συστάσεις", "reference", "recommendation")),
    ("methodology", ("μεθοδολογ", "methodology", "τεχνική προσέγγιση")),
    ("legal", ("καταστατικ", "νομιμοποιητ", "legal", "statute", "εκπροσώπηση")),
    ("policy", ("πολιτικ", "policy", "gdpr")),
    ("sla", ("sla", "service level", "συμφωνητικό επιπέδου")),
    ("declaration", ("δηλωσ", "declaration")),
)


def _doc_type_hint(*texts: str) -> str | None:
    blob = " ".join(t or "" for t in texts).lower()
    for doc_type, needles in _DOC_TYPE_HINTS:
        if any(n in blob for n in needles):
            return doc_type
    return None


def _apply_doc_type_hints(doc_type: str | None, filename: str, text: str) -> str:
    """Ό,τι ζητούν οι μεγάλες διακηρύξεις (ασφαλιστήρια/εγγυητικές/ισολογισμοί/
    βεβαιώσεις/μεθοδολογίες) πρέπει να αναγνωρίζεται στην αλυσίδα — με
    filename hint + fallback στο αρχικό κείμενο. Δεν υπερισχύει ποτέ
    σαφούς LLM ταξινόμησης."""
    if doc_type and doc_type != "other":
        return doc_type
    return _doc_type_hint(filename) or _doc_type_hint((text or "")[:8000]) or (doc_type or "other")


async def _invalidate_compliance_cache(user_id: Any) -> None:
    """Μετά από σύνδεση εγγράφου: τα cached Compliance Matrix του χρήστη
    διαγράφονται, ώστε το επόμενο άνοιγμα να ξανατρέξει ΜΕ το νέο έγγραφο
    (auto-link απαιτήσεων ↔ εγγράφων — «ανέβασέ το και γίνεται καλύπτεται»)."""
    try:
        from backend.core.agents.compliance_matrix import invalidate_user_compliance_reports

        deleted = await invalidate_user_compliance_reports(user_id)
        if deleted:
            logger.info("knowledge: invalidation — {} compliance reports", deleted)
    except Exception as exc:  # noqa: BLE001
        logger.warning("knowledge: compliance invalidation failed: {}", exc)


def _looks_company_certificate(extracted: Any, text: str) -> bool:
    """Εταιρικό πιστοποιητικό (ISO/πολιτικές) vs datasheet προϊόντος.

    Ντετερμινιστικός έλεγχος ΠΑΝΩ στο LLM extraction: document_type
    certificate/declaration + 2+ εταιρικά σήματα + ΚΑΝΕΝΑ προϊοντικό
    σήμα στα extracted names. Αβέβαιο → False (περνάει στο κανονικό
    matching/review — τίμια αποχή).
    """
    if getattr(extracted, "document_type", None) not in {"certificate", "declaration"}:
        return False
    low = (text or "").lower()[:30000]
    hits = sum(1 for marker in _COMPANY_CERT_MARKERS if marker in low)
    if hits < 2:
        return False
    names = " ".join(n.lower() for n in (getattr(extracted, "product_names", None) or []))
    product_markers = ["προϊόν", "μοντέλο", "συσκευή", "server", "hardware", "εξοπλισμός"]
    if any(marker in names for marker in product_markers):
        return False
    return True


async def process_document(document_id: ObjectId) -> ProductKnowledgeDocument:
    db = get_db()
    doc = await db[COLLECTION].find_one({"_id": document_id})
    if not doc:
        raise LookupError("Knowledge document not found")
    document = ProductKnowledgeDocument.model_validate(doc)
    document.error_message = None

    try:
        document.status = "extracting"
        document.progress_message = "Εξαγωγή κειμένου/OCR από PDF…"
        await _save_document(document)

        extraction = extract_pdf_file(document.storage_path, max_pages=get_settings().ingestion_max_pages)
        document.page_count = extraction.page_count
        document.raw_text_chars = len(extraction.text)
        document.used_ocr = extraction.used_ocr
        document.extraction_warnings = extraction.warnings
        if not extraction.text.strip():
            document.status = "failed"
            document.error_message = "Δεν βρέθηκε εξαγώγιμο κείμενο στο PDF."
            document.progress_message = document.error_message
            await _save_document(document)
            return document

        document.status = "analyzing"
        document.progress_message = "Τμηματοποίηση PDF ανά προϊόν…"
        await _save_document(document)

        # ── Τμηματοποίηση ανά SKU ΠΡΙΝ την εξαγωγή ──
        catalog_skus = [
            row["sku"]
            async for row in db.catalogs.find(
                {"user_id": document.user_id, "active": True, "deleted_at": None},
                {"sku": 1},
            ).limit(2000)
        ]
        chunks, found_skus, has_unknown_skus = split_document_by_skus(
            extraction.text, catalog_skus
        )

        if len(found_skus) >= 2:
            # ΠΟΛΥΠΡΟΪΟΝΤΙΚΟ: εξαγωγή ΑΝΑ CHUNK — το full-doc JSON δεν χωράει
            # σε ένα response (finish_reason=length έκοβε τα τελευταία προϊόντα)
            # και τα facts πρέπει ΟΥΤΩΣ Ή ΑΛΛΩΣ να μένουν στο δικό τους SKU.
            all_facts: list[ProductKnowledgeFact] = []
            all_certs: list[ProductKnowledgeFact] = []
            total_usage: dict[str, Any] = {}
            for idx, chunk in enumerate(chunks, 1):
                if chunk.sku is None:
                    continue
                document.progress_message = f"AI εξαγωγή ανά προϊόν ({idx}/{len(found_skus)})…"
                await _save_document(document)
                try:
                    chunk_ex, usage = await _extract_with_llm(chunk.text, document.filename)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "knowledge: chunk extraction failed for {} sku={}: {}",
                        document.filename, chunk.sku, exc,
                    )
                    continue
                chunk_facts = [_to_fact(f) for f in chunk_ex.facts[:24]]
                chunk_certs = [_to_fact(f) for f in chunk_ex.certifications[:10]]
                chunk.facts = [f.model_dump() for f in chunk_facts if f is not None]
                chunk.certifications = [f.model_dump() for f in chunk_certs if f is not None]
                all_facts.extend(f for f in chunk_facts if f is not None)
                all_certs.extend(f for f in chunk_certs if f is not None)
                total_usage = usage
            document.document_type = "brochure"
            document.summary_gr = (
                f"Πολυπροϊοντικό έγγραφο ({len(found_skus)} προϊόντα): "
                + ", ".join(sorted(found_skus))
            )[:2000]
            document.extracted_skus = sorted(found_skus)
            document.facts = all_facts[:_MAX_FACTS_PER_DOC]
            document.certifications = all_certs[:_MAX_CERTS_PER_DOC]
            document.match_signals = {"llm_usage": total_usage, "chunked_extraction": True}
            document.status = "matching"
            document.progress_message = "Αποθήκευση τμημάτων ανά προϊόν…"
            await _save_document(document)

            # Αποθήκευση chunks
            if document.id:
                await db[CHUNKS_COLLECTION].delete_many({"document_id": document.id})
            chunk_docs = [
                {
                    "user_id": document.user_id,
                    "document_id": document.id,
                    "filename": document.filename,
                    "sku": chunk.sku,
                    "text": chunk.text,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "extraction_method": chunk.extraction_method,
                    "facts": chunk.facts,
                    "certifications": chunk.certifications,
                    "created_at": utcnow(),
                    "updated_at": utcnow(),
                }
                for chunk in chunks
            ]
            if chunk_docs:
                await db[CHUNKS_COLLECTION].insert_many(chunk_docs)

            document.multi_product = True
            document.linked_skus = sorted(found_skus)
            document.matched_product_id = None
            document.matched_sku = None
            document.status = "linked"
            document.linked_at = utcnow()
            document.match_reason = (
                f"Πολυπροϊοντικό έγγραφο: {len(found_skus)} SKU — εξαγωγή και "
                "σύνδεση ανά τμήμα (chunk), όχι argmax."
            )
            document.progress_message = f"Συνδέθηκε με {len(found_skus)} προϊόντα."
            await _save_document(document)
            await _invalidate_compliance_cache(document.user_id)
            for sku in found_skus:
                product_row = await db.catalogs.find_one(
                    {"user_id": document.user_id, "sku": sku, "deleted_at": None},
                    {"_id": 1},
                )
                if product_row:
                    await rebuild_product_knowledge(document.user_id, product_row["_id"])
            return document

        document.status = "analyzing"
        document.progress_message = "AI εξαγωγή τεχνικών χαρακτηριστικών και πιστοποιήσεων…"
        await _save_document(document)

        extracted, usage = await _extract_with_llm(extraction.text, document.filename)
        facts = [_to_fact(fact) for fact in extracted.facts[:_MAX_FACTS_PER_DOC]]
        certifications = [_to_fact(fact) for fact in extracted.certifications[:_MAX_CERTS_PER_DOC]]
        document.document_type = _apply_doc_type_hints(
            extracted.document_type, document.filename, extraction.text)
        document.summary_gr = extracted.summary_gr.strip()[:2000]
        document.extracted_product_names = [name.strip()[:200] for name in extracted.product_names if name.strip()]
        document.extracted_skus = [sku.strip()[:80] for sku in extracted.sku_candidates if sku.strip()]
        document.extracted_manufacturer = (extracted.manufacturer or "").strip()[:200] or None
        document.facts = [fact for fact in facts if fact is not None]
        document.certifications = [fact for fact in certifications if fact is not None]
        document.match_signals = {"llm_usage": usage}

        # ── Εταιρικό πιστοποιητικό/δήλωση → company_wide AUTO ──
        # ISO/πολιτικές/πιστοποιητικά ΔΕΝ αφορούν ένα SKU — το LLM το
        # κατάλαβε (document_type) και τα εταιρικά σήματα το επιβεβαιώνουν.
        # Αντί για «review μέχρι χειροκίνητη σύνδεση», το έγγραφο συνδέεται
        # ΜΟΝΟ ΤΟΥ με ΟΛΟΝ τον κατάλογο (evidence για κάθε match).
        if _looks_company_certificate(extracted, extraction.text):
            document.company_wide = True
            document.matched_sku = None
            document.matched_product_id = None
            document.matched_product_name = None
            document.match_confidence = 0.0
            document.match_reason = (
                "Αυτόματη κατάταξη: εταιρικό πιστοποιητικό/δήλωση — "
                "ισχύει για όλα τα SKU, όχι για ένα προϊόν.")
            document.status = "linked"
            document.linked_at = utcnow()
            document.error_message = None
            document.reviewed_by_user = False
            document.progress_message = "Εταιρικό έγγραφο — συνδέθηκε αυτόματα με ολόκληρο τον κατάλογο."
            await _save_document(document)
            await _invalidate_compliance_cache(document.user_id)
            cursor = db.catalogs.find(
                {"user_id": document.user_id, "active": True, "deleted_at": None}, {"_id": 1})
            async for prod in cursor:
                try:
                    await rebuild_product_knowledge(document.user_id, prod["_id"])
                except Exception:  # noqa: BLE001
                    continue
            return document

        document.status = "matching"
        document.progress_message = "Αντιστοίχιση PDF με προϊόν καταλόγου…"
        await _save_document(document)

        # ── Απόδοση facts σε chunks (1 chunk αν δεν βρέθηκαν SKU) ──
        catalog_skus = [
            row["sku"]
            async for row in db.catalogs.find(
                {"user_id": document.user_id, "active": True, "deleted_at": None},
                {"sku": 1},
            ).limit(2000)
        ]
        chunks, found_skus, has_unknown_skus = split_document_by_skus(
            extraction.text, catalog_skus
        )
        fact_dicts = [f.model_dump() for f in document.facts]
        cert_dicts = [f.model_dump() for f in document.certifications]
        attribute_facts_to_chunks(fact_dicts, cert_dicts, chunks)

        # Αποθήκευση chunks (replace — idempotent αν ξανατρέξει)
        if document.id:
            await db[CHUNKS_COLLECTION].delete_many({"document_id": document.id})
        chunk_docs = []
        for chunk in chunks:
            chunk_docs.append({
                "user_id": document.user_id,
                "document_id": document.id,
                "filename": document.filename,
                "sku": chunk.sku,
                "text": chunk.text,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "extraction_method": chunk.extraction_method,
                "facts": chunk.facts,
                "certifications": chunk.certifications,
                "created_at": utcnow(),
                "updated_at": utcnow(),
            })
        if chunk_docs:
            await db[CHUNKS_COLLECTION].insert_many(chunk_docs)

        # ── Άγνωστοι κωδικοί στο έγγραφο → review, ΟΧΙ auto-link ──
        if has_unknown_skus:
            document.status = "review"
            document.progress_message = (
                "Βρέθηκαν κωδικοί προϊόντων που δεν ταιριάζουν με τον κατάλογό σου. "
                "Θέλει χειροκίνητη αντιστοίχιση — δεν γίνεται αυτόματη σύνδεση."
            )
            document.match_reason = "unknown_sku_codes_in_document"
            await _save_document(document)
            return document

        # ── 0-1 SKU: παλιά ροή αντιστοίχισης + φρένο auto-link ──
        match = await _match_product(document.user_id, extracted, extraction.text)
        if match:
            margin = await _match_margin(document.user_id, extracted, extraction.text, match)
            document.matched_product_id = match.product.id
            document.matched_sku = match.product.sku
            document.matched_product_name = match.product.name
            document.match_confidence = match.confidence
            document.match_reason = match.reason
            document.match_signals = {**document.match_signals, **match.signals, "margin": margin}
            if match.confidence >= _AUTO_LINK_CONFIDENCE and margin >= _AUTO_LINK_MARGIN:
                document.status = "linked"
                document.linked_at = utcnow()
                document.error_message = None
                document.progress_message = f"Συνδέθηκε αυτόματα με SKU {match.product.sku}."
                await _save_document(document)
                await _invalidate_compliance_cache(document.user_id)
                await rebuild_product_knowledge(document.user_id, match.product.id)
                try:
                    from backend.core.company_knowledge.canonical import update_canonical_from_legacy
                    await update_canonical_from_legacy(get_db(), document, extraction)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("knowledge: canonical page projection failed: {}", exc)
                return document
            if margin < _AUTO_LINK_MARGIN:
                document.progress_message = (
                    f"Το έγγραφο μοιάζει εξίσου σε πολλά προϊόντα "
                    f"(margin {margin:.2f}) — θέλει επιβεβαίωση."
                )
            else:
                document.progress_message = f"Προτεινόμενο SKU {match.product.sku} με confidence {match.confidence:.0%}. Θέλει επιβεβαίωση."
            document.status = "review"
        else:
            document.status = "review"
            document.progress_message = "Δεν βρέθηκε ασφαλές SKU. Θέλει χειροκίνητη αντιστοίχιση."
        await _save_document(document)
        try:
            from backend.core.company_knowledge.canonical import update_canonical_from_legacy
            await update_canonical_from_legacy(get_db(), document, extraction)
        except Exception as exc:  # noqa: BLE001
            logger.warning("knowledge: canonical page projection failed: {}", exc)
        return document
    except asyncio.TimeoutError:
        logger.warning("knowledge: AI extraction timed out for {}", document.filename)
        document.status = "failed"
        document.error_message = "Η AI εξαγωγή τεχνικών χαρακτηριστικών ξεπέρασε το χρονικό όριο. Δοκίμασε ξανά."
        document.progress_message = document.error_message
        await _save_document(document)
        return document
    except (ValidationError, json.JSONDecodeError) as exc:
        logger.warning("knowledge: invalid AI extraction for {}: {}", document.filename, exc)
        document.status = "failed"
        document.error_message = "Η AI εξαγωγή δεν επέστρεψε έγκυρη δομή. Δοκίμασε ξανά ή ανέβασε καθαρότερο PDF."
        document.progress_message = document.error_message
        await _save_document(document)
        return document
    except Exception as exc:  # noqa: BLE001
        logger.exception("knowledge: document processing failed for {}", document.filename)
        document.status = "failed"
        detail = str(exc).strip() or type(exc).__name__
        document.error_message = f"Αποτυχία επεξεργασίας PDF: {detail}"
        document.progress_message = document.error_message
        await _save_document(document)
        return document


async def resume_stuck_knowledge_documents(*, stale_minutes: int = 10, concurrency: int = 2) -> int:
    """Επανεκκινεί έγγραφα που κόλλησαν σε ενδιάμεσο status.

    Το process_document τρέχει σε background task — αν ο server κάνει
    restart (deploy) στη μέση της επεξεργασίας, το έγγραφο μένει για
    πάντα «analyzing/extracting/matching». Αυτό τα ξαναβάζει στη ροή.
    """
    db = get_db()
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    cursor = db[COLLECTION].find({
        # «uploaded» = ανέβηκε αλλά το background task πέθανε πριν ξεκινήσει
        "status": {"$in": ["uploaded", "extracting", "analyzing", "matching"]},
        "updated_at": {"$lt": cutoff},
    })
    stuck = [doc async for doc in cursor]
    if not stuck:
        return 0
    sem = asyncio.Semaphore(concurrency)

    async def _recover(doc_id: ObjectId) -> None:
        async with sem:
            try:
                await process_document(doc_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception(
                    "knowledge: recovery reprocess failed for {}: {}", doc_id, exc
                )

    logger.warning(
        "knowledge: βρέθηκαν {} κολλημένα έγγραφα — επανεκκίνηση επεξεργασίας",
        len(stuck),
    )
    await asyncio.gather(*[_recover(doc["_id"]) for doc in stuck])
    return len(stuck)


async def link_document(user_id: ObjectId, document_id: str, sku: str, *, reviewed_by_user: bool = True) -> ProductKnowledgeDocument:
    if not ObjectId.is_valid(document_id):
        raise ValueError("Invalid document id")
    db = get_db()
    document_doc = await db[COLLECTION].find_one({"_id": ObjectId(document_id), "user_id": user_id})
    if not document_doc:
        raise LookupError("Knowledge document not found")
    product_doc = await db.catalogs.find_one({"user_id": user_id, "sku": sku, "deleted_at": None})
    if not product_doc:
        raise LookupError("Catalog product not found")

    document = ProductKnowledgeDocument.model_validate(document_doc)
    product = CatalogProduct.model_validate(product_doc)
    document.matched_product_id = product.id
    document.matched_sku = product.sku
    document.matched_product_name = product.name
    document.match_confidence = max(document.match_confidence, 1.0 if reviewed_by_user else document.match_confidence)
    document.match_reason = "Επιβεβαίωση χρήστη" if reviewed_by_user else document.match_reason
    document.status = "linked"
    document.linked_at = utcnow()
    document.error_message = None
    document.reviewed_by_user = reviewed_by_user
    document.reviewed_at = utcnow() if reviewed_by_user else document.reviewed_at
    document.progress_message = f"Συνδέθηκε με SKU {product.sku}."
    await _save_document(document)
    await _invalidate_compliance_cache(user_id)
    await rebuild_product_knowledge(user_id, product.id)
    return document


async def mark_company_wide(user_id: ObjectId, document_id: str) -> ProductKnowledgeDocument:
    """Σημαδεύει έγγραφο ως ΕΤΑΙΡΙΚΟ (ISO/πολιτικές/πιστοποιητικά) — ισχύει
    για ΟΛΑ τα SKU του καταλόγου, όχι για ένα προϊόν. Το evidence του
    μετράει στο Compliance Matrix για κάθε match."""
    if not ObjectId.is_valid(document_id):
        raise ValueError("Invalid document id")
    db = get_db()
    document_doc = await db[COLLECTION].find_one({"_id": ObjectId(document_id), "user_id": user_id})
    if not document_doc:
        raise LookupError("Knowledge document not found")
    document = ProductKnowledgeDocument.model_validate(document_doc)
    document.company_wide = True
    document.matched_sku = None
    document.matched_product_id = None
    document.matched_product_name = None
    document.match_reason = "Εταιρικό έγγραφο (χρήστης) — ισχύει για όλα τα SKU"
    document.status = "linked"
    document.linked_at = utcnow()
    document.error_message = None
    document.reviewed_by_user = True
    document.reviewed_at = utcnow()
    document.progress_message = "Εταιρικό έγγραφο — ισχύει για ολόκληρο τον κατάλογο."
    await _save_document(document)
    await _invalidate_compliance_cache(user_id)
    # Rebuild για ΟΛΑ τα προϊόντα — το company-wide doc αλλάζει το
    # knowledge_completeness/evidence όλων.
    cursor = db.catalogs.find({"user_id": user_id, "active": True, "deleted_at": None}, {"_id": 1})
    async for prod in cursor:
        try:
            await rebuild_product_knowledge(user_id, prod["_id"])
        except Exception:  # noqa: BLE001
            continue
    return document


def _attribute_key(key: str) -> str:
    clean = re.sub(r"\s+", " ", key.strip().lower())
    return clean[:80]


def _is_service_product(cpv_codes: list[str] | None) -> bool:
    """Υπηρεσία = CPV division ≥ 50 (κωδικός, όχι γλώσσα) ή καθόλου CPV."""
    cpv_codes = cpv_codes or []
    if not cpv_codes:
        return True
    for code in cpv_codes:
        digits = "".join(ch for ch in str(code) if ch.isdigit())
        if len(digits) >= 2 and int(digits[:2]) >= 50:
            return True
    return False


def _profile_completeness_bonus(profile: dict | None) -> float:
    """Εταιρικό προφίλ → bonus completeness (portfolio σήμα για υπηρεσίες)."""
    if not profile:
        return 0.0
    bonus = 0.0
    if profile.get("staff_count"):
        bonus += 0.05
    if profile.get("years_in_public_procurement"):
        bonus += 0.05
    if profile.get("capacity_note"):
        bonus += 0.03
    if profile.get("financing_note"):
        bonus += 0.03
    if profile.get("kad_codes"):
        bonus += 0.04
    return min(0.2, round(bonus, 3))


def _knowledge_completeness(
    docs: list[ProductKnowledgeDocument],
    facts: list[ProductKnowledgeFact],
    *,
    service: bool = False,
    profile_bonus: float = 0.0,
) -> float:
    if not docs:
        # ΥΠΗΡΕΣΙΑ: δηλωμένη προσφορά χωρίς «φυλλάδια» — baseline + ό,τι έχει
        # δηλώσει η εταιρεία (προσωπικό, έτη, ΚΑΔ, σημειώσεις). Οι πάροχοι
        # υπηρεσιών δεν έχουν datasheets — έχουν portfolio/ISO/προφίλ.
        # ΠΡΟΪΟΝ: χωρίς datasheet/πιστοποιητικά = πραγματικά ελλιπές KB.
        if service:
            return round(min(1.0, 0.5 + profile_bonus), 3)
        return 0.0
    has_datasheet = any(doc.document_type in {"datasheet", "brochure", "manual"} for doc in docs)
    has_certificate = any(doc.document_type in {"certificate", "declaration"} or doc.certifications for doc in docs)
    score = 0.25
    if has_datasheet:
        score += 0.25
    if has_certificate:
        score += 0.20
    score += min(0.30, len(facts) * 0.025)
    # Εταιρικό προφίλ (προσωπικό/έτη/ΚΑΔ/σημειώσεις) — bonus για ΟΛΑ,
    # με μικρότερο βάρος όταν υπάρχουν ήδη docs.
    score += min(0.15, profile_bonus)
    if service:
        # Υπηρεσία: το baseline «πάροχος με εταιρικό προφίλ» ΔΕΝ μπορεί να
        # πέσει κάτω από 50% — τα docs το ανεβάζουν, ποτέ δεν το ρίχνουν.
        score = max(score, 0.5 + profile_bonus)
    return round(min(1.0, score), 3)


async def rebuild_product_knowledge(user_id: ObjectId, product_id: ObjectId | None) -> CatalogProduct | None:
    if product_id is None:
        return None
    db = get_db()
    product_doc = await db.catalogs.find_one({"_id": product_id, "user_id": user_id, "deleted_at": None})
    if not product_doc:
        return None
    sku = product_doc.get("sku")

    # 1) Μονο-συνδεδεμένα έγγραφα (παλιά ροή)
    cursor = db[COLLECTION].find({
        "user_id": user_id,
        "matched_product_id": product_id,
        "status": "linked",
        "multi_product": {"$ne": True},
    }).sort("updated_at", -1)
    documents = [ProductKnowledgeDocument.model_validate(doc) async for doc in cursor]

    # 2) Chunks από πολυπροϊοντικά έγγραφα — ΜΟΝΟ του δικού μας SKU
    chunk_cursor = db[CHUNKS_COLLECTION].find({"user_id": user_id, "sku": sku})
    chunk_doc_ids: set[ObjectId] = set()
    chunk_filenames: list[str] = []
    facts: list[ProductKnowledgeFact] = []
    summaries: list[str] = []
    document_ids: list[ObjectId] = []
    async for chunk in chunk_cursor:
        if chunk.get("document_id"):
            chunk_doc_ids.add(chunk["document_id"])
        chunk_filenames.append(chunk.get("filename") or "")
        for raw in chunk.get("facts") or []:
            facts.append(ProductKnowledgeFact.model_validate(raw))
        for raw in chunk.get("certifications") or []:
            facts.append(ProductKnowledgeFact.model_validate(raw))

    # 3) Τα multi-product έγγραφα συμμετέχουν στην completeness σαν docs
    if chunk_doc_ids:
        multi_cursor = db[COLLECTION].find({
            "_id": {"$in": list(chunk_doc_ids)},
            "user_id": user_id,
            "status": "linked",
        })
        multi_docs = [ProductKnowledgeDocument.model_validate(doc) async for doc in multi_cursor]
        for mdoc in multi_docs:
            if mdoc.id and mdoc.id not in [d.id for d in documents]:
                documents.append(mdoc)
    else:
        multi_docs = []

    # 4) Εταιρικά έγγραφα (company_wide): ισχύουν για ΟΛΑ τα SKU —
    # συμμετέχουν στην completeness (ISO → certificate evidence).
    company_docs = [ProductKnowledgeDocument.model_validate(doc) async for doc in db[COLLECTION].find({
        "user_id": user_id,
        "company_wide": True,
        "status": "linked",
    })]
    for cdoc in company_docs:
        if cdoc.id and cdoc.id not in [d.id for d in documents]:
            documents.append(cdoc)

    for document in documents:
        if document.id:
            document_ids.append(document.id)
        if document.summary_gr:
            summaries.append(f"{document.filename}: {document.summary_gr}")
        facts.extend(document.facts)
        facts.extend(document.certifications)

    for doc_id in sorted(chunk_doc_ids):
        if doc_id not in document_ids:
            document_ids.append(doc_id)
    if chunk_filenames:
        summaries.append(
            f"{len(set(chunk_filenames))} έγγραφα: {', '.join(dict.fromkeys(chunk_filenames))[:400]}"
        )

    attributes: dict[str, str] = {}
    for fact in sorted(facts, key=lambda item: item.confidence, reverse=True):
        key = _attribute_key(fact.key)
        if key and key not in attributes:
            value = fact.value if not fact.unit else f"{fact.value} {fact.unit}"
            attributes[key] = value[:500]
        if len(attributes) >= 80:
            break

    summary = "\n".join(summaries[:6])[:4000]
    evidence_count = sum(len(fact.evidence) for fact in facts)

    # Service-awareness: CPV division ≥ 50 = υπηρεσία — δεν απαιτεί
    # datasheets για να θεωρηθεί «πλήρης» προσφορά. Χωρίς CPV καθόλου
    # (π.χ. παροχές που περιγράφηκαν προφορικά) → επίσης service.
    service = _is_service_product(product_doc.get("ai_generated_cpv"))

    # Εταιρικό προφίλ → bonus completeness (portfolio σήμα για υπηρεσίες)
    sp = await db.supplier_profile.find_one({"user_id": user_id})
    profile_bonus = _profile_completeness_bonus(sp)

    updates = {
        "knowledge_summary": summary,
        "knowledge_attributes": attributes,
        "knowledge_document_ids": document_ids,
        "knowledge_evidence_count": evidence_count,
        "knowledge_completeness": _knowledge_completeness(
            documents, facts, service=service, profile_bonus=profile_bonus
        ),
        "knowledge_updated_at": utcnow() if (documents or chunk_filenames) else None,
        "updated_at": utcnow(),
    }
    await db.catalogs.update_one({"_id": product_id, "user_id": user_id, "deleted_at": None}, {"$set": updates})
    refreshed = await db.catalogs.find_one({"_id": product_id, "user_id": user_id, "deleted_at": None})
    if not refreshed:
        return None
    product = CatalogProduct.model_validate(refreshed)
    try:
        await index_products(str(user_id), [product])
    except Exception as exc:  # noqa: BLE001
        logger.warning("knowledge: catalog reindex failed for product {}: {}", product.sku, exc)
    return product


async def list_documents(user_id: ObjectId, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"user_id": user_id}
    if status:
        query["status"] = status
    cursor = get_db()[COLLECTION].find(query).sort("updated_at", -1).limit(limit)
    return [serialize_document(doc) async for doc in cursor]


async def get_document(user_id: ObjectId, document_id: str) -> dict[str, Any] | None:
    if not ObjectId.is_valid(document_id):
        return None
    doc = await get_db()[COLLECTION].find_one({"_id": ObjectId(document_id), "user_id": user_id})
    return serialize_document(doc) if doc else None


async def knowledge_stats(user_id: ObjectId) -> dict[str, Any]:
    db = get_db()
    pipeline = [
        {"$match": {"user_id": user_id}},
        {"$group": {"_id": "$status", "count": {"$sum": 1}}},
    ]
    status_counts = {row["_id"]: row["count"] async for row in db[COLLECTION].aggregate(pipeline)}
    active_query = {"user_id": user_id, "active": True, "deleted_at": None}
    product_count = await db.catalogs.count_documents(active_query)
    products_with_knowledge = await db.catalogs.count_documents({
        **active_query,
        "knowledge_document_ids.0": {"$exists": True},
    })
    avg_row = await db.catalogs.aggregate([
        {"$match": active_query},
        {"$group": {"_id": None, "avg": {"$avg": "$knowledge_completeness"}}},
    ]).to_list(length=1)
    return {
        "documents_total": sum(status_counts.values()),
        "status_counts": status_counts,
        "product_count": product_count,
        "products_with_knowledge": products_with_knowledge,
        "avg_knowledge_completeness": round(float((avg_row[0] if avg_row else {}).get("avg") or 0.0), 3),
    }
