"""GDELT 2.0 Events ingestion, global geo relevance and exact entity linkage.

The engine keeps globally geo-located events and only links exact company
names already present in the market graph. GDELT GKG and free-text actor
resolution are intentionally out of scope for this first production slice.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from loguru import logger

EVENT_COLLECTION = "gdelt_events"
LAST_UPDATE_URL = "https://data.gdeltproject.org/gdeltv2/lastupdate.txt"
EXPORT_COLUMNS = 61
GREEK_COUNTRY = "GR"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _norm_name(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^0-9a-zα-ω ]+", " ", text)
    return " ".join(text.split())


def _dt(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if len(raw) >= 8 and raw[:8].isdigit():
        try:
            return datetime.strptime(raw[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0



def _fallback_urls(url: str, steps: int = 8) -> list[str]:
    match = re.search(r"(\d{14})\.export\.CSV\.zip", url)
    if not match:
        return []
    try:
        stamp = datetime.strptime(match.group(1), "%Y%m%d%H%M%S")
    except ValueError:
        return []
    out: list[str] = []
    for i in range(1, steps + 1):
        prev = (stamp - timedelta(minutes=15 * i)).strftime("%Y%m%d%H%M%S")
        out.append(url.replace(match.group(1), prev, 1))
    return out


async def _latest_export_url() -> str | None:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        response = await client.get(LAST_UPDATE_URL)
        response.raise_for_status()
    for line in response.text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-1].endswith(".export.CSV.zip"):
            return parts[-1]
    return None


async def _download(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.content


def parse_export_zip(blob: bytes) -> list[dict[str, Any]]:
    """Parse a GDELT 2.0 .export.CSV.zip into normalized rows."""
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        name = next((n for n in archive.namelist() if n.endswith(".CSV")), None)
        if not name:
            return []
        raw = archive.read(name).decode("utf-8", "replace")
    rows: list[dict[str, Any]] = []
    for values in csv.reader(io.StringIO(raw), delimiter="\t"):
        if len(values) < EXPORT_COLUMNS:
            continue
        rows.append({
            "global_event_id": values[0],
            "event_date": _dt(values[1]),
            "actor1_code": values[5],
            "actor1_name": values[6],
            "actor1_country": values[7],
            "actor2_code": values[15],
            "actor2_name": values[16],
            "actor2_country": values[17],
            "is_root_event": _int(values[25]),
            "event_code": values[26],
            "event_root": values[28],
            "quad_class": _int(values[29]),
            "goldstein": _num(values[30]),
            "num_mentions": _int(values[31]),
            "num_sources": _int(values[32]),
            "num_articles": _int(values[33]),
            "avg_tone": _num(values[34]),
            "action_geo_country": values[53],
            "action_geo_name": values[52],
            "action_lat": _num(values[56]),
            "action_lon": _num(values[57]),
            "source_url": values[60],
            "source_file": name,
        })
    return rows


def global_relevance(row: dict[str, Any]) -> bool:
    """Keep globally geo-located events; localization happens in the graph."""
    return any(str(row.get(key) or "").strip() for key in (
        "action_geo_country", "actor1_country", "actor2_country"))


async def company_name_map(db: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    cursor = db["market_companies"].find(
        {}, {"vat": 1, "name": 1, "aliases": 1})
    async for row in cursor:
        vat = str(row.get("vat") or "").strip()
        name = str(row.get("name") or "").strip()
        if (len(vat) < 5 or not any(ch.isdigit() for ch in vat)
                or len(name) < 3 or not any(ch.isalpha() for ch in name)):
            continue
        out.setdefault(_norm_name(name), {"vat": vat, "name": name})
        for alias in row.get("aliases") or []:
            alias = str(alias or "").strip()
            normalized = _norm_name(alias)
            if len(normalized) >= 4 and any(ch.isalpha() for ch in alias):
                out.setdefault(normalized, {"vat": vat, "name": name})
    return out


def link_companies(row: dict[str, Any],
                   names: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    linked: dict[str, dict[str, str]] = {}
    for key in ("actor1_name", "actor2_name"):
        name = _norm_name(row.get(key))
        match = names.get(name)
        if match:
            linked[match["vat"]] = match
    return list(linked.values())


def build_event(row: dict[str, Any],
                linked: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "global_event_id": row["global_event_id"],
        "event_date": row["event_date"],
        "actor1_name": row["actor1_name"],
        "actor1_country": row["actor1_country"],
        "actor2_name": row["actor2_name"],
        "actor2_country": row["actor2_country"],
        "event_code": row["event_code"],
        "event_root": row["event_root"],
        "quad_class": row["quad_class"],
        "goldstein": row["goldstein"],
        "num_mentions": row["num_mentions"],
        "num_sources": row["num_sources"],
        "num_articles": row["num_articles"],
        "avg_tone": row["avg_tone"],
        "action_geo_country": row["action_geo_country"],
        "action_geo_name": row["action_geo_name"],
        "action_lat": row["action_lat"],
        "action_lon": row["action_lon"],
        "source_url": row["source_url"],
        "linked_companies": linked,
        "source": "gdelt_events",
        "fetched_at": _now(),
    }


async def ingest_latest(db: Any, *, limit: int = 5000) -> dict[str, int]:
    """Download and ingest the latest 15-minute GDELT Events export."""
    stats = {"downloaded": 0, "parsed": 0, "global": 0, "stored": 0,
             "linked": 0, "skipped": 0}
    try:
        url = await _latest_export_url()
        if not url:
            return {**stats, "error": 1}
        try:
            blob = await _download(url)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            blob = b""
            for fallback in _fallback_urls(url):
                try:
                    blob = await _download(fallback)
                    url = fallback
                    break
                except httpx.HTTPStatusError as inner:
                    if inner.response.status_code != 404:
                        raise
            if not blob:
                raise exc
        stats["downloaded"] = len(blob)
        rows = parse_export_zip(blob)
        stats["parsed"] = len(rows)
        names = await company_name_map(db)
        for row in rows:
            if not global_relevance(row):
                continue
            stats["global"] += 1
            linked = link_companies(row, names)
            doc = build_event(row, linked)
            await db[EVENT_COLLECTION].update_one(
                {"global_event_id": row["global_event_id"]},
                {"$set": doc,
                 "$setOnInsert": {"created_at": _now()}},
                upsert=True,
            )
            stats["stored"] += 1
            if linked:
                stats["linked"] += 1
            if stats["global"] >= max(1, int(limit)):
                break
        await db[EVENT_COLLECTION].create_index("global_event_id", unique=True)
        await db[EVENT_COLLECTION].create_index("event_date")
        await db[EVENT_COLLECTION].create_index(
            "created_at", expireAfterSeconds=180 * 24 * 3600,
            name="gdelt_events_ttl")
        await db[EVENT_COLLECTION].create_index("action_geo_country")
        await db[EVENT_COLLECTION].create_index("linked_companies.vat")
        return stats
    except Exception as exc:  # noqa: BLE001 - scheduled ingestion is fail-safe
        logger.warning("gdelt events ingest failed: {}", exc)
        return {**stats, "error": 1}


async def list_events(
    db: Any,
    *,
    days: int = 7,
    company_vat: str | None = None,
    company_vats: set[str] | None = None,
    country: str | None = None,
    linked_only: bool = False,
    limit: int = 50,
) -> list[dict[str, Any]]:
    since = _now() - timedelta(days=max(1, min(int(days), 90)))
    q: dict[str, Any] = {"event_date": {"$gte": since}}
    vats = set(company_vats or set())
    if company_vat:
        vats.add(str(company_vat))
    if country:
        q["$or"] = [
            {"action_geo_country": country.upper()},
            {"actor1_country": country.upper()},
            {"actor2_country": country.upper()},
        ]
    if vats:
        q["linked_companies.vat"] = {"$in": sorted(vats)}
    elif linked_only:
        q["linked_companies.0"] = {"$exists": True}
    cursor = db[EVENT_COLLECTION].find(q, {"_id": 0}).sort(
        [("event_date", -1), ("num_mentions", -1)]).limit(
        max(1, min(int(limit), 100)))
    return await cursor.to_list(max(1, min(int(limit), 100)))
