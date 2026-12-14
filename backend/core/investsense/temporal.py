"""Temporal — «τι ήξερε το σύστημα τότε;» (Palantir DNA #2 — bitemporal!).

Bitemporal reality:
  • valid time   — πότε ένα γεγονός ΙΣΧΥΕΙ στον κόσμο (π.χ. issue_date!)
  • observed time — πότε ΤΟ ΜΑΘΑΜΕ (π.χ. created_at/first_seen!)

Το `as_of` filtering αποτρέπει data leakage:
  «Τι θα γνώριζε το σύστημα στις 4 Μαΐου 2025;» — ΟΧΙ «τι ξέρουμε τώρα»!

ΜΟΝΟ ADDITIVE: νέα helpers — καμία αλλαγή σε υπάρχοντα queries!
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.core.investsense.registry import get_type_spec


def as_of_query(type_name: str, as_of: datetime) -> dict[str, Any] | None:
    """Pure: query φίλτρο «μόνο ό,τι ήταν γνωστό ΠΡΙΝ το as_of» (testable!)."""
    spec = get_type_spec(type_name)
    if spec is None:
        return None
    observed = (spec.get("temporal") or {}).get("observed_field")
    if not observed:
        return {}
    return {observed: {"$lte": as_of}}


def temporal_descriptor(type_name: str) -> dict[str, Any] | None:
    """Pure: τα temporal πεδία ενός object type (για τεκμηρίωση/UI!)."""
    spec = get_type_spec(type_name)
    if spec is None:
        return None
    temp = spec.get("temporal") or {}
    return {
        "type": type_name,
        "valid_field": temp.get("valid_field") or None,
        "observed_field": temp.get("observed_field") or None,
        "meaning": ("valid = πότε ισχύει στον κόσμο · observed = πότε το "
                    "μάθαμε (bitemporal!)"),
    }


async def timeline(db: Any, type_name: str, object_id: str, *,
                   limit: int = 20) -> dict[str, Any] | None:
    """Το ιστορικό ενός object — από revision/updated timestamps + signals!"""
    from backend.core.investsense.registry import (_coerce_id, resolve_object)

    spec = get_type_spec(type_name)
    if spec is None:
        return None
    coll = db[spec["collection"]]
    doc = await coll.find_one({spec["id"]: _coerce_id(spec, object_id)})
    if doc is None:
        return None
    obs = (spec.get("temporal") or {}).get("observed_field")
    val = (spec.get("temporal") or {}).get("valid_field")
    entries: list[dict[str, Any]] = []
    observed_value: datetime | None = None
    for name, field in (("observed", obs), ("valid", val)):
        v = doc.get(field) if field else None
        if name == "observed" and not isinstance(v, datetime):
            # FALLBACK: published_at → created_at (bitemporal πάντα!)
            for fb in ("published_at", "created_at"):
                w = doc.get(fb)
                if isinstance(w, datetime):
                    v = w
                    field = fb
                    break
        if isinstance(v, datetime):
            entries.append({"kind": name, "at": v.isoformat(),
                            "field": field})
    revision = doc.get("revision")
    if revision:
        entries.append({"kind": "revision", "at": str(revision),
                        "field": "revision"})
    return {
        "object": {"type": type_name, "id": object_id},
        "timeline": entries,
        "temporal": temporal_descriptor(type_name),
        "note": ("v1: valid/observed/revision από το ίδιο doc· πλήρες "
                 "event-sourced timeline σταδιακά!"),
    }
