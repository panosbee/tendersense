"""TED Europa — προκηρύξεις άνω των ορίων (EU), ICT-scoped.

TED v3 public search (χωρίς κλειδί): expert DSL `FT ~ "όρος"` — ψάχνουμε
τα ICT keywords της taxonomy, κρατάμε publication-number (dedup), link
στο xml/pdf και ICT sectors. Καθημερινό sweep.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from backend.core.ai.ict_taxonomy import classify_ict_sectors
from backend.db.mongo import get_db

COLLECTION = "ted_notices"
TED_URL = "https://api.ted.europa.eu/v3/notices/search"

_ICT_QUERIES = [
    '"cybersecurity"', '"SIEM"', '"SOC"', '"cloud"',
    '"data center"', '"network infrastructure"', '"telecommunications"',
    '"smart city"', '"video surveillance"', '"artificial intelligence"',
    '"interoperability"', '"digital transformation"',
]

# Root CPV (2ψήφια) → TED search keywords για το domain.
# Το sweep ψάχνει ΟΛΑ τα roots — το feed φιλτράρει ανά χρήστη.
ROOT_QUERIES: dict[str, list[str]] = {
    "33": ['"medical equipment"', '"hospital supplies"', '"surgical"',
           '"medical devices"', '"pharmaceutical"', '"laboratory reagents"'],
    "30": _ICT_QUERIES,
    "32": _ICT_QUERIES,
    "48": ['"software development"', '"IT services"', '"information technology"'],
    "72": ['"IT services"', '"software development"', '"consulting"'],
    "45": ['"construction works"', '"civil engineering"'],
    "44": ['"construction materials"'],
    "15": ['"food supply"', '"catering"'],
    "90": ['"cleaning services"', '"sanitation"'],
    "79": ['"security services"', '"surveillance"'],
    "71": ['"engineering services"', '"architectural"'],
    "39": ['"furniture"'],
    "18": ['"protective clothing"', '"uniforms"'],
    "50": ['"maintenance services"', '"repair"'],
    "35": _ICT_QUERIES,
    "38": ['"laboratory equipment"'],
}


def _auth_headers() -> dict[str, str]:
    from backend.config import get_settings

    headers = {"Accept": "application/json"}
    key = get_settings().ted_api_key
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


async def ted_visualise(publication_number: str, fmt: str = "PDF", language: str = "el") -> bytes | None:
    """Visualisation API — επίσημο render notice σε PDF/HTML.

    Συνταγή (επαληθευμένη live 2026-08-27):
    1. XML από https://ted.europa.eu/en/notice/{num}/xml (δημόσιο)
    2. POST /v3/notices/render — JSON {file: base64(xml), format: PDF|HTML,
       language: el|en} — Authorization Bearer key.
    """
    import base64

    from backend.config import get_settings

    if not get_settings().ted_api_key:
        logger.warning("TED visualisation skipped — χωρίς ted_api_key")
        return None
    try:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            xml_r = await client.get(f"https://ted.europa.eu/en/notice/{publication_number}/xml")
            if xml_r.status_code != 200 or len(xml_r.content) < 500:
                logger.warning("TED xml fetch [{}] for {}: {}", xml_r.status_code, publication_number, xml_r.text[:120])
                return None
            xml_b64 = base64.b64encode(xml_r.content).decode("ascii")
            r = await client.post(
                "https://api.ted.europa.eu/v3/notices/render",
                headers={"Authorization": f"Bearer {get_settings().ted_api_key}",
                         "Content-Type": "application/json"},
                json={"file": xml_b64, "format": fmt.upper(), "language": language.lower()},
            )
            if r.status_code != 200:
                logger.warning("TED render [{}] for {}: {}", r.status_code, publication_number, r.text[:150])
                return None
            return r.content
    except Exception as exc:  # noqa: BLE001
        logger.warning("TED visualisation error {}: {}", publication_number, exc)
        return None


async def ted_validate(xml_content: str) -> dict[str, Any] | None:
    """Validation API (TED CVS) — errors/warnings πριν τη δημοσίευση. ΘΕΛΕΙ key.

    Χρήση: όταν ετοιμάζουμε προκήρυξη για φορέα (buyer-side) — την
    ελέγχουμε πριν υποβληθεί. Δεν χρησιμοποιείται ακόμα — key-ready.
    """
    from backend.config import get_settings

    if not get_settings().ted_api_key:
        return None
    url = "https://api.ted.europa.eu/v3/notices/validate"
    try:
        async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
            r = await client.post(
                url,
                headers={**_auth_headers(), "Content-Type": "application/xml"},
                content=xml_content.encode("utf-8"),
            )
            if r.status_code not in (200, 201):
                logger.warning("TED validation [{}]: {}", r.status_code, r.text[:200])
                return None
            try:
                return r.json()
            except Exception:  # noqa: BLE001
                return {"raw": r.text[:500]}
    except Exception as exc:  # noqa: BLE001
        logger.warning("TED validation error: {}", exc)
        return None


async def _search_ted(query: str, limit: int = 20) -> list[dict[str, Any]]:
    return await _search_ted_raw(f'FT ~ {query} SORT BY PD DESC', limit=limit)


async def _search_ted_raw(query: str, *, limit: int = 20) -> list[dict[str, Any]]:
    payload = {
        "query": query,
        "limit": str(limit),
        "page": "1",
        "fields": ["ND", "PD", "OL"],
    }
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            r = await client.post(TED_URL, json=payload, headers=_auth_headers())
            if r.status_code != 200:
                logger.warning("TED search failed [{}] q={}: {}", r.status_code, query, r.text[:150])
                return []
            return r.json().get("notices") or []
    except Exception as exc:  # noqa: BLE001
        logger.warning("TED search error q={}: {}", query, exc)
        return []


async def ensure_indexes() -> None:
    db = get_db()
    await db[COLLECTION].create_index([("publication_number", 1)], unique=True)
    await db[COLLECTION].create_index([("sectors", 1), ("publication_date", -1)])


async def _fetch_notice_meta(publication_number: str) -> dict[str, Any]:
    """Τίτλος/χώρα/CPV/ποσό από το XML του notice (1 request, μόνο για νέα).

    Υποστηρίζει ΚΑΙ eForms (UBL — cbc:Name/ItemClassificationCode) ΚΑΙ
    παλιά TED XML (ML_TI_DOC/ORIGINAL_CPV).
    """
    import re

    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            r = await client.get(f"https://ted.europa.eu/en/notice/{publication_number}/xml")
            if r.status_code != 200:
                return {}
            xml = r.text
    except Exception as exc:  # noqa: BLE001
        logger.warning("TED xml meta fetch {}: {}", publication_number, exc)
        return {}

    def _strip(inner: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip()

    # eForms: ProcurementProject > cbc:Name
    title = ""
    m = re.search(r"<cac:ProcurementProject>(.*?)</cac:ProcurementProject>", xml, re.S)
    if m:
        nm = re.search(r"<cbc:Name[^>]*>(.*?)</cbc:Name>", m.group(1), re.S)
        if nm:
            title = _strip(nm.group(1))
    if not title:
        mm = re.search(r"<ML_TI_DOC[^>]*>(.*?)</ML_TI_DOC>", xml, re.S)
        if mm:
            title = _strip(mm.group(1))

    cpvs: list[str] = []
    for m in re.finditer(r"<cbc:ItemClassificationCode[^>]*>(\d{8})</cbc:ItemClassificationCode>", xml):
        cpvs.append(m.group(1))
    if not cpvs:
        for m in re.finditer(r"<ORIGINAL_CPV>(\d{8})</ORIGINAL_CPV>", xml):
            cpvs.append(m.group(1))

    amount = None
    ma = re.search(r"<cbc:EstimatedOverallContractAmount[^>]*>([\d.]+)</cbc:EstimatedOverallContractAmount>", xml)
    if ma:
        try:
            amount = float(ma.group(1))
        except ValueError:
            amount = None

    country = ""
    mc = re.search(r"<cbc:IdentificationCode[^>]*>([A-Z]{2,3})</cbc:IdentificationCode>", xml)
    if mc:
        country = mc.group(1)

    return {
        "title": title,
        "country": country,
        "cpv_codes": list(dict.fromkeys(cpvs))[:10],
        "amount_eur": amount,
    }


async def sweep_ted_notices() -> dict[str, Any]:
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    inserted = 0
    enriched = 0
    sem = asyncio.Semaphore(5)

    async def _meta(num: str) -> dict[str, Any]:
        async with sem:
            return await _fetch_notice_meta(num)

    queries: dict[str, list[str]] = {}
    for root, kws in ROOT_QUERIES.items():
        for kw in kws:
            roots = queries.setdefault(kw, [])
            if root not in roots:
                roots.append(root)

    for q, q_roots in queries.items():
        for n in await _search_ted(q, limit=10):
            num = n.get("publication-number") or n.get("ND")
            if not num:
                continue
            existing = await db[COLLECTION].find_one({"publication_number": num}, {"title": 1})
            pd = n.get("PD")
            links = n.get("links") or {}
            xml_url = None
            if isinstance(links.get("xml"), dict):
                xml_url = list(links["xml"].values())[0] if links["xml"] else None

            title = (existing or {}).get("title") or ""
            sectors = classify_ict_sectors(title)
            cpv_codes: list[str] = (existing or {}).get("cpv_codes") or []
            amount_eur = (existing or {}).get("amount_eur")
            meta: dict[str, Any] = {}
            if not title or title == q:
                # νέο notice — πάρε τον πραγματικό τίτλο από το XML
                meta = await _meta(num)
                if meta.get("title"):
                    title = meta["title"]
                    sectors = classify_ict_sectors(title) or sectors
                    cpv_codes = meta.get("cpv_codes") or []
                    amount_eur = meta.get("amount_eur")
                    enriched += 1
                elif not title:
                    title = q
            # Χώρα-φίλτρο: ΜΟΝΟ Ελλάδα — τα ξένα ΔΕΝ μπαίνουν στο feed.
            country = meta.get("country") or (existing or {}).get("country") or ""
            if country and country not in ("GRC", "GR", "EL"):
                continue
            # Πρώτη φορά: αν ο τίτλος δεν «τσίμπησε» ταξινόμηση, βάλε το keyword
            if not sectors:
                sectors = [q.strip('"')]
            doc = {
                "publication_number": num,
                "query": q,
                "title": title,
                "publication_date": pd,
                "xml_url": xml_url,
                "html_url": f"https://ted.europa.eu/en/notice/-/detail/{num}",
                "sectors": sectors,
                "cpv_codes": cpv_codes,
                "amount_eur": amount_eur,
                "country": country,
                "roots": q_roots,
                "fetched_at": now,
            }
            try:
                await db[COLLECTION].update_one(
                    {"publication_number": num},
                    {"$set": doc, "$setOnInsert": {"created_at": now}},
                    upsert=True,
                )
                inserted += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("TED upsert failed {}: {}", num, exc)
    logger.info("TED sweep: inserted={} enriched={}", inserted, enriched)
    # Backfill: παλιά notices χωρίς CPV δεν περνούν το αυστηρό domain φίλτρο
    missing = await db[COLLECTION].find(
        {"$or": [{"cpv_codes": {"$exists": False}}, {"cpv_codes": []}]}
    ).sort("publication_date", -1).limit(60).to_list(60)
    backfilled = 0
    for d in missing:
        num = d.get("publication_number")
        if not num:
            continue
        try:
            m = await _meta(num)
        except Exception as exc:  # noqa: BLE001
            logger.warning("TED backfill meta failed {}: {}", num, exc)
            continue
        if not m.get("title"):
            continue
        upd: dict[str, Any] = {"title": m["title"]}
        if m.get("cpv_codes"):
            upd["cpv_codes"] = m["cpv_codes"]
        if m.get("amount_eur") is not None:
            upd["amount_eur"] = m["amount_eur"]
        if m.get("country"):
            upd["country"] = m["country"]
        await db[COLLECTION].update_one({"publication_number": num}, {"$set": upd})
        backfilled += 1
    logger.info("TED backfill: {} notices", backfilled)
    return {"inserted": inserted, "enriched": enriched, "backfilled": backfilled,
            "total": await db[COLLECTION].count_documents({})}


async def sweep_ted_history(*, years: tuple[int, ...] = (2024, 2025), per_query: int = 10) -> dict[str, Any]:
    """Ιστορικό backfill — ελληνικές TED δημοσιεύσεις ανά domain.

    Τα roots προκύπτουν ΔΥΝΑΜΙΚΑ από τα cpv_roots των χρηστών (catalog_profiles).
    Κάθε keyword ψάχνεται με CY = "GRC" + εύρος έτους — τα ζεύγη με τα
    αντίστοιχα ΕΣΗΔΗΣ tenders τροφοδοτούν το lead-time dataset.
    """
    db = get_db()
    await ensure_indexes()
    now = datetime.now(timezone.utc)
    inserted = 0
    enriched = 0
    sem = asyncio.Semaphore(5)

    async def _meta(num: str) -> dict[str, Any]:
        async with sem:
            return await _fetch_notice_meta(num)

    # ΔΥΝΑΜΙΚΑ roots από τους χρήστες
    profiles = await db["catalog_profiles"].find({}, {"cpv_roots": 1}).to_list(500)
    roots: set[str] = set()
    for p in profiles:
        for r in p.get("cpv_roots") or []:
            roots.add(str(r))
    kws: dict[str, list[str]] = {}
    for root in roots:
        for kw in ROOT_QUERIES.get(root, []):
            kws.setdefault(kw, []).append(root)

    for year in years:
        for q, q_roots in kws.items():
            query = (
                f'FT ~ {q} AND CY = "GRC" '
                f"AND PD >= {year}0101 AND PD <= {year}1231 SORT BY PD DESC"
            )
            for n in await _search_ted_raw(query, limit=per_query):
                num = n.get("publication-number") or n.get("ND")
                if not num:
                    continue
                existing = await db[COLLECTION].find_one({"publication_number": num}, {"title": 1})
                pd = n.get("PD")
                title = (existing or {}).get("title") or ""
                sectors = classify_ict_sectors(title)
                cpv_codes: list[str] = (existing or {}).get("cpv_codes") or []
                amount_eur = (existing or {}).get("amount_eur")
                meta: dict[str, Any] = {}
                if not title:
                    meta = await _meta(num)
                    if meta.get("title"):
                        title = meta["title"]
                        sectors = classify_ict_sectors(title) or sectors
                        cpv_codes = meta.get("cpv_codes") or []
                        amount_eur = meta.get("amount_eur")
                        enriched += 1
                    else:
                        title = q.strip('"')
                if not sectors:
                    sectors = [q.strip('"')]
                links = n.get("links") or {}
                xml_url = None
                if isinstance(links.get("xml"), dict):
                    xml_url = list(links["xml"].values())[0] if links["xml"] else None
                doc = {
                    "publication_number": num,
                    "query": q,
                    "title": title,
                    "publication_date": pd,
                    "xml_url": xml_url,
                    "html_url": f"https://ted.europa.eu/en/notice/-/detail/{num}",
                    "sectors": sectors,
                    "cpv_codes": cpv_codes,
                    "amount_eur": amount_eur,
                    "country": meta.get("country") or "GRC",
                    "roots": q_roots,
                    "fetched_at": now,
                }
                try:
                    await db[COLLECTION].update_one(
                        {"publication_number": num},
                        {"$set": doc, "$setOnInsert": {"created_at": now}},
                        upsert=True,
                    )
                    inserted += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("TED history upsert failed {}: {}", num, exc)
    logger.info("TED history: inserted={} enriched={} roots={}", inserted, enriched, sorted(roots))
    return {"inserted": inserted, "enriched": enriched, "roots": sorted(roots)}


async def list_ted_notices(*, sector: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    db = get_db()
    q: dict[str, Any] = {}
    if sector:
        q["sectors"] = sector
    cursor = db[COLLECTION].find(q).sort([("publication_date", -1)]).limit(limit)
    out: list[dict[str, Any]] = []
    async for d in cursor:
        out.append({
            "publication_number": d.get("publication_number"),
            "title": d.get("title"),
            "publication_date": d.get("publication_date"),
            "html_url": d.get("html_url"),
            "xml_url": d.get("xml_url"),
            "sectors": d.get("sectors") or [],
            "cpv_codes": d.get("cpv_codes") or [],
        })
    return out
