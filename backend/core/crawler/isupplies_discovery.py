"""Auto-discovery για iSupplies subdomains.

Η πλατφόρμα iSupplies είναι multi-tenant: ``<subdomain>.isupplies.gr``.
Κάθε φορέας (νοσοκομείο, δήμος, ΔΕΚΟ) μπορεί να έχει το δικό του υπο-
domain. Αυτό το module παίρνει μια λίστα από υποψήφια subdomains και
επιβεβαιώνει ποια είναι ζωντανά iSupplies portals.

Στρατηγική:
1. GET https://<sub>.isupplies.gr/competitions/micro/active
2. Αν επιστρέφει 200 + έχει CSRF token + έχει σχετικά iSupplies markers
   στον HTML → είναι έγκυρο.
3. Εξάγουμε από τον τίτλο της σελίδας το official_name του φορέα.
4. Upsert ως ContractingAuthority με ``isupplies.enabled=True``.

Παρέχει επίσης built-in seed list με γνωστά Ελληνικά νοσοκομεία και δήμους
για bootstrap χωρίς εξωτερική εξάρτηση.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
from loguru import logger
from selectolax.parser import HTMLParser

from backend.config import get_settings
from backend.core.parser.isupplies_html import extract_csrf_token
from backend.db.repositories import authority_repo
from backend.models.authority import ContractingAuthority, SourceConfig

# ── Seeds ──────────────────────────────────────────────────────────────────
# Curated από γνωστούς οργανισμούς που χρησιμοποιούν iSupplies.
# Επεκτείνεται συνεχώς όταν ο discovery βρει νέα.  Σιωπηλά αγνοούμε όσα
# αποτυγχάνουν.
DEFAULT_SEED_SUBDOMAINS: list[str] = [
    # Νοσοκομεία / ΥΠΕ — ΕΠΙΒΕΒΑΙΩΜΕΝΑ ζωντανά (Brave search + probe 28/8/2026)
    "pagni", "daem", "korinthos", "dromokaiteio", "alexandra", "3ype",
    "venizeleio", "arta", "minoan", "eka", "dypede", "elena", "4ype",
    "florina", "siteia", "agn", "asklepieio", "kavala", "nikaia",
    "kerkyra", "livadeia", "pgna", "mesologgi", "ierapetra", "neapoli",
    "sotiria", "tzaneio", "gennimatas",
    # Υποψήφια προς probe (νοσοκομεία/ΥΠΕ)
    "1ype", "2ype", "5ype", "6ype", "7ype",
    "thriasio", "evagelismos", "ippokrateio", "panagiotismakri",
    "achillopouleio", "gnamfissas", "chania", "elpis", "korgialeneio",
    "agiosandreas", "papanikolaou", "metaxa", "aglaiakyriakou",
    "kalamata", "katerini", "larisa", "volos", "xanthi", "rodos",
    "drama", "serres", "kozani", "kastoria", "edessa", "veria",
    "kilkis", "komotini", "trikala", "ioannina", "agrinio", "chios",
    "mytilini", "syros", "sparti", "tripoli", "pyrgos", "karditsa",
    "lamia", "artas",
    # Δήμοι / ΔΕΚΟ / Πανεπιστήμια (δοκιμή)
    "athens", "thessaloniki", "patra", "iraklio", "evdap", "eyath",
    "deddie", "elta", "ose", "uoa", "auth", "uoi", "uop", "duth",
]

_TIMEOUT = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
_LIST_PATH = "/competitions/micro/active"
_MARKER_PATTERNS = [
    re.compile(r"isupplies", re.IGNORECASE),
    re.compile(r"competitions/micro", re.IGNORECASE),
    re.compile(r"dataplus", re.IGNORECASE),
]


def _looks_like_isupplies(html: str) -> bool:
    """Heuristic: σελίδα είναι ζωντανό iSupplies portal."""
    if not html or len(html) < 500:
        return False
    # Πρέπει να έχει ΟΛΑ: csrf + τουλάχιστον 2 markers
    if not extract_csrf_token(html):
        return False
    hits = sum(1 for p in _MARKER_PATTERNS if p.search(html))
    return hits >= 2


def _extract_official_name(html: str, subdomain: str) -> str:
    """Από <title> ή <h1>/header παίρνουμε το όνομα του φορέα."""
    try:
        tree = HTMLParser(html)
    except Exception:
        return subdomain.upper()
    # 1) <title>
    title_node = tree.css_first("title")
    if title_node:
        title = (title_node.text() or "").strip()
        # Αφαίρεση trailing " | iSupplies" κλπ
        title = re.sub(r"\s*[\|\-–·]\s*iSupplies.*$", "", title, flags=re.I).strip()
        if title and len(title) >= 4:
            return title
    # 2) Πρώτο <h1>
    h1 = tree.css_first("h1")
    if h1:
        t = (h1.text() or "").strip()
        if t and len(t) >= 4:
            return t
    # 3) brand element
    brand = tree.css_first(".navbar-brand, .brand")
    if brand:
        t = (brand.text() or "").strip()
        if t and len(t) >= 4:
            return t
    return subdomain.upper()


async def _probe_subdomain(
    subdomain: str, *, client: httpx.AsyncClient, settings: Any
) -> dict[str, Any] | None:
    """Επιστρέφει info dict αν είναι έγκυρο iSupplies portal, αλλιώς None."""
    base_url = f"https://{subdomain}.isupplies.gr"
    url = base_url + _LIST_PATH
    try:
        resp = await client.get(url)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout):
        return None
    except Exception as e:
        logger.debug("probe {} unexpected error: {}", subdomain, e)
        return None

    if resp.status_code != 200:
        return None

    if not _looks_like_isupplies(resp.text):
        return None

    return {
        "subdomain": subdomain,
        "base_url": base_url,
        "official_name": _extract_official_name(resp.text, subdomain),
    }


def _classify_authority_type(subdomain: str, name: str) -> str:
    """Naive classifier."""
    s = (subdomain + " " + name).lower()
    if any(k in s for k in ("νοσοκ", "geniko", "ypegen", "ypege", "hospital", "ιατρ")):
        return "HOSPITAL"
    if any(k in s for k in ("δήμος", "δημος", "municipal", "demos")):
        return "MUNICIPALITY"
    if any(k in s for k in ("πανεπ", "univ", "auth", "uoa", "duth", "uop", "uoi")):
        return "UNIVERSITY"
    if any(k in s for k in ("υπουργ", "minist", "ministry")):
        return "MINISTRY"
    if any(k in s for k in ("περιφ", "region")):
        return "REGION"
    if any(k in s for k in ("ΔΕΚΟ", "evdap", "eyath", "deddie", "elta", "ose")):
        return "PUBLIC_ENTERPRISE"
    return "OTHER"


async def discover_isupplies(
    candidates: list[str] | None = None,
    *,
    concurrency: int = 8,
    persist: bool = True,
) -> dict[str, Any]:
    """Probe candidate subdomains, persist as authorities the live ones.

    Args:
        candidates: explicit list of subdomain strings to probe.  Αν είναι
            ``None``, χρησιμοποιεί το ``DEFAULT_SEED_SUBDOMAINS``.
        concurrency: παράλληλοι probes (8 default — εξυπηρετητής μικρός).
        persist: αν True, upsert ως ContractingAuthority.

    Returns:
        dict με stats: ``checked``, ``found``, ``new``, ``updated``,
        ``found_subdomains``.
    """
    settings = get_settings()
    cands = candidates if candidates is not None else list(DEFAULT_SEED_SUBDOMAINS)
    if not cands:
        return {"checked": 0, "found": 0, "new": 0, "updated": 0, "found_subdomains": []}

    logger.info("iSupplies discovery: probing {} candidate subdomain(s)", len(cands))

    sem = asyncio.Semaphore(concurrency)
    headers = {
        "User-Agent": settings.crawler_user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "el-GR,el;q=0.9,en;q=0.8",
    }
    found: list[dict[str, Any]] = []

    async with httpx.AsyncClient(
        timeout=_TIMEOUT,
        headers=headers,
        follow_redirects=True,
    ) as client:

        async def _bounded(sub: str) -> None:
            async with sem:
                info = await _probe_subdomain(sub, client=client, settings=settings)
                if info:
                    found.append(info)

        await asyncio.gather(*[_bounded(s) for s in cands])

    new_count = 0
    updated_count = 0

    if persist and found:
        existing_docs = await authority_repo.list_authorities(
            active_only=False, has_isupplies=False, limit=2000
        )
        existing_by_sub = {
            (d.get("isupplies") or {}).get("subdomain"): d for d in existing_docs
        }

        for info in found:
            sub = info["subdomain"]
            if sub in existing_by_sub:
                # Ήδη γνωστό — ενεργοποίησε αν είναι ανενεργό
                doc = existing_by_sub[sub]
                isup = doc.get("isupplies") or {}
                if not isup.get("enabled"):
                    auth = ContractingAuthority(
                        official_name=doc["official_name"],
                        short_name=doc.get("short_name"),
                        aliases=doc.get("aliases", []),
                        type=doc.get("type", "OTHER"),
                        region=doc.get("region"),
                        prefecture=doc.get("prefecture"),
                        city=doc.get("city"),
                        isupplies=SourceConfig(
                            enabled=True,
                            subdomain=sub,
                            base_url=info["base_url"],
                        ),
                        active=True,
                    )
                    await authority_repo.upsert_authority(auth)
                    updated_count += 1
                continue

            # Νέος φορέας
            auth = ContractingAuthority(
                official_name=info["official_name"],
                type=_classify_authority_type(sub, info["official_name"]),  # type: ignore[arg-type]
                isupplies=SourceConfig(
                    enabled=True,
                    subdomain=sub,
                    base_url=info["base_url"],
                ),
                active=True,
            )
            await authority_repo.upsert_authority(auth)
            new_count += 1

    logger.info(
        "iSupplies discovery: checked={} found={} new={} updated={}",
        len(cands), len(found), new_count, updated_count,
    )
    return {
        "checked": len(cands),
        "found": len(found),
        "new": new_count,
        "updated": updated_count,
        "found_subdomains": [f["subdomain"] for f in found],
    }
