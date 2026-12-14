"""Tests Phase 0: organization model + tenant resolver (χωρίς DB)."""
from __future__ import annotations

import asyncio

import pytest

from backend.core import tenancy
from backend.core.ttl_cache import ttl_cache_clear
from backend.models.organization import Organization, normalize_domain


@pytest.fixture(autouse=True)
def _clear_cache():
    ttl_cache_clear()
    yield
    ttl_cache_clear()


def test_normalize_host():
    assert tenancy.normalize_host("Halden.TenderSense.GR:443") == "halden.tendersense.gr"
    assert tenancy.normalize_host("tendersense.gr.") == "tendersense.gr"
    assert tenancy.normalize_host("a.gr, b.gr") == "a.gr"
    assert tenancy.normalize_host(None) == ""
    assert tenancy.normalize_host("  ") == ""


def test_normalize_domain_model_helper():
    assert normalize_domain("https://Halden.Tendersense.gr/path") == "halden.tendersense.gr"
    assert normalize_domain("invest.halden.gr:8443") == "invest.halden.gr"
    assert normalize_domain("") == ""


def test_slug_validation():
    org = Organization(slug="halden", name="Halden A.E.")
    assert org.slug == "halden"
    assert org.edition == "tender"
    with pytest.raises(Exception):
        Organization(slug="www", name="x")
    with pytest.raises(Exception):
        Organization(slug="A B", name="x")
    with pytest.raises(Exception):
        Organization(slug="-bad", name="x")
    with pytest.raises(Exception):
        Organization(slug="api", name="x")


def test_domains_normalized_and_deduped():
    org = Organization(
        slug="halden", name="Halden",
        domains=["HTTPS://A.GR", "a.gr", "a.gr:443", "b.gr."],
    )
    assert org.domains == ["a.gr", "b.gr"]


def test_edition_enum():
    with pytest.raises(Exception):
        Organization(slug="halden", name="x", edition="other")  # type: ignore[arg-type]


def test_resolver_returns_org_and_caches(monkeypatch):
    calls = {"n": 0}

    async def fake_find(domain):
        calls["n"] += 1
        if domain == "halden.tendersense.gr":
            return {"slug": "halden", "edition": "advisor"}
        return None

    import backend.db.repositories.organization_repo as repo
    monkeypatch.setattr(repo, "find_by_domain", fake_find)

    async def main():
        first = await tenancy.resolve_org_by_host("halden.tendersense.gr")
        second = await tenancy.resolve_org_by_host("Halden.TenderSense.gr:443")
        unknown = await tenancy.resolve_org_by_host("nothing.tendersense.gr")
        empty = await tenancy.resolve_org_by_host(None)
        return first, second, unknown, empty

    first, second, unknown, empty = asyncio.run(main())
    assert first["slug"] == "halden"
    assert second["slug"] == "halden"
    assert unknown is None
    assert empty is None
    # 2 κλήσεις στο repo: halden + nothing (το δεύτερο halden = cache hit)
    assert calls["n"] == 2


def test_resolver_fail_open(monkeypatch):
    async def boom(domain):
        raise RuntimeError("db down")

    import backend.db.repositories.organization_repo as repo
    monkeypatch.setattr(repo, "find_by_domain", boom)

    org = asyncio.run(tenancy.resolve_org_by_host("halden.tendersense.gr"))
    assert org is None


def test_platform_hosts_resolve_to_none(monkeypatch):
    async def fake_find(domain):
        return None

    import backend.db.repositories.organization_repo as repo
    monkeypatch.setattr(repo, "find_by_domain", fake_find)

    async def main():
        return [
            await tenancy.resolve_org_by_host(h)
            for h in ("tendersense.gr", "www.tendersense.gr", "127.0.0.1",
                      "localhost:8300")
        ]

    assert asyncio.run(main()) == [None, None, None, None]
