"""Convert raw extracted text (PDF / web / chat) into a structured product list.

Uses DeepSeek with `response_format=json_object` to enforce structured output.
For large inputs we chunk the text and run chunks concurrently (bounded), then merge + dedupe.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import orjson
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.core.jina.client import segment_text
from backend.models.catalog import ProductDraft
from backend.models.ingestion import LLMCall

MAX_CHARS_PER_CHUNK = 1_600   # focused chunks keep JSON responses reliable and fast
CHUNK_OVERLAP_CHARS = 180     # overlap so SKUs at boundaries aren't lost
MAX_PRODUCTS_PER_CHUNK = 6    # compact responses avoid truncated JSON from dense catalogs
CHUNK_CONCURRENCY = 2         # local UX: prefer reliable extraction over parallel overload
MAX_OUTPUT_TOKENS = 8192      # room for 6 verbose product records (V4-Pro output budget)
EMPTY_RETRY = 2               # retry up to 2x on empty/invalid response
PER_CALL_TIMEOUT_SEC = 140.0  # hard cap per LLM call — prevents stuck slots
MAX_SEMANTIC_CHUNKS_WITHOUT_PACKING = 12

SYSTEM_PROMPT = (
    "Κάθε εγγραφή μπορεί να είναι προϊόν, υπηρεσία ή έργο. "
    "Είσαι ειδικός εξαγωγής δομημένων δεδομένων από εμπορικά κείμενα. "
    "Δουλειά σου: να εντοπίσεις ΠΡΑΓΜΑΤΙΚΑ προϊόντα/υπηρεσίες που πουλάει μια εταιρεία "
    "με βάση το παρακάτω κείμενο (κατάλογος, datasheet, website, chat). "
    "Επιστρέφεις ΑΥΣΤΗΡΑ JSON. ΔΕΝ εφευρίσκεις προϊόντα που δεν τεκμηριώνονται στο κείμενο. "
    "Όπου λείπει στοιχείο, χρησιμοποίησε null ή κενό string. "
    "Όλα τα ονόματα/περιγραφές παραμένουν στην αρχική τους γλώσσα."
)

USER_INSTRUCTIONS = """\
Από το παρακάτω κείμενο εξήγαγε τα προϊόντα/υπηρεσίες που πουλάει η εταιρεία.

Για κάθε προϊόν/υπηρεσία/έργο δώσε:
- sku: μοναδικός κωδικός (αν δεν υπάρχει, κατασκεύασε σύντομο slug από το όνομα).
- name: εμπορικό όνομα.
- kind: "product" ή "service" (τα έργα/υπηρεσίες → service).
- category: κατηγορία (π.χ. "Servers", "Κατασκευές", "Ενέργεια", "Υπηρεσίες"). null αν άγνωστο.
- manufacturer: κατασκευαστής/brand. null αν άγνωστο.
- description: 1-3 προτάσεις περιγραφής βάσει κειμένου.
- technical_specs: τεχνικά χαρακτηριστικά συμπυκνωμένα (κενό αν δεν υπάρχουν).
- confidence: 0.0-1.0 (πόσο σίγουρος είσαι ότι είναι πραγματικό προϊόν).
- needs_review: true αν λείπουν κρίσιμα στοιχεία ή υπάρχει αμφιβολία.

Κράτα το JSON συμπαγές: description έως 25 λέξεις, technical_specs έως 180 χαρακτήρες.

Επιστροφή ΑΥΣΤΗΡΑ ως JSON αυτής της μορφής:
{{"products": [{{"sku": "...", "name": "...", "kind": "product", "category": null, "manufacturer": null,
"description": "...", "technical_specs": "", "confidence": 0.0, "needs_review": false}}]}}

Όχι markdown, όχι σχόλια, μόνο JSON.
Μην αφήσεις μισοτελειωμένο string ή μισοτελειωμένο JSON.
Μέγιστος αριθμός προϊόντων ανά απάντηση: {max_products}.

ΚΕΙΜΕΝΟ:
---
{text}
---
"""


@dataclass
class NormalizationResult:
    drafts: list[ProductDraft]
    llm_calls: list[LLMCall]
    total_cost_eur: float
    failed_chunks: list[int]


def _with_overlap(chunks: list[str], overlap: int) -> list[str]:
    if overlap <= 0 or len(chunks) <= 1:
        return chunks
    overlapped: list[str] = [chunks[0]]
    for index in range(1, len(chunks)):
        prev_tail = chunks[index - 1][-overlap:]
        overlapped.append(prev_tail + "\n" + chunks[index])
    return overlapped


def _pack_text_segments(
    segments: list[str],
    *,
    max_chars: int,
    overlap: int,
) -> list[str]:
    packed: list[str] = []
    current = ""
    step = max(1, max_chars - overlap)
    for raw_segment in segments:
        segment = raw_segment.strip()
        if not segment:
            continue
        if len(segment) > max_chars:
            if current:
                packed.append(current)
                current = ""
            for start in range(0, len(segment), step):
                part = segment[start : start + max_chars].strip()
                if part:
                    packed.append(part)
            continue
        candidate = f"{current}\n\n{segment}" if current else segment
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            packed.append(current)
        current = segment
    if current:
        packed.append(current)
    return _with_overlap(packed, overlap)


def _chunk_text(text: str, max_chars: int = MAX_CHARS_PER_CHUNK,
                overlap: int = CHUNK_OVERLAP_CHARS) -> list[str]:
    """Split text into overlapping chunks. Overlap ensures product entries that
    span chunk boundaries are seen in full by at least one chunk."""
    if len(text) <= max_chars:
        return [text]

    settings = get_settings()
    if settings.jina_segmenter_enabled:
        try:
            segmented = segment_text(
                content=text,
                return_chunks=True,
                return_tokens=False,
                max_chunk_length=min(max_chars, settings.jina_segmenter_max_chunk_chars),
            )
            semantic_chunks = [chunk for chunk in segmented.chunks if chunk.strip()]
            covered_chars = sum(len(chunk) for chunk in semantic_chunks)
            if len(semantic_chunks) > 1 and covered_chars >= int(len(text) * 0.75):
                if len(semantic_chunks) > MAX_SEMANTIC_CHUNKS_WITHOUT_PACKING:
                    packed_chunks = _pack_text_segments(
                        semantic_chunks,
                        max_chars=max_chars,
                        overlap=overlap,
                    )
                    logger.info(
                        "Jina Segmenter split {} chars into {} segment(s), packed into {} chunk(s), tokens={}",
                        len(text), len(semantic_chunks), len(packed_chunks), segmented.num_tokens,
                    )
                    return packed_chunks
                semantic_chunks = _with_overlap(semantic_chunks, overlap)
                logger.info(
                    "Jina Segmenter split {} chars into {} chunk(s), tokens={}",
                    len(text), len(semantic_chunks), segmented.num_tokens,
                )
                return semantic_chunks
            logger.debug(
                "Jina Segmenter coverage too low: chunks={} covered={} text={}",
                len(semantic_chunks), covered_chars, len(text),
            )
        except Exception as exc:
            logger.warning("Jina Segmenter failed during catalog chunking: {}", exc)

    chunks: list[str] = []
    # Try to split on PAGE markers first (preserve semantic boundaries)
    parts = text.split("\n\n[PAGE")
    if len(parts) > 1:
        rebuilt = [parts[0]] + ["[PAGE" + p for p in parts[1:]]
    else:
        rebuilt = [text]

    buf = ""
    for piece in rebuilt:
        if len(buf) + len(piece) + 2 <= max_chars:
            buf = (buf + "\n\n" + piece) if buf else piece
        else:
            if buf:
                chunks.append(buf)
            if len(piece) <= max_chars:
                buf = piece
            else:
                # hard split with overlap
                step = max(1, max_chars - overlap)
                for i in range(0, len(piece), step):
                    chunks.append(piece[i : i + max_chars])
                buf = ""
    if buf:
        chunks.append(buf)

    # Add overlap between adjacent semantic chunks (tail of prev → head of next)
    return _with_overlap(chunks, overlap)


def build_catalog_text_chunks(text: str) -> list[str]:
    return _chunk_text(text)


def _safe_parse_json(content: str) -> dict:
    content = content.strip()
    if content.startswith("```"):
        # Strip markdown fence
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return orjson.loads(content)
    except Exception:
        return json.loads(content)


# Ασυνήθιστοι χαρακτήρες που δείχνουν προβληματική εξαγωγή (κλάσματα
# Unicode, ιντσάκια, RTL κλπ) — ρίχνουν τη βεβαιότητα.
_WEIRD_CHARS = set("½¼¾°²³″\u200e\u200f")


_SERVICE_TERMS = (
    "υπηρεσ", "έργο", "εργο", "κατασκευ", "οδοποι", "εγκαταστ",
    "συντηρησ", "μελέτ", "μελετ", "service", "works", "maintenance",
    "installation", "consulting", "audit", "support",
)


def _infer_kind(raw: dict) -> str:
    value = str(raw.get("kind") or "").strip().lower()
    if value in ("product", "service"):
        return value
    text = " ".join(str(raw.get(k) or "") for k in
                      ("name", "category", "description")).casefold()
    return "service" if any(t in text for t in _SERVICE_TERMS) else "product"


def _compute_confidence(raw: dict) -> float:
    """Ντετερμινιστικό confidence από πραγματικά σήματα (ΟΧΙ σταθερά).

    Πληρότητα υποχρεωτικών πεδίων + ποιότητα κειμένου + ανάγκη review.
    """
    name = str(raw.get("name") or "").strip()
    manufacturer = str(raw.get("manufacturer") or "").strip()
    description = str(raw.get("description") or "").strip()
    specs = str(raw.get("technical_specs") or "").strip()
    base = 0.45
    if len(name) >= 4:
        base += 0.12
    if manufacturer:
        base += 0.08
    if len(description) >= 20:
        base += 0.12
    if specs:
        base += 0.10
    if bool(raw.get("needs_review")):
        base -= 0.12
    blob = " ".join([name, manufacturer, description, specs])
    weird = sum(1 for ch in blob if ch in _WEIRD_CHARS or ord(ch) > 0x2100)
    base -= min(0.10, weird * 0.02)
    return round(min(0.98, max(0.05, base)), 2)


def _coerce_drafts(payload: dict) -> list[ProductDraft]:
    items = payload.get("products") or payload.get("items") or []
    drafts: list[ProductDraft] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        try:
            drafts.append(ProductDraft(
                sku=str(raw.get("sku") or "").strip() or _slug(raw.get("name", "")),
                name=str(raw.get("name") or "").strip(),
                category=(raw.get("category") or None),
                manufacturer=(raw.get("manufacturer") or None),
                description=str(raw.get("description") or "").strip(),
                technical_specs=str(raw.get("technical_specs") or "").strip(),
            kind=_infer_kind(raw),
                confidence=_compute_confidence(raw),
                needs_review=bool(raw.get("needs_review") or False),
            ))
        except Exception as e:
            logger.warning("Skipping malformed product entry: {} ({})", raw, e)
    return drafts


def _slug(name: str) -> str:
    import re
    s = re.sub(r"[^\w\-]+", "-", name.strip(), flags=re.UNICODE)
    s = re.sub(r"-+", "-", s).strip("-")
    return (s[:48] or "item").upper()


def _paragraphs(text: str) -> list[list[str]]:
    paragraphs: list[list[str]] = []
    current: list[str] = []
    for raw_line in (text or "").splitlines():
        line = " ".join(raw_line.strip().split())
        if not line:
            if current:
                paragraphs.append(current)
                current = []
            continue
        current.append(line)
    if current:
        paragraphs.append(current)
    return paragraphs


def _looks_like_category(lines: list[str]) -> bool:
    if len(lines) != 1:
        return False
    line = lines[0]
    lowered = line.casefold()
    if len(line) < 4 or len(line) > 90:
        return False
    blocked = (
        "medsupply", "καταλογ", "λεωφ", "τηλ", "αφμ", "κωδ", "πλήθος",
        "παράδοση", "πληρωμή", "εγγύηση", "επιστροφ", "συμμετοχή",
    )
    if any(term in lowered for term in blocked):
        return False
    if ":" in line or "|" in line or "\t" in line:
        return False
    return True


def _parse_structured_product_block(lines: list[str], category: str | None) -> ProductDraft | None:
    tech_index = next((index for index, line in enumerate(lines) if line.casefold().startswith("tech specs:")), None)
    if tech_index is None or tech_index < 2:
        return None
    name = lines[0].strip()
    if not name or len(name) < 4:
        return None
    english_name = lines[1].strip() if tech_index >= 2 else ""
    description_lines = lines[2:tech_index]
    description = " ".join(part for part in ([english_name] + description_lines) if part).strip()
    technical_specs = lines[tech_index].split(":", 1)[1].strip()
    if tech_index + 1 < len(lines):
        technical_specs = " ".join([technical_specs, *lines[tech_index + 1:]]).strip()
    return ProductDraft(
        sku=_slug(name),
        name=name,
        category=category,
        manufacturer=None,
        description=description,
        technical_specs=technical_specs,
        confidence=_compute_confidence({
            "name": name,
            "description": description,
            "technical_specs": technical_specs,
        }),
        needs_review=False,
    )


_SKU_PRICE_RE = re.compile(
    r"^(?P<sku>[A-Z0-9][A-Z0-9-]{2,})\s+(?P<manufacturer>.+?)\s+€\s*[\d.,]+",
    re.IGNORECASE,
)
_SKU_ONLY_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,}$", re.IGNORECASE)
_MANUFACTURER_PRICE_RE = re.compile(r"^(?P<manufacturer>.+?)\s+€\s*[\d.,]+", re.IGNORECASE)
_CATEGORY_CODE_RE = re.compile(r"^\d{2}\.\s+")


def _is_sku_price_line(line: str) -> bool:
    return bool(_SKU_PRICE_RE.match(line.strip()))


def _product_marker_at(lines: list[str], index: int) -> tuple[str, str | None, int] | None:
    line = lines[index].strip()
    match = _SKU_PRICE_RE.match(line)
    if match:
        return match.group("sku").upper().strip(), match.group("manufacturer").strip() or None, index + 1
    if index + 1 >= len(lines) or not _SKU_ONLY_RE.match(line):
        return None
    next_match = _MANUFACTURER_PRICE_RE.match(lines[index + 1].strip())
    if not next_match:
        return None
    return line.upper().strip(), next_match.group("manufacturer").strip() or None, index + 2


def _is_product_marker_at(lines: list[str], index: int) -> bool:
    return _product_marker_at(lines, index) is not None


def _is_category_code_line(line: str) -> bool:
    return bool(_CATEGORY_CODE_RE.match(line.strip()))


def _extract_sku_catalog_drafts(text: str) -> list[ProductDraft]:
    lines = [" ".join(line.strip().split()) for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    drafts: list[ProductDraft] = []
    current_category: str | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("[PAGE"):
            index += 1
            continue
        if _is_category_code_line(line):
            category_candidates: list[str] = []
            index += 1
            while index < len(lines):
                candidate = lines[index]
                if _is_product_marker_at(lines, index) or _is_category_code_line(candidate) or candidate.startswith("[PAGE"):
                    break
                if _looks_like_category([candidate]):
                    category_candidates.append(candidate)
                index += 1
            if category_candidates:
                current_category = category_candidates[-1]
            continue

        marker = _product_marker_at(lines, index)
        if not marker:
            index += 1
            continue

        sku, manufacturer, index = marker
        block: list[str] = []
        while index < len(lines):
            candidate = lines[index]
            if _is_product_marker_at(lines, index) or _is_category_code_line(candidate):
                break
            if not candidate.startswith("[PAGE"):
                block.append(candidate)
            index += 1

        while block and re.fullmatch(r"[A-Z0-9]{1,3}", block[0], flags=re.IGNORECASE):
            block.pop(0)

        draft = _parse_structured_product_block(block, current_category)
        if draft is None:
            continue
        draft.sku = sku
        draft.manufacturer = manufacturer
        drafts.append(draft)
    return _dedupe(drafts)


def _extract_structured_catalog_drafts(text: str) -> list[ProductDraft]:
    sku_drafts = _extract_sku_catalog_drafts(text)
    if len(sku_drafts) >= 5:
        return sku_drafts

    drafts: list[ProductDraft] = []
    current_category: str | None = None
    for paragraph in _paragraphs(text):
        if _looks_like_category(paragraph):
            current_category = paragraph[0]
            continue
        draft = _parse_structured_product_block(paragraph, current_category)
        if draft is not None:
            drafts.append(draft)
    return _dedupe(drafts)


def _dedupe(drafts: list[ProductDraft]) -> list[ProductDraft]:
    """Dedupe by SKU AND by normalized (name + manufacturer) — overlapping
    chunks may produce the same product with slightly different SKU slugs."""
    import re

    def _norm(s: str) -> str:
        s = (s or "").lower().strip()
        s = re.sub(r"\s+", " ", s)
        s = re.sub(r"[^\w\s]", "", s, flags=re.UNICODE)
        return s

    seen_sku: dict[str, ProductDraft] = {}
    seen_name: dict[str, ProductDraft] = {}
    out: list[ProductDraft] = []
    for d in drafts:
        if not d.name:
            continue
        sku_k = d.sku.upper().strip()
        name_k = _norm(d.name) + "|" + _norm(d.manufacturer or "")
        existing = seen_sku.get(sku_k) or seen_name.get(name_k)
        if existing is not None:
            # Keep entry with higher confidence; merge missing fields from the other.
            if d.confidence > existing.confidence:
                # promote new
                if not d.manufacturer and existing.manufacturer:
                    d.manufacturer = existing.manufacturer
                if not d.category and existing.category:
                    d.category = existing.category
                if not d.technical_specs and existing.technical_specs:
                    d.technical_specs = existing.technical_specs
                # replace in lookups
                idx_old = out.index(existing)
                out[idx_old] = d
                seen_sku[d.sku.upper().strip()] = d
                seen_name[_norm(d.name) + "|" + _norm(d.manufacturer or "")] = d
            else:
                if not existing.manufacturer and d.manufacturer:
                    existing.manufacturer = d.manufacturer
                if not existing.category and d.category:
                    existing.category = d.category
                if not existing.technical_specs and d.technical_specs:
                    existing.technical_specs = d.technical_specs
            continue
        seen_sku[sku_k] = d
        seen_name[name_k] = d
        out.append(d)
    return out


async def normalize_text_to_products(
    text: str,
    *,
    model: str,
    purpose_label: str = "ingestion_normalize",
    progress_cb: Callable[[int, int], Awaitable[None]] | None = None,
    precomputed_chunks: list[str] | None = None,
) -> NormalizationResult:
    """Send raw text to DeepSeek and return structured product drafts.

    Chunks the text and processes them concurrently (bounded by CHUNK_CONCURRENCY).
    `progress_cb(done, total)` is invoked after every chunk completes so callers
    can update UI progress in real time.
    """
    text = (text or "").strip()
    if not text:
        return NormalizationResult(drafts=[], llm_calls=[], total_cost_eur=0.0, failed_chunks=[])

    chunks = precomputed_chunks if precomputed_chunks is not None else _chunk_text(text)
    chunks = [chunk for chunk in chunks if chunk.strip()]
    total = len(chunks)

    structured_drafts = _extract_structured_catalog_drafts(text)
    if len(structured_drafts) >= 5:
        logger.info(
            "Structured catalog extraction found {} product draft(s); skipping LLM extraction chunks",
            len(structured_drafts),
        )
        if progress_cb is not None:
            try:
                await progress_cb(total, total)
            except Exception as e:
                logger.warning("progress_cb failed: {}", e)
        return NormalizationResult(
            drafts=structured_drafts,
            llm_calls=[],
            total_cost_eur=0.0,
            failed_chunks=[],
        )

    client = get_llm_client()
    logger.info(
        "Normalizing {} chars in {} chunk(s), chunk_chars={}, concurrency={}",
        len(text), total, MAX_CHARS_PER_CHUNK, CHUNK_CONCURRENCY,
    )

    sem = asyncio.Semaphore(CHUNK_CONCURRENCY)
    done_counter = {"n": 0}
    lock = asyncio.Lock()

    async def _process_chunk(idx: int, chunk: str) -> tuple[list[ProductDraft], LLMCall | None, bool]:
        from datetime import datetime, timezone
        prompt = USER_INSTRUCTIONS.format(text=chunk, max_products=MAX_PRODUCTS_PER_CHUNK)
        async with sem:
            attempts = 0
            content = ""
            in_tok = out_tok = 0
            dur_ms = 0
            cost = 0.0
            payload: dict | None = None
            while attempts <= EMPTY_RETRY:
                attempts += 1
                t0 = time.perf_counter()
                try:
                    resp = await asyncio.wait_for(
                        client.chat.completions.create(
                            model=model,
                            messages=[
                                {"role": "system", "content": SYSTEM_PROMPT},
                                {"role": "user", "content": prompt},
                            ],
                            response_format={"type": "json_object"},
                            temperature=0.1,
                            max_tokens=MAX_OUTPUT_TOKENS,
                            extra_body=NO_THINKING,
                        ),
                        timeout=PER_CALL_TIMEOUT_SEC,
                    )
                except asyncio.TimeoutError:
                    logger.warning("Chunk {} hard-timeout after {}s (attempt {})",
                                   idx, PER_CALL_TIMEOUT_SEC, attempts)
                    if attempts <= EMPTY_RETRY:
                        continue
                    break
                except Exception as e:
                    msg = str(e).lower()
                    is_rate = "429" in msg or "rate" in msg or "overload" in msg
                    if is_rate and attempts <= EMPTY_RETRY:
                        backoff = 2.0 * attempts
                        logger.warning("Chunk {} rate-limited (attempt {}), backing off {}s", idx, attempts, backoff)
                        await asyncio.sleep(backoff)
                        continue
                    logger.error("LLM call failed for chunk {} (attempt {}): {}", idx, attempts, e)
                    break
                dur_ms = int((time.perf_counter() - t0) * 1000)
                usage = resp.usage
                in_tok = (getattr(usage, "prompt_tokens", 0) or 0)
                out_tok = (getattr(usage, "completion_tokens", 0) or 0)
                cost = estimate_cost_eur(model, in_tok, out_tok)
                content = (resp.choices[0].message.content or "").strip()
                if not content:
                    logger.warning("Chunk {} returned empty content (attempt {})", idx, attempts)
                    await asyncio.sleep(0.5)
                    continue
                try:
                    payload = _safe_parse_json(content)
                    break
                except Exception as e:
                    logger.warning("JSON parse failed (chunk {} attempt {}): {} :: {!r}",
                                   idx, attempts, e, content[:200])
                    payload = None
                    continue

            call = LLMCall(
                model=model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_eur=cost,
                purpose=f"{purpose_label}_chunk_{idx}",
                timestamp=datetime.now(timezone.utc),
                duration_ms=dur_ms,
            ) if in_tok or out_tok else None

            failed = payload is None
            drafts = _coerce_drafts(payload) if payload else []

        # progress notification (outside semaphore)
        async with lock:
            done_counter["n"] += 1
            done = done_counter["n"]
        if progress_cb is not None:
            try:
                await progress_cb(done, total)
            except Exception as e:
                logger.warning("progress_cb failed: {}", e)
        logger.info("Chunk {}/{} done — {} drafts, {} in_tok, {} out_tok",
                    idx, total, len(drafts), in_tok, out_tok)
        return drafts, call, failed

    results = await asyncio.gather(
        *[_process_chunk(i + 1, c) for i, c in enumerate(chunks)],
        return_exceptions=False,
    )

    all_drafts: list[ProductDraft] = []
    calls: list[LLMCall] = []
    total_cost = 0.0
    failed_chunks: list[int] = []
    for idx, (drafts, call, failed) in enumerate(results, start=1):
        all_drafts.extend(drafts)
        if failed:
            failed_chunks.append(idx)
        if call is not None:
            calls.append(call)
            total_cost += call.cost_eur

    deduped = _dedupe(all_drafts)
    logger.info("Normalize → {} drafts ({} after dedupe), failed_chunks={}, cost=€{:.4f}",
                len(all_drafts), len(deduped), failed_chunks, total_cost)
    return NormalizationResult(
        drafts=deduped,
        llm_calls=calls,
        total_cost_eur=total_cost,
        failed_chunks=failed_chunks,
    )
