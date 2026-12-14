"""Runner για το Local AI inference service (systemd: tendersense-ai).

Χρήση: /opt/ts-ai/venv/bin/python scripts/run_local_ai.py
Bind 127.0.0.1 μόνο — ποτέ εξωτερικά. 1 process (lazy per-model load).
"""
from __future__ import annotations

import os

import uvicorn

from backend.core.local_ai.server import app


def main() -> None:
    port = int(os.environ.get("LOCAL_AI_PORT", "8310"))
    workers = max(1, int(os.environ.get("LOCAL_AI_WORKERS", "1")))
    if workers > 1:
        uvicorn.run(
            "backend.core.local_ai.server:app",
            host="127.0.0.1", port=port, log_level="info", workers=workers,
        )
        return
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info", workers=1)


if __name__ == "__main__":
    main()
