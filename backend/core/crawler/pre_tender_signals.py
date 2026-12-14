"""Pre-tender σήματα Διαύγειας — ταξινόμηση τύπων αποφάσεων.

Οι «πριν την προκήρυξη» ενδείξεις: έγκριση σκοπιμότητας, ανάληψη
υποχρέωσης, προγραμματική σύμβαση, διαβούλευση, τροποποίηση προϋπολογισμού.
Ντετερμινιστική ταξινόμηση — κάθε σήμα με ΑΔΑ και URL.
"""
from __future__ import annotations

import unicodedata
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.core.ai.ict_taxonomy import classify_ict_sectors
from backend.core.diavgeia.client import search_awards
from backend.db.mongo import get_db

COLLECTION = "pre_tender_signals"

_TYPE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("έγκριση σκοπιμότητας", ("σκοπιμότητ", "τεχνικό δελτίο", "έγκριση μελέτης σκοπιμότητας")),
    ("προγραμματική σύμβαση", ("προγραμματική", "προγραμματικης")),
    ("ανάληψη υποχρέωσης", ("ανάληψη υποχρέωσης", "ανάληψης υποχρέωσης", "αναληψη υποχρεωσης")),
    ("τροποποίηση προϋπολογισμού", ("τροποποίηση προϋπολογισμού", "αναμόρφωση προϋπολογισμού", "αναμορφωση")),
    ("διαβούλευση", ("διαβούλευση", "διαβουλευση", "δημόσια διαβούλευση", "πρόσκληση διαβούλευσης")),
]

_SEARCH_QUERIES: list[str] = [
    "έγκριση σκοπιμότητας έργου",
    "προγραμματική σύμβαση",
    "ανάληψη υποχρέωσης έργο",
    "τροποποίηση προϋπολογισμού έργου",
    "πρόσκληση δημόσια διαβούλευση",
    "δημόσια διαβούλευση",
    "διαβούλευση τεχνικών προδιαγραφών",
    "πρόσκληση διαβούλευσης",
    "σχέδιο διακήρυξης",
    "έγκριση τεχνικών προδιαγραφών",
]


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def classify_decision_type(subject: str) -> str:
    s = _fold(subject)
    for label, keywords in _TYPE_RULES:
        if any(_fold(k) in s for k in keywords):
            return label
    return "άλλο"


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("ada", 1)], unique=True)
    await db[COLLECTION].create_index([("signal_type", 1), ("issue_date", -1)])


async def sweep_pre_tender_signals(*, pages: int = 1) -> dict[str, Any]:
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    inserted = 0
    seen: set[str] = set()
    for query in _SEARCH_QUERIES:
        for page in range(max(1, pages)):
            try:
                result = await search_awards(query, size=50, page=page, award_only=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("signals search failed q={}: {}", query, exc)
                break
            decisions = result.get("decisions") or []
            if not decisions:
                break
            for d in decisions:
                ada = d.get("ada")
                if not ada or ada in seen:
                    continue
                seen.add(ada)
                subject = d.get("subject") or ""
                signal_type = classify_decision_type(subject)
                if signal_type == "άλλο":
                    continue
                text = f"{subject} {d.get('description') or ''}"
                doc = {
                    "ada": ada,
                    "signal_type": signal_type,
                    "subject": subject[:400],
                    "organization": d.get("organization_label") or d.get("organization_name"),
                    "url": d.get("url") or f"https://diavgeia.gov.gr/decision/view/{ada}",
                    "issue_date": d.get("issue_date"),
                    "amount_eur": d.get("amount_eur"),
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
                    logger.warning("signal upsert failed {}: {}", ada, exc)
    logger.info("pre-tender signals sweep: inserted={}", inserted)
    return {"inserted": inserted, "total": await db[COLLECTION].count_documents({})}


async def list_pre_tender_signals(*, signal_type: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    q: dict[str, Any] = {}
    if signal_type:
        q["signal_type"] = signal_type
    cursor = db[COLLECTION].find(q).sort([("issue_date", -1)]).limit(limit)
    out: list[dict[str, Any]] = []
    async for d in cursor:
        out.append({
            "ada": d.get("ada"),
            "signal_type": d.get("signal_type"),
            "subject": d.get("subject"),
            "organization": d.get("organization"),
            "url": d.get("url"),
            "issue_date": d.get("issue_date"),
            "amount_eur": d.get("amount_eur"),
            "sectors": d.get("sectors") or [],
        })
    return out
