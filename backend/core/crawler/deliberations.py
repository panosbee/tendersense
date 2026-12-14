"""ΕΣΗΔΗΣ Δημόσιες Διαβουλεύσεις — RSS (cerpp.eprocurement.gov.gr).

Το επίσημο κενό του γράφου έργου κλείνει εδώ: οι διαβουλεύσεις τεχνικών
προδιαγραφών του ΕΣΗΔΗΣ δημοσιεύονται σε δημόσιο RSS (isProtected=false).
Πλήρης ροή: τίτλος, κείμενο, GUID (2026DIAB…), ημερομηνία, URL.

Κάθε εύρημα:
1. Αποθηκεύεται στο `deliberations` (dedup ανά guid).
2. Περνάει από τον εξαγωγέα αναγνωριστών (ΟΠΣ/ΑΔΑ — όπου υπάρχουν).
3. Μπαίνει στον γράφο έργου με στάδιο «consultation».
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from backend.core.ai.ict_taxonomy import classify_ict_sectors
from backend.core.crawler.identifiers import store_document_identifiers
from backend.db.mongo import get_db

COLLECTION = "deliberations"
RSS_URL = (
    "https://cerpp.eprocurement.gov.gr/deliberationWebApi/rss/deliberations"
    "?isProtected=false&page={page}&size=50"
)

_AUTHORITY_RE = re.compile(
    r"(?:του|της|από το|Το|Η)\s+((?:Γ\.\s*Ν\.?|Γενικ[όο] Νοσοκομε[ίι]ο|Πανεπιστημιακ[όο]"
    r"|Δήμος|Δήμου|Περιφέρεια|Υπουργείο|ΕΦΚΑ|ΟΚΑΝΑ|ΑΣΕΠ|ΟΑΣΑ|Ν\.Π\.Δ\.Δ\.|ΔΕΥΑ)[^\n,«]{3,90})",
    re.IGNORECASE,
)


def _parse_pub_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _extract_authority(title: str, description: str) -> str:
    text = f"{title}\n{description or ''}"
    m = _AUTHORITY_RE.search(text)
    if m:
        return " ".join(m.group(1).split())[:120]
    return ""


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("guid", 1)], unique=True)
    await db[COLLECTION].create_index([("pub_date", -1)])


async def sweep_deliberations(*, max_pages: int = 20) -> dict[str, Any]:
    """Σαρώνει το RSS των διαβουλεύσεων (incremental, dedup ανά guid)."""
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    inserted = 0
    seen_guids = 0

    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 (TenderSense)"}) as client:
        for page in range(max_pages):
            try:
                r = await client.get(RSS_URL.format(page=page))
                if r.status_code != 200:
                    logger.warning("deliberations RSS page={} HTTP {}", page, r.status_code)
                    break
                root = ET.fromstring(r.text)
            except Exception as exc:  # noqa: BLE001
                logger.warning("deliberations RSS page={} failed: {}", page, exc)
                break
            items = root.findall(".//item")
            if not items:
                break
            for it in items:
                guid_el = it.find("guid")
                title_el = it.find("title")
                link_el = it.find("link")
                desc_el = it.find("description")
                pub_el = it.find("pubDate")
                guid = (guid_el.text or "").strip() if guid_el is not None else ""
                if not guid:
                    continue
                existing = await db[COLLECTION].find_one({"guid": guid}, {"_id": 1})
                if existing:
                    seen_guids += 1
                    continue
                title = (title_el.text or "").strip() if title_el is not None else ""
                link = (link_el.text or "").strip() if link_el is not None else ""
                description = (desc_el.text or "").strip() if desc_el is not None else ""
                pub_date = _parse_pub_date(pub_el.text if pub_el is not None else None)
                authority = _extract_authority(title, description)
                text = f"{title}\n{description}"
                doc = {
                    "guid": guid,
                    "title": title[:400],
                    "description": description[:5000],
                    "url": link,
                    "authority": authority,
                    "pub_date": pub_date,
                    "sectors": classify_ict_sectors(text),
                    "fetched_at": now,
                }
                try:
                    await db[COLLECTION].update_one(
                        {"guid": guid},
                        {"$set": doc, "$setOnInsert": {"created_at": now}},
                        upsert=True,
                    )
                    inserted += 1
                    # Γ0/Γ1: αναγνωριστές → γράφος έργου (στάδιο consultation)
                    await store_document_identifiers("deliberations", guid, text)
                    try:
                        from backend.core.documents.project_docs import store_project_document

                        await store_project_document(
                            doc_kind="deliberations",
                            source_id=guid,
                            ada=(link or "").rsplit("/", 1)[-1] or None,
                            title=(doc.get("title") or description or "")[:200],
                            text=text,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("deliberation RAG store {}: {}", guid, exc)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("deliberation upsert failed {}: {}", guid, exc)
            if len(items) < 50:
                break

    logger.info("deliberations sweep: inserted={} seen={}", inserted, seen_guids)
    return {"inserted": inserted, "seen": seen_guids,
            "total": await db[COLLECTION].count_documents({})}


async def list_deliberations(*, limit: int = 30) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[COLLECTION].find({}).sort([("pub_date", -1)]).limit(limit)
    out: list[dict[str, Any]] = []
    async for d in cursor:
        out.append({
            "guid": d.get("guid"),
            "title": d.get("title"),
            "authority": d.get("authority"),
            "url": d.get("url"),
            "pub_date": d.get("pub_date"),
            "sectors": d.get("sectors") or [],
        })
    return out
