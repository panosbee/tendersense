"""Tests: engagement telemetry — fail-safe καταγραφή (implicit labels)."""
from __future__ import annotations

import asyncio

from backend.core import engagement


def test_record_is_failsafe_when_db_down(monkeypatch) -> None:
    class BoomCol:
        async def insert_one(self, doc):  # noqa: ANN001
            raise RuntimeError("db down")

    monkeypatch.setattr(engagement, "get_db",
                        lambda: {"engagement_events": BoomCol()})
    # ΔΕΝ σκάει — το telemetry ποτέ δεν ρίχνει ροές.
    asyncio.run(engagement.record("u1", "view", source="match", source_id="m1"))


def test_record_writes_document(monkeypatch) -> None:
    written: dict = {}

    class Col:
        async def insert_one(self, doc):  # noqa: ANN001
            written.update(doc)

    monkeypatch.setattr(engagement, "get_db",
                        lambda: {"engagement_events": Col()})
    asyncio.run(engagement.record("u1", "view", source="match",
                                  source_id="m1", meta={"a": 1}))
    assert written["user_id"] == "u1"
    assert written["kind"] == "view"
    assert written["source"] == "match"
    assert written["source_id"] == "m1"
    assert written["meta"] == {"a": 1}
    assert "created_at" in written
