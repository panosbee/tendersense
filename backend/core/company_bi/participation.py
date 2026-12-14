"""Bid participation extractor — evidence-locked συμμετέχοντες από πρακτικά.

Κάθε συμμετέχων που εξάγεται ΠΡΕΠΕΙ να έχει verbatim quote που υπάρχει στο
κείμενο (κανονικοποιημένα) — αλλιώς απορρίπτεται. Έτσι χτίζουμε το
`tender_participants`: competition density, πραγματικά P(Win) labels, ποιοι
παίζουν πού — από δημόσια έγγραφα, χωρίς αναμονή χρήστη.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, get_llm_client

_MODEL = "deepseek-flash"
COLLECTION = "tender_participants"

_SYSTEM = (
    "Είσαι εξειδικευμένος στην εξαγωγή δεδομένων από ελληνικά δημόσια έγγραφα "
    "(πρακτικά αξιολόγησης/κατακύρωσης, αποφάσεις). Εξάγεις ΜΟΝΟ τους "
    "ΟΙΚΟΝΟΜΙΚΟΥΣ ΦΟΡΕΙΣ/ΕΤΑΙΡΕΙΕΣ που ΥΠΟΒΑΛΑΝ προσφορά ή συμμετείχαν. "
    "ΚΑΝΟΝΑΣ: για κάθε συμμετέχοντα δίνεις quote = ΑΚΡΙΒΕΣ απόσπασμα από το "
    "κείμενο (verbatim, χωρίς αλλαγές) που αποδεικνύει τη συμμετοχή. Χωρίς "
    "έγκυρο quote ΜΗΝ τον βάλεις. Αν το κείμενο δεν είναι πρακτικό/απόφαση "
    "που περιέχει συμμετέχοντες, επέστρεψε άδεια λίστα. "
    'JSON ΜΟΝΟ: {"participants":[{"name":"...","vat":"...",'
    '"quote":"...","status":"participant|winner|rejected"}],"note":"..."}'
)


def _norm(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def validate_participants(data: dict[str, Any], text: str) -> dict[str, Any]:
    """Pure: κρατάει μόνο ό,τι έχει verbatim quote μέσα στο κείμενο."""
    haystack = _norm(text)
    out = []
    seen: set[str] = set()
    for raw in (data.get("participants") or [])[:40]:
        if not isinstance(raw, dict):
            continue
        name = " ".join(str(raw.get("name") or "").split())[:160]
        quote = " ".join(str(raw.get("quote") or "").split())
        if not name or not quote:
            continue
        if _norm(quote) not in haystack:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        status = str(raw.get("status") or "participant").lower()
        if status not in ("participant", "winner", "rejected"):
            status = "participant"
        out.append({
            "name": name,
            "vat": (str(raw.get("vat") or "").strip() or None),
            "status": status,
            "quote": quote[:300],
        })
    note = str(data.get("note") or "").strip()[:200]
    return {"participants": out, "note": note}


async def extract_participants(
    text: str, tender_title: str | None = None, *, model: str = _MODEL,
) -> dict[str, Any]:
    if not text or len(text.strip()) < 80:
        return {"participants": [], "note": "κείμενο πολύ μικρό"}
    prompt = (
        (f"Προκήρυξη: {tender_title}\n\n" if tender_title else "")
        + "ΚΕΙΜΕΝΟ:\n" + text[:14000]
    )
    client = get_llm_client()
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = await client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
                max_tokens=4000,
                extra_body=NO_THINKING,
            )
            raw = (resp.choices[0].message.content or "").strip()
            if raw:
                return validate_participants(json.loads(raw), text)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            await asyncio.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"participation extraction failed: {last_exc}")


async def save_participants(
    db: Any, tender_source: str, source_id: str, participants: list[dict[str, Any]],
    *, source_note: str | None = None, ada: str | None = None,
) -> int:
    now = datetime.now(timezone.utc)
    saved = 0
    for p in participants:
        res = await db[COLLECTION].update_one(
            {"tender_source": tender_source, "source_id": source_id,
             "name_key": p["name"].casefold()},
            {"$set": {
                "tender_source": tender_source, "source_id": source_id,
                "name": p["name"], "name_key": p["name"].casefold(),
                "vat": p.get("vat"), "status": p.get("status"),
                "quote": p.get("quote"), "ada": ada, "note": source_note,
                "extracted_at": now, "method": "llm_evidence_locked",
            }},
            upsert=True,
        )
        saved += 1 if res.upserted_id is not None else 0
    return saved


async def competition_stats(db: Any, tender_source: str, source_id: str) -> dict[str, Any]:
    count = await db[COLLECTION].count_documents(
        {"tender_source": tender_source, "source_id": source_id})
    winners = await db[COLLECTION].count_documents(
        {"tender_source": tender_source, "source_id": source_id, "status": "winner"})
    return {"participants": count, "winners": winners}
