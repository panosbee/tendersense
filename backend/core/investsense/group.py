"""Group Entities — δομή ομίλου (parent/subsidiaries/participations/merged).

Δεν είναι λογιστική ενοποίηση: δημόσια δεδομένα ΚΗΜΔΗΣ/γράφου όπου
υπάρχουν (ελληνικές οντότητες) και ρητό label «χωρίς ελληνικά δημόσια
δεδομένα» για ξένες/merged/χωρίς ΑΦΜ. Κάθε query φιλτράρει org_id.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from loguru import logger

COLLECTION = "group_entities"
ENTITY_TYPES = ("parent", "subsidiary", "participation", "merged")
CONSOLIDATION_TYPES = ("full", "equity", "none", "merged")
VERIFICATION_STATUSES = ("declared", "unverified", "verified", "rejected")
MAX_ENTITIES = 80


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(value: Any) -> str:
    raw = str(value or "").lower()
    ascii_slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    if ascii_slug:
        return ascii_slug[:80]
    return re.sub(r"[^0-9a-z\u0370-\u03ff\u1f00-\u1fff]+", "-",
                  raw).strip("-")[:80]


def _is_greek_vat(vat: Any) -> bool:
    digits = re.sub(r"\D", "", str(vat or ""))
    return len(digits) == 9 and digits.isdigit()


def _coverage(entity: dict[str, Any]) -> str:
    etype = str(entity.get("entity_type") or "")
    if etype == "merged":
        return "merged"
    if str(entity.get("country") or "GR").upper() != "GR":
        return "foreign"
    if etype == "participation":
        return "participation"
    return "greek_public"


def _clean_entity(data: dict[str, Any], org_id: ObjectId) -> dict[str, Any]:
    name = str(data.get("name") or "").strip()[:200]
    if len(name) < 2:
        raise ValueError("name required")
    key = _slug(data.get("key") or name)
    if not key:
        raise ValueError("invalid key")
    etype = str(data.get("entity_type") or "subsidiary")
    if etype not in ENTITY_TYPES:
        raise ValueError(f"invalid entity_type: {etype}")
    consolidation = str(data.get("consolidation") or
                        ("equity" if etype == "participation"
                         else ("merged" if etype == "merged" else "full")))
    if consolidation not in CONSOLIDATION_TYPES:
        raise ValueError(f"invalid consolidation: {consolidation}")
    verification = str(data.get("verification_status") or "declared")
    if verification not in VERIFICATION_STATUSES:
        raise ValueError(f"invalid verification_status: {verification}")
    country = str(data.get("country") or "GR").strip().upper()[:2] or "GR"
    vat_raw = str(data.get("vat") or "").strip()[:30]
    vat = re.sub(r"\D", "", vat_raw)[:9] if _is_greek_vat(vat_raw) else (
        vat_raw or None)

    def _pct(field: str) -> float | None:
        v = data.get(field)
        if v is None or v == "":
            return None
        try:
            return round(max(0.0, min(100.0, float(v))), 2)
        except (TypeError, ValueError):
            return None

    return {
        "org_id": org_id,
        "key": key,
        "name": name,
        "country": country,
        "vat": vat,
        "registration": (str(data.get("registration") or "").strip()[:40]
                         or None),
        "entity_type": etype,
        "consolidation": consolidation,
        "ownership_pct": _pct("ownership_pct"),
        "ownership_direct_pct": _pct("ownership_direct_pct"),
        "ownership_indirect_pct": _pct("ownership_indirect_pct"),
        "parent_key": (_slug(data.get("parent_key"))
                       if data.get("parent_key") else None),
        "via_key": (_slug(data.get("via_key"))
                    if data.get("via_key") else None),
        "role": (str(data.get("role") or "").strip()[:250] or None),
        "active": bool(data.get("active", etype != "merged")),
        "source": (str(data.get("source") or "").strip()[:300] or None),
        "verification_status": verification,
        "evidence_url": (str(data.get("evidence_url") or "").strip()[:500]
                         or None),
        "evidence_note": (str(data.get("evidence_note") or "").strip()[:1000]
                          or None),
        "notes": (str(data.get("notes") or "").strip()[:1000] or None),
        "updated_at": _now(),
    }


def _public(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items()
           if k not in ("_id", "org_id", "created_at", "updated_at")}
    out["verification_status"] = out.get("verification_status") or "declared"
    out["coverage"] = _coverage(out)
    return out


async def ensure_indexes(db: Any) -> None:
    coll = db[COLLECTION]
    await coll.create_index([("org_id", 1), ("key", 1)], unique=True)
    await coll.create_index([("org_id", 1), ("entity_type", 1)])
    await coll.create_index([("org_id", 1), ("parent_key", 1)])


async def upsert_entity(db: Any, org_id: ObjectId,
                        data: dict[str, Any]) -> dict[str, Any]:
    doc = _clean_entity(data, org_id)
    await db[COLLECTION].update_one(
        {"org_id": org_id, "key": doc["key"]},
        {"$set": doc, "$setOnInsert": {"created_at": _now()}},
        upsert=True,
    )
    fresh = await db[COLLECTION].find_one(
        {"org_id": org_id, "key": doc["key"]})
    return _public(fresh or doc)


async def ensure_parent(db: Any, org_id: ObjectId, *, name: str,
                        vat: str | None = None,
                        source: str = "organization bootstrap") -> dict[str, Any]:
    """Create the parent once; never overwrite an existing group parent."""
    existing = await db[COLLECTION].find_one(
        {"org_id": org_id, "entity_type": "parent"})
    if existing:
        return _public(existing)
    return await upsert_entity(db, org_id, {
        "name": name,
        "vat": vat,
        "country": "GR",
        "entity_type": "parent",
        "consolidation": "full",
        "ownership_pct": 100,
        "ownership_direct_pct": 100,
        "role": "Μητρική εταιρεία",
        "source": source,
    })


async def list_entities(db: Any, org_id: ObjectId) -> list[dict[str, Any]]:
    order = {"parent": 0, "subsidiary": 1, "participation": 2, "merged": 3}
    docs = [d async for d in db[COLLECTION].find(
        {"org_id": org_id}).limit(MAX_ENTITIES)]
    docs.sort(key=lambda d: (order.get(d.get("entity_type"), 9),
                             -(d.get("ownership_pct") or 0),
                             str(d.get("name") or "")))
    return [_public(d) for d in docs]


async def delete_entity(db: Any, org_id: ObjectId, key: str) -> bool:
    res = await db[COLLECTION].delete_one(
        {"org_id": org_id, "key": _slug(key)})
    return res.deleted_count > 0


async def sync_portfolio(db: Any, org_id: ObjectId) -> dict[str, Any]:
    """Link Portfolio companies to the group as unverified participations.

    This does not assert control or ownership: `entity_type=participation`,
    `consolidation=none`, no percentage. The human can edit the entity later.
    """
    parent = await db[COLLECTION].find_one(
        {"org_id": org_id, "entity_type": "parent"})
    if parent is None:
        raise ValueError("Δεν υπάρχει μητρική εταιρεία στον όμιλο.")
    parent_vat = _is_greek_vat(parent.get("vat")) and str(parent.get("vat"))
    existing = {
        str(d.get("vat")) for d in await db[COLLECTION].find(
            {"org_id": org_id, "vat": {"$nin": [None, ""]}},
            {"vat": 1}).to_list(MAX_ENTITIES)
    }
    portfolio = await db["invest_portfolio_items"].find(
        {"org_id": org_id}, {"vat": 1, "name": 1}).to_list(100)
    created = 0
    skipped = 0
    for item in portfolio:
        vat = _is_greek_vat(item.get("vat")) and str(item.get("vat"))
        if not vat or vat == parent_vat or vat in existing:
            skipped += 1
            continue
        name = str(item.get("name") or vat).strip()
        await upsert_entity(db, org_id, {
            "name": name,
            "vat": vat,
            "country": "GR",
            "entity_type": "participation",
            "consolidation": "none",
            "parent_key": parent.get("key"),
            "source": "portfolio sync",
            "role": "Portfolio-linked entity",
            "verification_status": "unverified",
            "evidence_note": "Portfolio-linked· ownership/control not verified.",
            "notes": ("Portfolio-linked· ownership/control not verified. "
                      "Επεξεργάσου τύπο/ποσοστό αν επιβεβαιωθεί."),
        })
        existing.add(vat)
        created += 1
    return {"created": created, "skipped": skipped,
            "parent": parent.get("name"), "parent_key": parent.get("key")}


async def classify_entity(
    db: Any, org_id: ObjectId, key: str, *,
    entity_type: str, ownership_pct: float | None = None,
    consolidation: str | None = None,
    evidence_url: str | None = None,
    evidence_note: str | None = None,
    reviewer_id: Any = None,
) -> dict[str, Any] | None:
    """Human classification: change type/ownership and mark verified."""
    if entity_type not in ENTITY_TYPES:
        raise ValueError(f"invalid entity_type: {entity_type}")
    if ownership_pct is not None and not (0 <= float(ownership_pct) <= 100):
        raise ValueError("ownership_pct must be 0..100")
    cons = consolidation or (
        "equity" if entity_type == "participation"
        else ("merged" if entity_type == "merged" else "full"))
    if cons not in CONSOLIDATION_TYPES:
        raise ValueError(f"invalid consolidation: {cons}")
    result = await db[COLLECTION].update_one(
        {"org_id": org_id, "key": _slug(key)},
        {"$set": {
            "entity_type": entity_type,
            "ownership_pct": (round(float(ownership_pct), 2)
                              if ownership_pct is not None else None),
            "consolidation": cons,
            "verification_status": "verified",
            "evidence_url": (evidence_url or "").strip()[:500] or None,
            "evidence_note": (evidence_note or "").strip()[:1000] or None,
            "verified_at": _now(),
            "verified_by": reviewer_id,
            "updated_at": _now(),
        }},
    )
    if not result.matched_count:
        return None
    fresh = await db[COLLECTION].find_one(
        {"org_id": org_id, "key": _slug(key)})
    return _public(fresh) if fresh else None


async def verify_entity(db: Any, org_id: ObjectId, key: str, *,
                        status: str, evidence_url: str | None = None,
                        evidence_note: str | None = None,
                        reviewer_id: Any = None) -> dict[str, Any] | None:
    if status not in ("verified", "rejected", "unverified", "declared"):
        raise ValueError("invalid verification status")
    result = await db[COLLECTION].update_one(
        {"org_id": org_id, "key": _slug(key)},
        {"$set": {
            "verification_status": status,
            "evidence_url": (evidence_url or "").strip()[:500] or None,
            "evidence_note": (evidence_note or "").strip()[:1000] or None,
            "verified_at": _now() if status in ("verified", "rejected") else None,
            "verified_by": reviewer_id if status in ("verified", "rejected") else None,
            "updated_at": _now(),
        }},
    )
    if not result.matched_count:
        return None
    fresh = await db[COLLECTION].find_one(
        {"org_id": org_id, "key": _slug(key)})
    return _public(fresh) if fresh else None


async def _metrics_by_vat(db: Any, vats: list[str]) -> dict[str, dict]:
    if not vats:
        return {}
    out: dict[str, dict] = {}
    try:
        async for d in db["market_companies"].find(
                {"vat": {"$in": vats}},
                {"vat": 1, "name": 1, "n_contracts": 1, "total_eur": 1,
                 "n_orgs": 1, "pagerank": 1, "sanctions": 1}):
            out[str(d.get("vat"))] = d
    except Exception as exc:  # noqa: BLE001
        logger.warning("group metrics failed: {}", exc)
    return out


def _metric(doc: dict | None) -> dict[str, Any] | None:
    if not doc:
        return None
    return {
        "contracts": int(doc.get("n_contracts") or 0),
        "value_eur": round(float(doc.get("total_eur") or 0), 2),
        "buyers": int(doc.get("n_orgs") or 0),
        "pagerank": doc.get("pagerank"),
        "sanctions": bool((doc.get("sanctions") or {}).get("hit")),
        "source": "ΚΗΜΔΗΣ/γράφος",
    }


async def overview(db: Any, org_id: ObjectId) -> dict[str, Any]:
    org = await db["organizations"].find_one({"_id": org_id}) or {}
    entities = await list_entities(db, org_id)
    vats = [str(e["vat"]) for e in entities
            if e.get("vat") and _is_greek_vat(e["vat"])]
    metrics = await _metrics_by_vat(db, sorted(set(vats)))
    out: list[dict[str, Any]] = []
    for e in entities:
        cov = e["coverage"]
        vat = str(e.get("vat") or "")
        m = (_metric(metrics.get(vat))
             if vat and _is_greek_vat(vat)
             and cov in ("greek_public", "participation") else None)
        item = dict(e)
        item["metrics"] = m
        if cov == "foreign":
            item["coverage_note"] = (
                "Χωρίς ελληνικά δημόσια δεδομένα — ξένη οντότητα.")
        elif cov == "merged":
            item["coverage_note"] = (
                "Συγχωνευμένη οντότητα — δεν παράγει δημόσια δεδομένα.")
        elif cov == "participation":
            item["coverage_note"] = (
                "Μειοψηφική συμμετοχή — εκτός ενοποίησης/group totals.")
        elif m is None:
            item["coverage_note"] = (
                "Ελληνική οντότητα χωρίς εγγραφή στον γράφο/ΚΗΜΔΗΣ.")
        else:
            item["coverage_note"] = "Δημόσια δεδομένα ΚΗΜΔΗΣ/γράφου."
        out.append(item)

    groups = {t: [e for e in out if e["entity_type"] == t]
              for t in ENTITY_TYPES}

    consolidated = [e for e in out
                    if e["entity_type"] in ("parent", "subsidiary")
                    and e.get("country") == "GR"]
    with_data = [e for e in consolidated if e.get("metrics")]
    total_contracts = sum(int(e["metrics"]["contracts"]) for e in with_data)
    total_value = round(sum(float(e["metrics"]["value_eur"])
                            for e in with_data), 2)
    unverified_with_data = [
        e for e in out
        if e.get("verification_status") == "unverified" and e.get("metrics")
    ]
    unverified_contracts = sum(
        int(e["metrics"]["contracts"]) for e in unverified_with_data)
    unverified_value = round(sum(
        float(e["metrics"]["value_eur"]) for e in unverified_with_data), 2)
    return {
        "org": {"name": org.get("name"), "slug": org.get("slug")},
        "entities": out,
        "groups": groups,
        "summary": {
            "entities": len(out),
            "domestic": sum(1 for e in out if e["country"] == "GR"),
            "foreign": sum(1 for e in out if e["country"] != "GR"),
            "subsidiaries": len(groups["subsidiary"]),
            "participations": len(groups["participation"]),
            "merged": len(groups["merged"]),
            "domestic_with_data": len(with_data),
            "verified": sum(1 for e in out
                            if e.get("verification_status") == "verified"),
            "unverified": sum(1 for e in out
                              if e.get("verification_status") == "unverified"),
            "declared": sum(1 for e in out
                            if e.get("verification_status") == "declared"),
            "rejected": sum(1 for e in out
                            if e.get("verification_status") == "rejected"),
            "unverified_contracts": unverified_contracts,
            "unverified_value_eur": unverified_value,
            "contracts": total_contracts,
            "value_eur": total_value,
            "basis": ("Άθροισμα δημόσιων συμβάσεων ελληνικών οντοτήτων "
                      "(parent + θυγατρικές) — ΟΧΙ λογιστική ενοποίηση. "
                      "Ξένες/συμμετοχές/merged εκτός totals."),
        },
        "note": ("Group intelligence από δημόσια δεδομένα· όπου δεν "
                 "υπάρχουν, εμφανίζεται ρητό label — καμία εικασία."),
    }
