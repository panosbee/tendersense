"""ΓΕΜΗ ownership enrichment — ΑΦΜ → ΓΕΜΗ → SHAREHOLDER_OF/SUBSIDIARY_OF.

ΤΙΜΙΟΤΗΤΑ: edges ΜΟΝΟ όταν το ΓΕΜΗ δίνει ΠΡΑΓΜΑΤΙΚΟ percentage —
μέλη διοικητικού συμβουλίου χωρίς ποσοστό ΔΕΝ είναι ιδιοκτήτες (μόνο
stored ως «Διοίκηση» στην εγγραφή). Ντετερμινιστικό, throttled 7/min,
background job (βλ. scheduler) — additive ΜΟΝΟ.
"""
from __future__ import annotations

import time
import unicodedata
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from backend.core.market_graph.companies import normalize_vat
from backend.db.mongo import get_db

RELATION_SHAREHOLDER_OF = "SHAREHOLDER_OF"
RELATION_SUBSIDIARY_OF = "SUBSIDIARY_OF"
PERSON_PREFIX = "person:"
CONTROL_PCT = 50.0


def person_key(name: str) -> str:
    """Κλειδί προσώπου — fold + base name (pure).

    Το ΓΕΜΗ δίνει variants: «STATERIA HOLDINGS LIMITED (ΣΤΑΤΕΡΙΑ ΧΟΛΝΤΙΝΓΚ»
    (και unbalanced!) — κόβουμε στο πρώτο «(» ώστε τα variants να
    συγκλίνουν στο ΙΔΙΟ κλειδί.
    """
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = " ".join(s.replace("ς", "σ").split())
    if "(" in s:
        s = s.split("(", 1)[0].strip()
    return f"{PERSON_PREFIX}{s}" if s else ""


def _parse_pct(raw: Any) -> float | None:
    """percentage ΓΕΜΗ: '-', κενό, '50', 50.0, '25,5' → float ή None (pure)."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v if 0 < v <= 100 else None
    s = str(raw).strip().replace("%", "").replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if 0 < v <= 100 else None


def extract_owners(company: dict[str, Any]) -> list[dict[str, Any]]:
    """persons ΓΕΜΗ → normalized records (pure).

    Κάθε record: {name, key, kind, vat, pct, role, category, legal}
    - legal=True όταν υπάρχει businessName (νομικό πρόσωπο)
    - pct=None → governance (χωρίς edge)
    """
    out: list[dict[str, Any]] = []
    for p in (company.get("persons") or []):
        if not isinstance(p, dict):
            continue
        pname = str(p.get("personName") or "").strip()
        bname = p.get("businessName")
        bname = str(bname).strip() if bname not in (None, "None", "") else ""
        name = pname or bname
        if len(name) < 3:
            continue
        legal = bool(bname)
        vat = normalize_vat(p.get("vatNumber") or p.get("afm") or "")
        vat = vat if vat and vat.isdigit() and len(vat) >= 9 else ""
        kind = "company" if (legal and vat) else "person"
        key = vat if kind == "company" else person_key(name)
        if not key:
            continue
        out.append({
            "name": name[:120],
            "key": key,
            "kind": kind,
            "vat": vat or None,
            "pct": _parse_pct(p.get("percentage")),
            "role": str(p.get("role") or "").strip()[:90] or None,
            "category": str(p.get("category") or "").strip()[:60] or None,
            "legal": legal,
        })
    return out


def build_owner_edges(
    *, vat: str, company_name: str, owners: list[dict[str, Any]],
    now: datetime,
) -> list[dict[str, Any]]:
    """Owners → SHAREHOLDER_OF (+ SUBSIDIARY_OF όταν pct ≥ 50) (pure)."""
    edges: list[dict[str, Any]] = []
    label = str(company_name or "")[:160] or vat
    for o in owners:
        pct = o.get("pct")
        if pct is None:
            continue  # governance ≠ ownership — ΠΟΤΕ edge χωρίς ποσοστό
        share = {
            "src_kind": o["kind"], "src_key": o["key"],
            "src_label": str(o["name"])[:160],
            "dst_kind": "company", "dst_key": vat, "dst_label": label,
            "relation": RELATION_SHAREHOLDER_OF,
            "pct": round(float(pct), 2),
            "role": o.get("role"),
            "source": "gemi_api",
            "method": "deterministic",
            "updated_at": now,
        }
        edges.append(share)
        if pct >= CONTROL_PCT:
            edges.append({
                "src_kind": "company", "src_key": vat, "src_label": label,
                "dst_kind": o["kind"], "dst_key": o["key"],
                "dst_label": str(o["name"])[:160],
                "relation": RELATION_SUBSIDIARY_OF,
                "pct": round(float(pct), 2),
                "role": o.get("role"),
                "source": "gemi_api",
                "method": "deterministic",
                "updated_at": now,
            })
    return edges


async def _priority_vats(db: Any, cap: int = 400) -> list[str]:
    """Companies that matter now: materialized chain + recent awards/tenders.

    This deliberately prioritizes active graph subjects over the global
    pagerank queue, but stays bounded so GEMI is never called in bulk.
    """
    out: list[str] = []
    seen: set[str] = set()

    def add(v: Any) -> None:
        vat = normalize_vat(v)
        if vat and len(vat) == 9 and vat.isdigit() and vat not in seen:
            seen.add(vat)
            out.append(vat)

    try:
        async for e in db["chain_edges"].find(
                {"valid_to": None, "src.type": "company"},
                {"src.id": 1}).limit(cap):
            add(str((e.get("src") or {}).get("id") or "").split(":", 1)[-1])
    except Exception:  # noqa: BLE001
        pass
    try:
        async for a in db["tender_awards"].find(
                {"award_afm": {"$regex": "^[0-9]{9}$"}},
                {"award_afm": 1}).sort("award_date", -1).limit(cap):
            add(a.get("award_afm"))
    except Exception:  # noqa: BLE001
        pass
    try:
        async for t in db["tenders"].find(
                {"awarded_afm": {"$regex": "^[0-9]{9}$"}},
                {"awarded_afm": 1}).sort("updated_at", -1).limit(cap):
            add(t.get("awarded_afm"))
    except Exception:  # noqa: BLE001
        pass
    return out[:cap]


async def _pick_targets(limit: int) -> list[dict[str, Any]]:
    db = get_db()
    base = {
        "$or": [{"gemi": {"$exists": False}}, {"gemi": None}],
        "vat": {"$regex": "^[0-9]{9}$"},
    }
    fields = {"vat": 1, "name": 1, "pagerank": 1, "_id": 0}
    priority = await _priority_vats(db)
    rows: list[dict[str, Any]] = []
    if priority:
        cur = db.market_companies.find(
            {**base, "vat": {"$in": priority}}, fields,
        ).sort([("pagerank", -1), ("decayed_eur", -1)]).limit(limit)
        rows = [d async for d in cur]
    if len(rows) < limit:
        q = {**base}
        if priority:
            q["vat"] = {"$regex": "^[0-9]{9}$", "$nin": priority}
        cur = db.market_companies.find(q, fields).sort(
            [("pagerank", -1), ("decayed_eur", -1)]
        ).limit(limit - len(rows))
        rows.extend([d async for d in cur])
    return rows


async def enrich_batch(limit: int = 30) -> dict[str, Any]:
    """Εμπλουτίζει τα επόμενα N targets (pagerank desc) με ΓΕΜΗ persons."""
    t0 = time.perf_counter()
    db = get_db()
    now = datetime.now(UTC)

    from backend.core.investsense import gemi

    targets = await _pick_targets(limit)
    enriched = not_found = failures = edges_n = 0

    for t in targets:
        vat = str(t.get("vat") or "")
        try:
            company = await gemi.get_company_by_afm(vat)
            if not company:
                not_found += 1
                await db.market_companies.update_one(
                    {"vat": vat},
                    {"$set": {"gemi": {
                        "found": False, "checked_at": now,
                        "source": "gemi_api",
                    }}})
                continue
            normalized = gemi.normalize_company(company)
            owners = extract_owners(company)
            persons_doc = [{
                "name": o["name"], "role": o["role"],
                "pct": o["pct"], "category": o["category"],
            } for o in owners][:25]
            await db.market_companies.update_one(
                {"vat": vat},
                {"$set": {
                    "gemi": {
                        "found": True,
                        "ar_gemi": normalized.get("ar_gemi"),
                        "status": normalized.get("status"),
                        "legal_type": normalized.get("legal_type"),
                        "city": normalized.get("city"),
                        "incorporation_date": normalized.get("incorporation_date"),
                        "persons": persons_doc,
                        "enriched_at": now,
                        "source": "gemi_api",
                    },
                }})
            edges = build_owner_edges(
                vat=vat, company_name=str(t.get("name") or ""),
                owners=owners, now=now)
            if edges:
                from pymongo import UpdateOne

                ops = []
                for e in edges:
                    key = {k: e[k] for k in ("src_key", "dst_key", "relation")}
                    ops.append(UpdateOne(key, {"$set": e}, upsert=True))
                res = await db.market_graph_edges.bulk_write(
                    ops, ordered=False)
                edges_n += (res.upserted_count or 0) + (res.modified_count or 0)
            enriched += 1
        except Exception as exc:  # noqa: BLE001
            failures += 1
            logger.warning("gemi enrich failed for {}: {}", vat, exc)

    stats = {
        "targets": len(targets),
        "enriched": enriched,
        "not_found": not_found,
        "failures": failures,
        "owner_edges": edges_n,
        "duration_sec": round(time.perf_counter() - t0, 1),
    }
    if enriched or not_found or failures:
        logger.info("gemi enrich: {}", stats)
    return stats


__all__ = [
    "CONTROL_PCT",
    "PERSON_PREFIX",
    "RELATION_SHAREHOLDER_OF",
    "RELATION_SUBSIDIARY_OF",
    "build_owner_edges",
    "enrich_batch",
    "extract_owners",
    "person_key",
]
