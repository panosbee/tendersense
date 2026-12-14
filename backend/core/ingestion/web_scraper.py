"""Mode B — discover product pages on a company website.

Pipeline:
  1. Fetch the seed URL.
  2. Try sitemap.xml (+ robots.txt Sitemap: directives) for fast path.
     Recursively expand <sitemapindex> nodes (WordPress/Yoast pattern).
     Decompress .xml.gz sitemaps transparently.
  3. Otherwise heuristically follow internal links matching product patterns.
  4. Render JS-heavy pages with Playwright (lazy-imported).
  5. Extract main content per page with trafilatura.
  6. Concatenate into a single text blob with page boundaries.
"""
from __future__ import annotations

import asyncio
import gzip
import re
from dataclasses import dataclass, field
from urllib.parse import urldefrag, urljoin, urlparse

import httpx
import trafilatura
from loguru import logger
from selectolax.parser import HTMLParser

from backend.config import get_settings
from backend.core.jina.client import read_url
from backend.core.web.local_fetch import _host_is_public

# Patterns covering all major e-commerce / CMS product URL shapes:
#   WooCommerce       /product/<slug>/, /product-category/<slug>/, /shop/
#   Shopify           /products/<slug>, /collections/<slug>/products/<slug>
#   Magento           /catalog/product/view/id/, /<slug>.html (harder)
#   PrestaShop        /<id>-<slug>.html, /index.php?id_product=
#   OpenCart          ?route=product/product&product_id=, /index.php?...
#   BigCommerce       /products/, /categories/
#   Generic / Greek   /προϊόντα, /κατάλογος, /εξοπλισμός, /υπηρεσίες etc.
_PRODUCT_HINTS = re.compile(
    r"(?:"
    r"/product(?:s|-category|-tag)?/"          # WooCommerce + Shopify
    r"|/collections?/"                           # Shopify collections
    r"|/categor(?:y|ies)/"                       # generic
    r"|/catalog(?:ue)?/"                         # Magento, generic
    r"|/shop/"                                   # WooCommerce
    r"|/store/"                                  # generic
    r"|/item(?:s)?/"                             # eBay-like
    r"|/sku/"
    r"|/p/"                                      # short product paths
    r"|/dp/"                                     # Amazon-like
    r"|/produc?to/"                              # ES/PT
    r"|/produit/"                                # FR
    r"|/prodotto/"                               # IT
    r"|/produkt/"                                # DE/SE/NO
    r"|/προϊο(?:ν|ντα)/"                          # GR
    r"|/προϊόν(?:τα)?/"
    r"|/κατάλογος/"
    r"|/καταλογος/"
    r"|/εξοπλισμός/"
    r"|/εξοπλισμος/"
    r"|/μηχανήματα?/"
    r"|/μηχανηματα?/"
    r"|/συσκευές?/"
    r"|/υπηρεσίες/"
    r"|/υπηρεσιες/"
    r"|[?&](?:product_id|id_product|sku|item_id)="  # query-string product IDs
    r")",
    re.IGNORECASE,
)
_NAV_HINTS = re.compile(
    r"(?:"
    r"/(?:product|catalog|shop|store|brand|brands|services|service|portfolio)"
    r"|/προϊο(?:ν|ντα)"
    r"|/προϊόν(?:τα)?"
    r"|/κατάλογος"
    r"|/καταλογος"
    r"|/μηχανήματα?"
    r"|/μηχανηματα?"
    r"|/συσκευές?"
    r"|/συσκευες?"
    r"|/εξοπλισμός"
    r"|/εξοπλισμος"
    r"|/υπηρεσίες"
    r"|/υπηρεσιες"
    r")",
    re.IGNORECASE,
)
_SKIP_EXT = re.compile(
    r"\.(?:jpg|jpeg|png|gif|webp|svg|bmp|tiff|ico|css|js|mjs|map|json|xml|rss|atom|"
    r"woff2?|ttf|otf|eot|zip|rar|7z|tar|gz|tgz|mp3|mp4|m4a|m4v|webm|ogg|avi|mov|"
    r"pdf|doc|docx|xls|xlsx|ppt|pptx|csv|txt)(?:\?|#|$)",
    re.I,
)
_PAGINATION_NOISE = re.compile(
    r"[?&](?:add-to-cart|orderby|filter_|min_price|max_price|s=|search=)",
    re.IGNORECASE,
)

DEFAULT_UA = (
    "Mozilla/5.0 (compatible; TenderSenseBot/0.2; +https://tendersense.gr/bot)"
)


@dataclass
class CrawledPage:
    url: str
    status: int
    text: str
    title: str | None = None
    bytes_len: int = 0
    error: str | None = None


@dataclass
class WebCrawlResult:
    seed_url: str
    pages: list[CrawledPage] = field(default_factory=list)
    full_text: str = ""
    used_playwright: bool = False
    warnings: list[str] = field(default_factory=list)


def _same_host(u: str, host: str) -> bool:
    try:
        return urlparse(u).netloc.endswith(host)
    except Exception:
        return False


def _normalize_url(base: str, href: str) -> str | None:
    try:
        u = urljoin(base, href.strip())
        u, _ = urldefrag(u)
        if _SKIP_EXT.search(u):
            return None
        if _PAGINATION_NOISE.search(u):
            return None
        if not u.startswith(("http://", "https://")):
            return None
        # Strip common tracking params
        u = re.sub(r"[?&](?:utm_[^=&#]+|gclid|fbclid|mc_[a-z]+|_ga)=[^&#]*", "", u)
        u = re.sub(r"[?&]+$", "", u).replace("?&", "?")
        return u
    except Exception:
        return None


async def _fetch(client: httpx.AsyncClient, url: str) -> tuple[int, str, bytes]:
    # SSRF guard on every hop: redirects must not escape to loopback/private IPs.
    current = url
    for _ in range(6):
        if not _host_is_public(current):
            raise ValueError(f"SSRF blocked: {current}")
        r = await client.get(current, follow_redirects=False, timeout=20.0)
        if not r.is_redirect:
            return r.status_code, r.headers.get("content-type", ""), r.content
        location = r.headers.get("location") or ""
        if not location:
            return r.status_code, r.headers.get("content-type", ""), r.content
        current = urljoin(current, location)
    raise ValueError("Too many redirects")


async def _try_sitemap(client: httpx.AsyncClient, root: str, host: str) -> list[str]:
    """Discover URLs via sitemap.xml, recursively expanding <sitemapindex> nodes.

    Many CMS (WordPress + Yoast) expose `/sitemap.xml` as an *index* pointing to
    several nested sitemaps (post-sitemap.xml, product-sitemap1.xml, ...). We
    must follow those one level (or two, with a hard cap) to reach actual page
    URLs — otherwise the queue gets full of XML files that fail HTML parsing.
    """
    seeds: list[str] = []

    # Probe robots.txt for Sitemap: directives — most reliable
    try:
        status, _, body = await _fetch(client, urljoin(root, "/robots.txt"))
        if status == 200 and body:
            for line in body.decode("utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line.lower().startswith("sitemap:"):
                    seeds.append(line.split(":", 1)[1].strip())
    except Exception as e:
        logger.debug("robots.txt probe failed: {}", e)

    # Common defaults across CMS platforms
    for path in (
        "/sitemap.xml",
        "/sitemap_index.xml",
        "/sitemap-index.xml",
        "/wp-sitemap.xml",                  # WordPress core 5.5+
        "/sitemap.xml.gz",
        "/sitemap-products.xml",            # generic
        "/product-sitemap.xml",             # WooCommerce/Yoast
        "/products-sitemap.xml",
        "/sitemaps/sitemap.xml",            # Magento default
        "/sitemap/sitemap.xml",
        "/sitemap1.xml",                    # Shopify
    ):
        u = urljoin(root, path)
        if u not in seeds:
            seeds.append(u)

    found: list[str] = []
    visited: set[str] = set()

    async def _expand(url: str, depth: int = 0) -> None:
        if url in visited or depth > 2:
            return
        visited.add(url)
        try:
            status, _, body = await _fetch(client, url)
        except Exception as e:
            logger.debug("sitemap fetch failed for {}: {}", url, e)
            return
        if status != 200 or not body:
            return
        # Transparent gzip decompression (only if body actually has gzip magic;
        # httpx may already have decoded `Content-Encoding: gzip`)
        if body[:2] == b"\x1f\x8b":
            try:
                body = gzip.decompress(body)
            except Exception as e:
                logger.debug("gzip decompress failed for {}: {}", url, e)
                return
        text = body.decode("utf-8", errors="ignore")
        is_index = "<sitemapindex" in text.lower()
        locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", text)
        if is_index:
            # Recurse into nested sitemaps (limit depth to avoid abuse)
            for nested in locs[:50]:
                await _expand(nested, depth + 1)
        else:
            for u in locs:
                if _same_host(u, host) and not _SKIP_EXT.search(u):
                    found.append(u)

    for s in seeds:
        if found:
            break
        await _expand(s, 0)

    return found


def _extract_links(html: str, base: str, host: str) -> list[str]:
    out: list[str] = []
    try:
        tree = HTMLParser(html)
        for a in tree.css("a[href]"):
            href = a.attributes.get("href")
            if not href:
                continue
            u = _normalize_url(base, href)
            if u and _same_host(u, host):
                out.append(u)
    except Exception as e:
        logger.debug("link parsing failed: {}", e)
    return out


def _is_product_url(u: str) -> bool:
    return bool(_PRODUCT_HINTS.search(u))


def _extract_main(html: str, url: str) -> tuple[str, str | None]:
    try:
        text = trafilatura.extract(
            html, url=url, include_comments=False, include_tables=True,
            favor_recall=True, with_metadata=False,
        ) or ""
    except Exception as e:
        logger.debug("trafilatura failed for {}: {}", url, e)
        text = ""
    title = None
    try:
        tree = HTMLParser(html)
        t = tree.css_first("title")
        if t:
            title = (t.text() or "").strip() or None
    except Exception:
        pass
    return text, title


async def _render_with_playwright(url: str, timeout_ms: int = 15000) -> str | None:
    if not _host_is_public(url):
        logger.warning("playwright SSRF blocked: {}", url)
        return None
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        logger.warning("playwright not installed; skipping JS render")
        return None


async def _extract_with_jina_reader(url: str) -> tuple[str, str | None] | None:
    """Τοπική εξαγωγή κειμένου (SSRF-guarded) — ο αντικαταστάτης του Jina Reader."""
    try:
        from backend.core.web.local_fetch import fetch_web_text_async

        text = await fetch_web_text_async(url, timeout=30.0)
    except Exception as exc:
        logger.debug("local extraction failed for {}: {}", url, exc)
        return None
    if len(text) < 200:
        return None
    return text, None
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page(user_agent=DEFAULT_UA)
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                # Allow a bit for hydration
                try:
                    await page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass
                html = await page.content()
                return html
            finally:
                await browser.close()
    except Exception as e:
        logger.warning("playwright render failed for {}: {}", url, e)
        return None


async def crawl_website(
    seed_url: str,
    max_pages: int = 200,
    rate_limit_sec: float = 1.0,
    enable_playwright_fallback: bool = True,
    concurrency: int = 8,
    max_playwright_pages: int = 8,
    progress_cb=None,
) -> WebCrawlResult:
    """Crawl a company website to find product-like pages and extract text.

    Performance:
    - HTTP fetches happen with bounded concurrency (`concurrency` workers).
    - `rate_limit_sec` becomes the delay between *successive* fetches per
      worker (so effective req/s ≈ concurrency / rate_limit_sec).
    - Playwright fallback is capped to `max_playwright_pages` to avoid
      Chromium bottlenecks on large sites.

    Live progress:
    - If `progress_cb(phase, pages_done, pages_total, current_url, message)`
      is provided, it is awaited after each fetch.
    """
    parsed = urlparse(seed_url)
    if not parsed.netloc:
        raise ValueError(f"Invalid URL: {seed_url}")
    host = parsed.netloc.split(":")[0]
    root = f"{parsed.scheme}://{parsed.netloc}"
    result = WebCrawlResult(seed_url=seed_url)

    async def _emit(phase, done, total, url=None, msg=None):
        if progress_cb is None:
            return
        try:
            await progress_cb(phase, done, total, url, msg)
        except Exception as e:
            logger.debug("progress_cb failed: {}", e)

    headers = {"User-Agent": DEFAULT_UA, "Accept": "text/html,*/*;q=0.5", "Accept-Language": "el,en;q=0.7"}
    limits = httpx.Limits(max_connections=concurrency * 2, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(http2=True, headers=headers, limits=limits) as client:
        # Step 1: sitemap fast path
        await _emit("sitemap", 0, 0, msg="Αναζήτηση sitemap.xml…")
        sitemap_urls = await _try_sitemap(client, root, host)
        if sitemap_urls:
            logger.info("sitemap found: {} urls", len(sitemap_urls))
            product_urls = [u for u in sitemap_urls if _is_product_url(u)]
            if product_urls:
                queue: list[str] = product_urls[:max_pages]
                use_link_discovery = False
            else:
                logger.info("sitemap had no product URLs; falling back to link discovery")
                queue = [seed_url]
                use_link_discovery = True
        else:
            queue = [seed_url]
            use_link_discovery = True

        seen: set[str] = set()
        pw_count = 0
        sem = asyncio.Semaphore(concurrency)
        lock = asyncio.Lock()
        new_links_buf: list[str] = []
        await _emit("crawling", 0, len(queue), msg=f"Ξεκίνημα crawl ({len(queue)} URLs στην αρχική ουρά)")

        async def _process(url: str) -> None:
            nonlocal pw_count
            async with sem:
                try:
                    status, ctype, body = await _fetch(client, url)
                except Exception as e:
                    async with lock:
                        result.pages.append(CrawledPage(url=url, status=0, text="", error=str(e)))
                    return

                if status != 200 or "html" not in ctype.lower():
                    async with lock:
                        result.pages.append(CrawledPage(url=url, status=status, text="", bytes_len=len(body)))
                    return

                html = body.decode("utf-8", errors="ignore")
                text, title = _extract_main(html, url)

                if len(text) < 200:
                    reader_result = await _extract_with_jina_reader(url)
                    if reader_result and len(reader_result[0]) > len(text):
                        text, title = reader_result[0], reader_result[1] or title

                if (
                    enable_playwright_fallback
                    and len(text) < 200
                    and pw_count < max_playwright_pages
                ):
                    pw_count += 1
                    rendered = await _render_with_playwright(url)
                    if rendered:
                        text2, title2 = _extract_main(rendered, url)
                        if len(text2) > len(text):
                            text, title = text2, (title2 or title)

                async with lock:
                    result.pages.append(CrawledPage(
                        url=url, status=status, text=text, title=title, bytes_len=len(body),
                    ))
                    if use_link_discovery:
                        for u in _extract_links(html, url, host):
                            if not u or u in seen:
                                continue
                            if _is_product_url(u) or _NAV_HINTS.search(u):
                                new_links_buf.append(u)

                # politeness pause per worker
                if rate_limit_sec > 0:
                    await asyncio.sleep(rate_limit_sec)

        # Process queue in waves so we can grow it from discovered links
        while queue and len(result.pages) < max_pages:
            wave: list[str] = []
            while queue and len(wave) + len(result.pages) < max_pages and len(wave) < concurrency * 4:
                u = queue.pop(0)
                if u in seen:
                    continue
                seen.add(u)
                wave.append(u)
            if not wave:
                break

            tasks = [asyncio.create_task(_process(u)) for u in wave]
            # Emit progress as tasks complete
            for fut in asyncio.as_completed(tasks):
                await fut
                last = result.pages[-1] if result.pages else None
                await _emit(
                    "crawling",
                    len(result.pages),
                    max(len(result.pages) + len(queue) + len(wave) - 1, len(result.pages)),
                    last.url if last else None,
                    f"Σαρώθηκαν {len(result.pages)} σελίδες",
                )

            # Promote discovered links to queue
            if use_link_discovery and new_links_buf:
                for u in new_links_buf:
                    if u not in seen and u not in queue:
                        queue.append(u)
                new_links_buf.clear()

        result.used_playwright = pw_count > 0

    # Concatenate text with page markers
    await _emit("extracting", len(result.pages), len(result.pages), msg="Σύνθεση κειμένου…")
    parts: list[str] = []
    for i, p in enumerate(result.pages, start=1):
        if not p.text.strip():
            continue
        header = f"[PAGE {i}] {p.title or ''} :: {p.url}"
        parts.append(f"{header}\n{p.text.strip()}")
    result.full_text = "\n\n".join(parts)

    return result
