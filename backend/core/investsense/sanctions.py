"""FISMA Consolidated List — sanctions screening (AML / Big-5 compliance).

Πηγή: DG FISMA Consolidated Financial Sanctions File v1.1 (CSV, ~25MB,
~44k alias rows, «;» separator) — official EU list, updated daily.
Αρχιτεκτονική:
- `sanctions_entities`: ένα doc ανά Entity_LogicalId (γύρω στα ~3-4k entities),
  με **λίστα aliases** (NameAlias_WholeName) + normalized μορφές.
- `screen_name(query)`: fuzzy matching (rapidfuzz, C++ ταχύτητα) πάνω σε
  normalized ονόματα (greek_text — τόνοι/πεζά) → candidates με score.
Best practices (από τον χρήστη / FISMA): fuzzy + transliteration ✓,
continuous screening (daily refresh ✓), 50% rule → γίνεται στο
`company_lookup`/FDI flow (flag, όχι blocker).
"""
from __future__ import annotations

import csv
import io
from typing import Any

from loguru import logger

from backend.core.ttl_cache import ttl_get, ttl_set
from backend.utils.greek_text import normalize as gnorm

COLLECTION = "sanctions_entities"
CSV_URL = ("https://webgate.ec.europa.eu/fsd/fsf/public/files/"
           "csvFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw")
HEADERS = {"User-Agent": "TenderSenseBot/1.0 (+investsense)"}
SEP = ";"
_SCREEN_THRESHOLD = 86  # rapidfuzz 0..100 (ίδιο με FUZZY_TOKEN_MATCH του matcher)


def parse_fisma_csv(text: str) -> list[dict[str, Any]]:
    """Group by Entity_LogicalId → entities με aliases + normalized names."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=SEP)
    entities: dict[str, dict[str, Any]] = {}
    for row in reader:
        eid = (row.get("Entity_LogicalId") or "").strip()
        if not eid:
            continue
        ent = entities.get(eid)
        if ent is None:
            ent = entities[eid] = {
                "logical_id": eid,
                "eu_ref": (row.get("Entity_EU_ReferenceNumber") or "").strip()
                or None,
                "un_id": (row.get("Entity_UnitedNationId") or "").strip()
                or None,
                "subject_type": (row.get("Entity_SubjectType") or "").strip()
                or None,
                "designation_date": (row.get("Entity_DesignationDate")
                                     or "").strip() or None,
                "programme": (row.get("Entity_Regulation_Programme")
                              or "").strip() or None,
                "names": [],
                "name_norms": [],
            }
        whole = (row.get("NameAlias_WholeName") or "").strip()
        first = (row.get("NameAlias_FirstName") or "").strip()
        last = (row.get("NameAlias_LastName") or "").strip()
        name = whole or " ".join(x for x in (first, last) if x)
        if name and name not in ent["names"]:
            ent["names"].append(name)
            ent["name_norms"].append(gnorm(name))
    return list(entities.values())


async def refresh(db: Any) -> dict[str, int]:
    """Κατεβάζει το πλήρες CSV και κάνει upsert όλες τις entities."""
    import httpx

    stats = {"downloaded_mb": 0, "entities": 0, "upserted": 0, "failed": 0}
    async with httpx.AsyncClient(timeout=180, follow_redirects=True,
                                 headers=HEADERS) as client:
        resp = await client.get(CSV_URL)
        resp.raise_for_status()
        text = resp.text
    stats["downloaded_mb"] = len(text) // (1024 * 1024)
    entities = parse_fisma_csv(text)
    stats["entities"] = len(entities)
    for ent in entities:
        try:
            await db[COLLECTION].update_one(
                {"logical_id": ent["logical_id"]},
                {"$set": ent}, upsert=True)
            stats["upserted"] += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("sanctions upsert failed {}: {}",
                           ent.get("logical_id"), exc)
            stats["failed"] += 1
    logger.info("sanctions refresh: {}", stats)
    return stats


async def _all_name_rows(db: Any) -> list[tuple[str, dict[str, Any]]]:
    """(norm_name, entity) για όλα τα aliases — cached 1h in-process."""
    cached = ttl_get("sanctions:names")
    if cached is not None:
        return cached["rows"]
    rows: list[tuple[str, dict[str, Any]]] = []
    cursor = db[COLLECTION].find({}, {
        "logical_id": 1, "eu_ref": 1, "un_id": 1, "subject_type": 1,
        "programme": 1, "names": 1, "name_norms": 1})
    async for ent in cursor:
        meta = {k: ent.get(k) for k in (
            "logical_id", "eu_ref", "un_id", "subject_type", "programme")}
        for i, nrm in enumerate(ent.get("name_norms") or []):
            # skip πολύ σύντομα ονόματα (<6 χαρ.) — partial_ratio false
            # positives («ANO» ⊂ «IVANOV» → 100!)
            if nrm and len(nrm) >= 6:
                rows.append((nrm, {**meta,
                                   "matched_name": (ent.get("names") or [""])[i]
                                   if i < len(ent.get("names") or []) else nrm}))
    ttl_set("sanctions:names", {"rows": rows}, 3600.0)
    return rows


async def screen_name(db: Any, query: str, *, limit: int = 5,
                      threshold: int | None = None) -> list[dict[str, Any]]:
    """Sanctions screening με fuzzy matching σε normalized ονόματα."""
    from rapidfuzz import fuzz, process

    q = gnorm(query or "")
    if len(q) < 4:
        return []
    rows = await _all_name_rows(db)
    if not rows:
        return []
    choices = [r[0] for r in rows]
    matches = process.extract(
        q, choices, scorer=fuzz.partial_ratio,
        score_cutoff=threshold or _SCREEN_THRESHOLD, limit=limit)
    out = []
    for nrm, score, idx in matches:
        ent = rows[idx][1]
        out.append({"score": round(float(score), 1), **ent})
    return out
