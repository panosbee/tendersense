"""Γ0 — Εξαγωγέας θεσμικών αναγνωριστών από κείμενα εγγράφων.

Ο χρυσός κρίκος του γράφου έργου: κωδικοί ΟΠΣ/MIS, ΣΑ/ΣΑΕ, αναφορές ΑΔΑ,
ΑΔΑΜ και αριθμοί διακήρυξης — θαμμένοι στο κείμενο (PDF/Διαύγεια/ΕΣΗΔΗΣ),
ΟΧΙ σε δομημένα πεδία. Κάθε εισερχόμενο έγγραφο περνάει από εδώ και
αποθηκεύει σε `document_identifiers` — ο πίνακας πάνω στον οποίο ο γράφος
θα κάνει joins (Γ1+). Τρέχει ΑΠΟ ΣΗΜΕΡΑ — οι αναγνωριστές που δεν
αποθηκεύονται σήμερα δεν επανέρχονται.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.db.mongo import get_db

COLLECTION = "document_identifiers"

# ── Regexes ────────────────────────────────────────────────────────────
# Κωδικός ΟΠΣ / MIS: «κωδικός ΟΠΣ 6001234», «ΟΠΣ 6012847», «MIS 5123456»,
# «Κωδ. ΟΠΣ: 5123456», «κωδικός έργου ΟΠΣ ...»
_RE_OPS = re.compile(
    r"(?:(?:κωδ[άι]κ[όο]ς?|κωδ\.?)\s*(?:έργου|πράξης)?\s*ΟΠΣ|ΟΠΣ\s*(?:κωδ[άι]κ[όο]ς?)?|MIS)"
    r"\s*[:·–\-]?\s*(\d{5,8})",
    re.IGNORECASE,
)

# Κωδικός ΣΑ/ΣΑΕ (ενάριθμος ΠΔΕ): 2023ΣΕ01610012, Ε2024ΣΕ01610008
_RE_SAE = re.compile(r"\b(?:[ΕE]\s*)?(20\d{2})\s?([ΣΕΑΜΝΤΚΞΟ]{1,2})\s?(\d{6,10})\b")

# Αναφορά ΑΔΑ: «ΑΔΑ: ΨΞ4Ρ46ΜΤΛΡ-Α7Χ», «υπ' αριθμ. ΑΔΑ ΩΨ4Κ46ΜΤΛΡ-Ξ7Ψ»
_RE_ADA = re.compile(r"ΑΔΑ\s*[:·–\-]?\s*([0-9Α-Ω]{6,12}-[0-9Α-Ω]{3,4})\b")

# Αναφορά ΑΔΑΜ — ΔΥΟ μορφές (και οι δύο πραγματικές):
#   με πρόθεμα:  «ΑΔΑΜ: 22REQ0123456789-1» ή «ΑΔΑΜ 24SYMV015300399»
#   χωρίς πρόθεμα (μέσα σε παρένθεση/κείμενο): 24SYMV015300399, 23AWRD013358637
# Το παλιό regex απαιτούσε τη λέξη «ΑΔΑΜ» + παύλα — έχανε σχεδόν όλα τα ΑΔΑΜ.
_RE_ADAM = re.compile(
    r"ΑΔΑΜ\s*[:·–\-]?\s*([0-9A-Z]{2,20}(?:-[0-9]{1,2})?)\b"
    r"|\b(\d{2}(?:SYMV|AWRD|PROC|PAY|NAIK|REQ|DIAB|DRAN)[A-Z0-9]{4,}\d{5,})\b"
    r"|\b(\d{2}(?:SYMV|AWRD|PROC|PAY|NAIK|REQ|DIAB|DRAN)\d{9,})\b",
    re.IGNORECASE,
)

# Αριθμός διακήρυξης: «Διακήρυξη 12/2026», «υπ' αριθμ. 13/2026 Διακήρυξη»
_RE_PROCL = re.compile(
    r"(?:Διακήρυξ(?:η|ης)\s+(?:υπ['’]?\s*α[ρρ]ιθμ\.?\s*)?(\d{1,4}/\d{4}))"
    r"|(?:υπ['’]?\s*α[ρρ]ιθμ\.?\s*(\d{1,4}/\d{4})\s*Διακήρυξ)",
    re.IGNORECASE,
)

_IDENTIFIER_TYPES = ("ops", "sae", "ada", "adam", "proclamation")


def extract_identifiers(text: str) -> list[dict[str, str]]:
    """Εξαγωγή όλων των θεσμικών αναγνωριστών από ένα κείμενο.

    Επιστρέφει λίστα {type, value, context} — το context είναι τα ~90
    χαρακτήρες γύρω από το match (για ανθρώπινη επαλήθευση και debugging).
    """
    if not text:
        return []
    out: list[dict[str, str]] = []

    def _ctx(start: int, end: int) -> str:
        s = max(0, start - 60)
        e = min(len(text), end + 30)
        return re.sub(r"\s+", " ", text[s:e]).strip()

    for m in _RE_OPS.finditer(text):
        value = m.group(1)
        if value:
            out.append({"type": "ops", "value": value, "context": _ctx(m.start(), m.end())})
    for m in _RE_SAE.finditer(text):
        value = f"{m.group(1)}{m.group(2)}{m.group(3)}"
        out.append({"type": "sae", "value": value, "context": _ctx(m.start(), m.end())})
    for m in _RE_ADA.finditer(text):
        out.append({"type": "ada", "value": m.group(1), "context": _ctx(m.start(), m.end())})
    for m in _RE_ADAM.finditer(text):
        value = m.group(1) or m.group(2) or m.group(3)
        if value:
            out.append({"type": "adam", "value": value, "context": _ctx(m.start(), m.end())})
    for m in _RE_PROCL.finditer(text):
        value = m.group(1) or m.group(2)
        if value:
            out.append({"type": "proclamation", "value": value, "context": _ctx(m.start(), m.end())})

    # dedup διατηρώντας σειρά
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for item in out:
        key = (item["type"], item["value"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index(
        [("source", 1), ("source_id", 1), ("identifier_type", 1), ("value", 1)],
        unique=True,
    )
    await db[COLLECTION].create_index([("identifier_type", 1), ("value", 1)])


async def store_document_identifiers(
    source: str, source_id: str, text: str
) -> int:
    """Εξαγωγή + αποθήκευση αναγνωριστών ενός εγγράφου. Επιστρέφει το πλήθος."""
    if not text:
        return 0
    db = get_db()
    await ensure_indexes()
    items = extract_identifiers(text)
    now = datetime.now(timezone.utc)
    stored = 0
    for item in items:
        try:
            await db[COLLECTION].update_one(
                {"source": source, "source_id": source_id,
                 "identifier_type": item["type"], "value": item["value"]},
                {"$set": {
                    "context": item["context"],
                    "extracted_at": now,
                }, "$setOnInsert": {
                    "created_at": now,
                    "source": source,
                    "source_id": source_id,
                    "identifier_type": item["type"],
                    "value": item["value"],
                }},
                upsert=True,
            )
            stored += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("identifiers upsert failed {}/{}: {}", source, source_id, exc)
    return stored


DIΑVGEIA_DOC_URL = "https://diavgeia.gov.gr/doc/{ada}"


async def fetch_diavgeia_pdf_text(ada: str, *, max_pages: int = 8) -> tuple[str, bool]:
    """Κατέβασε + εξαγωγή κειμένου από Διαύγεια PDF (Πέρασμα Α+Β).

    Χρησιμοποιεί την υπάρχουσα ροή (pdfplumber → pypdf → Tesseract OCR).
    Το max_pages=8 αρκεί — ο ΟΠΣ/ΣΑΕ ζει στο προοίμιο (1η-2η σελίδα):
    αν το PDF είναι σαρωμένο, το OCR περιορίζεται σε 8 σελίδες αντί για 70.
    Μέτρηση 27/8 (200 PDF): 4.5% κενά text-layer, 0% στους τύπους πράξης
    υψηλής αξίας — το OCR σπάνια ενεργοποιείται.
    """
    import httpx

    from backend.core.ingestion.pdf_extractor import extract_pdf_text

    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            r = await client.get(
                DIΑVGEIA_DOC_URL.format(ada=ada),
                headers={"User-Agent": "Mozilla/5.0 (TenderSense G0/G1)"},
            )
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            return "", False
    except Exception as exc:  # noqa: BLE001
        logger.warning("G1 diavgeia fetch {}: {}", ada, exc)
        return "", False

    try:
        result = extract_pdf_text(r.content, max_pages=max_pages)
        return result.text.strip(), bool(result.used_ocr)
    except Exception as exc:  # noqa: BLE001
        logger.warning("G1 diavgeia extract {}: {}", ada, exc)
        return "", False


async def backfill_diavgeia_texts() -> dict[str, Any]:
    """Γ1 (σκέλος κειμένου): γέμισε enriched_text στα funding_calls και
    pre_tender_signals (δεν έχουν σώμα — μόνο subject) και πέρασέ τα αμέσως
    από τον εξαγωγέα αναγνωριστών. Οι κωδικοί ΟΠΣ ζουν εκεί μέσα.
    """
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    fetched = 0
    ocr_used = 0
    failed = 0

    for coll, src in (("funding_calls", "funding_calls"), ("pre_tender_signals", "pre_tender_signals")):
        q = {
            "url": {"$regex": "diavgeia"},
            "$or": [
                {"enriched_text": {"$exists": False}},
                {"enriched_text": None},
                {"enriched_text": ""},
            ],
        }
        cursor = db[coll].find(q, {"url": 1, "_id": 1, "subject": 1, "title": 1})
        async for doc in cursor:
            ada = (doc.get("url") or "").rsplit("/", 1)[-1]
            if not ada:
                continue
            text, used_ocr = await fetch_diavgeia_pdf_text(ada)
            if not text:
                failed += 1
                continue
            fetched += 1
            if used_ocr:
                ocr_used += 1
            upd: dict[str, Any] = {"enriched_text": text, "enriched_at": now}
            await db[coll].update_one({"_id": doc["_id"]}, {"$set": upd})
            await store_document_identifiers(src, str(doc["_id"]), text)
            # Pre-tender RAG: το πλήρες κείμενο γίνεται searchable ανά έργο
            try:
                from backend.core.documents.project_docs import store_project_document

                await store_project_document(
                    doc_kind=src,
                    source_id=str(doc["_id"]),
                    ada=ada,
                    title=(doc.get("subject") or doc.get("title") or "")[:200],
                    text=text,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("G1 project-doc RAG store {}: {}", ada, exc)

    logger.info("G1 diavgeia texts: fetched={} ocr={} failed={}", fetched, ocr_used, failed)
    return {"fetched": fetched, "ocr_used": ocr_used, "failed": failed,
            "identifiers_total": await db[COLLECTION].count_documents({})}


async def sweep_identifiers(*, limit: int = 0) -> dict[str, Any]:
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    scanned = 0
    found = 0

    # tenders: enriched_text (full text ΕΣΗΔΗΣ) με fallback στο description
    q: dict[str, Any] = {
        "$or": [
            {"identifier_scan_at": {"$exists": False}},
            {"identifier_scan_at": None},
        ],
    }
    cursor = db["tenders"].find(q, {"enriched_text": 1, "description": 1, "_id": 1})
    if limit:
        cursor = cursor.limit(limit)
    # BATCHED: με per-doc awaits ο server cursor λήγει (CursorNotFound σε
    # μεγάλα σκάν) — διαβάζουμε σε παρτίδες των 500.
    skip = 0
    while True:
        batch = await cursor.clone().skip(skip).limit(500).to_list(500)
        if not batch:
            break
        for doc in batch:
            text = (doc.get("enriched_text") or "").strip() or (doc.get("description") or "").strip()
            n = await store_document_identifiers("tenders", str(doc["_id"]), text)
            await db["tenders"].update_one({"_id": doc["_id"]}, {"$set": {"identifier_scan_at": now}})
            scanned += 1
            found += n
        if len(batch) < 500:
            break
        skip += 500

    # funding_calls / pre_tender_signals: subject + enriched_text (τα ΑΔΑΜ
    # ζουν συνήθως στο σώμα της απόφασης, όχι στον τίτλο).
    for coll, src in (("funding_calls", "funding_calls"), ("pre_tender_signals", "pre_tender_signals")):
        cq = {
            "$and": [
                {"$or": [
                    {"subject": {"$exists": True, "$ne": ""}},
                    {"enriched_text": {"$exists": True, "$ne": ""}},
                ]},
                {"$or": [
                    {"identifier_scan_at": {"$exists": False}},
                    {"identifier_scan_at": None},
                ]},
            ],
        }
        cur = db[coll].find(cq, {"subject": 1, "enriched_text": 1, "_id": 1})
        batch = await cur.limit(2000).to_list(2000)
        for doc in batch:
            text = (doc.get("subject") or "") + "\n" + (doc.get("enriched_text") or "")
            n = await store_document_identifiers(src, str(doc["_id"]), text)
            await db[coll].update_one({"_id": doc["_id"]}, {"$set": {"identifier_scan_at": now}})
            scanned += 1
            found += n

# Διαβουλεύσεις ΕΣΗΔΗΣ → consultation στάδιο (Project Graph)
    dq = {"$or": [{"identifier_scan_at": {"$exists": False}},
                   {"identifier_scan_at": None}]}
    cur = db["deliberations"].find(dq, {"title": 1, "description": 1,
                                        "_id": 1})
    batch = await cur.limit(1000).to_list(1000)
    for doc in batch:
        text = (doc.get("title") or "") + "\n" + (doc.get("description") or "")
        n = await store_document_identifiers(
            "deliberations", str(doc["_id"]), text)
        await db["deliberations"].update_one(
            {"_id": doc["_id"]}, {"$set": {"identifier_scan_at": now}})
        scanned += 1
        found += n

    # Αναθέσεις Διαύγειας → awarded στάδιο (ΑΔΑ στο text για εξαγωγή!)
    aq = {"$or": [{"identifier_scan_at": {"$exists": False}},
                   {"identifier_scan_at": None}]}
    cur = db["awards"].find(aq, {"ada": 1, "subject": 1, "_id": 1})
    batch = await cur.limit(2000).to_list(2000)
    for doc in batch:
        text = f"{doc.get('ada') or ''}\n{doc.get('subject') or ''}"
        n = await store_document_identifiers("awards", str(doc["_id"]), text)
        await db["awards"].update_one(
            {"_id": doc["_id"]}, {"$set": {"identifier_scan_at": now}})
        scanned += 1
        found += n

    logger.info("G0 identifiers sweep: scanned={} identifiers={}", scanned, found)
    return {"scanned": scanned, "identifiers": found,
            "total": await db[COLLECTION].count_documents({})}
