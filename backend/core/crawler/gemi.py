"""ΓΕΜΗ Open Data API client — εταιρικά προφίλ ανά ΑΦΜ.

Δωρεάν (API key), 8 req/min. Χρησιμοποιείται για entity resolution των
αναδόχων ΚΗΜΔΗΣ/Διαύγειας: το ΑΦΜ γίνεται το σταθερό κλειδί που ενώνει
επωνυμίες, νομικές μορφές, έδρες — προϋπόθεση για σωστά market share.

Σημειώσεις από live δοκιμή:
- Header auth: ``api-key: <key>`` (ΟΧΙ x-api-key)
- GET /companies?afm=...&resultsSize=200 (afm με 9 ψηφία)
- Response: searchMetadata{totalCount}, searchResults[]
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from loguru import logger

from backend.config import get_settings


class _RateGate:
    def __init__(self, per_min: int) -> None:
        self.min_interval = 60.0 / max(1, per_min)
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait_for = self.min_interval - (now - self._last)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last = time.monotonic()


_rate_gate = _RateGate(7)


def _headers() -> dict[str, str]:
    settings = get_settings()
    if not settings.gemi_api_key:
        raise RuntimeError("GEMI_API_KEY not configured")
    return {
        "api-key": settings.gemi_api_key,
        "Accept": "application/json",
    }


async def search_companies(*, afm: str | None = None, size: int = 5) -> list[dict[str, Any]]:
    """Αναζήτηση εταιρειών στο ΓΕΜΗ (κατά προτίμηση με ΑΦΜ)."""
    params: dict[str, Any] = {"resultsSize": size}
    if afm:
        params["afm"] = afm
    async with httpx.AsyncClient(
        base_url=get_settings().gemi_base_url, timeout=30.0,
        headers=_headers(), verify=False,
    ) as client:
        for attempt in range(3):
            await _rate_gate.wait()
            try:
                r = await client.get("/companies", params=params)
                if r.status_code == 401:
                    raise RuntimeError("GEMI API key rejected (401)")
                r.raise_for_status()
                data = r.json()
                return data.get("searchResults") or []
            except (httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                if attempt == 2:
                    raise
                logger.warning("gemi search retry {}: {}", attempt + 1, exc)
                await asyncio.sleep(2 + attempt * 3)
    return []


def normalize_company(raw: dict[str, Any]) -> dict[str, Any]:
    """ΓΕΜΗ search row → normalized company profile."""
    return {
        "ar_gemi": raw.get("arGemi"),
        "afm": str(raw.get("afm") or "").strip() or None,
        "name_el": (raw.get("coNameEl") or "").strip(),
        "names_en": raw.get("coNamesEn") or [],
        "legal_type": raw.get("legalType"),
        "status": raw.get("status") if isinstance(raw.get("status"), dict) else None,
        "is_active": bool(raw.get("isActive")) if raw.get("isActive") is not None else None,
        "is_branch": bool(raw.get("isBranch")),
        "city": raw.get("city"),
        "zip_code": raw.get("zipCode"),
        "municipality": raw.get("municipality"),
        "prefecture": raw.get("prefecture"),
        "street": raw.get("street"),
        "street_number": raw.get("streetNumber"),
        "phone": raw.get("phone"),
        "fax": raw.get("fax"),
        "email": raw.get("email"),
        "url": raw.get("url"),
        "objective": (raw.get("objective") or "")[:800],
        "last_status_change": raw.get("lastStatusChange"),
        "auto_registered": bool(raw.get("autoRegistered")),
    }


async def lookup_afm(afm: str) -> dict[str, Any] | None:
    """Εταιρικό προφίλ για ένα ΑΦΜ (πρώτο αποτέλεσμα)."""
    afm = str(afm or "").strip()
    if len(afm) != 9 or not afm.isdigit():
        return None
    rows = await search_companies(afm=afm, size=3)
    if not rows:
        return None
    for row in rows:
        if str(row.get("afm") or "").strip() == afm:
            return normalize_company(row)
    return normalize_company(rows[0])
