"""📥 Inbox προκηρύξεων — ανέβασε PDF → ανάλυση → matches με τον κατάλογο.

Ροή: extract (pdfplumber→pypdf→OCR) → LLM εξαγωγή πεδίων (με απόσπασμα
τεκμηρίου) → deterministic match vs catalog (CPV roots + keywords).
Fail-honest: ό,τι δεν υπάρχει στο κείμενο → null/[] (ποτέ εικασία).
Status: pending → processing → ready / failed (stale >10' → failed).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

COLLECTION = "inbox_documents"
MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 200_000
MAX_LLM_CHARS = 60_000
STALE_MINUTES = 10
MATCH_LIMIT = 5

_TASKS: set[asyncio.Task] = set()


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFD", str(text or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = t.replace("ς", "σ")
    t = re.sub(r"[^a-z0-9α-ω\s]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _tokens(text: str, min_len: int = 4) -> set[str]:
    return {w for w in _fold(text).split() if len(w) >= min_len}


def _roots(cpvs: list[str] | None) -> set[str]:
    out: set[str] = set()
    for c in cpvs or []:
        d = "".join(ch for ch in str(c) if ch.isdigit())
        if len(d) >= 2:
            out.add(d[:2])
    return out


def analyze_text_for_prompt(text: str) -> str:
    """Truncate για το LLM με ρητή σημείωση (ποτέ σιωπηλό κόψιμο)."""
    t = (text or "").strip()
    if len(t) <= MAX_LLM_CHARS:
        return t
    return (t[:MAX_LLM_CHARS] + "\n[... ΤΟ ΚΕΙΜΕΝΟ ΕΙΧΕ ΠΕΡΙΣΣΟΤΕΡΕΣ ΣΕΛΙΔΕΣ "
            "— ΑΝΑΛΥΣΕ ΜΟΝΟ ΟΣΟ ΔΙΝΕΤΑΙ ...]")


def parse_analysis(raw: str) -> dict[str, Any]:
    """Tolerant parse του LLM JSON → καθαρά πεδία (pure, testable)."""
    from backend.core.ai.json_utils import loads_lenient

    try:
        data = loads_lenient(raw or "") or {}
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict):
        data = {}

    def _s(v: Any, n: int = 400) -> str | None:
        return str(v).strip()[:n] if v not in (None, "") else None

    cpv = data.get("cpv_codes") or data.get("cpv") or []
    if not isinstance(cpv, list):
        cpv = [cpv]
    cpvs = [str(c).strip() for c in cpv if str(c).strip()][:10]
    reqs = data.get("requirements") or []
    if not isinstance(reqs, list):
        reqs = [reqs]
    docs = data.get("documents_required") or []
    if not isinstance(docs, list):
        docs = [docs]
    budget = data.get("budget_eur")
    try:
        budget = float(budget) if budget not in (None, "") else None
    except (TypeError, ValueError):
        budget = None
    return {
        "title": _s(data.get("title"), 300),
        "authority": _s(data.get("authority"), 200),
        "deadline": _s(data.get("deadline"), 20),
        "budget_eur": budget,
        "cpv_codes": cpvs,
        "summary": _s(data.get("summary"), 1200),
        "requirements": [str(x).strip()[:300] for x in reqs
                         if str(x).strip()][:12],
        "documents_required": [str(x).strip()[:200] for x in docs
                               if str(x).strip()][:12],
        "evidence_quote": _s(data.get("evidence_quote"), 500),
    }


async def analyze_document(text: str) -> dict[str, Any]:
    """LLM εξαγωγή πεδίων — ΜΟΝΟ από το κείμενο. Fail-safe (None)."""
    from backend.config import get_settings
    from backend.core.ai.llm_client import (
        NO_THINKING,
        get_llm_client,
    )

    s = get_settings()
    prompt = (
        "Είσαι αναλυτής ελληνικών δημόσιων διαγωνισμών. Από το κείμενο "
        "διακήρυξης που δίνεται, εξήγαγε ΜΟΝΟ ό,τι υπάρχει ρητά. "
        "Απάντησε ΑΥΣΤΗΡΑ με JSON:\n"
        '{"title": str|null, "authority": str|null, '
        '"deadline": "YYYY-MM-DD"|null, "budget_eur": number|null, '
        '"cpv_codes": ["8ψήφιοι"], "summary": "3-4 προτάσεις", '
        '"requirements": ["βασικές απαιτήσεις"], '
        '"documents_required": ["δικαιολογητικά"], '
        '"evidence_quote": "ένα αυτούσιο απόσπασμα που τεκμηριώνει τίτλο/φορέα"}\n'
        "ΚΑΝΟΝΕΣ: Μην εφεύρεις τίποτα. Αν λείπει → null ή []. "
        "Οι ημερομηνίες σε ISO. Τα ποσά σε ευρώ (αριθμός)."
    )
    try:
        client = get_llm_client()
        resp = await client.chat.completions.create(
            model=s.llm_model_chat,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": analyze_text_for_prompt(text)},
            ],
            temperature=0.1,
            max_tokens=1400,
            extra_body=NO_THINKING,
        )
        raw = (resp.choices[0].message.content or "").strip()
        return parse_analysis(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbox analyze failed: %s", exc)
        return parse_analysis("")


async def match_catalog(db: Any, user_id: Any,
                        analysis: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic match: CPV roots (0.5) + keyword overlap (0.5)."""
    want_roots = _roots(analysis.get("cpv_codes"))
    want_tokens = _tokens(" ".join(filter(None, [
        analysis.get("title") or "",
        analysis.get("summary") or "",
        " ".join(analysis.get("requirements") or []),
    ])))
    if not want_roots and not want_tokens:
        return []
    rows: list[dict[str, Any]] = []
    try:
        async for p in db["catalogs"].find(
                {"user_id": user_id, "active": True,
                 "deleted_at": None},
                {"_id": 0, "sku": 1, "name": 1, "category": 1,
                 "synonyms": 1, "ai_generated_cpv": 1,
                 "ai_generated_keywords": 1}).limit(1500):
            cpvs = p.get("ai_generated_cpv") or []
            roots = _roots(cpvs if isinstance(cpvs, list) else [])
            cpv_hit = bool(want_roots & roots)
            text = " ".join(filter(None, [
                str(p.get("name") or ""), str(p.get("category") or ""),
                " ".join(p.get("synonyms") or []),
                " ".join(p.get("ai_generated_keywords") or []),
            ]))
            cand = _tokens(text)
            overlap = (len(want_tokens & cand) / len(want_tokens)
                       if want_tokens else 0.0)
            if not cpv_hit and overlap < 0.08:
                continue
            score = (0.5 if cpv_hit else 0.0) + 0.5 * min(1.0, overlap * 2.5)
            rows.append({
                "sku": p.get("sku"), "name": p.get("name"),
                "category": p.get("category"),
                "score": round(score, 3), "cpv_hit": cpv_hit,
                "keyword_overlap": round(overlap, 3),
            })
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbox match skipped: %s", exc)
        return []
    rows.sort(key=lambda r: -r["score"])
    return rows[:MATCH_LIMIT]


def extract_text(data: bytes, filename: str) -> tuple[str, int, str]:
    """PDF → (text, pages, method). Fail-honest: («», 0, error)."""
    name = (filename or "").lower()
    if name.endswith((".txt", ".md")):
        try:
            return data.decode("utf-8", "replace")[:MAX_TEXT], 0, "text"
        except Exception:  # noqa: BLE001
            return "", 0, "text"
    if not name.endswith(".pdf") and data[:4] != b"%PDF":
        return "", 0, "unsupported"
    try:
        from backend.core.ingestion.pdf_extractor import extract_pdf_text

        res = extract_pdf_text(data)
        pages = len(res.pages) if hasattr(res, "pages") else 0
        text = res.text if hasattr(res, "text") else str(res)
        return text[:MAX_TEXT], pages, "pdf"
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbox extract failed: %s", exc)
        return "", 0, "extract_failed"


async def create_document(db: Any, *, user_id: Any, org_id: Any,
                          filename: str, data: bytes) -> dict[str, Any]:
    if len(data) > MAX_BYTES:
        return {"ok": False, "reason": "Το αρχείο ξεπερνά τα 20 MB."}
    text, pages, method = extract_text(data, filename)
    if not text.strip():
        return {"ok": False,
                "reason": ("Δεν εξήχθη κείμενο — πιθανόν σαρωμένο PDF χωρίς "
                           "OCR ή μη υποστηριζόμενος τύπος.")}
    doc = {
        "user_id": user_id,
        "org_id": org_id,
        "filename": str(filename or "")[:200],
        "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:32],
        "pages": pages,
        "method": method,
        "text": text,
        "status": "processing",
        "analysis": None,
        "matches": [],
        "created_at": datetime.now(UTC),
    }
    res = await db[COLLECTION].insert_one(doc)
    return {"ok": True, "id": str(res.inserted_id)}


async def process_document(db: Any, doc_id: Any) -> None:
    """Background: analyze + match + status."""
    from bson import ObjectId

    try:
        doc = await db[COLLECTION].find_one({"_id": ObjectId(str(doc_id))})
        if not doc:
            return
        analysis = await analyze_document(str(doc.get("text") or ""))
        matches = await match_catalog(db, doc.get("user_id"), analysis)
        await db[COLLECTION].update_one(
            {"_id": doc["_id"]},
            {"$set": {"status": "ready", "analysis": analysis,
                      "matches": matches,
                      "processed_at": datetime.now(UTC)}})
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbox process failed: %s", exc)
        try:
            from bson import ObjectId

            await db[COLLECTION].update_one(
                {"_id": ObjectId(str(doc_id))},
                {"$set": {"status": "failed",
                          "error": str(exc)[:300],
                          "processed_at": datetime.now(UTC)}})
        except Exception:  # noqa: BLE001
            pass


def schedule_processing(db: Any, doc_id: Any) -> None:
    """Fire-and-forget task (με strong reference — όχι GC)."""
    task = asyncio.create_task(process_document(db, doc_id))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def list_documents(db: Any, *, user_id: Any,
                         limit: int = 30) -> dict[str, Any]:
    now = datetime.now(UTC)
    stale_cut = now - timedelta(minutes=STALE_MINUTES)
    rows = await db[COLLECTION].find(
        {"user_id": user_id},
        {"_id": 1, "filename": 1, "status": 1, "pages": 1,
         "analysis": 1, "matches": 1, "created_at": 1,
         "error": 1, "processed_at": 1},
    ).sort("created_at", -1).limit(max(1, min(limit, 100))).to_list(100)
    out: list[dict[str, Any]] = []
    for r in rows:
        created = r.get("created_at")
        if isinstance(created, datetime):
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if (r.get("status") in ("pending", "processing")
                    and created < stale_cut):
                r["status"] = "failed"
                r["error"] = r.get("error") or "Εκπρόθεσμη επεξεργασία"
        for k in ("created_at", "processed_at"):
            if isinstance(r.get(k), datetime):
                r[k] = r[k].isoformat()
        r["id"] = str(r.pop("_id"))
        r.pop("text", None)
        out.append(r)
    return {"items": out, "n": len(out)}


__all__ = [
    "COLLECTION", "analyze_document", "create_document", "extract_text",
    "list_documents", "match_catalog", "parse_analysis", "process_document",
    "schedule_processing",
]
