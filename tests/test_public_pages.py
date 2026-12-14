"""Δημόσιες σελίδες του OS (docs, os, modules) — χωρίς auth, 200."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import backend.main as m
from backend import middleware as mw


class TestPublicPages:
    def setup_method(self):
        # Το rate-limit window είναι global — τα προηγούμενα test modules
        # (middleware tests) το έχουν γεμίσει για το IP "testclient".
        mw._window.clear()
        mw._login_failures.clear()

    def test_docs_open(self):
        r = TestClient(m.app).get("/docs")
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]

    def test_os_open(self):
        r = TestClient(m.app).get("/os")
        assert r.status_code == 200

    def test_modules_open(self):
        r = TestClient(m.app).get("/modules")
        assert r.status_code == 200

    def test_docs_contains_narrative_and_technical(self):
        body = TestClient(m.app).get("/docs").text
        assert "action_protocol_version" in body
        assert "X-TenderSense-Key" in body
        assert "Quickstart" in body


class TestSeoGeo:
    """robots/sitemap/llms — το δημόσιο SEO & GEO στρώμα."""

    def setup_method(self):
        mw._window.clear()
        mw._login_failures.clear()

    def test_robots_allows_ai_crawlers(self):
        r = TestClient(m.app).get("/robots.txt")
        assert r.status_code == 200
        assert "text/plain" in r.headers["content-type"]
        body = r.text
        assert "Sitemap: https://tendersense.gr/sitemap.xml" in body
        for bot in ("GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended", "CCBot"):
            assert bot in body
        # Δημόσιο JS ΔΕΝ φράζεται πια (το /guide το χρειάζεται)
        assert "/static/js/" not in body
        # utility pages φράζονται
        assert "Disallow: /login" in body
        assert "Disallow: /api/" in body

    def test_sitemap_lists_public_pages(self):
        r = TestClient(m.app).get("/sitemap.xml")
        assert r.status_code == 200
        assert "application/xml" in r.headers["content-type"]
        for page in ("/", "/docs", "/os", "/modules", "/guide",
                     "/data-coverage", "/revenue-os", "/authority-os",
                     "/developers", "/evidence", "/en/", "/blog",
                     "/blog/project-graph", "/blog/aggregator-vs-os"):
            assert f"https://tendersense.gr{page}" in r.text
        # utility pages ΕΚΤΟΣ sitemap
        for page in ("/buy", "/activate", "/login"):
            assert f"https://tendersense.gr{page}<" not in r.text

    def test_login_is_noindex(self):
        body = TestClient(m.app).get("/login").text
        assert "noindex" in body.split("</head>")[0].split('name="robots"')[1][:80]

    def test_guide_has_markdown_alternate(self):
        body = TestClient(m.app).get("/guide").text
        assert 'type="text/markdown"' in body
        assert 'href="/guide.md"' in body

    def test_new_public_pages_open(self):
        for path in ("/revenue-os", "/authority-os", "/developers", "/evidence",
                     "/en/", "/blog/kimdis-esidis-diavgeia",
                     "/blog/prognosi-diagonismou", "/blog/project-graph",
                     "/blog/liksi-symvaseon", "/blog/aggregator-vs-os"):
            r = TestClient(m.app).get(path)
            assert r.status_code == 200, path

    def test_supplement_css_linked_everywhere(self):
        # Στατικές σελίδες μόνο — το /data-coverage χτυπάει DB (ξεχωριστό test)
        for path in ("/", "/os", "/docs", "/modules", "/guide",
                     "/revenue-os", "/authority-os", "/developers", "/evidence",
                     "/en/", "/blog/project-graph"):
            body = TestClient(m.app).get(path).text
            assert "supplement.css" in body, path

    def test_landing_footer_links_all_pages(self):
        body = TestClient(m.app).get("/").text
        for link in ("/revenue-os", "/authority-os", "/developers",
                     "/data-coverage", "/evidence", "/en/",
                     "/blog/aggregator-vs-os", "/modules", "/docs", "/os"):
            assert f'href="{link}"' in body, link

    def test_blog_index_lists_articles(self):
        r = TestClient(m.app).get("/blog")
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
        for slug in ("strategia-tou-ochi", "tendersense-diaforetiko",
                     "pou-pigainei-to-dimosio-chrima", "ai-entyposeis-teliosan",
                     "unified-cross-graph", "risk-workspace-group-brief"):
            assert f'href="/blog/{slug}"' in r.text, slug

    def test_blog_404_on_unknown(self):
        assert TestClient(m.app).get("/blog/../../etc").status_code == 404

    def test_data_coverage_rendered(self, monkeypatch):
        async def fake_stats():
            return {
                "generated_at": "2026-09-11T10:00:00+00:00",
                "last_project_seen_at": "2026-09-11T04:53:00+00:00",
                "counts": {
                    "tenders": 189941, "projects": 499,
                    "kimdis_payments": 1303156, "kimdis_contracts": 600031,
                    "kimdis_notices": 16574, "kimdis_auctions": 2473,
                    "ted_notices": 497, "pre_tender_signals": 768,
                    "contract_expiries": 14542, "contracting_authorities": 39,
                    "event_ledger": 1699,
                },
            }

        import backend.api.public as pub

        monkeypatch.setattr(pub, "get_coverage_stats", fake_stats)
        r = TestClient(m.app).get("/data-coverage")
        assert r.status_code == 200
        body = r.text
        assert "189.941" in body
        assert "1.303.156" in body
        assert "600.031" in body
        assert "499" in body

    def test_public_stats_items(self, monkeypatch):
        async def fake_stats():
            return {
                "generated_at": "2026-10-02T10:00:00+00:00",
                "counts": {
                    "tenders": 1, "kimdis_contracts": 2, "kimdis_payments": 3,
                    "awards": 4, "contracting_authorities": 5, "projects": 6,
                    "event_ledger": 7, "fs_opportunities": 8,
                    "fs_funded_projects": 9, "fs_funded_ec_eur": 10.0,
                },
            }

        import asyncio

        import backend.api.public as pub

        monkeypatch.setattr(pub, "get_coverage_stats", fake_stats)
        data = asyncio.run(pub.public_stats())
        keys = {item["key"]: item["value"] for item in data["items"]}
        assert keys["payments"] == 3
        assert keys["ledger"] == 7
        assert keys["fs_funded"] == 9

    def test_indexnow_key_file(self):
        r = TestClient(m.app).get("/64b78e388b8ce4a490e4b8b5c84dddcd.txt")
        assert r.status_code == 200
        assert "64b78e388b8ce4a490e4b8b5c84dddcd" in r.text

    def test_llms_txt_spec(self):
        r = TestClient(m.app).get("/llms.txt")
        assert r.status_code == 200
        body = r.text
        assert body.lstrip().startswith("# TenderSense OS")
        assert "https://tendersense.gr/docs" in body
        assert "llms-full.txt" in body

    def test_llms_full_txt(self):
        r = TestClient(m.app).get("/llms-full.txt")
        assert r.status_code == 200
        body = r.text
        assert "Action Protocol" in body
        assert "X-TenderSense-Key" in body
        assert "https://tendersense.gr/api/v1" in body

    def test_security_txt(self):
        r = TestClient(m.app).get("/.well-known/security.txt")
        assert r.status_code == 200
        assert "Contact:" in r.text

    def test_jsonld_in_public_pages(self):
        for path in ("/", "/os", "/docs"):
            body = TestClient(m.app).get(path).text
            assert 'application/ld+json' in body
            assert '"@context": "https://schema.org"' in body

    def test_og_image_referenced(self):
        for path in ("/", "/os", "/docs"):
            body = TestClient(m.app).get(path).text
            assert "og:image" in body
            assert "/static/og-image.png" in body

    def test_openapi_json_public(self):
        r = TestClient(m.app).get("/api/openapi.json")
        assert r.status_code == 200
        data = r.json()
        assert data["openapi"].startswith("3.")
        assert "/api/v1/events" in data["paths"]
        assert "/api/v1/external/feedback" in data["paths"]

    def test_sdk_download(self):
        r = TestClient(m.app).get("/static/sdk/tendersense_sdk.py")
        assert r.status_code == 200
        assert "TenderSenseClient" in r.text
        assert "verify_webhook_request" in r.text

    def test_sdk_verification_rejects_replay(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "ts_sdk", "frontend/static/sdk/tendersense_sdk.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        client = mod.TenderSenseClient
        secret = "s3cr3t"
        ts, did = "1757400000", "abc"
        body = b'{"event_type":"payment.recorded"}'
        sig = mod.hmac.new(secret.encode(), f"{ts}.{did}.".encode() + body,
                           mod.hashlib.sha256).hexdigest()
        ok = client.verify_webhook_request(
            secret,
            {"X-TenderSense-Timestamp": ts,
             "X-TenderSense-Delivery-Id": did,
             "X-TenderSense-Signature": sig},
            body, max_age_seconds=10**9)
        assert ok is True
        # replay: timestamp εκτός παραθύρου
        stale = client.verify_webhook_request(
            secret,
            {"X-TenderSense-Timestamp": "100",
             "X-TenderSense-Delivery-Id": did,
             "X-TenderSense-Signature": sig},
            body, max_age_seconds=300)
        assert stale is False
        # παραποιημένο timestamp με σωστή μορφή → υπογραφή δεν ταιριάζει
        forged = client.verify_webhook_request(
            secret,
            {"X-TenderSense-Timestamp": "1757400001",
             "X-TenderSense-Delivery-Id": did,
             "X-TenderSense-Signature": sig},
            body, max_age_seconds=10**9)
        assert forged is False

class TestCommercialPositioning:
    """Public commercial surface: Enterprise / Enterprise+ only, no public prices/trials."""

    def setup_method(self):
        mw._window.clear()
        mw._login_failures.clear()

    def test_public_landings_use_contact_only(self):
        client = TestClient(m.app)
        for path in ("/", "/en"):
            body = client.get(path).text
            assert "Enterprise Access" in body, path
            assert "Enterprise+" in body, path
            assert 'href="/contact?edition=enterprise' in body, path
            assert 'href="/contact?edition=enterprise_plus' in body, path
            assert "id=\"access\"" in body, path

    def test_no_legacy_public_prices_or_trials(self):
        client = TestClient(m.app)
        forbidden = ("\u20ac150", "\u20ac300", "\u20ac900", "\u20ac2,000",
                     "2,000/month", "Enterprise from", "Free trial",
                     "30-day trial", "Starter")
        for path in ("/", "/en"):
            body = client.get(path).text
            for term in forbidden:
                assert term not in body, (path, term)

    def test_legacy_commercial_routes_redirect_to_contact(self):
        client = TestClient(m.app)
        for path in ("/pricing", "/pricing/teams"):
            r = client.get(path, follow_redirects=False)
            assert r.status_code == 307, path
            assert r.headers["location"] == "/#access", path
        r = client.get("/buy", follow_redirects=False)
        assert r.status_code == 307
        assert r.headers["location"] == "/contact?edition=enterprise"

    def test_activate_has_no_self_serve_trial(self):
        body = (Path(__file__).resolve().parents[1] / "frontend" / "activate.html").read_text(encoding="utf-8")
        assert "startTrial" not in body
        assert "/api/auth/start-trial" not in body
        assert "/contact?edition=enterprise" in body

