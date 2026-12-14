"""Ontology Starter — το Registry των canonical Objects (Palantir DNA #1!).

ΔΕΝ ξαναχτίζουμε collections: ΔΗΛΩΝΟΥΜΕ ποιο collection = ποιο Object type,
ποιο field = id/title/property και ποιες σχέσεις (links) υπάρχουν.

  Company (invest_companies) ──AWARDED_TO──> Award (awards)!
  Tender ──BIDS_FOR──> ... κ.λπ.

Οτιδήποτε (Κάλχας, functions, Decisions, UI) μιλάει πια με ΤΥΠΟΥΣ —
«Company:space hellas...» — όχι με collection names.

ΜΟΝΟ ADDITIVE: νέα collection (`ontology_registry`) + νέο API.
"""
from __future__ import annotations

from typing import Any

COLLECTION = "ontology_registry"

# ── ΤΑ 15 CANONICAL OBJECTS (v1!) ──
OBJECT_TYPES: list[dict[str, Any]] = [
    {"type": "Company", "family": "Identity",
     "temporal": {"valid_field": "", "observed_field": "built_at"},
     "collection": "invest_companies", "id": "key", "title": "name",
     "properties": {"afm": "contractor_afm", "roles": "roles",
                    "sources": "sources", "signals": "signals_count"},
     "links": [
         {"type": "AWARDED_TO", "target": "Award",
          "via": {"field": "contractor_afm", "target_field": "contractor_afm"}},
         {"type": "SEEN_IN", "target": "Signal",
          "via": {"field": "key", "target_field": "contractors.key"}},
     ]},
    {"type": "Tender", "family": "Public Market",
     "temporal": {"valid_field": "deadline", "observed_field": "first_seen"},
     "collection": "tenders", "id": "_id", "title": "title",
     "properties": {"budget_eur": "budget_eur", "status": "status",
                    "deadline": "deadline", "cpv": "cpv_codes"},
     "links": [
         {"type": "PUBLISHED_BY", "target": "Authority",
          "via": {"field": "authority_name", "target_field": "official_name"}},
     ]},
    {"type": "Authority", "family": "Identity",
     "temporal": {"valid_field": "", "observed_field": "updated_at"},
     "collection": "contracting_authorities", "id": "_id",
     "title": "official_name", "properties": {"type": "type"},
     "links": [
         {"type": "AWARDS", "target": "Award",
          "via": {"field": "_id", "target_field": "organization_id"}},
     ]},
    {"type": "Award", "family": "Public Market",
     "temporal": {"valid_field": "issue_date", "observed_field": "created_at"},
     "collection": "awards", "id": "_id", "title": "subject",
     "properties": {"amount_eur": "amount_eur", "cpv": "cpv",
                    "issue_date": "issue_date"},
     "links": [
         {"type": "TO_COMPANY", "target": "Company",
          "via": {"field": "contractor_afm", "target_field": "contractor_afm"}},
     ]},
    {"type": "Project", "family": "Public Market",
     "temporal": {"valid_field": "first_seen", "observed_field": "updated_at"},
     "collection": "projects", "id": "key", "title": "canonical_title",
     "properties": {"stage": "current_stage", "outcome": "outcome",
                    "authorities": "authorities"},
     "links": []},
    {"type": "FundingCall", "family": "Public Market",
     "temporal": {"valid_field": "issue_date", "observed_field": "created_at"},
     "collection": "funding_calls", "id": "_id", "title": "call_type",
     "properties": {"amount_eur": "amount_eur", "cpv": "cpv_codes",
                    "organization": "organization"},
     "links": []},
    {"type": "Signal", "family": "Intelligence",
     "temporal": {"valid_field": "observed_at", "observed_field": "first_seen"},
     "collection": "invest_signals", "id": "_id", "title": "title",
     "properties": {"source": "source", "stage": "stage",
                    "signal_type": "signal_type", "budget_eur": "budget_eur"},
     "links": []},
    {"type": "Surety", "family": "Financial",
     "temporal": {"valid_field": "", "observed_field": "created_at"},
     "collection": "invest_surety_opportunities", "id": "_id",
     "title": "contractor", "properties": {"guarantee_eur": "guarantee_eur",
                                            "amount_eur": "amount_eur"},
     "links": []},
    {"type": "FinancialStatement", "family": "Financial",
     "temporal": {"valid_field": "year", "observed_field": "created_at"},
     "collection": "invest_financials", "id": "afm", "title": "afm",
     "properties": {"year": "year", "statements": "statements"},
     "links": []},
    {"type": "Decision", "family": "Decision",
     "temporal": {"valid_field": "created_at", "observed_field": "created_at"},
     "collection": "decisions", "id": "code", "title": "code",
     "properties": {"type": "type", "subject": "subject", "ai": "ai",
                    "human": "human", "outcome": "outcome"},
     "links": [
         {"type": "DECIDED_ON", "target": "Tender",
          "via": {"field": "subject.id", "target_field": "_id"}},
     ]},
]

_TYPE_INDEX = {t["type"]: t for t in OBJECT_TYPES}


def get_type_spec(type_name: str) -> dict[str, Any] | None:
    """Pure: το spec ενός object type (case-sensitive!)."""
    return _TYPE_INDEX.get(type_name)


def registry_catalog() -> list[dict[str, Any]]:
    """Pure: το πλήρες catalog (για API/tools!)."""
    return [{"type": t["type"], "family": t["family"],
             "collection": t["collection"], "title": t["title"],
             "links": len(t.get("links") or [])}
            for t in OBJECT_TYPES]


async def ensure_registry(db: Any) -> int:
    """Idempotent sync του registry στο mongo (για queries!)."""
    from datetime import datetime, timezone

    from pymongo import UpdateOne

    now = datetime.now(timezone.utc)
    ops = [UpdateOne({"type": spec["type"]},
                     {"$set": {**spec, "updated_at": now}}, upsert=True)
           for spec in OBJECT_TYPES]
    res = await db[COLLECTION].bulk_write(ops, ordered=False)
    return len(OBJECT_TYPES)


def _coerce_id(spec: dict[str, Any], value: str) -> Any:
    """ObjectId ή string ανάλογα με το id field."""
    from bson import ObjectId

    if spec.get("id") == "_id" and ObjectId.is_valid(value):
        return ObjectId(value)
    return value


async def resolve_object(db: Any, type_name: str, object_id: str,
                         *, max_properties: int = 12,
                         org_id: Any = None) -> dict[str, Any] | None:
    """Φέρε ένα object από τον σωστό collection («Company:key»!).

    Decision codes are sequential and org-owned; a Decision lookup without an
    org is rejected so a global code cannot expose another tenant's decision.
    """
    spec = get_type_spec(type_name)
    if spec is None:
        return None
    q: dict[str, Any] = {spec["id"]: _coerce_id(spec, object_id)}
    if type_name == "Decision":
        if org_id is None:
            return None
        q["org_id"] = org_id
    coll = db[spec["collection"]]
    doc = await coll.find_one(q)
    if doc is None:
        return None
    props = {}
    for name, field in (spec.get("properties") or {}).items():
        v = doc.get(field)
        if isinstance(v, (str, int, float, bool)) or v is None:
            props[name] = v
        else:
            props[name] = str(v)[:200]
    out = {
        "object": {
            "type": type_name,
            "id": str(doc.get(spec["id"])),
            "title": str(doc.get(spec["title"]) or "")[:200],
            "family": spec["family"],
        },
        "properties": props,
        "links": [lk["type"] + " → " + lk["target"]
                  for lk in (spec.get("links") or [])],
    }
    return out


async def object_links(db: Any, type_name: str, object_id: str,
                       *, link_type: str = "", limit: int = 20)         -> dict[str, Any] | None:
    """Οι σχέσεις ενός object (v1: μία ανά link — direct matches!)."""
    spec = get_type_spec(type_name)
    if spec is None:
        return None
    doc = await db[spec["collection"]].find_one(
        {spec["id"]: _coerce_id(spec, object_id)})
    if doc is None:
        return None
    results: list[dict[str, Any]] = []
    for lk in (spec.get("links") or []):
        if link_type and lk["type"] != link_type:
            continue
        target = get_type_spec(lk["target"])
        if target is None:
            continue
        # v1: direct match μόνο string/ObjectId ίδιο field value
        field = (lk.get("via") or {}).get("field")
        tfield = (lk.get("via") or {}).get("target_field")
        if not field or not tfield:
            continue
        value = doc.get(field)
        if value in (None, ""):
            continue
        # Whitespace-flexible match για strings («ΥΠΟΥΡΓΕΙΟ  ΚΑΙ» vs
        # «ΥΠΟΥΡΓΕΙΟ ΚΑΙ»!) — exact για ObjectIds/ints!
        if isinstance(value, str):
            import re as _re

            v = " ".join(value.split())
            pattern = "^" + _re.escape(v).replace(r"\ ", r"\s+") + "$"
            q = {tfield: {"$regex": pattern, "$options": "i"}}
        else:
            q = {tfield: value}
        n = 0
        items: list[dict[str, Any]] = []
        async for m in db[target["collection"]].find(q).limit(limit):
            items.append({"id": str(m.get(target["id"])),
                          "title": str(m.get(target["title"]) or "")[:150]})
            n += 1
        degraded = False
        if n == 0 and isinstance(value, str):
            # DEGRADED: το value ΔΕΝ χάνεται (π.χ. φορέας εκτός μητρώου!)
            items.append({"id": value[:80],
                          "title": f"{value[:90]} (εκτός μητρώου)"})
            degraded = True
        results.append({"link": lk["type"], "target_type": lk["target"],
                        "count": n, "items": items, "degraded": degraded})
    return {
        "object": {"type": type_name, "id": object_id},
        "relations": results,
        "note": ("v1: direct field matches· σύνθετες διαδρομές "
                 "(π.χ. μέσω CPV) σταδιακά!"),
    }
