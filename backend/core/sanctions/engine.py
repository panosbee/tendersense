"""Sanctions engine — UN + OFAC στο ΚΟΙΝΟ sanctions_entities (FISMA schema).

ΣΥΝΥΠΑΡΞΗ με investsense/sanctions.py (FISMA EU, δικό του daily job):
- ΙΔΙΑ collection, ΙΔΙΟ schema (logical_id/names/name_norms/...) —
  τα UN/OFAC μπαίνουν ως logical_id "un:…"/"ofac:…" → το fuzzy screening
  του InvestSense τα βλέπει ΚΑΙ αυτά.
- Το matching των 79.5k market_companies τρέχει ΕΔΩ (strict precision
  rules), διαβάζοντας ΟΛΕΣ τις οντότητες (EU + UN + OFAC)!
"""
from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from backend.core.sanctions.lists import (
    SanctionsIndex,
    build_hit_doc,
    name_tokens,
    parse_ofac_csv,
    parse_un_xml,
)
from backend.db.mongo import get_db
from backend.utils.greek_text import normalize as gnorm

SOURCES: dict[str, tuple[str, Any]] = {
    "un": ("https://scsanctions.un.org/resources/xml/en/consolidated.xml",
           parse_un_xml),
    "ofac": ("https://sanctionslistservice.ofac.treas.gov/api/download/sdn.csv",
             parse_ofac_csv),
}

ENTITIES = "sanctions_entities"
STATE = "sanctions_state"
BATCH = 2000


def _to_fisma_docs(entries: list[dict], now: datetime) -> list[dict]:
    """UN/OFAC entries → ΚΟΙΝΟ schema (συμβατό με investsense/sanctions)."""
    docs = []
    for e in entries:
        names = [e.get("name")] + list(e.get("aliases") or [])
        names = [n for n in names if n]
        if not names:
            continue
        docs.append({
            "logical_id": f"{e.get('source')}:{e.get('uid')}",
            "source": e.get("source"),
            "uid": str(e.get("uid") or ""),
            "subject_type": e.get("type"),
            "programme": e.get("program") or None,
            "designation_date": e.get("listed_at"),
            "names": names,
            "name_norms": [gnorm(n) for n in names],
            "fetched_at": now,
        })
    return docs


async def _fetch_entries(sources: list[str]) -> tuple[list[dict], dict]:
    import httpx

    entries: list[dict] = []
    counts: dict[str, int] = {}
    async with httpx.AsyncClient(timeout=180, follow_redirects=True) as c:
        for key in sources:
            url, parser = SOURCES[key]
            resp = await c.get(url)
            resp.raise_for_status()
            parsed = parser(resp.text)
            counts[key] = len(parsed)
            entries.extend(parsed)
            logger.info("sanctions {}: {} entries", key, len(parsed))
    return entries, counts


async def refresh_market_sanctions(
    *, dry_run: bool = False, sources: list[str] | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = get_db()
    now = datetime.now(UTC)
    srcs = sources or list(SOURCES)

    entries, counts = await _fetch_entries(srcs)

    # Ενιαίο index: ΟΛΕΣ οι οντότητες (FISMA EU + UN + OFAC) από την κοινή
    # collection — έτσι το matching καλύπτει και την EU λίστα!
    index_entries: list[dict[str, Any]] = []
    async for d in db[ENTITIES].find(
            {}, {"logical_id": 1, "source": 1, "uid": 1, "subject_type": 1,
                 "programme": 1, "names": 1}):
        names = d.get("names") or []
        if not names:
            continue
        typ_raw = str(d.get("subject_type") or "").lower()
        kind = "individual" if "person" in typ_raw else "entity"
        index_entries.append({
            "source": d.get("source") or "eu",
            "uid": d.get("logical_id") or d.get("uid"),
            "name": names[0], "aliases": names[1:],
            "type": kind, "program": d.get("programme"),
        })

    # + τα fetched αυτού του run (in-memory — ΣΩΣΤΟ ΚΑΙ στο dry-run!)
    seen_ids = {e.get("uid") for e in index_entries}
    for e in entries:
        lid = f"{e.get('source')}:{e.get('uid')}"
        if lid in seen_ids:
            continue
        seen_ids.add(lid)
        index_entries.append({
            "source": e.get("source"), "uid": lid,
            "name": e.get("name"), "aliases": e.get("aliases") or [],
            "type": e.get("type"), "program": e.get("program"),
        })

    # token frequency από τα 79.5k εταιρικά ονόματα → distinctive rules
    companies: list[tuple[str, str, list[str]]] = []
    freq: dict[str, int] = {}
    cur = db.market_companies.find({}, {"vat": 1, "name": 1, "aliases": 1})
    async for co in cur:
        name = co.get("name") or ""
        companies.append((str(co.get("vat")), name,
                          list(co.get("aliases") or [])))
        for t in name_tokens(name):
            freq[t] = freq.get(t, 0) + 1
    distinct_max = max(20, len(companies) // 2000)
    index = SanctionsIndex(index_entries, token_freq=freq,
                           distinct_max=distinct_max)

    checked = 0
    hits: dict[str, list[dict[str, Any]]] = {}
    hit_names: dict[str, str] = {}
    for vat, name, aliases in companies:
        checked += 1
        if not name or name == "—":
            continue
        ms = index.match(name, aliases)
        if ms:
            hits[vat] = [{**m["entry"], "match": m["match"]} for m in ms]
            hit_names[vat] = str(name)[:80]

    stats: dict[str, Any] = {
        "sources": counts,
        "entries": len(entries),
        "index_entities": len(index_entries),
        "checked_companies": checked,
        "hits": len(hits),
        "stale_cleared": 0,
        "dry_run": bool(dry_run),
        "duration_sec": round(time.perf_counter() - t0, 1),
    }
    if dry_run:
        stats["sample_hits"] = [
            {"vat": v, "company": hit_names.get(v),
             "entry": hits[v][0].get("name"),
             "match": hits[v][0].get("match")}
            for v in list(hits)[:10]]
        return stats

    # ── writes: UN/OFAC → ΚΟΙΝΟ schema (FISMA-compatible) ──
    # 1) legacy cleanup: παλιά δικά-μας docs χωρίς logical_id
    await db[ENTITIES].delete_many(
        {"source": {"$in": srcs}, "logical_id": {"$exists": False}})
    # 2) per-source replace
    for key in srcs:
        await db[ENTITIES].delete_many({"source": key})
    docs = _to_fisma_docs(entries, now)
    from pymongo import InsertOne

    for i in range(0, len(docs), BATCH):
        await db[ENTITIES].bulk_write(
            [InsertOne(d) for d in docs[i:i + BATCH]], ordered=False)

    # ── stale cleanup: παλιά hits που ΔΕΝ ισχύουν πια ──
    stale = 0
    async for d in db.market_companies.find({"sanctions.hit": True},
                                            {"vat": 1}):
        if str(d.get("vat")) not in hits:
            await db.market_companies.update_one(
                {"_id": d["_id"]}, {"$unset": {"sanctions": ""}})
            stale += 1

    # ── hits ──
    for vat, hs in hits.items():
        await db.market_companies.update_one(
            {"vat": vat},
            {"$set": {"sanctions": build_hit_doc(hs, now=now)}})

    stats["stale_cleared"] = stale
    sample = []
    async for d in db.market_companies.find(
            {"sanctions.hit": True},
            {"vat": 1, "name": 1, "sanctions": 1}).limit(10):
        sample.append({
            "vat": d.get("vat"), "company": d.get("name"),
            "entry": ((d.get("sanctions") or {}).get("entries")
                      or [{}])[0].get("name"),
        })
    await db[STATE].update_one(
        {"key": "state"},
        {"$set": {"key": "state", "updated_at": now,
                  "sources": counts, "entries": len(entries),
                  "checked_companies": checked, "hits": len(hits),
                  "sample": sample}},
        upsert=True)

    logger.info("market sanctions refreshed: {}", stats)
    return stats


refresh_sanctions = refresh_market_sanctions  # legacy alias (CLI/tests)

__all__ = ["SOURCES", "refresh_market_sanctions", "refresh_sanctions"]
