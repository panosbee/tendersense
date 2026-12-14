"""InvestSense — Mandate PDF extraction (reuse ingestion pipeline!).

Ανεβάζει memo/IM/teaser → ``extract_pdf_text`` (pdfplumber→pypdf→OCR — το
υπάρχον 3-tier pipeline!) → LLM structured extraction → **DRAFT** πεδία
mandate + evidence ανά πεδίο.

HUMAN REVIEW: ποτέ αυτόματη δημιουργία — ο αναλυτής εγκρίνει/διορθώνει.
Abstention: αν το έγγραφο δεν είναι επενδυτικό → ``is_mandate=false`` με
αιτιολογία (ΠΟΤΕ επινόηση πεδίων — άγνωστο ticket → null, όχι μαντεψιά).
"""
from __future__ import annotations

import asyncio
import json
import math
from typing import Any

import orjson
from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, get_llm_client
from backend.core.ingestion.pdf_extractor import extract_pdf_text

_MAX_PAGES = 12
_MAX_TEXT_CHARS = 28_000
_TIMEOUT_SEC = 120.0

SYSTEM_PROMPT = """Είσαι senior analyst σε advisory firm (M&A / private capital, Ελλάδα). Διαβάζεις το κείμενο εγγράφου που μπορεί να είναι investment mandate, information memorandum (IM), teaser, στρατηγικό σχέδιο ή εντολή πελάτη.

ΕΞΑΓΑΓΕ ΑΥΣΤΗΡΑ, χωρίς καμία επινόηση, τα πεδία mandate σε JSON:

{
  "is_mandate": bool,
  "reason": str|null,
  "title": str|null,
  "sectors": [str],
  "ticket_min_eur": number|null,
  "ticket_max_eur": number|null,
  "geographies": [str],
  "summary": str|null,
  "confidence": number,
  "evidence": {"title": str|null, "sectors": str|null, "ticket": str|null, "geographies": str|null}
}

ΚΑΝΟΝΕΣ (αυστηροί):
- "is_mandate": true ΜΟΝΟ αν το έγγραφο περιγράφει επενδυτική εντολή/στόχευση (mandate) ή IM/teaser. Αλλιώς false + σύντομο "reason" στα Ελληνικά.
- Ποσά: ΜΟΝΟ ό,τι αναφέρεται ρητά. "€50-150M" → 50000000 / 150000000. "άνω των €20 εκατ." → 20000000 / null. Αν δεν αναφέρεται τίκετ → null. ΠΟΤΕ εκτίμηση.
- "sectors": τομείς/κλάδοι που αναφέρονται (π.χ. "data center", "ΑΠΕ", "υγεία") — max 8, σύντομοι.
- "geographies": χώρες/περιοχές — max 6.
- "title": σύντομος τίτλος (≤120 χαρ.) από τους όρους του εγγράφου — όχι δικός σου.
- "summary": 1-2 στεγνές προτάσεις, μόνο από το κείμενο.
- "confidence": 0..1 συνολική βεβαιότητα εξαγωγής.
- "evidence": ΑΥΤΟΥΣΙΟ απόσπασμα από το κείμενο (≤200 χαρ.) ανά πεδίο — ή null.
- Γλώσσα πεδίων: Ελληνικά αν το έγγραφο είναι ελληνικό, αλλιώς Αγγλικά.
- Επιστρέφεις ΜΟΝΟ το JSON, τίποτα άλλο.
"""


class MandateExtractionError(ValueError):
    """Αποτυχία εξαγωγής από PDF (LLM/parse)."""


def _safe_parse_json(content: str) -> dict:
    content = (content or "").strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return orjson.loads(content)
    except Exception:
        return json.loads(content)


def _clean_str(value: Any, limit: int) -> str | None:
    s = str(value or "").strip()
    return s[:limit] or None


def _clean_list(value: Any, *, n: int, ln: int) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        s = str(item or "").strip()[:ln]
        if s and s not in out:
            out.append(s)
        if len(out) >= n:
            break
    return out


def _pos_num(value: Any) -> float | None:
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    return f


def _conf(value: Any) -> float:
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.6
    return max(0.0, min(1.0, f))


def _evidence(value: Any) -> dict[str, str | None]:
    src = value if isinstance(value, dict) else {}
    return {
        key: _clean_str(src.get(key), 220)
        for key in ("title", "sectors", "ticket", "geographies")
    }


def _coerce(payload: dict) -> dict[str, Any]:
    """Επικύρωση/καθαρισμός extraction — ΠΟΤΕ επινόηση τιμών."""
    is_m = bool(payload.get("is_mandate"))
    reason = _clean_str(payload.get("reason"), 300)
    if not is_m:
        return {
            "is_mandate": False,
            "reason": reason or "Το έγγραφο δεν περιγράφει επενδυτικό mandate.",
            "fields": None,
        }
    fields: dict[str, Any] = {
        "title": _clean_str(payload.get("title"), 200),
        "sectors": _clean_list(payload.get("sectors"), n=8, ln=60),
        "ticket_min_eur": _pos_num(payload.get("ticket_min_eur")),
        "ticket_max_eur": _pos_num(payload.get("ticket_max_eur")),
        "geographies": _clean_list(payload.get("geographies"), n=6, ln=60),
        "summary": _clean_str(payload.get("summary"), 800),
        "confidence": _conf(payload.get("confidence")),
        "evidence": _evidence(payload.get("evidence")),
    }
    tmin, tmax = fields["ticket_min_eur"], fields["ticket_max_eur"]
    if tmin and tmax and tmin > tmax:
        fields["ticket_min_eur"], fields["ticket_max_eur"] = tmax, tmin
    if not fields["title"] and not fields["sectors"]:
        return {
            "is_mandate": False,
            "reason": "Δεν εντοπίστηκαν πεδία mandate στο έγγραφο.",
            "fields": None,
        }
    return {"is_mandate": True, "reason": None, "fields": fields}


async def extract_mandate_from_pdf(data: bytes) -> dict[str, Any]:
    """PDF bytes → AI draft mandate (human review πριν τη δημιουργία)."""
    res = extract_pdf_text(data, max_pages=_MAX_PAGES)
    text = (res.text or "").strip()
    base: dict[str, Any] = {
        "page_count": res.page_count,
        "used_ocr": res.used_ocr,
        "extractor": res.pages[0].extractor if res.pages else None,
    }
    if len(text) < 40:
        return {**base, "is_mandate": False, "fields": None,
                "reason": "Δεν εξήχθη επαρκές κείμενο από το PDF."}
    if len(text) > _MAX_TEXT_CHARS:
        text = text[:_MAX_TEXT_CHARS]
    from backend.config import get_settings

    s = get_settings()
    client = get_llm_client()
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=s.llm_model_flash,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user",
                         "content": "ΚΕΙΜΕΝΟ ΕΓΓΡΑΦΟΥ:\n\n" + text},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    max_tokens=1600,
                    extra_body=NO_THINKING,
                ),
                timeout=_TIMEOUT_SEC,
            )
            payload = _safe_parse_json(
                resp.choices[0].message.content or "")
            return {**base, **_coerce(payload)}
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.warning("mandate extract attempt {} failed: {}",
                           attempt, exc)
    raise MandateExtractionError(f"Αποτυχία εξαγωγής: {last_err}")
