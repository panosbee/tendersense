"""CORDIS — χρηματοδοτημένα έργα ΕΕ (ποιος πήρε τι, πού, πότε).

API: `https://cordis.europa.eu/search?q=contenttype='project'&format=json`
Gotchas (live επιβεβαιωμένα): `srt=startDate:decreasing` (lowercase — άλλο
sort → HTTP 500), `num` cap = 10/σελίδα, `hits.hit` = dict όταν 1 αποτέλεσμα.
Γράφει σε **`fs_funded_projects`** (διαφορετικό entity από τα opportunities).
"""
from __future__ import annotations

import html as html_module
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

SOURCE = "cordis"
TARGET = "fs_funded_projects"
_SEARCH_URL = "https://cordis.europa.eu/search"
_PAGE_SIZE = 10

_COUNTRY_NAMES = {
    "austria", "belgium", "bulgaria", "croatia", "cyprus", "czechia",
    "czech republic", "denmark", "estonia", "finland", "france", "germany",
    "greece", "hungary", "ireland", "italy", "latvia", "lithuania",
    "luxembourg", "malta", "netherlands", "poland", "portugal", "romania",
    "slovakia", "slovenia", "spain", "sweden", "norway", "iceland",
    "switzerland", "israel", "turkey", "serbia", "ukraine", "united kingdom",
    "moldova", "georgia", "armenia", "bosnia and herzegovina", "montenegro",
    "north macedonia", "albania", "kosovo", "tunisia", "morocco", "egypt",
}

_SKIP_LINES = {
    "Coordinator", "Participant", "Participants", "Net EU contribution",
    "Address", "Its role", "Role", "Organisation", "Organization",
    "Contact the organisation (opens in new window)",
    "Website (opens in new window)",
    "Participation in EU R&I programmes (opens in new window)",
    "HORIZON collaboration network (opens in new window)",
    "EU contribution", "Total cost",
}
_BLOCK_RX = re.compile(r'data-se="org_(coordinator|participant)"')
_ORG_BLOCK_RX = re.compile(r'class="c-organisation c-part-info[^"]*"')
_TITLE_RX = re.compile(r'c-part-info__title">\s*(.*?)\s*</div>', re.S)
_PIC_RX = re.compile(r"Organisation%20PIC/(\d{6,10})")
_EC_RX = re.compile(r"€\s*([\d][\d\s.,]*)")
_MONEY_LINE_RX = re.compile(r"^[€$]\s*[\d]")
_SKIP_LOWER = {s.lower() for s in _SKIP_LINES} | {
    "coordinator", "participant", "participants", "role"}


def _clean_lines(html: str) -> list[str]:
    text = html_module.unescape(re.sub(r"<[^>]+>", "\n", html))
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    return [line for line in lines if line]


def _extract_country(lines: list[str], name_pos: int | None) -> str | None:
    scan = lines[(name_pos + 1) if name_pos is not None else 0:]
    for line in scan[:6]:
        low = line.lower()
        if low in _COUNTRY_NAMES:
            return low
    for line in reversed(scan):
        low = line.lower()
        if 2 <= len(low) <= 40:
            for cname in _COUNTRY_NAMES:
                if cname in low:
                    return cname
    return None


def _extract_ec(html: str) -> float | None:
    text = html_module.unescape(re.sub(r"<[^>]+>", " ", html))
    ec_match = _EC_RX.search(text)
    if not ec_match:
        return None
    raw = ec_match.group(1).replace(" ", "").replace(".", "")
    raw = raw.replace(",", ".")
    try:
        return float(raw.rstrip("."))
    except ValueError:
        return None


def parse_participants_html(html: str) -> list[dict[str, Any]]:
    """Εξαγωγή συμμετεχόντων από τη σελίδα έργου CORDIS (SSR markup).

    Deterministic. Υποστηρίζει δύο layouts:
    - Νέα σελίδα: N blocks `class="c-organisation c-part-info"` — ο
      coordinator σημαίνεται με `data-se="org_coordinator"` στο parent div
      (λίγο ΠΡΙΝ το block), οι υπόλοιποι είναι participants.
    - Παλιά σελίδα: `data-se="org_(coordinator|participant)"` blocks.
    """
    starts = [m.start() for m in _ORG_BLOCK_RX.finditer(html)]
    if starts:
        return _parse_new_layout(html, starts)
    return _parse_legacy_layout(html)


def _parse_new_layout(html: str, starts: list[int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) \
            else min(len(html), start + 12000)
        block = html[start:end]
        lookbehind = html[max(0, start - 150):start]
        role = ("coordinator"
                if 'data-se="org_coordinator"' in lookbehind else "participant")

        name = None
        title_m = _TITLE_RX.search(block)
        if title_m:
            inner = title_m.group(1)
            # Όταν το title div περιέχει nested tag (π.χ. <span>Greece</span>),
            # το κείμενο πριν το tag είναι το όνομα· αλλιώς όλο το κείμενο
            # (χωρίς trim — «UNIVERSITE DU LUXEMBOURG» λήγει γνήσια σε χώρα).
            head = inner.split("<", 1)[0] if "<" in inner else inner
            name = re.sub(r"\s+", " ", html_module.unescape(head)).strip()
        lines = _clean_lines(block)
        if not name:
            for line in lines:
                low = line.lower()
                if (4 <= len(line) <= 120 and low not in _SKIP_LOWER
                        and not low.startswith(("net eu", "the sum",
                                                "the total", "its role",
                                                "address", "website",
                                                "contact the"))
                        and not _MONEY_LINE_RX.match(line)):
                    name = line
                    break
        if not name:
            continue

        name_pos = next((k for k, line in enumerate(lines) if line == name),
                        None)
        pic_match = _PIC_RX.search(block)
        out.append({
            "name": name[:200],
            "role": role,
            "country": (_extract_country(lines, name_pos) or "").upper() or None,
            "pic": pic_match.group(1) if pic_match else None,
            "ec_contribution_eur": _extract_ec(block),
        })
    return out


def _parse_legacy_layout(html: str) -> list[dict[str, Any]]:
    matches = list(_BLOCK_RX.finditer(html))
    out: list[dict[str, Any]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) \
            else min(len(html), m.start() + 9000)
        block = html[m.end():end]
        lines = _clean_lines(block)

        role = "coordinator" if m.group(1) == "coordinator" else "participant"
        name = None
        for line in lines:
            low = line.lower()
            if (4 <= len(line) <= 120 and low not in _SKIP_LOWER
                    and not low.startswith(("net eu", "the sum", "the total",
                                            "its role", "address", "website",
                                            "contact the"))
                    and not _MONEY_LINE_RX.match(line)):
                name = line
                break
        if not name:
            continue

        name_pos = next((k for k, line in enumerate(lines) if line == name),
                        None)
        pic_match = _PIC_RX.search(block)
        out.append({
            "name": name[:200],
            "role": role,
            "country": (_extract_country(lines, name_pos) or "").upper() or None,
            "pic": pic_match.group(1) if pic_match else None,
            "ec_contribution_eur": _extract_ec(block),
        })
    return out


async def fetch_participants(project_id: str) -> list[dict[str, Any]]:
    """Κατέβασε τη σελίδα του έργου και εξήγαγε τους συμμετέχοντες."""
    url = f"https://cordis.europa.eu/project/id/{project_id}"
    async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    return parse_participants_html(resp.text)


def as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def parse_date(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _money(value: Any) -> float | None:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        return None
    return amount if amount > 0 else None


def _keywords(value: Any) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    return [part.strip().rstrip(".") for part in text.split(",")
            if part.strip()][:20]


async def fetch(*, page_size: int = _PAGE_SIZE, max_pages: int = 10) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:
        for page in range(1, max_pages + 1):
            url = (
                f"{_SEARCH_URL}?q=contenttype%3D'project'&p={page}"
                f"&num={page_size}&srt=startDate:decreasing&format=json"
            )
            resp = await client.get(url)
            resp.raise_for_status()
            payload = resp.json()
            hits = as_list((payload.get("hits") or {}).get("hit"))
            if not hits:
                break
            out.extend(hits)
    return out


async def search_projects(
    keywords: list[str], *, pages: int = 2, page_size: int = _PAGE_SIZE,
) -> list[dict[str, Any]]:
    """Live αναζήτηση CORDIS με τα keywords (free-text, relevance).

    Χρησιμοποιείται από τον Partner finder όταν το τοπικό corpus δεν
    επαρκεί: τα 400 «newest» έργα δεν περιέχουν κατ' ανάγκη κανένα έργο
    «cyber security» — η πηγή όμως έχει εκατοντάδες.
    """
    seen: dict[str, dict[str, Any]] = {}
    async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:
        for kw in keywords[:4]:
            clean = kw.replace("'", " ").strip()
            if not clean:
                continue
            q = f"contenttype='project' AND ('{clean}')"
            for page in range(1, pages + 1):
                url = (
                    f"{_SEARCH_URL}?q={quote(q)}&p={page}"
                    f"&num={page_size}&srt=Relevance:decreasing&format=json"
                )
                resp = await client.get(url)
                resp.raise_for_status()
                payload = resp.json()
                hits = as_list((payload.get("hits") or {}).get("hit"))
                if not hits:
                    break
                for hit in hits:
                    normalized = normalize(hit)
                    if normalized:
                        seen.setdefault(normalized["source_id"], normalized)
    return list(seen.values())


def normalize(raw: dict[str, Any]) -> dict[str, Any] | None:
    project = raw.get("project") if isinstance(raw.get("project"), dict) else raw
    if not isinstance(project, dict):
        return None
    pid = project.get("id") or project.get("rcn")
    title = project.get("title") or project.get("teaser")
    if not pid or not title:
        return None

    identifiers = project.get("identifiers") or {}
    duration = project.get("duration")
    try:
        duration_months = int(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration_months = None

    return {
        "source": SOURCE,
        "source_id": str(pid),
        "source_url": f"https://cordis.europa.eu/project/id/{pid}",
        "title": str(title)[:400],
        "acronym": (str(project.get("acronym"))[:40]
                    if project.get("acronym") else None),
        "summary": (str(project.get("objective")
                        or project.get("teaser") or "")[:2000] or None),
        "status": project.get("status"),
        "start_date": parse_date(project.get("startDate")),
        "end_date": parse_date(project.get("endDate")),
        "duration_months": duration_months,
        "ec_contribution_eur": _money(project.get("ecMaxContribution")),
        "total_cost_eur": _money(project.get("totalCost")),
        "keywords": _keywords(project.get("keywords")),
        "grant_doi": (identifiers.get("grantDoi")
                      if isinstance(identifiers, dict) else None),
        "raw": {
            "rcn": project.get("rcn"),
            "contenttype": project.get("contenttype"),
            "language": project.get("language"),
            "ecSignatureDate": project.get("ecSignatureDate"),
        },
    }
