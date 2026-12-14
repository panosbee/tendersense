"""Research Oracle — cross-domain knowledge (XDART-Φ CrossSystemLearner port).

ΑΠΟΤΕΛΕΣΜΑ: «τι λέει η ΕΠΙΣΤΗΜΗ για αυτό;» — on-demand αναζήτηση σε
ακαδημαϊκές πηγές (arXiv + OpenAlex — FREE, χωρίς keys!).

Αρχές:
  • On-demand (ΟΧΙ background curiosity loop v1 — μηδέν κρυφό κόστος!)
  • Evidence-only: papers με DOI/URL + abstracts — καμία εφεύρεση!
  • Ο άνθρωπος/LLM κρίνει τη συνάφεια — το εργαλείο μόνο συλλέγει.
  • Fail-safe: [] σε κάθε αποτυχία.

Μεταφορά από XDART-Φ (xdart/knowledge/cross_system_learning.py).
"""
from __future__ import annotations

import hashlib
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

logger = logging.getLogger(__name__)

MAX_PAPERS_PER_SOURCE = 10
ARXIV_API_URL = "https://export.arxiv.org/api/query"
OPENALEX_API_URL = "https://api.openalex.org"


class Paper:
    """A research paper from any source (XDART-compatible)."""

    def __init__(
        self,
        title: str,
        authors: list[str],
        abstract: str,
        source: str,
        url: str,
        published: str = "",
        citation_count: int = 0,
    ):
        self.title = title
        self.authors = authors
        self.abstract = abstract
        self.source = source
        self.url = url
        self.published = published
        self.citation_count = citation_count
        self.id = hashlib.md5(
            f"{source}:{title}".lower().encode()).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "authors": self.authors[:6],
            "abstract": self.abstract[:1200],
            "source": self.source,
            "url": self.url,
            "published": self.published,
            "citation_count": self.citation_count,
        }


def _reconstruct_openalex_abstract(inverted_index: dict | None) -> str:
    """Reconstruct abstract from OpenAlex inverted index {word: [positions]}."""
    if not inverted_index:
        return ""
    try:
        word_positions = []
        for word, positions in inverted_index.items():
            for pos in positions:
                word_positions.append((pos, word))
        word_positions.sort(key=lambda x: x[0])
        return " ".join(w for _, w in word_positions)
    except Exception:  # noqa: BLE001
        return ""


async def search_arxiv(
    query: str,
    max_results: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[Paper]:
    """Search arXiv for papers matching a query (Atom XML — free, no key)."""
    own_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=30)
        own_client = True
    try:
        params = {
            "search_query": f"all:{query}",
            "start": 0,
            "max_results": min(max_results, MAX_PAPERS_PER_SOURCE),
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
        resp = await client.get(
            ARXIV_API_URL, params=params, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning("[arXiv] Search failed (%d): %s",
                           resp.status_code, query[:60])
            return []
        root = ET.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        papers: list[Paper] = []
        for entry in root.findall("atom:entry", ns):
            title_el = entry.find("atom:title", ns)
            summary_el = entry.find("atom:summary", ns)
            published_el = entry.find("atom:published", ns)
            title = ((title_el.text or "").strip().replace("\n", " ")
                     if title_el is not None else "")
            abstract = ((summary_el.text or "").strip().replace("\n", " ")
                        if summary_el is not None else "")
            published = ((published_el.text or "")[:10]
                         if published_el is not None else "")
            if not title:
                continue
            authors = [
                a.text.strip() for a in entry.findall(
                    "atom:author/atom:name", ns) if a.text
            ]
            url = ""
            for link_el in entry.findall("atom:link", ns):
                if link_el.get("type") == "text/html":
                    url = link_el.get("href", "")
                    break
            if not url:
                id_el = entry.find("atom:id", ns)
                url = (id_el.text or "") if id_el is not None else ""
            papers.append(Paper(
                title=title, authors=authors, abstract=abstract,
                source="arxiv", url=url, published=published))
        return papers
    except Exception as exc:  # noqa: BLE001
        logger.warning("[arXiv] Search error: %s", exc)
        return []
    finally:
        if own_client:
            await client.aclose()


async def search_openalex(
    query: str,
    max_results: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[Paper]:
    """Search OpenAlex (248M+ works, free, no key, polite pool with mailto)."""
    from backend.config import get_settings

    own_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=30)
        own_client = True
    try:
        mailto = getattr(get_settings(), "cross_domain_mailto",
                         "info@tendersense.gr")
        cutoff_date = (datetime.now(timezone.utc)
                       - timedelta(days=365 * 5)).strftime("%Y-%m-%d")
        params = {
            "search": query,
            "per_page": min(max_results, MAX_PAPERS_PER_SOURCE),
            "select": ("id,title,authorships,abstract_inverted_index,"
                       "publication_year,cited_by_count,primary_location,doi"),
            "mailto": mailto,
            "filter": f"from_publication_date:{cutoff_date}",
            "sort": "relevance_score:desc",
        }
        resp = await client.get(f"{OPENALEX_API_URL}/works", params=params)
        if resp.status_code == 429:
            logger.warning("[OpenAlex] Rate limited (429)")
            return []
        if resp.status_code != 200:
            logger.debug("[OpenAlex] Search failed (%d)", resp.status_code)
            return []
        data = resp.json()
        papers: list[Paper] = []
        for item in data.get("results", []):
            title = item.get("title", "")
            if not title:
                continue
            abstract = _reconstruct_openalex_abstract(
                item.get("abstract_inverted_index"))
            authors = [
                (a.get("author") or {}).get("display_name", "")
                for a in (item.get("authorships") or [])
            ]
            authors = [a for a in authors if a]
            doi = item.get("doi") or ""
            primary_loc = item.get("primary_location") or {}
            landing_url = primary_loc.get("landing_page_url", "") or ""
            url = doi or landing_url
            year = str(item.get("publication_year", "") or "")
            citations = item.get("cited_by_count", 0) or 0
            papers.append(Paper(
                title=title, authors=authors, abstract=abstract,
                source="openalex", url=url, published=year,
                citation_count=citations))
        return papers
    except Exception as exc:  # noqa: BLE001
        logger.warning("[OpenAlex] Search error: %s", exc)
        return []
    finally:
        if own_client:
            await client.aclose()


async def search_zenodo(
    query: str,
    max_results: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[Paper]:
    """Zenodo search — 4M+ records (papers/datasets/reports — free, no key)."""
    import re as _re

    own_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=60)
        own_client = True
    try:
        params = {"q": query, "size": min(max_results, 10),
                  "sort": "bestmatch"}
        resp = await client.get("https://zenodo.org/api/records",
                                params=params)
        if resp.status_code != 200:
            logger.debug("[Zenodo] Search failed (%d)", resp.status_code)
            return []
        data = resp.json()
        papers: list[Paper] = []
        for h in ((data.get("hits") or {}).get("hits") or []):
            md = h.get("metadata") or {}
            title = str(md.get("title") or "").strip()
            if not title:
                continue
            desc = str(md.get("description") or "")
            desc = _re.sub(r"<[^>]+>", " ", desc)
            desc = _re.sub(r"\s+", " ", desc).strip()
            creators = md.get("creators") or []
            authors = [str(c.get("name") or "") for c in creators[:6]
                       if isinstance(c, dict)]
            doi = str(md.get("doi") or h.get("doi") or "")
            url = (f"https://doi.org/{doi}" if doi
                   else str(h.get("links", {}).get("self_html") or ""))
            papers.append(Paper(
                title=title, authors=[a for a in authors if a],
                abstract=desc[:2000], source="zenodo", url=url,
                published=str(md.get("publication_date") or "")[:10]))
        return papers
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Zenodo] Search error: %s", exc)
        return []
    finally:
        if own_client:
            await client.aclose()


async def search_springer(
    query: str,
    max_results: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[Paper]:
    """Springer Nature Open Access API (10M+ papers — με key!)."""
    from backend.config import get_settings

    key = getattr(get_settings(), "springer_api_key", "")
    if not key:
        return []
    own_client = False
    if client is None:
        client = httpx.AsyncClient(timeout=35)
        own_client = True
    try:
        params = {"q": query, "api_key": key,
                  "p": min(max_results, 10)}
        resp = await client.get(
            "https://api.springernature.com/openaccess/json", params=params)
        if resp.status_code != 200:
            logger.debug("[Springer] Search failed (%d)", resp.status_code)
            return []
        data = resp.json()
        papers: list[Paper] = []
        for r in data.get("records", []):
            title = str(r.get("title") or "").strip()
            if not title:
                continue
            abstract = r.get("abstract") or {}
            if isinstance(abstract, dict):
                abstract = " ".join(
                    str(v) for v in abstract.values() if v)
            elif isinstance(abstract, list):
                abstract = " ".join(str(x) for x in abstract)
            else:
                abstract = str(abstract)
            creators = [str(c.get("creator") or "")
                        for c in (r.get("creators") or [])[:6]
                        if isinstance(c, dict)]
            doi = str(r.get("doi") or "")
            urls = r.get("url") or []
            landing = ""
            if urls and isinstance(urls, list):
                landing = str((urls[0] or {}).get("value") or "")
            url = f"https://doi.org/{doi}" if doi else landing
            papers.append(Paper(
                title=title, authors=[c for c in creators if c],
                abstract=abstract[:2000], source="springer", url=url,
                published=str(r.get("publicationDate") or "")[:10]))
        return papers
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Springer] Search error: %s", exc)
        return []
    finally:
        if own_client:
            await client.aclose()


async def research_topic(query: str, limit: int = 8) -> dict[str, Any]:
    """Ενιαία αναζήτηση: arXiv + OpenAlex (concurrent!) → dedup → sort.

    Επιστρέφει papers με abstracts + πηγές — για «τι λέει η έρευνα;».
    Fail-safe: ό,τι βρέθηκε (partial OK!).
    """
    import asyncio

    q = (query or "").strip()[:200]
    if not q:
        return {"error": "κενό ερώτημα", "papers": []}

    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        results = await asyncio.gather(
            search_arxiv(q, max_results=limit, client=client),
            search_openalex(q, max_results=limit, client=client),
            search_springer(q, max_results=limit, client=client),
            search_zenodo(q, max_results=limit, client=client),
            return_exceptions=True,
        )
    papers: list[Paper] = []
    for res in results:
        if isinstance(res, list):
            papers.extend(res)

    # Dedup by normalized title (ίδιο paper σε πολλές πηγές!)
    seen: set[str] = set()
    unique: list[Paper] = []
    for p in papers:
        key = p.title.strip().lower()[:120]
        if key and key not in seen:
            seen.add(key)
            unique.append(p)

    # ROUND-ROBIN ανά πηγή: όλες οι πηγές εκπροσωπούνται (τα springer/zenodo
    # δεν δίνουν citations — χωρίς αυτό κόβονται από το sort!)
    from collections import defaultdict

    buckets: dict[str, list[Paper]] = defaultdict(list)
    for p in unique:
        buckets[p.source].append(p)
    for b in buckets.values():
        b.sort(key=lambda p: -p.citation_count)  # εντός πηγής: citations!
    ordered: list[Paper] = []
    order = ("openalex", "springer", "arxiv", "zenodo")
    while any(buckets.values()):
        for src in order:
            b = buckets.get(src)
            if b:
                ordered.append(b.pop(0))
        # τυχόν άγνωστες πηγές στο τέλος
        for src in [s for s in buckets if s not in order]:
            b = buckets.get(src)
            if b:
                ordered.append(b.pop(0))

    return {
        "query": q,
        "total": len(unique),
        "papers": [p.to_dict() for p in ordered[:limit * 3]],
        "sources": ["arxiv", "openalex", "springer", "zenodo"],
    }
