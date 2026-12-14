"""TED notice adapter for the graph (read-only).

TED is a separate source: notice -> buyer/authority + CPVs + optional exact
tender link. Buyer data is extracted from the public TED XML and cached back on
``ted_notices``. No supplier/contract relationship is invented from TED.
"""
from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

LINKS = "ted_tender_links"

NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:"
           "CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:"
           "CommonBasicComponents-2",
    "efac": "http://data.europa.eu/p27/eforms-ubl-extension-aggregate-components/1",
    "efbc": "http://data.europa.eu/p27/eforms-ubl-extension-basic-components/1",
}


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value not in (None, "") else None


def _key(prefix: str, value: Any) -> str:
    raw = str(value or "").strip()
    if len(raw) > 80:
        raw = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:20]
    return f"{prefix}:{raw}"


def _text(root: ET.Element, path: str) -> str:
    node = root.find(path, NS)
    return (node.text or "").strip() if node is not None else ""


def parse_ted_xml(xml: str) -> dict[str, Any]:
    """Pure-ish parser of eForms UBL XML. Returns only fields present."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return {}
    title = _text(root, ".//cac:ProcurementProject/cbc:Name")
    if not title:
        title = _text(root, ".//ML_TI_DOC")
    cpvs = []
    for n in root.findall(".//cbc:ItemClassificationCode", NS):
        v = (n.text or "").strip()
        if len(v) >= 8 and v[:8].isdigit():
            cpvs.append(v[:8])
    if not cpvs:
        for n in root.findall(".//ORIGINAL_CPV", NS):
            v = (n.text or "").strip()
            if len(v) >= 8 and v[:8].isdigit():
                cpvs.append(v[:8])
    amount = None
    raw_amount = _text(root, ".//cbc:EstimatedOverallContractAmount")
    if not raw_amount:
        raw_amount = _text(root, ".//cbc:TotalAmount")
    try:
        amount = float(raw_amount) if raw_amount else None
    except ValueError:
        amount = None

    orgs: dict[str, dict[str, Any]] = {}
    for org in root.findall(".//efac:Organizations/efac:Organization", NS):
        oid = _text(org, "efac:Company/cac:PartyIdentification/cbc:ID")
        if not oid:
            continue
        orgs[oid] = {
            "name": _text(org, "efac:Company/cac:PartyName/cbc:Name"),
            "city": _text(org, "efac:Company/cac:PostalAddress/cbc:CityName"),
            "country": _text(
                org,
                "efac:Company/cac:PostalAddress/cac:Country/"
                "cbc:IdentificationCode"),
            "company_id": _text(
                org, "efac:Company/cac:PartyLegalEntity/cbc:CompanyID"),
        }
    buyer_id = _text(
        root, ".//cac:ContractingParty/cac:Party/cac:PartyIdentification/cbc:ID")
    buyer = orgs.get(buyer_id) or {}
    if not buyer.get("name"):
        buyer["name"] = _text(
            root, ".//cac:ContractingParty/cac:Party/cac:PartyName/cbc:Name")
    publication_number = _text(
        root, ".//efac:Publication/efbc:NoticePublicationID")
    if publication_number.startswith("00"):
        publication_number = publication_number[2:]
    return {
        "title": title,
        "cpv_codes": list(dict.fromkeys(cpvs))[:12],
        "amount_eur": amount,
        "buyer_id": buyer_id or None,
        "buyer_name": buyer.get("name") or None,
        "buyer_city": buyer.get("city") or None,
        "buyer_country": buyer.get("country") or None,
        "buyer_company_id": buyer.get("company_id") or None,
        "publication_number": publication_number or None,
    }


async def _fetch_xml(url: str) -> str:
    if not url:
        return ""
    try:
        async with httpx.AsyncClient(timeout=45, follow_redirects=True) as c:
            r = await c.get(url)
        return r.text if r.status_code == 200 else ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("[TEDGraph] xml fetch failed {}: {}", url, exc)
        return ""


async def enrich_pending_notices(db: Any, *, limit: int = 20) -> dict[str, Any]:
    """Bounded TED XML buyer enrichment; no graph fact is written here."""
    cur = db["ted_notices"].find(
        {"$or": [{"buyer_name": {"$exists": False}}, {"buyer_name": None}],
         "xml_url": {"$exists": True, "$ne": ""}},
        {"publication_number": 1, "xml_url": 1, "title": 1,
         "cpv_codes": 1, "amount_eur": 1},
    ).sort("fetched_at", -1).limit(max(1, min(100, limit)))
    rows = [r async for r in cur]
    enriched = checked = 0
    for n in rows:
        parsed = parse_ted_xml(await _fetch_xml(str(n.get("xml_url") or "")))
        checked += 1
        if not parsed:
            continue
        updates = {k: parsed.get(k) for k in (
            "buyer_id", "buyer_name", "buyer_city", "buyer_country",
            "buyer_company_id") if parsed.get(k) is not None}
        updates["ted_parsed_at"] = datetime.utcnow()
        if updates.get("buyer_name"):
            enriched += 1
        await db["ted_notices"].update_one(
            {"publication_number": n["publication_number"]},
            {"$set": updates})
    return {"checked": checked, "enriched": enriched}


def _parse_date(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            v = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


async def enqueue_tender_candidates(
    db: Any, *, limit: int = 20,
) -> dict[str, Any]:
    """Bounded fuzzy TED↔tender candidates; never an automatic link."""
    from backend.core.crawler.ted_lead_time import _jaccard, _tokens

    ted = await db["ted_notices"].find(
        {"country": {"$in": ["GRC", "GR", "EL"]},
         "cpv_codes.0": {"$exists": True},
         "publication_date": {"$exists": True}},
        {"publication_number": 1, "title": 1, "publication_date": 1,
         "cpv_codes": 1},
    ).sort("publication_date", -1).limit(max(1, min(100, limit))).to_list(
        max(1, min(100, limit)))
    tenders = await db["tenders"].find(
        {"published_at": {"$exists": True}, "cpv_codes.0": {"$exists": True}},
        {"_id": 1, "title": 1, "published_at": 1, "cpv_codes": 1,
         "source_id": 1},
    ).sort("published_at", -1).limit(3000).to_list(3000)
    queued = 0
    for n in ted:
        pd = _parse_date(n.get("publication_date"))
        t_tokens = _tokens(n.get("title") or "")
        if not pd or len(t_tokens) < 4:
            continue
        roots = {(c or "")[:2] for c in (n.get("cpv_codes") or [])}
        best = None
        for t in tenders:
            pub = _parse_date(t.get("published_at"))
            if not pub:
                continue
            days = (pub - pd).days
            if not (-7 <= days <= 120):
                continue
            d_tokens = _tokens(t.get("title") or "")
            if len(d_tokens) < 4:
                continue
            jac = _jaccard(t_tokens, d_tokens)
            d_roots = {(c or "")[:2] for c in (t.get("cpv_codes") or [])}
            if jac >= 0.6 and (roots & d_roots or jac >= 0.75):
                if best is None or jac > best[0]:
                    best = (jac, t)
        if not best:
            continue
        jac, t = best
        key = "ted:" + str(n["publication_number"]) + ":" + str(t["_id"])
        doc = {
            "_id": hashlib.sha256(key.encode()).hexdigest(),
            "kind": "ted_tender_link",
            "status": "pending",
            "ted_publication_number": n["publication_number"],
            "ted_title": n.get("title"),
            "tender_id": str(t["_id"]),
            "tender_title": t.get("title"),
            "tender_source_id": t.get("source_id"),
            "score": round(jac, 3),
            "shared_roots": sorted(roots & {(c or "")[:2]
                                           for c in (t.get("cpv_codes") or [])}),
            "source": "ted_fuzzy",
            "created_at": datetime.utcnow(),
        }
        res = await db["graph_review_queue"].update_one(
            {"_id": doc["_id"]}, {"$setOnInsert": doc}, upsert=True)
        if res.upserted_id:
            queued += 1
    return {"checked": len(ted), "tenders": len(tenders), "queued": queued}


async def list_ted_review(db: Any, *, status: str = "pending",
                          limit: int = 100) -> list[dict[str, Any]]:
    rows = await db["graph_review_queue"].find(
        {"kind": "ted_tender_link", "status": status}).sort(
        "created_at", -1).limit(max(1, min(200, limit))).to_list(200)
    for r in rows:
        r["id"] = str(r.pop("_id"))
    return rows


async def decide_ted_review(db: Any, review_id: str, *, accept: bool,
                            decided_by: Any = None) -> bool:
    candidate = await db["graph_review_queue"].find_one(
        {"_id": review_id, "kind": "ted_tender_link", "status": "pending"}
    ) if accept else None
    now = datetime.utcnow()
    res = await db["graph_review_queue"].update_one(
        {"_id": review_id, "kind": "ted_tender_link", "status": "pending"},
        {"$set": {"status": "approved" if accept else "rejected",
                  "decided_by": decided_by, "decided_at": now}},
    )
    if res.modified_count and accept and candidate:
        pub = str(candidate.get("ted_publication_number") or "")
        tender_id = str(candidate.get("tender_id") or "")
        if pub and tender_id:
            await db[LINKS].update_one(
                {"_id": f"{pub}:{tender_id}"},
                {"$set": {
                    "ted_publication_number": pub,
                    "tender_id": tender_id,
                    "review_id": review_id,
                    "source": "ted_fuzzy_reviewed",
                    "score": candidate.get("score"),
                    "shared_roots": candidate.get("shared_roots") or [],
                    "decided_by": decided_by,
                    "decided_at": now,
                }},
                upsert=True,
            )
    return res.modified_count > 0


async def build_ted_chain(db: Any, publication_number: str) -> dict[str, Any]:
    pub = str(publication_number or "").strip()
    if not pub:
        raise LookupError("publication number required")
    notice = await db["ted_notices"].find_one(
        {"publication_number": pub},
        {"publication_number": 1, "title": 1, "country": 1, "cpv_codes": 1,
         "amount_eur": 1, "publication_date": 1, "html_url": 1, "xml_url": 1,
         "buyer_id": 1, "buyer_name": 1, "buyer_city": 1,
         "buyer_country": 1, "buyer_company_id": 1},
    )
    if not notice:
        raise LookupError("TED notice not found")
    if not notice.get("buyer_name"):
        parsed = parse_ted_xml(await _fetch_xml(
            str(notice.get("xml_url")
                or f"https://ted.europa.eu/en/notice/{pub}/xml")))
        if parsed:
            await db["ted_notices"].update_one(
                {"publication_number": pub},
                {"$set": {k: parsed.get(k) for k in (
                    "buyer_id", "buyer_name", "buyer_city", "buyer_country",
                    "buyer_company_id") if parsed.get(k) is not None}
                 | {"title": notice.get("title") or parsed.get("title"),
                    "cpv_codes": notice.get("cpv_codes") or parsed.get("cpv_codes"),
                    "amount_eur": notice.get("amount_eur") or parsed.get("amount_eur"),
                    "ted_parsed_at": datetime.utcnow()}})
            notice.update({k: v for k, v in parsed.items() if v is not None})

    tid = _key("ted_notice", pub)
    nodes: dict[str, dict[str, Any]] = {
        tid: {"id": tid, "type": "ted_notice", "label": notice.get("title") or pub,
              "publication_number": pub,
              "amount_eur": notice.get("amount_eur"),
              "country": notice.get("country"),
              "publication_date": _iso(notice.get("publication_date")),
              "url": notice.get("html_url")}
    }
    edges: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = [{
        "type": "ted_notice", "label": notice.get("title") or pub,
        "relation": "", "status": "present",
        "meta": {"publication_number": pub,
                 "amount_eur": notice.get("amount_eur"),
                 "publication_date": _iso(notice.get("publication_date"))},
        "url": notice.get("html_url"),
    }]
    buyer = str(notice.get("buyer_name") or "").strip()
    if buyer:
        aid = _key("authority", buyer)
        nodes[aid] = {"id": aid, "type": "authority", "label": buyer,
                      "country": notice.get("buyer_country"),
                      "city": notice.get("buyer_city"),
                      "company_id": notice.get("buyer_company_id")}
        edges.append({"from": tid, "to": aid, "relation": "PUBLISHED_BY",
                      "source": "ted_xml", "confidence": 1.0,
                      "evidence": buyer})
        steps.append({"type": "authority", "label": buyer,
                      "relation": "PUBLISHED_BY", "status": "present",
                      "meta": {"country": notice.get("buyer_country"),
                               "city": notice.get("buyer_city")}, "url": None})
    else:
        steps.append({"type": "authority", "label": "Buyer",
                      "relation": "PUBLISHED_BY", "status": "missing",
                      "meta": {"reason": "buyer not present in TED XML"},
                      "url": None})
    for cpv in (notice.get("cpv_codes") or [])[:12]:
        cid = _key("cpv", cpv)
        nodes[cid] = {"id": cid, "type": "cpv", "label": str(cpv)}
        edges.append({"from": tid, "to": cid, "relation": "HAS_CPV",
                      "source": "ted_notices", "confidence": 1.0,
                      "evidence": ""})
    if notice.get("cpv_codes"):
        steps.append({"type": "cpv", "label": ", ".join(notice["cpv_codes"][:8]),
                      "relation": "HAS_CPV", "status": "present",
                      "meta": {"codes": notice["cpv_codes"]}, "url": None})

    tender = None
    try:
        tender = await db["tenders"].find_one(
            {"$or": [{"source": "ted", "source_id": pub},
                     {"extra_metadata.ted_publication_number": pub},
                     {"ted_publication_number": pub}]},
            {"_id": 1, "title": 1},
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[TEDGraph] tender link {}: {}", pub, exc)
    reviewed = None
    if not tender:
        try:
            reviewed = await db[LINKS].find_one(
                {"ted_publication_number": pub},
                {"tender_id": 1, "review_id": 1, "score": 1})
        except Exception as exc:  # noqa: BLE001
            logger.debug("[TEDGraph] reviewed link {}: {}", pub, exc)
        if reviewed and ObjectId.is_valid(str(reviewed.get("tender_id") or "")):
            tender = await db["tenders"].find_one(
                {"_id": ObjectId(str(reviewed["tender_id"]))},
                {"_id": 1, "title": 1},
            )
    if tender:
        lid = _key("tender", tender.get("_id"))
        nodes[lid] = {"id": lid, "type": "tender",
                      "label": tender.get("title") or "Tender"}
        source = "human_reviewed" if reviewed else "exact_ted_id"
        edges.append({"from": tid, "to": lid, "relation": "SAME_AS",
                      "source": source, "confidence": 1.0,
                      "evidence": (f"review:{reviewed.get('review_id')}"
                                   if reviewed else "")})
        steps.append({"type": "tender", "label": tender.get("title") or "Tender",
                      "relation": "SAME_AS", "status": "present",
                      "meta": ({"reviewed": True,
                                "review_id": reviewed.get("review_id"),
                                "score": reviewed.get("score")}
                               if reviewed else {}), "url": None})
    else:
        steps.append({"type": "tender", "label": "Tender",
                      "relation": "SAME_AS", "status": "missing",
                      "meta": {"reason": "no exact TED/tender ID link"},
                      "url": None})

    return {
        "available": True,
        "publication_number": pub,
        "notice": {"title": notice.get("title"), "country": notice.get("country"),
                   "cpv_codes": notice.get("cpv_codes") or [],
                   "amount_eur": notice.get("amount_eur"),
                   "publication_date": _iso(notice.get("publication_date")),
                   "buyer_name": buyer or None},
        "nodes": list(nodes.values()),
        "edges": edges,
        "steps": steps,
        "missing": [s for s in steps if s.get("status") == "missing"],
        "summary": {"nodes": len(nodes), "edges": len(edges),
                    "steps": len(steps),
                    "has_buyer": bool(buyer),
                    "has_tender_link": bool(tender),
                    "cpvs": len(notice.get("cpv_codes") or [])},
        "note": ("TED notice chain: buyer/CPV από το δημόσιο TED XML. "
                 "Δεν δημιουργεί supplier/contract σχέση χωρίς exact στοιχεία."),
    }
