"""FundSense — Call Brief (Document Intelligence v1, deterministic).

Δομημένη σύνοψη πρόσκλησης από τα **επίσημα πεδία της πηγής** (SEDIA):
specific objective, destination, topic conditions, keywords και **σύνδεσμο
στο επίσημο έγγραφο** (esST_URL + checksum). Καμία ερμηνεία, καμία επινόηση:
μόνο αποσπάσματα της πηγής, με καθαρισμό HTML.
"""
from __future__ import annotations

import html as html_module
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

BRIEFS = "fs_call_briefs"
_MAX_EXTRACT = 4000


def clean_text(value: Any) -> str:
    """Καθαρισμός HTML/whitespace από πεδία πηγής (χωρίς μετασχηματισμό)."""
    if value is None:
        return ""
    text = str(value)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_module.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # artifacts από raw metadata (π.χ. `"> Conditions`) — μόνο στην αρχή γραμμής
    text = re.sub(r'(?m)^[\s"\'>`]+', "", text)
    return text.strip()[:_MAX_EXTRACT]


def _as_text(value: Any) -> str:
    if isinstance(value, list):
        return clean_text(" · ".join(str(v) for v in value if v))
    return clean_text(value)


def build_call_brief(opportunity: dict[str, Any]) -> dict[str, Any]:
    """Καθαρή συνάρτηση: opportunity doc → δομημένο brief (testable).

    Επιστρέφει ΜΟΝΟ πεδία που υπάρχουν στην πηγή — τα υπόλοιπα λείπουν
    (καμία εικασία).
    """
    raw = opportunity.get("raw") or {}
    extracts: list[dict[str, str]] = []

    objective = _as_text(raw.get("specificObjective"))
    if objective:
        extracts.append({
            "key": "objective",
            "title": "Ειδικός στόχος (απόσπασμα πηγής)",
            "text": objective,
        })
    destination = (_as_text(raw.get("destinationDescription"))
                   or _as_text(raw.get("destinationDetails")))
    if destination:
        extracts.append({
            "key": "destination",
            "title": "Destination (απόσπασμα πηγής)",
            "text": destination,
        })
    conditions = _as_text(raw.get("topicConditions"))
    if conditions:
        extracts.append({
            "key": "conditions",
            "title": "Συνθήκες συμμετοχής (απόσπασμα πηγής)",
            "text": conditions,
        })

    documents: list[dict[str, Any]] = []
    for doc in (raw.get("call_documents") or []):
        if isinstance(doc, dict) and doc.get("url"):
            documents.append({
                "name": doc.get("name") or "Call document",
                "url": str(doc["url"]),
                "kind": doc.get("kind") or "document",
                "checksum": None,
            })
    if not documents:
        url = raw.get("esST_URL")
        if url and is_document_url(str(url)):
            documents.append({
                "name": raw.get("esST_FileName") or "Call document",
                "url": str(url),
                "kind": "document",
                "checksum": raw.get("esST_checksum"),
            })

    return {
        "source_id": opportunity.get("source_id"),
        "title": opportunity.get("title"),
        "call_title": _as_text(raw.get("callTitle")) or None,
        "deadline": opportunity.get("deadline").isoformat()
        if isinstance(opportunity.get("deadline"), datetime)
        else (str(opportunity["deadline"]) if opportunity.get("deadline")
              else None),
        "program": opportunity.get("program"),
        "url": opportunity.get("source_url"),
        "keywords": raw.get("keywords") or [],
        "extracts": extracts,
        "documents": documents,
        "method": "source_fields",
        "note": ("Τα αποσπάσματα είναι αυτούσια πεδία της επίσημης πηγής "
                 "(SEDIA) — καμία ερμηνεία/σύνοψη από το σύστημα."),
    }


async def get_or_build_brief(db: Any, source_id: str) -> dict[str, Any] | None:
    opportunity = await db["fs_opportunities"].find_one(
        {"source_id": str(source_id)})
    if not opportunity:
        return None
    brief = build_call_brief(opportunity)
    now = datetime.now(timezone.utc)
    brief["generated_at"] = now.isoformat()
    try:
        await db[BRIEFS].update_one(
            {"source_id": str(source_id)},
            {"$set": {**brief, "updated_at": now},
             "$setOnInsert": {"created_at": now}},
            upsert=True)
    except Exception:  # noqa: BLE001 — το brief επιστρέφεται ούτως ή άλλως
        pass
    return brief


def has_extracts(brief: dict[str, Any]) -> bool:
    return bool(brief.get("extracts") or brief.get("documents"))


# ── Document Intelligence v2 — PDF/OCR + LLM δομημένη εξαγωγή ────────────────

import hashlib  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402

from loguru import logger  # noqa: E402

_DOC_CACHE = Path(os.environ.get(
    "FS_DOC_CACHE_DIR", "/var/www/tendersense/cache/fs_docs"))
_DEEP_MODEL = "deepseek-flash"
_DOC_EXT_RX = re.compile(r"\.(pdf|docx?|xlsx?)(\?|$)", re.I)
_MAX_DOC_CHARS = 24000

_DEEP_SYSTEM = {
    "el": ("Εξάγεις δομημένα στοιχεία πρόσκλησης χρηματοδότησης ΑΠΟΚΛΕΙΣΤΙΚΑ από "
           "το κείμενο του επίσημου εγγράφου. Κάθε στοιχείο συνοδεύεται από "
           "ΑΥΤΟΥΣΙΟ απόσπασμα (quote). Ό,τι δεν υπάρχει στο κείμενο το "
           "αφήνεις κενό — μην επινοήσεις τίποτα."),
    "en": ("Extract structured funding-call fields EXCLUSIVELY from the "
           "official document text. Every item carries a VERBATIM quote. "
           "Anything not present stays empty — never invent."),
}


def is_document_url(url: str) -> bool:
    return bool(_DOC_EXT_RX.search(str(url or "")))


def _html_text(html: str, *, max_chars: int) -> str:
    text = html_module.unescape(re.sub(r"<[^>]+>", " ", html))
    return re.sub(r"\s+", " ", text).strip()[:max_chars]


async def extract_source_document(
    url: str, *, max_chars: int = _MAX_DOC_CHARS,
) -> dict[str, Any] | None:
    """Κατεβάζει επίσημο έγγραφο: PDF (pdfplumber→pypdf→Tesseract OCR) ή HTML.

    Επιστρέφει {text, method, pages, ocr_pages, checksum, url} ή None.
    """
    if not url:
        return None
    if is_document_url(url):
        try:
            from backend.core.documents.pdf_extractor import (
                fetch_and_extract, safe_cache_filename)

            _DOC_CACHE.mkdir(parents=True, exist_ok=True)
            name = safe_cache_filename(
                hashlib.sha1(url.encode()).hexdigest() + ".pdf")
            doc = await fetch_and_extract(url, _DOC_CACHE / name)
            text = doc.text[:max_chars]
            ocr_pages = sum(1 for p in doc.pages if p.used_ocr)
            if text.strip():
                return {
                    "url": url, "text": text, "method":
                    "pdf+ocr" if ocr_pages else "pdf",
                    "pages": doc.total_pages, "ocr_pages": ocr_pages,
                    "checksum": hashlib.sha256(text.encode()).hexdigest()[:16],
                }
        except Exception as exc:  # noqa: BLE001 — πέφτει σε HTML fallback
            logger.warning("fs document extract failed ({}): {}", url[:60], exc)

    try:
        import httpx

        async with httpx.AsyncClient(
                timeout=45, follow_redirects=True,
                headers={"User-Agent": "TenderSense/1.0 (+fundsense)"}
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
        text = _html_text(resp.text, max_chars=max_chars)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fs document fetch failed ({}): {}", url[:60], exc)
        return None
    if not text.strip():
        return None
    return {
        "url": url, "text": text, "method": "html", "pages": None,
        "ocr_pages": 0, "checksum": hashlib.sha256(text.encode()).hexdigest()[:16],
    }


_SECTION_MARKERS = ("expected outcome", "specific conditions", "scope",
                    "indicative budget", "budget", "eligibility")


def topic_window(text: str, needles: list[str], *,
                 span: int = 12000) -> str | None:
    """Εντοπίζει το topic μέσα σε μεγάλο WP και γυρνά παράθυρο γύρω του.

    Καθαρή συνάρτηση (testable): σαρώνει ΟΛΕΣ τις εμφανίσεις των needles
    (ο WP έχει και TOC — η πρώτη εμφάνιση είναι πίνακας περιεχομένων) και
    διαλέγει αυτή που ακολουθείται από τα section markers της ενότητας
    topic (Expected outcome / Scope / Specific conditions / budget).
    """
    low = str(text or "").casefold()
    best_index: int | None = None
    best_score = -1
    for needle in needles:
        clean = str(needle or "").strip().casefold()
        if len(clean) < 8:
            continue
        start = 0
        seen = 0
        while seen < 12:
            index = low.find(clean, start)
            if index < 0:
                break
            seen += 1
            following = low[index:index + 6000]
            score = sum(1 for marker in _SECTION_MARKERS
                        if marker in following)
            if score > best_score:
                best_index, best_score = index, score
            start = index + len(clean)
    if best_index is None:
        return None
    start = max(0, best_index - 800)
    return text[start:start + span]


def build_deep_prompt(title: str, text: str, lang: str) -> str:
    if lang != "en":
        return (
            f"ΠΡΟΣΚΛΗΣΗ: {title}\n\nΚΕΙΜΕΝΟ ΕΓΓΡΑΦΟΥ:\n{text}\n\n"
            "Εξήγαγε JSON με κλειδιά: eligibility (λίστα από {item, quote}), "
            "budget (λίστα από {item, amount, quote}), evaluation (λίστα από "
            "{criterion, weight, quote}), deadlines (λίστα από {item, date, "
            "quote}). Μόνο ό,τι υπάρχει στο κείμενο."
        )
    return (
        f"CALL: {title}\n\nDOCUMENT TEXT:\n{text}\n\n"
        "Return JSON with keys: eligibility (list of {item, quote}), budget "
        "(list of {item, amount, quote}), evaluation (list of {criterion, "
        "weight, quote}), deadlines (list of {item, date, quote}). Only what "
        "exists in the text."
    )


_DEEP_LIMITS = {"eligibility": 12, "budget": 15, "evaluation": 10,
                "deadlines": 8}


def clean_deep(data: Any) -> dict[str, list[dict[str, Any]]]:
    """Καθαρισμός LLM JSON: λίστες, όρια, όχι κενά — καθαρή, testable."""
    out: dict[str, list[dict[str, Any]]] = {}
    if not isinstance(data, dict):
        return {key: [] for key in _DEEP_LIMITS}
    for key, limit in _DEEP_LIMITS.items():
        rows = data.get(key)
        cleaned: list[dict[str, Any]] = []
        if isinstance(rows, list):
            for row in rows:
                if len(cleaned) >= limit:
                    break
                if not isinstance(row, dict):
                    continue
                item = {str(k): str(v).strip() for k, v in row.items()
                        if v is not None and str(v).strip()}
                if item:
                    cleaned.append(item)
        out[key] = cleaned
    return out


# ── Deterministic fact-check των extracts (μηδενικό LLM, μηδενικό ρίσκο) ────
# Το LLM extraction (temperature=0.1) μπορεί να «στολίσει» ή να παραμορφώσει.
# Αντί για δεύτερο LLM reviewer, επαληθεύουμε τα ΠΑΝΤΑ κόντρα στο πραγματικό
# κείμενο: quotes ως substring (normalized) και τιμές (ποσά/ημερομηνίες/
# βάρη) μέσα στα quotes. 100% σταθερό, πιάνει κατασκευασμένα quotes/ποσά.

def _norm_text(value: Any) -> str:
    """Πεζά, χωρίς τόνους/στίξη (OCR-friendly) — για quote σύγκριση."""
    text = unicodedata.normalize("NFD", str(value or ""))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.lower().replace("\u00a0", " ")
    text = re.sub(r"[^0-9a-zα-ω]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _date_variants(raw: Any) -> set[str]:
    """Ψηφιακές παραλλαγές ημερομηνίας: 15/03/2026 → 15032026 & 20260315."""
    s = str(raw or "")
    out: set[str] = set()
    m = re.search(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        out.add(f"{d:02d}{mo:02d}{y}")
        out.add(f"{y}{mo:02d}{d:02d}")
    m2 = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m2:
        y, mo, d = m2.groups()
        out.add(f"{d}{mo}{y}")
        out.add(f"{y}{mo}{d}")
    return out


def verify_extracts(
    extracts: dict[str, list[dict[str, Any]]], source_text: str,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
    """Fact-check κάθε extract κόντρα στο κείμενο-πηγή.

    - quote: normalized substring του κειμένου — πιάνει κατασκευασμένα quotes.
    - budget.amount / deadlines.date / evaluation.weight: τα ψηφία της τιμής
      πρέπει να υπάρχουν μέσα στο quote (ή στο κείμενο για ποσά ≥3 ψηφίων).
    Κάθε row παίρνει «verified»: bool. Pure/testable — καμία I/O.
    """
    src_norm = _norm_text(source_text)
    src_digits = _digits(source_text)
    out: dict[str, list[dict[str, Any]]] = {}
    checked = confirmed = 0

    def _present(value_digits: str, quote: str) -> bool:
        if not value_digits:
            return True
        if value_digits in _digits(quote):
            return True
        return len(value_digits) >= 3 and value_digits in src_digits

    for key, rows in (extracts or {}).items():
        cleaned: list[dict[str, Any]] = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            checked += 1
            quote = str(item.get("quote") or "")
            quote_norm = _norm_text(quote)
            quote_ok = bool(quote_norm) and quote_norm in src_norm
            if key == "budget":
                value_ok = _present(_digits(item.get("amount")), quote)
            elif key == "deadlines":
                variants = _date_variants(item.get("date"))
                if variants:
                    qd = _digits(quote) + "|" + src_digits
                    value_ok = any(v in qd for v in variants)
                else:
                    value_ok = _present(_digits(item.get("date")), quote)
            elif key == "evaluation":
                value_ok = _present(_digits(item.get("weight")), quote)
            else:
                value_ok = True  # eligibility: αρκεί το quote
            item["verified"] = bool(quote_ok and value_ok)
            confirmed += 1 if item["verified"] else 0
            cleaned.append(item)
        out[key] = cleaned
    return out, {"checked": checked, "confirmed": confirmed,
                 "flagged": checked - confirmed}


async def deep_extract_brief(
    db: Any, source_id: str, *, lang: str = "el", force: bool = False,
) -> dict[str, Any] | None:
    """Βαθιά ανάλυση: έγγραφο → κείμενο (OCR αν χρειάζεται) → δομημένα πεδία."""
    import asyncio
    import json

    from backend.core.ai.llm_client import NO_THINKING, get_llm_client

    brief = await get_or_build_brief(db, source_id)
    if not brief:
        return None
    cached = await db[BRIEFS].find_one({"source_id": str(source_id)},
                                       {"deep": 1})
    docs = [d for d in (brief.get("documents") or []) if d.get("url")]
    if not docs:
        brief["deep"] = {"abstained": True, "reason": "no_document"}
        return brief

    needles = [str(brief.get("source_id") or ""),
               str(brief.get("title") or "")[:80]]
    wp_docs = [d for d in docs if d.get("kind") == "work_programme"]
    fallback = next((d for d in docs if d.get("kind") in (
        "document", "programme_guide")), None) or docs[0]
    candidates = wp_docs + ([fallback]
                            if fallback not in wp_docs else [])

    chosen: dict[str, Any] | None = None
    fetched: dict[str, Any] | None = None
    window: str | None = None
    for candidate in candidates[:4]:
        try:
            # Deep analysis: θέλουμε ΟΛΟ το έγγραφο (π.χ. WP 215 σελίδων —
            # το topic section είναι στη σελίδα ~173, όχι στο TOC).
            result = await extract_source_document(str(candidate["url"]),
                                                   max_chars=600_000)
        except Exception:  # noqa: BLE001 — δοκίμασε το επόμενο
            result = None
        if not result or len(result.get("text") or "") < 400:
            continue
        found = topic_window(result["text"], needles)
        if chosen is None:
            chosen, fetched, window = candidate, result, found
        if found:
            chosen, fetched, window = candidate, result, found
            break
    if not fetched:
        brief["deep"] = {"abstained": True, "reason": "no_text"}
        return brief

    prompt_text = window if window else fetched["text"]
    windowed = bool(window)

    existing = (cached or {}).get("deep") or {}
    if (not force and existing.get("checksum") == fetched["checksum"]
            and existing.get("extracts")):
        brief["deep"] = existing
        return brief

    client = get_llm_client()
    prompt = build_deep_prompt(str(brief.get("title") or ""),
                               prompt_text, "en" if lang == "en" else "el")
    data: dict[str, Any] | None = None
    for attempt in range(2):
        try:
            resp = await client.chat.completions.create(
                model=_DEEP_MODEL,
                messages=[
                    {"role": "system",
                     "content": _DEEP_SYSTEM[
                         "en" if lang == "en" else "el"]},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
                max_tokens=2000,
                extra_body=NO_THINKING,
            )
            raw = (resp.choices[0].message.content or "").strip()
            if raw:
                data = json.loads(raw)
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning("fs deep extract attempt {} failed: {}",
                           attempt + 1, exc)
            await asyncio.sleep(1.5 * (attempt + 1))
    if data is None:
        brief["deep"] = {"abstained": True, "reason": "llm_failed"}
        return brief

    extracts = clean_deep(data)
    verification: dict[str, int] = {}
    try:
        extracts, verification = verify_extracts(extracts, prompt_text)
    except Exception as exc:  # noqa: BLE001 — το verify δεν σπάει το extraction
        logger.warning("fs deep verify failed: {}", exc)
    total = sum(len(v) for v in extracts.values())
    deep = {
        "abstained": total == 0,
        "extracts": extracts,
        "method": fetched["method"] + ("+topic-window" if windowed else ""),
        "pages": fetched.get("pages"),
        "ocr_pages": fetched.get("ocr_pages", 0),
        "doc_checksum": fetched["checksum"],
        "checksum": fetched["checksum"],
        "chars": len(prompt_text),
        "windowed": windowed,
        "verification": verification,
        "document": {"name": chosen.get("name"),
                     "kind": chosen.get("kind"),
                     "url": chosen.get("url")},
        "note": ("Τα αποσπάσματα είναι αυτούσια quotes από το επίσημο έγγραφο "
                 "(OCR όπου χρειάστηκε) — καμία ερμηνεία."),
    }
    now = datetime.now(timezone.utc)
    deep["generated_at"] = now.isoformat()
    try:
        await db[BRIEFS].update_one(
            {"source_id": str(source_id)},
            {"$set": {"deep": deep, "updated_at": now}}, upsert=True)
    except Exception:  # noqa: BLE001
        pass
    brief["deep"] = deep
    return brief
