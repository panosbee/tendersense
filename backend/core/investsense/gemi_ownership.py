"""Bounded GEMI assembly-document ownership extraction.

The company-detail API exposes board roles but rarely numeric percentages.
This module reads a small number of assembly PDFs, asks the LLM for explicit
direct shareholders, and writes review candidates only. Approved candidates are
materialized separately with human provenance.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

from backend.core.investsense.ownership import enqueue_candidate
from backend.core.market_graph.companies import normalize_vat
from backend.core.market_graph.gemi_owners import _parse_pct, person_key

COLLECTION = "gemi_ownership_documents"
PROMPT_VERSION = "gemi-ownership-v1"
MAX_TEXT = 80_000
MAX_OWNERS = 20
CHECK_DAYS = 90

_TERMS = (
    "μετοχ", "μετόχ", "εταίρ", "εταιρ", "μερίδ", "μεριδ",
    "ποσοστ", "μεταβίβαση", "μεταβιβαση", "shareholder",
    "beneficial owner", "καταστατ", "καταστατικό",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fold(value: Any) -> str:
    s = unicodedata.normalize("NFD", str(value or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.lower().split())


def _doc_blob(doc: dict[str, Any]) -> str:
    return " ".join(str(doc.get(k) or "") for k in (
        "summary", "decisionSubject", "assembly", "documentType",
        "title", "description"))


def ownership_document_candidates(
    documents: dict[str, Any] | list[Any], *, limit: int = 3,
) -> list[dict[str, Any]]:
    decisions = documents.get("decision") if isinstance(documents, dict) else documents
    rows: list[dict[str, Any]] = []
    for d in decisions or []:
        if not isinstance(d, dict):
            continue
        url = d.get("assemblyDecisionUrl")
        if not url:
            continue
        blob = _fold(_doc_blob(d))
        score = sum(1 for term in _TERMS if _fold(term) in blob)
        if score == 0:
            continue
        rows.append({
            "url": str(url),
            "summary": str(d.get("summary") or d.get("decisionSubject") or "")[:240],
            "date": str(d.get("dateAnnounced") or d.get("date") or ""),
            "score": score,
        })
    rows.sort(key=lambda r: (r["date"], r["score"]), reverse=True)
    return rows[:max(1, min(10, limit))]


def _clean_owners(payload: Any, company_name: str) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        rows = payload.get("owners") or payload.get("shareholders") or []
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        name = " ".join(str(row.get("name") or "").split())
        if len(name) < 3 or _fold(name) == _fold(company_name):
            continue
        pct = _parse_pct(row.get("pct", row.get("percentage")))
        if pct is None:
            continue
        kind = "company" if str(row.get("kind") or "").lower() == "company" else "person"
        evidence = " ".join(str(row.get("evidence") or "").split())[:500]
        if len(evidence) < 8:
            continue
        key = person_key(name)
        if kind == "company":
            vat = normalize_vat(row.get("vat") or "")
            key = vat if len(vat) == 9 and vat.isdigit() else (
                "company:" + re.sub(r"[^a-z0-9]+", "-", _fold(name)).strip("-"))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({
            "name": name[:160],
            "key": key,
            "kind": kind,
            "pct": pct,
            "role": str(row.get("role") or "")[:90] or None,
            "evidence": evidence,
        })
        if len(out) >= MAX_OWNERS:
            break
    return out


async def extract_owners_from_pdf(
    pdf: bytes, *, company_name: str, source_url: str,
) -> list[dict[str, Any]]:
    from backend.core.ingestion.pdf_extractor import extract_pdf_text

    result = extract_pdf_text(pdf, max_pages=80)
    pages = [
        (getattr(p, "page_number", 0), str(getattr(p, "text", "") or ""))
        for p in getattr(result, "pages", []) or []
    ]
    selected = [
        text for _, text in pages
        if any(_fold(term) in _fold(text) for term in _TERMS)
    ]
    if not selected:
        selected = [text for _, text in pages[:8]]
    text = "\n\n".join(selected)[:MAX_TEXT]
    if len(text.strip()) < 200:
        return []

    from backend.core.investsense.intel_watch import _llm_json, _strip_json_obj

    system = (
        "You extract only explicit direct shareholders from a Greek GEMI "
        "assembly document. Return JSON: {\"owners\":[{\"name\":str,"
        "\"kind\":\"person|company\",\"pct\":number|null,\"vat\":str|null,"
        "\"role\":str|null,\"evidence\":str}]}. Use a percentage only when "
        "the document states a numeric percentage for that owner. Never infer "
        "a percentage, never combine owners, never label a board member as an "
        "owner. Copy a short verbatim Greek sentence into evidence. If no "
        "explicit owner percentage exists, return an empty list."
    )
    user = f"Company: {company_name}\nSource: {source_url}\n\nDOCUMENT:\n{text}"
    resp = await _llm_json(
        system=system, user=user, max_tokens=2200, temperature=0.0)
    raw = str(resp.choices[0].message.content or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(_strip_json_obj(raw))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[GEMI docs] invalid JSON for {}: {}", source_url, exc)
        return []
    return _clean_owners(data, company_name)


def _owner_node(owner: dict[str, Any]) -> dict[str, Any]:
    key = str(owner["key"])
    for prefix in ("person:", "company:"):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    return {
        "id": f"{owner['kind']}:{key}",
        "type": owner["kind"],
        "label": owner["name"],
        **({"vat": key} if owner["kind"] == "company" and key.isdigit() else {}),
    }


async def _audit(db: Any, key: str, *, vat: str, url: str,
                 summary: str, owners: list[dict[str, Any]],
                 error: str = "") -> None:
    status = "extracted" if owners else ("failed" if error else "empty")
    await db[COLLECTION].update_one(
        {"_id": key},
        {"$set": {
            "vat": vat, "source_url": url, "summary": summary,
            "status": status, "owners": owners, "owner_count": len(owners),
            "error": error[:300], "prompt_version": PROMPT_VERSION,
            "extracted_at": _now(),
        }},
        upsert=True,
    )


async def enrich_company_documents(
    db: Any, *, vat: str, name: str = "", ar_gemi: str = "",
    document_limit: int = 2,
) -> dict[str, Any]:
    vat = normalize_vat(vat)
    if not vat:
        return {"ok": False, "reason": "valid vat required", "queued": 0}
    from backend.core.investsense import gemi

    if not ar_gemi:
        company = await gemi.get_company_by_afm(vat)
        if not company:
            return {"ok": False, "reason": "gemi company not found", "queued": 0}
        ar_gemi = str(company.get("arGemi") or "")
        name = name or str(company.get("coNameEl") or "")
    if not ar_gemi:
        return {"ok": False, "reason": "ar_gemi required", "queued": 0}

    docs = await gemi.get_documents(ar_gemi)
    if docs is None:
        return {"ok": False, "reason": "gemi documents unavailable",
                "queued": 0, "ar_gemi": ar_gemi}

    candidates = ownership_document_candidates(
        docs, limit=max(1, min(5, document_limit)))
    stats: dict[str, Any] = {
        "ok": True, "vat": vat, "ar_gemi": ar_gemi,
        "documents": len(candidates), "extracted": 0,
        "owners": 0, "queued": 0, "errors": 0,
    }
    company_node = {"id": f"company:{vat}", "type": "company",
                    "label": name[:240] or vat, "vat": vat}
    for cand in candidates:
        url = cand["url"]
        key = hashlib.sha256(
            f"{PROMPT_VERSION}:{vat}:{url}".encode("utf-8")).hexdigest()
        cached = await db[COLLECTION].find_one({"_id": key}, {"status": 1})
        if cached and cached.get("status") in {"extracted", "empty"}:
            continue
        pdf = await gemi.download_document(url)
        if not pdf:
            stats["errors"] += 1
            await _audit(db, key, vat=vat, url=url,
                         summary=cand["summary"], owners=[], error="download failed")
            continue
        try:
            owners = await extract_owners_from_pdf(
                pdf, company_name=name or vat, source_url=url)
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            await _audit(db, key, vat=vat, url=url,
                         summary=cand["summary"], owners=[],
                         error=f"extract failed: {exc}")
            continue
        stats["extracted"] += 1
        stats["owners"] += len(owners)
        await _audit(db, key, vat=vat, url=url,
                     summary=cand["summary"], owners=owners)
        for owner in owners:
            src = _owner_node(owner)
            queued = await enqueue_candidate(db, {
                "src": src,
                "dst": company_node,
                "relation": "SHAREHOLDER_OF",
                "pct": owner["pct"],
                "role": owner.get("role"),
                "source": "gemi_documents",
                "source_id": key,
                "source_url": url,
                "confidence": 0.55,
                "method": "llm_document",
                "evidence": owner["evidence"],
                "document_summary": cand["summary"],
            })
            if queued:
                stats["queued"] += 1

    await db.market_companies.update_one(
        {"vat": vat},
        {"$set": {
            "gemi.documents_checked_at": _now(),
            "gemi.documents_ar_gemi": ar_gemi,
            "gemi.documents_candidates": len(candidates),
        }},
    )
    logger.info("[GEMI docs] {}", stats)
    return stats


async def enrich_documents_batch(limit: int = 2) -> dict[str, Any]:
    from backend.db.mongo import get_db
    from backend.core.market_graph.gemi_owners import _priority_vats

    db = get_db()
    cutoff = _now() - timedelta(days=CHECK_DAYS)
    base = {
        "gemi.ar_gemi": {"$exists": True, "$nin": [None, ""]},
        "$or": [
            {"gemi.documents_checked_at": {"$exists": False}},
            {"gemi.documents_checked_at": {"$lt": cutoff}},
        ],
    }
    priority = await _priority_vats(db)
    rows: list[dict[str, Any]] = []
    if priority:
        rows = await db.market_companies.find(
            {**base, "vat": {"$in": priority}},
            {"vat": 1, "name": 1, "gemi.ar_gemi": 1},
        ).sort("pagerank", -1).limit(limit).to_list(limit)
    if len(rows) < limit:
        q = {**base}
        if priority:
            q["vat"] = {"$nin": priority}
        rows += await db.market_companies.find(
            q, {"vat": 1, "name": 1, "gemi.ar_gemi": 1},
        ).sort("pagerank", -1).limit(limit - len(rows)).to_list(
            limit - len(rows))

    stats = {"targets": len(rows), "documents": 0, "owners": 0,
             "queued": 0, "errors": 0, "unavailable": 0}
    for row in rows:
        out = await enrich_company_documents(
            db, vat=str(row.get("vat") or ""),
            name=str(row.get("name") or ""),
            ar_gemi=str((row.get("gemi") or {}).get("ar_gemi") or ""),
            document_limit=2)
        if not out.get("ok"):
            stats["unavailable"] += 1
            continue
        for key in ("documents", "owners", "queued", "errors"):
            stats[key] += int(out.get(key) or 0)
    logger.info("[GEMI docs batch] {}", stats)
    return stats


__all__ = [
    "COLLECTION",
    "extract_owners_from_pdf",
    "enrich_company_documents",
    "enrich_documents_batch",
    "ownership_document_candidates",
]
