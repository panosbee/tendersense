"""MongoDB async client (Motor)."""
from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from backend.config import get_settings

_client: AsyncIOMotorClient | None = None


def get_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = AsyncIOMotorClient(
            settings.mongo_uri,
            tz_aware=True,
            uuidRepresentation="standard",
            serverSelectionTimeoutMS=5000,
            # Connection pool όριο: ~8 processes (workers+scheduler+heavy) × 30
            # = 240 max — κάτω από το server όριο (409). Χωρίς αυτό, κάθε
            # process μπορεί να ανοίξει έως 100 (default) → κορεσμός.
            maxPoolSize=30,
            minPoolSize=2,
            waitQueueTimeoutMS=10_000,
        )
    return _client


def get_db() -> AsyncIOMotorDatabase:
    settings = get_settings()
    return get_client()[settings.mongo_db_name]


async def close_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


async def ping() -> None:
    """Raises if Mongo unreachable."""
    await get_client().admin.command("ping")
