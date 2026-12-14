"""InvestSense — LLM extraction για epant τίτλους (νέο δόγμα).

**Δόγμα**: deterministic = ποσά/scores/κανόνες · **LLM = οντότητες από
αδόμητο κείμενο** (batched, cached, abstention). Ο regex parser είναι ΜΟΝΟ
fallback σε αποτυχία LLM.

- 1 call ανά ~25 τίτλους (json_object, temp 0, NO_THINKING)
- Αυστηρό prompt: μόνο ό,τι προκύπτει από τον τίτλο — null αλλιώς (abstention)
- Cache: ``parties_source="llm"`` στο signal — ποτέ δύο φορές το ίδιο
- Καθαρά ονόματα → μετά deterministic normalization (company_key)
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import orjson
from loguru import logger

from backend.core.ai.llm_client import NO_THINKING, get_llm_client

_BATCH = 25
_TIMEOUT_SEC = 150.0

_SYSTEM = """Είσαι αναλυτής της Επιτροπής Ανταγωνισμού (ελληνικές αγγελίες συγκεντρώσεων). Για ΚΑΘΕ τίτλο που σου δίνεται, εξάγαγε ΑΥΣΤΗΡΑ:
{"<index>": {"buyer": "<όνομα ή null>", "target": "<όνομα ή null>", "kind": "acquisition"|"merger"|"jv"|"other"}}

ΚΑΝΟΝΕΣ:
- buyer = ο αποκτών/αγοραστής/εισερχόμενος φορέας· target = η εταιρεία/επιχείρηση που αποκτάται ή συγχωνεύεται.
- ΜΟΝΟ ό,τι προκύπτει από τον τίτλο — ΠΟΤΕ επινόηση. Αν δεν προκύπτει → null.
- "υπό σύσταση" εταιρεία (νεοσύστατη) → target: null.
- Καθαρά ονόματα: ΧΩΡΙΣ προθέσεις («από την», «της»), ΧΩΡΙΣ τη λέξη «εταιρεία/εταιρίες», ΧΩΡΙΣ εισαγωγικά.
- Αν υπάρχουν πολλοί αγοραστές, ένωσέ τους με κόμμα.
- Τα κλειδιά είναι τα indexes "0", "1", ... όπως δίνονται.
- Επιστρέφεις ΜΟΝΟ το JSON."""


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


def _clean_name(v: Any) -> str | None:
    s = str(v or "").strip().strip(" «»\"'\t\r\n")
    if not s or s.lower() in ("null", "none", "-", "n/a"):
        return None
    return s[:300] or None


async def llm_extract_parties(titles: list[str]) -> dict[int, dict[str, Any]]:
    """Batched LLM extraction — {index: {buyer, target, kind}}."""
    from backend.config import get_settings

    client = get_llm_client()
    user = "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
    resp = await asyncio.wait_for(
        client.chat.completions.create(
            model=get_settings().llm_model_flash,
            messages=[
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": user},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=2500,
            extra_body=NO_THINKING,
        ),
        timeout=_TIMEOUT_SEC,
    )
    raw = _safe_parse_json(resp.choices[0].message.content or "{}")
    out: dict[int, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if not isinstance(v, dict):
            continue
        try:
            idx = int(str(k))
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(titles):
            out[idx] = v
    return out


async def backfill_epant_parties(db: Any, *, limit: int = 500) -> dict[str, int]:
    """LLM extraction για epant signals που δεν έχουν περάσει — + fallback."""
    from backend.core.investsense.sources.epant import split_parties

    cursor = db["invest_signals"].find(
        {"source": "epant",
         "parties_source": {"$nin": ["llm"]}},
        {"title": 1, "buyer": 1, "target": 1},
    ).limit(limit)
    docs = [d async for d in cursor]

    stats = {"checked": len(docs), "llm": 0, "fallback": 0, "none": 0,
             "failed_batches": 0}
    for i in range(0, len(docs), _BATCH):
        chunk = docs[i:i + _BATCH]
        titles = [str(d.get("title") or "") for d in chunk]
        res: dict[int, dict[str, Any]] = {}
        try:
            res = await llm_extract_parties(titles)
        except Exception as exc:  # noqa: BLE001 — πέφτουμε στο fallback
            logger.warning("epant llm batch failed: {}", exc)
            stats["failed_batches"] += 1

        for j, d in enumerate(chunk):
            v = res.get(j) or {}
            buyer = _clean_name(v.get("buyer"))
            target = _clean_name(v.get("target"))
            if buyer is None and target is None:
                fb = split_parties(titles[j])
                buyer, target = _clean_name(fb.get("buyer")), _clean_name(fb.get("target"))
                src = "fallback" if (buyer or target) else "none"
            else:
                src = "llm"
            stats[src if src in stats else "none"] = stats.get(src, 0) + 1
            upd: dict[str, Any] = {"parties_source": src}
            if buyer:
                upd["buyer"] = buyer
            if target:
                upd["target"] = target
            await db["invest_signals"].update_one({"_id": d["_id"]}, {"$set": upd})
    return stats
