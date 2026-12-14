import asyncio
from backend.core.crawler.kimdis_sync import sync_active_notices

print(asyncio.run(sync_active_notices()))
