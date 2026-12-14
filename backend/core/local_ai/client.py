"""Client για το Local AI service (127.0.0.1:8310) — rerank/embed/ner.

Γενικός helper για μελλοντικές χρήσεις (FundSense, InvestSense, enrichment):
- **Fail-soft**: επιστρέφει ``None`` + warning όταν το service δεν τρέχει —
  οι callers αποφασίζουν το fallback (ποτέ σιωπηλό σπάσιμο).
- Thread-safe (ένας httpx.Client με keep-alive ανά process).
- Δεν κάνει LLM reasoning — μόνο τοπικά μοντέλα.
"""
from __future__ import annotations

import threading
from typing import Any

from loguru import logger

_client: Any = None
_client_lock = threading.Lock()


def _get_client() -> Any:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                import httpx

                from backend.config import get_settings

                s = get_settings()
                _client = httpx.Client(base_url=s.local_ai_url.rstrip("/"),
                                       timeout=s.local_ai_timeout_sec)
    return _client


def service_health() -> dict[str, Any] | None:
    """Status του service (None αν δεν τρέχει)."""
    try:
        resp = _get_client().get("/health", timeout=5.0)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:  # noqa: BLE001
        logger.debug("local AI service health failed: {}", exc)
        return None


def service_embed(texts: list[str], *, batch_size: int = 16) -> list[list[float]] | None:
    """Embeddings από το service — None σε αποτυχία (fail-soft)."""
    if not texts:
        return []
    try:
        resp = _get_client().post("/embed", json={"texts": texts,
                                                  "batch_size": batch_size})
        resp.raise_for_status()
        return resp.json()["vectors"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("local AI service embed failed: {}", exc)
        return None


def service_ner(text: str, labels: list[str], *, threshold: float = 0.5
                ) -> list[dict[str, Any]] | None:
    """Entities από GLiNER — None σε αποτυχία (fail-soft)."""
    if not (text or "").strip() or not labels:
        return []
    try:
        resp = _get_client().post("/ner", json={"text": text,
                                                "labels": labels,
                                                "threshold": threshold})
        resp.raise_for_status()
        return resp.json()["entities"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("local AI service ner failed: {}", exc)
        return None
