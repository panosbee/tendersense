"""Tests για τα advanced φίλτρα του match_repo (Φ0.1) — query building."""
from __future__ import annotations

import asyncio

from bson import ObjectId

import backend.db.repositories.match_repo as match_repo


class CapturingColl:
    def __init__(self):
        self.last_query: dict | None = None
        self.sort_spec = None
        self.limit_value = None

    async def count_documents(self, q):
        self.last_query = q
        return 0

    def find(self, q):
        self.last_query = q
        return self

    def sort(self, spec):
        self.sort_spec = spec
        return self

    def skip(self, n):
        return self

    def limit(self, n):
        self.limit_value = n
        return self

    def __aiter__(self):
        self._done = True
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class CapturingDB:
    def __init__(self, coll):
        self.coll = coll

    def __getitem__(self, name):
        return self.coll


def _run(**kwargs):
    coll = CapturingColl()
    orig = match_repo.get_db
    match_repo.get_db = lambda: CapturingDB(coll)  # type: ignore[assignment]
    try:
        asyncio.run(match_repo.list_for_user(ObjectId(), **kwargs))
    finally:
        match_repo.get_db = orig  # type: ignore[assignment]
    return coll


def test_filters_build_query():
    coll = _run(
        region="Κρήτη",
        cpv_prefix="72",
        value_min=1000.0,
        value_max=5000.0,
        deadline_days=30,
        q="νοσοκομ",
        product_kind="service",
        source="isupplies",
        authority="ΔΥΠΕ",
    )
    query = coll.last_query or {}
    assert query.get("tender_region") == "Κρήτη"
    assert query.get("tender_cpv_codes") == {"$regex": "^72"}
    assert query.get("tender_estimated_value_eur") == {"$gte": 1000.0, "$lte": 5000.0}
    assert "$gte" in query.get("tender_deadline", {}) and "$lte" in query["tender_deadline"]
    assert query.get("tender_title", {}).get("$options") == "i"
    assert query.get("product_kind") == "service"
    assert query.get("tender_source") == "isupplies"
    assert query.get("tender_authority_name", {}).get("$options") == "i"


def test_cpv_prefix_strips_non_digits():
    coll = _run(cpv_prefix="72-0000")
    assert coll.last_query["tender_cpv_codes"] == {"$regex": "^720000"}


def test_no_filters_no_extra_keys():
    coll = _run()
    query = coll.last_query or {}
    for key in (
        "tender_region",
        "tender_cpv_codes",
        "tender_estimated_value_eur",
        "tender_deadline",
        "tender_title",
        "product_kind",
    ):
        assert key not in query


def test_sort_specs():
    assert _run(sort="deadline").sort_spec[0][0] == "tender_deadline"
    assert _run(sort="value").sort_spec[0][0] == "tender_estimated_value_eur"
    assert _run(sort="score").sort_spec[0][0] == "score"
