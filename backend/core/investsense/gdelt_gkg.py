"""Minimal GDELT 2.0 GKG ingestion for cross-domain context.

GKG is intentionally filtered to watch countries before storage; it is a
global-theme context layer, not a second firehose. Exact company links are
attached only when an organization name already exists in the market graph.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from loguru import logger

from backend.core.investsense.gdelt_events import company_name_map

GKG_COLLECTION = "gdelt_gkg"
LAST_UPDATE_URL = "https://data.gdeltproject.org/gdeltv2/lastupdate.txt"
WATCH_COUNTRIES = {
    "GR", "PL", "US", "CN", "TR", "IL", "UA", "RU", "DE", "FR",
    "GB", "IT", "ES", "CY", "NL", "BE", "SE", "NO", "FI", "DK",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if len(raw) >= 14 and raw[:14].isdigit():
        try:
            return datetime.strptime(raw[:14], "%Y%m%d%H%M%S").replace(
                tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _list(value: Any, limit: int = 40) -> list[str]:
    out = [x.strip() for x in str(value or "").split(";") if x.strip()]
    return out[:limit]


def _tone(value: Any) -> dict[str, float] | None:
    parts = str(value or "").split(",")
    if len(parts) < 2:
        return None
    try:
        return {"tone": float(parts[0]), "positive": float(parts[1]),
                "negative": float(parts[2]) if len(parts) > 2 else None}
    except (TypeError, ValueError):
        return None


def _countries(locations: list[str]) -> set[str]:
    out: set[str] = set()
    for item in locations:
        tokens = [x for x in str(item).split("#") if len(x) == 2]
        for token in tokens:
            if token.isalpha():
                out.add(token.upper())
    return out


async def _latest_url() -> str | None:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        response = await client.get(LAST_UPDATE_URL)
        response.raise_for_status()
    for line in response.text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-1].endswith(".gkg.csv.zip"):
            return parts[-1]
    return None


def _fallback_gkg_urls(url: str, steps: int = 8) -> list[str]:
    match = re.search(r"(\d{14})\.gkg\.csv\.zip", url)
    if not match:
        return []
    try:
        stamp = datetime.strptime(match.group(1), "%Y%m%d%H%M%S")
    except ValueError:
        return []
    return [
        url.replace(match.group(1),
                    (stamp - timedelta(minutes=15 * i)).strftime("%Y%m%d%H%M%S"), 1)
        for i in range(1, steps + 1)
    ]


async def _download(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.content


def parse_zip(blob: bytes) -> list[dict[str, Any]]:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        name = next((n for n in archive.namelist()
                     if n.lower().endswith(".csv")), None)
        if not name:
            return []
        raw = archive.read(name).decode("utf-8", "replace")
    rows: list[dict[str, Any]] = []
    for values in csv.reader(io.StringIO(raw), delimiter="\t"):
        if len(values) < 15:
            continue
        locations = _list(values[9])
        countries = _countries(locations)
        if not (countries & WATCH_COUNTRIES):
            continue
        rows.append({
            "gkg_record_id": values[0],
            "date": _dt(values[1]),
            "source": values[3],
            "document_url": values[4],
            "themes": _list(values[7], 30),
            "locations": locations[:12],
            "countries": sorted(countries),
            "persons": _list(values[11], 20),
            "organizations": _list(values[13], 20),
            "tone": _tone(values[15]),
        })
    return rows


def _link_companies(row: dict[str, Any],
                    names: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    linked: dict[str, dict[str, str]] = {}
    for org in row.get("organizations") or []:
        normalized = re.sub(r"[^0-9a-zα-ω ]+", " ",
                            str(org).casefold()).strip()
        normalized = re.sub(r"\s+", " ", normalized)
        match = names.get(normalized)
        if match:
            linked[match["vat"]] = match
    return list(linked.values())


async def ingest_latest(db: Any, *, limit: int = 3000) -> dict[str, int]:
    stats = {"downloaded": 0, "parsed": 0, "stored": 0, "linked": 0,
             "skipped": 0}
    try:
        url = await _latest_url()
        if not url:
            return {**stats, "error": 1}
        try:
            blob = await _download(url)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            blob = b""
            for fallback in _fallback_gkg_urls(url):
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
        rows = parse_zip(blob)
        stats["parsed"] = len(rows)
        names = await company_name_map(db)
        for row in rows:
            linked = _link_companies(row, names)
            doc = {
                **row,
                "linked_companies": linked,
                "fetched_at": _now(),
                "created_at": _now(),
            }
            await db[GKG_COLLECTION].update_one(
                {"gkg_record_id": row["gkg_record_id"]},
                {"$set": doc},
                upsert=True,
            )
            stats["stored"] += 1
            if linked:
                stats["linked"] += 1
            if stats["stored"] >= max(1, int(limit)):
                break
        await db[GKG_COLLECTION].create_index(
            "gkg_record_id", unique=True)
        await db[GKG_COLLECTION].create_index("date")
        await db[GKG_COLLECTION].create_index("countries")
        await db[GKG_COLLECTION].create_index(
            "created_at", expireAfterSeconds=180 * 24 * 3600,
            name="gdelt_gkg_ttl")
        return stats
    except Exception as exc:  # noqa: BLE001
        logger.warning("gdelt gkg ingest failed: {}", exc)
        return {**stats, "error": 1}


def relevance_score(row: dict[str, Any], *, theme: str | None = None,
                    country: str | None = None) -> int:
    """Deterministic relevance score; not a semantic truth claim."""
    score = 0
    if row.get("linked_companies"):
        score += 2
    countries = {str(c).upper() for c in (row.get("countries") or [])}
    if country and country.upper() in countries:
        score += 2
    if theme:
        wanted = theme.upper()
        themes = {str(t).upper() for t in (row.get("themes") or [])}
        if any(wanted in t for t in themes):
            score += 1
    return score


async def list_documents(
    db: Any,
    *,
    days: int = 7,
    country: str | None = None,
    theme: str | None = None,
    limit: int = 50,
    relevant_only: bool = False,
) -> list[dict[str, Any]]:
    since = _now() - timedelta(days=max(1, min(int(days), 90)))
    q: dict[str, Any] = {"date": {"$gte": since}}
    if country:
        q["countries"] = country.upper()
    if theme:
        q["themes"] = {"$regex": re.escape(theme), "$options": "i"}
    rows = await db[GKG_COLLECTION].find(q, {"_id": 0}).sort(
        "date", -1).limit(max(1, min(int(limit), 100))).to_list(100)
    if relevant_only:
        threshold = 2
        rows = [
            row for row in rows
            if relevance_score(row, theme=theme, country=country) >= threshold
        ]
    return rows
