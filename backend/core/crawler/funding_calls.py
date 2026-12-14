"""Funding Calls — προσκλήσεις ΕΣΠΑ & Ελλάδα 2.0 (Ταμείο Ανάκαμψης).

Οι προσκλήσεις χρηματοδότησης και οι αποφάσεις ένταξης δημοσιεύονται
στη Διαύγεια (ΑΔΑ, πλήρη κείμενα) — τις βρίσκουμε με στοχευμένα search
queries, τις ταξινομούμε ντετερμινιστικά (τύπος + ICT κλάδοι) και τις
αποθηκεύουμε στο ``funding_calls``.

Κανόνες: dedup ανά ΑΔΑ · κάθε εύρημα με URL πηγής · ντετερμινιστική
ταξινόμηση (ο ICT taxonomy) — ΟΧΙ εφεύρεση.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.ai.ict_taxonomy import classify_ict_sectors
from backend.core.diavgeia.client import search_awards
from backend.db.mongo import get_db

COLLECTION = "funding_calls"

# (source_key, search query, call_type)
_FUNDING_SEARCHES: list[tuple[str, str, str]] = [
    ("espa", "πρόσκληση υποβολής προτάσεων ΕΣΠΑ", "πρόσκληση χρηματοδότησης"),
    ("espa", "πρόσκληση ΕΣΠΑ 2021 2027", "πρόσκληση χρηματοδότησης"),
    ("greece20", "Ελλάδα 2.0 Ταμείο Ανάκαμψης πρόσκληση", "πρόσκληση χρηματοδότησης"),
    ("greece20", "απόφαση ένταξης Ταμείο Ανάκαμψης", "απόφαση ένταξης"),
]

_CALL_KEYWORDS = ("πρόσκληση", "προσκλήσεις", "πρόσκλησης", "υποβολή προτάσεων", "υποβολής προτάσεων")
_INCLUSION_KEYWORDS = ("ένταξη", "ένταξης", "ένταξή")


def _fold(text: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def _classify_call_type(subject: str) -> str:
    s = _fold(subject)
    if any(_fold(k) in s for k in ("τεχνικό δελτίο", "τεχνικού δελτίου")):
        return "τεχνικό δελτίο"
    if any(_fold(k) in s for k in ("ανάληψη υποχρέωσης", "ανάληψης υποχρέωσης")):
        return "ανάληψη υποχρέωσης"
    if any(_fold(k) in s for k in ("σκοπιμότητα", "σκοπιμότητας")):
        return "έγκριση σκοπιμότητας"
    if any(_fold(k) in s for k in _INCLUSION_KEYWORDS):
        return "απόφαση ένταξης"
    if any(_fold(k) in s for k in _CALL_KEYWORDS):
        return "πρόσκληση χρηματοδότησης"
    return "άλλο"


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("ada", 1)], unique=True)
    await db[COLLECTION].create_index([("sectors", 1), ("issue_date", -1)])


async def sweep_funding_calls(*, pages: int = 2) -> dict[str, Any]:
    """Σαρώνει Διαύγεια για προσκλήσεις ΕΣΠΑ/Ελλάδα 2.0 — dedup ανά ΑΔΑ."""
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    inserted = 0
    skipped = 0
    seen_adas: set[str] = set()

    for source_key, query, default_type in _FUNDING_SEARCHES:
        for page in range(max(1, pages)):
            try:
                result = await search_awards(query, size=50, page=page, award_only=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("funding calls: search failed q={}: {}", query, exc)
                break
            decisions = result.get("decisions") or []
            if not decisions:
                break
            for d in decisions:
                ada = d.get("ada")
                if not ada or ada in seen_adas:
                    continue
                seen_adas.add(ada)
                subject = d.get("subject") or ""
                text = f"{subject} {d.get('description') or ''}"
                call_type = _classify_call_type(subject) or default_type
                sectors = classify_ict_sectors(text)
                doc = {
                    "ada": ada,
                    "source": source_key,
                    "call_type": call_type,
                    "subject": subject[:400],
                    "organization": d.get("organization_label") or d.get("organization_name"),
                    "url": d.get("url") or f"https://diavgeia.gov.gr/decision/view/{ada}",
                    "issue_date": d.get("issue_date"),
                    "amount_eur": d.get("amount_eur"),
                    "cpv_codes": [str(c) for c in (d.get("cpv") or []) if c],
                    "sectors": classify_ict_sectors(subject),
                    "fetched_at": now,
                }
                try:
                    await db[COLLECTION].update_one(
                        {"ada": ada},
                        {"$set": doc, "$setOnInsert": {"created_at": now}},
                        upsert=True,
                    )
                    inserted += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("funding calls: upsert failed {}: {}", ada, exc)
                    skipped += 1
    logger.info("funding calls sweep: inserted={} skipped={}", inserted, skipped)
    return {"inserted": inserted, "skipped": skipped, "total": await db[COLLECTION].count_documents({})}


# Αναδρομικό ιστορικό — τύποι πράξης υψηλής αξίας όπου ζει ο ΟΠΣ.
# Κάθε εύρημα μπαίνει στο funding_calls ΜΕ url → το ημερήσιο Γ1 job θα του
# φέρει το σώμα (documentUrl) → εξαγωγέας αναγνωριστών → γράφος.
_HISTORY_SEARCHES: list[tuple[str, str]] = [
    ("entaxi", "απόφαση ένταξης πράξης"),
    ("entaxi2", "ένταξη της πράξης"),
    ("entaxi3", "απόφαση ένταξης ΕΣΠΑ"),
    ("texniko", "τεχνικό δελτίο πράξης"),
    ("analipsi", "ανάληψη υποχρέωσης"),
    ("skopimotita", "έγκριση σκοπιμότητας"),
]


async def backfill_diavgeia_history(*, pages: int = 15) -> dict[str, Any]:
    """Ιστορικές αποφάσεις (ένταξη/τεχνικό δελτίο/ανάληψη/σκοπιμότητα).

    Δεν είναι συνθετικά — πραγματικές δημοσιευμένες αποφάσεις από το 2010.
    Μαζεύουμε ΚΑΙ τα δύο άκρα της αλυσίδας αναδρομικά ώστε ο πρώτος πίνακας
    μεταβάσεων να έχει εκατοντάδες κλειστές αλυσίδες, όχι δεκάδες.
    """
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    inserted = 0
    skipped = 0

    for source_key, query in _HISTORY_SEARCHES:
        for page in range(max(1, pages)):
            try:
                result = await search_awards(query, size=50, page=page, award_only=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("history backfill: search failed q={}: {}", query, exc)
                break
            decisions = result.get("decisions") or []
            if not decisions:
                break
            for d in decisions:
                ada = d.get("ada")
                if not ada:
                    continue
                existing = await db[COLLECTION].find_one({"ada": ada}, {"_id": 1})
                if existing:
                    skipped += 1
                    continue
                subject = d.get("subject") or ""
                call_type = _classify_call_type(subject)
                if call_type == "άλλο":
                    continue  # όχι θόρυβος στον γράφο
                doc = {
                    "ada": ada,
                    "source": source_key,
                    "call_type": call_type,
                    "subject": subject[:400],
                    "organization": d.get("organization_label") or d.get("organization_name"),
                    "url": d.get("url") or f"https://diavgeia.gov.gr/decision/view/{ada}",
                    "issue_date": d.get("issue_date"),
                    "amount_eur": d.get("amount_eur"),
                    "cpv_codes": [str(c) for c in (d.get("cpv") or []) if c],
                    "sectors": classify_ict_sectors(text),
                    "fetched_at": now,
                }
                try:
                    await db[COLLECTION].update_one(
                        {"ada": ada},
                        {"$set": doc, "$setOnInsert": {"created_at": now}},
                        upsert=True,
                    )
                    inserted += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("history backfill: upsert failed {}: {}", ada, exc)
    logger.info("history backfill: inserted={} skipped={}", inserted, skipped)
    return {"inserted": inserted, "skipped": skipped,
            "total": await db[COLLECTION].count_documents({})}


async def list_funding_calls(*, sector: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    q: dict[str, Any] = {}
    if sector:
        q["sectors"] = sector
    cursor = db[COLLECTION].find(q).sort([("issue_date", -1)]).limit(limit)
    out: list[dict[str, Any]] = []
    async for d in cursor:
        out.append({
            "ada": d.get("ada"),
            "source": d.get("source"),
            "call_type": d.get("call_type"),
            "subject": d.get("subject"),
            "organization": d.get("organization"),
            "url": d.get("url"),
            "issue_date": d.get("issue_date"),
            "amount_eur": d.get("amount_eur"),
            "sectors": d.get("sectors") or [],
        })
    return out
