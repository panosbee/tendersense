"""Τοπικό web fetch — ο αντικαταστάτης του Jina Reader/DeepSearch.

Κανόνες:
- SSRF guard: μόνο δημόσιες IP (block private/loopback/link-local/reserved).
- PDF → local extraction (fitz) · HTML → strip tags.
- Ποτέ redirect σε εσωτερικό δίκτυο χωρίς επανέλεγχο.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from loguru import logger

MAX_CHARS = 12_000


def _host_is_public(url: str) -> bool:
    host = urlsplit(url or "").hostname
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, ValueError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except (ValueError, TypeError):
            return False
        if (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_reserved or addr.is_multicast
                or addr.is_unspecified):
            return False
    return True

def fetch_web_text(url: str, *, max_chars: int = MAX_CHARS, timeout: float = 30.0) -> str:
    """Fetch a public URL as text (PDF -> text, HTML -> stripped text)."""
    if not _host_is_public(url):
        logger.warning("local_fetch: SSRF blocked {}", url)
        return ""
    current = url
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, headers={
            "User-Agent": "Mozilla/5.0 (compatible; TenderSense/1.0)",
        }) as client:
            resp = None
            for _ in range(6):
                if not _host_is_public(current):
                    logger.warning("local_fetch: SSRF blocked redirect {}", current)
                    return ""
                resp = client.get(current)
                if not resp.is_redirect:
                    break
                location = resp.headers.get("location") or ""
                if not location:
                    break
                current = urljoin(current, location)
            if resp is None:
                return ""
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "pdf" in ctype or current.lower().endswith(".pdf"):
                from backend.core.ingestion.pdf_extractor import extract_pdf_text

                result = extract_pdf_text(resp.content)
                return (result.text or "")[:max_chars]
            html = resp.text or ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("local_fetch: failed {}: {}", url, exc)
        return ""
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", html, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;?", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()[:max_chars]

async def fetch_web_text_async(url: str, **kwargs) -> str:
    return await asyncio.to_thread(fetch_web_text, url, **kwargs)


async def brave_search(query: str, count: int = 5) -> list[dict[str, str]]:
    """Brave Search — top αποτελέσματα με title/url/description."""
    from backend.config import get_settings

    s = get_settings()
    if not s.brave_search_api_key:
        return []
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": count},
                headers={
                    "X-Subscription-Token": s.brave_search_api_key,
                    "Accept": "application/json",
                },
            )
            r.raise_for_status()
            results = (r.json().get("web") or {}).get("results") or []
            out = []
            for item in results[:count]:
                desc = (item.get("description") or "").replace("<strong>", "").replace("</strong>", "")
                out.append({
                    "title": item.get("title") or "",
                    "url": item.get("url") or "",
                    "description": desc[:220],
                })
            return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("brave search failed: {}", exc)
        return []
