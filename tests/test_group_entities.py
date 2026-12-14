"""Group Entities — pure normalization/coverage/metrics tests."""
from __future__ import annotations

import asyncio

from bson import ObjectId

from backend.core.investsense import group

ORG = ObjectId()


class _Collection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    async def find_one(self, query: dict) -> dict | None:
        return next(
            (d for d in self.docs if all(d.get(k) == v for k, v in query.items())),
            None,
        )

    async def update_one(self, query: dict, update: dict, **kwargs) -> None:
        doc = await self.find_one(query)
        if doc is None:
            doc = dict(query)
            doc.update(update.get("$setOnInsert") or {})
            self.docs.append(doc)
        doc.update(update.get("$set") or {})


def test_is_greek_vat() -> None:
    assert group._is_greek_vat("094149709") is True
    assert group._is_greek_vat("094-149-709") is True
    assert group._is_greek_vat("CY10165191Q") is False
    assert group._is_greek_vat("26370902") is False


def test_clean_entity_parent() -> None:
    d = group._clean_entity({
        "name": "Space Hellas Α.Ε.", "country": "gr",
        "vat": "094-149-709", "entity_type": "parent",
        "ownership_pct": 100, "ownership_direct_pct": 100,
        "registration": "ΓΕΜΗ 375501000",
    }, ORG)
    assert d["key"] == "space-hellas"
    assert d["country"] == "GR"
    assert d["vat"] == "094149709"
    assert d["entity_type"] == "parent"
    assert d["consolidation"] == "full"
    assert d["org_id"] == ORG


def test_clean_entity_verification_default() -> None:
    d = group._clean_entity({"name": "Ideal Holdings"}, ORG)
    assert d["verification_status"] == "declared"
    try:
        group._clean_entity({"name": "X", "verification_status": "bad"}, ORG)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid verification_status must fail")


def test_clean_entity_greek_only_name_has_key() -> None:
    d = group._clean_entity({
        "name": "Μπάρμπα Στάθης", "entity_type": "subsidiary",
    }, ORG)
    assert d["key"] == "μπάρμπα-στάθης"


def test_clean_entity_foreign_keeps_vat() -> None:
    d = group._clean_entity({
        "name": "Space Hellas (Cyprus) Ltd", "country": "CY",
        "vat": "CY10165191Q", "entity_type": "subsidiary",
    }, ORG)
    assert d["vat"] == "CY10165191Q"
    assert d["country"] == "CY"


def test_coverage() -> None:
    assert group._coverage({"entity_type": "parent",
                            "country": "GR"}) == "greek_public"
    assert group._coverage({"entity_type": "subsidiary",
                            "country": "RO"}) == "foreign"
    assert group._coverage({"entity_type": "participation",
                            "country": "GR"}) == "participation"
    assert group._coverage({"entity_type": "merged",
                            "country": "GR"}) == "merged"


def test_metric_normalizes() -> None:
    m = group._metric({"n_contracts": "12", "total_eur": 1000.5,
                       "n_orgs": 3, "sanctions": {"hit": True}})
    assert m["contracts"] == 12
    assert m["value_eur"] == 1000.5
    assert m["buyers"] == 3
    assert m["sanctions"] is True


def test_ensure_parent_is_idempotent() -> None:
    coll = _Collection()
    db = {"group_entities": coll}
    first = asyncio.run(group.ensure_parent(
        db, ORG, name="Ideal Holdings", vat="094265075"))
    second = asyncio.run(group.ensure_parent(
        db, ORG, name="Δεν πρέπει να αλλάξει", vat="000000000"))
    assert first["entity_type"] == "parent"
    assert first["ownership_pct"] == 100
    assert second["name"] == "Ideal Holdings"
    assert len(coll.docs) == 1
