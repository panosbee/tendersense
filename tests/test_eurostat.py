"""Eurostat JSON adapter — deterministic decoding and storage."""
from __future__ import annotations

import asyncio

from backend.core.macro import eurostat


def _payload() -> dict:
    return {
        "label": "Test dataset",
        "id": ["freq", "geo", "time"],
        "size": [1, 1, 2],
        "value": {"0": 101.2, "1": 102.5},
        "status": {"1": "p"},
        "dimension": {
            "freq": {"category": {"index": {"M": 0}}},
            "geo": {"category": {"index": {"EL": 0}}},
            "time": {"category": {"index": {"2026-07": 0, "2026-08": 1}}},
        },
    }


def test_decode_payload_builds_series_and_observations() -> None:
    series, observations = eurostat.decode_payload(
        _payload(), dataset="sts_inpr_m", source_url="https://example")
    assert len(series) == 1
    assert len(observations) == 2
    assert series[0]["geo"] == "EL"
    assert series[0]["last_period"] == "2026-08"
    assert series[0]["last_value"] == 102.5
    assert observations[0]["period"] == "2026-07"
    assert observations[1]["status"] == "p"


def test_sync_dataset_upserts_series_and_observations() -> None:
    class Collection:
        def __init__(self) -> None:
            self.rows = []

        async def update_one(self, query, update, **kwargs):
            self.rows.append((query, update))

    class DB(dict):
        def __init__(self) -> None:
            super().__init__()
            self[eurostat.SERIES] = Collection()
            self[eurostat.OBSERVATIONS] = Collection()

    class Response:
        request = type("Request", (), {"url": "https://example"})
        def raise_for_status(self) -> None:
            return None
        def json(self) -> dict:
            return _payload()

    class Client:
        async def get(self, *args, **kwargs):
            return Response()

    db = DB()
    stats = asyncio.run(eurostat.sync_dataset(
        db, "sts_inpr_m", client=Client()))
    assert stats["series"] == 1
    assert stats["observations"] == 2
    assert len(db[eurostat.SERIES].rows) == 1
    assert len(db[eurostat.OBSERVATIONS].rows) == 2
