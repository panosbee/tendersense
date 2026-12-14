"""Sites φορέων monitoring — νέες αναρτήσεις σε site δημόσιων φορέων.

Οι φορείς δημοσιεύουν ΔΙΑΚΗΡΥΞΕΙΣ/αποφάσεις στα site τους ΠΡΙΝ ή ΠΑΡΑΛΛΗΛΑ
με τα portals. Παρακολουθούμε λίστα-στόχο URLs (config), καθημερινά:
- fetch κάθε σελίδα (SSRF-guarded local fetch)
- hash του κειμένου → αν ΑΛΛΑΞΕ από την προηγούμενη μέρα → σήμα
- ταξινόμηση ICT sectors + αποθήκευση στο site_watch.

Ντετερμινιστικό, τίμιο: μόνο «η σελίδα άλλαξε» — όχι ερμηνεία περιεχομένου.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from backend.config import get_settings
from backend.core.ai.ict_taxonomy import classify_ict_sectors
from backend.core.web.local_fetch import fetch_web_text_async
from backend.db.mongo import get_db

COLLECTION = "site_watch"


def _target_urls() -> list[str]:
    raw = (get_settings().site_watch_urls or "").strip()
    return [u.strip() for u in raw.split(",") if u.strip().startswith("http")]


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("url", 1)], unique=True)
    await db[COLLECTION].create_index([("changed_at", -1)])


async def sweep_site_watch() -> dict[str, Any]:
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    changed = 0
    checked = 0
    for url in _target_urls():
        checked += 1
        try:
            text = await fetch_web_text_async(url, max_chars=30000)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""
            prev = await db[COLLECTION].find_one({"url": url}, {"digest": 1})
            if not text:
                logger.warning("site watch: empty fetch {}", url)
                continue
            if prev and prev.get("digest") == digest:
                continue  # αμετάβλητο — σιωπή
            sectors = classify_ict_sectors(text)
            await db[COLLECTION].update_one(
                {"url": url},
                {"$set": {
                    "digest": digest,
                    "text_len": len(text),
                    "sectors": sectors,
                    "changed_at": now,
                }, "$setOnInsert": {"created_at": now}},
                upsert=True,
            )
            if prev:
                changed += 1
                logger.info("site watch: ΑΛΛΑΓΗ σε {} ({} chars, sectors={})", url, len(text), sectors)
        except Exception as exc:  # noqa: BLE001
            logger.warning("site watch failed {}: {}", url, exc)
    return {"checked": checked, "changed": changed, "targets": len(_target_urls())}


async def list_site_watch(limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    cursor = db[COLLECTION].find({}).sort([("changed_at", -1)]).limit(limit)
    out: list[dict[str, Any]] = []
    async for d in cursor:
        out.append({
            "url": d.get("url"),
            "text_len": d.get("text_len"),
            "sectors": d.get("sectors") or [],
            "changed_at": d.get("changed_at"),
        })
    return out
